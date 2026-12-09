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
        """
        cutoff = (now or datetime.now(UTC)) - timedelta(hours=self.ttl_hours)
        pruned = self._ledger.try_prune(cutoff, lock_key=PRUNE_ADVISORY_LOCK_KEY)
        if pruned is None:
            logger.debug("idempotency prune skipped: another replica holds the lock")
            return 0
        self.meters.record_counter(PRUNED_METRIC, float(pruned))
        return pruned


def get_idempotency_store(engine: Any) -> IdempotencyStore:
    """Build a store bound to ``engine``.

    The running app registers its own instance through
    ``casefile.api.dependencies.set_idempotency_store``; this factory is for
    tests and one-off callers that hold an engine directly.
    """
    return IdempotencyStore(engine)
