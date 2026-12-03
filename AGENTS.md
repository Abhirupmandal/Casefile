# CASEFILE Agents

**Agent Specifications and Responsibilities**

This document provides detailed specifications for the Supervisor orchestrator and a panel of 22 typed specialist agents in the CASEFILE system, organized into four concern tiers: intake & evidence, investigation & analysis, advisory & diagnostic, and settlement & explanation.

## Implementation Status (Phases 4–12)

Implemented in `src/casefile/agents/` per this spec: the Supervisor
orchestrator plus a panel of 22 typed specialist agents spanning intake &
 evidence (ExtractorAgent, TranslatorAgent, DamageEstimationAgent,
WitnessStatementAgent, AccidentReconstructionAgent, CoverageDeterminationAgent,
MedicalLiensAgent), investigation & analysis (InvestigatorAgent,
ClaimsHistoryAgent, RepairCostValidationAgent, LiabilityAssessmentAgent,
SubrogationAgent, ReserveSettingAgent, SettlementStrategyAgent), advisory &
 diagnostic (FraudAnalystAgent, ComplianceOfficerAgent, FraudNetworkAgent,
LitigationRiskAgent), and settlement & explanation (PolicyLookupAgent,
ReconciliationAgent, ExplanationAgent); the `LLMProvider` protocol with
`DeterministicProvider` for tests and an optional key-gated
`LangChainProviderAdapter`; versioned prompts (`prompts.py`, untrusted content
quarantined); per-agent `allowed_tools` matching the authorization matrix below;
bounded retries; typed `AgentExecutionRecord` on every run; and Phase 3
lifecycle hooks. No real provider calls in tests: the suite runs entirely on
`DeterministicProvider`, and the hosted adapter is only constructed when a
provider key is configured.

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

CASEFILE implements a **supervisor-worker** multi-agent architecture. The Supervisor routes work to a panel of 22 specialist agents organized into four concern tiers — intake and evidence, investigation and analysis, advisory and diagnostic, and settlement and explanation — none of which perform orchestration or touch workflow state directly:

```
                    ┌──────────────┐
                    │  Supervisor  │
                    │ (Coordinator)│
                    └──────┬───────┘
                           │
   ┌─────────────────────┼───────────────────────────────┐
   │                     │                               │
   ▼                     ▼                               ▼
┌──────────────────┐ ┌──────────────────┐ ┌─────────────────────┐
│ INTAKE & EVIDENCE │ │ INVESTIGATION & │ │ ADVISORY &          │
│ Extractor         │ │ ANALYSIS         │ │ DIAGNOSTIC          │
│ Translator        │ │ Investigator     │ │ FraudAnalyst        │
│ DamageEstimator   │ │ ClaimsHistory    │ │ ComplianceOfficer   │
│ WitnessStatement  │ │ RepairCostValid  │ │ FraudNetwork        │
│ AccidentRecon     │ │ LiabilityAssess  │ │ LitigationRisk      │
│ CoverageDeterm    │ │ Subrogation      │ │                     │
│ MedicareLiens     │ │ ReserveSetting   │ └─────────────────────┘
└──────────────────┘ │ SettlementStrat   │ ┌─────────────────────┐
                      │ Explanation       │ │ SETTLEMENT &        │
                      └──────────────────┘ │ EXPLANATION         │
                                           │ PolicyLookup         │
                                           │ Reconciliation        │
                                           └─────────────────────┘
```

- **Supervisor**: Orchestrates workflow, enforces budgets, no domain logic
- **Tier 1 · Intake & Evidence**: Extractor, Translator, DamageEstimator, WitnessStatementAgent, AccidentReconstructionAgent, CoverageDeterminationAgent, MedicalLiensAgent — turn raw claims into typed, normalized, hash-stamped evidence
- **Tier 2 · Investigation & Analysis**: Investigator, ClaimsHistoryAgent, RepairCostValidationAgent, LiabilityAssessmentAgent, SubrogationAgent, ReserveSettingAgent, SettlementStrategyAgent — gather and analyze evidence across tools, vendors, and records
- **Tier 3 · Advisory & Diagnostic**: FraudAnalystAgent, ComplianceOfficerAgent, FraudNetworkAgent, LitigationRiskAgent — independent second opinions that never drive a decision alone
- **Tier 4 · Settlement & Explanation**: PolicyLookupAgent, ReconciliationAgent, ExplanationAgent — produce the settlement terms, lien/recovery handling, and the natural-language explanation a human signs against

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

## 6. Fraud Analyst Agent

### Responsibility

The Fraud Analyst **provides a second, independent fraud advisory on an investigation**: scoring the claim, naming concrete indicators, and stating whether a human must review before anything is paid. It can only reach fraud and claim-history tooling; it cannot approve, reject, or move workflow state.

**The Fraud Analyst does NOT make the payment decision** — it only advises.

### Contract

**Input**: `FraudAnalysisRequest`

```python
class FraudAnalysisRequest(BaseModel):
    workflow_id: UUID
    extraction_result: ExtractionResult
    investigation_result: InvestigationResult
    fraud_assessment: dict[str, Any] | None = None
```

**Output**: `FraudAnalysisResult`

```python
class FraudAnalysisResult(BaseModel):
    workflow_id: UUID

    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    risk_score: float  # 0.0 to 1.0
    indicators: list[str]
    requires_human_scrutiny: bool
```

### Behavior

1. **Receive**: `FraudAnalysisRequest` with investigation findings
2. **Score**: Assign a risk level and score based on investigation indicators
3. **Name indicators**: List the concrete fraud signals observed
4. **Decide human review**: `CRITICAL` must request human scrutiny
5. **Output**: Structured `FraudAnalysisResult` (Pydantic model)

### Prompt Template

```
You are a fraud analyst reviewing an insurance claim investigation. Score the claim for fraud risk and name concrete indicators.

Investigation:
{investigation_result}

Available tools:
- fraud_signal_lookup: Check fraud indicators
- claim_history_lookup: Check prior claims

Output format: JSON matching FraudAnalysisResult schema
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `fraud_signal_lookup` | Check fraud signals | ✅ Authorized | 30 min |
| `claim_history_lookup` | Retrieve claim history | ✅ Authorized | 1 hour |

**Rationale**: The Fraud Analyst only uses fraud signal and claim-history tooling to assess risk; it cannot call policy, repair-cost, document or evidence tools.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Fraud assessment benefits from reasoning across indicators

### Domain consistency rules

- A `HIGH` or `CRITICAL` rating without named indicators is rejected
- A score below the floor for its own rating is rejected
- `CRITICAL` must request human scrutiny

---

## 7. Compliance Officer Agent

### Responsibility

The Compliance Officer **advises on policy coverage, exclusions and required disclosures**: returning CLEAR, CONDITIONS or BLOCK. It cannot approve, reject or move workflow state, and it can only reach policy and document tooling — fraud tooling stays with the investigator and the fraud analyst.

**The Compliance Officer does NOT execute the final decision** — it only advises whether policy terms permit approval.

### Contract

**Input**: `ComplianceReviewRequest`

```python
class ComplianceReviewRequest(BaseModel):
    workflow_id: UUID
    extraction_result: ExtractionResult
    investigation_result: InvestigationResult
```

**Output**: `ComplianceReviewResult`

```python
class ComplianceReviewResult(BaseModel):
    workflow_id: UUID

    verdict: Literal["CLEAR", "CONDITIONS", "BLOCK"]
    exclusions_applied: list[str]
    unmet_conditions: list[str]
    required_disclosures: list[str]
```

### Behavior

1. **Receive**: `ComplianceReviewRequest` with extraction and investigation results
2. **Check policy**: Look up policy coverage and exclusions
3. **Assess**: Determine whether the claim clears policy, needs conditions, or is blocked
4. **Name reasons**: List exclusions applied, unmet conditions, and required disclosures
5. **Output**: Structured `ComplianceReviewResult` (Pydantic model)

### Prompt Template

```
You are a compliance officer checking a claim against policy terms.

