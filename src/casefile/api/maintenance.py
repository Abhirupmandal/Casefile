"""Scheduled maintenance for durable ledgers (Phase 15).

The idempotency ledger gains one row per keyed mutation and nothing removes
them on the request path, so retention has to be enforced by a sweep:
``IdempotencyStore.TTL_HOURS`` documents the window, this module deletes rows
past it on an interval.

Scheduling is a single asyncio task started from the API lifespan and cancelled
on shutdown. It sleeps first, so start-up (and every short-lived app in the
test suite) does no database work, and the delete itself runs in a worker
thread: the sweep is blocking database IO and must never stall the event loop.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from casefile.api.idempotency import IdempotencyStore

logger = logging.getLogger(__name__)

DEFAULT_PRUNE_INTERVAL_SECONDS = 3600


class IdempotencyPruner:
    """Periodic sweep of expired idempotency claims."""

    def __init__(
        self,
        store: IdempotencyStore,
        interval_seconds: float = DEFAULT_PRUNE_INTERVAL_SECONDS,
    ) -> None:
        self._store = store
        self.interval_seconds = interval_seconds

    def run_once(self) -> int:
        """Prune once and return the number of rows deleted.

        Raises after counting the failed outcome; ``run_forever`` logs errors and
        keeps the schedule, so one failed sweep (an upgrade in flight, a locked
        SQLite file) never disables retention for the life of the process. The
        failure is counted so a sweep that never succeeds is visible instead of
        only written to the log.
        """
        try:
            return self._store.prune_expired()
        except Exception:
            from casefile.api.idempotency import PRUNE_SWEEPS_METRIC, REPLICA_LABEL, replica_id

            self._store.meters.record_counter(
                PRUNE_SWEEPS_METRIC, 1.0, {"outcome": "failed", REPLICA_LABEL: replica_id()}
            )
            raise

    async def run_forever(self) -> None:
        """Prune every ``interval_seconds`` until cancelled."""
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await asyncio.to_thread(self.run_once)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("idempotency ledger prune failed", exc_info=True)

    def start(self) -> asyncio.Task[None]:
        """Start the sweep as a background task (caller cancels it on shutdown)."""
        return asyncio.create_task(self.run_forever(), name="idempotency-ledger-prune")
