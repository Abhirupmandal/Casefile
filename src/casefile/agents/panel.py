"""
Specialist advisory panel for the review step.

Two independent advisors look at a claim before the reviewer decides:

- :class:`~casefile.agents.fraud_analyst.FraudAnalystAgent` scores fraud risk.
- :class:`~casefile.agents.compliance_officer.ComplianceOfficerAgent` checks
  policy coverage, exclusions and required disclosures.

Their typed findings are attached to the review request, so the reviewer sees
them and the workflow can enforce the hard cases (a compliance BLOCK or a
CRITICAL fraud rating forbids an APPROVE). Advisory failure is recorded and
ignored: losing advice must never strand a claim that the reviewer could still
assess.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from casefile.agents.base import AgentFailedError
from casefile.agents.compliance_officer import ComplianceOfficerAgent
from casefile.agents.context import AgentContext
from casefile.agents.fraud_analyst import FraudAnalystAgent
from casefile.agents.results import AgentExecutionRecord
from casefile.models.contracts import (
    ComplianceReviewRequest,
    ComplianceReviewResult,
    ExtractionResult,
    FraudAnalysisRequest,
    FraudAnalysisResult,
    InvestigationResult,
)
from casefile.models.domain import AgentType


@dataclass(frozen=True)
class AdvisoryOutcome:
    """What the panel produced, including failed records and error codes."""

    fraud: FraudAnalysisResult | None = None
    compliance: ComplianceReviewResult | None = None
    records: tuple[AgentExecutionRecord, ...] = ()
    errors: tuple[str, ...] = ()

    def fraud_payload(self) -> dict[str, Any] | None:
        """Advisory as a JSON-safe dict for the review request."""
        return self.fraud.model_dump(mode="json") if self.fraud is not None else None

    def compliance_payload(self) -> dict[str, Any] | None:
        """Advisory as a JSON-safe dict for the review request."""
        return self.compliance.model_dump(mode="json") if self.compliance is not None else None

    def summary(self) -> str:
        """One-line description used in hooks and logs."""
        parts: list[str] = []
        if self.fraud is not None:
            parts.append(f"fraud={self.fraud.risk_level}")
        if self.compliance is not None:
            parts.append(f"compliance={self.compliance.verdict}")
        if self.errors:
            parts.append(f"errors={len(self.errors)}")
        return ", ".join(parts) or "no advisories"


class AdvisoryPanel:
    """Runs both advisors for one claim and collects their typed output."""

    def __init__(
        self,
        fraud_analyst: FraudAnalystAgent,
        compliance_officer: ComplianceOfficerAgent,
    ) -> None:
        self._fraud_analyst = fraud_analyst
        self._compliance_officer = compliance_officer

    def review(
        self,
        *,
        workflow_id: UUID,
        claim_id: UUID,
        correlation_id: UUID,
        extraction_result: ExtractionResult,
        investigation_result: InvestigationResult,
        fraud_assessment: dict[str, Any] | None = None,
        rework_count: int = 0,
        max_attempts: int = 2,
    ) -> AdvisoryOutcome:
        """Run both advisors; never raises for an advisory failure."""
        records: list[AgentExecutionRecord] = []
        errors: list[str] = []

        fraud_ctx = AgentContext(
            claim_id=claim_id,
            workflow_run_id=workflow_id,
            correlation_id=correlation_id,
            agent=AgentType.FRAUD_ANALYST,
            max_attempts=max_attempts,
        )
        compliance_ctx = AgentContext(
            claim_id=claim_id,
            workflow_run_id=workflow_id,
            correlation_id=correlation_id,
            agent=AgentType.COMPLIANCE_OFFICER,
            max_attempts=max_attempts,
        )

        fraud: FraudAnalysisResult | None = None
        try:
            fraud, record = self._fraud_analyst.run(
                FraudAnalysisRequest(
                    workflow_id=workflow_id,
                    claim_id=claim_id,
                    extraction_result=extraction_result,
                    investigation_result=investigation_result,
                    fraud_assessment=fraud_assessment,
                    rework_count=rework_count,
                ),
                fraud_ctx,
            )
            records.append(record)
        except AgentFailedError as exc:
            errors.append(f"{AgentType.FRAUD_ANALYST.value}: {exc.error.code}")
            if exc.record is not None:
                records.append(exc.record)

        compliance: ComplianceReviewResult | None = None
        try:
            compliance, record = self._compliance_officer.run(
                ComplianceReviewRequest(
                    workflow_id=workflow_id,
                    claim_id=claim_id,
                    extraction_result=extraction_result,
                    investigation_result=investigation_result,
                ),
                compliance_ctx,
            )
            records.append(record)
        except AgentFailedError as exc:
            errors.append(f"{AgentType.COMPLIANCE_OFFICER.value}: {exc.error.code}")
            if exc.record is not None:
                records.append(exc.record)

        return AdvisoryOutcome(
            fraud=fraud,
            compliance=compliance,
            records=tuple(records),
            errors=tuple(errors),
        )
