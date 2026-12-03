# CASEFILE Agents

**Agent Specifications and Responsibilities**

This document provides detailed specifications for the four AI agents in the CASEFILE system.

## Implementation Status (Phases 4–12)

Implemented in `src/casefile/agents/` per this spec: `SupervisorAgent`
(entry + budget pre-flight + deterministic routing via the Phase 3 router),
`ExtractorAgent` / `InvestigatorAgent` / `ReviewerAgent` (structured-output
pipeline: provider JSON → Pydantic validation → domain consistency checks),
`LLMProvider` protocol with `DeterministicProvider` for tests and an
optional key-gated `LangChainProviderAdapter`, versioned prompts
(`prompts.py`, untrusted content quarantined), per-agent `allowed_tools`
matching the authorization matrix below, bounded retries, typed
`AgentExecutionRecord` on every run, and Phase 3 lifecycle hooks. No real
provider calls in tests: the suite runs entirely on `DeterministicProvider`,
and the hosted adapter is only constructed when a provider key is configured.

The agent layer is one layer of the platform as it stands today:

| Subsystem | Location |
|-----------|----------|
| Typed tool registry — six read-only tools, authorization + cache + rate limits | `src/casefile/tools/` |
| State machine, runner, lifecycle hooks, explainability | `src/casefile/workflow/` |
| Batch and disaster/catastrophe orchestration | `src/casefile/workflow/batch.py` |
| SQLAlchemy models, `UnitOfWork` repositories, engine setup | `src/casefile/models/`, `src/casefile/storage/` |
| Checkpoints and replay | `src/casefile/checkpoint/` |
| Multi-dimensional budgets and enforcement | `src/casefile/budget/` |
| Human approval gate and counter-offers | `src/casefile/approval/` |
| Fraud signals and assessments | `src/casefile/fraud/` |
| Multilingual claim handling | `src/casefile/translation/` |
| Tracing, metrics, structured logging | `src/casefile/observability/` |
| FastAPI service and CLI | `src/casefile/api/`, `src/casefile/cli.py` |
| Evaluation harness and scenario replays | `src/casefile/evaluation/` |

Per-phase completion reports live in `docs/` (`phase-4-completion.md` through
`phase-12.6-completion.md`); the tool matrix is specified in
`docs/tools.md` and implemented in `src/casefile/tools/__init__.py`
(`create_default_registry`).

---

## Agent Architecture

CASEFILE implements a **supervisor-worker** multi-agent architecture:

```
                    ┌──────────────┐
                    │  Supervisor  │
                    │ (Coordinator)│
                    └──────┬───────┘
                           │
        ┌──────────────────┼──────────────────┐
        │                  │                  │
        ▼                  ▼                  ▼
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│  Extractor   │  │ Investigator │  │   Reviewer   │
│ (Specialist) │  │ (Specialist) │  │ (Specialist) │
└──────────────┘  └──────────────┘  └──────────────┘
```

- **Supervisor**: Orchestrates workflow, enforces budgets, no domain logic
- **Specialists**: Domain-specific agents (Extractor, Investigator, Reviewer)

---

## 1. Supervisor Agent

### Responsibility

The Supervisor is the **orchestration agent** responsible for:
- Workflow entry point (receives ClaimInput)
- Routing to specialist agents (Extractor, Investigator, Reviewer)
- State transition logic (manages WorkflowState transitions)
- Budget enforcement (pre-flight checks before agent invocations)
- Termination handling (transitions to terminal states)

**The Supervisor does NOT perform domain logic** (extraction, investigation, review).

### Contract

**Input**: `ClaimInput`

```python
class ClaimInput(BaseModel):
    claim_id: str
    policy_id: str
    claimant_name: str
    incident_date: str
    claim_amount: Decimal
    description: str
    documents: list[str]
```

**Output**: `WorkflowResult`

