"""Unit Tests: idempotency ledger retention, pruning and its counters.

The ledger keeps one row per keyed mutation, so these prove the sweep deletes
only claims past the retention window, reports how many it removed, and that
replays, conflicts and pruned rows are counted so ledger growth is observable.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, event

from casefile.api.idempotency import (
    CONFLICTS_METRIC,
    LEDGER_OLDEST_AGE_METRIC,
    LEDGER_ROWS_METRIC,
    PRUNE_SWEEPS_METRIC,
    PRUNED_METRIC,
    REPLAYS_METRIC,
    IdempotencyStore,
)
from casefile.api.maintenance import IdempotencyPruner
from casefile.utils import replica_id
from casefile.checkpoint.ledger import (
    PRUNE_ADVISORY_LOCK_KEY,
    IdempotencyLedger,
    prune_statement,
)
from casefile.models.persistence import (
    IdempotencyRecord,
    get_engine,
    get_session_factory,
    init_db,
)

pytestmark = pytest.mark.unit


def _engine(tmp_path: Path) -> Engine:
    engine = get_engine(f"sqlite:///{tmp_path / 'retention.db'}")
    init_db(engine)
    return engine


def _insert_claim(engine: Engine, key: str, created_at: datetime) -> None:
    """Write a claim with a chosen age (the ledger never backdates its own rows)."""
    with get_session_factory(engine)() as session:
        session.add(
            IdempotencyRecord(
                idempotency_key=key,
                workflow_run_id="",
                execution_id=None,
                sequence_no=0,
                result_kind="idempotency",
                result_ref="hash",
                response_data="{}",
                created_at=created_at,
            )
        )
        session.commit()


def _hours_ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


def _record_payload() -> dict[str, str]:
    return {"policy_number": "POL-1"}


class TestRetentionWindow:
    """The sweep deletes the expired tail and nothing else."""

    def test_deletes_only_claims_past_ttl(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(73))
        _insert_claim(engine, "fresh", _hours_ago(1))
        store = IdempotencyStore(engine)

        assert store.prune_expired() == 1

        ledger = IdempotencyLedger(engine)
        assert ledger.is_claimed("expired") is False
        assert ledger.is_claimed("fresh") is True

    def test_default_window_matches_documented_ttl(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "just-inside", _hours_ago(IdempotencyStore.TTL_HOURS - 1))
        store = IdempotencyStore(engine)

        assert store.ttl_hours == IdempotencyStore.TTL_HOURS == 72
        assert store.prune_expired() == 0

    def test_honors_configured_ttl(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "two-hours-old", _hours_ago(2))
        store = IdempotencyStore(engine, ttl_hours=1)

        assert store.prune_expired() == 1
        assert IdempotencyLedger(engine).is_claimed("two-hours-old") is False

    def test_accepts_injected_clock(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "old", _hours_ago(2))
        store = IdempotencyStore(engine, ttl_hours=1)

        # A clock inside the window keeps the claim; the real clock expires it.
        assert store.prune_expired(now=datetime.now(UTC) - timedelta(hours=2)) == 0
        assert store.prune_expired() == 1

    def test_records_pruned_row_count(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "old-1", _hours_ago(100))
        _insert_claim(engine, "old-2", _hours_ago(80))
        store = IdempotencyStore(engine)

        assert store.prune_expired() == 2
        assert store.meters.total(PRUNED_METRIC) == 2.0
        # A second sweep over an already-pruned ledger adds nothing.
        assert store.prune_expired() == 0
        assert store.meters.total(PRUNED_METRIC) == 2.0

    def test_pruned_key_is_claimable_again(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        store = IdempotencyStore(engine)
        store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})

        # Inside the window the claim still replays.
        assert store.prune_expired() == 0
        store.prune_expired(now=datetime.now(UTC) + timedelta(hours=73))
        # Past retention the key is free, so a retry is a new request.
        assert IdempotencyLedger(engine).is_claimed("k1") is False


class TestLedgerCounters:
    """Replays and conflicts are counted so duplicate traffic is visible."""

    def test_replay_is_counted(self, tmp_path: Path) -> None:
        store = IdempotencyStore(_engine(tmp_path))
        store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})

        cached = store.check("k1", _record_payload())

        assert cached is not None
        assert store.meters.total(REPLAYS_METRIC) == 1.0
        assert store.meters.total(CONFLICTS_METRIC) == 0.0

    def test_conflicting_payload_is_counted(self, tmp_path: Path) -> None:
        store = IdempotencyStore(_engine(tmp_path))
        store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})

        with pytest.raises(HTTPException) as conflict:
            store.check("k1", {"policy_number": "POL-2"})

        assert conflict.value.status_code == 409
        assert store.meters.total(CONFLICTS_METRIC, {"reason": "payload_mismatch"}) == 1.0
        assert store.meters.total(REPLAYS_METRIC) == 0.0

    def test_duplicate_claim_is_counted(self, tmp_path: Path) -> None:
        store = IdempotencyStore(_engine(tmp_path))
        store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})

        with pytest.raises(HTTPException) as conflict:
            store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})

        assert conflict.value.status_code == 409
        assert store.meters.total(CONFLICTS_METRIC, {"reason": "duplicate_claim"}) == 1.0

    def test_claim_without_replayable_body_is_counted(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        store = IdempotencyStore(engine)
        store.record("k1", _record_payload(), 201, {"workflow_run_id": "run-1"})
        with get_session_factory(engine)() as session:
            row = session.get(IdempotencyRecord, "k1")
            assert row is not None
            row.response_data = None
            session.commit()

        with pytest.raises(HTTPException):
            store.check("k1", _record_payload())

        assert store.meters.total(CONFLICTS_METRIC, {"reason": "no_response_body"}) == 1.0


class TestChunkedPrune:
    """A large backlog drains in bounded chunks, not one unbounded burst."""

    def test_deletes_in_batches_until_drained(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(5):
            _insert_claim(engine, f"old-{index}", _hours_ago(100 + index))
        deletes: list[str] = []

        def _capture(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            if statement.lstrip().upper().startswith("DELETE"):
                deletes.append(statement)

        ledger = IdempotencyLedger(engine)
        event.listen(engine, "before_cursor_execute", _capture)
        try:
            deleted = ledger.prune(_hours_ago(72), batch_size=2, max_rows=100)
        finally:
            event.remove(engine, "before_cursor_execute", _capture)

        # 2 + 2 + 1: the last short batch proves the tail is empty.
        assert deleted == 5
        assert len(deletes) == 3
        assert ledger.stats()[0] == 0

    def test_stops_at_the_row_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(7):
            _insert_claim(engine, f"old-{index}", _hours_ago(100))
        ledger = IdempotencyLedger(engine)

        assert ledger.prune(_hours_ago(72), batch_size=2, max_rows=4) == 4
        assert ledger.stats()[0] == 3

        # Nothing is lost by the cap: the rest goes on the next sweep.
        assert ledger.prune(_hours_ago(72), batch_size=2, max_rows=4) == 3
        assert ledger.stats()[0] == 0

    def test_cap_smaller_than_one_batch_deletes_only_the_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(7):
            _insert_claim(engine, f"old-{index}", _hours_ago(100))
        ledger = IdempotencyLedger(engine)

        assert ledger.prune(_hours_ago(72), batch_size=100, max_rows=3) == 3
        assert ledger.stats()[0] == 4

    def test_try_prune_honors_the_cap(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        for index in range(5):
            _insert_claim(engine, f"old-{index}", _hours_ago(100))
        ledger = IdempotencyLedger(engine)

        assert (
            ledger.try_prune(
                _hours_ago(72),
                lock_key=PRUNE_ADVISORY_LOCK_KEY,
                batch_size=2,
                max_rows=3,
            )
            == 3
        )
        assert ledger.stats()[0] == 2


class TestPruneStatement:
    """The Postgres plan test explains ``prune_statement``; this pins what runs."""

    def test_sweep_executes_the_explained_statement(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        cutoff = _hours_ago(72)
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
            assert IdempotencyLedger(engine).prune(cutoff) == 1
        finally:
            event.remove(engine, "before_cursor_execute", _capture)

        # If the sweep stopped using the shared construct, the plan test would be
        # explaining a statement nothing runs.
        expected = str(prune_statement(cutoff).compile(dialect=engine.dialect))
        assert executed[0] == expected
        assert any("retention_audit_events" in s for s in executed)


class TestPruneLock:
    """Only one replica prunes per interval (the Postgres path is in
    tests/integration/test_idempotency_prune_lock.py)."""

    def test_non_postgres_engine_prunes_without_a_lock(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))

        pruned = IdempotencyLedger(engine).try_prune(
            _hours_ago(72), lock_key=PRUNE_ADVISORY_LOCK_KEY
        )

        # SQLite has no advisory locks and one writer, so it must still prune.
        assert pruned == 1

    def test_sweep_skips_when_another_replica_holds_the_lock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        monkeypatch.setattr(IdempotencyLedger, "try_prune", lambda *a, **k: None)

        store = IdempotencyStore(engine)

        # A skipped sweep is a no-op, not a zero-row prune, and nothing is lost.
        assert store.prune_expired() == 0
        assert store.meters.total(PRUNED_METRIC) == 0.0
        assert IdempotencyLedger(engine).is_claimed("expired") is True


class TestRetentionObservability:
    """Gauges show the ledger stays bounded; the sweep counter shows who pruned."""

    def test_gauges_report_remaining_rows_and_oldest_age(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        _insert_claim(engine, "fresh", _hours_ago(2))
        store = IdempotencyStore(engine)

        assert store.prune_expired() == 1

        # The expired row is gone, so size and age agree with what remains: a
        # deletion that reported success but freed nothing would show here.
        assert store.meters.gauge(LEDGER_ROWS_METRIC) == 1.0
        oldest_age = store.meters.gauge(LEDGER_OLDEST_AGE_METRIC)
        assert oldest_age is not None
        assert 7200 <= oldest_age < 7300

    def test_empty_ledger_reports_zero_size_and_age(self, tmp_path: Path) -> None:
        store = IdempotencyStore(_engine(tmp_path))

        assert store.prune_expired() == 0

        assert store.meters.gauge(LEDGER_ROWS_METRIC) == 0.0
        assert store.meters.gauge(LEDGER_OLDEST_AGE_METRIC) == 0.0

    def test_sweep_is_labelled_by_outcome_and_replica(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-b")
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        store = IdempotencyStore(engine)

        assert store.prune_expired() == 1
        assert (
            store.meters.total(PRUNE_SWEEPS_METRIC, {"outcome": "ok", "replica": "replica-b"})
            == 1.0
        )
        assert store.meters.total(PRUNED_METRIC, {"replica": "replica-b"}) == 1.0

        # A sweep that found nothing is still an ``ok`` sweep, and the pruned
        # counter stays put, so "sweeping but never deleting" is visible.
        assert store.prune_expired() == 0
        assert (
            store.meters.total(PRUNE_SWEEPS_METRIC, {"outcome": "ok", "replica": "replica-b"})
            == 2.0
        )
        assert store.meters.total(PRUNED_METRIC, {"replica": "replica-b"}) == 1.0
        # Exactly one outcome per sweep: no sweep counts as two.
        assert store.meters.total(PRUNE_SWEEPS_METRIC) == 2.0

    def test_skipped_sweep_is_counted_and_still_samples_the_ledger(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        monkeypatch.setattr(IdempotencyLedger, "try_prune", lambda *a, **k: None)
        store = IdempotencyStore(engine)

        assert store.prune_expired() == 0

        assert (
            store.meters.total(PRUNE_SWEEPS_METRIC, {"outcome": "skipped", "replica": replica_id()})
            == 1.0
        )
        assert store.meters.total(PRUNED_METRIC) == 0.0
        # Another replica may hold the lock, but the ledger is still visible.
        assert store.meters.gauge(LEDGER_ROWS_METRIC) == 1.0

    def test_failed_sweep_is_counted_then_raised(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-c")
        store = IdempotencyStore(_engine(tmp_path))
        pruner = IdempotencyPruner(store, interval_seconds=3600)

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise RuntimeError("database is locked")

        monkeypatch.setattr(store, "prune_expired", _boom)

        with pytest.raises(RuntimeError, match="locked"):
            pruner.run_once()

        assert (
            store.meters.total(PRUNE_SWEEPS_METRIC, {"outcome": "failed", "replica": "replica-c"})
            == 1.0
        )

    def test_sweep_that_raises_after_deleting_counts_only_failed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_REPLICA_ID", "replica-d")
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        store = IdempotencyStore(engine)
        pruner = IdempotencyPruner(store, interval_seconds=3600)

        def _boom() -> float:
            raise RuntimeError("database is locked")

        # The delete wins, the sampling after it does not.
        monkeypatch.setattr(store, "sample_ledger", _boom)

        with pytest.raises(RuntimeError, match="locked"):
            pruner.run_once()

        assert (
            store.meters.total(PRUNE_SWEEPS_METRIC, {"outcome": "failed", "replica": "replica-d"})
            == 1.0
        )
        assert store.meters.total(PRUNE_SWEEPS_METRIC) == 1.0


class TestScheduledPruner:
    """The sweep is driven by a schedule, not by request handlers."""

    def test_run_once_prunes_expired_claims(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        store = IdempotencyStore(engine)
        pruner = IdempotencyPruner(store, interval_seconds=3600)

        assert pruner.run_once() == 1
        assert IdempotencyLedger(engine).is_claimed("expired") is False
        assert store.meters.total(PRUNED_METRIC) == 1.0

    async def test_loop_prunes_on_its_interval(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)
        _insert_claim(engine, "expired", _hours_ago(200))
        store = IdempotencyStore(engine)
        pruner = IdempotencyPruner(store, interval_seconds=0.01)

        task = pruner.start()
        try:
            for _ in range(100):
                if not IdempotencyLedger(engine).is_claimed("expired"):
                    break
                await asyncio.sleep(0.02)
            assert IdempotencyLedger(engine).is_claimed("expired") is False
            assert store.meters.total(PRUNED_METRIC) >= 1.0
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    async def test_app_lifespan_starts_and_stops_the_sweep(self, tmp_path: Path) -> None:
        from casefile.api.app import create_app
        from casefile.config import AppConfig, IdempotencyConfig

        app = create_app(
            engine=_engine(tmp_path),
            config=AppConfig(
                environment="test",
                idempotency=IdempotencyConfig(prune_enabled=True, prune_interval_seconds=600),
            ),
        )
        async with app.router.lifespan_context(app):
            assert "idempotency-ledger-prune" in {t.get_name() for t in asyncio.all_tasks()}
        assert "idempotency-ledger-prune" not in {t.get_name() for t in asyncio.all_tasks()}

    async def test_loop_survives_a_failing_sweep(self, tmp_path: Path) -> None:
        class _FailingStore(IdempotencyStore):
            attempts = 0

            def prune_expired(self, *, now: datetime | None = None) -> int:
                type(self).attempts += 1
                raise RuntimeError("database is locked")

        pruner = IdempotencyPruner(_FailingStore(_engine(tmp_path)), interval_seconds=0.01)
        task = pruner.start()
        try:
            await asyncio.sleep(0.15)
            assert _FailingStore.attempts >= 2  # a failure did not end the schedule
            assert not task.done()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
