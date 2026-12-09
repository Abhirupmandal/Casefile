# CASEFILE REST API Specification (Phase 7)

## Overview

The CASEFILE REST API provides an observable, operator-facing application boundary for the Multi-Agent Insurance Claim Orchestration Platform. It exposes claim submission, state machine inspection, agent/tool execution visibility, durable checkpoint inspection, safe deterministic simulation replay, human-in-the-loop approval decisioning, and evaluation benchmark results.

All business endpoints are versioned under the `/api/v1` namespace. Health and readiness probes are exposed as unversioned root probes for orchestration infrastructure.

---

## API Contract Table

| Method | Endpoint | Authorized Roles | Purpose | Idempotent | Rate Limit |
|---|---|---|---|---|---|
| `GET` | `/health` | Public | Application liveness probe | N/A | None |
| `GET` | `/ready` | Public | Dependency readiness probe (DB, storage) | N/A | None |
| `POST` | `/api/v1/claims` | `OPERATOR`, `ADMIN` | Submit and execute claim workflow | Yes (`Idempotency-Key`) | 60/min |
| `GET` | `/api/v1/workflows` | `VIEWER` and above | List workflow summaries with state filter | N/A | None |
| `GET` | `/api/v1/workflows/{id}` | `VIEWER` and above | Retrieve sanitized operational status | N/A | None |
| `GET` | `/api/v1/workflows/{id}/history` | `VIEWER` and above | Append-only state transition audit trail | N/A | None |
| `GET` | `/api/v1/workflows/{id}/agents` | `OPERATOR`, `ADMIN` | Specialist agent execution telemetry | N/A | None |
| `GET` | `/api/v1/workflows/{id}/tools` | `OPERATOR`, `ADMIN` | Sanitized external tool invocation log | N/A | None |
| `GET` | `/api/v1/workflows/{id}/checkpoints`| `OPERATOR`, `ADMIN` | Durable checkpoint metadata and hashes | N/A | None |
| `POST` | `/api/v1/workflows/{id}/replay` | `OPERATOR`, `ADMIN` | Trigger safe deterministic simulation replay | Yes (`Idempotency-Key`) | 10/min |
| `GET` | `/api/v1/approvals` | `CLAIM_REVIEWER` and above | Human-in-the-loop approval queue | N/A | None |
| `GET` | `/api/v1/approvals/{id}` | `CLAIM_REVIEWER` and above | Retrieve specific approval item details | N/A | None |
| `POST` | `/api/v1/approvals/{id}/decision` | `CLAIM_REVIEWER` and above | Submit authoritative adjudication decision | Yes (`Idempotency-Key`) | 30/min |
| `GET` | `/api/v1/evaluations` | `VIEWER` and above | Phase 6 benchmark results & 22 metrics | N/A | None |
| `GET` | `/api/v1/evaluations/cases` | `VIEWER` and above | List all 30 evaluation scenarios | N/A | None |
| `GET` | `/api/v1/evaluations/cases/{id}`| `VIEWER` and above | Specific evaluation scenario details | N/A | None |
| `GET` | `/api/v1/audit` | `ADMIN` | Chronological immutable system audit events | N/A | None |
| `GET` | `/api/v1/metrics` | `VIEWER` and above | Real-time console operational KPIs | N/A | None |

---

## Idempotency & Concurrency Control

Mutation endpoints (`POST /api/v1/claims`, `POST /api/v1/approvals/{id}/decision`, `POST /api/v1/workflows/{id}/replay`) support the standard `Idempotency-Key` header:
- **Identical Key + Identical Payload**: Returns the cached response immediately without re-executing the operation.
- **Identical Key + Conflicting Payload**: Returns structured `HTTP 409 Conflict` (`IDEMPOTENCY_CONFLICT`).

Claims are retained for `idempotency.ttl_hours` (default 72h) and then deleted by a
periodic sweep of the `idempotency_ledger` (`idempotency.prune_interval_seconds`,
default hourly; `created_at` is indexed for it). A key older than the window is
claimable again, so a retry after retention is a new request rather than a replay.
On Postgres the sweep takes a fixed advisory lock, so with several replicas only
one deletes per interval and the others return at once instead of queueing behind
the same `DELETE`. The lock is released by the sweep's own commit.
Deletes run in bounded chunks (`batch_size`, default 1000 rows per statement)
inside that one locked transaction, and a sweep stops after `max_rows`
(default 10000). A large backlog (a long outage, a disabled sweep) therefore
drains over the next intervals instead of deleting millions of rows in one
burst.
The sweep is observable through the `casefile.idempotency.replays`,
`casefile.idempotency.conflicts` (labelled by `reason`),
`casefile.idempotency.pruned` (labelled by `replica`) and
`casefile.idempotency.prune_sweeps` counters. Each sweep attempt counts one
`prune_sweeps` sample with `outcome` = `ok` (this replica ran the sweep, even
if it found nothing to delete), `skipped` (another replica held the lock) or
`failed` (the sweep raised), and the `replica` that ran it. The replica
is `CASEFILE_REPLICA_ID`, or the host name when that variable is unset.
`casefile.idempotency.ledger_rows` and
`casefile.idempotency.ledger_oldest_age_seconds` are gauges sampled by each
sweep: they show that the ledger stays bounded and that its oldest claim is
inside the window.

