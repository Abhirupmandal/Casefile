"""
Security event inspection.

Reads the audit stream through the same backend selection the API uses, so an
operator sees the shared Redis stream in a multi-worker deployment and the local
buffer in development. Reading never mutates state and never raises on an
unreachable backend: it returns whatever the active backend can answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from casefile.api.security import (
    RedisSecurityEventLog,
    SecurityEvent,
    build_security_state,
)
from casefile.config import AppConfig

_MAX_LIMIT = 500


@dataclass(frozen=True)
class EventSummary:
    """A snapshot of the security event stream plus per-type totals."""

    backend: str
    counts: dict[str, int]
    events: tuple[SecurityEvent, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialise the summary for JSON output."""
        return {
            "backend": self.backend,
            "counts": self.counts,
            "events": [event.model_dump() for event in self.events],
        }


def collect_security_events(config: AppConfig, *, limit: int = 20) -> EventSummary:
    """Return the most recent security events and their totals.

    Args:
        config: Loaded configuration; its ``shared_state_backend`` and Redis
            settings decide where events are read from.
        limit: Maximum number of events to return (1-500).
    """
    if limit < 1 or limit > _MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {_MAX_LIMIT}")

    event_log, _ = build_security_state(
        backend=config.security.shared_state_backend,
        redis_host=config.redis.host,
        redis_port=config.redis.port,
        redis_db=config.redis.db,
        redis_socket_timeout=min(float(config.redis.socket_timeout), 1.0),
        capacity=max(limit, config.security.security_event_buffer_size),
        sink_path=None,
        enable_throttle=False,
        # Reading the stream must not add a degraded-mode event to it.
        announce_fallback=False,
    )
    backend = "redis" if isinstance(event_log, RedisSecurityEventLog) else "memory"
    if backend == "memory" and config.security.shared_state_backend != "memory":
        backend = "memory (Redis unavailable)"
    events = event_log.snapshot()
    return EventSummary(
        backend=backend,
        counts=event_log.counts(),
        events=tuple(events[-limit:]),
    )
