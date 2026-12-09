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

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from casefile.api.idempotency import PRUNED_METRIC, IdempotencyStore
from casefile.checkpoint.ledger import PRUNE_ADVISORY_LOCK_KEY, IdempotencyLedger
from casefile.models.persistence import (
    IdempotencyRecord,
    get_engine,
    get_session_factory,
    init_db,
)


def _postgres_url() -> str:
    url = os.environ.get("CASEFILE_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("prune lock test needs a postgresql CASEFILE_DATABASE_URL")
    return url


def _schema_scoped_url(url: str, schema: str) -> str:
    """``url`` with every statement confined to ``schema`` (see the drift test).

    Assembled unencoded: ``set_main_option`` is not involved here, but keeping
    one shape avoids the configparser interpolation trap in the other callers.
    """
    base = make_url(url)
    bare = base.set(query=None).render_as_string(hide_password=False)
    params = [f"{key}={value}" for key, value in base.query.items()]
    params.append(f"options=-csearch_path={schema}")
    return f"{bare}?{'&'.join(params)}"


@pytest.mark.integration
def test_second_replica_skips_instead_of_waiting() -> None:
    url = _postgres_url()
    schema = f"prunelock_{uuid4().hex[:12]}"
    admin = create_engine(url)
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    finally:
        admin.dispose()

    engine = get_engine(_schema_scoped_url(url, schema))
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
        admin = create_engine(url)
        try:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        finally:
            admin.dispose()
