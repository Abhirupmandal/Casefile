"""
Shared pytest fixtures for workflow unit tests.

The root netguard lives in tests/conftest.py and applies to all tests.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from casefile.workflow.context import FixedClock, RunContext
from casefile.workflow.engine import WorkflowEngine

_UNIT_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test collected under ``tests/unit/`` as ``unit``.

    The suite directory is the source of truth, not per-test decorators: suites
    added later (Phase 12, active learning, ...) would otherwise be silently
    skipped by ``pytest -m unit``, which is how CI selects this job.
    """
    for item in items:
        if _UNIT_DIR not in Path(item.path).resolve().parents:
            continue
        if item.get_closest_marker("unit") is None:
            item.add_marker(pytest.mark.unit)


@pytest.fixture
def claim_id() -> UUID:
    return uuid4()


@pytest.fixture
def workflow_run_id() -> UUID:
    return uuid4()


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(datetime(2026, 9, 22, tzinfo=UTC))


@pytest.fixture
def ctx(claim_id: UUID, workflow_run_id: UUID, clock: FixedClock) -> RunContext:
    return RunContext(
        claim_id=claim_id,
        workflow_run_id=workflow_run_id,
        clock=clock,
        max_rework_cycles=3,
    )


@pytest.fixture
def engine() -> WorkflowEngine:
    return WorkflowEngine()
