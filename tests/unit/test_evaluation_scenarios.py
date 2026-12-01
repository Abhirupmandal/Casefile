"""Evaluation metric validation and scenario identifier contracts.

Covers the schema rules ``EvaluationMetrics`` and ``EvaluationScenario`` enforce
on their own (bounded counts and rates, frozen aggregates, accepted identifier
patterns) for callers that build them directly instead of through
``compute_metrics``. Aggregation, invariant evaluation, reports, and the golden
suite live in ``test_evaluation_core.py`` and ``tests/evaluation/``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from casefile.evaluation import EvaluationMetrics, EvaluationScenario
from casefile.evaluation.scenarios import ExpectedBehavior, ScenarioInitial


def _metrics(**overrides: Any) -> EvaluationMetrics:
    payload: dict[str, Any] = {
        "scenario_count": 3,
        "scenarios_passed": 2,
        "scenarios_failed": 1,
        "scenario_pass_rate": 0.6667,
    }
    payload.update(overrides)
    return EvaluationMetrics(**payload)


class TestEvaluationMetrics:
    """Aggregate descriptive metrics for one evaluation batch."""

    def test_defaults_report_a_clean_batch(self) -> None:
        metrics = EvaluationMetrics()

        assert metrics.scenario_count == 0
        assert metrics.scenario_pass_rate == 1.0
        assert metrics.evaluation_pass_rate == 1.0
        assert metrics.total_cost_usd == Decimal("0")

    def test_counts_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            _metrics(scenarios_passed=-1)

    def test_rates_are_bounded_to_the_unit_interval(self) -> None:
        with pytest.raises(ValidationError):
            _metrics(scenario_pass_rate=1.01)

        with pytest.raises(ValidationError):
            _metrics(evaluation_pass_rate=-0.01)

    def test_cost_is_a_non_negative_decimal(self) -> None:
        with pytest.raises(ValidationError):
            _metrics(total_cost_usd=Decimal("-0.01"))

    def test_metrics_are_frozen(self) -> None:
        metrics = _metrics()

        with pytest.raises(ValidationError):
            metrics.scenario_count = 10


class TestEvaluationScenario:
    """One versioned, deterministic scenario definition."""

    def test_golden_scenario_ids_are_accepted(self) -> None:
        scenario = EvaluationScenario(
            scenario_id="G01",
            name="Happy path",
            initial=ScenarioInitial(),
            expected=ExpectedBehavior(),
        )

        assert scenario.version == "1.0.0"
        assert scenario.initial.max_attempts == 2

    def test_malformed_scenario_ids_are_rejected(self) -> None:
        for bad_id in ("X01", "G1", "CASE-1", "case-001"):
            with pytest.raises(ValidationError):
                EvaluationScenario(
                    scenario_id=bad_id,
                    name="bad",
                    initial=ScenarioInitial(),
                    expected=ExpectedBehavior(),
                )
