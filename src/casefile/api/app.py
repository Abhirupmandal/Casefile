"""FastAPI Application Entry Point & Factory (Phase 7 §2, §3, §20).

Creates and configures the CASEFILE REST API:
- Explicit OpenAPI documentation with tags and security requirements
- Observability and tracing middleware
- Uniform structured error handlers (no leaked secrets or tracebacks)
- Versioned routing (/api/v1/...)
- Health and readiness probes
- Safe Operations Console static asset mounting (if present)
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import Engine

from casefile.api.auth import Role
from casefile.api.dependencies import set_api_service, set_config, set_idempotency_store
from casefile.api.errors import register_error_handlers
from casefile.api.middleware import ObservabilityMiddleware
from casefile.api.routes import (
    agents_router,
    approvals_router,
    audit_router,
    batches_router,
    checkpoints_router,
    claims_router,
    counter_offers_router,
    evaluations_router,
    feedback_router,
    health_router,
    metrics_router,

    replay_router,
    tools_router,
    workflows_router,
)
from casefile.api.routes.maintenance import alias_router as maintenance_alias_router
from casefile.api.routes.maintenance import router as maintenance_router
from casefile.api.service import ApiService
from casefile.config import AppConfig, ProductionTokenConfig, load_config

_STATIC_DIR = Path(__file__).parent / "static"
_SWAGGER_UI_DIR = _STATIC_DIR / "swagger"

# Vendored Swagger UI page: every asset is same-origin, and the initializer is an
# external script rather than an inline one, so the default CSP
# (script-src 'self') is satisfied without loosening it or reaching a CDN.
_SWAGGER_UI_HTML = """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>CASEFILE API - OpenAPI</title>
    <link rel="stylesheet" href="/swagger-static/swagger-ui.css" />
  </head>
  <body>
    <div id="swagger-ui"></div>
    <script src="/swagger-static/swagger-ui-bundle.js"></script>
    <script src="/swagger-static/swagger-init.js"></script>
  </body>
