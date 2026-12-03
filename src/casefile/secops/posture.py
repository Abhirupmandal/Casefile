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
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from casefile.config import ApiSecurityConfig, AppConfig

_MAX_SANE_THRESHOLD = 20
_REQUIRED_CSP_DIRECTIVES = ("object-src", "base-uri", "frame-ancestors")


class CheckStatus(str, Enum):
    """Outcome of one posture check."""

    PASS: str = "PASS"  # nosec B105
    WARN: str = "WARN"  # nosec B105
    FAIL = "FAIL"


_CheckResult = tuple[CheckStatus, str, str]
_CheckFn = Callable[[ApiSecurityConfig, bool], _CheckResult]


@dataclass(frozen=True)
class PostureCheck:
    """One named control, its observed state, and how to fix it."""

    key: str
    title: str
    status: CheckStatus
    detail: str
    remediation: str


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


# -- helpers --------------------------------------------------------------


def _configured_token_count(security: ApiSecurityConfig) -> int:
    """Count configured production credentials without reading their values."""
    count = len(security.auth_tokens)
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


# -- check functions: each returns (status, detail, remediation) ----------


def _check_dev_auth(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "set security.allow_dev_auth: false and configure auth_tokens"
    if not security.allow_dev_auth:
        return (
            CheckStatus.PASS,
            "disabled - only configured production credentials are accepted",
            remediation,
        )
    return (
        CheckStatus.FAIL if production else CheckStatus.WARN,
        "enabled - static development tokens are accepted",
        remediation,
    )


def _check_dev_header_identity(security: ApiSecurityConfig, _production: bool) -> _CheckResult:
    remediation = "set security.allow_dev_header_auth: false"
    if security.allow_dev_header_auth:
        return (
            CheckStatus.FAIL,
            "enabled - X-Principal-Id / X-Principal-Role are trusted and spoofable",
            remediation,
        )
    return (
        CheckStatus.PASS,
        "disabled - identity is derived from the credential only",
        remediation,
    )


def _check_production_tokens(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "set CASEFILE_AUTH_TOKENS or security.auth_tokens"
    token_count = _configured_token_count(security)
    if production and token_count == 0:
        return (
            CheckStatus.FAIL,
            "none configured (not required outside production)",
            remediation,
        )
    return CheckStatus.PASS, f"{token_count} credential(s) configured", remediation


def _check_auth_throttle(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "enable security.enable_auth_throttle and lower the threshold"
    if not security.enable_auth_throttle:
        return (
            CheckStatus.FAIL if production else CheckStatus.WARN,
            "disabled - credential guessing is unbounded",
            remediation,
        )
    if security.auth_failure_threshold > _MAX_SANE_THRESHOLD:
        return (
            CheckStatus.WARN,
            f"threshold {security.auth_failure_threshold} is high; recommended {_MAX_SANE_THRESHOLD} or lower",
            remediation,
        )
    return (
        CheckStatus.PASS,
        f"lockout after {security.auth_failure_threshold} failures in {security.auth_failure_window_seconds:g}s",
        remediation,
    )


def _check_security_headers(security: ApiSecurityConfig, _production: bool) -> _CheckResult:
    remediation = "set security.enable_security_headers: true"
    if security.enable_security_headers:
        return (
            CheckStatus.PASS,
            "enabled - CSP, framing, COOP/CORP and no-store are emitted",
            remediation,
        )
    return (
        CheckStatus.FAIL,
        "disabled - responses carry no defense-in-depth headers",
        remediation,
    )


def _check_content_security_policy(security: ApiSecurityConfig, _production: bool) -> _CheckResult:
    remediation = (
        "add object-src 'none'; base-uri 'none'; frame-ancestors 'none' "
        "to security.content_security_policy"
    )
    csp = security.content_security_policy
    missing = [d for d in _REQUIRED_CSP_DIRECTIVES if d not in csp.lower()]
    if missing:
        return CheckStatus.FAIL, f"missing directive(s): {', '.join(missing)}", remediation
    if _script_src_allows_inline(csp):
        return CheckStatus.WARN, "script-src allows 'unsafe-inline'", remediation
    return (
        CheckStatus.PASS,
        "object-src, base-uri and frame-ancestors are locked down",
        remediation,
    )


def _check_hsts(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "set security.strict_transport_security: true"
    if security.strict_transport_security:
        return CheckStatus.PASS, "enabled with includeSubDomains", remediation
    return (
        CheckStatus.FAIL if production else CheckStatus.WARN,
        "disabled - clients may downgrade to plain HTTP",
        remediation,
    )


def _check_host_allowlist(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "set security.enforce_allowed_hosts: true and list concrete hosts"
    hosts = security.allowed_hosts
    if "*" in hosts:
        return (
            CheckStatus.FAIL,
            "wildcard host allowlist accepts any Host header",
            remediation,
        )
    if not security.enforce_allowed_hosts:
        if production:
            return CheckStatus.FAIL, "allowlist defined but not enforced", remediation
        return (
            CheckStatus.WARN,
            f"{len(hosts)} host(s) configured but enforcement is off",
            remediation,
        )
    return CheckStatus.PASS, f"enforced over {len(hosts)} host(s)", remediation


def _check_cors(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "list explicit origins and never pair '*' with credentials"
    origins = security.cors_allowed_origins
    if "*" in origins and security.cors_allow_credentials:
        return (
            CheckStatus.FAIL,
            "wildcard origin combined with credentials",
            remediation,
        )
    if not origins and production:
        return CheckStatus.FAIL, "no allowed origins configured", remediation
    if "*" in origins:
        return CheckStatus.WARN, "wildcard origin (credentials disabled)", remediation
    return CheckStatus.PASS, f"{len(origins)} explicit origin(s)", remediation


def _check_shared_state(security: ApiSecurityConfig, production: bool) -> _CheckResult:
    remediation = "set security.shared_state_backend: redis (or auto)"
    backend = security.shared_state_backend
    if backend == "memory":
        return (
            CheckStatus.FAIL if production else CheckStatus.WARN,
            "process-only state - lockouts and events are not shared",
            remediation,
        )
    if backend == "redis":
        return CheckStatus.PASS, "Redis-backed lockouts and audit stream", remediation
    return (
        CheckStatus.PASS,
        "Redis when reachable, per-process fallback otherwise",
        remediation,
    )


# -- table of posture checks ----------------------------------------------

_POSTURE_TABLE: tuple[tuple[str, str, _CheckFn], ...] = (
    ("dev_auth", "Development authentication", _check_dev_auth),
    ("dev_header_identity", "Header-based identity", _check_dev_header_identity),
    ("production_tokens", "Production credentials", _check_production_tokens),
    ("auth_throttle", "Authentication failure lockout", _check_auth_throttle),
    ("security_headers", "Security headers", _check_security_headers),
    ("content_security_policy", "Content Security Policy", _check_content_security_policy),
    ("hsts", "HTTP Strict Transport Security", _check_hsts),
    ("host_allowlist", "Host allowlist", _check_host_allowlist),
    ("cors", "CORS allowlist", _check_cors),
    ("shared_state", "Shared security state", _check_shared_state),
)


def evaluate_posture(config: AppConfig) -> PostureReport:
    """Audit the hardening controls of ``config`` and return a report."""
    security = config.security
    production = config.environment == "production"

    checks: list[PostureCheck] = []
    for key, title, fn in _POSTURE_TABLE:
        status, detail, remediation = fn(security, production)
        checks.append(PostureCheck(key, title, status, detail, remediation))

    return PostureReport(environment=config.environment, checks=tuple(checks))
