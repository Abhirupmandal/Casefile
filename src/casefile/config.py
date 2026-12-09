"""
CASEFILE Strongly-Typed Configuration Foundation

Loads and validates environment and YAML configurations using Pydantic v2.
Supports environment variable expansion (${VAR} or ${VAR:-default})
and clean separation of development and test environments.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, SecretStr

# Regex for matching environment variable patterns: ${VAR} or ${VAR:-default}
ENV_VAR_PATTERN = re.compile(r"\$\{(\w+)(?::-(.*?))?\}")


def _expand_env_vars(raw: str) -> str:
    """Expand ${VAR} and ${VAR:-default} patterns using os.environ."""

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        default_val = match.group(2) if match.group(2) is not None else ""
        return os.environ.get(var_name, default_val)

    return ENV_VAR_PATTERN.sub(_replace, raw)


def _deep_expand(val: Any) -> Any:
    """Recursively expand environment variables in dicts, lists, and strings."""
    if isinstance(val, str):
        return _expand_env_vars(val)
    elif isinstance(val, dict):
        return {k: _deep_expand(v) for k, v in val.items()}
    elif isinstance(val, list):
        return [_deep_expand(item) for item in val]
    return val


class DatabaseConfig(BaseModel):
    """SQLite local persistence settings.

    The database location is a URL so file paths stay in configuration, not
    in source code. Override with the CASEFILE_DATABASE_URL environment
    variable; SQLite is the default. No server, host, port, or password.
    """

    url: str = Field(default="sqlite:///./casefile.db")

    @property
    def path(self) -> str:
        """Return the filesystem path (or ':memory:') for a sqlite:// URL."""
        prefix = "sqlite:///"
        if self.url == "sqlite:///:memory:":
            return ":memory:"
        if self.url.startswith(prefix):
            return self.url[len(prefix) :] or ":memory:"
        raise ValueError(f"Unsupported database URL scheme: {self.url!r}")


class RedisConfig(BaseModel):
    """Redis caching and rate limiting configuration."""

    host: str = Field(default="localhost")
    port: int = Field(default=6379, ge=1, le=65535)
    db: int = Field(default=0, ge=0)
    max_connections: int = Field(default=50, ge=1)
    socket_timeout: int = Field(default=5, ge=1)

    @property
    def url(self) -> str:
        """Construct Redis connection string."""
        return f"redis://{self.host}:{self.port}/{self.db}"


class OpenAIProviderConfig(BaseModel):
    """OpenAI provider credentials and endpoint settings."""

    api_key: SecretStr = Field(default=SecretStr(""))
    organization: SecretStr = Field(default=SecretStr(""))
    base_url: str = Field(default="https://api.openai.com/v1")


class AnthropicProviderConfig(BaseModel):
    """Anthropic provider credentials and endpoint settings."""

    api_key: SecretStr = Field(default=SecretStr(""))
    base_url: str = Field(default="https://api.anthropic.com/v1")


class LLMConfig(BaseModel):
    """LLM provider configurations."""

    openai: OpenAIProviderConfig = Field(default_factory=OpenAIProviderConfig)
    anthropic: AnthropicProviderConfig = Field(default_factory=AnthropicProviderConfig)


class AgentModelConfig(BaseModel):
    """Individual agent execution parameters."""

    provider: str = Field(default="anthropic")
    model: str = Field(default="claude-3-5-sonnet-20241022")
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=1)


class AgentsConfig(BaseModel):
    """All agent specifications."""

    supervisor: AgentModelConfig = Field(
        default_factory=lambda: AgentModelConfig(
            provider="anthropic", model="claude-3-5-sonnet-20241022", temperature=0.0
        )
    )
    extractor: AgentModelConfig = Field(
        default_factory=lambda: AgentModelConfig(
            provider="anthropic", model="claude-3-5-sonnet-20241022", temperature=0.0
        )
    )
    investigator: AgentModelConfig = Field(
        default_factory=lambda: AgentModelConfig(provider="openai", model="gpt-4o", temperature=0.3)
    )
    reviewer: AgentModelConfig = Field(
        default_factory=lambda: AgentModelConfig(
            provider="anthropic", model="claude-3-5-sonnet-20241022", temperature=0.0
        )
    )


