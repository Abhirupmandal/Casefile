"""Security Tests: SecOps tooling (posture, credential digests, event inspection).

Covers:
- ``casefile security posture`` checks, strict mode and non-zero exits
- ``casefile security digest`` / ``verify`` round trips and guard rails
- ``casefile security events`` text and JSON output on the active backend
- The posture and event helpers used by those commands
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from casefile.api.security import SecurityEventLog, digest_token
from casefile.cli import main
from casefile.config import ApiSecurityConfig, AppConfig, ProductionTokenConfig, load_config
from casefile.secops.events import collect_security_events
from casefile.secops.posture import CheckStatus, evaluate_posture
from casefile.secops.tokens import digest_credential, verify_credential

_TOKEN = "token-value-1234567890"


def _hardened_production_config() -> AppConfig:
    return AppConfig(
        environment="production",
        security=ApiSecurityConfig(
            allowed_hosts=["casefile.internal"],
            enforce_allowed_hosts=True,
            strict_transport_security=True,
            shared_state_backend="redis",
            security_event_log_path="var/log/casefile-security.jsonl",
            auth_tokens={
                digest_token("prod-token-abcdef1234567890"): ProductionTokenConfig(
                    principal_id="ops-1", role="OPERATOR", display_name="Ops One"
                )
            },
        ),
    )


def _status_for(config: AppConfig, key: str) -> CheckStatus:
    report = evaluate_posture(config)
    for check in report.checks:
        if check.key == key:
            return check.status
    raise AssertionError(f"no posture check named {key!r}")


def _write_insecure_production_config(tmp_path: Path, name: str) -> Path:
    """Write a production config that fail-closed validation rejects."""
    config_file = tmp_path / name
    config_file.write_text(
        "security:\n"
        '  allowed_hosts: ["*"]\n'
        "  enforce_allowed_hosts: false\n"
        "  strict_transport_security: false\n"
        "  shared_state_backend: memory\n",
        encoding="utf-8",
    )
    return config_file


# ---------------------------------------------------------------------------
# Posture audit
# ---------------------------------------------------------------------------


def test_hardened_production_config_has_no_findings() -> None:
    report = evaluate_posture(_hardened_production_config())
    assert report.failures == ()
    assert report.warnings == ()
    assert report.passed(strict=True)
    assert report.counts()["PASS"] == len(report.checks)


def test_development_config_only_warns() -> None:
    report = evaluate_posture(AppConfig(environment="development"))
    assert report.failures == ()
    assert report.passed()
    assert {check.key for check in report.warnings} >= {"hsts", "host_allowlist"}


def test_posture_flags_spoofable_header_identity() -> None:
    config = AppConfig(
        environment="test",
        security=ApiSecurityConfig(allow_dev_header_auth=True),
    )
    assert _status_for(config, "dev_header_identity") is CheckStatus.FAIL


def test_posture_flags_incomplete_content_security_policy() -> None:
    config = AppConfig(
        environment="test",
        security=ApiSecurityConfig(content_security_policy="default-src 'self';"),
    )
    report = evaluate_posture(config)
    check = next(item for item in report.checks if item.key == "content_security_policy")
    assert check.status is CheckStatus.FAIL
    assert "object-src" in check.detail


def test_posture_flags_wildcard_hosts() -> None:
    config = AppConfig(
        environment="test",
        security=ApiSecurityConfig(allowed_hosts=["*"], enforce_allowed_hosts=True),
    )
    assert _status_for(config, "host_allowlist") is CheckStatus.FAIL


def test_posture_flags_memory_only_state_in_production() -> None:
    config = _hardened_production_config().model_copy(deep=True)
    config.security.shared_state_backend = "memory"
    assert _status_for(config, "shared_state") is CheckStatus.FAIL


def test_posture_flags_disabled_throttle_in_production() -> None:
    config = _hardened_production_config().model_copy(deep=True)
    config.security.enable_auth_throttle = False
    assert _status_for(config, "auth_throttle") is CheckStatus.FAIL


def test_posture_flags_missing_production_credentials() -> None:
    config = _hardened_production_config().model_copy(deep=True)
    config.security.auth_tokens = {}
    assert _status_for(config, "production_tokens") is CheckStatus.FAIL


def test_posture_report_serialises_to_json() -> None:
    payload = evaluate_posture(_hardened_production_config()).to_dict()
    assert payload["environment"] == "production"
    assert payload["ok"] is True
    assert payload["failures"] == []
    assert {"key", "title", "status", "detail", "remediation"} <= set(payload["checks"][0])


# ---------------------------------------------------------------------------
# Credential helpers
# ---------------------------------------------------------------------------


def test_digest_credential_matches_the_api_primitive() -> None:
    assert digest_credential(_TOKEN) == digest_token(_TOKEN)


def test_digest_credential_rejects_short_tokens() -> None:
    with pytest.raises(ValueError, match="at least 16 characters"):
        digest_credential("short")


def test_verify_credential_accepts_token_and_digest() -> None:
    assert verify_credential(_TOKEN, _TOKEN)
    assert verify_credential(_TOKEN, digest_token(_TOKEN))
    assert not verify_credential(_TOKEN, digest_token("a-different-token-1234"))


# ---------------------------------------------------------------------------
# CLI: digest / verify
# ---------------------------------------------------------------------------


def test_cli_digest_prints_a_digest() -> None:
    result = CliRunner().invoke(main, ["security", "digest", _TOKEN])
    assert result.exit_code == 0
    assert result.output.strip() == digest_token(_TOKEN)


def test_cli_digest_reads_stdin() -> None:
    result = CliRunner().invoke(main, ["security", "digest", "--stdin"], input=_TOKEN + "\n")
    assert result.exit_code == 0
    assert result.output.strip() == digest_token(_TOKEN)


def test_cli_digest_rejects_weak_tokens() -> None:
    result = CliRunner().invoke(main, ["security", "digest", "weak"])
    assert result.exit_code != 0
    assert "at least 16 characters" in result.output


def test_cli_digest_requires_input() -> None:
    result = CliRunner().invoke(main, ["security", "digest"])
    assert result.exit_code != 0
    assert "provide a TOKEN argument" in result.output


def test_cli_verify_reports_match_and_mismatch() -> None:
    runner = CliRunner()
    matched = runner.invoke(main, ["security", "verify", _TOKEN, "--digest", digest_token(_TOKEN)])
    assert matched.exit_code == 0
    assert "OK" in matched.output

    mismatched = runner.invoke(
        main, ["security", "verify", _TOKEN, "--digest", digest_token("other-token-1234567890")]
    )
    assert mismatched.exit_code == 1
    assert "MISMATCH" in mismatched.output


# ---------------------------------------------------------------------------
# CLI: posture
# ---------------------------------------------------------------------------


def test_cli_posture_passes_on_test_environment() -> None:
    result = CliRunner().invoke(main, ["security", "posture", "--env", "test"])
    assert result.exit_code == 0
    assert "Security posture: test environment" in result.output


def test_cli_posture_strict_mode_fails_on_warnings() -> None:
    result = CliRunner().invoke(main, ["security", "posture", "--env", "test", "--strict"])
    assert result.exit_code == 1
    assert "WARN" in result.output


def test_cli_posture_fails_on_insecure_config_file(tmp_path: Path) -> None:
    config_file = tmp_path / "insecure.yaml"
    config_file.write_text("security:\n  allow_dev_header_auth: true\n", encoding="utf-8")

    result = CliRunner().invoke(
        main,
        ["security", "posture", "--env", "test", "--config", str(config_file)],
    )
    assert result.exit_code == 1
    assert "Header-based identity" in result.output
    assert "FAIL" in result.output


def test_cli_posture_audits_insecure_production_config(tmp_path: Path) -> None:
    """Fail-closed validation rejects the config, but the audit still lists every check."""
    config_file = _write_insecure_production_config(tmp_path, "insecure-production.yaml")
    with pytest.raises(ValueError, match="Insecure configuration"):
        load_config(env="production", config_file=config_file)

    result = CliRunner().invoke(
        main,
        ["security", "posture", "--env", "production", "--config", str(config_file)],
    )
    assert result.exit_code == 1
    assert "configuration rejected" not in result.output
    assert "Security posture: production environment" in result.output
    for title in (
        "Production credentials",
        "HTTP Strict Transport Security",
        "Host allowlist",
        "Shared security state",
    ):
        assert f"[FAIL] {title}:" in result.output

    report = evaluate_posture(
        load_config(env="production", config_file=config_file, validate=False)
    )
    check_lines = [line for line in result.output.splitlines() if line.startswith("[")]
    assert len(check_lines) == len(report.checks)
    assert sum(line.startswith("[FAIL]") for line in check_lines) == len(report.failures)


def test_cli_posture_emits_json_for_insecure_production_config(tmp_path: Path) -> None:
    """--json-output reports per-check findings instead of rejecting the config."""
    config_file = _write_insecure_production_config(tmp_path, "insecure-production-json.yaml")
    result = CliRunner().invoke(
        main,
        [
            "security",
            "posture",
            "--env",
            "production",
            "--config",
            str(config_file),
            "--json-output",
        ],
    )
    assert result.exit_code == 1
    assert "configuration rejected" not in result.output
    payload = json.loads(result.output)
    assert payload["environment"] == "production"
    assert payload["ok"] is False
    failed = [check["key"] for check in payload["checks"] if check["status"] == "FAIL"]
    assert {"host_allowlist", "hsts", "shared_state", "production_tokens"} <= set(failed)
    assert payload["failures"] == failed
    assert all(check["detail"] for check in payload["checks"])


def test_cli_posture_emits_json() -> None:
    result = CliRunner().invoke(main, ["security", "posture", "--env", "test", "--json-output"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["environment"] == "test"
    assert payload["ok"] is True
    assert isinstance(payload["checks"], list)


# ---------------------------------------------------------------------------
# CLI: events
# ---------------------------------------------------------------------------


def test_collect_security_events_reads_the_active_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_state(**kwargs: Any) -> tuple[SecurityEventLog, None]:
        log = SecurityEventLog(capacity=8)
        log.emit("auth.failure", outcome="denied")
        log.emit("auth.lockout", outcome="throttled")
        return log, None

    monkeypatch.setattr("casefile.secops.events.build_security_state", _fake_state)

    summary = collect_security_events(AppConfig(environment="test"), limit=1)
    assert summary.backend.startswith("memory")
    assert summary.counts["auth.failure"] == 1
    assert summary.counts["auth.lockout"] == 1
    assert len(summary.events) == 1


def test_collect_security_events_validates_limit() -> None:
    with pytest.raises(ValueError, match="limit must be between"):
        collect_security_events(AppConfig(environment="test"), limit=0)


def test_reading_events_does_not_pollute_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import redis

    class _Unavailable:
        def __getattr__(self, name: str) -> Any:
            def _fail(*args: Any, **kwargs: Any) -> Any:
                raise ConnectionError("redis unavailable")

            return _fail

    monkeypatch.setattr(redis, "Redis", lambda **kwargs: _Unavailable())
    summary = collect_security_events(AppConfig(environment="test"), limit=5)
    assert summary.backend == "memory (Redis unavailable)"
    assert "security.state_degraded" not in summary.counts


def test_cli_events_reports_backend_and_totals() -> None:
    result = CliRunner().invoke(main, ["security", "events", "--env", "test"])
    assert result.exit_code == 0
    assert "Security events (backend:" in result.output


def test_lazy_package_exports_still_resolve() -> None:
    import casefile.api as api

    assert callable(api.create_app)
    assert api.Role.ADMIN.value == "ADMIN"
    with pytest.raises(AttributeError):
        api.__getattr__("definitely_not_exported")


def test_importing_security_primitives_does_not_build_the_app() -> None:
    """The tooling imports stay cheap: no database, no default application."""
    import subprocess
    import sys

    code = (
        "import sys; import casefile.secops.posture; "
        "assert 'casefile.api.app' not in sys.modules, 'app built on import'; "
        "print('ok')"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok" in completed.stdout


def test_cli_events_emits_json() -> None:
    result = CliRunner().invoke(main, ["security", "events", "--env", "test", "--json-output"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["backend"].startswith(("memory", "redis"))
    assert isinstance(payload["counts"], dict)
    assert isinstance(payload["events"], list)
