"""Process identity used as a metric label (replica)."""

from __future__ import annotations

import os
import socket


def replica_id() -> str:
    """Identity of this process in metrics: ``CASEFILE_REPLICA_ID`` or the host name."""
    configured = os.environ.get("CASEFILE_REPLICA_ID", "").strip()
    return configured or socket.gethostname() or "unknown"
