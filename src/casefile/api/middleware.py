"""
API security & observability middleware (Phase 7 §19, Phase 13 hardening).

Captures request/response metrics and distributed tracing spans, and enforces
the defense-in-depth HTTP controls:

- Correlation identifiers are validated before they reach logs or responses, so
  a crafted ``X-Request-ID`` cannot inject log lines or response headers.
- ``SecurityHeadersMiddleware`` emits a strict header set (CSP, HSTS, framing,
  MIME sniffing, referrer, permissions, cross-origin isolation) and marks API
  responses non-cacheable.
- ``RequestSizeLimitMiddleware`` rejects oversized bodies before buffering.
- ``OriginGuardMiddleware`` refuses state-changing requests that a browser
  marks as cross-site, giving CSRF-style protection to token-authenticated
  mutations even before CORS is consulted.
- ``TrustedHostMiddleware`` (Starlette) is enabled from configuration to reject
  Host-header poisoning.

Drops Authorization, passwords, tokens, API keys, documents and prompts from
telemetry, and sanitizes every attribute through the Phase 5 sanitizer.
"""

from __future__ import annotations

import logging
import re
import time
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from casefile.api.security import emit_security_event, fingerprint_client
from casefile.observability.sanitize import sanitize_attributes

logger = logging.getLogger(__name__)

# Correlation identifiers come from the client; anything outside this shape is
# replaced with a server-generated value rather than reflected into logs.
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CROSS_SITE_FETCH_SITES = frozenset({"cross-site"})


def _safe_identifier(value: str | None) -> str | None:
    """Return a client-supplied identifier only when it is alphanumeric-safe."""
    if not value:
        return None
    candidate = value.strip()
    return candidate if _IDENTIFIER_PATTERN.match(candidate) else None


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """Instruments incoming HTTP requests with tracing, request correlation, and safe timing."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start_time = time.perf_counter()

        # Extract or generate identifiers. Client values are validated so a
        # header cannot smuggle CRLF sequences into the log stream.
        request_id = _safe_identifier(request.headers.get("X-Request-ID")) or uuid4().hex
        correlation_id = _safe_identifier(request.headers.get("X-Correlation-ID")) or uuid4().hex

        # Attach to request state for downstream handlers
        request.state.request_id = request_id
        request.state.correlation_id = correlation_id

        # Safely extract principal role if available
        role_header = request.headers.get("X-Principal-Role")
        client_role = role_header.strip() if role_header else "unknown"

        status_code = 500
        error_code: str | None = None

        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as exc:
            error_code = type(exc).__name__
            raise
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

            # Build and sanitize telemetry attributes
            raw_attributes = {
                "http.method": request.method,
                "http.route": request.url.path,
                "http.status_code": status_code,
                "http.duration_ms": duration_ms,
                "casefile.request_id": request_id,
                "casefile.correlation_id": correlation_id,
                "casefile.principal_role": client_role,
            }
            if error_code:
                raw_attributes["casefile.error_code"] = error_code

            # Sanitize attributes to ensure no leaked sensitive substrings or credentials
            sanitized = sanitize_attributes(raw_attributes)

            # Record log
            logger.info(
                "API Request: %s %s -> %d in %0.2fms (req_id=%s)",
                request.method,
                request.url.path,
                status_code,
                duration_ms,
                request_id,
                extra={"telemetry": sanitized},
            )

            # Ensure response headers are set (if response was created)
            if "response" in locals() and response is not None:
                response.headers["X-Request-ID"] = request_id
                response.headers["X-Correlation-ID"] = correlation_id


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Injects defense-in-depth HTTP security headers into all responses."""

    def __init__(
        self,
        app: object,
        content_security_policy: str = (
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
        ),
        strict_transport_security: bool = False,
        no_store_paths: tuple[str, ...] = ("/api/",),
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.csp = content_security_policy
        self.hsts = strict_transport_security
        self.no_store_paths = no_store_paths

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        )
        headers["Content-Security-Policy"] = self.csp
        headers["Cross-Origin-Opener-Policy"] = "same-origin"
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        headers["X-Permitted-Cross-Domain-Policies"] = "none"
        if self.hsts:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        # Authenticated API payloads must never sit in a shared cache.
        if any(request.url.path.startswith(prefix) for prefix in self.no_store_paths):
            headers.setdefault("Cache-Control", "no-store, private")
            headers.setdefault("Pragma", "no-cache")

        # Do not advertise the server implementation.
        for disclosing_header in ("server", "x-powered-by"):
            if disclosing_header in headers:
                del headers[disclosing_header]
        return response


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Enforces maximum incoming request body size to protect API boundaries from DoS."""

    def __init__(self, app: object, max_bytes: int = 2 * 1024 * 1024) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                cl_val = int(content_length)
            except ValueError:
                cl_val = -1
            if cl_val > self.max_bytes:
                emit_security_event(
                    "request.too_large",
                    outcome="denied",
                    client=fingerprint_client(request.client.host if request.client else None),
                    request_id=getattr(request.state, "request_id", None),
                    detail={
                        "path": request.url.path,
                        "method": request.method,
                        "content_length": cl_val,
                        "limit": self.max_bytes,
                    },
                )
                return JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "category": "VALIDATION",
                            "code": "REQUEST_TOO_LARGE",
                            "message": (
                                "Request body exceeds maximum allowed size of "
                                f"{self.max_bytes} bytes"
                            ),
                        }
                    },
                )
        return await call_next(request)


class OriginGuardMiddleware(BaseHTTPMiddleware):
    """Rejects state-changing requests that did not originate from the app.

    Browsers always send ``Origin`` on cross-origin mutations and mark the
    request ``Sec-Fetch-Site: cross-site``. Token-authenticated APIs are not
    cookie-CSRF-able, but refusing these requests closes a whole class of
    browser-driven abuse (forced actions via a hostile page) and makes the
    trust boundary explicit instead of relying on CORS alone.

    Non-browser clients (CLI, service-to-service) send no ``Origin`` header and
    are unaffected.
    """

    def __init__(
        self,
        app: object,
        allowed_origins: tuple[str, ...] = (),
        enforce: bool = True,
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.enforce = enforce
        self.allow_any_origin = not allowed_origins or "*" in allowed_origins
        self.allowed_origins = {
            origin.rstrip("/") for origin in allowed_origins if origin and origin != "*"
        }

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not self.enforce or request.method not in _UNSAFE_METHODS:
            return await call_next(request)

        origin = request.headers.get("origin")
        fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()

        if origin and not self._origin_allowed(origin, request):
            return self._reject(request, reason="origin", origin=origin)

        if not origin and fetch_site in _CROSS_SITE_FETCH_SITES:
            return self._reject(request, reason="fetch-site", origin=None)

        return await call_next(request)

    def _origin_allowed(self, origin: str, request: Request) -> bool:
        if self.allow_any_origin:
            return True
        normalized = origin.rstrip("/")
        if normalized in self.allowed_origins:
            return True
        # Same-origin requests from our own console carry their own Origin.
        request_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
        return normalized == request_origin

    def _reject(self, request: Request, *, reason: str, origin: str | None) -> Response:
        emit_security_event(
            "request.cross_origin",
            outcome="denied",
            severity="ERROR",
            client=fingerprint_client(request.client.host if request.client else None),
            request_id=getattr(request.state, "request_id", None),
            detail={
                "path": request.url.path,
                "method": request.method,
                "reason": reason,
                "origin": origin or "",
            },
        )
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "category": "SECURITY",
                    "code": "CROSS_ORIGIN_DENIED",
                    "message": ("State-changing requests must originate from an allowed origin"),
                }
            },
        )
