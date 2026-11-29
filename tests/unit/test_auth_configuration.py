"""Startup authentication configuration for the API.

Two surfaces are covered:

- ``_resolve_production_tokens``: turns ``security.auth_tokens`` plus the
  ``CASEFILE_AUTH_TOKENS`` JSON envelope into the token -> principal map that
  ``ProductionAuthProvider`` consumes.
- the ``create_app`` gate itself: production must have tokens, and development
  authentication must be opted into explicitly, so an unconfigured deployment
  refuses to boot instead of accepting arbitrary callers.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI

from casefile.api.app import _resolve_production_tokens, create_app
from casefile.api.auth import DevAuthProvider, ProductionAuthProvider, Role, get_auth_provider
from casefile.config import ApiSecurityConfig, AppConfig


@pytest.fixture(autouse=True)
def _clean_auth_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never inherit auth settings from the developer's shell."""
    monkeypatch.delenv("CASEFILE_AUTH_TOKENS", raising=False)
    monkeypatch.delenv("CASEFILE_ALLOW_DEV_AUTH", raising=False)


def _config(
    environment: str = "production",
    *,
    auth_mode: str | None = None,
    allow_dev_auth: bool = False,
    allow_dev_header_auth: bool = False,
    auth_tokens: dict[str, dict[str, str]] | None = None,
) -> AppConfig:
    security = ApiSecurityConfig(
        auth_mode=auth_mode or ("production" if environment == "production" else "development"),
        allow_dev_auth=allow_dev_auth,
        allow_dev_header_auth=allow_dev_header_auth,
        auth_tokens=auth_tokens or {},  # type: ignore[arg-type]
    )
    return AppConfig(environment=environment, security=security)


def _create(tmp_path: Path, config: AppConfig) -> FastAPI:
    return create_app(config=config, database_url=f"sqlite:///{tmp_path / 'gate.db'}")


