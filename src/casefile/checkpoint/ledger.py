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
from sqlalchemy.orm import Session

from casefile.models.persistence import IdempotencyRecord, get_session_factory

# Fixed advisory-lock key so every replica contends for the same lock. The value
# is arbitrary but must never change, or two versions would stop excluding each
# other during a rolling deploy. Postgres keys advisory locks by (database, key).
PRUNE_ADVISORY_LOCK_KEY = 0x1D3E_0001

# Retention deletes in bounded chunks: one DELETE of an unbounded expired tail
# can lock and vacuum millions of rows at once after a backlog (a long outage, a
# disabled sweep), which stalls claims and bloats the table. The sweep sends a
# limited batch per statement and stops after a row cap, so a sweep is a known
# amount of work; a backlog drains over the next intervals instead.
DEFAULT_PRUNE_BATCH_SIZE = 1_000
DEFAULT_PRUNE_MAX_ROWS = 10_000

# Tool invocation retention: 90-day sweep based on started_at
# Mirrors the idempotency ledger pattern but targets ToolInvocationRecord
# and uses started_at instead of created_at for the cutoff.
DEFAULT_TOOL_INVOCATION_PRUNE_BATCH_SIZE = 1_000
DEFAULT_TOOL_INVOCATION_PRUNE_MAX_ROWS = 10_000

# Checkpoint retention: 90-day sweep based on created_at, keep last N per workflow
DEFAULT_CHECKPOINT_PRUNE_BATCH_SIZE = 1_000
DEFAULT_CHECKPOINT_PRUNE_MAX_ROWS = 10_000
DEFAULT_CHECKPOINT_KEEP_LAST = 5

# Audit events retention: 90-day sweep based on timestamp (deferred pending compliance)
DEFAULT_AUDIT_EVENTS_PRUNE_BATCH_SIZE = 1_000
DEFAULT_AUDIT_EVENTS_PRUNE_MAX_ROWS = 10_000


def prune_statement(older_than: datetime, *, limit: int = DEFAULT_PRUNE_BATCH_SIZE) -> Delete:
    """One bounded DELETE of the retention sweep.

    The inner SELECT is the only thing that touches rows: a range predicate on
    ``created_at`` plus an age order and a LIMIT, which is what keeps the sweep
    an index scan on the fastest-growing table instead of a scan of it. The
    outer DELETE then removes exactly those primary keys.

    Exposed because the plan test explains this exact construct: a hand-copied
    SQL string in a test would keep passing after the real query changed.
    """
    table = IdempotencyRecord.__table__
    batch = (
        select(table.c.idempotency_key)
        .where(table.c.created_at < older_than)
        .order_by(table.c.created_at)
        .limit(limit)
    )
    # Against the table, not the mapped class: an ORM delete adds a RETURNING
    # clause to learn which rows to expire, and then the statement the plan test
    # explains is not quite the statement the sweep runs.
    return delete(table).where(table.c.idempotency_key.in_(batch))


# Tool invocation retention sweep statement: range predicate on ``started_at``
# mirrors the idempotency ledger pattern but targets ToolInvocationRecord.
def tool_invocation_prune_statement(older_than: datetime, *, limit: int = DEFAULT_TOOL_INVOCATION_PRUNE_BATCH_SIZE) -> Delete:
    """One bounded DELETE of the tool invocation retention sweep.

    Range predicate on ``started_at`` to find expired invocations;
    only deletes finished runs (finished_at IS NOT NULL).
    LIMIT + ORDER BY keeps the scan index-driven on the fastest-growing table.
    """
    from casefile.models.persistence import ToolInvocationRecord  # local import avoids circulars
    batch = (
        select(ToolInvocationRecord.__table__.c.tool_invocation_id)
        .where(ToolInvocationRecord.__table__.c.started_at < older_than)
        .where(ToolInvocationRecord.__table__.c.finished_at.isnot(None))
        .order_by(ToolInvocationRecord.__table__.c.started_at)
        .limit(limit)
    )
    return delete(ToolInvocationRecord.__table__).where(
        ToolInvocationRecord.__table__.c.tool_invocation_id.in_(batch)
    )




