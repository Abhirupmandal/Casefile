<div align="center">

# CASEFILE

**Multi-agent insurance claim adjudication where every decision is budgeted, checkpointed and replayable.**

[![CI](https://github.com/Abhirupmandal/Casefile/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Abhirupmandal/Casefile/actions/workflows/ci.yml)
[![Coverage: 89.5%](https://img.shields.io/badge/coverage-89.5%25-brightgreen.svg)](#quality-gates-)
[![Tests: 1373](https://img.shields.io/badge/tests-1373-brightgreen.svg)](#quality-gates-)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![Types: mypy strict](https://img.shields.io/badge/types-mypy%20strict-informational.svg)](pyproject.toml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Abhirupmandal/Casefile?style=flat-square&logo=github&label=stars)](https://github.com/Abhirupmandal/Casefile/stargazers)
[![Last commit](https://img.shields.io/github/last-commit/Abhirupmandal/Casefile?style=flat-square&label=last%20commit)](https://github.com/Abhirupmandal/Casefile/commits/main)
[![Pull requests](https://img.shields.io/github/issues-pr/Abhirupmandal/Casefile?style=flat-square&label=PRs)](https://github.com/Abhirupmandal/Casefile/pulls)

<br/>

**14 states** · **8 terminal** · **7 budget dimensions** · **6 typed tools** · **45 routes** · **1373 tests** · **89.5% coverage**

<br/>

[![Overview](https://img.shields.io/badge/OVERVIEW-1f2937?style=for-the-badge)](#what-it-does-)
[![Screens](https://img.shields.io/badge/SCREENS-1f2937?style=for-the-badge)](#the-operations-console-)
[![Design](https://img.shields.io/badge/DESIGN-1f2937?style=for-the-badge)](#high-level-design-hld-)
[![Workflow](https://img.shields.io/badge/WORKFLOW-1f2937?style=for-the-badge)](#user-workflow-)
[![Quick%20start](https://img.shields.io/badge/QUICK%20START-1f2937?style=for-the-badge)](#quick-start-)
[![API](https://img.shields.io/badge/API-1f2937?style=for-the-badge)](#http-api-)
[![Gates](https://img.shields.io/badge/GATES-1f2937?style=for-the-badge)](#quality-gates-)

</div>

---

CASEFILE takes a claim from intake to a human-signed decision: documents are
parsed, evidence is gathered through typed read-only tools, a reviewer
recommends approve / reject / rework, and a human approval gate has the final
say. Agents talk to each other only through Pydantic contracts; the workflow
runs under multi-dimensional budgets; every state transition is written to an
append-only checkpoint ledger, so a finished run can be replayed step for step.

It is built for the part of insurance automation that gets audited: not "can a
model produce a recommendation", but "can you prove what happened, bound what it
cost, and show that a human — not the model — signed the decision".

## What it does 🧭

| | Capability | Behaviour |
|---|---|---|
| 🧾 | **Claim intake** | Single claim or catastrophe batch intake, with per-claim workflow runs |
| 🔍 | **Evidence gathering** | Six read-only tools behind one typed registry: authorization, caching, rate limits, provenance |
| ⚖️ | **Adjudication** | Supervisor–worker agents produce a recommendation; rework loops carry written feedback |
| 🖋️ | **Human gate** | Every recommendation queues for an adjuster; only authorized roles can decide |
| 🤝 | **Counter-offers** | Explicit negotiation objects (open → respond → settle / withdraw) rather than free-text replies |
| ⏪ | **Replay** | Checkpoint-derived re-execution that reports divergence, with side effects disabled |
| 🧪 | **Evaluation** | Scripted scenario harness + golden suite that fails the build when a decision drifts |
| 🎓 | **Active learning** | Adjuster feedback captured, PII-sanitised, and exportable as training exemplars |
| 🖥️ | **Operations console** | React console for workflows, approvals, replay, evaluations and health |

## The Operations Console 🖥️

The console is served from the same process as the API (`/console`) and speaks
only to the public REST surface — it holds no privileged side channel.

The interface is a dark operations surface: a navy base with a faint instrument
grid, glass panels, and one neon accent per signal family — violet for actions,
cyan for identifiers, amber for work waiting on a human, green for healthy,
red for failures. Figures are set in tabular monospace so columns line up, and
every KPI and state badge carries a glyph as well as a colour, so hue is never
the only cue. Motion is limited to short fades and switches off under
`prefers-reduced-motion`; every control is keyboard reachable with a visible
focus ring.

The header holds the six screens — Overview, Workflows, Approvals, Replay
Simulator, Evaluations, System Health — on one row, with the pending-approval
count pinned to the Approvals tab, the live `/health` indicator, and the role
selector that demonstrates server-side RBAC. There is no width breakpoint: the
header is one wrapping flex row, so a narrower viewport moves the tool cluster
and then the tab strip onto further rows, and the tabs wrap inside the strip.

Screens below are captured from a real local run (deterministic provider, four
claims sitting in `HUMAN_APPROVAL`).

<table>
<tr>
<td width="50%"><img src="docs/images/console-overview.png" alt="Operations overview: active workflows, pending approvals, budget consumption"></td>
<td width="50%"><img src="docs/images/console-workflows.png" alt="Workflows and claims registry with state, steps, rework and cost"></td>
</tr>
<tr>
<td align="center"><sub><b>Overview</b> — five KPI cards: in-flight runs, pending approvals, completed claims, average cost per run, evaluation pass rate</sub></td>
<td align="center"><sub><b>Workflows</b> — searchable registry with state badges, steps, rework cycles and cost</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/console-workflow-detail.png" alt="Workflow detail: state machine progression and append-only transition log"></td>
<td width="50%"><img src="docs/images/console-approvals.png" alt="Human-in-the-loop approval queue with required role and estimated payout"></td>
</tr>
<tr>
<td align="center"><sub><b>Workflow detail</b> — state progression, append-only transition log, plus agent execution, tool invocation, checkpoint and budget tabs</sub></td>
<td align="center"><sub><b>Approvals</b> — role-aware queue, payout, confidence, deadline</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/console-replay.png" alt="Deterministic replay simulator with side effects disabled"></td>
<td width="50%"><img src="docs/images/console-evaluations.png" alt="Evaluation benchmark with scenario matrix and per-scenario outcomes"></td>
</tr>
<tr>
<td align="center"><sub><b>Replay</b> — re-execute from checkpoints without side effects, with a determinism verdict</sub></td>
<td align="center"><sub><b>Evaluations</b> — 15 recorded scenarios, path accuracy, approval safety, failure containment</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/images/console-health.png" alt="Liveness and dependency readiness probes"></td>
<td width="50%"><sub>Liveness (<code>/health</code>) and dependency readiness (<code>/ready</code>) are surfaced directly in the console so an operator sees storage and checkpoint health before adjudicating.</sub></td>
</tr>
<tr>
<td align="center"><sub><b>System health</b> — process, database, unit-of-work, checkpoint checks</sub></td>
<td></td>
</tr>
</table>

---

## Program flow 🔄

How the program moves one claim from intake to a closed decision, at the level
of modules rather than roles:

```mermaid
flowchart LR
    A["Claim intake<br/>POST /api/v1/claims"] --> B["Supervisor<br/>route + budget pre-flight"]
    B --> C["Extractor<br/>document_retrieval only"]
    C --> D["Investigator<br/>typed tool registry"]
    D --> E["Reviewer<br/>APPROVE / REJECT / REWORK"]
    E -->|REWORK| D
    E --> F["Approval gate<br/>HUMAN_APPROVAL"]
    F --> G["Human decision<br/>APPROVED / REJECTED"]
    B -.-> L[("Checkpoint ledger")]
    C -.-> L
    D -.-> L
    E -.-> L
    F -.-> L
    L --> R["Replay and evaluation"]
```

1. **Intake** — `POST /api/v1/claims` validates the payload, opens a workflow run
   in `RECEIVED`, and hands control to the supervisor. Batch and catastrophe
   intake run the same path once per claim (`workflow/batch.py`).
2. **Pre-flight** — the supervisor checks the budget envelope and writes the
   first checkpoint before invoking any specialist, so a run that cannot afford
   to start terminates cleanly instead of half-executing.
3. **Extract** — the Extractor pulls documents through `document_retrieval`, the
   only tool it may call, and returns a validated `ExtractionResult`; malformed
   model output is retried, not trusted.
4. **Investigate** — the Investigator works the typed tool registry: policy,
   claim history, repair cost, fraud signals, documents, evidence. Authorization
   is checked twice (agent allow-list, then registry), results are cached with
   TTLs, and every call is recorded with its provenance.
5. **Review** — the Reviewer reads both artefacts and returns APPROVE, REJECT or
   REWORK with a confidence score and named gaps; REWORK sends the Investigator
   back with written feedback, bounded by the rework ceiling.
6. **Gate** — an APPROVE recommendation does not pay out. It becomes a
   `HUMAN_APPROVAL` row carrying required role, estimated payout, confidence and
   deadline; only an authorized human decision closes the run.
7. **Persist** — every transition, agent execution, tool invocation and budget
   movement lands in the checkpoint ledger, which is what replay and the audit
   trail read back.
8. **Replay and evaluate** — replay re-executes from a checkpoint with side
   effects disabled and reports divergence; the evaluation harness drives the
   same machinery over scripted scenarios and fails CI on drift.

The CLI (`casefile run`, `casefile serve`, `casefile evaluate`) drives this same
pipeline without the console; see [CLI](#cli-) below.

---

## High-level design (HLD) 🏗️

### System context

```mermaid
flowchart TB
    subgraph clients["Clients"]
        OP["Operations Console<br/>React · served at /console"]
        CLI["casefile CLI"]
        UP["Upstream intake /<br/>policy systems"]
    end

    subgraph edge["API edge"]
        API["FastAPI · /api/v1<br/>14 routers · 45 route handlers"]
        AUTH["AuthN + RBAC<br/>DevAuth · ProductionAuth"]
        MW["Middleware<br/>correlation IDs · rate limits ·<br/>audit · error envelope"]
    end

    subgraph orch["Workflow orchestration"]
        SUP["Supervisor<br/>routing · termination"]
        SM["State machine<br/>14 states · 8 terminal"]
        BUD["Budget governor<br/>7 dimensions"]
        CKPT["Checkpoint ledger<br/>+ deterministic replay"]
        AG["Extractor → Investigator → Reviewer"]
    end

    subgraph domain["Domain services"]
        GATE["Approval gate<br/>+ counter-offers"]
        FRAUD["Fraud signals<br/>+ assessments"]
        EVAL["Evaluation harness<br/>+ active learning"]
        AUDIT["Immutable audit trail"]
    end

    subgraph platform["Platform"]
        TOOLS["Tool registry<br/>6 read-only tools"]
        DB[("SQLite / PostgreSQL<br/>system of record")]
        REDIS[("Redis<br/>cache · rate limits")]
        OTEL["OpenTelemetry<br/>traces · metrics · logs"]
        LLM["LLM providers<br/>pluggable · deterministic in tests"]
    end

    OP --> API
    CLI --> API
    UP --> API
    API --> AUTH --> MW --> SUP
    SUP --> SM
    SUP --> BUD
    SUP --> AG
    AG --> TOOLS
    AG --> LLM
    AG --> GATE
    AG --> FRAUD
    SUP --> CKPT
    CKPT --> DB
    TOOLS --> DB
    BUD --> REDIS
    GATE --> AUDIT
    AUDIT --> DB
    EVAL --> CKPT
    EVAL --> AUDIT
    SUP --> OTEL
    GATE --> OTEL
```

### Layers and their responsibilities

| Layer | Owns | Refuses to do |
|---|---|---|
| **API edge** (`api/`) | Routing, schemas, authn/authz, rate limits, error envelope | Reach into domain logic directly |
| **Service** (`api/service.py`) | Transactions, orchestration of use cases, response assembly | Decide claim outcomes |
| **Workflow** (`workflow/`) | State transitions, routing, budgets, checkpointing, batch execution | Contain domain judgment |
| **Agents** (`agents/`) | Parsing, investigation, recommendation under typed contracts | Call unlisted tools, approve, or write state directly |
| **Domain** (`approval/`, `fraud/`, `evaluation/`, `translation/`) | Policy, human gate, scoring, dataset export | Drive the workflow |
| **Persistence** (`storage/`) | UnitOfWork repositories, SQLAlchemy mappings, migrations | Leak sessions into agents |
| **Platform** (`tools/`, `cache/`, `observability/`) | Typed tool execution, caching, traces, metrics, logs | Hold business rules |

Three rules hold the design together:

1. **Agents never touch state.** They return a validated contract; the workflow
   applies it. A malformed or out-of-contract output is retried within budget,
   then fails the run — it never reaches the database.
2. **The supervisor performs no domain work.** It routes, enforces budgets and
   guarantees termination. Judgment belongs to the specialists.
3. **A human signs the outcome.** The reviewer *recommends*; the approval gate
   *decides*. Nothing in the agent path can write a terminal `APPROVED`.

### Runtime topology

```mermaid
flowchart LR
    subgraph proc["CASEFILE process"]
        UV["uvicorn<br/>FastAPI app"]
        STATIC["Static assets<br/>/console"]
    end
    UV --> DB[("SQLite file<br/>or PostgreSQL")]
    UV -. optional .-> REDIS[("Redis")]
    UV -. spans .-> OTEL["OTel collector<br/>Jaeger / OTLP"]
    UV -. model calls .-> PROVIDERS["LLM providers"]
    UV -. optional .-> PROM["Prometheus scrape<br/>/api/v1/metrics"]
```

SQLite is the default system of record (ADR-011); PostgreSQL is supported for
shared deployments (ADR-003). Redis is optional locally and provides cache and
distributed rate limits (ADR-004). Model providers are pluggable (ADR-005) and
the test suite never touches a real one.

### Data and durability

| Concern | Mechanism |
|---|---|
| Workflow state | `workflow_runs` + append-only transition records |
| Decision trail | Immutable audit events, written in the same transaction as the change |
| Resumability | Checkpoint ledger per step, with replay that reports divergence |
| Cost control | Budget usage persisted per run, checked pre-flight before each invocation |
| Human decisions | `human_approvals` with role requirements, deadlines and override flags |
| Learning signal | `approval_feedback`, PII-sanitised at write time and re-verified at export |

### Design decisions

Architecture Decision Records live in [`docs/adr/`](docs/adr/):
LangGraph orchestration (001), typed Pydantic contracts (002), PostgreSQL (003),
Redis boundaries (004), provider-agnostic LLMs (005), checkpoint replay (006),
budget enforcement (007), OpenTelemetry (008), human approval gate (009),
evaluation strategy (010), SQLite local persistence (011).

---

## User workflow 🧑‍💼

### Roles

| Role | Can | Cannot |
|---|---|---|
| `VIEWER` | Read dashboards, metrics, evaluation results | Touch claims or approvals |
| `OPERATOR` | Submit claims, batch intake, read workflows | Approve or reject |
| `CLAIM_REVIEWER` | Decide queued approvals, file feedback | Export training datasets |
| `SENIOR_REVIEWER` | Same as reviewer, senior queue | Export training datasets |
| `CLAIM_SUPERVISOR` | Export datasets, oversee queues | — |
| `ADMIN` | Full surface, including dataset export | — |

Authorization is enforced server-side on every route; the console's role
selector exists to *demonstrate* that enforcement, not to implement it.

### End-to-end path

```mermaid
sequenceDiagram
    autonumber
    actor C as Claimant / intake system
    actor A as Adjuster
    participant K as Operations Console
    participant API as FastAPI
    participant S as Supervisor
    participant W as Extractor · Investigator · Reviewer
    participant G as Approval gate
    participant L as Checkpoint ledger

    C->>K: Submit claim (policy, incident, documents)
    K->>API: POST /api/v1/claims
    API->>S: Open run (RECEIVED)
    S->>L: Checkpoint + budget pre-flight
    S->>W: EXTRACTION — parse documents
    W->>L: Checkpoint
    S->>W: INVESTIGATION — typed tools only
    W->>L: Checkpoint (tool provenance recorded)
    S->>W: REVIEW — recommend APPROVE / REJECT / REWORK
    alt REWORK
        W-->>S: Feedback + missing evidence
        S->>W: INVESTIGATION again (bounded by max rework)
    end
    W->>G: Recommendation + evidence bundle
    G->>K: Pending approval (role, payout, deadline)
    A->>K: Inspect, replay, read transition log
    A->>G: POST /approvals/{id}/decision
    G->>L: Terminal decision + feedback
    API-->>C: APPROVED / REJECTED with explanation
```

### The adjuster's path, step by step

1. **Overview** — see in-flight work, pending approvals and spend rate
   (`console-overview.png`). A rising approval count with flat spend is the
   normal shape of a healthy queue.
2. **Approve or investigate** — open an approval (`console-approvals.png`). Each
   row carries the required role, estimated payout and confidence, so a reviewer
   sees *why* the case needs a human.
3. **Inspect the run** — the detail view (`console-workflow-detail.png`) shows the
   state progression and the append-only transition log, plus tabs for agent
   executions, tool invocations, checkpoints and budget.
4. **Replay before deciding** — the replay view (`console-replay.png`) re-executes
   from persisted checkpoints with side effects disabled: no payouts, no
   approvals, no live workflow mutation.
5. **Decide and feed back** — the decision is written with the adjuster's
   identity and reason, and a structured feedback record is sanitised and stored
   for active learning.
6. **Escalate or counter** — disputed amounts become counter-offer objects, which
   are negotiated explicitly instead of being hidden in free text.

### Exception paths

| Situation | What the user sees | Terminal state |
|---|---|---|
| Reviewer asks for more evidence | Rework loop with written feedback (max 3) | `REWORK_LOOP` → or `MAX_REWORK_EXCEEDED` |
| Tool failure during investigation | Contained error, run marked failed, no corrupt state | `FAILED` |
| Budget exhausted | Pre-flight rejection, usage visible in the run | `BUDGET_EXHAUSTED` / `MAX_STEPS_EXCEEDED` / `TIMEOUT` |
| Human rejects | Decision recorded with reason and adjuster identity | `REJECTED` |
| Human approves | Payout path unlocked, audit trail closed | `APPROVED` |
| Needs senior judgment | Handed up the role hierarchy | `ESCALATION` |

---

## At a glance 📌

| | | |
|---|---|---|
| 🤖 | **Agents** | Supervisor + Extractor, Investigator, Reviewer, Translator, plus fraud and compliance advisors |
| 🔁 | **State machine** | 14 states, 8 of them terminal, with termination guarantees |
| 🧰 | **Tools** | 6 read-only tools behind one typed registry (authorization, cache, rate limits, provenance) |
| 🌐 | **Surface** | 14 routers / 45 route handlers under `/api/v1`, plus `/health`, `/ready`, `/console` |
| 💸 | **Budgets** | 7 dimensions: input/output/total tokens, cost, steps, wall clock, rework |
| 🧪 | **Evaluation** | 30-case dataset + G01–G15 golden scenarios, checkpoint replay |
| ✅ | **Tests** | 1373 across unit, integration, security and evaluation suites; 89.5% line coverage on that union |

---

## Quick start 🚀

**Prerequisites**: Python 3.11+, Poetry 2.4+, Node 20+ (only for the console dev server), Docker (optional, for Redis and Jaeger).

```bash
git clone https://github.com/Abhirupmandal/Casefile.git
cd Casefile

poetry install
cp .env.example .env          # add provider keys only if you want live model calls
poetry run alembic upgrade head

poetry run casefile healthcheck
poetry run casefile serve --reload   # API on http://127.0.0.1:8000, console at /console
```

Console development (Vite dev server on :3000, proxying the API on :8000):

```bash
cd ui && npm install && npm run dev
```

Redis and Jaeger are optional for local work:

```bash
docker compose up -d redis jaeger   # Jaeger UI: http://localhost:16686
```

Submit a claim and follow it:

```bash
curl -s localhost:8000/api/v1/claims \
  -H 'authorization: Bearer dev-operator-token' \
  -H 'content-type: application/json' -d '{
  "policy_id": "POL-12345", "claimant_name": "Ada Lovelace",
  "incident_date": "2026-09-15", "claim_amount": "12450.00",
  "description": "Rear-end collision at a junction; bumper and boot damage.",
  "documents": ["claim_form.pdf", "police_report.pdf"]
}'
```

Local roles use developer bearer tokens (`dev-operator-token`,
`dev-reviewer-token`, `dev-supervisor-token`, …) supplied by `DevAuthProvider`.
Production auth is selected by environment ([`docs/authentication.md`](docs/authentication.md)).

---

## CLI ⌨️

| Command | Purpose |
|---|---|
| `casefile version` | Version and implementation status |
| `casefile healthcheck --env test` | SQLite / Redis / tracer health with per-service latency |
| `casefile serve --host --port --reload` | REST API + Operations Console |
| `casefile evaluate` | Run the 30-case dataset, write JSON + Markdown reports |
| `casefile evaluate --golden` | Run the G01–G15 golden scenarios |
| `casefile evaluate --scenario CASE-004 -s G03` | Run selected scenarios |
| `casefile process-claim` / `casefile run-evaluation` | Legacy placeholders; use `serve` + `/api/v1/claims` and `evaluate` |

---

## HTTP API 🔌

Routers are mounted under `/api/v1`; the OpenAPI document is served at
`/openapi.json` and explored interactively at `/docs`. Swagger UI is vendored
and served from the same origin (`/swagger-static/*`) with an external
initializer, so it runs under the application's strict Content-Security-Policy
(`script-src 'self'`) and offline. ReDoc is disabled — it is CDN-hosted by
default and would need the same treatment.

<details>
<summary><b>Route map</b> (45 handlers across 14 routers)</summary>

```
POST /api/v1/claims                              submit a claim
GET  /api/v1/claims/{claim_id}/explain           claim decision explanation
POST /api/v1/claims/batch                        batch (catastrophe) intake
GET  /api/v1/claims/batch/{batch_id}/...         status / claims / disaster
POST /api/v1/claims/batch/{batch_id}/retry       retry failed claims
GET,POST /api/v1/claims/{claim_id}/counter-offers list / open
POST /api/v1/claims/{claim_id}/counter-offers/{offer_id}/... respond / withdraw / settle
GET  /api/v1/workflows                           list workflow runs
GET  /api/v1/workflows/{workflow_run_id}         status + budget summary
GET  /api/v1/workflows/{workflow_run_id}/history lifecycle event log
GET  /api/v1/workflows/{workflow_run_id}/explain decision explanation
GET  /api/v1/approvals                           pending human approvals
POST /api/v1/approvals/{approval_id}/decision    approve / reject
GET  /api/v1/approvals/{approval_id}/feedback    adjuster feedback for an approval
POST /api/v1/approvals/{approval_id}/feedback    file structured feedback
GET  /api/v1/workflows/{workflow_run_id}/checkpoints checkpoint metadata
POST /api/v1/workflows/{workflow_run_id}/replay  deterministic replay
GET  /api/v1/workflows/{workflow_run_id}/agents  agent execution telemetry
GET  /api/v1/workflows/{workflow_run_id}/tools   tool invocations + provenance
POST /api/v1/batches                             batch intake (alias of /claims/batch)
GET  /api/v1/batches/{batch_id}/...              status / claims / disaster / retry
GET  /api/v1/evaluations                         evaluation summary
GET  /api/v1/evaluations/cases/{case_id}         per-case evaluation detail
GET  /api/v1/evaluations/active-learning/...     feedback / export / metrics
GET  /api/v1/feedback                            all feedback (reviewer and above)
GET  /api/v1/feedback/export                     sanitised exemplars (supervisor/admin)
GET  /api/v1/feedback/metrics                    agreement + drift metrics
GET  /api/v1/audit                               immutable audit trail
GET  /api/v1/metrics                             operational dashboard metrics
GET  /health, /ready                             liveness / readiness
```

</details>

Errors use one envelope (`code`, `message`, `request_id`, `correlation_id`)
so an operator can trace a failure from the console to the server logs.

---

## Python API 🐍

```python
from decimal import Decimal
from uuid import UUID

from casefile.api.schemas.models import ClaimSubmissionRequest
from casefile.api.service import ApiService

service = ApiService(database_url="sqlite:///./casefile.db")
try:
    ack = service.submit_claim(
        ClaimSubmissionRequest(
            policy_id="POL-12345",
            claimant_name="Ada Lovelace",
            incident_date="2026-09-15",
            claim_amount=Decimal("12450.00"),
            description="Rear-end collision at a junction; bumper and boot damage.",
            documents=["claim_form.pdf", "police_report.pdf"],
        )
    )
    status = service.get_workflow_status(UUID(ack.workflow_run_id))
    usage = status.budget_usage
    print(status.current_state, usage.estimated_cost_usd, usage.total_tokens)
    print(usage.steps_used, "/", usage.max_steps)  # limits are None without an envelope
finally:
    service.close()
```

Agents are synchronous: `agent.run(payload, ctx)` returns
`(contract, AgentExecutionRecord)`. [`AGENTS.md`](AGENTS.md) has the full
contracts, prompts and the per-agent authorization matrix.

---

## Budget enforcement 💸

Pre-flight checks reject an agent invocation *before* it can overshoot, and
exhaustion is a terminal state rather than an exception.

| Dimension | Default limit | Terminal state on exhaustion |
|---|---|---|
| Input tokens | 100,000 | `BUDGET_EXHAUSTED` |
| Output tokens | 20,000 | `BUDGET_EXHAUSTED` |
| Total tokens | 150,000 | `BUDGET_EXHAUSTED` |
| Cost (USD) | $5.00 | `BUDGET_EXHAUSTED` |
| Steps | 50 | `MAX_STEPS_EXCEEDED` |
| Execution time | 30 minutes | `TIMEOUT` |
| Rework cycles | 3 | `MAX_REWORK_EXCEEDED` |

See [`docs/budget-control.md`](docs/budget-control.md).

---

## Evaluation 🧪

```bash
poetry run casefile evaluate            # 30-case dataset → JSON + Markdown reports
poetry run casefile evaluate --golden   # G01–G15 golden scenarios
poetry run python -m casefile.evaluation
```

The harness replays checkpoints and compares outcomes, so a prompt or routing
change that alters a decision surfaces as a scenario failure instead of silent
drift. The last committed run (deterministic provider,
[`docs/evaluation-report.md`](docs/evaluation-report.md)):

| Measure | Result |
|---|---|
| Scenarios | 30 / 30 pass, 0 failed |
| Invariants | 119 / 119 pass |
| Terminal state & path accuracy | 1.00 |
| Replay determinism | 1.00 |
| Mean steps / agent runs / tool calls per claim | 5.77 / 2.90 / 2.00 |
| Mean rework cycles / retries per claim | 0.17 / 0.10 |
| Simulated cost per claim | $0.0006 |

These numbers measure **orchestration conformance** — routing, budgets,
checkpoints, replay, approval safety, failure containment — against a scripted
harness. They are not a model-accuracy claim, and no accuracy figure has been
measured against a labelled adjudication corpus. See
[`docs/evaluation.md`](docs/evaluation.md).

---

## Quality gates ✅

Every gate below runs in CI (`.github/workflows/ci.yml`) on `main`:

```bash
poetry run black --check .
poetry run ruff check .
poetry run mypy src tests          # strict mode, tests included
poetry run pytest tests/unit -m unit
poetry run pytest tests/integration
poetry run pytest tests/security
poetry run pytest tests/evaluation
```

Measured locally on `main` (Windows, Python 3.11.16, deterministic provider; CI
runs the same selections on Ubuntu):

| Suite | Collected | Result |
|---|---|---|
| Unit (`-m unit`) | 1,044 | 1,044 passed |
| Integration | 143 | 141 passed, 2 skipped |
| Security | 162 | 162 passed |
| Evaluation | 24 | 24 passed |
| **All suites** | **1,373** | **1,371 passed, 2 skipped** |
| Line coverage | 15,189 statements | **89.5%** (1,601 missed) |

Local notes:

- The unit suite alone takes about 7 minutes on a laptop; add `--no-cov` while
  iterating, or select a file.
- `tests/conftest.py` installs a network guard that blocks non-localhost sockets,
  so a test that silently reaches the internet fails loudly.
- `poetry run casefile evaluate` fails the process if any scenario regresses.
- Coverage omits tests and migrations; reports go to `htmlcov/` and
  `coverage.xml` and are uploaded as a CI artifact.
- Unit, integration, security and evaluation suites run as separate CI jobs, so
  a security regression fails the build on its own rather than hiding in a
  combined run. The first three each keep their own coverage data file; a
  further job combines them and fails the build under the 85% floor
  (`fail_under` in `pyproject.toml`) measured on that union (89.5% today).
- Every test under `tests/unit/` carries the `unit` marker —
  `tests/unit/conftest.py` applies it during collection, so `-m unit` selects
  the whole directory and a new module there cannot be silently skipped.
- The `ui/` console has its own CI job
  (`npm ci && npm run test:coverage && npm run build`), so a broken console
  fails the build independently of the Python suites. Coverage is measured on
  the shipped views (test files, the Vite bootstrap and type-only modules are
  excluded) and gated at 75% statements / 68% branches / 67% functions / 75%
  lines in `ui/vite.config.ts`, against 83.4% statements and 85.5% lines today.

---

## Security model 🔒

- **Agent-to-tool authorization** is enforced twice: each agent's `allowed_tools`,
  then `ToolRegistry` before execution ([`docs/tools.md`](docs/tools.md)).
- **Prompt injection defense**: external content is quarantined in versioned
  prompts and never concatenated into instructions.
- **LLM output validation**: malformed provider JSON is rejected by Pydantic and
  retried within a bounded budget; it never reaches workflow state.
- **Role-based access** is checked server-side per route, including bulk dataset
  export; the console cannot widen its own privileges.
- **PII handling**: adjuster feedback is sanitised at write time and re-verified
  before any exemplar leaves the system.
- **Audit trail**: an immutable event log backs every decision and approval.
- **Secrets**: loaded from the environment, never logged or echoed in errors.
- **Tokens at rest**: production bearer tokens may be stored as `sha256:` digests
  and are compared in constant time, with a full-scan lookup that removes the
  timing oracle.
- **Credential guessing**: repeated authentication failures lock the client out
  progressively (`429` + `Retry-After`) instead of allowing unlimited attempts;
  the counters live in Redis so every worker honours the same lockout.
- **Cross-site mutations**: state-changing requests from a foreign browser
  origin are refused, and correlation headers are validated before they reach
  logs or responses.
- **Response hardening**: strict CSP, HSTS, COOP/CORP, `no-store` on `/api/`
  payloads, stripped `Server` banner, and an opt-in Host allowlist.
- **Incident visibility**: a bounded, redacted security event stream — shared
  through Redis and mirrored to a JSON-lines sink when configured — records
  authentication failures, lockouts, cross-origin denials and rate limits for
  SIEM forwarding.

Details in [`docs/security.md`](docs/security.md),
[`docs/advanced-security.md`](docs/advanced-security.md) and
[`docs/cybersecurity-concepts.md`](docs/cybersecurity-concepts.md) — the last
maps every control to STRIDE, the OWASP Top 10, NIST CSF 2.0 and MITRE ATT&CK.
Reporting process in [`SECURITY.md`](SECURITY.md).

### Security operations

```bash
poetry run casefile security posture             # audit the loaded config; non-zero on failure
poetry run casefile security posture --strict    # also fail on warnings (CI gate)
poetry run casefile security digest --stdin      # sha256 digest to store instead of a token
poetry run casefile security verify TOKEN --digest sha256:...
poetry run casefile security events --limit 50   # recent events and per-type totals
```

`posture` reads configuration only — no network, no database, no secrets — so it
can gate CI or a release. `events` reads whichever backend the configuration
selects, including the shared Redis stream in a multi-worker deployment.

---

## Not another LLM wrapper 🧠

Giving a model a tool loop is easy. Making the loop safe to run in an insurance
process takes structure. The first table is the short version; the second maps
each risk to the mechanism that answers it — and both are covered by tests and
by the evaluation harness.

| Dimension | A typical LLM demo | CASEFILE |
|---|---|---|
| Tool access | The model decides which function to call | Per-agent allow-list, re-checked by the registry before any tool runs |
| Prompt safety | Claim text concatenated into the prompt | Untrusted content quarantined behind explicit delimiters |
| Output handling | JSON parsed and hoped for | Pydantic validation plus domain consistency checks, with bounded retries |
| Cost | Token count watched after the fact | Seven pre-flight budget dimensions; exhaustion is a terminal state |
| Audit | Logs | Append-only checkpoint ledger, replayable step for step |
| Final decision | The model's recommendation | Human approval gate; the reviewer only *recommends* |

| Risk | Mechanism | Where |
|---|---|---|
| Agents call tools they should not | Per-agent `allowed_tools`, re-checked by `ToolRegistry` before execution | `src/casefile/agents/`, `src/casefile/tools/` |
| External text hijacks the prompt | Untrusted content quarantined in versioned prompt templates, never concatenated into instructions | `src/casefile/agents/prompts.py` |
| Malformed model output reaches state | Provider JSON → Pydantic validation → domain consistency checks, bounded retries | `src/casefile/agents/base.py` |
| A loop burns tokens and dollars | Pre-flight budget check before every invocation across 7 dimensions; exhaustion is a terminal state | `src/casefile/budget/` |
| A run cannot be explained afterwards | Append-only event log, checkpoint ledger, checkpoint-derived replay | `src/casefile/checkpoint/`, `src/casefile/workflow/` |
| The model, not a human, approves | Reviewer only *recommends*; approval gate decides, and counter-offers are negotiated explicitly | `src/casefile/approval/` |

**Tests never touch a real provider.** The whole suite runs on
`DeterministicProvider`; the hosted LangChain adapter is constructed only when a
provider key is configured.

---

## Repository layout 🗂️

```
casefile/
├── src/casefile/
│   ├── agents/          # Supervisor, Extractor, Investigator, Reviewer
│   ├── api/             # FastAPI app, routers, schemas, auth, middleware
│   ├── approval/        # Human approval gate, counter-offers, feedback
│   ├── budget/          # Multi-dimensional budgets and enforcement
│   ├── cache/           # Redis-backed caching, rate limiting
│   ├── checkpoint/      # Checkpoint ledger, resume, deterministic replay
│   ├── evaluation/      # Dataset, golden scenarios, reporters, active learning
│   ├── fraud/           # Fraud signals and assessments
│   ├── models/          # Pydantic contracts, workflow states
│   ├── observability/   # Tracing, metrics, structured logging
│   ├── storage/         # SQLAlchemy models, UnitOfWork repositories, engine
│   ├── tools/           # Typed tool registry (six read-only tools)
│   ├── translation/     # Multilingual claim handling
│   └── workflow/        # Engine, runner, nodes, batch orchestration, hooks
├── tests/               # unit / integration / security / evaluation
├── docs/                # Architecture, ADRs, HLD, per-phase completion reports
├── docs/images/         # Console screenshots used by this README
├── migrations/          # Alembic migrations
├── ui/                  # Operations Console (React + Vite, served at /console)
└── infra/               # Deployment assets
```

---

## Documentation 📚

| Document | Description |
|---|---|
| [`docs/system-overview.md`](docs/system-overview.md) | End-to-end system overview |
| [`docs/architecture.md`](docs/architecture.md) | Component architecture |
| [`docs/agent-architecture.md`](docs/agent-architecture.md) / [`AGENTS.md`](AGENTS.md) | Agent design, contracts, prompts, authorization |
| [`docs/state-machine.md`](docs/state-machine.md) | States, transitions, termination guarantees |
| [`docs/tools.md`](docs/tools.md) | Tool matrix and authorization |
| [`docs/persistence.md`](docs/persistence.md) | Schema and persistence layer |
| [`docs/checkpointing.md`](docs/checkpointing.md) / [`docs/replay.md`](docs/replay.md) | Checkpoints and deterministic replay |
| [`docs/budget-control.md`](docs/budget-control.md) | Budget enforcement |
| [`docs/approval.md`](docs/approval.md) | Human approval gate |
| [`docs/failure-modes.md`](docs/failure-modes.md) / [`docs/failure-injection.md`](docs/failure-injection.md) | Failure taxonomy and injection harness |
| [`docs/observability.md`](docs/observability.md) | Tracing, metrics, logging |
| [`docs/security.md`](docs/security.md) / [`docs/threat-model.md`](docs/threat-model.md) | Security boundaries, threat model |
| [`docs/cybersecurity-concepts.md`](docs/cybersecurity-concepts.md) | Security objectives, design principles, framework mapping (STRIDE, OWASP, NIST CSF, ATT&CK) |
| [`docs/testing.md`](docs/testing.md) | Testing strategy |
| [`docs/deployment.md`](docs/deployment.md) / [`docs/operations-console.md`](docs/operations-console.md) | Deployment and operator console |
| [`docs/roadmap.md`](docs/roadmap.md) | Phase-by-phase roadmap and completion reports |
| [`docs/adr/`](docs/adr/) | Architecture Decision Records (ADR-001 … ADR-011) |

---

## Status 📈

Phases 0–13 are implemented and covered by the gates above: agents and tool
layer, workflow engine and batch orchestration, persistence, checkpoints and
replay, budgets, approval gate with counter-offers, fraud and translation,
observability, evaluation, active learning with PII sanitisation, REST API and
Operations Console — plus Phase 13, the API hardening layer (digest-only tokens,
progressive lockout, security event stream, origin guard, response hardening).
Per-phase evidence is archived in `docs/phase-completion-archive/`; the phase
status is in [`docs/roadmap.md`](docs/roadmap.md).

**Not claimed**: production throughput, latency and cost benchmarks. The
evaluation suite measures correctness under a deterministic provider, not load,
so there is no published latency or throughput figure for this codebase. Fraud
signals are a deterministic weighted heuristic (`DeterministicFraudScorer`),
not a trained classifier.

---

## Contributing 🤝

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Conventional Commits, `pre-commit`
hooks, and the gates above are expected on every PR; CI must be green.

---

## License ⚖️

Apache License 2.0 — see [`LICENSE`](LICENSE).
