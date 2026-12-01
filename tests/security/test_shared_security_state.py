"""Security Tests: Shared (multi-worker) security state.

Covers:
- Lockouts and audit events shared by every worker through one Redis
- Graceful degradation to the in-process fallback when Redis is unreachable
- Backend selection, degraded-mode auditing, and production configuration
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from casefile.api.security import (
    AuthFailureThrottle,
    RedisAuthFailureThrottle,
    RedisSecurityEventLog,
    SecurityEventLog,
    build_security_state,
)
from casefile.config import ApiSecurityConfig, AppConfig


class FakeRedis:
    """Minimal Redis stand-in implementing only the commands the controls use."""

    def __init__(self) -> None:
        self.zsets: dict[str, dict[str, float]] = {}
        self.strings: dict[str, tuple[str, float | None]] = {}
        self.lists: dict[str, list[str]] = {}
        self.hashes: dict[str, dict[str, int]] = {}

    def ping(self) -> bool:
        return True

    # -- sorted sets ------------------------------------------------------
    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        self.zsets.setdefault(key, {}).update(mapping)
        return len(mapping)

    def zcard(self, key: str) -> int:
        return len(self.zsets.get(key, {}))

    def zremrangebyscore(self, key: str, minimum: Any, maximum: Any) -> int:
        members = self.zsets.get(key, {})
        low = float("-inf") if minimum == "-inf" else float(minimum)
        high = float(maximum)
        dropped = [member for member, score in members.items() if low <= score <= high]
        for member in dropped:
            del members[member]
        return len(dropped)

    def expire(self, key: str, seconds: int) -> bool:
        return True

    # -- strings ----------------------------------------------------------
    def set(self, key: str, value: str, px: int | None = None) -> bool:
        expires = time.time() + (px / 1000.0) if px else None
        self.strings[key] = (str(value), expires)
        return True

    def get(self, key: str) -> str | None:
        entry = self.strings.get(key)
        return entry[0] if entry else None

    def incr(self, key: str) -> int:
        current = int(self.strings.get(key, ("0", None))[0])
        self.strings[key] = (str(current + 1), None)
        return current + 1

    def pttl(self, key: str) -> int:
        entry = self.strings.get(key)
        if entry is None:
            return -2
        _, expires = entry
        if expires is None:
            return -1
        remaining = int((expires - time.time()) * 1000)
        if remaining <= 0:
            del self.strings[key]
            return -2
        return remaining

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            for store in (self.zsets, self.strings, self.lists, self.hashes):
                if key in store:
                    del store[key]
                    removed += 1
        return removed

    def keys(self, pattern: str) -> list[str]:
        prefix = pattern.rstrip("*")
        names = set(self.zsets) | set(self.strings) | set(self.lists) | set(self.hashes)
        return [name for name in names if name.startswith(prefix)]

    # -- lists ------------------------------------------------------------
    def lpush(self, key: str, value: str) -> int:
        self.lists.setdefault(key, []).insert(0, value)
        return len(self.lists[key])

    def ltrim(self, key: str, start: int, stop: int) -> bool:
        self.lists[key] = self.lists.get(key, [])[start : stop + 1]
        return True

    def lrange(self, key: str, start: int, stop: int) -> list[str]:
        items = self.lists.get(key, [])
        if stop == -1:
            return items[start:]
        return items[start : stop + 1]

    # -- hashes -----------------------------------------------------------
    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount
        return bucket[field]

    def hgetall(self, key: str) -> dict[str, int]:
        return dict(self.hashes.get(key, {}))


class UnavailableRedis:
    """Every command fails the way a dropped Redis connection does."""

    def __getattr__(self, name: str) -> Any:
        def _fail(*args: Any, **kwargs: Any) -> Any:
            raise ConnectionError(f"redis unavailable for {name}")

        return _fail


# ---------------------------------------------------------------------------
# Shared lockout
# ---------------------------------------------------------------------------


def test_lockout_is_shared_between_workers() -> None:
    shared = FakeRedis()
    worker_a = RedisAuthFailureThrottle(shared, threshold=2, window_seconds=60.0)
    worker_b = RedisAuthFailureThrottle(shared, threshold=2, window_seconds=60.0)
    client = "sha256:client-one"

    assert worker_a.register_failure(client) == 0.0
    lockout = worker_b.register_failure(client)
    assert lockout > 0

    assert worker_a.locked_for(client) > 0
    assert worker_b.locked_for(client) > 0


def test_success_clears_shared_lockout_for_every_worker() -> None:
    shared = FakeRedis()
    worker_a = RedisAuthFailureThrottle(shared, threshold=2, window_seconds=60.0)
    worker_b = RedisAuthFailureThrottle(shared, threshold=2, window_seconds=60.0)
    client = "sha256:client-two"

    worker_a.register_failure(client)
    worker_a.register_failure(client)
    assert worker_b.locked_for(client) > 0

    worker_a.register_success(client)
    assert worker_b.locked_for(client) == 0.0


def test_redis_throttle_falls_back_when_redis_is_unavailable() -> None:
    throttle = RedisAuthFailureThrottle(UnavailableRedis(), threshold=3, window_seconds=60.0)
    client = "sha256:client-three"

    assert throttle.register_failure(client) == 0.0
    assert throttle.register_failure(client) == 0.0
    assert throttle.register_failure(client) > 0
    assert throttle.locked_for(client) > 0


def test_shared_throttle_reset_clears_its_keys() -> None:
    shared = FakeRedis()
    throttle = RedisAuthFailureThrottle(shared, threshold=2, window_seconds=60.0)
    throttle.register_failure("sha256:client-four")
    assert shared.keys("casefile:security:auth:*")

    throttle.reset()
    assert shared.keys("casefile:security:auth:*") == []


# ---------------------------------------------------------------------------
# Shared audit stream
# ---------------------------------------------------------------------------


def test_events_are_visible_to_other_workers() -> None:
    shared = FakeRedis()
    worker_a = RedisSecurityEventLog(shared, capacity=10)
    worker_b = RedisSecurityEventLog(shared, capacity=10)

    worker_a.emit("auth.failure", outcome="denied", detail={"path": "/api/v1/approvals"})

    events = worker_b.snapshot()
    assert [event.event_type for event in events] == ["auth.failure"]
    assert worker_b.counts()["auth.failure"] == 1


def test_shared_stream_keeps_newest_events_within_capacity() -> None:
    shared = FakeRedis()
    worker = RedisSecurityEventLog(shared, capacity=2)
    for _ in range(3):
        worker.emit("request.cross_origin", outcome="denied")

    assert len(worker.snapshot()) == 2
    assert worker.counts()["request.cross_origin"] == 3


def test_event_log_falls_back_to_local_buffer_when_redis_is_unavailable() -> None:
    event_log = RedisSecurityEventLog(UnavailableRedis(), capacity=10)
    event = event_log.emit("auth.lockout", outcome="throttled")

    assert event.event_type == "auth.lockout"
    assert [entry.event_type for entry in event_log.snapshot()] == ["auth.lockout"]
    assert event_log.counts()["auth.lockout"] == 1


# ---------------------------------------------------------------------------
# Backend selection
# ---------------------------------------------------------------------------


def test_memory_backend_never_touches_redis() -> None:
    event_log, throttle = build_security_state(backend="memory", capacity=32)
    assert type(event_log) is SecurityEventLog
    assert type(throttle) is AuthFailureThrottle


def test_unknown_backend_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown shared security state backend"):
        build_security_state(backend="carrier-pigeon")


def test_auto_backend_degrades_and_audits_when_redis_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import redis

    def _unavailable(**kwargs: Any) -> UnavailableRedis:
        return UnavailableRedis()

    monkeypatch.setattr(redis, "Redis", _unavailable)
    event_log, throttle = build_security_state(backend="auto", capacity=32)

    assert type(event_log) is SecurityEventLog
    assert type(throttle) is AuthFailureThrottle
    assert event_log.counts().get("security.state_degraded") == 1


def test_redis_backend_uses_the_shared_client_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import redis

    shared = FakeRedis()
    monkeypatch.setattr(redis, "Redis", lambda **kwargs: shared)

    event_log, throttle = build_security_state(backend="redis", capacity=32)
    assert isinstance(event_log, RedisSecurityEventLog)
    assert isinstance(throttle, RedisAuthFailureThrottle)

    throttle.register_failure("sha256:worker-shared")
    throttle.register_failure("sha256:worker-shared")
    event_log.emit("auth.failure", outcome="denied")
    assert event_log.counts()["auth.failure"] == 1


def test_throttle_can_be_disabled_while_keeping_shared_audit() -> None:
    event_log, throttle = build_security_state(backend="memory", enable_throttle=False)
    assert isinstance(event_log, SecurityEventLog)
    assert throttle is None


def test_production_rejects_memory_only_security_state() -> None:
    cfg = AppConfig(
        environment="production",
        security=ApiSecurityConfig(
            allowed_hosts=["casefile.internal"],
            enforce_allowed_hosts=True,
            strict_transport_security=True,
            shared_state_backend="memory",
        ),
    )
    with pytest.raises(ValueError, match="memory-only security state"):
        cfg.validate_production()