Extraction:
{extraction_result}

Investigation:
{investigation_result}

Available tools:
- policy_lookup: Retrieve policy details
- document_retrieval: Retrieve documents

Output format: JSON matching ComplianceReviewResult schema
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |

**Rationale**: The Compliance Officer checks policy coverage and documents; fraud tooling stays with the investigator and fraud analyst.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Compliance requires conservative, consistent judgment


### Domain consistency rules

- A BLOCK or CONDITIONS verdict without a stated reason is rejected
- A CLEAR verdict that applies exclusions is rejected

---

## 8. Policy Lookup Agent

### Responsibility

The Policy Lookup Agent **retrieves and verifies the active insurance policy** attached to a claim: coverage types in force, limits, deductibles, endorsements, exclusions, and effective dates. It is the authoritative source for "what does this policy cover?" and runs before any coverage or liability determination.

**The Policy Lookup Agent does NOT adjudicate or settle** — it only supplies the verified policy facts.

### Contract

**Input**: `PolicyLookupRequest`

```python
class PolicyLookupRequest(BaseModel):
    workflow_id: UUID
    policy_id: str
    claim_date: str  # ISO 8601, used to confirm policy was in force on loss date
```

**Output**: `PolicyLookupResult`

```python
class PolicyLookupResult(BaseModel):
    workflow_id: UUID
    policy_number: str
    policyholder_name: str
    policy_type: str
    effective_date: str
    expiration_date: str
    is_in_force_on_loss_date: bool
    coverage_types: list[str]
    coverage_limits: dict[str, Decimal]
    deductibles: dict[str, Decimal]
    endorsements: list[str]
    exclusions: list[str]
    is_active: bool
    lookup_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `PolicyLookupRequest` with policy_id and claim_date
2. **Retrieve**: Fetch the policy from the registry's policy_lookup tool (or internal store)
3. **Verify in force**: Confirm policy effective/expiration dates bracket the claim_date
4. **Extract coverages**: List coverage types, limits, deductibles, endorsements, exclusions
5. **Confidence**: Assess retrieval confidence (0.0 to 1.0)
6. **Output**: Structured `PolicyLookupResult` (Pydantic model)

### Prompt Template

```
You are a policy lookup specialist. Retrieve and verify the insurance policy for a claim.

Policy ID: {policy_id}
Claim Date: {claim_date}

Retrieve:
- Policy number, policyholder name, type, effective/expiration dates
- Which coverages are in force on the claim date
- Coverage limits and deductibles per coverage type
- Endorsements and exclusions

Output format: JSON matching PolicyLookupResult schema
Confidence: Estimate retrieval confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Policy facts are the foundation for every downstream determination; the agent reads the policy through the typed tool registry and never infers policy terms.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Policy lookup is a retrieval task; consistency and accuracy matter more than creativity

### Budget Allocation

- **Input tokens**: ~2,000 per lookup (policy document + prompt)
- **Output tokens**: ~500 per lookup (structured policy facts)
- **Cost**: ~$0.010 per lookup (unmeasured estimate)

### Domain consistency rules

- A policy found not in force on the loss date must set `is_in_force_on_loss_date=False` explicitly
- Coverage limits and deductibles must be keyed by coverage type, never by free text
- An empty or missing policy must fail typed, not return a fabricated result

---

## 9. Claims History Agent

### Responsibility

The Claims History Agent **retrieves and analyzes a claimant's prior claim history** across the carrier's records and eligible external databases: prior claims, frequency patterns, claim patterns, prior payments, and any fraud-history flags. It supplies the context for "has this claimant filed before, and what patterns does their history show?"

**The Claims History Agent does NOT adjudicate** — it only supplies historical context.

### Contract

**Input**: `ClaimsHistoryRequest`

```python
class ClaimsHistoryRequest(BaseModel):
    workflow_id: UUID
    claimant_name: str
    policy_id: str
    claim_id: UUID
    lookup_period_years: int = Field(default=5, ge=1, le=10)
```

**Output**: `ClaimsHistoryResult`

```python
class ClaimsHistoryResult(BaseModel):
    workflow_id: UUID
    claimant_name: str
    policy_id: str
    prior_claims: list[PriorClaimRecord]
    frequency_analysis: dict[str, Any]
    pattern_flags: list[str]
    fraud_history_flags: list[str]
    history_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `ClaimsHistoryRequest` with claimant identity and lookup window
2. **Retrieve**: Pull prior claims from claim_history_lookup tool and internal records
3. **Analyze frequency**: Compute claims per year, per coverage type, per severity band
4. **Flag patterns**: Identify suspicious patterns (e.g., repeated same-coverage claims, rapid successive claims, claims just under deductible)
5. **Check fraud history**: Cross-reference any known fraud-history flags
6. **Output**: Structured `ClaimsHistoryResult` (Pydantic model)

### Prompt Template

```
You are a claims history specialist. Retrieve and analyze a claimant's prior claim history.

Claimant: {claimant_name}
Policy: {policy_id}
Lookup Period: {lookup_period_years} years

Retrieve:
- All prior claims for this claimant/policy within the lookup period
- Frequency analysis (claims per year, per coverage type, per severity)
- Pattern flags (repeated claims, rapid succession, under-deductible clustering)
- Any fraud-history flags on file

Output format: JSON matching ClaimsHistoryResult schema
Confidence: Estimate retrieval confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `claim_history_lookup` | Retrieve claim history | ✅ Authorized | 1 hour |

**Rationale**: Historical context is essential for fraud detection, frequency analysis, and reserve setting; the agent retrieves it through the typed tool registry and never infers history.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Pattern analysis benefits from reasoning across multiple prior claims

### Budget Allocation

- **Input tokens**: ~3,000 per lookup (history records + prompt)
- **Output tokens**: ~800 per lookup (structured history + analysis)
- **Cost**: ~$0.015 per lookup (unmeasured estimate)

### Domain consistency rules

- A claimant with no prior claims must return an empty `prior_claims` list, never a fabricated claim
- Pattern flags must be concrete and named, never generic "suspicious" labels
- Frequency analysis must be bounded by the lookup_period_years, not extrapolate beyond it

---

## 10. Repair Cost Validation Agent

### Responsibility

The Repair Cost Validation Agent **validates repair estimate line items against market rates, geographic price indices, and typical repair scopes** for the damage described. It flags line items that are over or under market, identifies missing line items, and computes a validated cost range.

**The Repair Cost Validation Agent does NOT set the final repair amount** — it only validates and ranges the estimate.

### Contract

**Input**: `RepairCostValidationRequest`

```python
class RepairCostValidationRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    damage_description: str
    repair_estimate: DamageEstimate | None = None
    geographic_zone: str = ""
    incident_date: str
```

**Output**: `RepairCostValidationResult`

```python
class RepairCostValidationResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    estimate_validated: bool
    line_item_validations: list[LineItemValidation]
    market_low_estimate: Decimal
    market_high_estimate: Decimal
    missing_line_items: list[str]
    over_market_line_items: list[str]
    under_market_line_items: list[str]
    validation_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `RepairCostValidationRequest` with damage description and optional estimate
2. **Retrieve market rates**: Look up typical repair costs by damage type, geographic zone, and incident date
3. **Validate line items**: For each line item in the estimate, compare unit cost and quantity to market ranges
4. **Flag anomalies**: Identify line items over market, under market, or missing entirely
5. **Compute range**: Produce a validated market cost range (low to high)
6. **Output**: Structured `RepairCostValidationResult` (Pydantic model)

### Prompt Template

```
You are a repair cost validation specialist. Validate a repair estimate against market rates.

