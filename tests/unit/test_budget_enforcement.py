"""Budget configuration and accounting beyond the model/engine unit suites.

Covers the envelope-to-``BudgetConfig`` mapping across every dimension and the
usage ledger the engine keeps while granting reservations. Limits, immutability,
termination vocabulary, and the exhaustion matrix are asserted in
``test_budget_model.py`` and ``test_budget_engine.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from casefile.budget.engine import BudgetEngine, ReserveKind
from casefile.budget.envelope import BudgetEnvelope
from casefile.budget.usage import BudgetUsage
from casefile.config import BudgetConfig
from casefile.models.persistence import get_engine, get_session_factory, init_db
from casefile.workflow.context import FixedClock


def _engine(
    tmp_path: Path,
    envelope: BudgetEnvelope | None = None,
    name: str = "enforcement.db",
) -> BudgetEngine:
    engine = get_engine(f"sqlite:///{tmp_path / name}")
    init_db(engine)
    clock = FixedClock(datetime.now(UTC))
    budget_engine = BudgetEngine(
        uuid4(),
        envelope or BudgetEnvelope(),
        BudgetUsage(wall_start=clock.now()),
        clock,
        get_session_factory(engine),
    )
    budget_engine.start_run()
    return budget_engine


class TestEnvelopeFromAppConfig:
    """Config values must reach every dimension, not just the visible few."""

    def test_from_app_config_copies_every_budget_dimension(self) -> None:
        config = BudgetConfig(
            max_input_tokens=1_000,
            max_output_tokens=500,
            max_total_tokens=2_000,
            max_cost_usd=Decimal("3.50"),
            max_steps=12,
            max_execution_time_seconds=90,
            max_rework_cycles=1,
        )

        envelope = BudgetEnvelope.from_app_config(config)

        assert envelope.max_input_tokens == 1_000
        assert envelope.max_output_tokens == 500
        assert envelope.max_total_tokens == 2_000
        assert envelope.max_cost_usd == Decimal("3.50")
        assert envelope.max_steps == 12
        assert envelope.max_agent_steps == 12
        assert envelope.max_wall_clock_seconds == 90
        assert envelope.max_rework_cycles == 1


class TestBudgetUsageLedger:
    """Counter semantics the model defaults do not exercise."""

    def test_assignment_validation_rejects_negative_counters(self) -> None:
        usage = BudgetUsage()

        with pytest.raises(ValidationError):
            usage.tool_calls = -1

    def test_elapsed_seconds_is_exact_and_never_negative(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        usage = BudgetUsage(wall_start=start)

        assert usage.elapsed_seconds(start) == 0
        assert usage.elapsed_seconds(datetime(2026, 1, 1, 0, 0, 30, tzinfo=UTC)) == 30


class TestEngineAccounting:
    """The engine must keep its usage ledger in step with each grant."""

    def test_granted_reservations_increment_usage(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_tool_calls=3))

        engine.pre_step(ReserveKind.TOOL_CALL)
        engine.pre_step(ReserveKind.TOOL_CALL)

        assert engine.usage.tool_calls == 2

    def test_token_reservation_records_usage(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_total_tokens=100))

        engine.reserve_tokens(60, 0)

        assert engine.usage.input_tokens == 60
        assert engine.usage.total_tokens == 60

    def test_denial_in_one_dimension_does_not_block_another(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_steps=1, max_tool_calls=10))

        assert engine.pre_step(ReserveKind.WORKFLOW_STEP).granted is True
        assert engine.pre_step(ReserveKind.WORKFLOW_STEP).granted is False
        # Until the run is latched, other dimensions still reserve.
        assert engine.pre_step(ReserveKind.TOOL_CALL).granted is True

    def test_engine_is_not_terminated_before_exhaustion(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_tool_calls=1))

        assert engine.is_terminated() is None

        engine.pre_step(ReserveKind.TOOL_CALL)

        assert engine.is_terminated() is None
