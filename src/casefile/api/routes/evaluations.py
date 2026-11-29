"""
Evaluation results endpoints (Phase 7 §26).

- GET /api/v1/evaluations: Retrieve Phase 6 benchmark results and 22 derived metrics.
- GET /api/v1/evaluations/cases: List evaluation cases.
- GET /api/v1/evaluations/cases/{case_id}: Inspect single scenario details.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from casefile.api.auth import Principal, Role, require_roles
from casefile.api.dependencies import ApiService, get_api_service
from casefile.api.schemas.models import (
    AgreementMetricsResponse,
    EvaluationCaseSummary,
    EvaluationSummaryResponse,
    FeedbackExportResponse,
    FeedbackListResponse,
)

router = APIRouter(prefix="/api/v1/evaluations", tags=["Evaluations"])

VIEWER_AND_ABOVE = (
    Role.VIEWER,
    Role.OPERATOR,
    Role.CLAIM_REVIEWER,
    Role.SENIOR_REVIEWER,
    Role.CLAIM_SUPERVISOR,
    Role.ADMIN,
)


@router.get("", response_model=EvaluationSummaryResponse)
def get_evaluation_summary(
    principal: Annotated[Principal, Depends(require_roles(*VIEWER_AND_ABOVE))],
    service: Annotated[ApiService, Depends(get_api_service)],
) -> EvaluationSummaryResponse:
    """Retrieve full evaluation benchmark summary and all 22 metrics."""
    return service.get_evaluation_summary()


@router.get("/cases", response_model=list[EvaluationCaseSummary])
def list_evaluation_cases(
    principal: Annotated[Principal, Depends(require_roles(*VIEWER_AND_ABOVE))],
    service: Annotated[ApiService, Depends(get_api_service)],
) -> list[EvaluationCaseSummary]:
    """List all 30 evaluation cases."""
    return service.get_evaluation_summary().cases


@router.get("/cases/{case_id}", response_model=EvaluationCaseSummary)
def get_evaluation_case_detail(
    case_id: str,
    principal: Annotated[Principal, Depends(require_roles(*VIEWER_AND_ABOVE))],
    service: Annotated[ApiService, Depends(get_api_service)],
) -> EvaluationCaseSummary:
    """Retrieve details for a specific evaluation case."""
    return service.get_evaluation_case(case_id)


@router.get("/active-learning/feedback", response_model=FeedbackListResponse)
def list_active_learning_feedback(
    principal: Annotated[
        Principal,
        Depends(
            require_roles(
                Role.CLAIM_REVIEWER,
                Role.SENIOR_REVIEWER,
                Role.CLAIM_SUPERVISOR,
                Role.ADMIN,
            )
        ),
    ],
    service: Annotated[ApiService, Depends(get_api_service)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    category: str | None = None,
) -> FeedbackListResponse:
    """List PII-sanitized adjuster feedback records."""
    return service.list_all_feedback(limit=limit, offset=offset, category=category)


@router.get("/active-learning/export", response_model=FeedbackExportResponse)
def export_active_learning_dataset(
    principal: Annotated[
        Principal,
        Depends(require_roles(Role.CLAIM_SUPERVISOR, Role.ADMIN)),
    ],
    service: Annotated[ApiService, Depends(get_api_service)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    category: str | None = None,
) -> FeedbackExportResponse:
    """Export PII-verified active learning exemplars for prompt refinement."""
    return service.export_feedback_dataset(limit=limit, offset=offset, category=category)


@router.get("/active-learning/metrics", response_model=AgreementMetricsResponse)
def get_active_learning_metrics(
    principal: Annotated[Principal, Depends(require_roles(*VIEWER_AND_ABOVE))],
    service: Annotated[ApiService, Depends(get_api_service)],
) -> AgreementMetricsResponse:
    """Retrieve human-agent agreement rate and drift detection metrics."""
    return service.get_agreement_metrics()