class BudgetConfig(BaseModel):
    """Default multi-dimensional budget limits."""

    max_input_tokens: int = Field(default=100_000, ge=1)
    max_output_tokens: int = Field(default=20_000, ge=1)
    max_total_tokens: int = Field(default=150_000, ge=1)
    max_cost_usd: Decimal = Field(default=Decimal("5.00"), gt=Decimal("0.00"))
    max_steps: int = Field(default=50, ge=1)
    max_execution_time_seconds: int = Field(default=1800, ge=1)
    max_rework_cycles: int = Field(default=3, ge=1)


class ToolConfig(BaseModel):
    """Settings for an individual external tool."""

    cache_ttl: int = Field(default=3600, ge=0)
    rate_limit: int = Field(default=100, ge=1)
    timeout: int = Field(default=5, ge=1)


class ToolsConfig(BaseModel):
    """Tool limits, timeouts, and cache TTL configuration."""

    policy_lookup: ToolConfig = Field(
        default_factory=lambda: ToolConfig(cache_ttl=3600, rate_limit=100, timeout=5)
    )
    claim_history_lookup: ToolConfig = Field(
        default_factory=lambda: ToolConfig(cache_ttl=3600, rate_limit=50, timeout=5)
    )
    repair_cost_lookup: ToolConfig = Field(
        default_factory=lambda: ToolConfig(cache_ttl=3600, rate_limit=100, timeout=5)
    )
    fraud_signal_lookup: ToolConfig = Field(
        default_factory=lambda: ToolConfig(cache_ttl=1800, rate_limit=50, timeout=5)
    )
    document_retrieval: ToolConfig = Field(
        default_factory=lambda: ToolConfig(cache_ttl=7200, rate_limit=20, timeout=10)
    )


class ExternalServiceConfig(BaseModel):
    """Configuration for an external API service (Phase 9 §B)."""

    base_url: str = Field(default="http://localhost:8080")
    api_key: SecretStr = Field(default=SecretStr(""))
    timeout: float = Field(default=5.0, gt=0)
    max_retries: int = Field(default=3, ge=0)
    backoff_factor: float = Field(default=0.2, ge=0)


class ExternalServicesConfig(BaseModel):
    """Settings for external microservice providers (Phase 9 §B)."""

    policy_service: ExternalServiceConfig = Field(
        default_factory=lambda: ExternalServiceConfig(base_url="http://policy-service.internal")
    )
    claims_history_service: ExternalServiceConfig = Field(
        default_factory=lambda: ExternalServiceConfig(base_url="http://claims-history.internal")
    )
    repair_cost_service: ExternalServiceConfig = Field(
        default_factory=lambda: ExternalServiceConfig(base_url="http://repair-cost.internal")
    )
    fraud_scoring_service: ExternalServiceConfig = Field(
        default_factory=lambda: ExternalServiceConfig(base_url="http://fraud-scoring.internal")
    )
    document_storage_service: ExternalServiceConfig = Field(
        default_factory=lambda: ExternalServiceConfig(base_url="http://document-storage.internal")
    )


class TracingConfig(BaseModel):
    """OpenTelemetry tracing exporter settings."""

    enabled: bool = Field(default=True)
    exporter: str = Field(default="jaeger")
    endpoint: str = Field(default="http://localhost:14268/api/traces")
    otlp_endpoint: str = Field(default="http://localhost:4318")
    sampling_rate: float = Field(default=1.0, ge=0.0, le=1.0)


class MetricsConfig(BaseModel):
    """OpenTelemetry metrics exporter settings."""

    enabled: bool = Field(default=True)
    exporter: str = Field(default="prometheus")
    endpoint: str = Field(default="http://localhost:9090")


class LoggingConfig(BaseModel):
    """Structured logging configuration."""

    level: str = Field(default="DEBUG")
    format: str = Field(default="json")
    output: str = Field(default="stdout")


