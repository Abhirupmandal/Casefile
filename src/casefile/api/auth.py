"""
Authentication and Role-Based Access Control (RBAC) boundary (Phase 7).

Provides:
- Strongly-typed operator roles (VIEWER, OPERATOR, CLAIM_REVIEWER, SENIOR_REVIEWER, CLAIM_SUPERVISOR, ADMIN)
- Explicit permissions matrix
- Principal abstraction carrying identity, role, and granted permissions
- Pluggable AuthProvider with deterministic dev/test provider
- FastAPI dependencies for authentication and authorization enforcement
- Strict server-side security: human approval requires human roles, agents are excluded
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from typing import Annotated, Protocol

from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from casefile.api.security import (
    emit_security_event,
    fingerprint_client,
    get_auth_failure_throttle,
    lookup_token,
)


class Role(str, Enum):
    """Operator and user roles for CASEFILE system access."""

    VIEWER = "VIEWER"
    OPERATOR = "OPERATOR"
    CLAIM_REVIEWER = "CLAIM_REVIEWER"
    SENIOR_REVIEWER = "SENIOR_REVIEWER"
    CLAIM_SUPERVISOR = "CLAIM_SUPERVISOR"
    ADMIN = "ADMIN"
    CLAIMANT = "CLAIMANT"


class Permission(str, Enum):
    """Granular system permissions."""

    READ_WORKFLOW = "workflow:read"
    READ_HISTORY = "history:read"
    READ_EVALUATION = "evaluation:read"
    READ_HEALTH = "health:read"
    READ_METRICS = "metrics:read"
    SUBMIT_CLAIM = "claim:submit"
    INSPECT_COMPONENTS = "components:inspect"
    REPLAY_WORKFLOW = "workflow:replay"
    VIEW_APPROVALS = "approval:view"
    DECIDE_APPROVAL = "approval:decide"
    VIEW_AUDIT = "audit:view"
    CREATE_OFFER = "offer:create"
    VIEW_OFFER = "offer:view"
    RESPOND_OFFER = "offer:respond"
    ADMIN_OPERATIONS = "admin:all"


ROLE_PERMISSIONS: dict[Role, set[Permission]] = {
    Role.VIEWER: {
        Permission.READ_WORKFLOW,
        Permission.READ_HISTORY,
        Permission.READ_EVALUATION,
        Permission.READ_HEALTH,
        Permission.READ_METRICS,
        Permission.VIEW_OFFER,
    },
    Role.CLAIMANT: {
        Permission.READ_WORKFLOW,
        Permission.VIEW_OFFER,
        Permission.RESPOND_OFFER,
    },
    Role.OPERATOR: {
        Permission.READ_WORKFLOW,
        Permission.READ_HISTORY,
        Permission.READ_EVALUATION,
        Permission.READ_HEALTH,
        Permission.READ_METRICS,
        Permission.SUBMIT_CLAIM,
        Permission.INSPECT_COMPONENTS,
        Permission.REPLAY_WORKFLOW,
        Permission.VIEW_APPROVALS,
        Permission.VIEW_AUDIT,
        Permission.VIEW_OFFER,
    },
    Role.CLAIM_REVIEWER: {
        Permission.READ_WORKFLOW,
        Permission.READ_HISTORY,
        Permission.READ_EVALUATION,
        Permission.READ_HEALTH,
        Permission.READ_METRICS,
        Permission.VIEW_APPROVALS,
        Permission.DECIDE_APPROVAL,
        Permission.CREATE_OFFER,
        Permission.VIEW_OFFER,
    },
    Role.SENIOR_REVIEWER: {
        Permission.READ_WORKFLOW,
        Permission.READ_HISTORY,
        Permission.READ_EVALUATION,
        Permission.READ_HEALTH,
        Permission.READ_METRICS,
        Permission.VIEW_APPROVALS,
        Permission.DECIDE_APPROVAL,
        Permission.CREATE_OFFER,
        Permission.VIEW_OFFER,
    },
    Role.CLAIM_SUPERVISOR: {
        Permission.READ_WORKFLOW,
        Permission.READ_HISTORY,
        Permission.READ_EVALUATION,
        Permission.READ_HEALTH,
        Permission.READ_METRICS,
        Permission.SUBMIT_CLAIM,
        Permission.INSPECT_COMPONENTS,
        Permission.REPLAY_WORKFLOW,
        Permission.VIEW_APPROVALS,
        Permission.DECIDE_APPROVAL,
        Permission.VIEW_AUDIT,
        Permission.CREATE_OFFER,
        Permission.VIEW_OFFER,
    },
    Role.ADMIN: set(Permission),
}

# Role hierarchy for approval authority
APPROVAL_ROLE_LEVELS: dict[Role, int] = {
    Role.VIEWER: 0,
    Role.CLAIMANT: 0,
    Role.OPERATOR: 0,
    Role.CLAIM_REVIEWER: 10,
    Role.SENIOR_REVIEWER: 20,
    Role.CLAIM_SUPERVISOR: 30,
    Role.ADMIN: 100,
}

REQUIRED_ROLE_LEVELS: dict[str, int] = {
    "HUMAN": 10,
    "CLAIM_REVIEWER": 10,
    "SENIOR_REVIEWER": 20,
    "CLAIM_SUPERVISOR": 30,
    "ADMIN": 100,
}


class Principal(BaseModel):
    """Authenticated operator principal."""

    model_config = {"frozen": True}

    principal_id: str = Field(..., description="Unique principal identifier")
    role: Role = Field(..., description="Assigned authorization role")
    display_name: str = Field(default="", description="Human-readable name")
    auth_method: str = Field(default="token", description="Authentication mechanism")
    permissions: set[str] = Field(default_factory=set, description="Granted permissions")

    def has_permission(self, permission: Permission | str) -> bool:
        perm_val = permission.value if isinstance(permission, Permission) else str(permission)
        return perm_val in self.permissions or Permission.ADMIN_OPERATIONS.value in self.permissions

    def can_decide_approval(self, required_role: str | None = None) -> bool:
        """Verify the principal has approval authority meeting or exceeding the required level."""
        if not self.has_permission(Permission.DECIDE_APPROVAL):
            return False
        if not required_role:
            return True
        req_level = REQUIRED_ROLE_LEVELS.get(required_role.upper(), 10)
        curr_level = APPROVAL_ROLE_LEVELS.get(self.role, 0)
        return curr_level >= req_level


class AuthProvider(Protocol):
    """Abstract authentication provider."""

    def authenticate(
        self,
        authorization: str | None = None,
        x_principal_id: str | None = None,
        x_principal_role: str | None = None,
        x_api_key: str | None = None,
    ) -> Principal | None: ...


# Known pre-configured tokens for development / tests
DEV_TOKENS: dict[str, tuple[str, Role, str]] = {
    "dev-admin-token": ("admin-user", Role.ADMIN, "System Administrator"),
    "dev-reviewer-token": ("reviewer-alice", Role.CLAIM_REVIEWER, "Alice Reviewer"),
    "dev-senior-token": ("reviewer-bob", Role.SENIOR_REVIEWER, "Bob Senior Reviewer"),
    "dev-operator-token": ("operator-charlie", Role.OPERATOR, "Charlie Operator"),
    "dev-viewer-token": ("viewer-dave", Role.VIEWER, "Dave Viewer"),
    "dev-supervisor-token": ("supervisor-eve", Role.CLAIM_SUPERVISOR, "Eve Supervisor"),
    "dev-claimant-token": ("claimant-user", Role.CLAIMANT, "Claimant User"),
}


class ProductionAuthProvider:
    """Production authentication provider.

    Rejects hardcoded development tokens and strictly prohibits arbitrary
    header-based role spoofing (X-Principal-Role / X-Principal-Id).
    Authenticates only verified production bearer tokens or API keys.
    """

    def __init__(
        self,
        token_principals: dict[str, tuple[str, Role, str]] | None = None,
    ) -> None:
        self.token_principals = token_principals or {}

    def authenticate(
        self,
        authorization: str | None = None,
        x_principal_id: str | None = None,
        x_principal_role: str | None = None,
        x_api_key: str | None = None,
    ) -> Principal | None:
        # Header spoofing is strictly prohibited in production
        token: str | None = None
        if authorization:
            parts = authorization.strip().split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                token = parts[1]
        elif x_api_key:
            token = x_api_key.strip()

        if not token:
            return None

        # Disallow development tokens
        if token.startswith("dev-") or lookup_token(DEV_TOKENS, token) is not None:
            return None

        # Constant-time lookup over every configured token (plaintext or
        # sha256: digest): no early exit, so timing reveals nothing about the
        # configured secrets.
        match = lookup_token(self.token_principals, token)
        if match is not None:
            _, (pid, role, name) = match
            perms = {p.value for p in ROLE_PERMISSIONS[role]}
            return Principal(
                principal_id=pid,
                role=role,
                display_name=name,
                auth_method="production_token",
                permissions=perms,
            )
        return None


class DevAuthProvider:
    """Deterministic development and test authentication provider."""

    def __init__(self, *, allow_header_identity: bool = False) -> None:
        # Header identity is an explicitly opt-in development convenience.
        # It must never be enabled on a shared or internet-facing deployment.
        self.allow_header_identity = allow_header_identity

    def authenticate(
        self,
        authorization: str | None = None,
        x_principal_id: str | None = None,
        x_principal_role: str | None = None,
        x_api_key: str | None = None,
    ) -> Principal | None:
        import os

        if os.environ.get("CASEFILE_ENV", "").lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Security violation: DevAuthProvider is prohibited in production mode.",
            )

        # 1. Direct Bearer token check
        if authorization:
            parts = authorization.strip().split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                token = parts[1]
                match = lookup_token(DEV_TOKENS, token)
                if match is not None:
                    _, (pid, role, name) = match
                    perms = {p.value for p in ROLE_PERMISSIONS[role]}
                    return Principal(
                        principal_id=pid,
                        role=role,
                        display_name=name,
                        auth_method="bearer_token",
                        permissions=perms,
                    )
                # Unrecognized bearer token
                return None

        # 2. API Key header
        if x_api_key:
            key_match = lookup_token(DEV_TOKENS, x_api_key)
            if key_match is not None:
                _, (pid, role, name) = key_match
                perms = {p.value for p in ROLE_PERMISSIONS[role]}
                return Principal(
                    principal_id=pid,
                    role=role,
                    display_name=name,
                    auth_method="api_key",
                    permissions=perms,
                )
            return None

        # 3. Explicit header identity (opt-in only; disabled by default)
        if self.allow_header_identity and x_principal_id and x_principal_role:
            principal_id = x_principal_id.strip()
            if not principal_id:
                return None
            try:
                role_enum = Role(x_principal_role.upper())
            except ValueError:
                return None
            perms = {p.value for p in ROLE_PERMISSIONS[role_enum]}
            return Principal(
                principal_id=principal_id,
                role=role_enum,
                display_name=principal_id,
                auth_method="header_identity",
                permissions=perms,
            )

        return None


# Global active auth provider (can be replaced in test harnesses)
_GLOBAL_AUTH_PROVIDER: AuthProvider = DevAuthProvider()


def get_auth_provider() -> AuthProvider:
    return _GLOBAL_AUTH_PROVIDER


def set_auth_provider(provider: AuthProvider) -> None:
    global _GLOBAL_AUTH_PROVIDER
    _GLOBAL_AUTH_PROVIDER = provider


def get_current_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_principal_id: Annotated[str | None, Header()] = None,
    x_principal_role: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Principal:
    """FastAPI dependency: resolves and authenticates the requesting principal.

    Failed attempts are recorded per client and, past the configured threshold,
    the client is locked out with HTTP 429 instead of being allowed to keep
    guessing. Every failure and lockout is written to the security event stream.
    """
    client = fingerprint_client(request.client.host if request.client else None)
    request_id = getattr(request.state, "request_id", None)
    throttle = get_auth_failure_throttle()

    if throttle is not None:
        locked_for = throttle.locked_for(client)
        if locked_for:
            emit_security_event(
                "auth.lockout",
                outcome="throttled",
                severity="ERROR",
                client=client,
                request_id=request_id,
                detail={"path": request.url.path, "retry_after": locked_for},
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts. Try again later.",
                headers={
                    "Retry-After": str(int(locked_for) + 1),
                    "WWW-Authenticate": "Bearer",
                },
            )

    provider = get_auth_provider()
    principal = provider.authenticate(
        authorization=authorization,
        x_principal_id=x_principal_id,
        x_principal_role=x_principal_role,
        x_api_key=x_api_key,
    )
    if principal is None:
        lockout = throttle.register_failure(client) if throttle is not None else 0.0
        emit_security_event(
            "auth.failure",
            outcome="denied",
            client=client,
            request_id=request_id,
            detail={
                "path": request.url.path,
                "method": request.method,
                "scheme": _credential_scheme(authorization, x_api_key),
            },
        )
        if lockout:
            emit_security_event(
                "auth.lockout",
                outcome="throttled",
                severity="ERROR",
                client=client,
                request_id=request_id,
                detail={"path": request.url.path, "retry_after": lockout},
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts. Try again later.",
                headers={
                    "Retry-After": str(int(lockout) + 1),
                    "WWW-Authenticate": "Bearer",
                },
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if throttle is not None:
        throttle.register_success(client)
    return principal


def _credential_scheme(authorization: str | None, x_api_key: str | None) -> str:
    """Classify the presented credential without ever recording its value."""
    if authorization:
        scheme = authorization.strip().split(" ", 1)[0].lower()
        return scheme or "unknown"
    if x_api_key:
        return "api_key"
    return "none"


def require_roles(*allowed_roles: Role) -> Callable[[Principal], Principal]:
    """FastAPI dependency factory: enforces one of the allowed roles."""

    def _role_checker(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> Principal:
        if principal.role not in allowed_roles and principal.role != Role.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Principal with role '{principal.role.value}' is not authorized for this operation",
            )
        return principal

    return _role_checker


def require_permission(permission: Permission) -> Callable[[Principal], Principal]:
    """FastAPI dependency factory: enforces a specific granular permission."""

    def _perm_checker(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> Principal:
        if not principal.has_permission(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Principal does not possess required permission '{permission.value}'",
            )
        return principal

    return _perm_checker