Damage: {damage_description}
Estimate: {repair_estimate or "No estimate provided"}
Region: {geographic_zone}
Incident Date: {incident_date}

Validate:
- Each line item's unit cost and quantity against market rates
- Missing line items that should be present for this damage type
- Over-market and under-market line items
- A validated market cost range (low to high)

Output format: JSON matching RepairCostValidationResult schema
Confidence: Estimate validation confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `repair_cost_lookup` | Validate repair costs | ✅ Authorized | 1 hour |

**Rationale**: Repair cost validation grounds settlement amounts in market reality; the agent uses the typed tool registry and never fabricates market data.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.3
- **Rationale**: Cost validation benefits from reasoning across multiple market data points

### Budget Allocation

- **Input tokens**: ~4,000 per validation (estimate + market data + prompt)
- **Output tokens**: ~1,000 per validation (line-item validations + range)
- **Cost**: ~$0.025 per validation (unmeasured estimate)

### Domain consistency rules

- Every line item validation must name the specific line item and the market comparison basis
- A missing line item must be concretely described, not generically "missing item"
- The market range must be bounded (low ≤ high), never inverted

---

## 11. Damage Estimation Agent

### Responsibility

The Damage Estimation Agent **assesses the damage to persons, property, and vehicles from the claim documents and evidence**, producing a structured damage profile: affected parties, damage categories, severity levels, and estimated repair/replacement scopes. It turns raw descriptions and photos into a typed damage picture.

**The Damage Estimation Agent does NOT set payouts** — it only profiles the damage.

### Contract

**Input**: `DamageEstimationRequest`

```python
class DamageEstimationRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    documents: list[str]
    description: str
    incident_date: str
    claim_amount: Decimal
```

**Output**: `DamageEstimationResult`

```python
class DamageEstimationResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    affected_parties: list[str]
    damage_categories: list[DamageCategory]
    severity_summary: str
    estimated_repair_scope: str
    estimated_replacement_scope: str
    injury_indicators: list[str]
    property_damage_indicators: list[str]
    estimation_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `DamageEstimationRequest` with documents, description, and claim amount
2. **Parse documents**: Extract damage descriptions, photo captions, police report damage sections
3. **Classify damage**: Categorize by type (vehicle, property, bodily injury, other)
4. **Assess severity**: Assign severity levels per category
5. **Scope estimate**: Produce repair and replacement scope descriptions
6. **Identify indicators**: List injury and property damage indicators
7. **Output**: Structured `DamageEstimationResult` (Pydantic model)

### Prompt Template

```
You are a damage estimation specialist. Assess the damage from a claim's documents and description.

Documents: {documents}
Description: {description}
Incident Date: {incident_date}
Claim Amount: {claim_amount}

Produce:
- Affected parties
- Damage categories with severity levels
- Severity summary narrative
- Estimated repair scope
- Estimated replacement scope
- Injury indicators (yes/no per indicator type)
- Property damage indicators

Output format: JSON matching DamageEstimationResult schema
Confidence: Estimate estimation confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |

**Rationale**: Damage estimation reads the claim documents through the typed tool registry; it never infers damage not supported by evidence.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.1
- **Rationale**: Damage assessment from documents requires structured reading, not creativity

### Budget Allocation

- **Input tokens**: ~5,000 per estimation (documents + prompt)
- **Output tokens**: ~1,000 per estimation (structured damage profile)
- **Cost**: ~$0.025 per estimation (unmeasured estimate)

### Domain consistency rules

- Every damage category must be concretely named and tied to evidence, never a generic "damage" label
- Severity levels must be bounded and named consistently across categories
- An estimation with no supporting documents must have reduced confidence, not fabricated detail

---

## 12. Witness Statement Agent

### Responsibility

The Witness Statement Agent **processes witness statements attached to or submitted with a claim**, extracting the witness's account, identifying statements that corroborate or contradict other evidence, and flagging inconsistencies. It normalizes witness testimony into a typed, comparable form.

**The Witness Statement Agent does NOT determine credibility or fault** — it only structures and cross-references the statements.

### Contract

**Input**: `WitnessStatementRequest`

```python
class WitnessStatementRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    witness_statements: list[str]
    description: str
    documents: list[str]
```

**Output**: `WitnessStatementResult`

```python
class WitnessStatementResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    witness_accounts: list[WitnessAccount]
    corroboration_map: dict[str, list[str]]
    contradiction_flags: list[ContradictionFlag]
    statement_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `WitnessStatementRequest` with witness statements, description, and documents
2. **Parse each statement**: Extract who witnessed what, when, where, and their account
3. **Cross-reference**: Compare each statement against the claim description and other evidence
4. **Flag contradictions**: Identify statements that contradict other evidence
5. **Map corroboration**: Show which statements support which facts
6. **Output**: Structured `WitnessStatementResult` (Pydantic model)

### Prompt Template

```
You are a witness statement specialist. Process witness statements for a claim.

Witness Statements: {witness_statements}
Claim Description: {description}
Documents: {documents}

For each witness, extract:
- Who witnessed what
- When and where the witness observed the event
- Their account of what happened
- Any statements that corroborate other evidence
- Any statements that contradict other evidence

Output format: JSON matching WitnessStatementResult schema
Confidence: Estimate processing confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |

**Rationale**: Witness statement processing reads documents through the typed tool registry; it never infers witness facts not in the statements.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.1
- **Rationale**: Statement parsing requires careful reading, not creativity

### Budget Allocation

- **Input tokens**: ~4,000 per batch (statements + documents + prompt)
- **Output tokens**: ~1,000 per batch (structured accounts + corroboration map)
- **Cost**: ~$0.020 per batch (unmeasured estimate)

### Domain consistency rules

- Every witness account must name the witness (or "anonymous" if not named) and what they observed
- Contradiction flags must name the specific statements in conflict, not generically "contradiction"
- Corroboration must be concrete (which statement supports which fact), never a generic "supports" label

---

## 13. Accident Reconstruction Agent

### Responsibility

The Accident Reconstruction Agent **reconstructs the sequence of events leading to the loss** from the claim documents, witness statements, police reports, and scene evidence. It produces a timeline of the accident: what happened, in what order, and the physical/behavioral factors involved.

**The Accident Reconstruction Agent does NOT assign fault** — it only reconstructs the event sequence.

### Contract

**Input**: `AccidentReconstructionRequest`

```python
class AccidentReconstructionRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    description: str
    documents: list[str]
    witness_accounts: list[str]
    police_report: str | None = None
    incident_date: str
    incident_location: str
```

**Output**: `AccidentReconstructionResult`

```python
class AccidentReconstructionResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    timeline: list[TimelineEvent]
    contributing_factors: list[str]
    scene_characteristics: list[str]
    sequence_summary: str
    reconstruction_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `AccidentReconstructionRequest` with description, documents, witness accounts, and optional police report
2. **Extract events**: Identify discrete events from all sources (braking, impact, post-impact, etc.)
3. **Build timeline**: Order events chronologically with time estimates
4. **Identify factors**: List contributing factors (speed, weather, road conditions, visibility, etc.)
5. **Characterize scene**: Describe the scene characteristics (intersection type, lane configuration, lighting, etc.)
6. **Summarize sequence**: Write a narrative of the reconstructed sequence
7. **Output**: Structured `AccidentReconstructionResult` (Pydantic model)

### Prompt Template

```
You are an accident reconstruction specialist. Reconstruct the sequence of events from a claim.

Description: {description}
Documents: {documents}
Witness Accounts: {witness_accounts}
Police Report: {police_report or "None provided"}
Incident Date: {incident_date}
Location: {incident_location}

Produce:
- A timeline of discrete events in chronological order
- Contributing factors (speed, weather, road conditions, visibility, etc.)
- Scene characteristics (intersection type, lane configuration, lighting, etc.)
- A narrative sequence summary