class ObservabilityConfig(BaseModel):
    """Full telemetry and logging settings."""

    service_name: str = Field(default="casefile")
    environment: str = Field(default="development")
    tracing: TracingConfig = Field(default_factory=TracingConfig)
    metrics: MetricsConfig = Field(default_factory=MetricsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


class CheckpointingConfig(BaseModel):
    """Checkpoint creation and retention policy."""

    enabled: bool = Field(default=True)
    checkpoint_after_agent: bool = Field(default=True)
    checkpoint_on_budget_threshold: bool = Field(default=True)
    prune_after_completion: bool = Field(default=False)


class IdempotencyConfig(BaseModel):
    """Idempotency ledger retention and pruning.

    ``ttl_hours`` is the window inside which a repeated key replays its stored
    response; claims older than it are deleted by the periodic sweep every
    ``prune_interval_seconds``.

    The ``*_retention_days`` fields control how long rows are kept for the
    other durable tables before the periodic sweep deletes them.
    """

    ttl_hours: int = Field(default=72, ge=1)
    prune_enabled: bool = Field(default=True)
    prune_interval_seconds: int = Field(default=3600, ge=60)
    tool_invocations_retention_days: int = Field(default=90, ge=1)
    checkpoints_retention_days: int = Field(default=90, ge=1)
    audit_events_retention_days: int = Field(default=90, ge=1)


class HumanApprovalConfig(BaseModel):
    """Settings for the human-in-the-loop approval gate."""

    enabled: bool = Field(default=True)
    timeout_hours: int = Field(default=24, ge=1)
    notification_channels: list[str] = Field(default_factory=lambda: ["email", "slack"])


class AutoApprovalConfig(BaseModel):
    """Settings for automated approval of low-risk claims (Phase 11)."""

    enabled: bool = Field(default=False)
    max_claim_amount: Decimal = Field(default=Decimal("5000.00"), ge=Decimal("0.00"))
    min_confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    disallow_fraud_signals: bool = Field(default=True)
    max_rework_cycles: int = Field(default=0, ge=0)


class ProductionTokenConfig(BaseModel):
    """A production bearer/API token mapped to a principal and role."""

    principal_id: str = Field(..., min_length=1, max_length=200)
    role: str = Field(..., min_length=1, max_length=50)
    display_name: str = Field(default="", max_length=200)


class ApiSecurityConfig(BaseModel):
    """Production API security and network parameters."""

    debug: bool = Field(default=False)
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "casefile.internal"]
    )
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ]
    )
    cors_allow_credentials: bool = Field(default=True)
    max_request_body_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)
    max_description_length: int = Field(default=10_000, ge=100)
    auth_mode: str = Field(default="development")
    # Development authentication is refused unless explicitly enabled.
    allow_dev_auth: bool = Field(default=False)
    # Spoofable X-Principal-Id / X-Principal-Role identity is disabled by default.
    allow_dev_header_auth: bool = Field(default=False)
    # Production tokens may be supplied here or via CASEFILE_AUTH_TOKENS (JSON).
    auth_tokens: dict[str, ProductionTokenConfig] = Field(default_factory=dict)
    enable_security_headers: bool = Field(default=True)
    content_security_policy: str = Field(
        default=(
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline' fonts.googleapis.com; "
            "font-src 'self' fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'; "
            "form-action 'self';"
        )
    )
    strict_transport_security: bool = Field(default=False)
    # --- Advanced hardening (Phase 13) -------------------------------------
    # Host-header allowlist enforcement (rejects Host poisoning at the edge).
    enforce_allowed_hosts: bool = Field(default=False)
    # Refuse state-changing requests a browser marks as cross-site.
    enforce_same_origin: bool = Field(default=True)
    # Progressive per-client lockout after repeated authentication failures.
    enable_auth_throttle: bool = Field(default=True)
    auth_failure_threshold: int = Field(default=8, ge=3, le=100)
    auth_failure_window_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    auth_failure_lockout_cap_seconds: float = Field(default=300.0, ge=5.0, le=86400.0)
    # Authenticated API responses must not be stored by shared caches.
    no_store_api_responses: bool = Field(default=True)
    # Bounded in-memory security audit stream (optionally mirrored to a file).
    security_event_buffer_size: int = Field(default=512, ge=16, le=65536)
    security_event_log_path: str | None = Field(default=None)
    # Where auth-failure counters and the audit stream live. ``auto`` uses Redis
    # when it answers (shared by every worker) and otherwise keeps state local.
    shared_state_backend: Literal["auto", "memory", "redis"] = Field(default="auto")


