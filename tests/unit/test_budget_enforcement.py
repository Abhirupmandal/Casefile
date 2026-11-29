"""Budget enforcement: envelope immutability, usage accounting, engine gates.

Covers the real contracts in ``casefile.budget`` — ``BudgetEnvelope`` (frozen
limits captured at run start), ``BudgetUsage`` (validated counters) and
``BudgetEngine`` (durable reservation per dimension, fail-closed on exhaustion).
Exhaustion-matrix coverage lives in ``test_budget_engine.py``.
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
from casefile.budget.termination import BudgetTermination
from casefile.budget.usage import BudgetUsage
from casefile.config import BudgetConfig
from casefile.models.contracts import WorkflowState
from casefile.models.persistence import get_engine, get_session_factory, init_db
from casefile.storage.errors import PersistenceError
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


class TestBudgetEnvelope:
    """The immutable per-run limit contract."""

    def test_defaults_are_finite_and_explicit(self) -> None:
        envelope = BudgetEnvelope()

        assert envelope.max_steps == 50
        assert envelope.max_tool_calls == 100
        assert envelope.max_cost_usd == Decimal("5.00")

    def test_limits_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            BudgetEnvelope(max_steps=-1)

        with pytest.raises(ValidationError):
            BudgetEnvelope(max_cost_usd=Decimal("-0.01"))

    def test_zero_is_a_valid_explicit_limit(self) -> None:
        assert BudgetEnvelope(max_rework_cycles=0).max_rework_cycles == 0

    def test_envelope_is_frozen(self) -> None:
        envelope = BudgetEnvelope()

        with pytest.raises(ValidationError):
            envelope.max_steps = 1000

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


class TestBudgetUsage:
    """Consumed counters, validated on assignment."""

    def test_counters_start_at_zero(self) -> None:
        usage = BudgetUsage()

        assert usage.steps == 0
        assert usage.tool_calls == 0
        assert usage.cost_usd == Decimal("0.00")

    def test_counters_reject_negative_values(self) -> None:
        with pytest.raises(ValidationError):
            BudgetUsage(steps=-1)

        usage = BudgetUsage()
        with pytest.raises(ValidationError):
            usage.tool_calls = -1

    def test_totalize_tokens_sums_input_and_output(self) -> None:
        usage = BudgetUsage(input_tokens=120, output_tokens=30)

        usage.totalize_tokens()

        assert usage.total_tokens == 150

    def test_elapsed_seconds_never_goes_negative(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        usage = BudgetUsage(wall_start=start)

        assert usage.elapsed_seconds(start) == 0
        assert usage.elapsed_seconds(datetime(2026, 1, 1, 0, 0, 30, tzinfo=UTC)) == 30


class TestBudgetEngineGates:
    """Each gate reserves durably and fails closed at the limit."""

    def test_reservations_grant_until_the_limit_then_deny(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_tool_calls=2))

        first = engine.pre_step(ReserveKind.TOOL_CALL)
        second = engine.pre_step(ReserveKind.TOOL_CALL)
        third = engine.pre_step(ReserveKind.TOOL_CALL)

        assert (first.granted, first.remaining_after) == (True, 1)
        assert (second.granted, second.remaining_after) == (True, 0)
        assert third.granted is False
        assert third.reason == BudgetTermination.MAX_TOOL_CALLS_EXCEEDED
        assert third.workflow_state == WorkflowState.BUDGET_EXHAUSTED
        assert third.remaining_after == 0
        assert engine.usage.tool_calls == 2

    def test_zero_limit_denies_the_first_request(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_rework_cycles=0))

        denied = engine.pre_step(ReserveKind.REWORK_CYCLE)

        assert denied.granted is False
        assert denied.reason == BudgetTermination.MAX_REWORK_EXCEEDED
        assert denied.workflow_state == WorkflowState.MAX_REWORK_EXCEEDED

    def test_step_limit_is_enforced_per_dimension(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_steps=1, max_tool_calls=10))

        assert engine.pre_step(ReserveKind.WORKFLOW_STEP).granted is True
        denied = engine.pre_step(ReserveKind.WORKFLOW_STEP)

        assert denied.reason == BudgetTermination.MAX_STEPS_EXCEEDED
        assert denied.workflow_state == WorkflowState.MAX_STEPS_EXCEEDED
        # A different dimension is unaffected by the step latch.
        assert engine.pre_step(ReserveKind.TOOL_CALL).granted is True

    def test_unknown_reserve_kind_is_a_validation_error(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)

        with pytest.raises(PersistenceError):
            engine.pre_step("moon_phases")

    def test_token_reservation_denies_over_the_total_budget(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_total_tokens=100))

        granted = engine.reserve_tokens(60, 0)
        denied = engine.reserve_tokens(50, 0)

        assert granted.granted is True
        assert granted.remaining_after == 40
        assert denied.granted is False
        assert denied.reason == BudgetTermination.MAX_TOTAL_TOKENS_EXCEEDED
        assert engine.usage.input_tokens == 60
        assert engine.usage.total_tokens == 60

    def test_negative_token_reservation_is_rejected(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path)

        with pytest.raises(PersistenceError):
            engine.reserve_tokens(-1, 0)

    def test_engine_is_not_terminated_before_exhaustion(self, tmp_path: Path) -> None:
        engine = _engine(tmp_path, BudgetEnvelope(max_tool_calls=1))

        assert engine.is_terminated() is None

        engine.pre_step(ReserveKind.TOOL_CALL)

        assert engine.is_terminated() is None
