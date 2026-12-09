"""Only one replica may prune the idempotency ledger per interval.

Every API replica starts its own ``IdempotencyPruner``. Without a lock they all
run the same DELETE, so the losers wait on row locks and then find nothing left
to delete. The sweep takes a fixed Postgres advisory lock instead: the winner
deletes, everyone else returns at once.

This proves the real behaviour against a real server. It skips when
``CASEFILE_DATABASE_URL`` is not Postgres, which is every local run with no
server; the CI integration job always has one. Each run gets its own schema.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from casefile.api.idempotency import PRUNED_METRIC, IdempotencyStore
from casefile.checkpoint.ledger import PRUNE_ADVISORY_LOCK_KEY, IdempotencyLedger
from casefile.models.persistence import (
    IdempotencyRecord,
    get_engine,
    get_session_factory,
    init_db,
)
from tests.integration._pg import postgres_url_or_skip, temporary_schema


@pytest.mark.integration
def test_second_replica_skips_instead_of_waiting() -> None:
    with temporary_schema(postgres_url_or_skip()) as scoped:
        engine = get_engine(scoped)
        init_db(engine)
        try:
            with get_session_factory(engine)() as session:
                session.add(
                    IdempotencyRecord(
                        idempotency_key="expired",
                        workflow_run_id="run-1",
                        execution_id=None,
                        sequence_no=0,
                        result_kind="idempotency",
                        result_ref="hash",
                        response_data="{}",
                        created_at=datetime.now(UTC) - timedelta(hours=200),
                    )
                )
                session.commit()

            store = IdempotencyStore(engine)

            # Replica A holds the lock for the length of its sweep.
            holder = engine.connect()
            transaction = holder.begin()
            try:
                held = holder.execute(
                    text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                    {"lock_key": PRUNE_ADVISORY_LOCK_KEY},
                ).scalar()
                assert held is True

                # Replica B returns immediately: no wait, no delete, no counter.
                assert store.prune_expired() == 0
                assert IdempotencyLedger(engine).is_claimed("expired") is True
                assert store.meters.total(PRUNED_METRIC) == 0.0
            finally:
                transaction.rollback()
                holder.close()

            # The transaction end released the lock, so the next sweep runs for real.
            assert store.prune_expired() == 1
            assert IdempotencyLedger(engine).is_claimed("expired") is False
            assert store.meters.total(PRUNED_METRIC) == 1.0
        finally:
            engine.dispose()


@pytest.mark.integration
def test_chunked_sweep_deletes_the_tail_in_one_locked_transaction() -> None:
    """The chunks share one transaction, so the lock is held once, not per chunk."""
    with temporary_schema(postgres_url_or_skip()) as scoped:
        engine = get_engine(scoped)
        init_db(engine)
        try:
            with get_session_factory(engine)() as session:
                session.add_all(
                    [
                        IdempotencyRecord(
                            idempotency_key=f"expired-{index}",
                            workflow_run_id="run-1",
                            execution_id=None,
                            sequence_no=0,
                            result_kind="idempotency",
                            result_ref="hash",
                            response_data="{}",
                            created_at=datetime.now(UTC) - timedelta(hours=200),
                        )
                        for index in range(5)
                    ]
                )
                session.commit()

            deleted = IdempotencyLedger(engine).try_prune(
                datetime.now(UTC) - timedelta(hours=72),
                lock_key=PRUNE_ADVISORY_LOCK_KEY,
                batch_size=2,
                max_rows=100,
            )

            # 2 + 2 + 1 rows over three statements, all under the one lock.
            assert deleted == 5
            assert IdempotencyLedger(engine).stats()[0] == 0

            # The single commit released the advisory lock, so a later sweep runs.
            holder = engine.connect()
            transaction = holder.begin()
            try:
                held = holder.execute(
                    text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                    {"lock_key": PRUNE_ADVISORY_LOCK_KEY},
                ).scalar()
                assert held is True
            finally:
                transaction.rollback()
                holder.close()
        finally:
            engine.dispose()