Output format: JSON matching AccidentReconstructionResult schema
Confidence: Estimate reconstruction confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `document_retrieval` | Retrieve documents | ✅ Authorized | 2 hours |

**Rationale**: Accident reconstruction reads all available evidence; it never infers events beyond what the documents, statements, and reports support.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.1
- **Rationale**: Reconstruction from evidence requires careful synthesis, not creativity

### Budget Allocation

- **Input tokens**: ~6,000 per reconstruction (all evidence sources + prompt)
- **Output tokens**: ~1,500 per reconstruction (timeline + factors + summary)
- **Cost**: ~$0.030 per reconstruction (unmeasured estimate)

### Domain consistency rules

- Every timeline event must be tied to a source (document, statement, report), not inferred
- Contributing factors must be concretely named, never generically "factor present"
- The sequence summary must be internally consistent with the timeline, never contradict it

---

## 14. Liability Assessment Agent

### Responsibility

The Liability Assessment Agent **evaluates the degree of fault or liability among the parties involved in the loss**, based on the accident reconstruction, witness statements, police reports, and applicable law/policy. It produces a liability allocation: what percentage of fault is attributable to each party, and the rationale.

**The Liability Assessment Agent does NOT make the final payment decision** — it only recommends a liability split for the reviewer to consider.

### Contract

**Input**: `LiabilityAssessmentRequest`

```python
class LiabilityAssessmentRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    reconstruction: AccidentReconstructionResult | None = None
    witness_results: WitnessStatementResult | None = None
    police_report: str | None = None
    policy: PolicyLookupResult | None = None
    jurisdiction: str = ""
```

**Output**: `LiabilityAssessmentResult`

```python
class LiabilityAssessmentResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    party_liabilities: list[PartyLiability]
    total_allocated: Decimal
    primary_fault_party: str | None = None
    comparative_negligence_applies: bool
    liability_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `LiabilityAssessmentRequest` with reconstruction, witness results, police report, policy, and jurisdiction
2. **Evaluate fault**: Assess each party's actions against the reconstruction and applicable standards
3. **Allocate liability**: Assign fault percentages per party, summing to 100%
4. **Identify primary fault**: Name the party with the greatest fault share
5. **Check comparative negligence**: Determine if comparative/contributory negligence applies in the jurisdiction
6. **Output**: Structured `LiabilityAssessmentResult` (Pydantic model)

### Prompt Template

```
You are a liability assessment specialist. Assess fault allocation for a claim.

Reconstruction: {reconstruction or "No reconstruction available"}
Witness Results: {witness_results or "No witness results available"}
Police Report: {police_report or "None provided"}
Policy: {policy or "No policy available"}
Jurisdiction: {jurisdiction}

Produce:
- Party liability allocations (party name, fault %, rationale per party)
- Total allocated fault (must sum to 100%)
- Primary fault party (greatest fault share)
- Whether comparative negligence applies in this jurisdiction

Output format: JSON matching LiabilityAssessmentResult schema
Confidence: Estimate assessment confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Liability assessment relies on the reconstruction, witness statements, and policy; it never fabricates fault assignments not supported by the evidence.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.3
- **Rationale**: Liability assessment benefits from reasoning across multiple evidence sources and jurisdictional standards

### Budget Allocation

- **Input tokens**: ~7,000 per assessment (reconstruction + witnesses + policy + prompt)
- **Output tokens**: ~1,500 per assessment (party liabilities + rationale)
- **Cost**: ~$0.035 per assessment (unmeasured estimate)

### Domain consistency rules

- Party liability percentages must sum to exactly 100%, never more or less
- Every party liability must name the party and provide a rationale tied to evidence
- A jurisdiction without comparative negligence must not apply it

---

## 15. Coverage Determination Agent

### Responsibility

The Coverage Determination Agent **determines which coverages apply to the claim** based on the verified policy, the damage profile, the liability assessment, and the claim type. It maps the loss to specific coverage provisions, identifies applicable limits and deductibles, and flags any coverage gaps or exclusion triggers.

**The Coverage Determination Agent does NOT approve or deny the claim** — it only maps coverages to the loss.

### Contract

**Input**: `CoverageDeterminationRequest`

```python
class CoverageDeterminationRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    policy: PolicyLookupResult | None = None
    damage: DamageEstimationResult | None = None
    liability: LiabilityAssessmentResult | None = None
    claim_type: str = ""
    claim_amount: Decimal
```

**Output**: `CoverageDeterminationResult`

```python
class CoverageDeterminationResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    applicable_coverages: list[ApplicableCoverage]
    coverage_gaps: list[str]
    exclusion_triggers: list[str]
    deductible_applications: dict[str, Decimal]
    coverage_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `CoverageDeterminationRequest` with policy, damage, liability, claim type, and amount
2. **Map coverages**: For each applicable coverage type, determine if it covers the loss
3. **Apply limits and deductibles**: For each applicable coverage, apply the policy's limits and deductibles
4. **Flag gaps**: Identify losses not covered by any applicable coverage
5. **Flag exclusions**: Identify exclusion triggers that may bar coverage
6. **Output**: Structured `CoverageDeterminationResult` (Pydantic model)

### Prompt Template

```
You are a coverage determination specialist. Determine which coverages apply to a claim.

Policy: {policy or "No policy available"}
Damage: {damage or "No damage profile available"}
Liability: {liability or "No liability assessment available"}
Claim Type: {claim_type}
Claim Amount: {claim_amount}

Produce:
- Applicable coverages (coverage type, limit, deductible, rationale per coverage)
- Coverage gaps (losses not covered by any applicable coverage)
- Exclusion triggers (exclusions that may bar coverage)
- Deductible applications (deductible per applicable coverage)

Output format: JSON matching CoverageDeterminationResult schema
Confidence: Estimate determination confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Coverage determination is grounded in the verified policy; it never fabricates coverage not in the policy.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.0
- **Rationale**: Coverage mapping is a structured interpretation task; consistency and accuracy matter

### Budget Allocation

- **Input tokens**: ~5,000 per determination (policy + damage + liability + prompt)
- **Output tokens**: ~1,000 per determination (applicable coverages + gaps + exclusions)
- **Cost**: ~$0.025 per determination (unmeasured estimate)

### Domain consistency rules

- Every applicable coverage must name the coverage type and cite the policy provision, never infer coverage
- Coverage gaps must be concretely described, not generically "gap exists"
- Exclusion triggers must name the specific exclusion and the loss characteristic that triggers it

---

## 16. Subrogation Agent

### Responsibility

The Subrogation Agent **identifies third-party recovery opportunities** from the claim: whether another party (at-fault driver, property owner, manufacturer) may be liable for reimbursement, the potential recovery amount, and the recommended subrogation strategy.

**The Subrogation Agent does NOT execute recovery** — it only identifies and ranges the opportunity.

### Contract

**Input**: `SubrogationRequest`

```python
class SubrogationRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    liability: LiabilityAssessmentResult | None = None
    claim_amount: Decimal
    policy: PolicyLookupResult | None = None
    parties: list[str]
```

**Output**: `SubrogationResult`

```python
class SubrogationResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    recovery_opportunities: list[RecoveryOpportunity]
    potential_recovery_amount: Decimal
    recommended_strategy: str
    subrogation_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `SubrogationRequest` with liability, claim amount, policy, and parties
2. **Identify at-fault third parties**: From the liability assessment, identify parties other than the policyholder with fault
3. **Estimate recovery**: For each at-fault third party, estimate potential recovery (limited by their liability share and available assets/insurance)
4. **Recommend strategy**: Recommend whether to pursue subrogation, what type (liens, direct recovery, arbitration), and timing
5. **Output**: Structured `SubrogationResult` (Pydantic model)

### Prompt Template

```
You are a subrogation specialist. Identify third-party recovery opportunities for a claim.

