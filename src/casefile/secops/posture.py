"""
Configuration security posture audit.

``evaluate_posture`` turns a loaded :class:`~casefile.config.AppConfig` into a
list of named checks with a status of ``PASS``, ``WARN`` or ``FAIL`` and a
remediation hint. It reads configuration only - no network, no database, no
secrets - so it is safe to run in CI on every pull request and in a deployment
pipeline before a release.

The audit is deliberately separate from ``AppConfig.validate_production``:
validation refuses to start an unsafe production process, while the posture
audit *reports* on any environment so drift is visible before it becomes an
outage or an incident.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from enum import Enum
from typing import Any

from casefile.config import AppConfig

_MAX_SAFE_BODY_BYTES = 2 * 1024 * 1024
_MAX_SANE_THRESHOLD = 20
_REQUIRED_CSP_DIRECTIVES = ("object-src", "base-uri", "frame-ancestors")


class CheckStatus(str, Enum):
    """Outcome of one posture check."""

    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass(frozen=True)
class PostureCheck:
    """One named control, its observed state, and how to fix it."""

    key: str
    title: str
    status: CheckStatus
    detail: str
    remediation: str = ""


@dataclass(frozen=True)
class PostureReport:
    """The full audit for one configuration."""

    environment: str
    checks: tuple[PostureCheck, ...]

    def counts(self) -> dict[str, int]:
        """Return how many checks passed, warned or failed."""
        counts = {status.value: 0 for status in CheckStatus}
        for check in self.checks:
            counts[check.status.value] += 1
        return counts

    @property
    def failures(self) -> tuple[PostureCheck, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.FAIL)

    @property
    def warnings(self) -> tuple[PostureCheck, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.WARN)

    def passed(self, *, strict: bool = False) -> bool:
        """True when nothing failed (and, in strict mode, nothing warned)."""
        if self.failures:
            return False
        return not (strict and self.warnings)

    def to_dict(self) -> dict[str, Any]:
        """Serialise the report for JSON output and CI ingestion."""
        return {
            "environment": self.environment,
            "ok": self.passed(),
            "counts": self.counts(),
            "checks": [
                {
                    "key": check.key,
                    "title": check.title,
                    "status": check.status.value,
                    "detail": check.detail,
                    "remediation": check.remediation,
                }
                for check in self.checks
            ],
            "failures": [check.key for check in self.failures],
            "warnings": [check.key for check in self.warnings],
        }

    def render(self) -> str:
        """Render a human-readable report for a terminal."""
        lines = [f"Security posture: {self.environment} environment", "-" * 64]
        for check in self.checks:
            lines.append(f"[{check.status.value:<4}] {check.title}: {check.detail}")
            if check.remediation and check.status is not CheckStatus.PASS:
                lines.append(f"       fix: {check.remediation}")
        counts = self.counts()
        lines.append("-" * 64)
        lines.append(
            f"{counts['PASS']} passed, {counts['WARN']} warnings, {counts['FAIL']} failures"
        )
        return "\n".join(lines)


def _configured_token_count(config: AppConfig) -> int:
    """Count configured production credentials without reading their values."""
    count = len(config.security.auth_tokens)
    raw = os.environ.get("CASEFILE_AUTH_TOKENS", "").strip()
    if not raw:
        return count
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return count
    if isinstance(parsed, dict):
        count += len(parsed)
    return count


def _script_src_allows_inline(csp: str) -> bool:
    lowered = csp.lower()
    if "script-src" not in lowered:
        return False
    directive = lowered.split("script-src", 1)[1].split(";", 1)[0]
    return "'unsafe-inline'" in directive


def evaluate_posture(config: AppConfig) -> PostureReport:
    """Audit the hardening controls of ``config`` and return a report."""
    security = config.security
    production = config.environment == "production"
    checks: list[PostureCheck] = []

    # -- authentication ---------------------------------------------------
    checks.append(
        PostureCheck(
            key="dev_auth",
            title="Development authentication",
            status=(
                CheckStatus.FAIL
                if security.allow_dev_auth and production
                else CheckStatus.WARN if security.allow_dev_auth else CheckStatus.PASS
            ),
            detail=(
                "enabled - static development tokens are accepted"
                if security.allow_dev_auth
                else "disabled - only configured production credentials are accepted"
            ),
            remediation="set security.allow_dev_auth: false and configure auth_tokens",
        )
    )

    checks.append(
        PostureCheck(
            key="dev_header_identity",
            title="Header-based identity",
            status=(CheckStatus.FAIL if security.allow_dev_header_auth else CheckStatus.PASS),
            detail=(
                "enabled - X-Principal-Id / X-Principal-Role are trusted and spoofable"
                if security.allow_dev_header_auth
                else "disabled - identity is derived from the credential only"
            ),
            remediation="set security.allow_dev_header_auth: false",
        )
    )

    token_count = _configured_token_count(config)
    checks.append(
        PostureCheck(
            key="production_tokens",
            title="Production credentials",
            status=(CheckStatus.FAIL if production and token_count == 0 else CheckStatus.PASS),
            detail=(
                f"{token_count} credential(s) configured"
                if token_count
                else "none configured (not required outside production)"
            ),
            remediation="set CASEFILE_AUTH_TOKENS or security.auth_tokens",
        )
    )

    # -- failure handling -------------------------------------------------
    throttle_status: CheckStatus
    if not security.enable_auth_throttle:
        throttle_status = CheckStatus.FAIL if production else CheckStatus.WARN
        throttle_detail = "disabled - credential guessing is unbounded"
    elif security.auth_failure_threshold > _MAX_SANE_THRESHOLD:
        throttle_status = CheckStatus.WARN
        throttle_detail = (
            f"threshold {security.auth_failure_threshold} is high; "
            f"recommended {_MAX_SANE_THRESHOLD} or lower"
        )
    else:
        throttle_status = CheckStatus.PASS
        throttle_detail = (
            f"lockout after {security.auth_failure_threshold} failures "
            f"in {security.auth_failure_window_seconds:g}s"
        )
    checks.append(
        PostureCheck(
            key="auth_throttle",
            title="Authentication failure lockout",
            status=throttle_status,
            detail=throttle_detail,
            remediation="enable security.enable_auth_throttle and lower the threshold",
        )
    )

    checks.append(
        PostureCheck(
            key="request_limits",
            title="Request body limit",
            status=(
                CheckStatus.PASS
                if security.max_request_body_bytes <= _MAX_SAFE_BODY_BYTES
                else CheckStatus.WARN
            ),
            detail=f"maximum body {security.max_request_body_bytes} bytes",
            remediation="keep security.max_request_body_bytes at or below 2 MiB",
        )
    )

    # -- transport & headers ----------------------------------------------
    checks.append(
        PostureCheck(
            key="security_headers",
            title="Security headers",
            status=(CheckStatus.PASS if security.enable_security_headers else CheckStatus.FAIL),
            detail=(
                "enabled - CSP, framing, COOP/CORP and no-store are emitted"
                if security.enable_security_headers
                else "disabled - responses carry no defense-in-depth headers"
            ),
            remediation="set security.enable_security_headers: true",
        )
    )

    missing = [
        directive
        for directive in _REQUIRED_CSP_DIRECTIVES
        if directive not in security.content_security_policy.lower()
    ]
    if missing:
        csp_status = CheckStatus.FAIL
        csp_detail = f"missing directive(s): {', '.join(missing)}"
    elif _script_src_allows_inline(security.content_security_policy):
        csp_status = CheckStatus.WARN
        csp_detail = "script-src allows 'unsafe-inline'"
    else:
        csp_status = CheckStatus.PASS
        csp_detail = "object-src, base-uri and frame-ancestors are locked down"
    checks.append(
        PostureCheck(
            key="content_security_policy",
            title="Content Security Policy",
            status=csp_status,
            detail=csp_detail,
            remediation=(
                "add object-src 'none'; base-uri 'none'; frame-ancestors 'none' "
                "to security.content_security_policy"
            ),
        )
    )

    if security.strict_transport_security:
        hsts_status = CheckStatus.PASS
        hsts_detail = "enabled with includeSubDomains"
    else:
        hsts_status = CheckStatus.FAIL if production else CheckStatus.WARN
        hsts_detail = "disabled - clients may downgrade to plain HTTP"
    checks.append(
        PostureCheck(
            key="hsts",
            title="HTTP Strict Transport Security",
            status=hsts_status,
            detail=hsts_detail,
            remediation="set security.strict_transport_security: true",
        )
    )

    hosts = security.allowed_hosts
    if "*" in hosts:
        host_status = CheckStatus.FAIL
        host_detail = "wildcard host allowlist accepts any Host header"
    elif production and not security.enforce_allowed_hosts:
        host_status = CheckStatus.FAIL
        host_detail = "allowlist defined but not enforced"
    elif not security.enforce_allowed_hosts:
        host_status = CheckStatus.WARN
        host_detail = f"{len(hosts)} host(s) configured but enforcement is off"
    else:
        host_status = CheckStatus.PASS
        host_detail = f"enforced over {len(hosts)} host(s)"
    checks.append(
        PostureCheck(
            key="host_allowlist",
            title="Host allowlist",
            status=host_status,
            detail=host_detail,
            remediation="set security.enforce_allowed_hosts: true and list concrete hosts",
        )
    )

    origins = security.cors_allowed_origins
    if "*" in origins and security.cors_allow_credentials:
        cors_status = CheckStatus.FAIL
        cors_detail = "wildcard origin combined with credentials"
    elif not origins and production:
        cors_status = CheckStatus.FAIL
        cors_detail = "no allowed origins configured"
    elif "*" in origins:
        cors_status = CheckStatus.WARN
        cors_detail = "wildcard origin (credentials disabled)"
    else:
        cors_status = CheckStatus.PASS
        cors_detail = f"{len(origins)} explicit origin(s)"
    checks.append(
        PostureCheck(
            key="cors",
            title="CORS allowlist",
            status=cors_status,
            detail=cors_detail,
            remediation="list explicit origins and never pair '*' with credentials",
        )
    )

    # -- shared state & audit ---------------------------------------------
    backend = security.shared_state_backend
    if backend == "memory":
        state_status = CheckStatus.FAIL if production else CheckStatus.WARN
        state_detail = "process-only state - lockouts and events are not shared"
    elif backend == "redis":
        state_status = CheckStatus.PASS
        state_detail = "Redis-backed lockouts and audit stream"
    else:
        state_status = CheckStatus.PASS
        state_detail = "Redis when reachable, per-process fallback otherwise"
    checks.append(
        PostureCheck(
            key="shared_state",
            title="Shared security state",
            status=state_status,
            detail=state_detail,
            remediation="set security.shared_state_backend: redis (or auto)",
        )
    )

    checks.append(
        PostureCheck(
            key="audit_sink",
            title="Audit retention sink",
            status=(CheckStatus.PASS if security.security_event_log_path else CheckStatus.WARN),
            detail=(
                f"events mirrored to {security.security_event_log_path}"
                if security.security_event_log_path
                else "no sink - only the bounded in-memory/Redis buffer is retained"
            ),
            remediation="set security.security_event_log_path for SIEM retention",
        )
    )

    checks.append(
        PostureCheck(
            key="same_origin_guard",
            title="Cross-origin mutation guard",
            status=(CheckStatus.PASS if security.enforce_same_origin else CheckStatus.WARN),
            detail=(
                "unsafe methods from foreign origins are refused"
                if security.enforce_same_origin
                else "disabled - browsers may drive state changes cross-site"
            ),
            remediation="set security.enforce_same_origin: true",
        )
    )

    return PostureReport(environment=config.environment, checks=tuple(checks))
