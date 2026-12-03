"""Deterministic provider and agent wiring extracted from ApiService."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from casefile.agents.compliance_officer import ComplianceOfficerAgent
from casefile.agents.deterministic import DeterministicProvider
from casefile.agents.extractor import ExtractorAgent
from casefile.agents.fraud_analyst import FraudAnalystAgent
from casefile.agents.investigator import InvestigatorAgent
from casefile.agents.providers import LLMRequest, LLMResponse
from casefile.agents.reviewer import ReviewerAgent
from casefile.api.budgets import _synthetic_tokens
from casefile.translation.protocols import TranslationServiceClientProtocol


class SmartDefaultProvider(DeterministicProvider):
    """
    Self-generating deterministic provider for API workflow runs.
    Automatically produces valid, schema-compliant responses matching
    the active runner's workflow_id and claim parameters when no scripted
    outcome is queued.
    """

    def __init__(
        self,
        provider_name: str = "smart-deterministic",
        fraud_assessment: Any | None = None,
        disaster_context: Any | None = None,
        claim_input: Any | None = None,
        runner_holder: list[object] | None = None,
    ) -> None:
        super().__init__(provider_name=provider_name)
        self._runner_holder: list[object] = runner_holder if runner_holder is not None else []
        self._fraud_assessment = fraud_assessment
        self._disaster_context = disaster_context
        self._claim_input = claim_input

    def set_fraud_assessment(self, assessment: Any) -> None:
        self._fraud_assessment = assessment

    def set_disaster_context(self, disaster_context: Any) -> None:
        self._disaster_context = disaster_context

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self._script:
            return super().complete(request)

        runner = self._runner_holder[0] if self._runner_holder else None
        active_run_id = getattr(runner, "active_run_id", None)
        claim = (
            self._claim_input
            if self._claim_input is not None
            else getattr(runner, "current_claim", None)
        )
        fa = self._fraud_assessment
        if fa is None and runner is not None:
            fa = getattr(runner, "current_fraud_assessment", None)
        dc = self._disaster_context
        if dc is None and runner is not None:
            dc = getattr(runner, "current_disaster_context", None)

        w_id_str = str(active_run_id) if active_run_id else str(uuid4())

        claimant = getattr(claim, "claimant_name", "Jane Doe")
        policy = getattr(claim, "policy_id", "POL-7001")
        inc_date = getattr(claim, "incident_date", "2026-04-10")
        amount = str(getattr(claim, "claim_amount", "2500.00"))
        desc = getattr(claim, "description", "Vehicle collision incident.")
        docs = list(getattr(claim, "documents", [])) or ["intake_claim_doc_001.pdf"]

        schema = getattr(request, "response_schema_name", "") or ""

        if "extraction" in schema.lower():
            payload: dict[str, object] = {
                "workflow_id": w_id_str,
                "claimant_name": claimant,
                "policy_id": policy,
                "incident_date": inc_date,
                "incident_location": "Main St",
                "incident_description": desc,
                "claim_amount": amount,
                "requested_coverage_type": "COLLISION",
                "documents_processed": docs,
                "extraction_confidence": 0.98,
                "missing_fields": [],
                "is_complete": True,
            }
        elif "investigation" in schema.lower():
            f_signals: dict[str, Any] = {
                "risk_score": 0.05,
                "signals": [],
                "flagged": False,
            }
            f_assessment_dict = None
            if fa is not None:
                f_signals = {
                    "risk_score": getattr(fa, "risk_score", 0.05),
                    "risk_category": str(getattr(fa, "risk_category", "LOW")),
                    "signals": [ind.description for ind in getattr(fa, "indicators", [])]
                    + [m.match_reason for m in getattr(fa, "external_matches", [])],
                    "flagged": getattr(fa, "requires_human_scrutiny", False),
                }
                f_assessment_dict = (
                    fa.model_dump(mode="json")
                    if hasattr(fa, "model_dump")
                    else (fa if isinstance(fa, dict) else None)
                )
            payload = {
                "workflow_id": w_id_str,
                "policy_details": {
                    "policy_id": policy,
                    "status": "ACTIVE",
                    "coverage_type": "COLLISION",
                },
                "claim_history": {"prior_claims_count": 0, "status": "CLEAN"},
                "repair_cost_validation": {
                    "is_valid": True,
                    "market_rate": (
                        float(amount) if amount.replace(".", "", 1).isdigit() else 2500.0
                    ),
                },
                "fraud_signals": f_signals,
                "fraud_assessment": f_assessment_dict,
                "supporting_documents": docs,
                "findings_summary": (
                    f"Policy {policy} is active. Evidence confirms valid claim for {claimant}."
                    if not (fa is not None and getattr(fa, "requires_human_scrutiny", False))
                    else f"Policy {policy} is active. Fraud scrutiny required: {getattr(fa, 'findings_summary', '')}"
                ),
                "evidence_strength": 0.95,
                "tool_calls_made": [
                    "policy_lookup",
                    "claim_history_lookup",
                    "fraud_signal_lookup",
                ],
                "investigation_duration_seconds": 1,
                "tools_succeeded": 3,
                "tools_failed": 0,
            }
            if dc is not None:
                d_id = getattr(dc, "disaster_id", None) or (
                    dc.get("disaster_id") if isinstance(dc, dict) else None
                )
                d_name = getattr(dc, "disaster_name", None) or (
                    dc.get("disaster_name") if isinstance(dc, dict) else None
                )
                if d_id and isinstance(payload.get("policy_details"), dict):
                    policy_dict = payload["policy_details"]
                    if isinstance(policy_dict, dict):
                        policy_dict["catastrophe_code"] = d_id
                if d_name:
                    payload["findings_summary"] = (
                        str(payload["findings_summary"])
                        + f" [Catastrophe context: {d_name} ({d_id})]"
                    )
        elif "fraudanalysis" in schema.lower():
            payload = {
                "workflow_id": w_id_str,
                "risk_level": "LOW",
                "risk_score": 0.1,
                "indicators": [],
                "evidence_sources": ["fraud_signal_lookup"],
                "requires_human_scrutiny": False,
                "rationale": "No elevated fraud indicators detected by deterministic advisory.",
            }
        elif "compliance" in schema.lower():
            payload = {
                "workflow_id": w_id_str,
                "verdict": "CLEAR",
                "exclusions_applied": [],
                "required_disclosures": [],
                "unmet_conditions": [],
                "rationale": "Policy coverage confirmed by deterministic advisory.",
            }
        elif "review" in schema.lower():
            has_fraud = getattr(fa, "requires_human_scrutiny", False) if fa is not None else False
            risk_level = (
                str(getattr(fa, "risk_category", "LOW")).upper() if fa is not None else "LOW"
            )
            if risk_level not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
                risk_level = "HIGH" if has_fraud else "LOW"

            payload = {
                "workflow_id": w_id_str,
                "decision": "APPROVE",
                "reasoning": (
                    f"Claim for {claimant} under policy {policy} is substantiated with consistent evidence."
                    if not has_fraud
                    else f"Claim for {claimant} under policy {policy} has elevated fraud signals ({risk_level}). Human review required."
                ),
                "confidence_score": 0.96 if not has_fraud else 0.85,
                "evidence_completeness": 1.0,
                "identified_gaps": [],
                "rework_feedback": None,
                "fraud_risk_level": risk_level,
                "fraud_signals_detected": has_fraud,
            }
        else:
            payload = {"workflow_id": w_id_str, "status": "OK"}

        content = json.dumps(payload)
        prompt_text = "".join(message.content for message in request.messages)
        return LLMResponse(
            request_id=request.request_id,
            content=content,
            input_tokens=_synthetic_tokens(prompt_text),
            output_tokens=_synthetic_tokens(content),
            latency_ms=10,
            model=request.model or "claude-3-5-sonnet-20241022",
            provider=self._provider_name,
        )


def _make_deterministic_agents(
    translation_client: TranslationServiceClientProtocol | None = None,
    fraud_assessment: Any | None = None,
    disaster_context: Any | None = None,
    claim_input: Any | None = None,
    runner_holder: list[object] | None = None,
) -> tuple[ExtractorAgent, InvestigatorAgent, ReviewerAgent]:
    """Build default deterministic agents for workflow execution."""
    holder = runner_holder if runner_holder is not None else []
    p_ext = SmartDefaultProvider(
        provider_name="extractor-prov",
        fraud_assessment=fraud_assessment,
        disaster_context=disaster_context,
        claim_input=claim_input,
        runner_holder=holder,
    )
    p_inv = SmartDefaultProvider(
        provider_name="investigator-prov",
        fraud_assessment=fraud_assessment,
        disaster_context=disaster_context,
        claim_input=claim_input,
        runner_holder=holder,
    )
    p_rev = SmartDefaultProvider(
        provider_name="reviewer-prov",
        fraud_assessment=fraud_assessment,
        disaster_context=disaster_context,
        claim_input=claim_input,
        runner_holder=holder,
    )
    return (
        ExtractorAgent(provider=p_ext, translation_client=translation_client),
        InvestigatorAgent(provider=p_inv),
        ReviewerAgent(provider=p_rev),
    )


def _make_advisory_agents(
    fraud_assessment: Any | None = None,
    disaster_context: Any | None = None,
    claim_input: Any | None = None,
    runner_holder: list[object] | None = None,
) -> tuple[FraudAnalystAgent, ComplianceOfficerAgent]:
    """Build the deterministic fraud and compliance advisors for a run."""
    holder = runner_holder if runner_holder is not None else []
    p_fraud = SmartDefaultProvider(
        provider_name="fraud-analyst-prov",
        fraud_assessment=fraud_assessment,
        disaster_context=disaster_context,
        claim_input=claim_input,
        runner_holder=holder,
    )
    p_compliance = SmartDefaultProvider(
        provider_name="compliance-prov",
        fraud_assessment=fraud_assessment,
        disaster_context=disaster_context,
        claim_input=claim_input,
        runner_holder=holder,
    )
    return (
        FraudAnalystAgent(provider=p_fraud),
        ComplianceOfficerAgent(provider=p_compliance),
    )
