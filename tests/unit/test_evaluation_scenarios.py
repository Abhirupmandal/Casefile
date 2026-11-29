"""Evaluation metrics and scenario contracts for CASEFILE.

Covers ``EvaluationMetrics`` (bounded rates, frozen aggregates),
``compute_metrics`` (derived pass rates and cost means) and the real
``EvaluationScenario`` / dataset identifiers. Scenario execution coverage lives
in ``test_evaluation_core.py`` and the phase acceptance suites.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from casefile.evaluation import (
    DATASET_CASES,
    GOLDEN_SCENARIOS,
    EvaluationMetrics,
    EvaluationScenario,
    ScenarioCounters,
    compute_metrics,
)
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
        assert _metrics(total_cost_usd=Decimal("0.42")).total_cost_usd == Decimal("0.42")

        with pytest.raises(ValidationError):
            _metrics(total_cost_usd=Decimal("-0.01"))

    def test_metrics_are_frozen(self) -> None:
        metrics = _metrics()

        with pytest.raises(ValidationError):
            metrics.scenario_count = 10


class TestComputeMetrics:
    """Aggregation from per-scenario statuses and counters."""

    def test_statuses_are_aggregated_into_counts_and_pass_rate(self) -> None:
        metrics = compute_metrics(
            statuses=["PASS", "FAIL", "PASS", "ERROR"],
            invariant_results=[],
            counters=[],
            terminal_reasons=["APPROVED", "APPROVED", "FAILED", "MAX_STEPS_EXCEEDED"],
        )

        assert metrics.scenario_count == 4
        assert metrics.scenarios_passed == 2
        assert metrics.scenarios_failed == 1
        assert metrics.scenarios_errored == 1
        assert metrics.scenario_pass_rate == pytest.approx(0.5)
        assert metrics.terminal_reason_distribution == {
            "APPROVED": 2,
            "FAILED": 1,
            "MAX_STEPS_EXCEEDED": 1,
        }

    def test_empty_batch_leaves_rates_at_their_neutral_default(self) -> None:
        metrics = compute_metrics(
            statuses=[],
            invariant_results=[],
            counters=[],
            terminal_reasons=[],
        )

        assert metrics.scenario_count == 0
        assert metrics.scenario_pass_rate == 1.0
        assert metrics.estimated_cost_per_claim == Decimal("0")

    def test_counters_drive_cost_and_step_averages(self) -> None:
        counters = [
            ScenarioCounters(steps=4, cost_usd=Decimal("0.20"), cost_ceiling=Decimal("1.00")),
            ScenarioCounters(steps=2, cost_usd=Decimal("0.40"), cost_ceiling=Decimal("1.00")),
        ]

        metrics = compute_metrics(
            statuses=["PASS", "PASS"],
            invariant_results=[],
            counters=counters,
            terminal_reasons=["APPROVED", "APPROVED"],
        )

        assert metrics.total_cost_usd == Decimal("0.60")
        assert metrics.mean_steps == pytest.approx(3.0)
        assert metrics.estimated_cost_per_claim == Decimal("0.3")
        assert metrics.budget_utilization == pytest.approx(0.3)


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

    def test_dataset_case_ids_are_accepted(self) -> None:
        scenario = EvaluationScenario(
            scenario_id="CASE-001",
            name="Dataset case",
            initial=ScenarioInitial(),
            expected=ExpectedBehavior(),
        )

        assert scenario.scenario_id == "CASE-001"

    def test_malformed_scenario_ids_are_rejected(self) -> None:
        for bad_id in ("X01", "G1", "CASE-1", "case-001"):
            with pytest.raises(ValidationError):
                EvaluationScenario(
                    scenario_id=bad_id,
                    name="bad",
                    initial=ScenarioInitial(),
                    expected=ExpectedBehavior(),
                )

    def test_initial_state_is_required(self) -> None:
        with pytest.raises(ValidationError):
            EvaluationScenario(scenario_id="G02", name="missing initial")  # type: ignore[call-arg]

    def test_scenario_is_frozen(self) -> None:
        scenario = EvaluationScenario(
            scenario_id="G03",
            name="Frozen",
            initial=ScenarioInitial(),
            expected=ExpectedBehavior(),
        )

        with pytest.raises(ValidationError):
            scenario.name = "renamed"


class TestRegisteredSuites:
    """The golden and dataset suites that the CLI and runner consume."""

    def test_golden_suite_registers_fifteen_scenarios(self) -> None:
        assert len(GOLDEN_SCENARIOS) == 15
        for scenario_id, scenario in GOLDEN_SCENARIOS.items():
            assert scenario.scenario_id == scenario_id

    def test_dataset_registers_thirty_cases(self) -> None:
        assert len(DATASET_CASES) == 30
        for case_id, case in DATASET_CASES.items():
            assert case.case_id == case_id
            assert case.scenario.scenario_id == case_id
