"""
CASEFILE deterministic multi-agent workflow runner (Phase 2, Phase 3, Phase 4).

Orchestrates the complete CASEFILE lifecycle:
RECEIVED -> EXTRACTION -> INVESTIGATION -> REVIEW -> HUMAN_APPROVAL / TERMINAL.

Coordinates Supervisor routing, specialist agents (Extractor, Investigator,
Reviewer), bounded retries, bounded reviewer rework, typed handoffs via
ContractEnvelope, terminal state safety, durable checkpointing, and hard budget enforcement.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from casefile.agents.base import AgentFailedError
from casefile.agents.context import AgentContext
from casefile.agents.extractor import ExtractorAgent
from casefile.agents.investigator import InvestigatorAgent
from casefile.agents.panel import AdvisoryOutcome, AdvisoryPanel
from casefile.agents.reviewer import ReviewerAgent
from casefile.approval.model import (
    ApprovalAuthorizer,
    ApprovalDecision,
    ApprovalVerdict,
)
from casefile.budget.engine import BudgetEngine, ReserveKind
from casefile.budget.pricing import ModelUsage
from casefile.budget.termination import to_workflow_state
from casefile.checkpoint.model import (
    Checkpoint,
    CheckpointKind,
    RecordedAgentOutput,
    RecordedToolOutput,
    TransitionPathEntry,
)
from casefile.checkpoint.policy import should_checkpoint
from casefile.checkpoint.repository import CheckpointRepository
from casefile.checkpoint.resume import resume_from_checkpoint
from casefile.models.contracts import (
    ClaimInput,
    DecisionExplanation,
    DisasterContext,
    ExtractionRequest,
    ExtractionResult,
    InvestigationRequest,
    InvestigationResult,
    ReviewRequest,
    ReviewResult,
    WorkflowState,
)
from casefile.models.domain import (
    ActorType,
    AgentType,
    AuditEvent,
    AuditEventType,
    AuditResult,
    Claim,
    HumanApprovalRequest,
    Money,
    Recommendation,
    RecommendationType,
)
from casefile.models.envelope import ContractEnvelope
from casefile.storage.errors import PersistenceError, PersistenceErrorCode
from casefile.workflow.auto_approval import (
    AutoApprovalPolicy,
    evaluate_auto_approval,
)
from casefile.workflow.context import (
    Clock,
    RunContext,
    SystemClock,
    WorkflowContext,
    WorkflowSnapshot,
)
from casefile.workflow.engine import WorkflowEngine
from casefile.workflow.explainability import ExplanationEngine
from casefile.workflow.hooks import (
    EventSink,
    HookPayload,
    NullSink,
    WorkflowHookEvent,
)
from casefile.workflow.states import is_terminal
from casefile.workflow.store import record_to_event, snapshot_to_run
from casefile.workflow.supervisor import NodeName, RouteAction, SupervisorRouter
from casefile.workflow.transitions import TransitionEvent
from casefile.workflow.triggers import Trigger

if TYPE_CHECKING:
    from casefile.observability.provider import Observability
    from casefile.storage.unit_of_work import UnitOfWork
    from casefile.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def _trusted_claim_keys(claim: ClaimInput | Claim) -> tuple[str, str]:
    """Return (policy_number, customer_id) from a trusted submitted claim.

    ``WorkflowContext.claim`` holds either the API's ``ClaimInput`` or the
    persisted domain ``Claim``. Both are trustworthy; model-extracted values
    are not, because untrusted documents feed them.
    """
    if isinstance(claim, ClaimInput):
        # ClaimInput carries the claimant name where a customer id would be;
        # that is what claim history has always been looked up with.
        return claim.policy_id, claim.claimant_name
    return claim.policy_number, claim.customer_id


class WorkflowRunner:
    """
    Deterministic multi-agent workflow orchestrator.

    Executes specialist agents under Supervisor routing and engine state transitions.
    Enforces terminal state immutability, bounded retries, bounded rework loops,
    step exhaustion ceilings, and budget enforcement.
    """

    def __init__(
        self,
        extractor: ExtractorAgent,
        investigator: InvestigatorAgent,
        reviewer: ReviewerAgent,
        *,
        engine: WorkflowEngine | None = None,
        router: SupervisorRouter | None = None,
        clock: Clock | None = None,
        sink: EventSink | None = None,
        max_agent_retries: int = 3,
        max_rework_cycles: int = 3,
        max_steps: int = 50,
        uow_factory: Callable[[], UnitOfWork] | None = None,
        tool_registry: ToolRegistry | None = None,
        checkpoint_repo: CheckpointRepository | None = None,
        budget_engine: BudgetEngine | None = None,
        approval_service: Any = None,
        obs: Observability | None = None,
        parallel_tools: bool = False,
        auto_approval_policy: AutoApprovalPolicy | None = None,
        advisory_panel: AdvisoryPanel | None = None,
    ) -> None:
        self._extractor = extractor
        self._investigator = investigator
        self._reviewer = reviewer
        self._advisory_panel = advisory_panel
        self._engine = engine or WorkflowEngine()
        self._router = router or SupervisorRouter()
        self._clock = clock or SystemClock()
        self._sink = sink or NullSink()
        self._max_agent_retries = max_agent_retries
        self._max_rework_cycles = max_rework_cycles
        self._max_steps = max_steps
        self._uow_factory = uow_factory
        self._tool_registry = tool_registry
        self._checkpoint_repo = checkpoint_repo
        self._budget_engine = budget_engine
        self._approval_service = approval_service
        self._obs = obs
        self._parallel_tools = parallel_tools
        self._auto_approval_policy = auto_approval_policy
        self.active_run_id: UUID | None = None
        self.current_claim: ClaimInput | None = None
        self.current_fraud_assessment: Any | None = None
        self.current_disaster_context: DisasterContext | None = None

        for agent in (extractor, investigator, reviewer):
            prov = getattr(agent, "_provider", None)
            if prov is not None and hasattr(prov, "_runner_holder"):
                prov._runner_holder.clear()
                prov._runner_holder.append(self)

    def bind_run_context(
        self,
        *,
        claim: ClaimInput | None = None,
        fraud_assessment: Any | None = None,
        disaster_context: DisasterContext | None = None,
    ) -> None:
        """Publish this run's claim context for provider payload generation.

        Providers reach the runner through their holder list, so the context
        has to live on the runner. It is exposed as public, typed attributes
        rather than private ones assigned from the API layer.
        """
        self.current_claim = claim
        self.current_fraud_assessment = fraud_assessment
        self.current_disaster_context = disaster_context

    @property
    def engine(self) -> WorkflowEngine:
        return self._engine

    @property
    def router(self) -> SupervisorRouter:
        return self._router

    @property
    def checkpoint_repo(self) -> CheckpointRepository | None:
        return self._checkpoint_repo

    @property
    def budget_engine(self) -> BudgetEngine | None:
        return self._budget_engine

    @property
    def parallel_tools(self) -> bool:
        return self._parallel_tools

    @property
    def auto_approval_policy(self) -> AutoApprovalPolicy | None:
        return self._auto_approval_policy

    @property
    def approval_service(self) -> Any:
        return self._approval_service

    @property
    def obs(self) -> Observability | None:
        return self._obs

    @property
    def max_steps(self) -> int:
        return self._max_steps

    def _collect_recorded_agents(self, wf_ctx: WorkflowContext) -> tuple[RecordedAgentOutput, ...]:
        outputs: list[RecordedAgentOutput] = []
        if wf_ctx.extraction_result is not None:
            outputs.append(
                RecordedAgentOutput(
                    agent=AgentType.EXTRACTOR,
                    contract_type="extraction_result",
                    output_json=wf_ctx.extraction_result.model_dump_json(),
                    execution_id=uuid4(),
                )
            )
        if wf_ctx.investigation_result is not None:
            outputs.append(
                RecordedAgentOutput(
                    agent=AgentType.INVESTIGATOR,
                    contract_type="investigation_result",
                    output_json=wf_ctx.investigation_result.model_dump_json(),
                    execution_id=uuid4(),
                )
            )
        if wf_ctx.review_result is not None:
            outputs.append(
                RecordedAgentOutput(
                    agent=AgentType.REVIEWER,
                    contract_type="review_result",
                    output_json=wf_ctx.review_result.model_dump_json(),
                    execution_id=uuid4(),
                )
            )
        return tuple(outputs)

    def _collect_recorded_tools(self, wf_ctx: WorkflowContext) -> tuple[RecordedToolOutput, ...]:
        outputs: list[RecordedToolOutput] = []
        for call in wf_ctx.tool_calls:
            output_json = ""
            if hasattr(call, "output"):
                out = call.output
                if hasattr(out, "model_dump_json"):
                    output_json = out.model_dump_json()
                elif isinstance(out, str):
                    output_json = out
                else:
                    output_json = json.dumps(out, default=str)
            outputs.append(
                RecordedToolOutput(
                    tool_name=getattr(call, "tool_name", "unknown"),
                    invocation_id=getattr(call, "invocation_id", uuid4()),
                    input_hash="",
                    output_json=output_json,
                    idempotency_key=str(getattr(call, "idempotency_key", uuid4())),
                )
            )
        return tuple(outputs)

    def _apply_and_persist(
        self,
        snapshot: WorkflowSnapshot,
        event: TransitionEvent,
        run_ctx: RunContext,
        wf_ctx: WorkflowContext,
    ) -> WorkflowSnapshot:
        apply_res = self._engine.apply(snapshot, event, run_ctx)
        wf_ctx.current_snapshot = apply_res.snapshot

        latest_cp: Checkpoint | None = None
        if self._checkpoint_repo is not None:
            latest_cp = self._checkpoint_repo.get_latest(wf_ctx.workflow_run_id)

        checkpoint_to_save: Checkpoint | None = None
        approval_req: HumanApprovalRequest | None = None
        if self._checkpoint_repo is not None and apply_res.record is not None:
            take_cp, cp_kind = should_checkpoint(apply_res.record, latest_cp)
            if take_cp:
                rec_agents = self._collect_recorded_agents(wf_ctx)
                rec_tools = self._collect_recorded_tools(wf_ctx)
                if latest_cp is not None:
                    path_entries = latest_cp.path + (
                        TransitionPathEntry(
                            sequence_no=apply_res.record.sequence_no,
                            trigger=apply_res.record.trigger,
                            actor=apply_res.record.actor,
                            reason=apply_res.record.reason,
                        ),
                    )
                else:
                    path_entries = (
                        TransitionPathEntry(
                            sequence_no=apply_res.record.sequence_no,
                            trigger=apply_res.record.trigger,
                            actor=apply_res.record.actor,
                            reason=apply_res.record.reason,
                        ),
                    )

                approval_req = None
                if cp_kind == CheckpointKind.HUMAN_WAIT:
                    now = datetime.now(UTC)
                    claim_amount = Decimal("100.00")
                    if (
                        wf_ctx.claim is not None
                        and getattr(wf_ctx.claim, "claim_amount", None) is not None
                    ):
                        claim_amount = Decimal(str(wf_ctx.claim.claim_amount))
                    summary = "Awaiting human approval"
                    conf = 0.95
                    rec_type = RecommendationType.APPROVE_FULL
                    if wf_ctx.review_result is not None:
                        summary = wf_ctx.review_result.reasoning
                        conf = float(wf_ctx.review_result.confidence_score)
                        if wf_ctx.review_result.decision == "APPROVE_PARTIAL":
                            rec_type = RecommendationType.APPROVE_PARTIAL
                        elif wf_ctx.review_result.decision == "REJECT":
                            rec_type = RecommendationType.DENY

                    has_fraud_signals = bool(
                        (
                            wf_ctx.review_result is not None
                            and (
                                wf_ctx.review_result.fraud_signals_detected
                                or wf_ctx.review_result.fraud_risk_level in ("HIGH", "CRITICAL")
                            )
                        )
                        or (
                            wf_ctx.fraud_assessment is not None
                            and (
                                getattr(wf_ctx.fraud_assessment, "requires_human_scrutiny", False)
                                or str(
                                    getattr(wf_ctx.fraud_assessment, "risk_category", "")
                                ).upper()
                                in ("HIGH", "CRITICAL")
                            )
                        )
                        or (
                            wf_ctx.investigation_result is not None
                            and (
                                bool(
                                    wf_ctx.investigation_result.fraud_signals.get("flagged", False)
                                )
                                or str(
                                    wf_ctx.investigation_result.fraud_signals.get(
                                        "risk_category", ""
                                    )
                                ).upper()
                                in ("HIGH", "CRITICAL")
                                or str(
                                    wf_ctx.investigation_result.fraud_signals.get("risk_level", "")
                                ).upper()
                                in ("HIGH", "CRITICAL")
                            )
                        )
                    )
                    if has_fraud_signals:
                        summary = f"[FRAUD SCRUTINY REQUIRED] {summary}"
                        wf_ctx.workflow_metadata["fraud_scrutiny_required"] = "true"
                        if wf_ctx.review_result is not None:
                            wf_ctx.workflow_metadata["fraud_risk_level"] = str(
                                wf_ctx.review_result.fraud_risk_level
                            )
                            wf_ctx.workflow_metadata["fraud_signals_detected"] = str(
                                wf_ctx.review_result.fraud_signals_detected
                            )

                    approval_req = HumanApprovalRequest(
                        workflow_run_id=wf_ctx.workflow_run_id,
                        claim_id=wf_ctx.claim_id,
                        recommendation=Recommendation(
                            claim_id=wf_ctx.claim_id,
                            recommendation_type=rec_type,
                            estimated_payout=Money(amount=claim_amount),
                            notes=summary,
                            confidence=conf,
                        ),
                        reviewer_summary=summary,
                        deadline=now + timedelta(hours=24),
                    )

                checkpoint_to_save = Checkpoint(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    state=apply_res.snapshot.current_state,
                    kind=cp_kind,
                    snapshot=apply_res.snapshot,
                    step_count=apply_res.snapshot.step_count,
                    rework_count=apply_res.snapshot.rework_count,
                    recorded_tools=rec_tools,
                    recorded_agents=rec_agents,
                    path=path_entries,
                    approval_request=approval_req,
                    terminal_reason=(
                        apply_res.record.reason
                        if apply_res.snapshot.current_state.is_terminal
                        else None
                    ),
                    correlation_id=wf_ctx.correlation_id,
                    parent_checkpoint_id=latest_cp.checkpoint_id if latest_cp else None,
                ).sealed()

        if self._uow_factory is not None:
            with self._uow_factory() as uow:
                uow.runs.save(snapshot_to_run(apply_res.snapshot))
                if apply_res.record is not None:
                    uow.workflow_events.append(record_to_event(apply_res.record))
                if checkpoint_to_save is not None:
                    uow.checkpoints.create(checkpoint_to_save)
                    self._emit(
                        WorkflowHookEvent.CHECKPOINT_CREATED,
                        wf_ctx,
                        f"Checkpoint {checkpoint_to_save.checkpoint_id} persisted",
                    )
        elif checkpoint_to_save is not None and self._checkpoint_repo is not None:
            self._checkpoint_repo.create(checkpoint_to_save)
            self._emit(
                WorkflowHookEvent.CHECKPOINT_CREATED,
                wf_ctx,
                f"Checkpoint {checkpoint_to_save.checkpoint_id} persisted",
            )

        if approval_req is not None and self._approval_service is not None:
            with suppress(Exception):
                self._approval_service.request_approval(approval_req)

        return apply_res.snapshot

    def _persist_agent_execution(
        self,
        record: Any,
        operation: str,
        wf_ctx: WorkflowContext,
    ) -> None:
        if self._uow_factory is None or record is None:
            return
        with self._uow_factory() as uow:
            uow.agent_executions.save(
                record,
                operation=operation,
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
            )

    def _persist_tool_calls(self, wf_ctx: WorkflowContext) -> None:
        if self._uow_factory is None or self._tool_registry is None:
            return
        with self._uow_factory() as uow:
            for call in self._tool_registry.recorded_calls:
                if call.workflow_run_id != wf_ctx.workflow_run_id:
                    continue
                try:
                    uow.tool_invocations.save(call)
                except PersistenceError as exc:
                    if exc.code == PersistenceErrorCode.INTEGRITY_VIOLATION:
                        continue
                    raise
                wf_ctx.record_tool_call(call)

    def _persist_decision_explanation(
        self,
        explanation: DecisionExplanation,
        wf_ctx: WorkflowContext,
    ) -> None:
        if self._uow_factory is None:
            return
        with self._uow_factory() as uow:
            uow.explanations.save_explanation(explanation)
            for cf in explanation.counterfactuals:
                uow.explanations.save_counterfactual(
                    cf, claim_id=wf_ctx.claim_id, workflow_run_id=wf_ctx.workflow_run_id
                )
            uow.audit.append(
                AuditEvent(
                    event_id=uuid4(),
                    workflow_run_id=wf_ctx.workflow_run_id,
                    claim_id=wf_ctx.claim_id,
                    trace_id=str(wf_ctx.correlation_id),
                    event_type=AuditEventType.EXPLANATION_GENERATED,
                    actor_type=ActorType.AGENT,
                    actor_id="ExplanationEngine",
                    action="GENERATE_EXPLANATION",
                    summary=f"Decision explanation generated for recommendation {explanation.recommendation}",
                    attributes={
                        "explanation_id": str(explanation.explanation_id),
                        "recommendation": explanation.recommendation,
                        "confidence_score": str(explanation.confidence_score),
                        "counterfactuals_count": str(len(explanation.counterfactuals)),
                    },
                    result=AuditResult.SUCCESS,
                    correlation_id=wf_ctx.correlation_id,
                )
            )

    def run(
        self,
        claim: ClaimInput,
        *,
        workflow_run_id: UUID | None = None,
        correlation_id: UUID | None = None,
        fraud_assessment: Any | None = None,
        disaster_context: DisasterContext | None = None,
    ) -> WorkflowContext:
        """
        Run the complete claim adjudication workflow from intake to decision/terminal.
        """
        run_id = workflow_run_id or uuid4()
        corr_id = correlation_id or uuid4()
        self.active_run_id = run_id

        run_ctx = RunContext(
            claim_id=claim.claim_id,
            workflow_run_id=run_id,
            correlation_id=corr_id,
            actor=AgentType.SUPERVISOR,
            clock=self._clock,
            max_rework_cycles=self._max_rework_cycles,
        )

        snapshot = WorkflowSnapshot(
            workflow_run_id=run_id,
            claim_id=claim.claim_id,
            current_state=WorkflowState.RECEIVED,
        )

        wf_ctx = WorkflowContext(
            workflow_run_id=run_id,
            claim_id=claim.claim_id,
            correlation_id=corr_id,
            claim=claim,
            documents=list(claim.documents),
            current_snapshot=snapshot,
            fraud_assessment=fraud_assessment,
            disaster_context=disaster_context,
        )
        if disaster_context is not None:
            wf_ctx.workflow_metadata["disaster_id"] = str(disaster_context.disaster_id)
            wf_ctx.workflow_metadata["disaster_type"] = str(disaster_context.disaster_type)
            wf_ctx.workflow_metadata["disaster_name"] = str(disaster_context.disaster_name)

        self._emit(WorkflowHookEvent.WORKFLOW_STARTED, wf_ctx, "Workflow run started")
        if self._uow_factory is not None:
            with self._uow_factory() as uow:
                uow.runs.save(snapshot_to_run(snapshot))

        # Check pre-flight limits before intake transition
        if snapshot.step_count >= self._max_steps:
            init_event = TransitionEvent(
                claim_id=claim.claim_id,
                workflow_run_id=run_id,
                trigger=Trigger.STEPS_EXHAUSTED,
                actor=AgentType.SUPERVISOR,
                correlation_id=corr_id,
                reason=f"Maximum workflow steps reached at intake ({self._max_steps})",
            )
            snapshot = self._apply_and_persist(snapshot, init_event, run_ctx, wf_ctx)
            wf_ctx.current_snapshot = snapshot
            return wf_ctx

        if self._budget_engine is not None:
            term_reason = self._budget_engine.check_all()
            if term_reason is not None:
                dest = to_workflow_state(term_reason)
                trigger = (
                    Trigger.BUDGET_EXHAUSTED
                    if dest == WorkflowState.BUDGET_EXHAUSTED
                    else (
                        Trigger.STEPS_EXHAUSTED
                        if dest == WorkflowState.MAX_STEPS_EXCEEDED
                        else Trigger.WORKFLOW_TIMED_OUT
                    )
                )
                init_event = TransitionEvent(
                    claim_id=claim.claim_id,
                    workflow_run_id=run_id,
                    trigger=trigger,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=corr_id,
                    reason=f"Budget exhausted before intake: {term_reason.value}",
                )
                snapshot = self._apply_and_persist(snapshot, init_event, run_ctx, wf_ctx)
                wf_ctx.current_snapshot = snapshot
                return wf_ctx

            res = self._budget_engine.pre_step(ReserveKind.WORKFLOW_STEP)
            if not res.granted and res.reason is not None:
                dest = to_workflow_state(res.reason)
                trigger = (
                    Trigger.BUDGET_EXHAUSTED
                    if dest == WorkflowState.BUDGET_EXHAUSTED
                    else (
                        Trigger.STEPS_EXHAUSTED
                        if dest == WorkflowState.MAX_STEPS_EXCEEDED
                        else Trigger.WORKFLOW_TIMED_OUT
                    )
                )
                init_event = TransitionEvent(
                    claim_id=claim.claim_id,
                    workflow_run_id=run_id,
                    trigger=trigger,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=corr_id,
                    reason=f"Budget pre-step denied at intake: {res.reason.value}",
                )
                snapshot = self._apply_and_persist(snapshot, init_event, run_ctx, wf_ctx)
                wf_ctx.current_snapshot = snapshot
                return wf_ctx

        # Initial intake transition: RECEIVED -> EXTRACTION
        init_event = TransitionEvent(
            claim_id=claim.claim_id,
            workflow_run_id=run_id,
            trigger=Trigger.CLAIM_VALIDATED,
            actor=AgentType.SUPERVISOR,
            correlation_id=corr_id,
            reason="Claim validated at intake",
        )
        snapshot = self._apply_and_persist(snapshot, init_event, run_ctx, wf_ctx)
        self._emit(
            WorkflowHookEvent.STATE_TRANSITION,
            wf_ctx,
            f"RECEIVED -> {snapshot.current_state.value}",
        )

        # Main orchestration loop
        while not is_terminal(snapshot.current_state):
            # Check step limit
            if snapshot.step_count >= self._max_steps:
                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=run_id,
                    trigger=Trigger.STEPS_EXHAUSTED,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=corr_id,
                    reason=f"Maximum workflow steps exceeded ({self._max_steps})",
                )
                snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                self._emit(
                    WorkflowHookEvent.STEP_LIMIT_REACHED,
                    wf_ctx,
                    f"Step limit {self._max_steps} reached",
                )
                break

            if self._budget_engine is not None:
                term_reason = self._budget_engine.check_all()
                if term_reason is not None:
                    dest = to_workflow_state(term_reason)
                    trigger = (
                        Trigger.BUDGET_EXHAUSTED
                        if dest == WorkflowState.BUDGET_EXHAUSTED
                        else (
                            Trigger.STEPS_EXHAUSTED
                            if dest == WorkflowState.MAX_STEPS_EXCEEDED
                            else Trigger.WORKFLOW_TIMED_OUT
                        )
                    )
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=run_id,
                        trigger=trigger,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=corr_id,
                        reason=f"Budget exhaustion: {term_reason.value}",
                    )
                    snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                    self._emit(
                        WorkflowHookEvent.BUDGET_EXCEEDED,
                        wf_ctx,
                        f"Budget exceeded: {term_reason.value}",
                    )
                    break

                res = self._budget_engine.pre_step(ReserveKind.WORKFLOW_STEP)
                if not res.granted and res.reason is not None:
                    dest = to_workflow_state(res.reason)
                    trigger = (
                        Trigger.BUDGET_EXHAUSTED
                        if dest == WorkflowState.BUDGET_EXHAUSTED
                        else (
                            Trigger.STEPS_EXHAUSTED
                            if dest == WorkflowState.MAX_STEPS_EXCEEDED
                            else Trigger.WORKFLOW_TIMED_OUT
                        )
                    )
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=run_id,
                        trigger=trigger,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=corr_id,
                        reason=f"Budget pre-step denied: {res.reason.value}",
                    )
                    snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                    self._emit(
                        WorkflowHookEvent.BUDGET_EXCEEDED,
                        wf_ctx,
                        f"Budget pre-step denied: {res.reason.value}",
                    )
                    break

            decision = self._router.route(snapshot)

            if decision.action == RouteAction.TERMINATED:
                self._emit(
                    WorkflowHookEvent.WORKFLOW_TERMINATED,
                    wf_ctx,
                    f"Workflow terminated at state {snapshot.current_state.value}",
                )
                break

            if decision.action == RouteAction.WAIT_FOR_HUMAN:
                self._emit(
                    WorkflowHookEvent.APPROVAL_REQUESTED,
                    wf_ctx,
                    "Workflow paused at human approval gate",
                )
                break

            if decision.node == NodeName.EXTRACTOR:
                snapshot = self._step_extractor(wf_ctx, run_ctx, snapshot)
            elif decision.node == NodeName.INVESTIGATOR:
                snapshot = self._step_investigator(wf_ctx, run_ctx, snapshot)
            elif decision.node == NodeName.REVIEWER:
                snapshot = self._step_reviewer(wf_ctx, run_ctx, snapshot)
            else:
                break

        if is_terminal(snapshot.current_state):
            self._emit(
                WorkflowHookEvent.WORKFLOW_TERMINATED,
                wf_ctx,
                f"Workflow terminated at state {snapshot.current_state.value}",
            )

        wf_ctx.current_snapshot = snapshot
        return wf_ctx

    def resume(
        self,
        checkpoint_id: UUID,
        *,
        claim: ClaimInput | None = None,
    ) -> WorkflowContext:
        """
        Resume workflow execution from a stored checkpoint.

        Verifies checkpoint integrity and compatibility.
        If terminal state, preserves terminal immutability.
        Restores recorded outputs and continues from the checkpointed state.
        """
        if self._checkpoint_repo is None:
            raise ValueError("WorkflowRunner requires checkpoint_repo to resume")

        resume_res = resume_from_checkpoint(
            checkpoint_id,
            checkpoints=self._checkpoint_repo,
            max_rework_cycles=self._max_rework_cycles,
        )
        cp = resume_res.checkpoint
        snapshot = resume_res.snapshot
        run_ctx = resume_res.context
        self.active_run_id = cp.workflow_run_id

        # Build restored WorkflowContext
        wf_ctx = WorkflowContext(
            workflow_run_id=cp.workflow_run_id,
            claim_id=cp.claim_id,
            correlation_id=cp.correlation_id,
            claim=claim,
            current_snapshot=snapshot,
        )
        if claim is not None:
            wf_ctx.documents = list(claim.documents)

        # Restore agent recordings
        for rec in cp.recorded_agents:
            if rec.contract_type == "extraction_result":
                wf_ctx.set_extraction_result(ExtractionResult.model_validate_json(rec.output_json))
            elif rec.contract_type == "investigation_result":
                wf_ctx.set_investigation_result(
                    InvestigationResult.model_validate_json(rec.output_json)
                )
            elif rec.contract_type == "review_result":
                wf_ctx.set_review_result(ReviewResult.model_validate_json(rec.output_json))

        # Restore tool recordings
        for tool_rec in cp.recorded_tools:
            wf_ctx.record_tool_call(tool_rec)

        self._emit(
            WorkflowHookEvent.CHECKPOINT_LOADED, wf_ctx, f"Checkpoint {checkpoint_id} loaded"
        )
        self._emit(
            WorkflowHookEvent.CHECKPOINT_RESTORED,
            wf_ctx,
            f"Checkpoint {checkpoint_id} restored to {snapshot.current_state.value}",
        )

        # Terminal state immutability: do not continue
        if snapshot.current_state.is_terminal:
            return wf_ctx

        # Resume loop from current state
        while not is_terminal(snapshot.current_state):
            # Check step limit
            if snapshot.step_count >= self._max_steps:
                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=Trigger.STEPS_EXHAUSTED,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=f"Maximum workflow steps exceeded ({self._max_steps})",
                )
                snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                self._emit(
                    WorkflowHookEvent.STEP_LIMIT_REACHED,
                    wf_ctx,
                    f"Step limit {self._max_steps} reached",
                )
                break

            if self._budget_engine is not None:
                term_reason = self._budget_engine.check_all()
                if term_reason is not None:
                    dest = to_workflow_state(term_reason)
                    trigger = (
                        Trigger.BUDGET_EXHAUSTED
                        if dest == WorkflowState.BUDGET_EXHAUSTED
                        else (
                            Trigger.STEPS_EXHAUSTED
                            if dest == WorkflowState.MAX_STEPS_EXCEEDED
                            else Trigger.WORKFLOW_TIMED_OUT
                        )
                    )
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=wf_ctx.workflow_run_id,
                        trigger=trigger,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=wf_ctx.correlation_id,
                        reason=f"Budget exhaustion: {term_reason.value}",
                    )
                    snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                    self._emit(
                        WorkflowHookEvent.BUDGET_EXCEEDED,
                        wf_ctx,
                        f"Budget exceeded: {term_reason.value}",
                    )
                    break

                res = self._budget_engine.pre_step(ReserveKind.WORKFLOW_STEP)
                if not res.granted and res.reason is not None:
                    dest = to_workflow_state(res.reason)
                    trigger = (
                        Trigger.BUDGET_EXHAUSTED
                        if dest == WorkflowState.BUDGET_EXHAUSTED
                        else (
                            Trigger.STEPS_EXHAUSTED
                            if dest == WorkflowState.MAX_STEPS_EXCEEDED
                            else Trigger.WORKFLOW_TIMED_OUT
                        )
                    )
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=wf_ctx.workflow_run_id,
                        trigger=trigger,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=wf_ctx.correlation_id,
                        reason=f"Budget pre-step denied: {res.reason.value}",
                    )
                    snapshot = self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                    self._emit(
                        WorkflowHookEvent.BUDGET_EXCEEDED,
                        wf_ctx,
                        f"Budget pre-step denied: {res.reason.value}",
                    )
                    break

            decision = self._router.route(snapshot)

            if decision.action == RouteAction.TERMINATED:
                self._emit(
                    WorkflowHookEvent.WORKFLOW_TERMINATED,
                    wf_ctx,
                    f"Workflow terminated at state {snapshot.current_state.value}",
                )
                break

            if decision.action == RouteAction.WAIT_FOR_HUMAN:
                self._emit(
                    WorkflowHookEvent.APPROVAL_REQUESTED,
                    wf_ctx,
                    "Workflow paused at human approval gate",
                )
                break

            if decision.node == NodeName.EXTRACTOR:
                snapshot = self._step_extractor(wf_ctx, run_ctx, snapshot)
            elif decision.node == NodeName.INVESTIGATOR:
                snapshot = self._step_investigator(wf_ctx, run_ctx, snapshot)
            elif decision.node == NodeName.REVIEWER:
                snapshot = self._step_reviewer(wf_ctx, run_ctx, snapshot)
            else:
                break

        if is_terminal(snapshot.current_state):
            self._emit(
                WorkflowHookEvent.WORKFLOW_TERMINATED,
                wf_ctx,
                f"Workflow terminated at state {snapshot.current_state.value}",
            )

        wf_ctx.current_snapshot = snapshot
        return wf_ctx

    def apply_human_decision(
        self,
        wf_ctx: WorkflowContext,
        decision: ApprovalDecision,
    ) -> WorkflowContext:
        """
        Apply an authorized human approval or rejection to a parked workflow.

        Transitions HUMAN_APPROVAL -> APPROVED (if verdict == APPROVED)
        or HUMAN_APPROVAL -> REJECTED (if verdict == REJECTED).
        Rejects decisions attempted by agents, supervisor, or unauthorized roles.
        """
        if (
            wf_ctx.current_snapshot is None
            or wf_ctx.current_snapshot.current_state != WorkflowState.HUMAN_APPROVAL
        ):
            curr = (
                wf_ctx.current_snapshot.current_state
                if wf_ctx.current_snapshot is not None
                else "UNINITIALIZED"
            )
            raise ValueError(f"Workflow is not in HUMAN_APPROVAL state (current: {curr})")

        if decision.actor is not None:
            ApprovalAuthorizer.check_authorization(decision.actor)

        verdict = decision.verdict or decision.decision
        trigger = (
            Trigger.APPROVAL_GRANTED
            if verdict in (ApprovalVerdict.APPROVED, ApprovalVerdict.APPROVE_PARTIAL)
            else Trigger.APPROVAL_REJECTED
        )
        if decision.approved_amount is not None:
            wf_ctx.workflow_metadata["approved_amount"] = str(decision.approved_amount)
            wf_ctx.workflow_metadata["approval_verdict"] = verdict.value
        event = TransitionEvent(
            claim_id=wf_ctx.claim_id,
            workflow_run_id=wf_ctx.workflow_run_id,
            trigger=trigger,
            actor=AgentType.HUMAN,
            correlation_id=decision.correlation_id or wf_ctx.correlation_id,
            reason=decision.reason or f"Human decision: {verdict.value if verdict else 'DECIDED'}",
        )
        run_ctx = RunContext(
            workflow_run_id=wf_ctx.workflow_run_id,
            claim_id=wf_ctx.claim_id,
            max_rework_cycles=self._max_rework_cycles,
        )
        snapshot = self._apply_and_persist(wf_ctx.current_snapshot, event, run_ctx, wf_ctx)
        wf_ctx.current_snapshot = snapshot
        if is_terminal(snapshot.current_state):
            self._emit(
                WorkflowHookEvent.WORKFLOW_TERMINATED,
                wf_ctx,
                f"Workflow terminated at state {snapshot.current_state.value}",
            )
        return wf_ctx

    apply_approval = apply_human_decision

    def handle_approval_timeout(
        self,
        wf_ctx: WorkflowContext,
        reason: str = "Approval expired",
    ) -> WorkflowContext:
        """Handle approval deadline expiration (transitions HUMAN_APPROVAL -> ESCALATION)."""
        if (
            wf_ctx.current_snapshot is None
            or wf_ctx.current_snapshot.current_state != WorkflowState.HUMAN_APPROVAL
        ):
            curr = (
                wf_ctx.current_snapshot.current_state
                if wf_ctx.current_snapshot is not None
                else "UNINITIALIZED"
            )
            raise ValueError(f"Workflow is not in HUMAN_APPROVAL state (current: {curr})")
        event = TransitionEvent(
            claim_id=wf_ctx.claim_id,
            workflow_run_id=wf_ctx.workflow_run_id,
            trigger=Trigger.APPROVAL_TIMED_OUT,
            actor=AgentType.SUPERVISOR,
            correlation_id=wf_ctx.correlation_id,
            reason=reason,
        )
        run_ctx = RunContext(
            workflow_run_id=wf_ctx.workflow_run_id,
            claim_id=wf_ctx.claim_id,
            max_rework_cycles=self._max_rework_cycles,
        )
        snapshot = self._apply_and_persist(wf_ctx.current_snapshot, event, run_ctx, wf_ctx)
        wf_ctx.current_snapshot = snapshot
        if is_terminal(snapshot.current_state):
            self._emit(
                WorkflowHookEvent.WORKFLOW_TERMINATED,
                wf_ctx,
                f"Workflow terminated at state {snapshot.current_state.value}",
            )
        return wf_ctx

    def _step_extractor(
        self,
        wf_ctx: WorkflowContext,
        run_ctx: RunContext,
        snapshot: WorkflowSnapshot,
    ) -> WorkflowSnapshot:
        if self._budget_engine is not None:
            res = self._budget_engine.pre_step(ReserveKind.AGENT_STEP)
            if not res.granted and res.reason is not None:
                dest = to_workflow_state(res.reason)
                trigger = (
                    Trigger.BUDGET_EXHAUSTED
                    if dest == WorkflowState.BUDGET_EXHAUSTED
                    else (
                        Trigger.STEPS_EXHAUSTED
                        if dest == WorkflowState.MAX_STEPS_EXCEEDED
                        else Trigger.WORKFLOW_TIMED_OUT
                    )
                )
                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=trigger,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=f"Budget agent step denied: {res.reason.value}",
                )
                return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

        if wf_ctx.claim is None:
            raise RuntimeError("Claim input is required for workflow execution")
        if isinstance(wf_ctx.claim, ClaimInput):
            claim_input = wf_ctx.claim
        elif wf_ctx.extraction_result is not None:
            claim_input = ClaimInput(
                claim_id=wf_ctx.claim_id,
                policy_id=wf_ctx.extraction_result.policy_id,
                claimant_name=wf_ctx.extraction_result.claimant_name,
                incident_date=wf_ctx.extraction_result.incident_date,
                claim_amount=wf_ctx.extraction_result.claim_amount,
                description=wf_ctx.extraction_result.incident_description,
                documents=[str(d) for d in wf_ctx.documents],
            )
        else:
            raise ValueError("ClaimInput required for extraction step")

        req = ExtractionRequest(workflow_id=wf_ctx.workflow_run_id, claim_input=claim_input)
        envelope = ContractEnvelope.wrap(
            "extraction_request",
            req,
            claim_id=wf_ctx.claim_id,
            workflow_run_id=wf_ctx.workflow_run_id,
        )
        unwrapped = envelope.unwrap(ExtractionRequest)

        agent_ctx = AgentContext(
            workflow_run_id=wf_ctx.workflow_run_id,
            claim_id=wf_ctx.claim_id,
            correlation_id=wf_ctx.correlation_id,
            agent=AgentType.EXTRACTOR,
            max_attempts=self._max_agent_retries,
        )

        self._emit(WorkflowHookEvent.NODE_STARTED, wf_ctx, "Extractor agent started")
        try:
            result, record = self._extractor.run(unwrapped, agent_ctx)
            result_envelope = ContractEnvelope.wrap(
                "extraction_result",
                result,
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
            )
            validated_result = result_envelope.unwrap(ExtractionResult)
            wf_ctx.set_extraction_result(validated_result)
            wf_ctx.record_execution(record)
            self._persist_agent_execution(record, "extraction", wf_ctx)
            if (
                self._budget_engine is not None
                and record is not None
                and (
                    getattr(record, "input_tokens", 0) > 0
                    or getattr(record, "output_tokens", 0) > 0
                )
            ):
                provider = getattr(record, "provider_name", "deterministic") or "deterministic"
                model = getattr(record, "model_name", "test") or "test"
                with suppress(Exception):
                    self._budget_engine.record_model_call(
                        ModelUsage(
                            provider=provider,
                            model=model,
                            input_tokens=record.input_tokens,
                            output_tokens=record.output_tokens,
                        )
                    )
            self._emit(WorkflowHookEvent.NODE_COMPLETED, wf_ctx, "Extractor agent completed")

            event = TransitionEvent(
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
                trigger=Trigger.EXTRACTION_SUCCEEDED,
                actor=AgentType.SUPERVISOR,
                correlation_id=wf_ctx.correlation_id,
                reason="Extraction succeeded",
            )
            return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
        except AgentFailedError as exc:
            if exc.record:
                wf_ctx.record_execution(exc.record)
                self._persist_agent_execution(exc.record, "extraction", wf_ctx)
            self._emit(WorkflowHookEvent.NODE_FAILED, wf_ctx, f"Extractor failed: {exc}")
            event = TransitionEvent(
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
                trigger=Trigger.EXTRACTION_FAILED,
                actor=AgentType.SUPERVISOR,
                correlation_id=wf_ctx.correlation_id,
                reason=f"Extraction failed: {exc}",
            )
            return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

    def _step_investigator(
        self,
        wf_ctx: WorkflowContext,
        run_ctx: RunContext,
        snapshot: WorkflowSnapshot,
    ) -> WorkflowSnapshot:
        if self._budget_engine is not None:
            res = self._budget_engine.pre_step(ReserveKind.AGENT_STEP)
            if not res.granted and res.reason is not None:
                dest = to_workflow_state(res.reason)
                trigger = (
                    Trigger.BUDGET_EXHAUSTED
                    if dest == WorkflowState.BUDGET_EXHAUSTED
                    else (
                        Trigger.STEPS_EXHAUSTED
                        if dest == WorkflowState.MAX_STEPS_EXCEEDED
                        else Trigger.WORKFLOW_TIMED_OUT
                    )
                )
                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=trigger,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=f"Budget agent step denied: {res.reason.value}",
                )
                return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

        if wf_ctx.extraction_result is None:
            raise ValueError("ExtractionResult required before investigation")

        rework_feedback = None
        if wf_ctx.review_result and wf_ctx.review_result.decision == "REWORK":
            rework_feedback = wf_ctx.review_result.rework_feedback

        f_assessment_dict = None
        if wf_ctx.fraud_assessment is not None:
            if hasattr(wf_ctx.fraud_assessment, "model_dump"):
                f_assessment_dict = wf_ctx.fraud_assessment.model_dump(mode="json")
            elif isinstance(wf_ctx.fraud_assessment, dict):
                f_assessment_dict = wf_ctx.fraud_assessment

        d_context_dict = None
        if wf_ctx.disaster_context is not None:
            if hasattr(wf_ctx.disaster_context, "model_dump"):
                d_context_dict = wf_ctx.disaster_context.model_dump(mode="json")
            elif isinstance(wf_ctx.disaster_context, dict):
                d_context_dict = wf_ctx.disaster_context

        req = InvestigationRequest(
            workflow_id=wf_ctx.workflow_run_id,
            extraction_result=wf_ctx.extraction_result,
            rework_feedback=rework_feedback,
            fraud_assessment=f_assessment_dict,
            disaster_context=d_context_dict,
        )
        envelope = ContractEnvelope.wrap(
            "investigation_request",
            req,
            claim_id=wf_ctx.claim_id,
            workflow_run_id=wf_ctx.workflow_run_id,
        )
        unwrapped = envelope.unwrap(InvestigationRequest)

        agent_ctx = AgentContext(
            workflow_run_id=wf_ctx.workflow_run_id,
            claim_id=wf_ctx.claim_id,
            correlation_id=wf_ctx.correlation_id,
            agent=AgentType.INVESTIGATOR,
            max_attempts=self._max_agent_retries,
        )

        self._emit(WorkflowHookEvent.NODE_STARTED, wf_ctx, "Investigator agent started")
        try:
            if self._tool_registry is not None:
                registry = self._tool_registry
                # Tool inputs are bound to the trusted submitted claim, never to
                # model-extracted values that untrusted documents can influence.
                lookups: list[tuple[str, dict[str, object]]] = [
                    ("evidence_lookup", {"claim_ref": str(wf_ctx.claim_id)}),
                    ("fraud_signal_lookup", {"claim_ref": str(wf_ctx.claim_id)}),
                ]
                if wf_ctx.claim is not None:
                    trusted_policy, trusted_customer = _trusted_claim_keys(wf_ctx.claim)
                    lookups[0:0] = [("policy_lookup", {"policy_number": trusted_policy})]
                    lookups.append(
                        (
                            "claim_history_lookup",
                            {"customer_id": trusted_customer},
                        )
                    )
                    lookups.append(
                        (
                            "repair_cost_lookup",
                            {
                                "estimate_ref": f"EST-{trusted_policy}",
                                "claim_ref": str(wf_ctx.claim_id),
                            },
                        )
                    )
                if self._parallel_tools:

                    def _do_lookup(item: tuple[str, dict[str, object]]) -> None:
                        t_name, t_input = item
                        if self._budget_engine is not None:
                            tool_res = self._budget_engine.pre_step(ReserveKind.TOOL_CALL)
                            if not tool_res.granted:
                                return
                        with suppress(Exception):
                            self._investigator.lookup(
                                t_name,
                                t_input,
                                agent_ctx=agent_ctx,
                                registry=registry,
                            )

                    with concurrent.futures.ThreadPoolExecutor(
                        max_workers=min(5, len(lookups))
                    ) as executor:
                        list(executor.map(_do_lookup, lookups))
                else:
                    for tool_name, tool_input in lookups:
                        if self._budget_engine is not None:
                            tool_res = self._budget_engine.pre_step(ReserveKind.TOOL_CALL)
                            if not tool_res.granted:
                                break
                        with suppress(Exception):
                            self._investigator.lookup(
                                tool_name,
                                tool_input,
                                agent_ctx=agent_ctx,
                                registry=registry,
                            )
                self._persist_tool_calls(wf_ctx)

            result, record = self._investigator.run(unwrapped, agent_ctx)
            if f_assessment_dict is not None and wf_ctx.fraud_assessment is not None:
                fa_obj = wf_ctx.fraud_assessment
                result.fraud_assessment = f_assessment_dict
                if getattr(fa_obj, "requires_human_scrutiny", False) or str(
                    getattr(fa_obj, "risk_category", "")
                ).upper() in ("HIGH", "CRITICAL"):
                    signals = list(result.fraud_signals.get("signals", []))
                    inds = getattr(fa_obj, "indicators", None)
                    if inds:
                        for ind in inds:
                            desc = getattr(ind, "description", None)
                            if desc and desc not in signals:
                                signals.append(desc)
                    matches = getattr(fa_obj, "external_matches", None)
                    if matches:
                        for m in matches:
                            reason = getattr(m, "match_reason", None)
                            if reason and reason not in signals:
                                signals.append(reason)
                    result.fraud_signals = {
                        "risk_score": getattr(fa_obj, "risk_score", 0.8),
                        "risk_category": str(getattr(fa_obj, "risk_category", "HIGH")),
                        "signals": signals,
                        "flagged": True,
                    }

            result_envelope = ContractEnvelope.wrap(
                "investigation_result",
                result,
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
            )
            validated_result = result_envelope.unwrap(InvestigationResult)
            wf_ctx.set_investigation_result(validated_result)
            wf_ctx.record_execution(record)
            self._persist_agent_execution(record, "investigation", wf_ctx)
            if (
                self._budget_engine is not None
                and record is not None
                and (
                    getattr(record, "input_tokens", 0) > 0
                    or getattr(record, "output_tokens", 0) > 0
                )
            ):
                provider = getattr(record, "provider_name", "deterministic") or "deterministic"
                model = getattr(record, "model_name", "test") or "test"
                with suppress(Exception):
                    self._budget_engine.record_model_call(
                        ModelUsage(
                            provider=provider,
                            model=model,
                            input_tokens=record.input_tokens,
                            output_tokens=record.output_tokens,
                        )
                    )
            self._emit(WorkflowHookEvent.NODE_COMPLETED, wf_ctx, "Investigator agent completed")

            event = TransitionEvent(
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
                trigger=Trigger.INVESTIGATION_SUCCEEDED,
                actor=AgentType.SUPERVISOR,
                correlation_id=wf_ctx.correlation_id,
                reason="Investigation succeeded",
            )
            return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
        except AgentFailedError as exc:
            if exc.record:
                wf_ctx.record_execution(exc.record)
                self._persist_agent_execution(exc.record, "investigation", wf_ctx)
            self._emit(WorkflowHookEvent.NODE_FAILED, wf_ctx, f"Investigator failed: {exc}")
            event = TransitionEvent(
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
                trigger=Trigger.INVESTIGATION_FAILED,
                actor=AgentType.SUPERVISOR,
                correlation_id=wf_ctx.correlation_id,
                reason=f"Investigation failed: {exc}",
            )
            return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

    def _reserve_advisory_steps(self) -> bool:
        """Reserve budget for both advisors; False when the run cannot afford them."""
        if self._budget_engine is None:
            return True
        for _ in range(2):
            res = self._budget_engine.pre_step(ReserveKind.AGENT_STEP)
            if not res.granted:
                return False
        return True

    def _run_advisory_panel(
        self,
        wf_ctx: WorkflowContext,
        snapshot: WorkflowSnapshot,
        fraud_assessment: dict[str, object] | None,
    ) -> AdvisoryOutcome | None:
        """Run the fraud/compliance advisors before the reviewer.

        Advisor failure is recorded and ignored: losing advice must never
        strand a claim the reviewer could still assess. Their typed findings
        ride on the ReviewRequest, where hard conflicts (compliance BLOCK,
        CRITICAL fraud) forbid an APPROVE.
        """
        if (
            self._advisory_panel is None
            or wf_ctx.extraction_result is None
            or wf_ctx.investigation_result is None
        ):
            return None
        if not self._reserve_advisory_steps():
            self._emit(
                WorkflowHookEvent.NODE_COMPLETED,
                wf_ctx,
                "Advisory panel skipped: agent-step budget exhausted",
            )
            return None
        try:
            outcome = self._advisory_panel.review(
                workflow_id=wf_ctx.workflow_run_id,
                claim_id=wf_ctx.claim_id,
                correlation_id=wf_ctx.correlation_id,
                extraction_result=wf_ctx.extraction_result,
                investigation_result=wf_ctx.investigation_result,
                fraud_assessment=fraud_assessment,
                rework_count=snapshot.rework_count,
                max_attempts=self._max_agent_retries,
            )
        except Exception as exc:  # advisory layer must never break the review
            self._emit(WorkflowHookEvent.NODE_FAILED, wf_ctx, f"Advisory panel failed: {exc}")
            return None

        for record in outcome.records:
            wf_ctx.record_execution(record)
            self._persist_agent_execution(record, "advisory", wf_ctx)
            if self._budget_engine is not None and (
                record.input_tokens > 0 or record.output_tokens > 0
            ):
                with suppress(Exception):
                    self._budget_engine.record_model_call(
                        ModelUsage(
                            provider=record.provider_name or "deterministic",
                            model=record.model_name or "test",
                            input_tokens=record.input_tokens,
                            output_tokens=record.output_tokens,
                        )
                    )
        self._emit(
            WorkflowHookEvent.NODE_COMPLETED,
            wf_ctx,
            f"Advisory panel: {outcome.summary()}",
        )
        return outcome

    def _step_reviewer(
        self,
        wf_ctx: WorkflowContext,
        run_ctx: RunContext,
        snapshot: WorkflowSnapshot,
    ) -> WorkflowSnapshot:
        if self._budget_engine is not None:
            res = self._budget_engine.pre_step(ReserveKind.AGENT_STEP)
            if not res.granted and res.reason is not None:
                dest = to_workflow_state(res.reason)
                trigger = (
                    Trigger.BUDGET_EXHAUSTED
                    if dest == WorkflowState.BUDGET_EXHAUSTED
                    else (
                        Trigger.STEPS_EXHAUSTED
                        if dest == WorkflowState.MAX_STEPS_EXCEEDED
                        else Trigger.WORKFLOW_TIMED_OUT
                    )
                )
                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=trigger,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=f"Budget agent step denied: {res.reason.value}",
                )
                return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

        if wf_ctx.extraction_result is None or wf_ctx.investigation_result is None:
            raise ValueError("ExtractionResult and InvestigationResult required before review")

        f_assessment_dict = None
        if wf_ctx.fraud_assessment is not None:
            if hasattr(wf_ctx.fraud_assessment, "model_dump"):
                f_assessment_dict = wf_ctx.fraud_assessment.model_dump(mode="json")
            elif isinstance(wf_ctx.fraud_assessment, dict):
                f_assessment_dict = wf_ctx.fraud_assessment

        advisory: AdvisoryOutcome | None = self._run_advisory_panel(
            wf_ctx, snapshot, f_assessment_dict
        )

        req = ReviewRequest(
            workflow_id=wf_ctx.workflow_run_id,
            extraction_result=wf_ctx.extraction_result,
            investigation_result=wf_ctx.investigation_result,
            rework_count=snapshot.rework_count,
            fraud_assessment=f_assessment_dict,
            fraud_advisory=advisory.fraud_payload() if advisory is not None else None,
            compliance_advisory=(advisory.compliance_payload() if advisory is not None else None),
        )
        envelope = ContractEnvelope.wrap(
            "review_request",
            req,
            claim_id=wf_ctx.claim_id,
            workflow_run_id=wf_ctx.workflow_run_id,
        )
        unwrapped = envelope.unwrap(ReviewRequest)

        agent_ctx = AgentContext(
            workflow_run_id=wf_ctx.workflow_run_id,
            claim_id=wf_ctx.claim_id,
            correlation_id=wf_ctx.correlation_id,
            agent=AgentType.REVIEWER,
            max_attempts=self._max_agent_retries,
        )

        self._emit(WorkflowHookEvent.NODE_STARTED, wf_ctx, "Reviewer agent started")
        try:
            result, record = self._reviewer.run(unwrapped, agent_ctx)
            result_envelope = ContractEnvelope.wrap(
                "review_result",
                result,
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
            )
            validated_result = result_envelope.unwrap(ReviewResult)

            if wf_ctx.fraud_assessment is not None and (
                getattr(wf_ctx.fraud_assessment, "requires_human_scrutiny", False)
                or str(getattr(wf_ctx.fraud_assessment, "risk_category", "")).upper()
                in ("HIGH", "CRITICAL")
            ):
                validated_result.fraud_signals_detected = True
                risk_cat_str = str(
                    getattr(wf_ctx.fraud_assessment, "risk_category", "HIGH")
                ).upper()
                if risk_cat_str in ("HIGH", "CRITICAL"):
                    validated_result.fraud_risk_level = risk_cat_str  # type: ignore[assignment]

            wf_ctx.set_review_result(validated_result)
            try:
                explanation = ExplanationEngine.generate_explanation(wf_ctx)
                validated_result.explanation_brief = explanation
                self._persist_decision_explanation(explanation, wf_ctx)
            except Exception as exp_err:
                logger.warning("Failed to generate or persist decision explanation: %s", exp_err)

            wf_ctx.record_execution(record)
            self._persist_agent_execution(record, "review", wf_ctx)
            if (
                self._budget_engine is not None
                and record is not None
                and (
                    getattr(record, "input_tokens", 0) > 0
                    or getattr(record, "output_tokens", 0) > 0
                )
            ):
                provider = getattr(record, "provider_name", "deterministic") or "deterministic"
                model = getattr(record, "model_name", "test") or "test"
                with suppress(Exception):
                    self._budget_engine.record_model_call(
                        ModelUsage(
                            provider=provider,
                            model=model,
                            input_tokens=record.input_tokens,
                            output_tokens=record.output_tokens,
                        )
                    )
            self._emit(WorkflowHookEvent.NODE_COMPLETED, wf_ctx, "Reviewer agent completed")

            has_fraud_signals = bool(
                validated_result.fraud_signals_detected
                or validated_result.fraud_risk_level in ("HIGH", "CRITICAL")
                or (
                    wf_ctx.fraud_assessment is not None
                    and (
                        getattr(wf_ctx.fraud_assessment, "requires_human_scrutiny", False)
                        or str(getattr(wf_ctx.fraud_assessment, "risk_category", "")).upper()
                        in ("HIGH", "CRITICAL")
                    )
                )
                or (
                    wf_ctx.investigation_result is not None
                    and (
                        bool(wf_ctx.investigation_result.fraud_signals.get("flagged", False))
                        or str(
                            wf_ctx.investigation_result.fraud_signals.get("risk_category", "")
                        ).upper()
                        in ("HIGH", "CRITICAL")
                        or str(
                            wf_ctx.investigation_result.fraud_signals.get("risk_level", "")
                        ).upper()
                        in ("HIGH", "CRITICAL")
                    )
                )
            )

            if validated_result.decision in ("APPROVE", "APPROVE_PARTIAL"):
                # Check Auto-Approval / Low-Risk Policy for Expedited Human Review (Phase 11 Optimization)
                if (
                    not has_fraud_signals
                    and self._auto_approval_policy is not None
                    and self._auto_approval_policy.enabled
                ):
                    auto_decision = evaluate_auto_approval(
                        self._auto_approval_policy,
                        wf_ctx.claim,
                        wf_ctx.extraction_result,
                        wf_ctx.investigation_result,
                        validated_result,
                        rework_count=snapshot.rework_count,
                    )
                    wf_ctx.workflow_metadata["low_risk_assessment"] = json.dumps(
                        {
                            "eligible": auto_decision.eligible,
                            "reasons": list(auto_decision.reasons),
                            "evaluated_at": auto_decision.evaluated_at.isoformat(),
                        }
                    )
                    if auto_decision.eligible:
                        wf_ctx.workflow_metadata["fast_track_eligible"] = "true"
                        wf_ctx.workflow_metadata["approval_recommendation"] = (
                            f"Expedited review recommended: {'; '.join(auto_decision.reasons)}"
                        )

                event = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=Trigger.REVIEW_APPROVED,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=validated_result.reasoning,
                )
                return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
            elif validated_result.decision == "REWORK":
                if self._budget_engine is not None:
                    rework_res = self._budget_engine.pre_step(ReserveKind.REWORK_CYCLE)
                    if not rework_res.granted:
                        event = TransitionEvent(
                            claim_id=wf_ctx.claim_id,
                            workflow_run_id=wf_ctx.workflow_run_id,
                            trigger=Trigger.REWORK_EXHAUSTED,
                            actor=AgentType.SUPERVISOR,
                            correlation_id=wf_ctx.correlation_id,
                            reason="Reviewer rework budget exhausted",
                        )
                        return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

                if snapshot.rework_count >= run_ctx.max_rework_cycles:
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=wf_ctx.workflow_run_id,
                        trigger=Trigger.REWORK_EXHAUSTED,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=wf_ctx.correlation_id,
                        reason="Reviewer rework cycles exhausted",
                    )
                    return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

                # Transition to REWORK_LOOP then to INVESTIGATION
                event_rework = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=Trigger.REWORK_REQUESTED,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason=validated_result.rework_feedback or "Review requested rework",
                )
                snap_rework = self._apply_and_persist(snapshot, event_rework, run_ctx, wf_ctx)
                self._emit(
                    WorkflowHookEvent.REWORK_REQUESTED,
                    wf_ctx,
                    validated_result.rework_feedback or "Rework requested",
                )

                event_dispatch = TransitionEvent(
                    claim_id=wf_ctx.claim_id,
                    workflow_run_id=wf_ctx.workflow_run_id,
                    trigger=Trigger.REWORK_DISPATCHED,
                    actor=AgentType.SUPERVISOR,
                    correlation_id=wf_ctx.correlation_id,
                    reason="Rework dispatched to investigation",
                )
                return self._apply_and_persist(snap_rework, event_dispatch, run_ctx, wf_ctx)
            elif validated_result.decision == "REJECT":
                if has_fraud_signals:
                    # Fraud signals must route to HUMAN_APPROVAL, never automatically reject
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=wf_ctx.workflow_run_id,
                        trigger=Trigger.REVIEW_APPROVED,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=wf_ctx.correlation_id,
                        reason=f"Review recommended rejection due to fraud signals ({validated_result.reasoning}); routed to human review",
                    )
                    return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
                else:
                    event = TransitionEvent(
                        claim_id=wf_ctx.claim_id,
                        workflow_run_id=wf_ctx.workflow_run_id,
                        trigger=Trigger.REVIEW_REJECTED,
                        actor=AgentType.SUPERVISOR,
                        correlation_id=wf_ctx.correlation_id,
                        reason="Review recommended rejection",
                    )
                    return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)
            else:
                raise ValueError(f"Unknown reviewer decision {validated_result.decision}")
        except AgentFailedError as exc:
            if exc.record:
                wf_ctx.record_execution(exc.record)
                self._persist_agent_execution(exc.record, "review", wf_ctx)
            self._emit(WorkflowHookEvent.NODE_FAILED, wf_ctx, f"Reviewer failed: {exc}")
            event = TransitionEvent(
                claim_id=wf_ctx.claim_id,
                workflow_run_id=wf_ctx.workflow_run_id,
                trigger=Trigger.NODE_FAILED,
                actor=AgentType.SUPERVISOR,
                correlation_id=wf_ctx.correlation_id,
                reason=f"Reviewer failed: {exc}",
            )
            return self._apply_and_persist(snapshot, event, run_ctx, wf_ctx)

    def _emit(self, event: WorkflowHookEvent, wf_ctx: WorkflowContext, detail: str) -> None:
        self._sink.emit(
            HookPayload(
                event=event,
                workflow_run_id=wf_ctx.workflow_run_id,
                claim_id=wf_ctx.claim_id,
                correlation_id=wf_ctx.correlation_id,
                detail=detail,
            )
        )
