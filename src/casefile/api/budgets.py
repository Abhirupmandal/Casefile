"""Budget-wiring helpers extracted from ApiService."""

from __future__ import annotations

from typing import Any, Literal

from casefile.api.schemas.models import EvaluationCaseSummary

# Providers constructed by `_make_deterministic_agents`: they replay scripted
# payloads, so their token counts are synthetic rather than metered.
_SYNTHETIC_PROVIDERS = frozenset(
    {
        "extractor-prov",
        "investigator-prov",
        "reviewer-prov",
        "fraud-analyst-prov",
        "compliance-prov",
        # The harness's translation double bills nothing; a hosted translation
        # client has its own provider name and stays "metered".
        "fake_translation_service",
    }
)


def _cost_text(value: Any) -> str | None:
    """Render a recorded cost as text, or None when the report did not record one."""
    if value is None:
        return None
    return str(value)


def _optional_text(value: Any) -> str | None:
    """Render a recorded value as text, or None when it was not recorded."""
    if value is None:
        return None
    return str(value)


def _optional_bool(value: Any) -> bool | None:
    """Return a recorded boolean, or None when it was not recorded."""
    return value if isinstance(value, bool) else None


def _optional_int(value: Any) -> int | None:
    """Return a recorded integer, or None when it was not recorded."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _recorded_float(source: dict[str, Any], key: str) -> float | None:
    """Return a numeric field from a report mapping, or None when absent."""
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _run_duration_seconds(run: Any) -> float | None:
    """Measured wall-clock duration of a finished run, or None when unmeasurable."""
    finished = run.completed_at or run.updated_at
    seconds = (finished - run.started_at).total_seconds()
    return seconds if seconds >= 0 else None


def _evaluation_case_summary(raw: dict[str, Any]) -> EvaluationCaseSummary:
    """Map one recorded evaluation result without filling in absent fields."""
    scenario_id = raw.get("scenario_id") or raw.get("case_id")
    failure_classification = raw.get("failure_classification")
    category = (
        failure_classification.get("category") if isinstance(failure_classification, dict) else None
    )
    return EvaluationCaseSummary(
        case_id=_optional_text(raw.get("case_id") or scenario_id) or "",
        scenario_name=(
            _optional_text(raw.get("scenario_name"))
            or _optional_text(scenario_id)
            or "Unnamed scenario"
        ),
        category=_optional_text(category),
        status=_optional_text(raw.get("status")),
        expected_terminal_state=_optional_text(raw.get("expected_terminal_state")),
        terminal_state=_optional_text(raw.get("terminal_state")),
        path_matched=_optional_bool(raw.get("path_matched")),
        terminal_matched=_optional_bool(raw.get("terminal_matched")),
        cost_usd=_cost_text(raw.get("cost_usd")),
        steps=_optional_int(raw.get("budget_used_steps") or raw.get("agent_execution_count")),
    )


def _usage_source(
    provider_name: str | None,
) -> Literal["metered", "synthetic", "unrecorded"]:
    """Attribute recorded tokens to the provider that produced them."""
    if not provider_name:
        return "unrecorded"
    return "synthetic" if provider_name in _SYNTHETIC_PROVIDERS else "metered"


def _synthetic_tokens(text: str) -> int:
    """Deterministic size of a payload in token-sized chunks (4 chars each).

    This is not a tokenizer measurement. The API's deterministic doubles never
    call a model, so no provider reports counts; the workflow still needs a
    proportional, reproducible number for budget accounting. Status responses
    label usage built from these as ``synthetic``.
    """
    return max(1, (len(text) + 3) // 4)
