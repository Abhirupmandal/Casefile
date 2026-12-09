"""Process-wide observability for the REST API (Phase 10 §17).

``configure_observability`` installs the OpenTelemetry SDK providers as the
process globals. That has to happen once, before any meter records a value, or
the instruments are bound to a provider that nothing exports from — which is
why the API's idempotency counters used to die in an in-memory ``CasefileMeters``
that no caller ever read.

``create_app`` runs more than once per process (``uvicorn casefile.api.app:app``
builds the default app at import time, and the test suite builds its own), so
the handle is a module singleton: the second call reuses the first handle
instead of reinstalling the global providers and starting another export
thread.

Export is skipped when the configuration disables it, and for the ``test``
environment even if a caller builds a config with metrics enabled. Tests that
need to see telemetry use ``test_observability()`` and inject it directly;
nothing here reaches the network under pytest.
"""

from __future__ import annotations

from casefile.config import AppConfig
from casefile.observability import Observability, configure_observability

_HANDLE: Observability | None = None


def _export_allowed(config: AppConfig) -> bool:
    """True when this process should build live SDK providers."""
    telemetry_config = config.observability
    if config.environment == "test" or telemetry_config.environment == "test":
        return False
    return bool(telemetry_config.metrics.enabled or telemetry_config.tracing.enabled)


def configure_app_observability(config: AppConfig) -> Observability:
    """Return the process handle, building it from config on first call."""
    global _HANDLE
    if _HANDLE is None:
        if _export_allowed(config):
            _HANDLE = configure_observability(config.observability)
        else:
            _HANDLE = Observability.disabled(service_name=config.observability.service_name)
    return _HANDLE


def current_observability() -> Observability | None:
    """The handle the app is using, or None before ``create_app`` ran."""
    return _HANDLE


def reset_app_observability() -> None:
    """Drop the cached handle (tests and process restarts only)."""
    global _HANDLE
    _HANDLE = None


__all__ = [
    "configure_app_observability",
    "current_observability",
    "reset_app_observability",
]
