"""
Phase 12.7 Security & API Integration Tests: Active Learning & Adjuster Feedback.

Verifies:
1. Unauthenticated requests to feedback and active-learning endpoints are rejected (401).
2. Role-based access control (RBAC) enforces least privilege across submit, list, export, and metrics.
3. End-to-end API submission scrubs PII before persistence and derives actor_id from Principal.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from casefile.api.app import create_app
from casefile.api.auth import Role
from casefile.api.dependencies import set_api_service
from casefile.api.service import ApiService
from casefile.approval.model import ApprovalRequest, ApprovalRole
from casefile.models.contracts import WorkflowState
from casefile.models.domain import Claim, ClaimType, Money
from casefile.models.persistence import Base
from casefile.storage.unit_of_work import UnitOfWork


@pytest.fixture
def shared_engine() -> Any:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def api_service(shared_engine: Any) -> ApiService:
    return ApiService(engine=shared_engine)


@pytest.fixture
def test_client(api_service: ApiService) -> TestClient:
    app = create_app(engine=api_service.engine)
    set_api_service(api_service)
    return TestClient(app)


def _token_for(role: Role) -> dict[str, str]:
    token_map = {
        Role.OPERATOR: "dev-operator-token",
        Role.CLAIM_SUPERVISOR: "dev-supervisor-token",
        Role.CLAIM_REVIEWER: "dev-reviewer-token",
        Role.CLAIMANT: "dev-claimant-token",
        Role.VIEWER: "dev-viewer-token",
    }
    return {"Authorization": f"Bearer {token_map[role]}"}


def _seed_pending_approval(api_service: ApiService) -> str:
    claim_id = uuid4()
    run_id = uuid4()
    claim = Claim(
        claim_id=claim_id,
        external_claim_id="EXT-SEC-FB-001",
        policy_number="POL-445566",
        customer_id="CUST-JANE-ROE",
        claim_type=ClaimType.COLLISION,
        date_of_loss=date(2026, 6, 1),
        date_reported=date(2026, 6, 2),
        description="Side impact collision.",
        claim_amount=Money(amount=Decimal("3200.00")),
    )
    with UnitOfWork(api_service.session_factory) as uow:
        uow.claims.save(claim)
        uow.commit()

    approval = api_service.approval_service.request_approval(
        ApprovalRequest(
            workflow_run_id=run_id,
            claim_id=claim_id,
            required_role=ApprovalRole.CLAIM_REVIEWER,
            requested_by="supervisor-agent",
            recommendation="APPROVE",
            decision_deadline=datetime.now(UTC) + timedelta(days=2),
            reviewer_summary="Review required",
        ),
        current_state=WorkflowState.HUMAN_APPROVAL,
    )
    return str(approval.approval_id)


def test_unauthenticated_feedback_endpoints_rejected(test_client: TestClient) -> None:
    aid = str(uuid4())
    assert test_client.post(f"/api/v1/approvals/{aid}/feedback", json={}).status_code == 401
    assert test_client.get(f"/api/v1/approvals/{aid}/feedback").status_code == 401
    assert test_client.get("/api/v1/evaluations/active-learning/feedback").status_code == 401
    assert test_client.get("/api/v1/evaluations/active-learning/export").status_code == 401
    assert test_client.get("/api/v1/evaluations/active-learning/metrics").status_code == 401


def test_rbac_enforced_on_feedback_and_export(
    test_client: TestClient, api_service: ApiService
) -> None:
    approval_id = _seed_pending_approval(api_service)
    payload = {
        "category": "EVIDENCE_DISCREPANCY",
        "adjuster_notes": "Police report contradicts initial estimate.",
    }

    # VIEWER, OPERATOR, CLAIMANT cannot submit feedback
    for forbidden_role in (Role.VIEWER, Role.OPERATOR, Role.CLAIMANT):
        resp = test_client.post(
            f"/api/v1/approvals/{approval_id}/feedback",
            json=payload,
            headers=_token_for(forbidden_role),
        )
        assert resp.status_code == 403

    # CLAIM_REVIEWER can submit & read feedback, but CANNOT export training dataset
    resp_rev = test_client.post(
        f"/api/v1/approvals/{approval_id}/feedback",
        json=payload,
        headers=_token_for(Role.CLAIM_REVIEWER),
    )
    assert resp_rev.status_code == 201

    resp_export_denied = test_client.get(
        "/api/v1/evaluations/active-learning/export",
        headers=_token_for(Role.CLAIM_REVIEWER),
    )
    assert resp_export_denied.status_code == 403

    # CLAIM_SUPERVISOR can export dataset
    resp_export_ok = test_client.get(
        "/api/v1/evaluations/active-learning/export",
        headers=_token_for(Role.CLAIM_SUPERVISOR),
    )
    assert resp_export_ok.status_code == 200
    assert resp_export_ok.json()["total_count"] == 1


def test_api_feedback_scrubs_pii_and_derives_actor_from_principal(
    test_client: TestClient, api_service: ApiService
) -> None:
    approval_id = _seed_pending_approval(api_service)

    resp = test_client.post(
        f"/api/v1/approvals/{approval_id}/feedback",
        json={
            "category": "FALSE_FRAUD_FLAG",
            "adjuster_notes": (
                "Verified CUST-JANE-ROE via jane.roe@example.com and (555) 333-4444. "
                "Policy POL-445566 is active; SSN 123-45-6789 not needed."
            ),
            "overridden_recommendation": "REJECT",
            "sample_context": {
                "claimant_phone": "555-333-4444",
                "repair_cost": 3200,
            },
        },
        headers=_token_for(Role.CLAIM_REVIEWER),
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["actor_id"] == "reviewer-alice"
    assert "CUST-JANE-ROE" not in data["adjuster_notes"]
    assert "jane.roe@example.com" not in data["adjuster_notes"]
    assert "333-4444" not in data["adjuster_notes"]
    assert "POL-445566" not in data["adjuster_notes"]
    assert "123-45-6789" not in data["adjuster_notes"]
    assert data["sanitized_sample"]["claimant_phone"] == "[REDACTED]"

    list_resp = test_client.get(
        f"/api/v1/approvals/{approval_id}/feedback",
        headers=_token_for(Role.CLAIM_REVIEWER),
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    metrics_resp = test_client.get(
        "/api/v1/evaluations/active-learning/metrics",
        headers=_token_for(Role.VIEWER),
    )
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["total_feedbacks"] == 1