---

## Rate Limiting Abstraction

The API implements a sliding-window rate limiter (`RateLimiter` protocol / `InMemoryRateLimiter`).
- Keyed by client IP or authenticated `principal_id` + HTTP method + route path.
- When exhausted, returns `HTTP 429 Too Many Requests` with a standard `Retry-After` header.
- Rejection occurs before domain service invocation and never corrupts state machine or storage records.

---

## Workflow Status Budget Fields

`GET /api/v1/workflows/{id}` returns `budget_usage` next to the workflow state:

| Field | Type | Meaning |
|---|---|---|
| `input_tokens`, `output_tokens`, `total_tokens` | integer | Usage from the latest durable budget snapshot; `0` when the run has no snapshot |
| `estimated_cost_usd` | decimal | Priced cost of the model calls actually recorded, `0.0000` when nothing priced was recorded — never a placeholder estimate |
| `max_cost_usd` | decimal or `null` | Cost ceiling from the run's immutable `run_budget_envelopes` row |
| `max_steps` | integer or `null` | Step ceiling from that same envelope |
| `steps_used` | integer | Workflow steps consumed so far |
| `usage_source` | `metered`, `synthetic` or `unrecorded` | Provenance of the token counts: `synthetic` means the deterministic stand-in produced them and no provider metered them |

`max_cost_usd` and `max_steps` are `null` when the run has no recorded envelope (for example a row created before Phase 8, or a run started outside `ApiService`). Clients must render `null` as "unknown" — not as `0`, and not as a built-in default.

API-submitted claims run deterministic agent doubles, so their token counts are derived from payload size (four characters per token) rather than reported by a provider. They are labelled `usage_source: "synthetic"` and cost `0.0000`; treat them as reproducible accounting proxies, not as metered usage.

`GET /api/v1/evaluations` reports only the results recorded in `evaluation-report.json`: one case per recorded result, no padding to a fixed scenario count, and `total_cases` equal to the number of recorded results. Rates come from the report's `metrics` block, or are derived from the recorded statuses when absent (`pass_rate`), and are `null` when there is nothing to report.

Evaluation costs follow the same rule. `GET /api/v1/evaluations` reads `cost_usd` per case and `estimated_cost_per_claim` from the report; when a value is absent, the field is `null` and `GET /api/v1/metrics` reports `average_cost_usd: null`. Nothing substitutes a placeholder rate.

The report is read from the API process's working directory, falling back to the repository root. It is a local run artifact and is excluded from version control, so a fresh clone or a CI run that never executed the harness reports `total_cases: 0` — an empty result, not a baseline. Generate one with `python -m casefile.evaluation` (or `casefile evaluate --golden`) before relying on the endpoint.

`GET /api/v1/metrics` aggregates recorded state only:

| Field | Type | Measurement |
|---|---|---|
| `average_duration_seconds` | float or `null` | Mean wall-clock time of finished runs, from `started_at` to `completed_at` (falling back to the last update when a run has no completion timestamp); `null` when no run has finished |
| `system_health` | `healthy` or `unhealthy` | Persistence reachability measured during the request with the same SQLite probe `/ready` uses; it is not a whole-system claim, and cache/tracing health stays with `/ready` and `casefile healthcheck` |
| `average_cost_usd` | float or `null` | Recorded evaluation cost per claim; `null` when the report records none |
| `evaluation_pass_rate` | float or `null` | Recorded or status-derived evaluation pass rate; `null` without a report |

`GET /api/v1/workflows/{id}/agents` applies the same labelling per execution: each `tokens_summary` carries `usage_source` (`metered`, `synthetic`, or `unrecorded` when the execution recorded no provider), resolved from that execution's provider.

Submitting a claim through `POST /api/v1/claims` captures one envelope per run, enforces it while the workflow executes and writes a budget snapshot when the run finishes, so status reports the limits that run was actually held to.

---

## Uniform Error Response Format

All API errors return a strict JSON payload without stack traces or leaked secrets:

```json
{
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "Principal with role 'VIEWER' is not authorized for this operation",
    "request_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
    "correlation_id": "c1f2b3a4-d5e6-4f7a-8b9c-0d1e2f3a4b5c",
    "details": {}
  }
}
```
