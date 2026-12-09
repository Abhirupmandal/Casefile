"""Scheduled maintenance for durable ledgers (Phase 15).

The idempotency ledger gains one row per keyed mutation and nothing removes
them on the request path, so retention has to be enforced by a sweep:
``IdempotencyStore.TTL_HOURS`` documents the window, this module deletes rows
past it on an interval.  The same sweep also enforces retention for
``tool_invocations``, ``checkpoints`` and ``audit_events``.

Scheduling is a single asyncio task started from the API lifespan and cancelled
on shutdown. It sleeps first, so start-up (and every short-lived app in the
test suite) does no database work, and the delete itself runs in a worker
thread: the sweep is blocking database IO and must never stall the event loop.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from casefile.api.idempotency import IdempotencyStore
    from casefile.checkpoint.ledger import IdempotencyLedger

logger = logging.getLogger(__name__)

DEFAULT_PRUNE_INTERVAL_SECONDS = 3600

# Default retention window for the non-idempotency targets (90 days).
_DEFAULT_RETENTION_DAYS = 90


class IdempotencyPruner:
    """Periodic sweep of expired claims and retained rows."""

    def __init__(
        self,
        store: "IdempotencyStore",
        interval_seconds: float = DEFAULT_PRUNE_INTERVAL_SECONDS,
        ledger: "IdempotencyLedger | None" = None,
        tool_invocations_retention_days: int = _DEFAULT_RETENTION_DAYS,
        checkpoints_retention_days: int = _DEFAULT_RETENTION_DAYS,
        audit_events_retention_days: int = _DEFAULT_RETENTION_DAYS,
    ) -> None:
        self._store = store
        self._ledger = ledger if ledger is not None else getattr(store, "_ledger", None)
        self.interval_seconds = interval_seconds
        self._retention_days = {
            "tool_invocations": tool_invocations_retention_days,
            "checkpoints": checkpoints_retention_days,
            "audit_events": audit_events_retention_days,
        }

    def run_once(self) -> int:
        """Prune once and return the total number of rows deleted.

        The idempotency sweep runs first and its failure is counted and
        re-raised (existing behaviour).  The other targets are best-effort:
        a failure in one is logged but does not abort the run or mask the
        idempotency result.
        """
        total = 0
        # Idempotency ledger (existing behaviour, failure propagates).
        try:
            total += self._store.prune_expired()
        except Exception:
            from casefile.api.idempotency import PRUNE_SWEEPS_METRIC, REPLICA_LABEL
            from casefile.utils import replica_id

            self._store.meters.record_counter(
                PRUNE_SWEEPS_METRIC, 1.0, {"outcome": "failed", REPLICA_LABEL: replica_id()}
            )
            raise

        # Other retention targets (best-effort).
        if self._ledger is not None:
            sweeps = [
                ("tool_invocations", self._ledger.try_prune_tool_invocations),
                ("checkpoints", self._ledger.try_prune_checkpoints),
                ("audit_events", self._ledger.try_prune_audit_events),
            ]
            for name, fn in sweeps:
                try:
                    days = self._retention_days[name]
                    cutoff = datetime.now(UTC) - timedelta(days=days)
                    result = fn(cutoff)
                    if result is not None:
                        total += result
                except Exception:
                    logger.warning("%s retention sweep failed", name, exc_info=True)

        return total

    async def run_forever(self) -> None:
        """Prune every ``interval_seconds`` until cancelled."""
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await asyncio.to_thread(self.run_once)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("retention prune failed", exc_info=True)

    def sweep(self, targets: list[str] | None = None) -> dict[str, int]:
        """Run a manual sweep for the given targets and return rows deleted per target.

        ``targets`` may be a subset of ``idempotency``, ``tool_invocations``,
        ``checkpoints`` and ``audit_events``; ``None`` (or ``all``) sweeps every
        target.  Idempotency runs first and its failure propagates; the other
        targets are best-effort, matching ``run_once``.
        """
        if not targets or any(t == "all" for t in targets):
            targets = ["idempotency", "tool_invocations", "checkpoints", "audit_events"]
        # Normalise aliases.
        normalised: list[str] = []
        alias_map = {
            "idempotency_ledger": "idempotency",
            "tools": "tool_invocations",
            "tool": "tool_invocations",
            "checkpoint": "checkpoints",
            "audit": "audit_events",
            "audit_event": "audit_events",
        }
        for target in targets:
            name = alias_map.get(target, target)
            if name not in normalised:
                normalised.append(name)

        results: dict[str, int] = {}
        # Idempotency ledger first (failure propagates).
        if "idempotency" in normalised:
            results["idempotency"] = self._store.prune_expired()

        if self._ledger is not None:
            mapping = {
                "tool_invocations": (
                    self._ledger.try_prune_tool_invocations,
                    self._retention_days["tool_invocations"],
                ),
                "checkpoints": (
                    self._ledger.try_prune_checkpoints,
                    self._retention_days["checkpoints"],
                ),
                "audit_events": (
                    self._ledger.try_prune_audit_events,
                    self._retention_days["audit_events"],
                ),
            }
            for name in normalised:
                if name == "idempotency" or name not in mapping:
                    continue
                fn, days = mapping[name]
                cutoff = datetime.now(UTC) - timedelta(days=days)
                try:
                    result = fn(cutoff)
                    results[name] = 0 if result is None else int(result)
                except Exception:
                    logger.warning("%s retention sweep failed", name, exc_info=True)
                    results[name] = 0

        # Ensure every requested target has an entry.
        for name in normalised:
            results.setdefault(name, 0)
        return results

    def start(self) -> asyncio.Task[None]:
        """Start the sweep as a background task (caller cancels it on shutdown)."""
        return asyncio.create_task(self.run_forever(), name="idempotency-ledger-prune")