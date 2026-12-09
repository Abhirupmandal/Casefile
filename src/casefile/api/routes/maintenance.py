"""Manual maintenance endpoints (retention sweeps)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel

from casefile.api.auth import Principal, Role, require_roles
from casefile.api.dependencies import (
    get_api_service,
    get_config,
    get_idempotency_store,
)
from casefile.api.maintenance import IdempotencyPruner
from casefile.config import AppConfig

router = APIRouter(prefix="/api/v1/maintenance", tags=["Maintenance"])
alias_router = APIRouter(prefix="/api/v1", tags=["Maintenance"])


class RetentionSweepRequest(BaseModel):
    target: str | None = None
    targets: list[str] | None = None


ADMIN_ROLES = (Role.ADMIN,)


def _get_pruner() -> IdempotencyPruner:
    store = get_idempotency_store()
    if store is None:
        from casefile.api.idempotency import IdempotencyStore

        cfg = get_config()
        store = IdempotencyStore(
            get_api_service().engine,
            ttl_hours=cfg.idempotency.ttl_hours,
        )
        from casefile.api.dependencies import set_idempotency_store

        set_idempotency_store(store)
    cfg = get_config()
    ledger = getattr(store, "_ledger", None)
    return IdempotencyPruner(
        store,
        ledger=ledger,
        tool_invocations_retention_days=cfg.idempotency.tool_invocations_retention_days,
        checkpoints_retention_days=cfg.idempotency.checkpoints_retention_days,
        audit_events_retention_days=cfg.idempotency.audit_events_retention_days,
    )


def _normalize(targets: list[str] | None, target: str | None, path_target: str | None) -> list[str]:
    collected: list[str] = []
    if path_target:
        collected.append(path_target)
    if target:
        collected.append(target)
    if targets:
        collected.extend(targets)
    if not collected:
        collected = ["all"]
    return collected


def _run_sweep(collected: list[str]) -> dict[str, Any]:
    pruner = _get_pruner()
    result = pruner.sweep(collected)
    total = sum(int(v) for v in result.values())
    # Single-target convenience shape.
    if len(result) == 1:
        only_target, only_count = next(iter(result.items()))
        return {
            "target": only_target,
            "rows_deleted": only_count,
            "deleted": only_count,
            "count": only_count,
            "targets": result,
            "rows_deleted_by_target": result,
            "total": total,
            "total_rows_deleted": total,
        }
    return {
        "targets": result,
        "rows_deleted": result,
        "deleted": result,
        "results": result,
        "total": total,
        "total_rows_deleted": total,
        "rows_deleted_total": total,
    }


def _handler(
    target: str | None,
    targets: list[str] | None,
    path_target: str | None,
) -> dict[str, Any]:
    collected = _normalize(targets, target, path_target)
    return _run_sweep(collected)


# Collection endpoints
@router.post("/retention/sweep")
@router.post("/retention")
@router.post("/sweep")
@alias_router.post("/maintenance/retention/sweep")
@alias_router.post("/maintenance/retention")
@alias_router.post("/maintenance/sweep")
@alias_router.post("/retention/sweep")
@alias_router.post("/retention")
@alias_router.post("/admin/retention/sweep")
@alias_router.post("/admin/sweep")
def sweep_retention(
    principal: Annotated[Principal, Depends(require_roles(*ADMIN_ROLES))],
    body: Annotated[RetentionSweepRequest | None, Body()] = None,
    target: Annotated[str | None, Query()] = None,
    targets: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    req_target = body.target if body else None
    req_targets = body.targets if body else None
    collected = _normalize(req_targets if req_targets is not None else targets, req_target if req_target is not None else target, None)
    return _run_sweep(collected)


# Per-target endpoints
@router.post("/retention/{target}")
@alias_router.post("/maintenance/retention/{target}")
@alias_router.post("/retention/{target}")
@alias_router.post("/admin/retention/{target}")
def sweep_retention_target(
    target: str,
    principal: Annotated[Principal, Depends(require_roles(*ADMIN_ROLES))],
) -> dict[str, Any]:
    return _handler(None, None, target)
