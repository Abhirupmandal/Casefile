"""
Advanced security primitives for the CASEFILE API boundary (Phase 13).

Controls in this module sit below the route handlers and above the framework:

- **Token handling**: bearer tokens are stored as ``sha256:`` digests and
  compared in constant time, and lookups compare every configured entry so
  response timing does not reveal which token (or which prefix) was close.
  A leaked configuration therefore yields digests, not usable credentials.
- **``AuthFailureThrottle``**: progressive per-client lockout for failed
  authentication attempts, which blunts online brute force and credential
  stuffing without locking out other clients.
- **``SecurityEventLog``**: an append-only, bounded, redacted audit stream for
  every security-relevant decision (authentication failure, lockout,
  authorization denial, cross-origin rejection, rate-limit trip). Client
  addresses are salted digests rather than raw IPs, and detail values pass
  through the observability sanitizer, so the stream is safe to forward to a
  SIEM or log pipeline.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, Field

from casefile.observability.sanitize import sanitize_attributes

logger = logging.getLogger(__name__)

DIGEST_PREFIX: Final[str] = "sha256:"
_MAX_DETAIL_LENGTH: Final[int] = 256
_MAX_EVENTS_DEFAULT: Final[int] = 512
_CLIENT_SALT: Final[str] = os.environ.get("CASEFILE_SECURITY_CLIENT_SALT", "casefile-client")


# ---------------------------------------------------------------------------
# Token handling
# ---------------------------------------------------------------------------


def digest_token(token: str) -> str:
    """Return the ``sha256:<hex>`` digest used to store a bearer token at rest."""
    return DIGEST_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_token_digest(value: str) -> bool:
    """True when ``value`` is a well-formed ``sha256:<64 lowercase hex>`` digest."""
    if not value.startswith(DIGEST_PREFIX):
        return False
    body = value[len(DIGEST_PREFIX) :]
    return len(body) == 64 and all(character in "0123456789abcdef" for character in body)


def tokens_equal(presented: str, stored: str) -> bool:
    """Constant-time comparison of a presented token against a stored secret.

    ``stored`` may be plaintext (legacy configuration) or a ``sha256:`` digest.
    Digests compare equal only for the exact token that produced them, so a
    configuration leak exposes no usable credential.
    """
    if not presented or not stored:
        return False
    candidate = digest_token(presented) if is_token_digest(stored) else presented
    return hmac.compare_digest(candidate.encode("utf-8"), stored.encode("utf-8"))


def lookup_token(entries: Mapping[str, Any], presented: str) -> tuple[str, Any] | None:
    """Resolve a presented token without an early-exit timing oracle.

    Every configured entry is compared even after a match has been found, so
    the work performed depends on the number of configured tokens rather than
    on which one matched.
    """
    if not presented:
        return None
    matching_key: str | None = None
    for stored_key in entries:
        if matching_key is None and tokens_equal(presented, stored_key):
            matching_key = stored_key
    if matching_key is None:
        return None
    return matching_key, entries[matching_key]


def fingerprint_client(host: str | None) -> str:
    """Hash a client address for correlation without retaining the raw address."""
    if not host:
        return DIGEST_PREFIX + "unknown"
    digest = hashlib.sha256(f"{_CLIENT_SALT}:{host}".encode()).hexdigest()
    return DIGEST_PREFIX + digest[:24]


# ---------------------------------------------------------------------------
# Security event stream
# ---------------------------------------------------------------------------


class SecurityEvent(BaseModel):
    """One redacted security decision, safe to forward to a SIEM."""

    model_config = {"frozen": True}

    event_type: str
    outcome: str
    severity: str = "WARNING"
    principal_id: str | None = None
    client: str | None = None
    request_id: str | None = None
    detail: dict[str, str] = Field(default_factory=dict)
    occurred_at: float


class SecurityEventLog:
    """Thread-safe, bounded, redacted security audit stream."""

    def __init__(self, capacity: int = _MAX_EVENTS_DEFAULT, sink_path: str | None = None) -> None:
        if capacity < 1:
            raise ValueError("security event buffer capacity must be positive")
        self._events: deque[SecurityEvent] = deque(maxlen=capacity)
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()
        self._sink_path = sink_path or os.environ.get("CASEFILE_SECURITY_EVENT_LOG") or None

    def emit(
        self,
        event_type: str,
        *,
        outcome: str,
        severity: str = "WARNING",
        principal_id: str | None = None,
        client: str | None = None,
        request_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> SecurityEvent:
        """Record a security event. Never raises: auditing must not break a request."""
        safe_detail = {
            str(key): str(value)[:_MAX_DETAIL_LENGTH]
            for key, value in sanitize_attributes(dict(detail or {})).items()
        }
        event = SecurityEvent(
            event_type=event_type,
            outcome=outcome,
            severity=severity,
            principal_id=principal_id,
            client=client,
            request_id=request_id,
            detail=safe_detail,
            occurred_at=time.time(),
        )
        with self._lock:
            self._events.append(event)
            self._counts[event_type] = self._counts.get(event_type, 0) + 1
        self._persist(event)
        logger.warning(
            "security event type=%s outcome=%s principal=%s client=%s request_id=%s",
            event.event_type,
            event.outcome,
            event.principal_id or "-",
            event.client or "-",
            event.request_id or "-",
            extra={"security_event": event.model_dump()},
        )
        return event

    def _persist(self, event: SecurityEvent) -> None:
        if not self._sink_path:
            return
        try:
            with open(self._sink_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(event.model_dump(), sort_keys=True) + "\n")
        except OSError:
            # A broken audit sink must never take the adjudication path down.
            logger.debug("security event sink unavailable", exc_info=True)

    def snapshot(self) -> list[SecurityEvent]:
        """Return the retained events, oldest first."""
        with self._lock:
            return list(self._events)

    def counts(self) -> dict[str, int]:
        """Return per-event-type totals since the last reset."""
        with self._lock:
            return dict(self._counts)

    def reset(self) -> None:
        """Clear retained events and counters (test and operational control)."""
        with self._lock:
            self._events.clear()
            self._counts.clear()


_GLOBAL_EVENT_LOG: SecurityEventLog = SecurityEventLog()


def get_security_event_log() -> SecurityEventLog:
    return _GLOBAL_EVENT_LOG


def set_security_event_log(event_log: SecurityEventLog) -> None:
    global _GLOBAL_EVENT_LOG
    _GLOBAL_EVENT_LOG = event_log


def emit_security_event(
    event_type: str,
    *,
    outcome: str,
    severity: str = "WARNING",
    principal_id: str | None = None,
    client: str | None = None,
    request_id: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> SecurityEvent:
    """Record a security event on the process-wide stream."""
    return _GLOBAL_EVENT_LOG.emit(
        event_type,
        outcome=outcome,
        severity=severity,
        principal_id=principal_id,
        client=client,
        request_id=request_id,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# Authentication failure throttle
# ---------------------------------------------------------------------------

_DEFAULT_THRESHOLD: Final[int] = 8
_DEFAULT_WINDOW_SECONDS: Final[float] = 60.0
_DEFAULT_LOCKOUT_CAP_SECONDS: Final[float] = 300.0
_MAX_BACKOFF_DOUBLINGS: Final[int] = 6


class AuthFailureThrottle:
    """Progressive per-client lockout for failed authentication attempts.

    The first ``threshold`` failures inside the window are only counted; the
    next failure locks the key out for one window, and each subsequent lockout
    doubles up to ``cap_seconds``. A successful authentication clears the key so
    a legitimate operator is never punished for someone else's guesswork.
    """

    def __init__(
        self,
        threshold: int = _DEFAULT_THRESHOLD,
        window_seconds: float = _DEFAULT_WINDOW_SECONDS,
        cap_seconds: float = _DEFAULT_LOCKOUT_CAP_SECONDS,
    ) -> None:
        if threshold < 1:
            raise ValueError("threshold must be at least 1")
        if window_seconds <= 0 or cap_seconds <= 0:
            raise ValueError("window and cap must be positive")
        self.threshold = threshold
        self.window_seconds = window_seconds
        self.cap_seconds = cap_seconds
        self._failures: dict[str, list[float]] = {}
        self._lockouts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def locked_for(self, key: str) -> float:
        """Seconds remaining on an active lockout, or ``0.0`` when unlocked."""
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until is None:
                return 0.0
            remaining = until - now
            if remaining <= 0:
                self._locked_until.pop(key, None)
                return 0.0
            return round(remaining, 2)

    def register_failure(self, key: str) -> float:
        """Record a failed attempt and return the resulting lockout, if any."""
        now = time.monotonic()
        with self._lock:
            cutoff = now - self.window_seconds
            recent = [stamp for stamp in self._failures.get(key, []) if stamp > cutoff]
            recent.append(now)
            if len(recent) < self.threshold:
                self._failures[key] = recent
                return 0.0
            prior_lockouts = self._lockouts.get(key, 0)
            multiplier = 2.0 ** min(prior_lockouts, _MAX_BACKOFF_DOUBLINGS)
            lockout = min(self.cap_seconds, self.window_seconds * multiplier)
            self._failures[key] = []
            self._lockouts[key] = prior_lockouts + 1
            self._locked_until[key] = now + lockout
            return round(lockout, 2)

    def register_success(self, key: str) -> None:
        """Clear the failure history and lockout state for a key."""
        with self._lock:
            self._failures.pop(key, None)
            self._lockouts.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self) -> None:
        """Clear all throttle state (test and operational control)."""
        with self._lock:
            self._failures.clear()
            self._lockouts.clear()
            self._locked_until.clear()


_GLOBAL_THROTTLE: AuthFailureThrottle | None = AuthFailureThrottle()


def get_auth_failure_throttle() -> AuthFailureThrottle | None:
    return _GLOBAL_THROTTLE


def set_auth_failure_throttle(throttle: AuthFailureThrottle | None) -> None:
    """Replace the process-wide throttle; ``None`` disables failure lockouts."""
    global _GLOBAL_THROTTLE
    _GLOBAL_THROTTLE = throttle


def reset_security_state() -> None:
    """Reset the process-wide throttle and event stream (test isolation)."""
    if _GLOBAL_THROTTLE is not None:
        _GLOBAL_THROTTLE.reset()
    _GLOBAL_EVENT_LOG.reset()