</html>
"""

OPENAPI_TAGS = [
    {"name": "Health", "description": "Liveness and readiness probes."},
    {"name": "Claims", "description": "Claim submission and intake."},
    {
        "name": "Batches",
        "description": "Batch claim processing and disaster scenario orchestration.",
    },
    {"name": "Workflows", "description": "Workflow execution status and audit history."},
    {
        "name": "Approvals",
        "description": "Human-in-the-loop approval queue and adjudication decisions.",
    },
    {
        "name": "Counter-Offers",
        "description": "Partial approval counter-offers and claimant negotiation lifecycle.",
    },
    {"name": "Checkpoints", "description": "Durable checkpoint metadata and integrity status."},
    {"name": "Replay", "description": "Deterministic simulation replay control."},
    {"name": "Agents", "description": "Sanitized agent execution telemetry and outputs."},
    {"name": "Tools", "description": "Sanitized external tool invocations and provenance."},
    {
        "name": "Evaluations",
        "description": "Deterministic evaluation scenarios and benchmark metrics.",
    },
    {"name": "Audit", "description": "Immutable system audit trail."},
    {"name": "Metrics", "description": "Real-time operational dashboard metrics."},
    {
        "name": "Feedback",
        "description": "Active learning adjuster feedback and agreement drift metrics.",
    },
]


def _resolve_production_tokens(app_config: AppConfig) -> dict[str, tuple[str, Role, str]]:
    """Build the production token map from config plus CASEFILE_AUTH_TOKENS."""
    entries: dict[str, object] = dict(app_config.security.auth_tokens)
    raw = os.environ.get("CASEFILE_AUTH_TOKENS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("CASEFILE_AUTH_TOKENS must contain valid JSON") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("CASEFILE_AUTH_TOKENS must be a JSON object")
        entries.update(parsed)

    principals: dict[str, tuple[str, Role, str]] = {}
    for token, entry in entries.items():
        if isinstance(entry, ProductionTokenConfig):
            cfg = entry
        elif isinstance(entry, dict):
            try:
                cfg = ProductionTokenConfig.model_validate(entry)
            except ValidationError as exc:
                raise RuntimeError(f"Invalid production token entry for {token!r}") from exc
        else:
            raise RuntimeError(f"Invalid production token entry for {token!r}")
        try:
            role = Role(cfg.role.upper())
        except ValueError as exc:
            raise RuntimeError(f"Invalid role {cfg.role!r} for production token {token!r}") from exc
        principals[token] = (cfg.principal_id, role, cfg.display_name or cfg.principal_id)
    return principals


def create_app(
    engine: Engine | None = None,
    config: AppConfig | None = None,
    database_url: str | None = None,
) -> FastAPI:
    """Create and configure the production FastAPI application instance."""
    app_config = config or load_config()
    set_config(app_config)

    # Initialize Service and register with dependencies
    db_url = database_url or app_config.database.url
    service = ApiService(engine=engine, database_url=db_url)
    set_api_service(service)

    # Idempotency claims live in the same durable ledger as the service's data,
    # so replicas sharing that database agree on which keys are already claimed.
    # Bind to the service's engine: create_app() may be called without one, and
    # an unbound store cannot claim or replay anything.
    from casefile.api.idempotency import IdempotencyStore
    from casefile.api.telemetry import configure_app_observability

    # Build the process-wide tracer/meter providers before the store exists, and
    # give the store the meters they own: a store with its own in-memory
    # CasefileMeters counts replays, conflicts and pruned rows where no
    # collector can see them.
    observability = configure_app_observability(app_config)

    idempotency_store = IdempotencyStore(
        service.engine,
        ttl_hours=app_config.idempotency.ttl_hours,
        meters=observability.meters,
    )
    set_idempotency_store(idempotency_store)

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def app_lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        # Retention sweep for the idempotency ledger: without it the ledger
        # grows one row per keyed mutation forever and TTL_HOURS is a comment.
        prune_task: asyncio.Task[None] | None = None
        if app_config.idempotency.prune_enabled:
            from casefile.api.maintenance import IdempotencyPruner

            prune_task = IdempotencyPruner(
                idempotency_store,
                interval_seconds=app_config.idempotency.prune_interval_seconds,
                tool_invocations_retention_days=app_config.idempotency.tool_invocations_retention_days,
                checkpoints_retention_days=app_config.idempotency.checkpoints_retention_days,
                audit_events_retention_days=app_config.idempotency.audit_events_retention_days,
            ).start()
        try:
            yield
        finally:
            if prune_task is not None:
                prune_task.cancel()
                with suppress(asyncio.CancelledError):
                    await prune_task
            # Graceful shutdown: cleanup database connection pools and flush telemetry
            from casefile.api.dependencies import get_api_service

            svc = get_api_service()
            if svc is not None:
                svc.close()
            # Last, so a pending metric export is flushed after the work that
            # produced it. Disabled handles have nothing to flush.
            if observability.enabled:
                observability.shutdown()

    app = FastAPI(
        title="CASEFILE Adjudication Platform API",
        description=(
            "Operational REST API for CASEFILE Multi-Agent Insurance Claim Orchestration. "
            "Exposes workflow status, deterministic replay, human-in-the-loop approvals, "
            "agent/tool visibility, and system health."
        ),
        version="0.1.0",
        openapi_tags=OPENAPI_TAGS,
        # Both built-in explorers load assets from a CDN, which the app's CSP
        # blocks; /docs is served below from vendored assets instead.
        docs_url=None,
        redoc_url=None,
        lifespan=app_lifespan,
    )

    # Set authentication provider based on environment/config.
    from casefile.api.auth import (
        DevAuthProvider,
        ProductionAuthProvider,
        set_auth_provider,
    )

    production_mode = (
        app_config.environment == "production" or app_config.security.auth_mode == "production"
    )
    if production_mode:
        token_principals = _resolve_production_tokens(app_config)
        if not token_principals:
            raise RuntimeError(
                "Production authentication is not configured. "
                "Set CASEFILE_AUTH_TOKENS or security.auth_tokens before starting."
            )
        set_auth_provider(ProductionAuthProvider(token_principals=token_principals))
    else:
        allow_dev_auth = (
            app_config.security.allow_dev_auth
            or app_config.environment == "test"
            or os.environ.get("CASEFILE_ALLOW_DEV_AUTH", "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        if not allow_dev_auth:
            raise RuntimeError(
                "Refusing to start with development authentication. "
                "Set CASEFILE_ALLOW_DEV_AUTH=1 for local development, "
                "or configure production authentication."
            )
        set_auth_provider(
            DevAuthProvider(allow_header_identity=app_config.security.allow_dev_header_auth)
        )

    # Security state: bounded audit stream + progressive auth-failure lockout,
    # shared through Redis when it is reachable and kept per-process otherwise.
    from casefile.api.security import (
        build_security_state,
        set_auth_failure_throttle,
        set_security_event_log,
    )

    security_events, auth_throttle = build_security_state(
        backend=app_config.security.shared_state_backend,
        redis_host=app_config.redis.host,
        redis_port=app_config.redis.port,
        redis_db=app_config.redis.db,
        redis_socket_timeout=min(float(app_config.redis.socket_timeout), 1.0),
        capacity=app_config.security.security_event_buffer_size,
        sink_path=app_config.security.security_event_log_path,
        throttle_threshold=app_config.security.auth_failure_threshold,
        throttle_window_seconds=app_config.security.auth_failure_window_seconds,
        throttle_cap_seconds=app_config.security.auth_failure_lockout_cap_seconds,
        enable_throttle=app_config.security.enable_auth_throttle,
    )
    set_security_event_log(security_events)
    set_auth_failure_throttle(auth_throttle)

    # Rate limiter: share request quotas across workers via Redis when the
    # shared-state backend is not explicitly memory-only, falling back to the
    # in-process limiter if Redis is unreachable.
    from casefile.api.rate_limit import RedisRateLimiter, set_rate_limiter

    if app_config.security.shared_state_backend != "memory":
        set_rate_limiter(
            RedisRateLimiter(
                host=app_config.redis.host,
                port=app_config.redis.port,
                db=app_config.redis.db,
                socket_timeout=min(float(app_config.redis.socket_timeout), 2.0),
            )
        )

    # Observability & Tracing Middleware (inner)
    app.add_middleware(ObservabilityMiddleware)

    # Request Size Limit Middleware (protects from oversized payloads)
    from casefile.api.middleware import RequestSizeLimitMiddleware

    app.add_middleware(
        RequestSizeLimitMiddleware,
        max_bytes=app_config.security.max_request_body_bytes,
    )

    # CORS support with explicit origin allowlist
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_config.security.cors_allowed_origins,
        allow_credentials=app_config.security.cors_allow_credentials,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"],
        allow_headers=["*"],
    )

    # Host-header allowlist (opt-in; required in production by config validation)
    if app_config.security.enforce_allowed_hosts:
        from starlette.middleware.trustedhost import TrustedHostMiddleware

        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=app_config.security.allowed_hosts,
        )

    # Cross-site mutation guard (CSRF-style defense for state-changing routes)
    from casefile.api.middleware import OriginGuardMiddleware

    app.add_middleware(
        OriginGuardMiddleware,
        allowed_origins=tuple(app_config.security.cors_allowed_origins),
        enforce=app_config.security.enforce_same_origin,
    )

    # Security Headers Middleware (outermost, so every response carries them)
    if app_config.security.enable_security_headers:
        from casefile.api.middleware import SecurityHeadersMiddleware

        app.add_middleware(
            SecurityHeadersMiddleware,
            content_security_policy=app_config.security.content_security_policy,
            strict_transport_security=app_config.security.strict_transport_security,
            no_store_paths=("/api/",) if app_config.security.no_store_api_responses else (),
        )

    # Structured Error Handling
    register_error_handlers(app)

    # Health & Readiness (root routes)
    app.include_router(health_router)

    # Versioned API routes (/api/v1/...)
    app.include_router(claims_router)
    app.include_router(batches_router)
    app.include_router(counter_offers_router)
    app.include_router(workflows_router)
    app.include_router(approvals_router)
    app.include_router(feedback_router)
    app.include_router(checkpoints_router)
    app.include_router(replay_router)
    app.include_router(agents_router)
    app.include_router(tools_router)
    app.include_router(evaluations_router)
    app.include_router(audit_router)
    app.include_router(metrics_router)
    app.include_router(maintenance_router)
    app.include_router(maintenance_alias_router)

    # Mount UI static files if built
    ui_dist = Path("ui/dist")
    if ui_dist.exists() and (ui_dist / "index.html").exists():
        app.mount("/console", StaticFiles(directory=str(ui_dist), html=True), name="console")

    # Interactive API explorer, served entirely from vendored assets so it works
    # under the default Content-Security-Policy and without network access.
    if _SWAGGER_UI_DIR.is_dir():
        app.mount(
            "/swagger-static",
            StaticFiles(directory=str(_SWAGGER_UI_DIR)),
            name="swagger-static",
        )

        @app.get("/docs", include_in_schema=False)
        def swagger_ui() -> HTMLResponse:
            """Render Swagger UI against the OpenAPI document at /openapi.json."""
            return HTMLResponse(_SWAGGER_UI_HTML)

    return app


# Default app instance for ASGI servers (uvicorn casefile.api.app:app)
app = create_app()