Liability: {liability or "No liability assessment available"}
Claim Amount: {claim_amount}
Policy: {policy or "No policy available"}
Parties: {parties}

Produce:
- Recovery opportunities (third party, their fault share, estimated recoverable amount, recovery type)
- Potential total recovery amount
- Recommended subrogation strategy (pursued/not pursued, type, timing, rationale)

Output format: JSON matching SubrogationResult schema
Confidence: Estimate identification confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Subrogation analysis relies on the liability assessment and policy; it never fabricates recovery opportunities not supported by fault allocation.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Subrogation strategy benefits from reasoning across liability, assets, and recovery types

### Budget Allocation

- **Input tokens**: ~4,000 per analysis (liability + policy + prompt)
- **Output tokens**: ~800 per analysis (recovery opportunities + strategy)
- **Cost**: ~$0.020 per analysis (unmeasured estimate)

### Domain consistency rules

- Every recovery opportunity must name the third party and tie to their liability share, never infer
- The potential recovery amount must be bounded by the liable party's share, not the full claim amount
- A recommended strategy must be concrete (type, timing), not generically "pursue recovery"

---

## 17. Medical Liens Agent

### Responsibility

The Medical Liens Agent **detects and quantifies medical lien exposure** from the claim: Medicare/Medicaid liens, private health insurance subrogation rights, statutory lien provisions (e.g., ERISA, state hospital lien statutes), and the recommended lien handling strategy.

**The Medical Liens Agent does NOT execute lien resolution** — it only detects and ranges the exposure.

### Contract

**Input**: `MedicalLiensRequest`

```python
class MedicalLiensRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    injury_indicators: list[str]
    claim_amount: Decimal
    jurisdiction: str = ""
    claimant_age: int | None = None
```

**Output**: `MedicalLiensResult`

```python
class MedicalLiensResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    detected_liens: list[DetectedLien]
    total_lien_exposure: Decimal
    lien_handling_strategy: str
    liens_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `MedicalLiensRequest` with injury indicators, claim amount, jurisdiction, and optional claimant age
2. **Detect lien types**: Based on injury indicators and jurisdiction, detect applicable lien types (Medicare, Medicaid, private insurance, hospital lien, workers' comp, etc.)
3. **Quantify exposure**: For each detected lien, estimate the potential lien amount (typically a percentage of medical payments or the total claim)
4. **Recommend handling**: Recommend lien resolution strategy (negotiate, pay, challenge, wait)
5. **Output**: Structured `MedicalLiensResult` (Pydantic model)

### Prompt Template

```
You are a medical liens specialist. Detect and quantify medical lien exposure for a claim.

Injury Indicators: {injury_indicators}
Claim Amount: {claim_amount}
Jurisdiction: {jurisdiction}
Claimant Age: {claimant_age or "Not provided"}

Produce:
- Detected liens (lien type, statutory basis, estimated amount, priority)
- Total lien exposure
- Recommended lien handling strategy (resolve, negotiate, challenge, defer)

Output format: JSON matching MedicalLiensResult schema
Confidence: Estimate detection confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| *(none — medical lien detection is a jurisdictional/factual analysis; no tool call required)* | | | |

**Rationale**: Medical lien detection is a jurisdictional analysis based on injury indicators, claim amount, and applicable law; it reads no external tools beyond the policy lookup for coordination context.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Lien detection benefits from reasoning across injury type, jurisdiction, and statutory provisions

### Budget Allocation

- **Input tokens**: ~3,000 per detection (injury indicators + jurisdiction + prompt)
- **Output tokens**: ~800 per detection (detected liens + strategy)
- **Cost**: ~$0.015 per detection (unmeasured estimate)

### Domain consistency rules

- Every detected lien must name the lien type and tie to an injury indicator or statutory basis, never infer
- The total lien exposure must be bounded by the claim amount, never exceed it
- A recommended strategy must be concrete (resolve/negotiate/challenge/defer), not generically "handle liens"

---

## 18. Fraud Network Agent

### Responsibility

The Fraud Network Agent **analyzes the claimant and involved parties for organized fraud patterns**: relationships between claimants, providers, witnesses, and other parties; repeated claims across related entities; staged accident indicators; and known fraud ring signatures.

**The Fraud Network Agent does NOT make fraud determinations** — it only surfaces network-level indicators for the fraud analyst and reviewer to consider.

### Contract

**Input**: `FraudNetworkRequest`

```python
class FraudNetworkRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    claimant_name: str
    policy_id: str
    parties: list[str]
    investigation_result: InvestigationResult | None = None
    claims_history: ClaimsHistoryResult | None = None
    witness_results: WitnessStatementResult | None = None
```

**Output**: `FraudNetworkResult`

```python
class FraudNetworkResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    network_indicators: list[NetworkIndicator]
    related_entities: list[RelatedEntity]
    organized_fraud_signatures: list[str]
    network_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `FraudNetworkRequest` with claimant, policy, parties, and available analysis results
2. **Map relationships**: Identify connections between claimant, policy, parties, witnesses, providers, and prior claims
3. **Detect patterns**: Look for organized fraud signatures (e.g., multiple claims from same address, staged accidents, provider fraud rings)
4. **Surface indicators**: List concrete network indicators (relationship type, shared entities, pattern match)
5. **Output**: Structured `FraudNetworkResult` (Pydantic model)

### Prompt Template

```
You are a fraud network analysis specialist. Analyze a claim for organized fraud patterns.

Claimant: {claimant_name}
Policy: {policy_id}
Parties: {parties}
Investigation: {investigation_result or "No investigation available"}
Claims History: {claims_history or "No claims history available"}
Witness Results: {witness_results or "No witness results available"}

Produce:
- Network indicators (relationship type, shared entities, pattern match, rationale per indicator)
- Related entities (entity name, relationship to claimant, shared attributes)
- Organized fraud signatures detected (specific signature names, not generic "suspicious")

Output format: JSON matching FraudNetworkResult schema
Confidence: Estimate network analysis confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `claim_history_lookup` | Retrieve claim history | ✅ Authorized | 1 hour |
| `fraud_signal_lookup` | Check fraud signals | ✅ Authorized | 30 min |

**Rationale**: Fraud network analysis uses claim history and fraud signal tooling to detect relationship patterns; it cannot call policy, repair-cost, document, or evidence tools.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Network pattern detection benefits from reasoning across multiple data sources

### Budget Allocation

- **Input tokens**: ~5,000 per analysis (history + fraud signals + parties + prompt)
- **Output tokens**: ~1,000 per analysis (network indicators + related entities + signatures)
- **Cost**: ~$0.025 per analysis (unmeasured estimate)

### Domain consistency rules

- Every network indicator must name the specific relationship or pattern, not generically "connection exists"
- Related entities must be concretely named with their relationship to the claimant
- Organized fraud signatures must be specifically named (e.g., "staged accident pattern", "provider fraud ring"), never generically "signature detected"

---

## 19. Litigation Risk Agent

### Responsibility

The Litigation Risk Agent **assesses the likelihood and potential cost of litigation** arising from the claim: attorney involvement signals, jurisdictional litigation rates, dispute potential, and the estimated cost of defending or settling in litigation.

**The Litigation Risk Agent does NOT predict or prevent litigation** — it only ranges the litigation risk for the reviewer and reserve setter to consider.

### Contract

**Input**: `LitigationRiskRequest`

```python
class LitigationRiskRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    claim_amount: Decimal
    jurisdiction: str = ""
    injury_indicators: list[str]
    dispute_indicators: list[str]
    party_count: int = 0
    claimant_representation: str = "unrepresented"
```

**Output**: `LitigationRiskResult`