```python
class WorkflowResult(BaseModel):
    workflow_id: UUID
    terminal_state: WorkflowState
    terminal_reason: str
    budget_state: BudgetState
    duration_seconds: int
```

### Behavior

1. **Entry**: Receive ClaimInput
2. **Initialize**: Create workflow_id, initialize BudgetState
3. **Route to Extractor**: Transition RECEIVED → EXTRACTION, invoke Extractor
4. **Route to Investigator**: Transition EXTRACTION → INVESTIGATION, invoke Investigator
5. **Route to Reviewer**: Transition INVESTIGATION → REVIEW, invoke Reviewer
6. **Handle Reviewer Decision**:
   - APPROVE → Transition to HUMAN_APPROVAL
   - REJECT → Transition to REJECTED terminal state
   - REWORK → Transition to REWORK_LOOP, route back to Investigator
7. **Budget Enforcement**:
   - Pre-flight check before every agent invocation
   - If budget exceeded, transition to appropriate terminal state
8. **Termination**: Ensure workflow reaches terminal state

### Tools

**None** - Supervisor does not call tools directly.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Coordination requires minimal creativity, Claude is cost-effective

### Budget Allocation

- **Input tokens**: ~500 per invocation (workflow state + routing logic)
- **Output tokens**: ~100 per invocation (next state decision)
- **Cost**: ~$0.002 per invocation (unmeasured estimate)

---

## 2. Extractor Agent

### Responsibility

The Extractor **parses claim documents and extracts structured data**:
- Extract claimant information (name, contact, policy ID)
- Extract incident details (date, location, description)
- Extract claim amount and requested coverage
- Validate completeness (all required fields present)
- Output structured ExtractionResult