def checkpoint_prune_statement(older_than: datetime, *, limit: int = DEFAULT_CHECKPOINT_PRUNE_BATCH_SIZE) -> Delete:
    """One bounded DELETE of the checkpoint retention sweep.

    Range predicate on ``created_at`` to find expired checkpoints;
    keeps ``DEFAULT_CHECKPOINT_KEEP_LAST`` most recent per workflow_run_id
    even when older than the cutoff.
    Does not delete terminal checkpoints for finished runs.
    """
    from casefile.models.persistence import CheckpointRow  # local import avoids circulars
    table = CheckpointRow.__table__

    # Identify the N most recent checkpoints per workflow_run_id (all ages).
    # These are preserved regardless of the age cutoff.
    ranked = (
        select(
            table.c.checkpoint_id,
            func.row_number()
            .over(
                partition_by=table.c.workflow_run_id,
                order_by=table.c.created_at.desc(),
            )
            .label("rn"),
        )
        .select_from(table)
    )
    ranked_subq = ranked.subquery()
    keep_ids = select(ranked_subq.c.checkpoint_id).where(
        ranked_subq.c.rn <= DEFAULT_CHECKPOINT_KEEP_LAST
    )

    batch = (
        select(table.c.checkpoint_id)
        .where(table.c.created_at < older_than)
        .where(table.c.terminal_reason.is_(None))
        .where(table.c.checkpoint_id.not_in(keep_ids))
        .order_by(table.c.created_at)
        .limit(limit)
    )
    return delete(table).where(table.c.checkpoint_id.in_(batch))


