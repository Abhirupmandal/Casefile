"""
Active Learning Dataset Exporter & Drift Analyzer (Phase 12 §6, Phase 12.7).

Provides:
- Export of PII-sanitized few-shot exemplars and fine-tuning datasets
- Rigorous PII leakage verification before external dataset emission
- Agreement rate tracking and drift detection between agent recommendations and human decisions
"""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from casefile.approval.feedback import PIISanitizer
from casefile.models.contracts import ApprovalFeedback
from casefile.models.domain import ApprovalStatus, HumanApproval


class ActiveLearningExemplar(BaseModel):
    """Structured, PII-sanitized training exemplar for agent prompt refinement."""

    exemplar_id: str
    claim_id: str
    approval_id: str
    workflow_run_id: str | None = None
    category: str
    adjuster_notes: str
    overridden_recommendation: str | None = None
    sanitized_context: dict[str, Any] | None = None
    created_at: str


class AgreementMetrics(BaseModel):
    """Adjudication agreement rate and drift analysis metrics."""

    total_evaluations: int = Field(ge=0)
    agreed_count: int = Field(ge=0)
    overridden_count: int = Field(ge=0)
    agreement_rate: float = Field(ge=0.0, le=1.0)
    override_rate: float = Field(ge=0.0, le=1.0)
    total_feedbacks: int = Field(ge=0)
    category_distribution: dict[str, int] = Field(default_factory=dict)
    drift_detected: bool = False
    drift_threshold: float = 0.85


class ActiveLearningExporter:
    """Exports and verifies PII-safe active learning datasets."""

    def __init__(self, sanitizer: PIISanitizer | None = None) -> None:
        self._sanitizer = sanitizer or PIISanitizer()

    def export_exemplars(
        self,
        feedbacks: list[ApprovalFeedback],
    ) -> list[ActiveLearningExemplar]:
        """Convert ApprovalFeedback records into validated, PII-scrubbed exemplars."""
        exemplars: list[ActiveLearningExemplar] = []
        for fb in feedbacks:
            # Re-verify and ensure context is scrubbed
            scrubbed_sample = (
                self._sanitizer.sanitize_dict(fb.sanitized_sample) if fb.sanitized_sample else None
            )
            scrubbed_notes = self._sanitizer.sanitize_text(fb.adjuster_notes)

            ex = ActiveLearningExemplar(
                exemplar_id=str(fb.feedback_id),
                claim_id=str(fb.claim_id),
                approval_id=str(fb.approval_id),
                workflow_run_id=str(fb.workflow_run_id) if fb.workflow_run_id else None,
                category=fb.category,
                adjuster_notes=scrubbed_notes,
                overridden_recommendation=fb.overridden_recommendation,
                sanitized_context=scrubbed_sample,
                created_at=fb.created_at.isoformat(),
            )
            self.verify_no_pii(ex)
            exemplars.append(ex)

        return exemplars

    def verify_no_pii(self, exemplar: ActiveLearningExemplar) -> bool:
        """Assert that no unredacted email, SSN, credit card, or raw phone numbers exist.

        Only the human-authored fields are scanned. Identifier fields are
        UUIDs, and a UUID such as ``18201090-3904-4833-b896-...`` contains four
        digit groups that satisfy the credit-card pattern, which made this
        check fail non-deterministically instead of on a real leak.
        """
        payload_str = json.dumps(
            {
                "adjuster_notes": exemplar.adjuster_notes,
                "overridden_recommendation": exemplar.overridden_recommendation,
                "sanitized_context": exemplar.sanitized_context,
            },
            default=str,
            sort_keys=True,
        )

        # Check for unredacted SSN
        if re.search(r"\b\d{3}-\d{2}-\d{4}\b", payload_str):
            raise ValueError(
                f"PII Leakage detected in exemplar {exemplar.exemplar_id}: Unredacted SSN found"
            )

        # Check for unredacted Email
        if re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b", payload_str):
            raise ValueError(
                f"PII Leakage detected in exemplar {exemplar.exemplar_id}: Unredacted Email found"
            )

        # Check for unredacted Credit Card
        if re.search(r"\b(?:\d{4}[ -]?){3}\d{4}\b", payload_str):
            raise ValueError(
                f"PII Leakage detected in exemplar {exemplar.exemplar_id}: Unredacted Credit Card found"
            )

        # Check for unredacted formatted Phone Number
        if re.search(r"(?:\(\d{3}\)[-.\s]?|\b\d{3}[-.\s])\d{3}[-.\s]\d{4}\b", payload_str):
            raise ValueError(
                f"PII Leakage detected in exemplar {exemplar.exemplar_id}: Unredacted Phone found"
            )

        return True


class DriftAnalyzer:
    """Computes agent-human alignment and detects concept or decision drift."""

    def __init__(self, drift_threshold: float = 0.85) -> None:
        self.drift_threshold = drift_threshold

    def calculate_metrics(
        self,
        approvals: list[HumanApproval],
        feedbacks: list[ApprovalFeedback] | None = None,
        recommendations: dict[UUID, str] | None = None,
    ) -> AgreementMetrics:
        """Analyze agreement rate between reviewer recommendations and final human decisions."""
        feedbacks = feedbacks or []
        recommendations = recommendations or {}
        category_dist: dict[str, int] = {}
        for fb in feedbacks:
            category_dist[fb.category] = category_dist.get(fb.category, 0) + 1

        total = len(approvals)
        if total == 0:
            return AgreementMetrics(
                total_evaluations=0,
                agreed_count=0,
                overridden_count=0,
                agreement_rate=1.0,
                override_rate=0.0,
                total_feedbacks=len(feedbacks),
                category_distribution=category_dist,
                drift_detected=False,
                drift_threshold=self.drift_threshold,
            )

        agreed = 0
        overridden = 0

        for app in approvals:
            # If status is still pending, skip
            if app.status not in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED):
                continue

            human_approved = app.status == ApprovalStatus.APPROVED
            raw_rec = recommendations.get(app.approval_id) or getattr(
                app, "reviewer_recommendation", None
            )
            rec = (raw_rec or "").upper()

            if app.is_override:
                overridden += 1
            elif rec:
                rec_was_approve = "APPROVE" in rec
                rec_was_reject = "REJECT" in rec
                if (rec_was_approve and human_approved) or (rec_was_reject and not human_approved):
                    agreed += 1
                else:
                    overridden += 1
            else:
                agreed += 1

        eval_total = agreed + overridden
        if eval_total == 0:
            eval_total = total
            agreed = total

        agreement_rate = round(agreed / eval_total, 4)
        override_rate = round(overridden / eval_total, 4)
        drift_detected = agreement_rate < self.drift_threshold

        return AgreementMetrics(
            total_evaluations=eval_total,
            agreed_count=agreed,
            overridden_count=overridden,
            agreement_rate=agreement_rate,
            override_rate=override_rate,
            total_feedbacks=len(feedbacks),
            category_distribution=category_dist,
            drift_detected=drift_detected,
            drift_threshold=self.drift_threshold,
        )
