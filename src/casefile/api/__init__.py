"""CASEFILE REST API and Operations Console package (Phase 7).

Exports are resolved lazily. Importing a submodule such as
``casefile.api.security`` must not import ``casefile.api.app``, because that
module constructs the default application — opening the database and probing
Redis — as an import side effect. Tooling that only needs the security
primitives (the ``casefile security`` commands) therefore stays cheap and free
of runtime state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from casefile.api.auth import Principal, Role
    from casefile.api.service import ApiService

__all__ = [
    "ApiService",
    "Principal",
    "Role",
    "create_app",
]


def __getattr__(name: str) -> Any:
    """Resolve package-level exports on first use."""
    if name == "create_app":
        from casefile.api.app import create_app

        return create_app
    if name in {"Principal", "Role"}:
        from casefile.api.auth import Principal, Role

        return {"Principal": Principal, "Role": Role}[name]
    if name == "ApiService":
        from casefile.api.service import ApiService

        return ApiService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