class TestResolveProductionTokens:
    """Resolution of the production token map."""

    def test_tokens_come_from_the_environment_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CASEFILE_AUTH_TOKENS",
            json.dumps(
                {
                    "tok-env": {
                        "principal_id": "ops-env",
                        "role": "operator",
                        "display_name": "Ops Env",
                    }
                }
            ),
        )

        principals = _resolve_production_tokens(_config())

        assert principals == {"tok-env": ("ops-env", Role.OPERATOR, "Ops Env")}

    def test_tokens_come_from_config(self) -> None:
        config = _config(
            auth_tokens={
                "tok-config": {
                    "principal_id": "ops-config",
                    "role": "CLAIM_REVIEWER",
                    "display_name": "Ops Config",
                }
            }
        )

        principals = _resolve_production_tokens(config)

        assert principals == {"tok-config": ("ops-config", Role.CLAIM_REVIEWER, "Ops Config")}

    def test_display_name_falls_back_to_principal_id(self) -> None:
        config = _config(
            auth_tokens={"tok-config": {"principal_id": "ops-1", "role": "ADMIN"}},
        )

        principals = _resolve_production_tokens(config)

        assert principals["tok-config"] == ("ops-1", Role.ADMIN, "ops-1")

    def test_environment_entries_override_config_entries(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = _config(
            auth_tokens={
                "shared": {"principal_id": "from-config", "role": "VIEWER"},
            }
        )
        monkeypatch.setenv(
            "CASEFILE_AUTH_TOKENS",
            json.dumps({"shared": {"principal_id": "from-env", "role": "OPERATOR"}}),
        )

        principals = _resolve_production_tokens(config)

        assert principals["shared"] == ("from-env", Role.OPERATOR, "from-env")

    def test_malformed_json_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CASEFILE_AUTH_TOKENS", "{not json")

        with pytest.raises(RuntimeError, match="must contain valid JSON"):
            _resolve_production_tokens(_config())

    def test_non_object_json_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CASEFILE_AUTH_TOKENS", '["tok"]')

        with pytest.raises(RuntimeError, match="must be a JSON object"):
            _resolve_production_tokens(_config())

    def test_unknown_role_is_rejected(self) -> None:
        config = _config(auth_tokens={"tok": {"principal_id": "ops-1", "role": "WIZARD"}})

        with pytest.raises(RuntimeError, match="Invalid role 'WIZARD'"):
            _resolve_production_tokens(config)

    def test_entry_without_a_principal_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CASEFILE_AUTH_TOKENS", json.dumps({"tok": {"role": "OPERATOR"}}))

        with pytest.raises(RuntimeError, match="Invalid production token entry"):
            _resolve_production_tokens(_config())

    def test_non_mapping_entry_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CASEFILE_AUTH_TOKENS", json.dumps({"tok": "ops-1"}))

        with pytest.raises(RuntimeError, match="Invalid production token entry"):
            _resolve_production_tokens(_config())

    def test_empty_configuration_resolves_to_no_principals(self) -> None:
        assert _resolve_production_tokens(_config()) == {}


class TestStartupAuthGate:
    """``create_app`` must refuse to boot without an authentication story."""

    def test_production_without_tokens_refuses_to_start(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="Production authentication is not configured"):
            _create(tmp_path, _config())

    def test_production_token_with_an_unknown_role_refuses_to_start(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "CASEFILE_AUTH_TOKENS", json.dumps({"tok": {"principal_id": "ops-1", "role": "WIZARD"}})
        )

        with pytest.raises(RuntimeError, match="Invalid role"):
            _create(tmp_path, _config())

    def test_production_with_tokens_starts_with_the_production_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "CASEFILE_AUTH_TOKENS",
            json.dumps({"tok": {"principal_id": "ops-1", "role": "OPERATOR"}}),
        )

        app = _create(tmp_path, _config())

        assert isinstance(app, FastAPI)
        provider = get_auth_provider()
        assert isinstance(provider, ProductionAuthProvider)

    def test_auth_mode_production_is_treated_as_production(self, tmp_path: Path) -> None:
        # Even in the development environment, an explicit production auth mode
        # may not silently fall back to development tokens.
        with pytest.raises(RuntimeError, match="Production authentication is not configured"):
            _create(tmp_path, _config("development", auth_mode="production"))

    def test_development_refuses_unless_dev_auth_is_enabled(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="Refusing to start with development authentication"):
            _create(tmp_path, _config("development"))

    def test_development_opt_in_via_config(self, tmp_path: Path) -> None:
        app = _create(tmp_path, _config("development", allow_dev_auth=True))

        assert isinstance(app, FastAPI)
        assert isinstance(get_auth_provider(), DevAuthProvider)

    def test_development_opt_in_via_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CASEFILE_ALLOW_DEV_AUTH", "1")

        app = _create(tmp_path, _config("development"))

        assert isinstance(app, FastAPI)
        assert isinstance(get_auth_provider(), DevAuthProvider)

    def test_development_opt_in_env_accepts_truthy_spellings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for value in ("1", "true", "YES", "on"):
            monkeypatch.setenv("CASEFILE_ALLOW_DEV_AUTH", value)
            assert isinstance(_create(tmp_path, _config("development")), FastAPI)

        monkeypatch.setenv("CASEFILE_ALLOW_DEV_AUTH", "0")
        with pytest.raises(RuntimeError):
            _create(tmp_path, _config("development"))

    def test_test_environment_is_allowed_without_opt_in(self, tmp_path: Path) -> None:
        assert isinstance(_create(tmp_path, _config("test")), FastAPI)

    def test_header_identity_follows_the_explicit_flag(self, tmp_path: Path) -> None:
        _create(tmp_path, _config("development", allow_dev_auth=True))
        default_provider = get_auth_provider()
        assert isinstance(default_provider, DevAuthProvider)
        assert default_provider.allow_header_identity is False

        _create(tmp_path, _config("development", allow_dev_auth=True, allow_dev_header_auth=True))
        permissive_provider = get_auth_provider()
        assert isinstance(permissive_provider, DevAuthProvider)
        assert permissive_provider.allow_header_identity is True

    def test_header_identity_is_ignored_when_not_opted_in(self, tmp_path: Path) -> None:
        _create(tmp_path, _config("development", allow_dev_auth=True))
        provider = get_auth_provider()
        assert isinstance(provider, DevAuthProvider)

        principal = provider.authenticate(x_principal_id="attacker", x_principal_role="ADMIN")

        assert principal is None