```python
class LitigationRiskResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    litigation_probability: float = Field(ge=0.0, le=1.0)
    estimated_litigation_cost: Decimal
    litigation_cost_range: tuple[Decimal, Decimal]
    risk_factors: list[str]
    recommended_approach: str
    litigation_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `LitigationRiskRequest` with claim amount, jurisdiction, injury indicators, dispute indicators, party count, and representation status
2. **Assess probability**: Estimate the likelihood of litigation based on claim amount, injury severity, dispute indicators, jurisdiction, and representation
3. **Estimate cost**: Range the estimated cost of defending or settling in litigation
4. **Identify risk factors**: List concrete litigation risk factors
5. **Recommend approach**: Recommend whether to settle early, prepare for litigation, or take a middle path
6. **Output**: Structured `LitigationRiskResult` (Pydantic model)

### Prompt Template

```
You are a litigation risk specialist. Assess litigation risk for a claim.

Claim Amount: {claim_amount}
Jurisdiction: {jurisdiction}
Injury Indicators: {injury_indicators}
Dispute Indicators: {dispute_indicators}
Party Count: {party_count}
Claimant Representation: {claimant_representation}

Produce:
- Litigation probability (0.0 to 1.0)
- Estimated litigation cost (point estimate)
- Litigation cost range (low to high)
- Risk factors (specific factors, not generic "risk exists")
- Recommended approach (settle early, prepare for litigation, hybrid)

Output format: JSON matching LitigationRiskResult schema
Confidence: Estimate assessment confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| *(none — litigation risk analysis is a jurisdictional/factual assessment; no tool call required)* | | | |

**Rationale**: Litigation risk assessment is a jurisdictional and factual analysis based on claim characteristics; it reads no external tools.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.3
- **Rationale**: Litigation risk assessment benefits from reasoning across multiple risk dimensions

### Budget Allocation

- **Input tokens**: ~4,000 per assessment (claim characteristics + jurisdiction + prompt)
- **Output tokens**: ~1,000 per assessment (probability + cost range + factors + approach)
- **Cost**: ~$0.020 per assessment (unmeasured estimate)

### Domain consistency rules

- Litigation probability must be bounded (0.0 to 1.0), never extrapolated beyond reasonable range
- The estimated litigation cost must be bounded by a reasonable range, never a single fabricated figure
- Risk factors must be concretely named, not generically "risk factor present"

---

## 20. Reserve Setting Agent

### Responsibility

The Reserve Setting Agent **recommends case reserve amounts** for the claim based on the liability assessment, damage profile, coverage determination, fraud indicators, and litigation risk. It produces a recommended reserve: the amount the carrier should set aside to cover the expected ultimate cost of the claim.

**The Reserve Setting Agent does NOT set the official reserve** — it only recommends, and the reviewer approves or adjusts.

### Contract

**Input**: `ReserveSettingRequest`

```python
class ReserveSettingRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    liability: LiabilityAssessmentResult | None = None
    damage: DamageEstimationResult | None = None
    coverage: CoverageDeterminationResult | None = None
    fraud_assessment: FraudAnalysisResult | None = None
    litigation_risk: LitigationRiskResult | None = None
    claim_amount: Decimal
    policy_limits: dict[str, Decimal] | None = None
```

**Output**: `ReserveSettingResult`

```python
class ReserveSettingResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    recommended_reserve: Decimal
    reserve_low: Decimal
    reserve_high: Decimal
    liability_component: Decimal
    damage_component: Decimal
    fraud_component: Decimal
    litigation_component: Decimal
    coverage_restriction: Decimal | None = None
    reserve_rationale: str
    reserve_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `ReserveSettingRequest` with liability, damage, coverage, fraud, litigation risk, claim amount, and policy limits
2. **Compute liability component**: Expected payout based on liability share × damages
3. **Compute damage component**: Expected cost based on damage profile and repair/replacement estimates
4. **Apply coverage restriction**: Cap by applicable policy limits and deductibles
5. **Adjust for fraud**: Increase reserve if fraud indicators present
6. **Adjust for litigation**: Increase reserve if litigation risk is significant
7. **Compute range**: Produce low, recommended, and high reserve amounts
8. **Output**: Structured `ReserveSettingResult` (Pydantic model)

### Prompt Template

```
You are a reserve setting specialist. Recommend case reserve amounts for a claim.

Liability: {liability or "No liability assessment available"}
Damage: {damage or "No damage profile available"}
Coverage: {coverage or "No coverage determination available"}
Fraud Assessment: {fraud_assessment or "No fraud assessment available"}
Litigation Risk: {litigation_risk or "No litigation risk assessment available"}
Claim Amount: {claim_amount}
Policy Limits: {policy_limits or "No policy limits available"}

Produce:
- Recommended reserve amount
- Reserve range (low to high)
- Component breakdown (liability, damage, fraud, litigation, coverage restriction)
- Reserve rationale (narrative)

Output format: JSON matching ReserveSettingResult schema
Confidence: Estimate setting confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Reserve setting relies on the liability, damage, coverage, fraud, and litigation analyses; it never fabricates reserve amounts not supported by the components.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.2
- **Rationale**: Reserve setting benefits from reasoning across multiple cost components

### Budget Allocation

- **Input tokens**: ~6,000 per setting (all components + prompt)
- **Output tokens**: ~1,000 per setting (recommended reserve + range + components + rationale)
- **Cost**: ~$0.030 per setting (unmeasured estimate)

### Domain consistency rules

- The recommended reserve must be bounded by the low and high estimates, never outside them
- The liability component must be consistent with the liability assessment's party allocations
- The coverage restriction must not exceed the applicable policy limits

---

## 21. Settlement Strategy Agent

### Responsibility

The Settlement Strategy Agent **developives a settlement strategy** for the claim based on the liability assessment, damage profile, coverage determination, reserve recommendation, fraud indicators, and litigation risk. It produces a recommended settlement range, negotiation strategy, and timing recommendation.

**The Settlement Strategy Agent does NOT execute settlement** — it only recommends a strategy for the reviewer to approve or adjust.

### Contract

**Input**: `SettlementStrategyRequest`

```python
class SettlementStrategyRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    liability: LiabilityAssessmentResult | None = None
    damage: DamageEstimationResult | None = None
    coverage: CoverageDeterminationResult | None = None
    reserve: ReserveSettingResult | None = None
    fraud_assessment: FraudAnalysisResult | None = None
    litigation_risk: LitigationRiskResult | None = None
    claim_amount: Decimal
```

**Output**: `SettlementStrategyResult`

```python
class SettlementStrategyResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    recommended_settlement_range: tuple[Decimal, Decimal]
    recommended_settlement_point: Decimal
    negotiation_strategy: str
    timing_recommendation: str
    leverage_factors: list[str]
    settlement_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `SettlementStrategyRequest` with liability, damage, coverage, reserve, fraud, litigation risk, and claim amount
2. **Compute settlement range**: Based on liability share × damages, adjusted for coverage, fraud, and litigation risk
3. **Recommend settlement point**: The target settlement amount within the range
4. **Develop negotiation strategy**: Recommend how to negotiate (anchor high/low, hold firm, split the difference, etc.)
5. **Recommend timing**: Recommend when to settle (immediately, after additional investigation, after reserve review, etc.)
6. **Identify leverage factors**: List factors that strengthen or weaken the carrier's negotiating position
7. **Output**: Structured `SettlementStrategyResult` (Pydantic model)

### Prompt Template

```
You are a settlement strategy specialist. Develop a settlement strategy for a claim.

Liability: {liability or "No liability assessment available"}
Damage: {damage or "No damage profile available"}
Coverage: {coverage or "No coverage determination available"}
Reserve: {reserve or "No reserve recommendation available"}
Fraud Assessment: {fraud_assessment or "No fraud assessment available"}
Litigation Risk: {litigation_risk or "No litigation risk assessment available"}
Claim Amount: {claim_amount}

