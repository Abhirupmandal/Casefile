"""Shared utility helpers for CASEFILE.

This module holds small helpers that several layers need without importing
from one another (for example, the process identity used as a metric label).
"""

from casefile.utils.replica import replica_id

__all__ = ["replica_id"]
