"""The API must export its ledger counters, not keep them in a local bucket.

``IdempotencyStore`` counts replays, conflicts and pruned rows. Those counts are
only observable in a deployment if the store is given the meters owned by the
process-wide provider that ``create_app`` installs, and if that provider has an
export reader. These tests pin both halves: the wiring (store and app share one
handle) and the export path (a reader actually receives the measurement).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine

from casefile.api import telemetry
from casefile.api.app import create_app
from casefile.api.dependencies import get_idempotency_store
from casefile.api.idempotency import REPLAYS_METRIC, IdempotencyStore
from casefile.config import (
    ApiSecurityConfig,
    AppConfig,
    MetricsConfig,
    ObservabilityConfig,
    TracingConfig,
)
from casefile.observability import CasefileMeters, Observability


def _engine(tmp_path: Path) -> Engine:
    return create_engine(f"sqlite:///{tmp_path / 'telemetry-wiring.db'}")


def _live_config(**observability: Any) -> AppConfig:
    """Development config (export allowed) with dev auth, so the app can start."""
    return AppConfig(
        environment="development",
        security=ApiSecurityConfig(allow_dev_auth=True),
        observability=ObservabilityConfig(**observability),
    )


@pytest.fixture(autouse=True)
def _fresh_handle() -> Any:
    telemetry.reset_app_observability()
    yield
    telemetry.reset_app_observability()


@pytest.mark.unit
class TestAppWiring:
    def test_store_records_into_the_configured_meters(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meters = CasefileMeters()
        handle = Observability(meters=meters, enabled=True)
        monkeypatch.setattr(telemetry, "configure_observability", lambda _config: handle)

        create_app(engine=_engine(tmp_path), config=_live_config())

        store = get_idempotency_store()
        assert isinstance(store, IdempotencyStore)
        assert store.meters is meters
        store.meters.record_counter(REPLAYS_METRIC)
        assert meters.total(REPLAYS_METRIC) == 1.0

    def test_handle_is_built_once_per_process(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[ObservabilityConfig] = []

        def _counting(config: ObservabilityConfig) -> Observability:
            calls.append(config)
            return Observability(meters=CasefileMeters(), enabled=True)

        monkeypatch.setattr(telemetry, "configure_observability", _counting)

        create_app(engine=_engine(tmp_path), config=_live_config())
        create_app(engine=_engine(tmp_path), config=_live_config())

        # A second build would reinstall the global providers and a second
        # export thread, so the handle must be reused.
        assert len(calls) == 1
        assert telemetry.current_observability() is not None

    def test_test_environment_never_builds_sdk_exporters(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _forbidden(_config: ObservabilityConfig) -> Observability:
            raise AssertionError("test environment must not configure exporters")

        monkeypatch.setattr(telemetry, "configure_observability", _forbidden)
        config = AppConfig(
            environment="test",
            observability=ObservabilityConfig(
                metrics=MetricsConfig(enabled=True),
                tracing=TracingConfig(enabled=True),
            ),
        )

        create_app(engine=_engine(tmp_path), config=config)

        handle = telemetry.current_observability()
        assert handle is not None
        assert handle.enabled is False
        store = get_idempotency_store()
        assert isinstance(store, IdempotencyStore)
        assert store.meters is handle.meters

    def test_disabled_observability_keeps_meters_in_process(self) -> None:
        config = AppConfig(
            environment="test",
            observability=ObservabilityConfig(
                metrics=MetricsConfig(enabled=False),
                tracing=TracingConfig(enabled=False),
            ),
        )
        assert telemetry._export_allowed(config) is False

    async def test_shutdown_flushes_the_handle(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        flushed: list[str] = []
        handle = Observability(meters=CasefileMeters(), enabled=True)
        handle.on_shutdown(lambda: flushed.append("flushed"))
        monkeypatch.setattr(telemetry, "configure_observability", lambda _config: handle)

        app = create_app(engine=_engine(tmp_path), config=_live_config())
        async with app.router.lifespan_context(app):
            assert flushed == []
        assert flushed == ["flushed"]


@pytest.mark.unit
def test_measurements_reach_an_export_reader() -> None:
    """A reader attached to the provider receives the ledger counters.

    This is the half the old wiring was missing: ``CasefileMeters`` forwarded to
    instruments, but the provider had no reader, so nothing left the process.
    """
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    try:
        meters = CasefileMeters(meter=provider.get_meter("casefile-test"))
        meters.record_counter(REPLAYS_METRIC, 1.0)
        meters.record_counter(REPLAYS_METRIC, 2.0, {"reason": "payload_mismatch"})
        exported = reader.get_metrics_data()
    finally:
        provider.shutdown()

    assert exported is not None
    points = [
        point
        for resource_metrics in exported.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
        if metric.name == REPLAYS_METRIC
        for point in metric.data.data_points
    ]
    total = 0.0
    for point in points:
        total += float(getattr(point, "value", 0))
    assert total == 3.0