Produce:
- Recommended settlement range (low to high)
- Recommended settlement point (target)
- Negotiation strategy (anchor, hold, split, etc.)
- Timing recommendation (now, after investigation, after reserve review, etc.)
- Leverage factors (factors strengthening or weakening carrier's position)

Output format: JSON matching SettlementStrategyResult schema
Confidence: Estimate strategy confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| `policy_lookup` | Retrieve policy details | ✅ Authorized | 1 hour |

**Rationale**: Settlement strategy synthesizes the liability, damage, coverage, reserve, fraud, and litigation analyses; it never fabricates a strategy not supported by the components.

### LLM Provider

- **Provider**: OpenAI
- **Model**: `gpt-4o`
- **Temperature**: 0.3
- **Rationale**: Settlement strategy benefits from reasoning across multiple outcome dimensions

### Budget Allocation

- **Input tokens**: ~7,000 per strategy (all components + prompt)
- **Output tokens**: ~1,500 per strategy (range + point + strategy + timing + leverage)
- **Cost**: ~$0.035 per strategy (unmeasured estimate)

### Domain consistency rules

- The recommended settlement range must be bounded (low ≤ high), never inverted
- The settlement point must fall within the recommended range, never outside
- Leverage factors must be concretely named, not generically "leverage exists"

---

## 22. Explanation Agent

### Responsibility

The Explanation Agent **generates natural-language explanations** of the claim's adjudication outcome for the adjuster and, where appropriate, the claimant. It synthesizes the liability assessment, damage profile, coverage determination, fraud indicators, reserve recommendation, settlement strategy, and any reviewer decision into a clear, factual, auditable explanation.

**The Explanation Agent does NOT make decisions** — it only explains decisions already made by the reviewer and human approval gate.

### Contract

**Input**: `ExplanationRequest`

```python
class ExplanationRequest(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    current_state: WorkflowState
    liability: LiabilityAssessmentResult | None = None
    damage: DamageEstimationResult | None = None
    coverage: CoverageDeterminationResult | None = None
    fraud_assessment: FraudAnalysisResult | None = None
    reserve: ReserveSettingResult | None = None
    settlement: SettlementStrategyResult | None = None
    reviewer_decision: ReviewResult | None = None
    human_decision: str | None = None
    explanation_type: Literal["adjuster", "claimant", "audit"] = "adjuster"
```

**Output**: `ExplanationResult`

```python
class ExplanationResult(BaseModel):
    workflow_id: UUID
    claim_id: UUID
    explanation_type: str
    explanation: str
    key_factors: list[str]
    omitted_factors: list[str]
    explanation_confidence: float = Field(ge=0.0, le=1.0)
    schema_version: str = "1.0.0"
```

### Behavior

1. **Receive**: `ExplanationRequest` with the current state, all component analyses, reviewer decision, human decision, and explanation type
2. **Synthesize**: Compose a clear explanation of the outcome, grounded in the component analyses
3. **Tailor**: Adjust tone and detail level for the explanation type (adjuster = detailed and technical; claimant = clear and non-technical; audit = complete and factual)
4. **Identify key factors**: List the most important factors driving the outcome
5. **Identify omitted factors**: List factors that were considered but did not materially affect the outcome
6. **Output**: Structured `ExplanationResult` (Pydantic model)

### Prompt Template

```
You are an explanation specialist. Generate a natural-language explanation of a claim's outcome.

Current State: {current_state}
Liability: {liability or "No liability assessment available"}
Damage: {damage or "No damage profile available"}
Coverage: {coverage or "No coverage determination available"}
Fraud Assessment: {fraud_assessment or "No fraud assessment available"}
Reserve: {reserve or "No reserve recommendation available"}
Settlement: {settlement or "No settlement strategy available"}
Reviewer Decision: {reviewer_decision or "No reviewer decision available"}
Human Decision: {human_decision or "No human decision available"}
Explanation Type: {explanation_type}

Produce:
- A clear, factual explanation of the outcome, tailored to the explanation type
- Key factors driving the outcome
- Omitted factors (considered but not materially affecting)

Output format: JSON matching ExplanationResult schema
Confidence: Estimate explanation confidence (0.0 to 1.0)
```

### Tools

| Tool | Description | Authorization | Cache TTL |
|------|-------------|---------------|-----------|
| *(none — explanation generation is a synthesis task over already-collected analyses; no tool call required)* | | | |

**Rationale**: Explanation generation synthesizes the already-collected analyses into natural language; it never fabricates facts not in the component analyses.

### LLM Provider

- **Provider**: Anthropic
- **Model**: `claude-3-5-sonnet-20241022`
- **Temperature**: 0.2
- **Rationale**: Explanation generation benefits from clear, coherent writing grounded in the evidence

### Budget Allocation

- **Input tokens**: ~8,000 per explanation (all components + decisions + prompt)
- **Output tokens**: ~2,000 per explanation (explanation narrative + key/omitted factors)
- **Cost**: ~$0.040 per explanation (unmeasured estimate)

### Domain consistency rules

- Every factual statement in the explanation must be traceable to a component analysis, never fabricated
- Omitted factors must be concretely named, not generically "other factors"
- The explanation must be internally consistent with the component analyses, never contradict them

---

## Agent Comparison

| Agent | Responsibility | Tools | Decision-Making | Temperature |
|-------|----------------|-------|-----------------|-------------|
| Supervisor | Orchestration, routing, budget enforcement | None | Yes (routing) | 0.0 |
| Extractor | Parse claim documents into structured extraction | document_retrieval | No | 0.0 |
| Translator | Normalize multilingual claim text | None | No | n/a (deterministic) |
| DamageEstimationAgent | Assess damage from documents and evidence | document_retrieval | No | 0.1 |
| WitnessStatementAgent | Process and cross-reference witness statements | document_retrieval | No | 0.1 |
| AccidentReconstructionAgent | Reconstruct accident event sequence | document_retrieval | No | 0.1 |
| CoverageDeterminationAgent | Map coverages to the loss | policy_lookup | No | 0.0 |
| ClaimsHistoryAgent | Retrieve and analyze prior claim history | claim_history_lookup | No | 0.2 |
| RepairCostValidationAgent | Validate repair estimates against market rates | repair_cost_lookup | No | 0.3 |
| LiabilityAssessmentAgent | Recommend fault allocation among parties | policy_lookup | No | 0.3 |
| SubrogationAgent | Identify third-party recovery opportunities | policy_lookup | No | 0.2 |
| MedicalLiensAgent | Detect and quantify medical lien exposure | None | No | 0.2 |
| FraudNetworkAgent | Analyze for organized fraud patterns | claim_history_lookup, fraud_signal_lookup | No | 0.2 |
| FraudAnalystAgent | Independent fraud risk advisory | fraud_signal_lookup, claim_history_lookup | No | 0.2 |
| ComplianceOfficerAgent | Policy compliance advisory | policy_lookup, document_retrieval | No | 0.0 |
| LitigationRiskAgent | Assess likelihood and cost of litigation | None | No | 0.3 |
| ReserveSettingAgent | Recommend case reserve amounts | policy_lookup | No | 0.2 |
| SettlementStrategyAgent | Develop settlement strategy and range | policy_lookup | No | 0.3 |
| ExplanationAgent | Generate natural-language outcome explanations | None | No | 0.2 |
| Reviewer | Evaluate investigation completeness, recommend decision | policy_lookup, document_retrieval, evidence_lookup, repair_cost_lookup | Yes (recommend) | 0.0 |
| Investigator | Gather evidence using typed tool registry | policy_lookup, claim_history_lookup, repair_cost_lookup, fraud_signal_lookup, document_retrieval, evidence_lookup | No | 0.3 |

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

### 5. Supervisor → Policy Lookup (pre-coverage check)

```python
policy_request = PolicyLookupRequest(
    workflow_id=workflow_id,
    policy_id=claim_input.policy_id,
    claim_date=claim_input.incident_date,
)
policy_result, _ = policy_lookup.run(policy_request, ctx)
```

### 6. Supervisor → Damage Estimation (post-extraction, pre-investigation)

```python
damage_request = DamageEstimationRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    documents=claim_input.documents,
    description=claim_input.description,
    incident_date=claim_input.incident_date,
    claim_amount=claim_input.claim_amount,
)
damage_result, _ = damage_estimation.run(damage_request, ctx)
```

### 7. Supervisor → Claims History + Fraud Network (pre-investigation screening)

```python
history_request = ClaimsHistoryRequest(
    workflow_id=workflow_id,
    claimant_name=claim_input.claimant_name,
    policy_id=claim_input.policy_id,
    claim_id=claim_input.claim_id,
)
history_result, _ = claims_history.run(history_request, ctx)

fraud_network_request = FraudNetworkRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    claimant_name=claim_input.claimant_name,
    policy_id=claim_input.policy_id,
    parties=[],
    investigation_result=None,
    claims_history=history_result,
    witness_results=None,
)
fraud_network_result, _ = fraud_network.run(fraud_network_request, ctx)
```

### 8. Supervisor → Repair Cost Validation + Liability Assessment + Coverage Determination (post-investigation)

```python
repair_request = RepairCostValidationRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    damage_description=damage_result.estimated_repair_scope,
    repair_estimate=None,
    geographic_zone="",
    incident_date=claim_input.incident_date,
)
repair_result, _ = repair_cost_validation.run(repair_request, ctx)

liability_request = LiabilityAssessmentRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    reconstruction=accident_result,
    witness_results=witness_result,
    police_report=None,
    policy=policy_result,
    jurisdiction="",
)
liability_result, _ = liability_assessment.run(liability_request, ctx)

coverage_request = CoverageDeterminationRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    policy=policy_result,
    damage=damage_result,
    liability=liability_result,
    claim_type="COLLISION",
    claim_amount=claim_input.claim_amount,
)
coverage_result, _ = coverage_determination.run(coverage_request, ctx)
```

### 9. Supervisor → Medical Liens + Litigation Risk + Reserve Setting + Settlement Strategy (pre-review)

```python
liens_request = MedicalLiensRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    injury_indicators=damage_result.injury_indicators,
    claim_amount=claim_input.claim_amount,
    jurisdiction="",
    claimant_age=None,
)
liens_result, _ = medical_liens.run(liens_request, ctx)

litigation_request = LitigationRiskRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    claim_amount=claim_input.claim_amount,
    jurisdiction="",
    injury_indicators=damage_result.injury_indicators,
    dispute_indicators=[],
    party_count=2,
    claimant_representation="unrepresented",
)
litigation_result, _ = litigation_risk.run(litigation_request, ctx)

reserve_request = ReserveSettingRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    liability=liability_result,
    damage=damage_result,
    coverage=coverage_result,
    fraud_assessment=fraud_advisory,
    litigation_risk=litigation_result,
    claim_amount=claim_input.claim_amount,
    policy_limits={},
)
reserve_result, _ = reserve_setting.run(reserve_request, ctx)

settlement_request = SettlementStrategyRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    liability=liability_result,
    damage=damage_result,
    coverage=coverage_result,
    reserve=reserve_result,
    fraud_assessment=fraud_advisory,
    litigation_risk=litigation_result,
    claim_amount=claim_input.claim_amount,
)
settlement_result, _ = settlement_strategy.run(settlement_request, ctx)
```

### 10. Supervisor → Explanation Agent (post-decision)

```python
explanation_request = ExplanationRequest(
    workflow_id=workflow_id,
    claim_id=claim_input.claim_id,
    current_state=run_ctx.current_snapshot.current_state,
    liability=liability_result,
    damage=damage_result,
    coverage=coverage_result,
    fraud_assessment=fraud_advisory,
    reserve=reserve_result,
    settlement=settlement_result,
    reviewer_decision=review_result,
    human_decision=None,
    explanation_type="adjuster",
)
explanation_result, _ = explanation_agent.run(explanation_request, ctx)
```

---

## Agent Authorization Matrix

| Agent | policy_lookup | claim_history_lookup | repair_cost_lookup | fraud_signal_lookup | document_retrieval | evidence_lookup |
|-------|---------------|----------------------|--------------------|---------------------|--------------------|-----------------|
| Supervisor | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Extractor | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| Translator | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| DamageEstimationAgent | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| WitnessStatementAgent | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| AccidentReconstructionAgent | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| CoverageDeterminationAgent | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| ClaimsHistoryAgent | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| RepairCostValidationAgent | ❌ | ❌ | ✅ | ❌ | ❌ | ❌ |
| LiabilityAssessmentAgent | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| SubrogationAgent | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| MedicalLiensAgent | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| FraudNetworkAgent | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ |
| FraudAnalystAgent | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ |
| ComplianceOfficerAgent | ✅ | ❌ | ❌ | ❌ | ✅ | ❌ |
| LitigationRiskAgent | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| ReserveSettingAgent | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| SettlementStrategyAgent | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| ExplanationAgent | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Reviewer | ✅ | ❌ | ✅ | ❌ | ✅ | ✅ |
| Investigator | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

> **Phase 5 update**: Extractor gains `document_retrieval`; Reviewer gains
> `evidence_lookup`, `policy_lookup`, `repair_cost_lookup` (see
> `docs/tools.md`). Implementation enforces this matrix twice: agent
> `allowed_tools`, then `ToolRegistry` before execution.

**Rationale**:
- **Supervisor**: No tool access (orchestration and budget enforcement only)
- **Extractor**: Document retrieval only (fetch claim documents for extraction)
- **Translator**: No tool access (normalizes multilingual claim text via the translation service, not via tools)
- **DamageEstimationAgent**: Document retrieval only (assess damage from claim documents and evidence)
- **WitnessStatementAgent**: Document retrieval only (process witness statements from documents)
- **AccidentReconstructionAgent**: Document retrieval only (reconstruct accident from documents, statements, police reports)
- **CoverageDeterminationAgent**: Policy lookup only (map coverages to the loss from the verified policy)
- **ClaimsHistoryAgent**: Claim history lookup only (retrieve and analyze prior claim history)
- **RepairCostValidationAgent**: Repair cost lookup only (validate repair estimates against market rates)
- **LiabilityAssessmentAgent**: Policy lookup only (assess fault allocation based on reconstruction, witnesses, policy)
- **SubrogationAgent**: Policy lookup only (identify third-party recovery opportunities from liability and policy)
- **MedicalLiensAgent**: No tool access (detect and quantify medical lien exposure from injury indicators and jurisdiction)
- **FraudNetworkAgent**: Claim history + fraud signal tooling only (analyze organized fraud patterns across relationships)
- **FraudAnalystAgent**: Fraud signal + claim-history tooling only (independent fraud risk advisory); policy, repair-cost and document tools are off-limits
- **ComplianceOfficerAgent**: Policy + document tooling only (policy coverage, exclusions, disclosures); fraud tooling stays with the investigator and fraud analyst
- **LitigationRiskAgent**: No tool access (assess litigation risk from claim characteristics and jurisdiction)
- **ReserveSettingAgent**: Policy lookup only (recommend case reserve amounts from liability, damage, coverage, fraud, litigation analyses)
- **SettlementStrategyAgent**: Policy lookup only (develop settlement strategy and range from all component analyses)
- **ExplanationAgent**: No tool access (generate natural-language explanations from already-collected analyses)
- **Reviewer**: Retrieval + verification tools (documents, evidence, policy, damage estimates); fraud tools stay Investigator-only
- **Investigator**: Full tool access (gather evidence across all six tools); the central evidence-gathering agent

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