class AppConfig(BaseModel):
    """Root configuration model for CASEFILE."""

    environment: str = Field(default="development")
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    checkpointing: CheckpointingConfig = Field(default_factory=CheckpointingConfig)
    idempotency: IdempotencyConfig = Field(default_factory=IdempotencyConfig)
    human_approval: HumanApprovalConfig = Field(default_factory=HumanApprovalConfig)
    auto_approval: AutoApprovalConfig = Field(default_factory=AutoApprovalConfig)
    security: ApiSecurityConfig = Field(default_factory=ApiSecurityConfig)
    external_services: ExternalServicesConfig = Field(default_factory=ExternalServicesConfig)

    def validate_production(self) -> None:
        """Enforce fail-closed checks on security-critical parameters in production."""
        if self.environment == "production":
            if self.security.debug:
                raise ValueError("Insecure configuration: debug cannot be True in production")
            if self.security.cors_allow_credentials and "*" in self.security.cors_allowed_origins:
                raise ValueError(
                    "Insecure configuration: wildcard CORS origin with credentials is not permitted in production"
                )
            if not self.security.cors_allowed_origins:
                raise ValueError(
                    "Insecure configuration: cors_allowed_origins must not be empty in production"
                )
            if "*" in self.security.allowed_hosts:
                raise ValueError(
                    "Insecure configuration: wildcard allowed_hosts is not permitted in production"
                )
            if not self.security.enforce_allowed_hosts:
                raise ValueError(
                    "Insecure configuration: enforce_allowed_hosts must be enabled in production"
                )
            if not self.security.strict_transport_security:
                raise ValueError(
                    "Insecure configuration: strict_transport_security must be enabled in production"
                )
            if self.security.allow_dev_header_auth:
                raise ValueError(
                    "Insecure configuration: allow_dev_header_auth must be disabled in production"
                )
            if self.security.shared_state_backend == "memory":
                raise ValueError(
                    "Insecure configuration: memory-only security state is not permitted "
                    "in production (lockouts and audit events would not be shared across workers)"
                )


def load_config(
    env: str | None = None,
    config_file: str | Path | None = None,
    *,
    validate: bool = True,
) -> AppConfig:
    """
    Load configuration from YAML file and apply environment variable expansions.
    Defaults to CASEFILE_ENV or 'development'.

    When ``validate`` is True (the default) the production fail-closed checks
    run and may raise ``ValueError``. Pass ``validate=False`` to load an
    insecure configuration for auditing (e.g. ``casefile security posture``).
    """
    selected_env: str = (
        env if env is not None else (os.environ.get("CASEFILE_ENV") or "development")
    )

    if config_file is not None:
        target_path = Path(config_file)
    else:
        # Check standard config locations
        candidates = [
            Path("config") / f"{selected_env}.yaml",
            Path(__file__).resolve().parent.parent.parent / "config" / f"{selected_env}.yaml",
        ]
        target_path = next((p for p in candidates if p.exists()), candidates[0])

    if target_path.exists():
        with open(target_path, encoding="utf-8") as f:
            raw_yaml = yaml.safe_load(f) or {}
        expanded = _deep_expand(raw_yaml)
        expanded["environment"] = selected_env
        cfg = AppConfig.model_validate(expanded)
    else:
        # Fall back to defaults when the environment has no config file.
        cfg = AppConfig(environment=selected_env)
    if validate:
        cfg.validate_production()
    return cfg


@lru_cache(maxsize=4)
def get_config(env: str | None = None) -> AppConfig:
    """Cached singleton accessor for application configuration."""
    return load_config(env=env)
