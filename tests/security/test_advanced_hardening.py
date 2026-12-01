"""Security Tests: Advanced Hardening (Phase 13).

Covers:
- Digest-only bearer-token storage and constant-time, full-scan token lookup
- Progressive authentication-failure lockout (HTTP 429 + Retry-After)
- Redacted, bounded security event stream
- Cross-origin mutation guard and correlation-identifier injection defense
- Extended defense-in-depth headers, non-cacheable API responses, Host allowlist
- Fail-closed production configuration checks for the new controls
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from casefile.api.app import create_app
from casefile.api.auth import ProductionAuthProvider, Role
from casefile.api.middleware import SecurityHeadersMiddleware, _safe_identifier
from casefile.api.security import (
    AuthFailureThrottle,
    SecurityEventLog,
    digest_token,
    fingerprint_client,
    get_security_event_log,
    is_token_digest,
    lookup_token,
    tokens_equal,
)
from casefile.config import ApiSecurityConfig, AppConfig

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_CLAIM_PAYLOAD = {
    "policy_id": "POL-ADV-1",
    "claimant_name": "Hardening Test",
    "incident_date": "2026-05-01",
    "claim_amount": "1250.00",
    "description": "Advanced security control validation.",
}


@pytest.fixture
def hardened_client(tmp_path: Path) -> Iterator[TestClient]:
    """Client for an app configured with a three-attempt lockout threshold."""
    cfg = AppConfig(
        environment="test",
        security=ApiSecurityConfig(auth_failure_threshold=3),
    )
    app = create_app(database_url=f"sqlite:///{tmp_path / 'advanced_sec.db'}", config=cfg)
    yield TestClient(app)


# ---------------------------------------------------------------------------
# Token handling
# ---------------------------------------------------------------------------


def test_digest_token_is_a_sha256_identifier() -> None:
    digest = digest_token("prod-token-abcdef123456")
    assert _DIGEST_PATTERN.match(digest)
    assert is_token_digest(digest)
    assert not is_token_digest("prod-token-abcdef123456")


def test_tokens_equal_matches_plaintext_and_digest() -> None:
    token = "prod-token-abcdef123456"
    assert tokens_equal(token, token)
    assert tokens_equal(token, digest_token(token))
    assert not tokens_equal(token, digest_token("another-token-0987654321"))
    assert not tokens_equal("", token)


def test_production_provider_accepts_a_hashed_token() -> None:
    token = "prod-token-abcdef123456"
    provider = ProductionAuthProvider(
        token_principals={digest_token(token): ("ops-1", Role.OPERATOR, "Ops One")}
    )
    principal = provider.authenticate(authorization=f"Bearer {token}")
    assert principal is not None
    assert principal.principal_id == "ops-1"
    assert principal.role == Role.OPERATOR
    assert provider.authenticate(authorization="Bearer wrong-token-xxxxxxxx") is None


def test_lookup_token_finds_the_matching_entry() -> None:
    entries = {
        "first-token-aaaaaaaa": ("p1", Role.VIEWER, "One"),
        digest_token("second-token-bbbbbbbb"): ("p2", Role.ADMIN, "Two"),
    }
    match = lookup_token(entries, "second-token-bbbbbbbb")
    assert match is not None
    assert match[1] == ("p2", Role.ADMIN, "Two")
    assert lookup_token(entries, "unknown-token-cccccccc") is None


def test_client_fingerprint_hides_the_raw_address() -> None:
    fingerprint = fingerprint_client("203.0.113.9")
    assert fingerprint.startswith("sha256:")
    assert "203.0.113.9" not in fingerprint


# ---------------------------------------------------------------------------
# Authentication failure throttle
# ---------------------------------------------------------------------------


def test_throttle_locks_out_at_the_threshold() -> None:
    throttle = AuthFailureThrottle(threshold=3, window_seconds=60.0, cap_seconds=120.0)
    assert throttle.register_failure("client-a") == 0.0
    assert throttle.register_failure("client-a") == 0.0
    assert throttle.locked_for("client-a") == 0.0

    lockout = throttle.register_failure("client-a")
    assert lockout > 0
    assert throttle.locked_for("client-a") > 0


def test_throttle_escalates_and_caps_the_lockout() -> None:
    throttle = AuthFailureThrottle(threshold=2, window_seconds=10.0, cap_seconds=15.0)
    throttle.register_failure("client-b")
    first = throttle.register_failure("client-b")
    throttle.register_failure("client-b")
    second = throttle.register_failure("client-b")
    assert second >= first
    assert second <= 15.0


def test_throttle_success_clears_failure_history() -> None:
    throttle = AuthFailureThrottle(threshold=2, window_seconds=60.0, cap_seconds=60.0)
    throttle.register_failure("client-c")
    throttle.register_failure("client-c")
    assert throttle.locked_for("client-c") > 0

    throttle.register_success("client-c")
    assert throttle.locked_for("client-c") == 0.0
    assert throttle.register_failure("client-c") == 0.0


def test_repeated_auth_failures_return_429_with_retry_after(
    hardened_client: TestClient,
) -> None:
    bad = {"Authorization": "Bearer not-a-real-token"}
    assert hardened_client.get("/api/v1/approvals", headers=bad).status_code == 401
    assert hardened_client.get("/api/v1/approvals", headers=bad).status_code == 401

    locked = hardened_client.get("/api/v1/approvals", headers=bad)
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers
    assert "Too many failed authentication attempts" in locked.text


# ---------------------------------------------------------------------------
# Security event stream
# ---------------------------------------------------------------------------


def test_failed_authentication_is_audited(hardened_client: TestClient) -> None:
    hardened_client.get("/api/v1/approvals", headers={"Authorization": "Bearer nope"})
    counts = get_security_event_log().counts()
    assert counts.get("auth.failure") == 1


def test_security_events_redact_denied_keys() -> None:
    event = SecurityEventLog(capacity=4).emit(
        "test.event",
        outcome="denied",
        detail={
            "token": "super-secret-token-value",
            "api_key": "sk-live-1234567890",
            "authorization": "Bearer super-secret-token-value",
            "path": "/api/v1/claims",
        },
    )
    assert "token" not in event.detail
    assert "api_key" not in event.detail
    assert "authorization" not in event.detail
    assert event.detail["path"] == "/api/v1/claims"


def test_security_event_buffer_is_bounded() -> None:
    event_log = SecurityEventLog(capacity=2)
    for _ in range(3):
        event_log.emit("test.event", outcome="denied")
    assert len(event_log.snapshot()) == 2
    assert event_log.counts()["test.event"] == 3


def test_cross_origin_denial_is_audited(hardened_client: TestClient) -> None:
    response = hardened_client.post(
        "/api/v1/claims",
        json=_CLAIM_PAYLOAD,
        headers={
            "Authorization": "Bearer dev-operator-token",
            "Origin": "https://hostile.example",
        },
    )
    assert response.status_code == 403
    assert get_security_event_log().counts().get("request.cross_origin") == 1


# ---------------------------------------------------------------------------
# Cross-origin guard and identifier hardening
# ---------------------------------------------------------------------------


def test_cross_origin_mutation_is_rejected(hardened_client: TestClient) -> None:
    response = hardened_client.post(
        "/api/v1/claims",
        json=_CLAIM_PAYLOAD,
        headers={
            "Authorization": "Bearer dev-operator-token",
            "Origin": "https://hostile.example",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CROSS_ORIGIN_DENIED"


def test_cross_site_fetch_metadata_is_rejected(hardened_client: TestClient) -> None:
    response = hardened_client.post(
        "/api/v1/claims",
        json=_CLAIM_PAYLOAD,
        headers={
            "Authorization": "Bearer dev-operator-token",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert response.status_code == 403


def test_same_origin_mutation_is_allowed(hardened_client: TestClient) -> None:
    response = hardened_client.post(
        "/api/v1/claims",
        json=_CLAIM_PAYLOAD,
        headers={
            "Authorization": "Bearer dev-operator-token",
            "Origin": "http://testserver",
        },
    )
    assert response.status_code != 403


def test_non_browser_mutation_without_origin_is_allowed(hardened_client: TestClient) -> None:
    response = hardened_client.post(
        "/api/v1/claims",
        json=_CLAIM_PAYLOAD,
        headers={"Authorization": "Bearer dev-operator-token"},
    )
    assert response.status_code != 403


def test_invalid_correlation_identifier_is_regenerated(hardened_client: TestClient) -> None:
    response = hardened_client.get("/health", headers={"X-Request-ID": "bad id <script>"})
    assert response.status_code == 200
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"]) is not None


def test_safe_identifier_rejects_injection_and_overlong_values() -> None:
    assert _safe_identifier("trace-1.ab_c:d") == "trace-1.ab_c:d"
    assert _safe_identifier("abc\r\nX-Injected: yes") is None
    assert _safe_identifier("x" * 65) is None
    assert _safe_identifier("") is None


# ---------------------------------------------------------------------------
# Response hardening and Host allowlist
# ---------------------------------------------------------------------------


def test_api_responses_are_not_cacheable(hardened_client: TestClient) -> None:
    response = hardened_client.get(
        "/api/v1/approvals",
        headers={"Authorization": "Bearer dev-admin-token"},
    )
    assert "no-store" in response.headers.get("Cache-Control", "")
    assert response.headers.get("Pragma") == "no-cache"


def test_extended_isolation_headers_are_present(hardened_client: TestClient) -> None:
    response = hardened_client.get("/health")
    assert response.headers["Cross-Origin-Opener-Policy"] == "same-origin"
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response.headers["X-Permitted-Cross-Domain-Policies"] == "none"
    csp = response.headers["Content-Security-Policy"]
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "base-uri 'none'" in csp


def test_server_banner_is_removed() -> None:
    async def endpoint(request: Request) -> Response:
        return PlainTextResponse(
            "ok",
            headers={"Server": "uvicorn", "X-Powered-By": "FastAPI"},
        )

    app = Starlette(routes=[Route("/", endpoint)])
    app.add_middleware(SecurityHeadersMiddleware)
    response = TestClient(app).get("/")
    assert "server" not in response.headers
    assert "x-powered-by" not in response.headers


def test_host_allowlist_rejects_unknown_hosts(tmp_path: Path) -> None:
    cfg = AppConfig(
        environment="test",
        security=ApiSecurityConfig(
            enforce_allowed_hosts=True,
            allowed_hosts=["casefile.internal"],
        ),
    )
    app = create_app(database_url=f"sqlite:///{tmp_path / 'hosts.db'}", config=cfg)
    client = TestClient(app)
    assert client.get("/health").status_code == 400
    assert client.get("/health", headers={"Host": "casefile.internal"}).status_code == 200


def test_production_requires_host_allowlist_and_hsts() -> None:
    with pytest.raises(ValueError, match="enforce_allowed_hosts"):
        AppConfig(environment="production").validate_production()


def test_production_rejects_wildcard_hosts() -> None:
    cfg = AppConfig(
        environment="production",
        security=ApiSecurityConfig(
            allowed_hosts=["*"],
            enforce_allowed_hosts=True,
            strict_transport_security=True,
        ),
    )
    with pytest.raises(ValueError, match="wildcard allowed_hosts"):
        cfg.validate_production()
