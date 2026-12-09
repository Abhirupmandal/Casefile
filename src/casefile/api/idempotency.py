"""Idempotency framework for mutation endpoints (Phase 7 §16).

Guarantees:
- Re-executing an operation with an identical idempotency key returns the stored response.
- Reusing an existing idempotency key with a DIFFERENT request payload raises an IDEMPOTENCY_CONFLICT (HTTP 409).
- Durable storage in the shared idempotency ledger, so replicas agree on which keys are claimed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from pydantic import BaseModel

from casefile.checkpoint.ledger import PRUNE_ADVISORY_LOCK_KEY, IdempotencyLedger
from casefile.observability.meters import CasefileMeters

logger = logging.getLogger(__name__)

REPLAYS_METRIC = "casefile.idempotency.replays"
CONFLICTS_METRIC = "casefile.idempotency.conflicts"
PRUNED_METRIC = "casefile.idempotency.pruned"
# One sweep per interval per replica: the outcome says whether retention ran
# (pruned / empty), was skipped because another replica held the lock, or
# failed; the replica label says which process it was.
PRUNE_SWEEPS_METRIC = "casefile.idempotency.prune_sweeps"
LEDGER_ROWS_METRIC = "casefile.idempotency.ledger_rows"
LEDGER_OLDEST_AGE_METRIC = "casefile.idempotency.ledger_oldest_age_seconds"
# Which process pruned. Bounded (one value per replica), so it is safe as a label.
REPLICA_LABEL = "replica"


def replica_id() -> str:
    """Identity of this process in metrics: ``CASEFILE_REPLICA_ID`` or the host name."""
    configured = os.environ.get("CASEFILE_REPLICA_ID", "").strip()
    return configured or socket.gethostname() or "unknown"


class CachedResponse(BaseModel):
    """Cached response for an idempotent operation.

    Holds the status code and response data returned from the original execution,
    so that a replay with the same idempotency key returns an identical response.
    """

    status_code: int
    response_data: dict[str, Any]
    request_hash: str


def validate_idempotency_key(key: str | None) -> None:
    """Validate idempotency key length and character set."""
    if key is None:
        return
    if not (1 <= len(key) <= 256):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Idempotency-Key: length must be between 1 and 256 characters.",
        )
    if not key.isascii() or any(c in key for c in "\r\n\t"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Idempotency-Key: must contain only valid printable ASCII characters.",
        )


class IdempotencyStore:
    """Ledger-backed idempotency store shared by every replica.

    Uses the idempotency_ledger table (Phase 7 §15) for durable, cross-replica
    idempotency: the primary key makes the first claim atomic and the losing
    claim raises a conflict instead of re-executing.

    ``TTL_HOURS`` is the retention window: a claim older than it is prunable by
    ``prune_expired`` (run periodically by ``casefile.api.maintenance``), which
    keeps the ledger bounded instead of growing one row per keyed mutation
    forever. Replays, conflicts and pruned rows are counted on ``meters`` so
    ledger growth and retention are observable.
    """

    TTL_HOURS: int = 72  # 3 days

    def __init__(
        self,
        engine: Any,
        *,
        ttl_hours: int | None = None,
        meters: CasefileMeters | None = None,
    ) -> None:
        self._ledger = IdempotencyLedger(engine)
        self.ttl_hours = self.TTL_HOURS if ttl_hours is None else ttl_hours
        # In-memory counters by default (inspectable in tests and by callers);
        # inject an OTel-backed CasefileMeters to export them.
        self.meters = meters or CasefileMeters()

    @staticmethod
    def compute_hash(payload: Any) -> str:
        """Compute deterministic SHA-256 hash of the request payload."""
        if payload is None:
            return "empty"
        if isinstance(payload, BaseModel):
            normalized = payload.model_dump_json(exclude_none=True)
        elif isinstance(payload, dict):
            normalized = json.dumps(payload, sort_keys=True, default=str)
        elif isinstance(payload, str | bytes):
            normalized = str(payload)
        else:
            normalized = repr(payload)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def check(self, key: str, payload: Any) -> CachedResponse | None:
        """Check if an idempotency key has been executed.

        - If not seen: returns None.
        - If seen with matching payload: returns the CachedResponse with the
          original stored response data.
        - If seen with conflicting payload: raises HTTP 409 IDEMPOTENCY_CONFLICT.
        """
        validate_idempotency_key(key)
        current_hash = self.compute_hash(payload)

        row = self._ledger.lookup(key)
        if row is None:
            return None
        if row["result_ref"] != current_hash:
            self.meters.record_counter(CONFLICTS_METRIC, 1.0, {"reason": "payload_mismatch"})
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Idempotency conflict: key '{key}' was previously executed "
                    "with different payload."
                ),
            )
        # Other ledger writers can claim the same table without retaining a
        # response body; replaying nothing would silently return an empty 201.
        stored = row["response_data"]
        if stored is None:
            self.meters.record_counter(CONFLICTS_METRIC, 1.0, {"reason": "no_response_body"})
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Idempotency conflict: key '{key}' was previously claimed "
                    "without a replayable response."
                ),
            )
        self.meters.record_counter(REPLAYS_METRIC, 1.0)
        return CachedResponse(
            status_code=status.HTTP_201_CREATED,
            response_data=json.loads(stored),
            request_hash=current_hash,
        )

    def record(
        self, key: str, payload: Any, status_code: int, response_data: dict[str, Any]
    ) -> None:
        """Store the outcome of a successful idempotent execution."""
        validate_idempotency_key(key)
        current_hash = self.compute_hash(payload)
        claimed = self._ledger.claim(
            idempotency_key=key,
            workflow_run_id=str(response_data.get("workflow_run_id") or ""),
            execution_id=(
                str(response_data.get("correlation_id"))
                if response_data.get("correlation_id")
                else None
            ),
            sequence_no=0,
            result_kind="idempotency",
            result_ref=current_hash,
            # Response models carry Decimal/UUID/date values that are not JSON
            # native; serializing them as strings keeps them replayable and
            # lossless (money never round-trips through a float).
            response_data=json.dumps(response_data, default=str),
        )
        if not claimed:
            self.meters.record_counter(CONFLICTS_METRIC, 1.0, {"reason": "duplicate_claim"})
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Idempotency conflict: key '{key}' was previously executed.",
            )

    def prune_expired(self, *, now: datetime | None = None) -> int:
        """Delete claims past the retention window; returns rows removed.

        ``now`` is injectable so the sweep is testable without waiting out the
        window. A pruned key is claimable again: a retry arriving after
        retention is a new request rather than a replay of an expired one.

        On Postgres the sweep first takes a fixed advisory lock, so with several
        replicas only one deletes per interval and the rest return 0 at once
        instead of queueing behind the same DELETE.

        Deletes run as bounded chunks inside that one locked transaction, and a
        sweep stops at ``DEFAULT_PRUNE_MAX_ROWS`` rows; a large backlog drains
        over the next intervals instead of deleting in one burst.

        Each attempt records one ``prune_sweeps`` count labelled by outcome and
        replica, then samples the ledger size and its oldest claim, so a sweep
        that never prunes is visible instead of only logged. The outcome is
        ``ok`` when this replica ran the sweep (it may have found nothing),
        ``skipped`` when another replica held the lock, and ``failed`` when the
        sweep raised (counted by ``IdempotencyPruner.run_once``). The ``pruned``
        counter still says how many rows an ``ok`` sweep removed.
        """
        cutoff = (now or datetime.now(UTC)) - timedelta(hours=self.ttl_hours)
        replica = replica_id()
        pruned = self._ledger.try_prune(cutoff, lock_key=PRUNE_ADVISORY_LOCK_KEY)
        if pruned is None:
            logger.debug("idempotency prune skipped: another replica holds the lock")
        else:
            self.meters.record_counter(PRUNED_METRIC, float(pruned), {REPLICA_LABEL: replica})
        # The outcome goes last, after the delete and the sampling: if either
        # raises, this sweep is counted once as ``failed`` by run_once instead of
        # once as ``ok`` and once as ``failed``.
        self.sample_ledger()
        self.meters.record_counter(
            PRUNE_SWEEPS_METRIC,
            1.0,
            {"outcome": "skipped" if pruned is None else "ok", REPLICA_LABEL: replica},
        )
        return 0 if pruned is None else pruned

    def sample_ledger(self) -> float:
        """Record ledger size and oldest-claim age as gauges; returns the size.

        Size alone would look healthy on a busy day; age is what proves the
        sweep keeps up with the window. Both are read after a sweep (including a
        skipped one), so every replica reports the shared ledger.
        """
        rows, oldest = self._ledger.stats()
        self.meters.record_gauge(LEDGER_ROWS_METRIC, float(rows))
        age_seconds = 0.0
        if oldest is not None:
            if oldest.tzinfo is None:  # SQLite returns naive datetimes
                oldest = oldest.replace(tzinfo=UTC)
            age_seconds = max(0.0, (datetime.now(UTC) - oldest).total_seconds())
        self.meters.record_gauge(LEDGER_OLDEST_AGE_METRIC, age_seconds)
        return float(rows)


def get_idempotency_store(engine: Any) -> IdempotencyStore:
    """Build a store bound to ``engine``.

    The running app registers its own instance through
    ``casefile.api.dependencies.set_idempotency_store``; this factory is for
    tests and one-off callers that hold an engine directly.
    """
    return IdempotencyStore(engine)
