"""
Phase 12.7 Unit Tests: Active Learning, Feedback Capture & PII Sanitization.

Verifies:
1. PIISanitizer redacts emails, SSNs, credit cards, phones, VINs, addresses, policies,
   sensitive keys, and custom entity names.
2. FeedbackService validates inputs, persists ApprovalFeedback via UnitOfWork,
   and scrubs dynamic claim entities.
3. ActiveLearningExporter exports 50+ exemplars with zero PII leakage and rejects
   unredacted PII via verify_no_pii.
4. DriftAnalyzer computes agreement rates, override rates, and drift flags.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from casefile.approval.feedback import FeedbackCategory, FeedbackService, PIISanitizer
from casefile.approval.model import ApprovalRequest, ApprovalRole
from casefile.approval.service import ApprovalService
from casefile.evaluation.active_learning import (
    ActiveLearningExemplar,
    ActiveLearningExporter,
    DriftAnalyzer,
)
from casefile.models.contracts import ApprovalFeedback, WorkflowState
from casefile.models.domain import (
    ApprovalStatus,
    Claim,
    ClaimType,
    HumanApproval,
    Money,
)
from casefile.models.persistence import Base, get_session_factory
from casefile.storage.unit_of_work import UnitOfWork


@pytest.fixture
def engine() -> Any:
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    return eng


def _seed_approval(engine: Any) -> tuple[Any, Any, Any]:
    sessions = get_session_factory(engine)
    claim_id = uuid4()
    run_id = uuid4()
    claim = Claim(
        claim_id=claim_id,
        external_claim_id="EXT-FB-001",
        policy_number="POL-998877",
        customer_id="CUST-ALICE-MERCER",
        claim_type=ClaimType.COLLISION,
        date_of_loss=date(2026, 5, 1),
        date_reported=date(2026, 5, 2),
        description="Rear-end collision on Highway 101.",
        claim_amount=Money(amount=Decimal("4500.00")),
    )
    with UnitOfWork(sessions) as uow:
        uow.claims.save(claim)
        uow.commit()

    approval_svc = ApprovalService(sessions)
    approval = approval_svc.request_approval(
        ApprovalRequest(
            workflow_run_id=run_id,
            claim_id=claim_id,
            required_role=ApprovalRole.CLAIM_REVIEWER,
            requested_by="supervisor-agent",
            recommendation="APPROVE",
            decision_deadline=datetime.now(UTC) + timedelta(days=2),
            reviewer_summary="Standard review",
        ),
        current_state=WorkflowState.HUMAN_APPROVAL,
    )
    return approval.approval_id, claim_id, run_id


class TestPIISanitizer:
    def test_sanitize_text_redacts_all_patterns(self) -> None:
        sanitizer = PIISanitizer()
        raw = (
            "Claimant Alice Mercer (alice@example.com, SSN 123-45-6789, "
            "phone (555) 234-5678, card 4111-2222-3333-4444, "
            "VIN 1HGCM82633A004352, policy POL-998877) lives at 742 Evergreen Terrace Street."
        )
        cleaned = sanitizer.sanitize_text(raw, custom_entities=["Alice Mercer"])

        assert "Alice Mercer" not in cleaned
        assert "alice@example.com" not in cleaned
        assert "123-45-6789" not in cleaned
        assert "234-5678" not in cleaned
        assert "4111-2222-3333-4444" not in cleaned
        assert "1HGCM82633A004352" not in cleaned
        assert "POL-998877" not in cleaned
        assert "742 Evergreen Terrace Street" not in cleaned
        assert "[REDACTED_EMAIL]" in cleaned
        assert "[REDACTED_SSN]" in cleaned
        assert "[REDACTED_VIN]" in cleaned

    def test_sanitize_dict_redacts_sensitive_keys_and_nested_values(self) -> None:
        sanitizer = PIISanitizer()
        payload = {
            "claimant_name": "Bob Builder",
            "ssn": "999-88-7766",
            "nested": {
                "notes": "Reach out at bob@builder.org or 555-867-5309",
                "repair_amount": 1200.50,
            },
            "tags": ["safe-tag", "contact 123-45-6789"],
        }
        cleaned = sanitizer.sanitize_dict(payload, custom_entities=["Bob Builder"])
        assert cleaned is not None
        assert cleaned["claimant_name"] == "[REDACTED]"
        assert cleaned["ssn"] == "[REDACTED]"
        assert "bob@builder.org" not in cleaned["nested"]["notes"]
        assert "555-867-5309" not in cleaned["nested"]["notes"]
        assert cleaned["nested"]["repair_amount"] == 1200.50
        assert "123-45-6789" not in cleaned["tags"][1]


class TestFeedbackService:
    def test_submit_and_query_feedback_scrubs_pii(self, engine: Any) -> None:
        approval_id, claim_id, run_id = _seed_approval(engine)
        svc = FeedbackService(engine)

        fb = svc.submit_feedback(
            approval_id=approval_id,
            actor_id="adjuster-1",
            category="evidence_discrepancy",
            adjuster_notes=(
                "Customer CUST-ALICE-MERCER called from 555-123-4567 regarding POL-998877. "
                "Email was alice@example.com."
            ),
            overridden_recommendation="APPROVE",
            sample_context={
                "claimant_email": "alice@example.com",
                "summary": "Damage estimate 4500.00 verified; SSN 123-45-6789 removed.",
            },
        )

        assert fb.approval_id == approval_id
        assert fb.claim_id == claim_id
        assert fb.workflow_run_id == run_id
        assert fb.category == FeedbackCategory.EVIDENCE_DISCREPANCY
        assert "CUST-ALICE-MERCER" not in fb.adjuster_notes
        assert "555-123-4567" not in fb.adjuster_notes
        assert "POL-998877" not in fb.adjuster_notes
        assert "alice@example.com" not in fb.adjuster_notes
        assert fb.sanitized_sample is not None
        assert fb.sanitized_sample["claimant_email"] == "[REDACTED]"
        assert "123-45-6789" not in fb.sanitized_sample["summary"]

        fetched = svc.get_feedback(fb.feedback_id)
        assert fetched is not None
        assert fetched.feedback_id == fb.feedback_id
        assert len(svc.list_for_approval(approval_id)) == 1
        assert len(svc.list_for_claim(claim_id)) == 1
        assert len(svc.list_all()) == 1

    def test_unknown_category_falls_back_to_other(self, engine: Any) -> None:
        approval_id, _, _ = _seed_approval(engine)
        svc = FeedbackService(engine)
        fb = svc.submit_feedback(
            approval_id=approval_id,
            actor_id="adjuster-1",
            category="CUSTOM_UNKNOWN",
            adjuster_notes="Minor formatting note.",
        )
        assert fb.category == FeedbackCategory.OTHER

    def test_validation_rejects_missing_fields_and_unknown_approval(self, engine: Any) -> None:
        svc = FeedbackService(engine)
        with pytest.raises(ValueError, match="actor_id"):
            svc.submit_feedback(uuid4(), "", "OTHER", "Notes")
        with pytest.raises(ValueError, match="category"):
            svc.submit_feedback(uuid4(), "adj-1", "", "Notes")
        with pytest.raises(ValueError, match="adjuster_notes"):
            svc.submit_feedback(uuid4(), "adj-1", "OTHER", "   ")
        with pytest.raises(ValueError, match="not found"):
            svc.submit_feedback(uuid4(), "adj-1", "OTHER", "Valid notes")


class TestActiveLearningExporterAndDrift:
    def test_export_50_records_zero_pii_leakage(self, engine: Any) -> None:
        approval_id, _, _ = _seed_approval(engine)
        svc = FeedbackService(engine)

        for i in range(50):
            svc.submit_feedback(
                approval_id=approval_id,
                actor_id=f"adj-{i % 3}",
                category=FeedbackCategory.DAMAGE_OVERESTIMATE,
                adjuster_notes=(
                    f"Case #{i}: claimant email user{i}@test.com, SSN 123-45-6789, "
                    "phone (555) 987-6543, card 4000 1234 5678 9010."
                ),
                sample_context={"claimant": f"Person {i}", "delta": 250 + i},
            )

        feedbacks = svc.list_all(limit=100)
        assert len(feedbacks) == 50

        exporter = ActiveLearningExporter(sanitizer=svc.sanitizer)
        exemplars = exporter.export_exemplars(feedbacks)
        assert len(exemplars) == 50
        for ex in exemplars:
            serialized = ex.model_dump_json()
            assert "123-45-6789" not in serialized
            assert "@test.com" not in serialized
            assert "987-6543" not in serialized
            assert "4000 1234 5678 9010" not in serialized

    def test_verify_no_pii_detects_leakage(self) -> None:
        exporter = ActiveLearningExporter()
        leaky = ActiveLearningExemplar(
            exemplar_id=str(uuid4()),
            claim_id=str(uuid4()),
            approval_id=str(uuid4()),
            category="OTHER",
            adjuster_notes="Leaked SSN 123-45-6789",
            created_at=datetime.now(UTC).isoformat(),
        )
        with pytest.raises(ValueError, match="Unredacted SSN"):
            exporter.verify_no_pii(leaky)

    def test_verify_no_pii_ignores_card_like_uuid_identifiers(self) -> None:
        """UUIDs can contain four digit groups and must not read as a card number."""
        exporter = ActiveLearningExporter()
        clean = ActiveLearningExemplar(
            exemplar_id="18201090-3904-4833-b896-ee7ee491681c",
            claim_id="11112222-3333-4444-8888-999900001111",
            approval_id=str(uuid4()),
            category="OTHER",
            adjuster_notes="Card on file: [REDACTED_FINANCIAL]",
            created_at=datetime.now(UTC).isoformat(),
        )
        assert exporter.verify_no_pii(clean) is True

    def test_drift_analyzer_calculates_agreement_and_drift(self) -> None:
        analyzer = DriftAnalyzer(drift_threshold=0.85)

        empty = analyzer.calculate_metrics([])
        assert empty.total_evaluations == 0
        assert empty.agreement_rate == 1.0
        assert empty.drift_detected is False

        # The decision must be provably after the request: HumanApproval defaults
        # requested_at to "now" during construction, which on a microsecond clock
        # would otherwise land after a decided_at captured on the line above.
        decided_at = datetime.now(UTC)
        requested_at = decided_at - timedelta(minutes=5)
        approvals = [
            HumanApproval(
                workflow_run_id=uuid4(),
                claim_id=uuid4(),
                status=ApprovalStatus.APPROVED,
                approver_id="adj-1",
                approver_name="Adjuster One",
                approver_role="CLAIM_REVIEWER",
                requested_at=requested_at,
                decided_at=decided_at,
                is_override=False,
            ),
            HumanApproval(
                workflow_run_id=uuid4(),
                claim_id=uuid4(),
                status=ApprovalStatus.REJECTED,
                approver_id="adj-1",
                approver_name="Adjuster One",
                approver_role="CLAIM_REVIEWER",
                requested_at=requested_at,
                decided_at=decided_at,
                is_override=True,
                override_justification="Fraud missed by agent",
            ),
        ]
        fb = ApprovalFeedback(
            approval_id=approvals[1].approval_id,
            claim_id=approvals[1].claim_id,
            actor_id="adj-1",
            category=FeedbackCategory.MISSED_FRAUD_FLAG,
            adjuster_notes="Overridden due to staged accident.",
        )

        metrics = analyzer.calculate_metrics(approvals, [fb])
        assert metrics.total_evaluations == 2
        assert metrics.agreed_count == 1
        assert metrics.overridden_count == 1
        assert metrics.agreement_rate == 0.5
        assert metrics.override_rate == 0.5
        assert metrics.drift_detected is True
        assert metrics.category_distribution == {FeedbackCategory.MISSED_FRAUD_FLAG: 1}
