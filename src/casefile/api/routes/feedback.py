"""
Active learning feedback and drift analysis routes (Phase 12 §6, Phase 12.7).

- GET /api/v1/feedback: List all feedback records across all claims.
- GET /api/v1/feedback/export: Export sanitized active learning exemplars.
- GET /api/v1/feedback/metrics: Retrieve adjudication agreement rate and drift metrics.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from casefile.api.auth import Principal, Role, require_roles
from casefile.api.dependencies import ApiService, get_api_service
from casefile.api.schemas.models import (
    AgreementMetricsResponse,
    FeedbackExportResponse,
    FeedbackListResponse,
)

router = APIRouter(prefix="/api/v1/feedback", tags=["Feedback"])

APPROVER_OR_ADMIN_ROLES = (
    Role.CLAIM_REVIEWER,
    Role.SENIOR_REVIEWER,
    Role.CLAIM_SUPERVISOR,
    Role.ADMIN,
)

# Matching the /api/v1/evaluations/active-learning/export guard: bulk export of
# training exemplars stays supervisor/admin, so this alias cannot be used to
# obtain a dataset the equivalent evaluations route denies.
EXPORT_ROLES = (
    Role.CLAIM_SUPERVISOR,
    Role.ADMIN,
)


@router.get("", response_model=FeedbackListResponse)
def list_feedback(
    principal: Annotated[Principal, Depends(require_roles(*APPROVER_OR_ADMIN_ROLES))],
    service: Annotated[ApiService, Depends(get_api_service)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    category: Annotated[str | None, Query()] = None,
) -> FeedbackListResponse:
    """List all adjuster feedback records."""
    return service.list_all_feedback(limit=limit, offset=offset, category=category)


@router.get("/export", response_model=FeedbackExportResponse)
def export_feedback(
    principal: Annotated[Principal, Depends(require_roles(*EXPORT_ROLES))],
    service: Annotated[ApiService, Depends(get_api_service)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    category: Annotated[str | None, Query()] = None,
) -> FeedbackExportResponse:
    """Export PII-sanitized active learning exemplars for prompt refinement."""
    return service.export_feedback_dataset(limit=limit, offset=offset, category=category)


@router.get("/metrics", response_model=AgreementMetricsResponse)
def get_metrics(
    principal: Annotated[Principal, Depends(require_roles(*APPROVER_OR_ADMIN_ROLES))],
    service: Annotated[ApiService, Depends(get_api_service)],
) -> AgreementMetricsResponse:
    """Retrieve agreement rate and drift metrics between agents and adjusters."""
    return service.get_agreement_metrics()
