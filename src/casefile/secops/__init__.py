"""Security operations tooling (``casefile security ...``).

Three operator-facing abilities, all built on the controls in
``casefile.api.security``:

- :mod:`casefile.secops.posture` audits a loaded configuration and reports
  pass/warn/fail per hardening control, so a deployment can be checked in CI.
- :mod:`casefile.secops.tokens` produces and verifies the ``sha256:`` digests
  used for credential storage.
- :mod:`casefile.secops.events` reads the shared security event stream and its
  per-type counters from whichever backend the configuration selects.
"""

from __future__ import annotations

from casefile.secops.events import EventSummary, collect_security_events
from casefile.secops.posture import (
    CheckStatus,
    PostureCheck,
    PostureReport,
    evaluate_posture,
)
from casefile.secops.tokens import digest_credential, verify_credential

__all__ = [
    "CheckStatus",
    "EventSummary",
    "PostureCheck",
    "PostureReport",
    "collect_security_events",
    "digest_credential",
    "evaluate_posture",
    "verify_credential",
]
