"""
FraudAnalyst agent: investigation findings in, typed fraud advisory out.

A second pair of eyes on fraud, not a decision-maker. The analyst scores the
claim, names the concrete indicators, and states whether a human must look at
it before anything is paid. It can only reach fraud tooling — never policy or
document retrieval — and it cannot approve, deny, or change workflow state.

Domain consistency rules live here rather than in the prompt: a HIGH or
CRITICAL rating without named indicators is rejected, a score below the floor
for its own rating is rejected, and CRITICAL must ask for human scrutiny.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from casefile.agents.base import AgentFailedError, BaseAgent, lookup_tool
from casefile.agents.context import AgentContext
from casefile.agents.prompts import PromptTemplate, RenderedPrompt, get_prompt, render
from casefile.agents.providers import LLMProvider
from casefile.agents.results import AgentError, AgentErrorCategory
from casefile.models.contracts import FraudAnalysisRequest, FraudAnalysisResult
from casefile.models.domain import AgentType
from casefile.tools.contracts import ToolOutcome
from casefile.tools.registry import ToolRegistry
from casefile.workflow.hooks import EventSink

ALLOWED_FRAUD_ANALYST_TOOLS: frozenset[str] = frozenset(
    {"fraud_signal_lookup", "claim_history_lookup"}
)

# Minimum score each rating is allowed to carry, so "LOW" cannot hide 0.9.
_RISK_SCORE_FLOORS: dict[str, float] = {
    "LOW": 0.0,
    "MEDIUM": 0.3,
    "HIGH": 0.6,
    "CRITICAL": 0.85,
}


class FraudAnalystAgent(BaseAgent[FraudAnalysisRequest, FraudAnalysisResult]):
    """Specialized fraud advisor behind the typed boundary."""

    agent_type = AgentType.FRAUD_ANALYST
    output_contract_type = "fraud_analysis_result"
    allowed_tools: frozenset[str] = ALLOWED_FRAUD_ANALYST_TOOLS

    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str = "gpt-4o",
        temperature: float = 0.2,
        sink: EventSink | None = None,
        prompt: PromptTemplate | None = None,
        retry_guard: Callable[[int], bool] | None = None,
    ) -> None:
        super().__init__(
            provider,
            prompt or get_prompt("fraud_analyst"),
            model=model,
            temperature=temperature,
            sink=sink,
            retry_guard=retry_guard,
        )

    def validate_input(self, payload: FraudAnalysisRequest, ctx: AgentContext) -> None:
        """Fraud analysis needs investigation findings to reason over."""
        if not payload.investigation_result.findings_summary.strip():
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.INVALID_INPUT,
                    code="EMPTY_INVESTIGATION",
                    message="FraudAnalysisRequest carries no investigation findings",
                    retryable=False,
                )
            )

    def build_render(
        self, payload: FraudAnalysisRequest, ctx: AgentContext
    ) -> tuple[RenderedPrompt, dict[str, object]]:
        """Typed upstream findings travel the trusted channel."""
        assessment = (
            json.dumps(payload.fraud_assessment, sort_keys=True)
            if payload.fraud_assessment
            else "none supplied"
        )
        rendered = render(
            self._prompt,
            variables={
                "extraction": payload.extraction_result.model_dump_json(indent=1),
                "investigation": payload.investigation_result.model_dump_json(indent=1),
                "fraud_assessment": assessment,
            },
        )
        return rendered, {}

    def lookup(
        self,
        tool_name: str,
        raw_input: dict[str, object],
        *,
        agent_ctx: AgentContext,
        registry: ToolRegistry,
    ) -> ToolOutcome:
        """Request one authorized fraud tool through the registry."""
        return lookup_tool(
            registry, self.allowed_tools, tool_name, raw_input, agent_ctx, self.agent_type
        )

    def parse_output(
        self,
        raw: str,
        payload: FraudAnalysisRequest,
        ctx: AgentContext,
        render_meta: dict[str, object],
    ) -> FraudAnalysisResult:
        """Parse, validate, and consistency-check the fraud advisory."""
        data = self.parse_json_object(raw, contract="FraudAnalysisResult")
        result = self.validate_contract(FraudAnalysisResult, data, contract="FraudAnalysisResult")
        if result.workflow_id != payload.workflow_id:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.CONTRACT_VALIDATION,
                    code="WORKFLOW_MISMATCH",
                    message="FraudAnalysisResult workflow_id does not match the request",
                    retryable=False,
                )
            )
        if result.risk_level in ("HIGH", "CRITICAL") and not result.indicators:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.POLICY_VIOLATION,
                    code="ELEVATED_RISK_WITHOUT_INDICATORS",
                    message=f"{result.risk_level} risk requires at least one named indicator",
                    retryable=False,
                )
            )
        floor = _RISK_SCORE_FLOORS[result.risk_level]
        if result.risk_score + 1e-9 < floor:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.CONTRACT_VALIDATION,
                    code="SCORE_RATING_MISMATCH",
                    message=(
                        f"risk_score {result.risk_score:.2f} is below the "
                        f"{result.risk_level} floor of {floor:.2f}"
                    ),
                    retryable=False,
                )
            )
        if result.risk_level == "CRITICAL" and not result.requires_human_scrutiny:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.POLICY_VIOLATION,
                    code="CRITICAL_WITHOUT_SCRUTINY",
                    message="CRITICAL risk must request human scrutiny",
                    retryable=False,
                )
            )
        return result
