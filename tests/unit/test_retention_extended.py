"""Unit Tests: retention for tool_invocations, checkpoints, and audit_events.

Proves each sweep deletes only rows past the retention window, reports how many
it removed, honors the row cap, and that finished-runs-only filtering works for
tool_invocations.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event

from casefile.checkpoint.ledger import (
    DEFAULT_AUDIT_EVENTS_PRUNE_BATCH_SIZE,
    DEFAULT_AUDIT_EVENTS_PRUNE_MAX_ROWS,
    DEFAULT_CHECKPOINT_PRUNE_BATCH_SIZE,
    DEFAULT_CHECKPOINT_PRUNE_MAX_ROWS,
    DEFAULT_TOOL_INVOCATION_PRUNE_BATCH_SIZE,
    DEFAULT_TOOL_INVOCATION_PRUNE_MAX_ROWS,
    IdempotencyLedger,
    audit_events_prune_statement,
    checkpoint_prune_statement,
    tool_invocation_prune_statement,
)
from casefile.models.persistence import (
    AuditEventRecord,
    CheckpointRow,
    RetentionAuditRecord,
    ToolInvocationRecord,
    get_engine,
    get_session_factory,
    init_db,
)
from casefile.utils import replica_id

pytestmark = pytest.mark.unit


def _engine(tmp_path: Path) -> Engine:
    engine = get_engine(f"sqlite:///{tmp_path / 'retention.db'}")
    init_db(engine)
    return engine


def _hours_ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


# ---------------------------------------------------------------------------
# Helpers to insert rows with a chosen age
# ---------------------------------------------------------------------------


def _insert_tool_invocation(
    engine: Engine,
    key: str,
    started_at: datetime,
    finished_at: datetime | None = None,
) -> None:
    """Write a tool invocation with a chosen age."""
    with get_session_factory(engine)() as session:
        session.add(
            ToolInvocationRecord(
                tool_invocation_id=key,
                tool_name="test_tool",
                tool_version="1.0.0",
                claim_id="claim-1",
                workflow_run_id="run-1",
                execution_id="exec-1",
                correlation_id="corr-1",
                requesting_agent="investigator",
                status="COMPLETED",
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=100,
            )
        )
        session.commit()


_checkpoint_seq = 0


def _insert_checkpoint(
    engine: Engine,
    key: str,
    created_at: datetime,
    terminal_reason: str | None = None,
) -> None:
    """Write a checkpoint with a chosen age."""
    global _checkpoint_seq
    _checkpoint_seq += 1
    seq = _checkpoint_seq
    with get_session_factory(engine)() as session:
        session.add(
            CheckpointRow(
                checkpoint_id=key,
                workflow_run_id="run-1",
                claim_id="claim-1",
                sequence_no=seq,
                state="COMPLETED",
                kind="FINAL",
                snapshot_json="{}",
                recorded_tools_json="[]",
                recorded_agents_json="[]",
                path_json="[]",
                correlation_id="corr-1",
                created_at=created_at,
                checksum="abc123",
                terminal_reason=terminal_reason,
            )
        )
        session.commit()


def _insert_audit_event(
    engine: Engine,
    key: str,
    timestamp: datetime,
) -> None:
    """Write an audit event with a chosen age."""
    with get_session_factory(engine)() as session:
        session.add(
            AuditEventRecord(
                event_id=key,
                workflow_run_id="run-1",
                claim_id="claim-1",
                trace_id="trace-1",
                event_type="TEST",
                timestamp=timestamp,
                actor_type="system",
                actor_id="agent",
                action="test_action",
                correlation_id="corr-1",
            )
        )
        session.commit()


# ---------------------------------------------------------------------------
# Tool invocations retention
# ---------------------------------------------------------------------------


class TestToolInvocationRetentionWindow:
    """The sweep deletes the expired tail and nothing else."""

    def test_deletes_only_finished_runs_past_ttl(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        finished_old = _hours_ago(100)
        _insert_tool_invocation(engine, "finished-old", finished_old, finished_old)
        _insert_tool_invocation(engine, "fresh", _hours_ago(1), _hours_ago(1))
        # In-progress invocation (finished_at=None) should NOT be deleted.
        _insert_tool_invocation(engine, "in-progress", _hours_ago(100), None)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_tool_invocations(_hours_ago(90))

        assert deleted == 1
        with get_session_factory(engine)() as session:
            ids = [r.tool_invocation_id for r in session.query(ToolInvocationRecord).all()]
        assert "finished-old" not in ids
        assert "fresh" in ids
        assert "in-progress" in ids

    def test_does_not_delete_unfinished_runs(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_tool_invocation(engine, "in-progress", _hours_ago(100), None)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_tool_invocations(_hours_ago(90))

        assert deleted == 0
        with get_session_factory(engine)() as session:
            ids = [r.tool_invocation_id for r in session.query(ToolInvocationRecord).all()]
        assert "in-progress" in ids


class TestToolInvocationChunkedPrune:
    """A large backlog drains in bounded chunks, not one unbounded burst."""

    def test_stops_at_the_row_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(7):
            ts = _hours_ago(100)
            _insert_tool_invocation(engine, f"old-{index}", ts, ts)

        ledger = IdempotencyLedger(engine)
        assert ledger.prune_tool_invocations(_hours_ago(90), batch_size=2, max_rows=4) == 4

        with get_session_factory(engine)() as session:
            remaining = session.query(ToolInvocationRecord).count()
        assert remaining == 3

        assert ledger.prune_tool_invocations(_hours_ago(90), batch_size=2, max_rows=4) == 3

    def test_try_prune_honors_the_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(5):
            ts = _hours_ago(100)
            _insert_tool_invocation(engine, f"old-{index}", ts, ts)

        ledger = IdempotencyLedger(engine)
        assert (
            ledger.try_prune_tool_invocations(
                _hours_ago(90),
                batch_size=2,
                max_rows=3,
            )
            == 3
        )

    def test_non_postgres_engine_prunes_without_a_lock(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        ts = _hours_ago(100)
        _insert_tool_invocation(engine, "expired", ts, ts)

        pruned = IdempotencyLedger(engine).try_prune_tool_invocations(_hours_ago(90))
        assert pruned == 1


# ---------------------------------------------------------------------------
# Checkpoints retention
# ---------------------------------------------------------------------------


class TestCheckpointRetentionWindow:
    """The sweep deletes the expired tail and nothing else."""

    def test_deletes_only_expired_non_terminal(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        # Create 6 expired non-terminal checkpoints (keep-last-N=5 keeps the 5 newest).
        for i in range(6):
            _insert_checkpoint(engine, f"expired-{i}", _hours_ago(100 + i))
        _insert_checkpoint(engine, "fresh", _hours_ago(1))
        # Terminal checkpoint for a finished run should NOT be deleted.
        _insert_checkpoint(engine, "terminal", _hours_ago(100), terminal_reason="COMPLETED")

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_checkpoints(_hours_ago(90))

        # 3 oldest expired non-terminal beyond top-5 are deleted.
        assert deleted == 3
        with get_session_factory(engine)() as session:
            ids = [r.checkpoint_id for r in session.query(CheckpointRow).all()]
        assert "fresh" in ids
        assert "terminal" in ids

    def test_does_not_delete_terminal_checkpoints(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_checkpoint(engine, "terminal", _hours_ago(100), terminal_reason="COMPLETED")

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_checkpoints(_hours_ago(90))

        assert deleted == 0
        with get_session_factory(engine)() as session:
            ids = [r.checkpoint_id for r in session.query(CheckpointRow).all()]
        assert "terminal" in ids


class TestCheckpointChunkedPrune:
    """A large backlog drains in bounded chunks, not one unbounded burst."""

    def test_stops_at_the_row_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        # Create 12 checkpoints so at least 7 are beyond the top-5 keep window.
        for index in range(12):
            _insert_checkpoint(engine, f"old-{index}", _hours_ago(100 + index))

        ledger = IdempotencyLedger(engine)
        assert ledger.prune_checkpoints(_hours_ago(90), batch_size=2, max_rows=4) == 4

        with get_session_factory(engine)() as session:
            remaining = session.query(CheckpointRow).count()
        assert remaining == 8

    def test_try_prune_honors_the_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(10):
            _insert_checkpoint(engine, f"old-{index}", _hours_ago(100 + index))

        ledger = IdempotencyLedger(engine)
        assert (
            ledger.try_prune_checkpoints(
                _hours_ago(90),
                batch_size=2,
                max_rows=3,
            )
            == 3
        )

    def test_non_postgres_engine_prunes_without_a_lock(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(6):
            _insert_checkpoint(engine, f"expired-{index}", _hours_ago(100 + index))

        pruned = IdempotencyLedger(engine).try_prune_checkpoints(_hours_ago(90))
        assert pruned == 1


# ---------------------------------------------------------------------------
# Audit events retention
# ---------------------------------------------------------------------------


class TestAuditEventRetentionWindow:
    """The sweep deletes the expired tail and nothing else."""

    def test_deletes_only_expired_events(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_audit_event(engine, "expired", _hours_ago(100))
        _insert_audit_event(engine, "fresh", _hours_ago(1))

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_audit_events(_hours_ago(90))

        assert deleted == 1
        with get_session_factory(engine)() as session:
            ids = [r.event_id for r in session.query(AuditEventRecord).all()]
        assert "expired" not in ids
        assert "fresh" in ids


class TestAuditEventChunkedPrune:
    """A large backlog drains in bounded chunks, not one unbounded burst."""

    def test_stops_at_the_row_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(7):
            _insert_audit_event(engine, f"old-{index}", _hours_ago(100))

        ledger = IdempotencyLedger(engine)
        assert ledger.prune_audit_events(_hours_ago(90), batch_size=2, max_rows=4) == 4

        with get_session_factory(engine)() as session:
            remaining = session.query(AuditEventRecord).count()
        assert remaining == 3

    def test_try_prune_honors_the_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(5):
            _insert_audit_event(engine, f"old-{index}", _hours_ago(100))

        ledger = IdempotencyLedger(engine)
        assert (
            ledger.try_prune_audit_events(
                _hours_ago(90),
                batch_size=2,
                max_rows=3,
            )
            == 3
        )

    def test_non_postgres_engine_prunes_without_a_lock(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_audit_event(engine, "expired", _hours_ago(100))

        pruned = IdempotencyLedger(engine).try_prune_audit_events(_hours_ago(90))
        assert pruned == 1


class TestPruneStatement:
    """The Postgres plan test explains the prune statement; this pins what runs."""

    def test_tool_invocation_sweep_executes_the_explained_statement(
        self, tmp_path: Path
    ) -> None:
        engine = _engine(tmp_path)
        ts = _hours_ago(100)
        _insert_tool_invocation(engine, "expired", ts, ts)
        cutoff = _hours_ago(90)
        executed: list[str] = []

        def _capture(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            executed.append(statement)

        event.listen(engine, "before_cursor_execute", _capture)
        try:
            assert IdempotencyLedger(engine).prune_tool_invocations(cutoff) == 1
        finally:
            event.remove(engine, "before_cursor_execute", _capture)

        expected = str(tool_invocation_prune_statement(cutoff).compile(dialect=engine.dialect))
        assert executed[0] == expected
        assert any("retention_audit_events" in s for s in executed)

    def test_checkpoint_sweep_executes_the_explained_statement(
        self, tmp_path: Path
    ) -> None:
        engine = _engine(tmp_path)
        for index in range(6):
            _insert_checkpoint(engine, f"expired-{index}", _hours_ago(100 + index))
        cutoff = _hours_ago(90)
        executed: list[str] = []

        def _capture(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            executed.append(statement)

        event.listen(engine, "before_cursor_execute", _capture)
        try:
            assert IdempotencyLedger(engine).prune_checkpoints(cutoff) == 1
        finally:
            event.remove(engine, "before_cursor_execute", _capture)

        expected = str(checkpoint_prune_statement(cutoff).compile(dialect=engine.dialect))
        assert executed[0] == expected
        assert any("retention_audit_events" in s for s in executed)

    def test_audit_event_sweep_executes_the_explained_statement(
        self, tmp_path: Path
    ) -> None:
        engine = _engine(tmp_path)
        _insert_audit_event(engine, "expired", _hours_ago(100))
        cutoff = _hours_ago(90)
        executed: list[str] = []

        def _capture(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            executed.append(statement)

        event.listen(engine, "before_cursor_execute", _capture)
        try:
            assert IdempotencyLedger(engine).prune_audit_events(cutoff) == 1
        finally:
            event.remove(engine, "before_cursor_execute", _capture)

        expected = str(audit_events_prune_statement(cutoff).compile(dialect=engine.dialect))
        assert executed[0] == expected
        assert any("retention_audit_events" in s for s in executed)


# ---------------------------------------------------------------------------
# Retention audit trail
# ---------------------------------------------------------------------------


class TestRetentionAuditTrail:
    """Every sweep writes an immutable audit row with the right fields."""

    def test_tool_invocation_sweep_writes_audit_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-audit")
        engine = _engine(tmp_path)
        ts = _hours_ago(100)
        _insert_tool_invocation(engine, "expired", ts, ts)
        cutoff = _hours_ago(90)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_tool_invocations(cutoff)

        assert deleted == 1
        with get_session_factory(engine)() as session:
            rows = session.query(RetentionAuditRecord).all()
        assert len(rows) == 1
        audit = rows[0]
        assert audit.target == "tool_invocations"
        assert audit.rows_deleted == 1
        assert audit.cutoff.replace(tzinfo=UTC) == cutoff
        assert audit.replica_id == "replica-audit"

    def test_checkpoint_sweep_writes_audit_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-audit")
        engine = _engine(tmp_path)
        for i in range(6):
            _insert_checkpoint(engine, f"expired-{i}", _hours_ago(100 + i))
        cutoff = _hours_ago(90)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_checkpoints(cutoff)

        assert deleted == 1
        with get_session_factory(engine)() as session:
            rows = session.query(RetentionAuditRecord).all()
        assert len(rows) == 1
        audit = rows[0]
        assert audit.target == "checkpoints"
        assert audit.rows_deleted == deleted
        assert audit.cutoff.replace(tzinfo=UTC) == cutoff
        assert audit.replica_id == replica_id()

    def test_audit_event_sweep_writes_audit_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-audit")
        engine = _engine(tmp_path)
        _insert_audit_event(engine, "expired", _hours_ago(100))
        cutoff = _hours_ago(90)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.prune_audit_events(cutoff)

        assert deleted == 1
        with get_session_factory(engine)() as session:
            rows = session.query(RetentionAuditRecord).all()
        assert len(rows) == 1
        audit = rows[0]
        assert audit.target == "audit_events"
        assert audit.rows_deleted == 1
        assert audit.cutoff.replace(tzinfo=UTC) == cutoff
        assert audit.replica_id == "replica-audit"

    def test_try_prune_writes_audit_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-try")
        engine = _engine(tmp_path)
        ts = _hours_ago(100)
        _insert_tool_invocation(engine, "expired", ts, ts)
        cutoff = _hours_ago(90)

        ledger = IdempotencyLedger(engine)
        deleted = ledger.try_prune_tool_invocations(cutoff)

        assert deleted == 1
        with get_session_factory(engine)() as session:
            rows = session.query(RetentionAuditRecord).all()
        assert len(rows) == 1
        audit = rows[0]
        assert audit.target == "tool_invocations"
        assert audit.rows_deleted == deleted
        assert audit.cutoff.replace(tzinfo=UTC) == cutoff
        assert audit.replica_id == "replica-try"