def audit_events_prune_statement(older_than: datetime, *, limit: int = DEFAULT_AUDIT_EVENTS_PRUNE_BATCH_SIZE) -> Delete:
    """One bounded DELETE of the audit events retention sweep.

    Range predicate on ``timestamp`` to find expired events.
    Deferred pending compliance decision (see retention proposal).
    """
    from casefile.models.persistence import AuditEventRecord  # local import avoids circulars
    batch = (
        select(AuditEventRecord.__table__.c.event_id)
        .where(AuditEventRecord.__table__.c.timestamp < older_than)
        .order_by(AuditEventRecord.__table__.c.timestamp)
        .limit(limit)
    )
    return delete(AuditEventRecord.__table__).where(
        AuditEventRecord.__table__.c.event_id.in_(batch)
    )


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

    @staticmethod
    def _delete_chunks(
        session: Session,
        older_than: datetime,
        *,
        batch_size: int,
        max_rows: int,
    ) -> int:
        """Delete expired rows in batches until drained or ``max_rows`` is hit.

        Runs inside the caller's transaction, so every chunk shares one commit:
        a half-finished sweep never leaves the ledger in a state the next
        interval must recover from.
        """
        deleted = 0
        while deleted < max_rows:
            limit = min(batch_size, max_rows - deleted)
            result = cast(
                CursorResult[Any], session.execute(prune_statement(older_than, limit=limit))
            )
            chunk = int(result.rowcount)
            deleted += chunk
            # A short batch means the expired tail is empty; a full one may not.
            if chunk < limit:
                break
        return deleted

    def prune(
        self,
        older_than: datetime,
        *,
        batch_size: int = DEFAULT_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_PRUNE_MAX_ROWS,
    ) -> int:
        """Delete claims created before ``older_than``; returns rows removed.

        Every chunk is a bounded statement over the ``created_at`` index, and the
        whole sweep is one transaction capped at ``max_rows``. A key that is
        pruned becomes claimable again — that is the point of retention: past the
        window a retried request is a new request, not a replay.
        """
        with self._sessions() as session:
            deleted = self._delete_chunks(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted

    def try_prune(
        self,
        older_than: datetime,
        *,
        lock_key: int,
        batch_size: int = DEFAULT_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_PRUNE_MAX_ROWS,
    ) -> int | None:
        """Prune only when this connection wins the advisory lock.

        Every API replica runs its own sweep, so without a lock N replicas race
        the same DELETE every interval: the losers block on row locks and then
        find nothing left to delete. ``pg_try_advisory_xact_lock`` makes that a
        skip instead of a wait, and because the lock is transactional it is
        released by the same commit that ends the delete — no leak if the
        process dies mid-sweep.

        The chunks share that one locked transaction, so only the lock winner
        deletes, and it deletes at most ``max_rows`` per sweep.

        Returns the number of rows removed, or None when another replica holds
        the lock (nothing was attempted, so callers must not count it as a
        zero-row sweep). Non-Postgres engines have no advisory locks and no
        second writer to exclude: SQLite already serializes writers.
        """
        if self._engine.dialect.name != "postgresql":
            return self.prune(older_than, batch_size=batch_size, max_rows=max_rows)
        with self._sessions() as session:
            won = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar()
            if not won:
                session.rollback()
                return None
            deleted = self._delete_chunks(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted


    def prune_tool_invocations(
        self,
        older_than: datetime,
        *,
        batch_size: int = DEFAULT_TOOL_INVOCATION_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_TOOL_INVOCATION_PRUNE_MAX_ROWS,
    ) -> int:
        """Delete expired tool invocations older than ``older_than``.

        90-day retention window based on started_at.
        Only deletes finished runs (finished_at IS NOT NULL).
        Mirrors the idempotency ledger ``prune`` pattern.
        """
        with self._sessions() as session:
            deleted = self._delete_chunks_tool_invocations(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted

    def _delete_chunks_tool_invocations(
        self,
        session: Session,
        older_than: datetime,
        *,
        batch_size: int,
        max_rows: int,
    ) -> int:
        """Delete expired tool invocations in bounded chunks.

        Mirrors ``_delete_chunks`` but targets ToolInvocationRecord and uses started_at.
        """
        deleted = 0
        while deleted < max_rows:
            limit = min(batch_size, max_rows - deleted)
            result = cast(
                CursorResult[Any],
                session.execute(tool_invocation_prune_statement(older_than, limit=limit)),
            )
            chunk = int(result.rowcount)
            deleted += chunk
            if chunk < limit:
                break
        return deleted

    def try_prune_tool_invocations(
        self,
        older_than: datetime,
        *,
        lock_key: int = 0x1D3E_0002,
        batch_size: int = DEFAULT_TOOL_INVOCATION_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_TOOL_INVOCATION_PRUNE_MAX_ROWS,
    ) -> int | None:
        """Prune expired tool invocations older than ``older_than``.

        90-day retention window based on started_at.
        Only deletes finished runs (finished_at IS NOT NULL).
        Advisory lock so only one replica sweeps per interval.
        Bounded chunked deletes so a sweep is a known workload.
        ``max_rows`` cap per sweep; backlog drains over intervals.
        Non-Postgres (SQLite) engines skip the lock and run directly.
        Returns rows removed, or None when another replica holds the lock.
        """
        if self._engine.dialect.name != "postgresql":
            return self.prune_tool_invocations(
                older_than,
                batch_size=batch_size,
                max_rows=max_rows,
            )
        with self._sessions() as session:
            won = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar()
            if not won:
                session.rollback()
                return None
            deleted = self._delete_chunks_tool_invocations(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted


    def prune_checkpoints(
        self,
        older_than: datetime,
        *,
        batch_size: int = DEFAULT_CHECKPOINT_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_CHECKPOINT_PRUNE_MAX_ROWS,
    ) -> int:
        """Delete expired checkpoints older than ``older_than``.

        Keeps ``DEFAULT_CHECKPOINT_KEEP_LAST`` checkpoints per workflow_run_id.
        Does not delete terminal checkpoints for finished runs.
        """
        with self._sessions() as session:
            deleted = self._delete_chunks_checkpoints(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted

    def _delete_chunks_checkpoints(
        self,
        session: Session,
        older_than: datetime,
        *,
        batch_size: int,
        max_rows: int,
    ) -> int:
        """Delete expired checkpoints in bounded chunks.

        Keeps ``DEFAULT_CHECKPOINT_KEEP_LAST`` most recent checkpoints per workflow.
        Mirrors ``_delete_chunks`` but targets CheckpointRow and uses created_at.
        """
        deleted = 0
        while deleted < max_rows:
            limit = min(batch_size, max_rows - deleted)
            result = cast(
                CursorResult[Any],
                session.execute(checkpoint_prune_statement(older_than, limit=limit)),
            )
            chunk = int(result.rowcount)
            deleted += chunk
            if chunk < limit:
                break
        return deleted

    def try_prune_checkpoints(
        self,
        older_than: datetime,
        *,
        lock_key: int = 0x1D3E_0003,
        batch_size: int = DEFAULT_CHECKPOINT_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_CHECKPOINT_PRUNE_MAX_ROWS,
    ) -> int | None:
        """Prune expired checkpoints older than ``older_than``.

        90-day retention window for checkpoint boundedness.
        Mirrors the idempotency ledger ``try_prune`` pattern:
        - Advisory lock so only one replica sweeps per interval.
        - Bounded chunked deletes so a sweep is a known workload.
        - ``max_rows`` cap per sweep; backlog drains over intervals.
        - Non-Postgres (SQLite) engines skip the lock and run directly.
        - Returns rows removed, or None when another replica holds the lock.
        """
        if self._engine.dialect.name != "postgresql":
            return self.prune_checkpoints(
                older_than,
                batch_size=batch_size,
                max_rows=max_rows,
            )
        with self._sessions() as session:
            won = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar()
            if not won:
                session.rollback()
                return None
            deleted = self._delete_chunks_checkpoints(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted

    def prune_audit_events(
        self,
        older_than: datetime,
        *,
        batch_size: int = DEFAULT_AUDIT_EVENTS_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_AUDIT_EVENTS_PRUNE_MAX_ROWS,
    ) -> int:
        """Delete expired audit events older than ``older_than``.

        90-day retention window for audit trail boundedness.
        Deferred pending compliance decision (see retention proposal).
        Mirrors the idempotency ledger ``prune`` pattern.
        """
        with self._sessions() as session:
            deleted = self._delete_chunks_audit_events(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
            session.commit()
            return deleted

    def _delete_chunks_audit_events(
        self,
        session: Session,
        older_than: datetime,
        *,
        batch_size: int,
        max_rows: int,
    ) -> int:
        """Delete expired audit events in bounded chunks.

        Mirrors ``_delete_chunks`` but targets AuditEventRecord and uses timestamp.
        """
        deleted = 0
        while deleted < max_rows:
            limit = min(batch_size, max_rows - deleted)
            result = cast(
                CursorResult[Any],
                session.execute(audit_events_prune_statement(older_than, limit=limit)),
            )
            chunk = int(result.rowcount)
            deleted += chunk
            if chunk < limit:
                break
        return deleted

    def try_prune_audit_events(
        self,
        older_than: datetime,
        *,
        lock_key: int = 0x1D3E_0004,
        batch_size: int = DEFAULT_AUDIT_EVENTS_PRUNE_BATCH_SIZE,
        max_rows: int = DEFAULT_AUDIT_EVENTS_PRUNE_MAX_ROWS,
    ) -> int | None:
        """Prune expired audit events older than ``older_than``.

        90-day retention window for audit trail boundedness.
        Advisory lock so only one replica sweeps per interval.
        Bounded chunked deletes so a sweep is a known workload.
        ``max_rows`` cap per sweep; backlog drains over intervals.
        Non-Postgres (SQLite) engines skip the lock and run directly.
        Returns rows removed, or None when another replica holds the lock.
        """
        if self._engine.dialect.name != "postgresql":
            return self.prune_audit_events(
                older_than,
                batch_size=batch_size,
                max_rows=max_rows,
            )
        with self._sessions() as session:
            won = session.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar()
            if not won:
                session.rollback()
                return None
            deleted = self._delete_chunks_audit_events(
                session, older_than, batch_size=batch_size, max_rows=max_rows
            )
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
