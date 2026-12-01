"""
ComplianceOfficer agent: policy coverage and disclosure advisory.

Checks the claim against policy coverage, exclusions and the disclosures a
decision has to carry, and returns CLEAR, CONDITIONS or BLOCK. It cannot
approve, deny or move workflow state, and it can only reach policy and
document tooling — fraud tooling stays with the investigator and the fraud
analyst.

A BLOCK or CONDITIONS verdict is only meaningful when it says why, so the
consistency rules reject an unexplained block, an unexplained condition, and a
CLEAR verdict that nevertheless applies policy exclusions.
"""

from __future__ import annotations

from collections.abc import Callable

from casefile.agents.base import AgentFailedError, BaseAgent, lookup_tool
from casefile.agents.context import AgentContext
from casefile.agents.prompts import PromptTemplate, RenderedPrompt, get_prompt, render
from casefile.agents.providers import LLMProvider
from casefile.agents.results import AgentError, AgentErrorCategory
from casefile.models.contracts import ComplianceReviewRequest, ComplianceReviewResult
from casefile.models.domain import AgentType
from casefile.tools.contracts import ToolOutcome
from casefile.tools.registry import ToolRegistry
from casefile.workflow.hooks import EventSink

ALLOWED_COMPLIANCE_TOOLS: frozenset[str] = frozenset(
    {"policy_lookup", "document_retrieval"}
)


class ComplianceOfficerAgent(BaseAgent[ComplianceReviewRequest, ComplianceReviewResult]):
    """Specialized compliance advisor behind the typed boundary."""

    agent_type = AgentType.COMPLIANCE_OFFICER
    output_contract_type = "compliance_review_result"
    allowed_tools: frozenset[str] = ALLOWED_COMPLIANCE_TOOLS

    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str = "claude-3-5-sonnet-20241022",
        temperature: float = 0.0,
        sink: EventSink | None = None,
        prompt: PromptTemplate | None = None,
        retry_guard: Callable[[int], bool] | None = None,
    ) -> None:
        super().__init__(
            provider,
            prompt or get_prompt("compliance_officer"),
            model=model,
            temperature=temperature,
            sink=sink,
            retry_guard=retry_guard,
        )

    def validate_input(self, payload: ComplianceReviewRequest, ctx: AgentContext) -> None:
        """A compliance check needs a policy to check the claim against."""
        if not payload.extraction_result.policy_id.strip():
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.INVALID_INPUT,
                    code="MISSING_POLICY",
                    message="ComplianceReviewRequest carries no policy identifier",
                    retryable=False,
                )
            )

    def build_render(
        self, payload: ComplianceReviewRequest, ctx: AgentContext
    ) -> tuple[RenderedPrompt, dict[str, object]]:
        rendered = render(
            self._prompt,
            variables={
                "extraction": payload.extraction_result.model_dump_json(indent=1),
                "investigation": payload.investigation_result.model_dump_json(indent=1),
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
        """Request one authorized policy/document tool through the registry."""
        return lookup_tool(
            registry, self.allowed_tools, tool_name, raw_input, agent_ctx, self.agent_type
        )

    def parse_output(
        self,
        raw: str,
        payload: ComplianceReviewRequest,
        ctx: AgentContext,
        render_meta: dict[str, object],
    ) -> ComplianceReviewResult:
        """Parse, validate, and consistency-check the compliance advisory."""
        data = self.parse_json_object(raw, contract="ComplianceReviewResult")
        result = self.validate_contract(
            ComplianceReviewResult, data, contract="ComplianceReviewResult"
        )
        if result.workflow_id != payload.workflow_id:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.CONTRACT_VALIDATION,
                    code="WORKFLOW_MISMATCH",
                    message="ComplianceReviewResult workflow_id does not match the request",
                    retryable=False,
                )
            )
        if result.verdict == "BLOCK" and not (
            result.exclusions_applied or result.unmet_conditions
        ):
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.POLICY_VIOLATION,
                    code="BLOCK_WITHOUT_CAUSE",
                    message="A BLOCK verdict must name an exclusion or an unmet condition",
                    retryable=False,
                )
            )
        if result.verdict == "CONDITIONS" and not (
            result.required_disclosures or result.unmet_conditions
        ):
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.POLICY_VIOLATION,
                    code="CONDITIONS_WITHOUT_DETAIL",
                    message="A CONDITIONS verdict must name disclosures or unmet conditions",
                    retryable=False,
                )
            )
        if result.verdict == "CLEAR" and result.exclusions_applied:
            raise AgentFailedError(
                AgentError(
                    category=AgentErrorCategory.CONTRACT_VALIDATION,
                    code="CLEAR_WITH_EXCLUSIONS",
                    message="A CLEAR verdict cannot apply policy exclusions",
                    retryable=False,
                )
            )
        return result
