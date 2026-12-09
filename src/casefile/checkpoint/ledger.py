"""Durable idempotency boundary across restarts (Phase 7 §15, §22).

Claim-before-apply: the first worker to insert an idempotency key owns
the transition; losers get IntegrityError and must treat their attempt
as a duplicate. No duplicate state transitions, no duplicate side
effects. Local SQLite transactions only — no distributed consensus.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Delete, Engine, delete, func, select, text
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError

from casefile.models.persistence import IdempotencyRecord, get_session_factory

# Fixed advisory-lock key so every replica contends for the same lock. The value
# is arbitrary but must never change, or two versions would stop excluding each
# other during a rolling deploy. Postgres keys advisory locks by (database, key).
PRUNE_ADVISORY_LOCK_KEY = 0x1D3E_0001


def prune_statement(older_than: datetime) -> Delete:
    """The DELETE the retention sweep runs.

    One range predicate on ``created_at`` is what makes the sweep an index scan
    instead of a scan of the fastest-growing table. Exposed because the plan
    test explains this exact construct: a hand-copied SQL string in a test
    would keep passing after the real query changed.
    """
    return delete(IdempotencyRecord).where(IdempotencyRecord.created_at < older_than)


class IdempotencyLedger:
    """Atomic claim/check ledger over the idempotency_ledger table."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._sessions = get_session_factory(engine)

    def claim(
        self,
        *,
        idempotency_key: str,
        workflow_run_id: str,
        execution_id: str | None,
        sequence_no: int,
        result_kind: str,
        result_ref: str,
        response_data: str | None = None,
    ) -> bool:
        """Atomically claim a key. True when first; False when duplicate.

        Never raises for races: IntegrityError means another worker won.
        """
        try:
            with self._sessions() as session:
                session.add(
                    IdempotencyRecord(
                        idempotency_key=idempotency_key,
                        # Columns are String: callers legitimately hold these ids
                        # as either str or UUID, and SQLite binds neither a UUID
                        # nor any other object it does not know.
                        workflow_run_id=str(workflow_run_id),
                        execution_id=None if execution_id is None else str(execution_id),
                        sequence_no=sequence_no,
                        result_kind=result_kind,
                        result_ref=result_ref,
                        response_data=response_data,
                        created_at=datetime.now(UTC),
                    )
                )
                session.commit()
            return True
        except IntegrityError:
            return False

    def is_claimed(self, idempotency_key: str) -> bool:
        """True when the key already has an owner."""
        with self._sessions() as session:
            return session.get(IdempotencyRecord, idempotency_key) is not None

    def prune(self, older_than: datetime) -> int:
        """Delete claims created before ``older_than``; returns rows removed.

        One statement over the ``created_at`` index, so a sweep never scans the
        table and never blocks a claim beyond the delete itself. A key that is
        pruned becomes claimable again — that is the point of retention: past
        the window a retried request is a new request, not a replay.
        """
        with self._sessions() as session:
            result = cast(CursorResult[Any], session.execute(prune_statement(older_than)))
            deleted = int(result.rowcount)
            session.commit()
            return deleted

    def try_prune(self, older_than: datetime, *, lock_key: int) -> int | None:
        """Prune only when this connection wins the advisory lock.

        Every API replica runs its own sweep, so without a lock N replicas race
        the same DELETE every interval: the losers block on row locks and then
        find nothing left to delete. ``pg_try_advisory_xact_lock`` makes that a
        skip instead of a wait, and because the lock is transactional it is
        released by the same commit that ends the delete — no leak if the
        process dies mid-sweep.

        Returns the number of rows removed, or None when another replica holds
        the lock (nothing was attempted, so callers must not count it as a
        zero-row sweep). Non-Postgres engines have no advisory locks and no
        second writer to exclude: SQLite already serializes writers.
        """
        if self._engine.dialect.name != "postgresql":
            return self.prune(older_than)
        with self._sessions() as session:
            won = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar()
            if not won:
                session.rollback()
                return None
            result = cast(CursorResult[Any], session.execute(prune_statement(older_than)))
            deleted = int(result.rowcount)
            session.commit()
            return deleted

    def stats(self) -> tuple[int, datetime | None]:
        """Row count and age of the oldest claim, for the retention gauges.

        One aggregate query instead of two: the sweep reports both numbers each
        interval, which is how an operator sees that retention keeps the ledger
        bounded instead of only trusting that the DELETE ran.
        """
        with self._sessions() as session:
            rows, oldest = session.execute(
                select(func.count(), func.min(IdempotencyRecord.created_at))
            ).one()
            return int(rows), oldest

    def lookup(self, idempotency_key: str) -> dict[str, Any] | None:
        """Owner metadata for a claimed key, or None when free."""
        with self._sessions() as session:
            row = session.get(IdempotencyRecord, idempotency_key)
            if row is None:
                return None
            return {
                "workflow_run_id": row.workflow_run_id,
                "created_at": row.created_at,
                "execution_id": row.execution_id,
                "result_kind": row.result_kind,
                "result_ref": row.result_ref,
                "response_data": row.response_data,
            }