**The Extractor does NOT investigate or make decisions** (that's Investigator and Reviewer).

### Contract

**Input**: `ExtractionRequest`

```python
class ExtractionRequest(BaseModel):
    workflow_id: UUID
    claim_input: ClaimInput
```

**Output**: `ExtractionResult`

```python
class ExtractionResult(BaseModel):
    workflow_id: UUID

    # Extracted data
    claimant_name: str
    policy_id: str
    incident_date: str
    incident_location: str
    incident_description: str
    claim_amount: Decimal
    requested_coverage_type: str

    # Metadata
    documents_processed: list[str]
    extraction_confidence: float  # 0.0 to 1.0
    missing_fields: list[str]
    is_complete: bool
```

### Behavior

1. **Receive**: ExtractionRequest with ClaimInput
2. **Parse**: Parse claim documents (PDFs, forms)
3. **Extract**: Extract structured fields using LLM
4. **Validate**: Check for missing required fields
5. **Confidence**: Assess extraction confidence
6. **Output**: Structured ExtractionResult (Pydantic model)

### Prompt Template

```
You are an insurance claim extraction specialist. Extract structured data from the claim documents.

Claim Documents:
{documents}

Extract the following fields:
- Claimant name
- Policy ID
- Incident date
- Incident location
- Incident description
- Claim amount
- Requested coverage type

Output format: JSON matching ExtractionResult schema
Confidence: Estimate confidence (0.0 to 1.0) based on document clarity
Missing fields: List any required fields not found in documents
```

### Tools

**`document_retrieval` only** - Extractor fetches claim documents through the
typed tool registry (Phase 5). All information comes from claim documents.

> **Phase 5 update**: Extractor uses `document_retrieval` via `ToolRegistry`
> (`ExtractorAgent.fetch_documents`); see `docs/tools.md`.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Extraction requires structured output, Claude excels at tool use / structured output

### Budget Allocation

- **Input tokens**: ~2,000 per claim (claim documents + prompt)
- **Output tokens**: ~300 per claim (structured extraction)
- **Cost**: ~$0.010 per claim (unmeasured estimate)

---

## 3. Investigator Agent

### Responsibility

The Investigator **gathers evidence using external tools**:
- Look up policy details (coverage, exclusions, conditions)
- Retrieve claim history (prior claims, patterns)
- Validate repair costs (market rates, reasonableness)
- Check fraud signals (fraud database, anomaly detection)
- Retrieve supporting documents (police reports, estimates)
- Synthesize findings into InvestigationResult

**The Investigator does NOT make decisions** (that's Reviewer). It only gathers evidence.

### Contract

**Input**: `InvestigationRequest`

```python
class InvestigationRequest(BaseModel):
    workflow_id: UUID
    extraction_result: ExtractionResult
    rework_feedback: str | None = None  # If Reviewer triggered rework
```

**Output**: `InvestigationResult`

```python
class InvestigationResult(BaseModel):
    workflow_id: UUID

    # Investigation findings
    policy_details: dict[str, Any]
    claim_history: dict[str, Any]
    repair_cost_validation: dict[str, Any]
    fraud_signals: dict[str, Any]
    supporting_documents: list[str]

    # Synthesis
    findings_summary: str
    evidence_strength: float  # 0.0 to 1.0
    tool_calls_made: list[str]

    # Metadata
    investigation_duration_seconds: int
    tools_succeeded: int
    tools_failed: int
```

### Behavior

1. **Receive**: InvestigationRequest (includes ExtractionResult)
2. **Plan**: Determine which tools to call based on claim type
3. **Execute Tools**: Call tools iteratively
   - `policy_lookup`: Retrieve policy details
   - `claim_history_lookup`: Check prior claims
   - `repair_cost_lookup`: Validate claimed costs
   - `fraud_signal_lookup`: Check fraud indicators
   - `document_retrieval`: Retrieve supporting docs
4. **Synthesize**: Aggregate evidence, summarize findings
5. **Output**: Structured InvestigationResult (Pydantic model)

### Prompt Template

```
You are an insurance claim investigator. Gather evidence to support claim adjudication.

Claim Details:
{extraction_result}

Available Tools:
- policy_lookup: Retrieve policy details (coverage, exclusions, conditions)
- claim_history_lookup: Check claimant's prior claims
- repair_cost_lookup: Validate repair cost estimates against market rates
- fraud_signal_lookup: Check for fraud indicators
- document_retrieval: Retrieve supporting documents
- evidence_lookup: Retrieve normalized evidence

{rework_feedback}

Use tools iteratively to gather evidence. After each tool call, decide:
1. Is more evidence needed? → Call another tool
2. Is evidence sufficient? → Synthesize findings

Output format: JSON matching InvestigationResult schema
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |
| `claim_history_lookup` | Retrieve claim history | ✅ Authorized | 1 hour |
| `repair_cost_lookup` | Validate repair costs | ✅ Authorized | 1 hour |
| `fraud_signal_lookup` | Check fraud signals | ✅ Authorized | 30 min |
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |
| `evidence_lookup` | Retrieve normalized evidence | ✅ Authorized | 2 hours |

**Tool Execution**: Investigator uses LLM tool calling (function calling) to invoke tools.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.3
- **Rationale**: Investigation benefits from reasoning, GPT-4o has strong tool use

### Budget Allocation

- **Input tokens**: ~5,000 per investigation (claim + tool responses + multi-turn conversation)
- **Output tokens**: ~1,000 per investigation (tool calls + synthesis)
- **Cost**: ~$0.025 per investigation (unmeasured estimate)

---

## 4. Reviewer Agent

### Responsibility

The Reviewer **evaluates investigation completeness and recommends a decision**:
- Assess evidence quality (is investigation thorough?)
- Identify gaps (missing evidence, unclear findings)
- Recommend decision: APPROVE, REJECT, or REWORK
- Provide reasoning for recommendation
- Assign confidence score

**The Reviewer does NOT execute the final decision** (that's human approval gate).

### Contract

**Input**: `ReviewRequest`

```python
class ReviewRequest(BaseModel):
    workflow_id: UUID
    extraction_result: ExtractionResult
    investigation_result: InvestigationResult
    rework_count: int  # How many rework cycles so far
```

**Output**: `ReviewResult`

```python
class ReviewResult(BaseModel):
    workflow_id: UUID

    # Review decision
    decision: Literal["APPROVE", "REJECT", "REWORK"]
    reasoning: str
    confidence_score: float  # 0.0 to 1.0

    # Evidence assessment
    evidence_completeness: float  # 0.0 to 1.0
    identified_gaps: list[str]

    # Rework guidance (if decision == REWORK)
    rework_feedback: str | None = None

    # Fraud assessment
    fraud_risk_level: Literal["LOW", "MEDIUM", "HIGH"]
    fraud_signals_detected: bool
```

### Behavior

1. **Receive**: ReviewRequest (includes ExtractionResult + InvestigationResult)
2. **Evaluate Evidence**:
   - Is investigation thorough?
   - Are all required evidence sources consulted?
   - Is evidence quality sufficient?
3. **Identify Gaps**: Missing evidence, unclear findings, contradictions
4. **Recommend Decision**:
   - **APPROVE**: Evidence supports claim, all conditions met
   - **REJECT**: Evidence refutes claim, or policy exclusion applies
   - **REWORK**: Gaps in evidence, need more investigation
5. **Confidence**: Assess decision confidence
6. **Output**: Structured ReviewResult (Pydantic model)

### Prompt Template

```
You are an insurance claim reviewer. Evaluate investigation completeness and recommend a decision.

Extraction:
{extraction_result}

Investigation:
{investigation_result}

Rework Count: {rework_count} / 3

Evaluate:
1. Evidence Completeness: Is investigation thorough? Are all required sources consulted?
2. Evidence Quality: Is evidence sufficient to make a decision?
3. Gaps: What evidence is missing or unclear?

Recommend Decision:
- APPROVE: Evidence supports claim, policy conditions met, no exclusions apply
- REJECT: Evidence refutes claim, OR policy exclusion applies, OR fraud detected
- REWORK: Evidence gaps exist, more investigation needed (max 3 rework cycles)

If REWORK: Provide specific feedback for Investigator (what to investigate next)

Output format: JSON matching ReviewResult schema
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |
| `evidence_lookup` | Retrieve normalized evidence | ✅ Authorized | 2 hours |
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |
| `repair_cost_lookup` | Validate repair costs | ✅ Authorized | 1 hour |

**Rationale**: Reviewer can retrieve documents and re-check policy, evidence and repair-cost figures to verify investigation findings, but cannot call fraud tooling or claim-history lookup — that's Investigator's job. Fraud tools stay Investigator-only. Implementation in `src/casefile/agents/reviewer.py`; see `docs/tools.md`.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Review requires consistent judgment, Claude is more conservative

### Budget Allocation

- **Input tokens**: ~6,000 per review (extraction + investigation + prompt)
- **Output tokens**: ~500 per review (decision + reasoning)
- **Cost**: ~$0.025 per review (unmeasured estimate)

---

## 5. Translator Agent

### Responsibility

The Translator **normalizes multilingual claim text for the pipeline**:
- Detect the source language of untrusted claim text
- Translate it into the target language (English by default)
- Preserve policy IDs, amounts, dates, names and document structure
- Stamp SHA-256 provenance for both the source and the translated text

**The Translator does NOT extract, investigate, score, or decide anything.**

### Contract

**Input**: `TranslationAgentRequest`

```python
class TranslationAgentRequest(BaseModel):
    workflow_id: UUID
    text: str
    source_language: str | None = None  # None or "auto" to detect
    target_language: str = "en"
```

**Output**: `TranslationAgentResult`

```python
class TranslationAgentResult(BaseModel):
    workflow_id: UUID
    source_language: str
    target_language: str
    translated_text: str
    was_translated: bool
    original_content_hash: str    # the translation service's dual-hash evidence
    translated_content_hash: str  # computed by the service, never by a model
    schema_version: str = "1.0.0"
```

### Behavior

1. **Validate**: reject empty text and unsupported source/target languages before
   touching a translation client.
2. **Translate**: delegate to `TranslationService` (`src/casefile/translation/`)
   — the one translation path in the codebase — which detects the language,
   normalizes the text and caches the result.
3. **Stamp provenance**: the service computes independent SHA-256 digests for
   the original and translated content; the agent copies them into the typed
   contract and the execution record.
4. **Fail typed**: the translation taxonomy (`TIMEOUT`, `PROVIDER_UNAVAILABLE`,
   `AMBIGUOUS_LANGUAGE`, `UNSUPPORTED_LANGUAGE`, `EMPTY_CONTENT`) maps onto
   `AgentError` codes instead of inventing a second vocabulary.

### Where it runs

The API runs the Translator once per non-English claim at intake
(`ApiService.submit_claim`; batch intake submits each claim through the same
method), before the workflow opens. The translated description is what the
pipeline sees, the claim row keeps the original wording, and the execution
record is persisted with `operation="translation"` (zero model tokens). English
claims skip the agent entirely; a translator failure is recorded and the claim
proceeds on its original text, since the extractor's document path goes through
the same translation service and will fail closed on its own if it cannot
normalize the evidence.

### Tools

**None** - the Translator reads only the text it is handed.

### Translation provider

- **Provider**: any `TranslationServiceClientProtocol` implementation (the
  deterministic fake in tests; a hosted translation API in production)
- **Model call**: none — no prompt, no tokens, no hallucinated text
- **Rationale**: translation is a fidelity task; the service already produces
  dual-hash provenance, typed failures and caching, so the agent reuses it
  instead of a second, non-deterministic implementation

### Budget Allocation

- **Tokens**: none (no model call); a hosted translation client bills per
  character through its own account, not the agent budget

---

## Agent Comparison

| Agent | Responsibility | Tools | Decision-Making | Temperature |
|-------|----------------|-------|-----------------|-------------|
| Supervisor | Orchestration, routing | None | Yes (routing) | 0.0 |
| Extractor | Parse documents | document_retrieval | No | 0.0 |
| Investigator | Gather evidence | 6 tools | No | 0.3 |
| Reviewer | Evaluate evidence | 4 tools | Yes (recommend) | 0.0 |
| Translator | Normalize language | None | No | n/a (deterministic) |

---

## Agent Handoffs

Agents expose a synchronous `BaseAgent.run(payload, ctx) -> tuple[Output, AgentExecutionRecord]`;
`ctx` is the `AgentContext` (workflow, execution, claim and correlation identifiers).
The snippets below elide the record with `_`.

### 1. Supervisor → Extractor

```python
extraction_request = ExtractionRequest(
    workflow_id=workflow_id,
    claim_input=claim_input,
)
extraction_result, _ = extractor.run(extraction_request, ctx)
```

### 2. Extractor → Supervisor → Investigator

```python
investigation_request = InvestigationRequest(
    workflow_id=workflow_id,
    extraction_result=extraction_result,
    rework_feedback=None,  # First investigation
)
investigation_result, _ = investigator.run(investigation_request, ctx)
```

### 3. Investigator → Supervisor → Reviewer

```python
review_request = ReviewRequest(
    workflow_id=workflow_id,
    extraction_result=extraction_result,
    investigation_result=investigation_result,
    rework_count=0,
)
review_result, _ = reviewer.run(review_request, ctx)
```

### 4. Reviewer (REWORK) → Supervisor → Investigator

```python
# Reviewer decision: REWORK
investigation_request = InvestigationRequest(
    workflow_id=workflow_id,
    extraction_result=extraction_result,
    rework_feedback=review_result.rework_feedback,  # Specific guidance
)
investigation_result, _ = investigator.run(investigation_request, ctx)
```

---

## Agent Authorization Matrix

| Agent | policy_lookup | claim_history_lookup | repair_cost_lookup | fraud_signal_lookup | document_retrieval | evidence_lookup |
|-------|---------------|----------------------|--------------------|---------------------|--------------------|-----------------|
| Supervisor | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Extractor | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| Investigator | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Reviewer | ✅ | ❌ | ✅ | ❌ | ✅ | ✅ |
| Translator | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

> **Phase 5 update**: Extractor gains `document_retrieval`; Reviewer gains
> `evidence_lookup`, `policy_lookup`, `repair_cost_lookup` (see
> `docs/tools.md`). Implementation enforces this matrix twice: agent
> `allowed_tools`, then `ToolRegistry` before execution.

**Rationale**:
- **Supervisor**: No tool access (orchestration only)
- **Extractor**: Document retrieval only (fetch claim documents)
- **Investigator**: Full tool access (gather evidence)
- **Reviewer**: Retrieval + verification tools (documents, evidence, policy, damage estimates); fraud tools stay Investigator-only

---

## Agent Testing

### Unit Tests

Each agent has unit tests covering:
- ✅ Valid input → Valid output (Pydantic validation)
- ✅ Malformed LLM output → Validation error → Retry
- ✅ Missing required fields → Error handling
- ✅ Budget exhaustion → Reject invocation

### Integration Tests

- ✅ Extractor → Investigator handoff
- ✅ Investigator → Reviewer handoff
- ✅ Reviewer REWORK → Investigator loop
- ✅ End-to-end: ClaimInput → Terminal state

### Evaluation Tests

- ✅ 30+ evaluation scenarios (see `docs/evaluation.md`)
- ✅ Replay from checkpoints
- ✅ Deterministic execution verification

---

## Agent Observability

Every agent invocation is instrumented with OpenTelemetry spans:

```python
with tracer.start_as_current_span("agent_invocation") as span:
    span.set_attribute("agent_name", "investigator")
    span.set_attribute("workflow_id", str(workflow_id))
    span.set_attribute("model", "gpt-4o")
    span.set_attribute("input_tokens", 5234)
    span.set_attribute("output_tokens", 892)
    span.set_attribute("cost_usd", 0.0245)
    span.set_attribute("latency_ms", 3420)
```

**Trace hierarchy**:

```
workflow_run
├── agent_invocation (Extractor)
├── agent_invocation (Investigator)
│   ├── tool_call (policy_lookup)
│   ├── tool_call (claim_history_lookup)
│   └── tool_call (fraud_signal_lookup)
└── agent_invocation (Reviewer)
```

See [`docs/observability.md`](docs/observability.md) for complete instrumentation details.

---

## Agent Prompt Evolution

Agent prompts are versioned and tracked:

```python
class AgentPrompt(BaseModel):
    agent_name: str
    prompt_template_version: str  # e.g., "extractor-v1.2"
    model_version: str            # e.g., "gpt-4o-2024-08-06"
    prompt_text: str
```

**Version changes trigger evaluation re-run** to detect regressions.

See [`docs/versioning.md`](docs/versioning.md) for versioning strategy.

---

## References

- Architecture: [`docs/agent-architecture.md`](docs/agent-architecture.md)
- Contracts: [`docs/agent-contracts.md`](docs/agent-contracts.md)
- State Machine: [`docs/state-machine.md`](docs/state-machine.md)
- Tool Architecture: [`docs/tool-architecture.md`](docs/tool-architecture.md)
- Tools and authorization: [`docs/tools.md`](docs/tools.md)
- Persistence: [`docs/persistence.md`](docs/persistence.md)
- Approval gate: [`docs/approval.md`](docs/approval.md)
- Evaluation: [`docs/evaluation.md`](docs/evaluation.md)
- Roadmap: [`docs/roadmap.md`](docs/roadmap.md)

---

**AGENTS.md** - CASEFILE Agent Specifications
