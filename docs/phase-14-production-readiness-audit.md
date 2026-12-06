# CASEFILE — Phase 14: Final Production Readiness & Deployment Audit

**Audit date:** 2026-12-06
**Repository:** `https://github.com/Abhirupmandal/Casefile.git` (public, default branch `main`)
**Audited commit:** `b671119e588b104490d452eee11d3e87901529a4`
**Mode:** strictly read-only. No source, test, configuration or infrastructure file was modified; no dependency was installed or upgraded; no commit, push, reset, clean or stash was performed; no cloud resource was provisioned; no external service was contacted with CASEFILE code. The only artifact created is this report.

---

## 1. Executive summary

CASEFILE is a genuinely substantial, well-engineered claim-orchestration codebase. The feature scope described by Phases 0–13 is real: the state machine, budgets, checkpoints, approvals, counter-offers, fraud, translation, explainability, batch orchestration, evaluation harness, REST API and operations console all exist as typed Python with strict typing, format/lint gates that pass, and 1,371 passing tests on this machine. The financial safety boundaries the audit was asked to verify are enforced in code, not merely documented: agents cannot reach `APPROVED`, partial approvals are capped against the authoritative claim amount, counter-offers are capped at three, and settlement requires a human role with separation of duties.

It is **not** production-ready, and the gap is not "more features". It is the production *platform* around the code:

1. **CI is currently red on `main`.** Run #102 fails `Unit Tests` and `Dependency Vulnerabilities`; the coverage gate is skipped as a result. The unit failure is a real, reproducible test defect (a clock-ordering bug that only manifests on Linux), introduced into CI's selection when all 1,044 unit tests began running.
2. **The persistence layer has only ever been exercised on SQLite.** No test, in any suite, runs against PostgreSQL, which is the database `docs/deployment.md` names for production. Decimal, JSON, timezone, constraint-race and locking semantics are therefore unverified for the production dialect.
3. **Cross-replica correctness is not implemented for idempotency.** `IdempotencyStore` is an in-process dictionary with no TTL; two API replicas can accept the same claim twice, and the store grows without bound. Rate limiting and the auth lockout *are* Redis-backed, with documented degradation.
4. **No production infrastructure exists.** `infra/` and `scripts/` are empty; there is no Terraform, Kubernetes, ECS or Helm; no reverse proxy or TLS termination; the only "production" compose file runs SQLite on a Docker volume, one uvicorn worker, and a Jaeger all-in-one container.
5. **There is no operational envelope**: no dashboards, no alerts, no SLOs, no load test, no runbook, no backup/restore or DR drill, no data-retention or erasure policy, no third-party penetration test.

**Verdict: C. NOT PRODUCTION READY.** See §18.

---

## 2. Audit methodology

- Every claim was checked against files in the working tree, not against README, roadmap checkboxes, completion reports or `AGENTS.md`. Where documentation and code disagreed, the code is reported and the discrepancy is logged (§6, §17).
- Static evidence: `git` metadata, GitHub REST API (unauthenticated), repository file reads with `read_files`, targeted `code_search`/`grep`, and directory inventories.
- Dynamic evidence: the four test suites were executed exactly as CI selects them, each writing its own coverage data file into the OS temp directory (never the repository). Quality gates were executed as CI runs them (`black --check .`, `ruff check .`, `mypy src tests`, `poetry check`).
- Coverage union was produced with `coverage combine` over the four per-suite data files, then `coverage report`. All artifacts were written outside the repository; `git status` was empty before and after the audit.
- Runtime context: Windows 11 host, Python 3.11.16, `.venv` from `poetry.lock`, Poetry 2.4.3 — i.e. a *different OS* from CI's `ubuntu-latest`. That difference is itself evidence used in §5 and §12.

---

## 3. Repository and Git baseline

| Item | Verified value |
|---|---|
| Branch | `main` |
| HEAD | `b671119` — `docs: bring README, roadmap and audit in line with the repository` |
| Working tree | Clean (`git status --porcelain` produced zero lines at start and end of audit) |
| Upstream | `main...origin/main` in sync |
| Remote | `origin  https://github.com/Abhirupmandal/Casefile.git` (GitHub only; **no GitLab remote, no `.gitlab-ci.yml`**) |
| Repository visibility | Public (`private: false`, `visibility: public`), not archived |
| Tracked files | 412 |
| Tags | 0 (`git tag --list` empty) |
| Releases | 0 (`GET /releases` returns an empty array) |
| Stashes | 0 |
| Branches | `main`, local `fix/dev-deps-pr5`, 10 `origin/dependabot/*` branches |
| Worktrees | One, at `E:/Projects/CASEFILE` |
| Ignored artifacts present | `dist/`, `htmlcov/`, `node_modules/`, `casefile.db`, `casefile_test.db`, `runner.db` (all git-ignored; not part of the tree) |
| Branch protection | **NOT VERIFIED** — `GET /branches/main/protection` returns `401` without an authenticated token |

Recent history (12 commits) is conventional-commit style and consistent with the documented work: `b671119`, `f6f7d4d`, `09ab08d`, `bdaee0f`, `e850612`, `38d1996`, `33d7581`, `9bdfc2d`, `0d29b98`, `d0e926b`, `5f8c95e`, `5b8d5b4`.

**Release/versioning position:** the package version is `0.1.0` (`pyproject.toml`, echoed in the FastAPI app `version="0.1.0"`). There is no tag, no release, no changelog and no release workflow, so the project has **no released artifact**: what exists is a repository that builds a wheel and a container.

---

## 4. Roadmap verification (Phases 0–13)

Method: for each phase, the claimed capability was checked against (a) source modules, (b) contracts/models, (c) migrations where the phase is stateful, (d) tests, and (e) whether those tests pass in this audit. A phase is only "verified" here if the artifacts exist *and* execute.

| Phase | Claimed status | Implementation verified | Tests verified | Outstanding gaps |
|---|---|---|---|---|
| 0 · Architecture & Design | ✅ Complete | Yes — `docs/architecture.md`, `docs/state-machine.md`, `docs/agent-contracts.md`, 11 ADRs in `docs/adr/` | n/a (documentation phase) | `AGENTS.md` describes a 22-agent panel that does not exist (§6.1) |
| 1 · Foundation & Infrastructure | ✅ Complete | Yes — `src/casefile/config.py`, `models/`, `storage/`, `persistence/`, `checkpoint/`, migrations 0001–0003 | Yes — unit suite passes | SQLite-only; no Postgres path executed anywhere |
| 2 · Agent Implementation | ✅ Complete | Yes — `SupervisorAgent`, `ExtractorAgent`, `InvestigatorAgent`, `ReviewerAgent`, `BaseAgent`, `LLMProvider` protocol, `DeterministicProvider`, key-gated `LangChainProviderAdapter`, versioned prompts in `agents/prompts.py` | Yes | The hosted adapter is never exercised by any test (no key, by design) |
| 3 · Budget Enforcement & Termination | ✅ Complete | Yes — `src/casefile/budget/` (6 modules: envelope, engine, usage, pricing, reservations), terminal-state latch in `storage/repositories.py` | Yes | Pricing table is hardcoded, so ceilings drift from vendor reality |
| 4 · Checkpoint & Replay | ✅ Complete | Yes — `src/casefile/checkpoint/` (7 modules incl. ledger with `IntegrityError` race handling), `api/routes/replay.py` | Yes | Race semantics proven on SQLite unique constraints only |
| 5 · Evaluation & Testing | ✅ Complete | Yes — `src/casefile/evaluation/` (16 modules: dataset, runner, assertions, metrics, reporter, baseline) | Yes — 24 evaluation tests pass | Measures workflow/cost/assertion outcomes, **not** agreement with human adjusters; no accuracy gate |
| 6 · Observability | ✅ Complete | Yes — `src/casefile/observability/` (8 modules: context, sanitize, tracer, meters, spans, provider, bridge) | Yes | No dashboards, no alerts, no Prometheus scrape config |
| 7 · Security & Compliance | ✅ Complete | Yes — `src/casefile/api/` (auth, security, middleware, errors), 20 security test modules | Yes — 162 security tests pass | Production config does not *require* digest tokens; rate-limit identity can fall back to a client header |
| 8 · Production Hardening | ✅ Complete | Partly — `Dockerfile`, `docker-compose.prod.yml`, failure/recovery docs (`docs/failure-modes.md`, `docs/failure-engineering.md`) | Indirect (failure-path tests) | No cloud infra; docs claim graceful shutdown "allows in-flight workflows to reach checkpoints" but the lifespan only disposes the engine |
| 9 · Real Tool Integration | ⚠️ "COMPLETE" in roadmap heading | Partly — 5 client protocols + 5 generic HTTP adapters + resilient HTTP client + fakes; **no vendor mapping, no live connection** | Yes, against fakes and mock transports | `external_services` config is defined but never read; `create_default_registry` receives no clients by default |
| 10 · Human Approval UI | ✅ Complete | Yes — `ui/` React console (12 test files) with coverage floors 75/68/67/75 enforced in `ui/vite.config.ts` | Yes in CI job; not re-run in this audit (no `npm ci`; see §17) | No accessibility or end-to-end browser test |
| 11 · Optimization & Scaling | ✅ Complete | Partly — parallel tool execution, caching, low-risk fast-track triage (`workflow/auto_approval.py`) | Yes | No load test, no autoscaling, no latency/throughput figure anywhere |
| 12 · Advanced Features (12.1–12.6) | ✅ Complete | Yes — fraud (`fraud/`), translation (`translation/`), counter-offers (`approval/counter_offer_service.py`), explainability (`workflow/explainability.py`), batch (`workflow/batch.py`), active learning (`evaluation/active_learning.py`) | Yes | Fraud scoring is a deterministic weighted heuristic, not a trained model (correctly disclosed in README) |
| 13 · API Advanced Hardening | ✅ Complete | Yes — digest helpers, constant-time full-scan lookup, progressive lockout, Redis-shared security state, origin guard, request-ID validation, `TrustedHostMiddleware`, CSP/security headers, `secops` posture + CLI | Yes — `tests/security/test_advanced_hardening.py` (25 tests) and 19 other security modules pass | Enforcement is opt-in via config; production validation does not require digests; no external review |

Kernel artefacts that support the matrix: 13 Alembic migrations (`migrations/versions/0001…0012`), 38 documents in `docs/`, 21 files in `docs/phase-completion-archive/`, 11 ADRs, 45 REST routes, 6 typed tools.

**Consequence for "development complete":** all *feature* phases have implementation and passing tests. Phase 9's roadmap heading says COMPLETE while the same document's `Remaining work` table says no vendor is connected — internally inconsistent, and the table is the accurate statement.

---

## 5. Test and quality gate results

### 5.1 Collection

```
poetry run pytest --collect-only -q --no-cov -p no:cacheprovider
→ 1373 tests collected in 9.22s (exit 0)
```

This matches the README badge (`1373`) and the roadmap.

### 5.2 Execution (this machine, Python 3.11.16, Windows)

| Suite | Command (CI-equivalent selection) | Result | Wall time |
|---|---|---|---|
| Unit | `pytest tests/unit` (all marked `unit` via `tests/unit/conftest.py`) | **1044 passed** | 460.39 s |
| Integration | `pytest tests/integration` | **141 passed, 2 skipped** | 116.16 s |
| Security | `pytest tests/security` | **162 passed** | 327.86 s |
| Evaluation | `pytest tests/evaluation` | **24 passed** | 111.33 s |
| **Total** | | **1,371 passed, 2 skipped, 0 failed, 0 xfail/xpass** | ~16 min |

- The 2 skips are in `tests/integration/test_infrastructure.py`, which skips when Redis or Jaeger is not reachable. Docker was stopped on this host, so live-infrastructure integration remains **NOT VERIFIED** (CI skips them too: no service containers are defined in `.github/workflows/ci.yml`).
- No test failed locally. That is *not* the same as "CI is green" — see §5.5 and §12.

### 5.3 Coverage (union, measured)

```
COVERAGE_FILE=<temp> pytest <suite> --cov=casefile  (per suite)
COVERAGE_FILE=<temp> coverage combine <unit> <integration> <security> <evaluation>
COVERAGE_FILE=<temp> coverage report --precision=2
→ TOTAL 15189 statements, 1568 missed, 89.68%
```

Scope: `source = ["src/casefile"]` with `omit = tests, __pycache__, migrations` (`pyproject.toml` `[tool.coverage.run]`). This is genuine **union coverage across suites**, not a single run.

Discrepancy: README/pyproject cite **89.5%** on the three-suite union (unit + integration + security); this audit's four-suite union is 89.68%. The documented figure is consistent with the smaller union and is not inflated. The CI gate itself combines **only three** suites — the evaluation job uploads its data file but the `coverage` job downloads and combines unit, integration and security only (`ci.yml`, `Combine suites and enforce floor`). `fail_under = 85` in `[tool.coverage.report]`.

### 5.4 Static analysis (exact scope)

| Gate | Command | Result |
|---|---|---|
| Formatting | `poetry run black --check .` | **274 files would be left unchanged** (exit 0) |
| Lint | `poetry run ruff check .` | **All checks passed** (exit 0) |
| Types | `poetry run mypy src tests` | **Success: no issues found in 261 source files** (exit 0), strict mode |
| Packaging | `poetry check` | exit 0, with deprecation warnings (`[tool.poetry.license]`, `[tool.poetry.authors]`, `[tool.poetry.scripts]`) |

Note on the "160 source files" figure in older summaries: the strict mypy run covers **261 files** (`src` + `tests`), which is what CI executes.

### 5.5 The CI discrepancy that matters

CI run **#102** (`b671119`) is **failing**:

- `Unit Tests` — failed in **1m 36 s** (step "Run unit tests with coverage" 1m 18 s) against a 25-minute timeout.
- `Dependency Vulnerabilities` — failed in 21 s (`pip-audit`).
- `Coverage Gate` — skipped (depends on the unit job).
- Green: Code Quality 30 s, Integration 1 m 09 s, Security 55 s, Evaluation 58 s, Bandit 23 s, Frontend 38 s.

The failure is reproducible off-CI: under WSL Ubuntu 24.04 / Python 3.12.3 with the same selector, **1 failed, 1,040 passed**:

```
FAILED tests/unit/test_active_learning.py::TestActiveLearningExporterAndDrift::test_drift_analyzer_calculates_agreement_and_drift
ValidationError: decided_at cannot precede requested_at
```

Root cause: the fixture passes `decided_at=datetime.now(UTC)` while `HumanApproval.requested_at` defaults to `_utcnow()` microseconds later, and `src/casefile/models/domain.py:731` rejects `decided_at < requested_at`. Windows' coarse clock makes the two stamps identical (measured: `requested_at − decided_at = 0.0 µs`, five consecutive constructions); Linux' microsecond clock makes `decided_at` strictly earlier. The same job was green at `09ab08d` (run #92) and red at `f6f7d4d` (run #101) and `b671119` (run #102) — exactly the commits that brought the previously deselected 415 tests into CI.

**Reported as a test defect, not a product defect:** the model's invariant is correct; the test constructs an approval that was decided before it was requested.

---

## 6. Architecture findings

### 6.1 Documentation overclaim (governance risk)

`AGENTS.md` "Implementation Status (Phases 4–12)" claims "the Supervisor orchestrator plus a panel of 22 typed specialist agents" in `src/casefile/agents/`. The tree contains:

- Agent classes (13 total, including wrappers): `SupervisorAgent`, `ExtractorAgent`, `InvestigatorAgent`, `ReviewerAgent`, `FraudAnalystAgent`, `ComplianceOfficerAgent`, `TranslatorAgent`/`TranslationAgent`, plus `BaseAgent`, `RecordedAgent`, `ReplayAgent`, `SqlAgent`.
- `AgentType` (`src/casefile/models/domain.py:80`) has exactly 8 members: `SUPERVISOR, EXTRACTOR, INVESTIGATOR, REVIEWER, FRAUD_ANALYST, COMPLIANCE_OFFICER, TRANSLATOR, HUMAN, SYSTEM`.
- No class, contract or test anywhere mentions `DamageEstimationAgent`, `WitnessStatementAgent`, `CoverageDeterminationAgent`, `MedicalLiensAgent`, `PolicyLookupAgent`, `ClaimsHistoryAgent`, `RepairCostValidationAgent`, `LiabilityAssessmentAgent`, `SubrogationAgent`, `ReserveSettingAgent`, `SettlementStrategyAgent`, `FraudNetworkAgent`, `LitigationRiskAgent`, `ReconciliationAgent` or `ExplanationAgent`.

The roadmap (Phase 2) and README correctly describe four core agents plus the Phase 12 additions. `AGENTS.md` therefore describes an aspirational panel as implemented. This does not affect runtime safety, but it is exactly the kind of overclaim this audit was asked to catch, and it will mislead any engineer or reviewer who trusts it.

### 6.2 Layering and typing — good

- Strict mypy over `src` and `tests`, 261 files, zero errors.
- Frozen/Pydantic-validated contracts throughout (`models/contracts.py`, `models/domain.py`), explicit `Money`/`Decimal` for currency.
- Tool access is mediated by a typed registry with per-agent `allowed_tools` and a re-check at execution time (`tools/registry.py`, `tools/authorization.py`).
- Agents return typed `AgentExecutionRecord`s; the supervisor does no domain logic.

### 6.3 Failure isolation and retries

- Provider failures map to typed `ProviderError`s; workflow retries are bounded; budget pre-flight can terminate a run rather than overrun it.
- Telemetry is explicitly outside business transactions and cannot fail a workflow (`observability/tracer.py` null-span degradation).
- Checkpoint/ledger code treats `IntegrityError` as "another worker won the race" rather than as corruption (`checkpoint/ledger.py:43-60`).

### 6.4 Concurrency and distributed state

| Concern | Implementation | Assessment |
|---|---|---|
| Rate limiting | `InMemoryRateLimiter` and `RedisRateLimiter` with transactional pipeline; falls back to per-process limiting if Redis errors (`api/rate_limit.py:99-141`) | Acceptable, but limits multiply by worker count during a Redis outage |
| Auth lockout / security events | `build_security_state(...)` selects Redis-backed shared state; production config **refuses** `memory` backend (`config.py:385-390`) | Good fail-closed design |
| Idempotency | `IdempotencyStore` — a `threading.Lock` around a `dict`, no TTL, no eviction, process-local (`api/idempotency.py:45-96`) | **Production defect**: duplicates across replicas; unbounded memory growth |
| Approval races | Terminal approval statuses are immutable; settlement checks status and authoritative amount | Good single-DB behaviour; multi-replica behaviour inherits the database |

### 6.5 Lifecycle, health, shutdown

- `/health` is a pure liveness probe; `/ready` re-opens the SQLite file and runs `PRAGMA schema_version` (`src/casefile/health.py`, `api/routes/health.py`).
- Readiness does **not** include Redis, the security state backend, or the tool/vendor dependencies.
- Graceful shutdown disposes the engine in the lifespan handler (`app.py`, `app_lifespan`). `docs/deployment.md` §5.2 claims shutdown "allows in-flight claim workflows to reach state machine checkpoints" — the code does not drain in-flight work; it closes the service. **Documentation overclaim.**
- Minor doc drift: `docs/deployment.md` §3 says readiness verifies "SQL SELECT 1"; the code verifies `PRAGMA schema_version`.

### 6.6 Sensitive-data handling

- A `Sanitizer` strips credentials, tokens, SSNs, card numbers and documents from telemetry (`observability/sanitize.py`), with an attribute deny-list and 256-character cap.
- Active-learning feedback is PII-scrubbed at write time and re-verified at export (`evaluation/active_learning.py`), with export restricted to `CLAIM_SUPERVISOR`/`ADMIN`.
- Client addresses are hashed for correlation (`api/security.py:96-101`), not stored raw.

---

## 7. Financial safety and insurance workflow security

Every invariant below was checked in source, and where a test exists, it ran green in §5.

| Invariant | Evidence | Status |
|---|---|---|
| AI agents cannot approve a claim | Transition table: `(REVIEW, REVIEW_APPROVED) → HUMAN_APPROVAL` with `requires_human_approval=True` (`workflow/transitions.py:133-135`); supervisor routes approval states to `WAIT_FOR_HUMAN` (`workflow/supervisor.py:91-95`); `apply_human_decision` rejects agent/system actors (`workflow/runner.py:952-960`) | **VERIFIED** |
| AI cannot settle or initiate payout | Settlement is a separate, role-gated service call (`approval/counter_offer_service.py:620-645`); no agent code path writes a settlement or calls a payment provider | **VERIFIED** |
| Human authorization enforced server-side | Production auth resolves tokens → `Principal` with role permissions at the boundary; Dev provider refuses to run when `CASEFILE_ENV=production` (`api/auth.py`) | **VERIFIED** |
| Separation of duties | `settle_offer` rejects a claimant authorizing their own settlement (`counter_offer_service.py:680`); roles map to distinct permission sets | **VERIFIED** |
| Claim amount authoritative | `approval/service.py:401-426` reads the claim row, rejects missing/non-positive amounts, and rejects `approved_amount > authoritative_amount` | **VERIFIED** |
| Partial approval ≤ claim | Same validator, plus model-level check in `approval/model.py:294-310` | **VERIFIED** |
| Decimal precision | `Money`/`Decimal` throughout; cost/usage arithmetic in `budget/` uses `Decimal` with quantisation | **VERIFIED** |
| Counter-offer cap of exactly three | `MAX_COUNTER_OFFERS_PER_CLAIM = 3` (`counter_offer_service.py:54`), enforced at creation (`:248-251`) | **VERIFIED** |
| Claimant acceptance does not auto-settle | Acceptance moves the offer to `ACCEPTED`; payout requires a separate `settle_offer` with an insurer-side role and amount check | **VERIFIED** |
| Duplicate/concurrent approvals safe | Terminal states immutable; settlement validates status; DB unique constraints turn races into `IntegrityError` handled as "loser" — **on one database** | **PARTIALLY VERIFIED** (see §6.4 idempotency) |
| Fraud assessed at the right point | Fraud analyst runs inside the investigation/review path; HIGH/CRITICAL forces `fraud_signals_detected` and human scrutiny (`runner.py:1538-1543`, `1583-1591`) | **VERIFIED** |
| Fraud flags cannot bypass human scrutiny | Same code path; `requires_human_scrutiny` short-circuits fast-track | **VERIFIED** |
| Fraud provider failure is safe | Tool failures map to typed errors and are recorded; the workflow continues with evidence gaps rather than inventing signals | **VERIFIED in code**, failure-injection coverage partial |
| Fraud intel not exposed to claimants | Agent/tool telemetry routes are role-gated; explanations are advisory and labelled | **PARTIALLY VERIFIED** (no claimant-facing surface exists to test) |
| Translation failures safe | Typed taxonomy (`TIMEOUT`, `PROVIDER_UNAVAILABLE`, `AMBIGUOUS_LANGUAGE`, `UNSUPPORTED_LANGUAGE`, `EMPTY_CONTENT`) mapped to `AgentError`; claim proceeds on original text and extractor fails closed | **VERIFIED** |
| Original evidence immutable / provenance | `TranslationService` computes independent SHA-256 for source and target and never overwrites the original (`translation/service.py:66-80`) | **VERIFIED** |
| Untrusted translated text cannot override instructions | Versioned prompts with untrusted-content quarantine (`agents/prompts.py`) | **VERIFIED in design**, no adversarial prompt-injection test corpus |
| Explanations labelled and non-mutating | `workflow/explainability.py` documents and enforces advisory-only behaviour with explicit disclaimers; counterfactuals are hypothetical | **VERIFIED** |
| Evidence citations traceable | Explainability consumes recorded evidence/transitions | **VERIFIED** |
| Batch isolation | Per-claim results recorded independently; batch totals are aggregates, not approvals (`workflow/batch.py`) | **VERIFIED** |
| Batch retry/resume does not duplicate execution | Batch checkpoints per claim; replay is deterministic | **PARTIALLY VERIFIED** (no cross-replica batch coordination) |

**No critical financial-authorization vulnerability was found in the code as written.** The material financial risks are operational: duplicate submissions across replicas (idempotency), and single-file SQLite durability under real volume (§9).

---

## 8. Phase 13 — advanced API security

| Control | Evidence | Verdict |
|---|---|---|
| Digest-only bearer storage | `digest_token` / `is_token_digest` produce and validate `sha256:<64 hex>` (`api/security.py:52-62`) | **Implemented, not enforced** — plaintext entries are still accepted ("legacy configuration", `tokens_equal` docstring) and `validate_production` does not require digests |
| Constant-time verification | `hmac`-style compare in `tokens_equal`, and `lookup_token` compares **every** configured entry with no early exit (`api/security.py:65-93`) | **VERIFIED** |
| Progressive lockout | `auth_failure_threshold/window/cap` drive a doubling lockout with `Retry-After`; shared through Redis | **VERIFIED** (tests in `tests/security/test_shared_security_state.py`) |
| Redis-backed cross-worker lockout | `build_security_state(backend=...)`; production rejects `memory` (`config.py:385-390`); degradation emits `security.state_degraded` | **VERIFIED** |
| Cross-origin mutation guard | `OriginGuardMiddleware` on unsafe methods | **VERIFIED** |
| Request/correlation ID validation | `^[A-Za-z0-9._:-]{1,64}$` in middleware; rejects injection | **VERIFIED** |
| TrustedHostMiddleware | Applied when `enforce_allowed_hosts`; required in production | **VERIFIED** |
| CSP and security headers | `SecurityHeadersMiddleware` outermost; CSP, HSTS, COOP/CORP, `nosniff`, `no-store` on `/api/` | **VERIFIED** |
| Posture CLI | `casefile security posture|digest|verify|events` (`cli.py:206-320`); `src/casefile/secops/posture.py` emits PASS/WARN/FAIL per control | **VERIFIED** |
| Lockout bypass through malformed identifiers | Lockout keys on the client fingerprint; but the **rate limiter** falls back to the client-supplied `X-Principal-Id` header when no authenticated principal is attached (`api/rate_limit.py:162-176`) | **RISK** — authenticated routes are unaffected (principal comes from `request.state`), but unauthenticated mutations can vary this header to multiply their quota |
| Tokens not logged | `Sanitizer` deny-list plus explicit credential stripping in log paths | **VERIFIED in code**; no log-scanning test |
| Redis failure behaviour | Lockout/events degrade to per-process and record the degradation; rate limiter degrades to in-process | **VERIFIED-safe, degraded** |

---

## 9. Real vendor integration status

| Integration | Protocol | Concrete adapter | Credentials configured | Live connection | Status |
|---|---|---|---|---|---|
| Insurance carrier / policy service | `PolicyServiceClient` (`tools/adapters/protocols.py:10`) | `HttpPolicyServiceClient` (`tools/adapters/http_client.py:141`) + `FakePolicyServiceClient` | No | No | Adapter exists; **unused in production paths** |
| Claim history service | `ClaimsHistoryServiceClient` (`:18`) | `HttpClaimsHistoryServiceClient` (`:163`) + fake | No | No | Same |
| Repair cost / damage estimate | `RepairCostServiceClient` (`:26`) | `HttpRepairCostServiceClient` + fake | No | No | Same |
| Fraud database / scoring | `FraudScoringServiceClient` (`:34`) | `HttpFraudScoringServiceClient` (`:211`) + fake, plus local `DeterministicFraudScorer` | No | No | Same |
| Document storage | `DocumentStorageServiceClient` (`:42`) | `HttpDocumentStorageServiceClient` + fake | No | No | Same |
| Translation provider | `TranslationServiceClientProtocol` (`translation/protocols.py`) | `translation/fake.py` | No | No | **Fake only** |
| LLM providers | `LLMProvider` protocol | `LangChainProviderAdapter` (OpenAI/Anthropic), key-gated | No | No | Real adapter exists, never executed in tests |
| External evidence verification | — | — | — | — | **NOT IMPLEMENTED** |

Decisive evidence that these are not wired in: `create_default_registry(...)` (`tools/__init__.py:80-97`) accepts client arguments and passes `None` when not supplied; the only production construction site (`api/service.py:217`) supplies no clients, so **the running API resolves policy/history/repair/fraud/documents from `tools/fixtures.py` (`DEFAULT_STORE`/`FixtureStore`)**. `ExternalServicesConfig` is declared in `config.py:354` and read **nowhere**. `Http*ServiceClient` classes are instantiated only in `tests/unit/test_phase9_acceptance.py`.

**Work needed to go live:** vendor schema mapping per client (the HTTP adapters are generic, not vendor-shaped), credential injection from a secret store, endpoint/timeout/retry configuration, contract tests against vendor sandboxes, failure-mode and rate-limit handling per vendor, and a translation provider implementation replacing `translation/fake.py`.

---

## 10. Cloud deployment and infrastructure

**Maturity ladder:**

1. **Locally executable — VERIFIED.** `poetry run uvicorn casefile.api.app:app`; SQLite; dev auth gated by `CASEFILE_ALLOW_DEV_AUTH`.
2. **Containerized — VERIFIED (by inspection, not by build).** Multi-stage `Dockerfile`: node:20-alpine frontend builder, python:3.11-slim runtime, non-root `casefile` UID 10001, `HEALTHCHECK` on `/health`, `CMD uvicorn … --workers 1`.
3. **Production-container-ready — PARTIALLY.** The image is sound in shape (non-root, pinned deps, healthcheck) but: Poetry pin inside the image is **1.8.3** while CI uses **2.4.3**; the database is a SQLite file on a volume; single uvicorn worker; no process manager, no graceful drain.
4. **Cloud-deployable — NOT IMPLEMENTED.** `infra/` and `scripts/` are empty. No Terraform (`**/*.tf` = 0), no Kubernetes/Helm/ECS manifests, no ALB/ingress, no TLS/certificate configuration, no managed database, no managed Redis, no secret manager integration, no autoscaling, no network policy.
5. **Actually deployed — NOT VERIFIED / no evidence.** No deployment workflow, no environment URLs, no release artifact.
6. **Operationally monitored in production — NOT IMPLEMENTED.**

`docker-compose.prod.yml` is production-*like* only: `CASEFILE_DATABASE_URL=sqlite:///./data/casefile.db` on a named volume, Redis 7.4 with **no authentication or persistence policy**, Jaeger all-in-one as the "collector", no reverse proxy. `docs/deployment.md` is honest that this is local production-like usage, but it also recommends `postgresql+psycopg2://` as a production option that no test exercises.

---

## 11. Observability, dashboards and alerting

| Capability | Evidence | Status |
|---|---|---|
| Trace context propagation (workflow → agent → tool → persistence) | `observability/context.py`, `spans.py` (10 span constants), `tracer.py` | **VERIFIED** |
| Agent-level and tool-level spans | Instrumented in `agents/base.py`, `tools/registry.py` | **VERIFIED** |
| Fraud / translation telemetry | `observability/spans.py:276` translation attributes; fraud metrics via bridge | **VERIFIED** |
| Budget/cost telemetry | `casefile.cost_usd`, `budget_consumed_*` attributes; pricing engine | **VERIFIED** |
| Error/failure metrics | 16-instrument catalog in `meters.py` | **VERIFIED** |
| Privacy sanitisation of span attributes | Deny-list + 256-char cap + integration privacy sweep test | **VERIFIED** |
| Queue/batch metrics | Workflow/hook counters only; no queue exists | **PARTIAL** |
| Database health | `/ready` opens SQLite and reads schema version | **VERIFIED (SQLite only)** |
| Redis health | `check_redis` in `health.py`, used by the health CLI; **not** part of `/ready` | **PARTIAL** |
| Liveness/readiness | `/health`, `/ready` | **VERIFIED** |
| Prometheus scrape endpoint / config | "reserved in config" only; no `prometheus.yml`, no exporter wiring | **NOT IMPLEMENTED** |
| Dashboards | No Grafana/Datadog/JSON dashboard files anywhere | **NOT IMPLEMENTED** |
| Alerts / on-call rotation | No rules, no PagerDuty/Opsgenie config | **NOT IMPLEMENTED** |
| SLOs | Roadmap success metrics (10k workflows/h, P95 < 8 min, 99.9% availability) are targets with no measurement | **NOT IMPLEMENTED** |

There is a `/api/v1/metrics` route for the operations console, but it is an in-process snapshot for the UI, not a scrapeable time-series backend.

---

## 12. Load testing and scalability

- **No load-test artifact exists.** A repository-wide search for locust/k6/artillery/vegeta/wrk/JMeter matches only files inside `.venv`.
- No benchmark results, no latency percentiles, no throughput measurement, no saturation or backpressure test. README correctly refuses to claim any.
- Connection handling: SQLAlchemy engine with a pool for the SQLite URL; `engine.dispose()` on shutdown. Redis has per-call timeouts (1–2 s) and a rate-limiter fallback.
- Worker concurrency: one uvicorn worker in the container; batch orchestration is in-process (thread pool), not queue-backed, so scale-out means running independent replicas against a shared database — which SQLite cannot support and which idempotency does not coordinate (§6.4).
- **Safe benchmark plan (to be executed only in an isolated environment):** Postgres 16 + Redis 7 with `k6`; profiles P1 (single claim submission, 1–50 VU), P2 (approval queue read/write mix), P3 (50/500/5,000-claim batch), P4 (sustained 1 h soak at target throughput); record p50/p95/p99 per endpoint, error rate, DB connection saturation, Redis ops/s, cost per claim from the budget ledger; fail thresholds at p95 > 2 s for intake, error rate > 1%, and any budget latch caused by saturation rather than policy.

---

## 13. CI/CD and release management

**What CI does** (`.github/workflows/ci.yml`, single workflow, `permissions: contents: read`):

- Triggers: push/PR to `main` and `develop`, plus manual dispatch; concurrency cancels superseded runs.
- `quality`: black, ruff, mypy (`src tests`) — 20 min timeout.
- `test` (Unit): all of `tests/unit`, then `tests/unit/test_packaging.py`, coverage XML + artifact — 25 min timeout.
- `integration`, `security`, `evaluation`: path-selector suites, each with its own `COVERAGE_FILE`, each uploading data artifacts.
- `coverage`: combines **unit + integration + security** and enforces `fail_under = 85` (evaluation data is uploaded but not combined).
- `pip_audit`, `bandit` (HTML artifact), `frontend` (npm ci, `npm audit --audit-level=high`, vitest coverage with thresholds, build).
- No `needs:` gating on the audit/bandit/frontend jobs other than `quality`; a red dependency job does not stop tests, which is why the tree is "mostly green with one permanent red".

**What CI does not do:** no build artifact publication, no container build/push, no environment separation (no staging/production), no deployment approval, no rollback, no release tagging, no changelog, no SBOM, no CodeQL/Semgrep, no secret scanning, no signing/provenance.

**Current status:** `main` at `b671119` is **red** (#102): Unit Tests failure + Dependency Vulnerabilities failure, coverage gate skipped. Dependency updates are Dependabot-driven (weekly, pip/actions/npm, grouped), with ~12 open PRs and at least one long-lived advisory backlog.

---

## 14. Operational readiness

| Artifact | Present? | Evidence |
|---|---|---|
| Incident response runbook | **No** | No `runbook`/`on-call`/`incident` procedure document; `docs/failure-modes.md` is analysis, not procedure |
| Database backup & restore procedure | **No** | No backup scripts, no `pg_dump`/`sqlite3 .backup` procedure, no restore drill |
| Disaster recovery plan | **No** | Only prose in `docs/deployment.md` §6 about checkpoint replay |
| Security incident procedure | **Partial** | `SECURITY.md` gives private reporting; no triage/containment runbook, no SLA ("best-effort", "no paid security team") |
| Vendor outage procedure | **No** | Typed errors exist; no operational playbook |
| Redis outage procedure | **Partial** | Code degrades and records `security.state_degraded`; no written procedure |
| Token rotation procedure | **Partial** | `casefile security digest|verify` exist; no rotation runbook |
| Monitoring/alert response | **No** | No alerts to respond to |
| Data retention & deletion policy | **No** | Repository-wide search: no retention, purge, erasure or GDPR/CCPA handling for claim data. The only PII machinery is for active-learning exports |
| Audit log retention | **Partial** | Bounded in-memory buffer + optional file sink; doc says it must be forwarded to a collector |
| Production rollback instructions | **No** | None |
| Cost/usage operational reporting | **Partial** | Budget ledger and `/api/v1/metrics` exist; no reporting procedure |
| Penetration test | **No** | No third-party report; `docs/github-security-check.md` is a pre-push credential scan, not a pen test |
| Deployment guide | **Yes** | `docs/deployment.md` (local production-like Compose only) |

---

## 15. Production readiness scorecard

| Category | Status | Evidence | Severity of gaps |
|---|---|---|---|
| Core architecture | **VERIFIED** | Typed layers, strict mypy (261 files), transactional repositories, immutable transitions | Low: single-process assumptions |
| Roadmap completion | **PARTIALLY VERIFIED** | Phases 0–8 and 10–13 have implementation + passing tests; Phase 9 adapters exist but no vendor is connected; `AGENTS.md` overstates the agent panel | Medium: documentation integrity |
| Test quality | **PARTIALLY VERIFIED** | 1,371 passed / 2 skipped locally, 89.68% union coverage, clean gates; **CI red** on a Linux-only clock defect; 2 infra skips; no live-service tests | High: the gate does not currently gate |
| Financial safeguards | **VERIFIED** (single-DB) | Human-only approval transitions, amount caps, 3-offer limit, SoD on settlement, fraud→human scrutiny | Medium: cross-replica idempotency |
| Security hardening | **PARTIALLY VERIFIED** | Digest helpers, constant-time full scan, lockout, origin guard, CSP/HSTS, posture CLI; digest not mandatory; rate-limit identity fallback; no external review | Medium |
| Vendor integrations | **NOT IMPLEMENTED** | Protocols/HTTP adapters/fakes only; registry uses fixtures; `external_services` unused | Critical for a real carrier |
| Cloud infrastructure | **NOT IMPLEMENTED** | Empty `infra/`, `scripts/`; no IaC, no proxy/TLS, SQLite in Compose | Critical |
| Observability | **PARTIALLY VERIFIED** | OTel traces/metrics to Jaeger, sanitised; no dashboards, alerts, SLOs, Prometheus scrape | High |
| Load and scalability | **NOT IMPLEMENTED** | No load tooling or benchmark; single worker; SQLite | High |
| CI/CD | **PARTIALLY VERIFIED** | Full test/lint/security jobs and a coverage gate; **currently failing**; no deploy/release/rollback | High |
| Disaster recovery | **NOT IMPLEMENTED** | No backup/restore, no RPO/RTO, no drill | Critical (data) |
| Operational runbooks | **NOT IMPLEMENTED** | No runbooks, on-call or escalation | High |
| External security assessment | **NOT IMPLEMENTED** | No third-party penetration test | High |

### Milestone status (kept separate)

1. **Development complete — YES** for the documented feature scope; production integration work is out of scope of the roadmap by its own admission.
2. **Feature complete — YES** for Phases 0–13 as written; the 22-agent panel in `AGENTS.md` is not part of the delivered feature set.
3. **Technically deployable — YES, locally**: a working container and a healthy API on SQLite with fixture-backed tools.
4. **Production-ready — NO.** Red CI, SQLite-only persistence, single-replica idempotency, no vendor integrations, no infrastructure, no observability envelope, no DR, no runbooks, no external review.
5. **Production-deployed — NO.** No deployment exists.

---

## 16. Prioritised remediation roadmap

Complexity is engineering effort, not calendar time. Each milestone ends at an independent verification gate.

### P0 — blockers (security, financial or data integrity)

**P0-1. Restore a green, meaningful CI signal.**
- Problem: `main` fails Unit Tests and Dependency Vulnerabilities; the coverage gate is skipped.
- Evidence: run #102; `tests/unit/test_active_learning.py:261` vs `src/casefile/models/domain.py:731`; `pip-audit` red across `certifi`, `filelock`, `langchain-*`, `langgraph*`, `multidict`, `opentelemetry-api`.
- Fix: give the fixtures an explicit `requested_at` earlier than `decided_at`; then either complete the LangChain 1.x migration or adopt a documented, owned, time-boxed advisory allowlist so the job is meaningful again.
- Deps: none. Acceptance: CI run on `main` fully green; a deliberately broken test fails the run.
- Tests: the two suites in CI plus an intentional-red smoke check. Complexity: S. No external access.

**P0-2. Exercise and support PostgreSQL as the production database.**
- Problem: every test in every suite uses SQLite; production guidance names Postgres.
- Evidence: repository-wide search — all `database_url` usages are `sqlite://`.
- Fix: add a Postgres service to CI for the integration + persistence suites; run migrations up/down on Postgres; fix dialect issues (JSON/JSONB, `DateTime(timezone=True)`, `Decimal`, constraint error codes, isolation).
- Deps: CI service container. Acceptance: persistence, checkpoint, approval and budget suites pass on Postgres; migrations reversible. Tests: the existing suites parameterised by dialect. Complexity: M. No cloud access needed (service container).

**P0-3. Make idempotency durable, shared and bounded.**
- Problem: `IdempotencyStore` is an in-memory dict with no TTL (`api/idempotency.py:45-96`); two replicas can double-accept a claim; memory grows without limit.
- Fix: Redis- or DB-backed store keyed by `(scope, key)` with request-hash conflict detection and a TTL matched to the business window; keep the in-memory implementation for tests only.
- Deps: P0-2 for the DB variant. Acceptance: two API instances (or two workers) return the same cached response for a repeated key, and 409 for a conflicting payload; expired keys are re-executable. Tests: new concurrency test with two clients. Complexity: M.

**P0-4. Backup, restore and integrity for claim data.**
- Problem: no backup/restore path or drill; SQLite on a Docker volume is a single point of loss.
- Fix: managed/Postgres backups with PITR, documented restore procedure, a scheduled restore drill, and an integrity check in readiness.
- Deps: P0-2 and cloud access. Acceptance: documented RPO/RTO; restore drill reconstructed from backup in a staging environment. Complexity: M (S once infra exists). Requires cloud access + human sign-off.

### P1 — required before any production deployment

**P1-1. Connect at least the policy and claim-history vendors** (or an internal system of record). Fix the unused `ExternalServicesConfig`, wire `Http*ServiceClient` in `api/service.py`, add vendor schema mapping, credential injection from a secret manager, sandbox contract tests. Complexity: L. Requires vendor credentials and sandbox access.

**P1-2. Cloud infrastructure as code**: container registry, ECS/EKS (or equivalent), ALB + TLS, managed Postgres and Redis with auth, secret manager, autoscaling policy, network segmentation. Complexity: L. Requires cloud account and human approval.

**P1-3. Dashboards, alerts and SLOs** for the metrics already emitted: workflow success/failure, approval latency, budget latches, tool failure rate, DB/Redis saturation; paging on burn. Complexity: M. Requires an observability backend decision.

**P1-4. Load test and capacity envelope** per §12, with published p95 numbers and a documented saturation point. Complexity: M.

**P1-5. Data retention, export and erasure** for claim PII (retention schedule by claim state, legal hold, deletion job, audit of deletions). Complexity: M. Requires legal/policy input.

**P1-6. Runbooks**: incident, vendor outage, Redis outage, token rotation, rollback, on-call escalation. Complexity: S–M. Requires operational ownership.

**P1-7. Harden the remaining security edges**: require `sha256:` digests in production config; remove the client-supplied `X-Principal-Id` fallback from rate-limit identity (or scope it to unauthenticated, separately limited endpoints); add secret scanning, CodeQL/Semgrep, SBOM and signed provenance to CI. Complexity: S–M.

**P1-8. Drain in-flight work on shutdown** and align `docs/deployment.md` with the code (checkpoint drain, readiness content). Complexity: S.

**P1-9. Third-party penetration test** of API + console, with findings triaged to closure. Complexity: external.

**P1-10. Accuracy gate on a labelled corpus**: precision/recall/agreement-with-adjuster thresholds wired into the evaluation job, so prompt/provider changes cannot silently degrade decisions. Complexity: M. Requires labelled data.

### P2 — important operational/scalability improvements

- OpenAPI contract snapshot + breaking-change check in CI (currently only a smoke test that `/openapi.json` serves).
- Real-browser E2E for the approval flow plus axe accessibility checks on the console.
- Clock policy for tests (frozen time) and a nightly repeated-run job to catch flakes of the class that broke CI.
- Money invariants as property tests (liability sums to 100%, deductibles, no negative payouts, rounding).
- Pricing table with effective dates and fail-closed handling for unknown models.
- Multi-tenancy/carrier scoping decision (there is no `carrier_id`/`org_id` anywhere; "tenant isolation" today only stops one claimant reading another's batch).
- Correct `AGENTS.md` to describe the six implemented specialist agents and label the rest as specification.
- Python 3.12/3.13 CI matrix.
- Structured operational metrics for queue/batch (currently counters only).

### P3 — future enhancement

- Prompt optimisation, model A/B tests, cost/latency tuning against the published baseline.
- Fine-tuning from active-learning exemplars (explicitly out of scope today).
- Trained fraud classifier to replace the deterministic heuristic.
- Multi-region active/active.

**Suggested sequencing:** M0 = P0-1 → gate: green CI. M1 = P0-2 + P0-3 → gate: Postgres suites + two-replica idempotency test. M2 = P0-4 + P1-5 + P1-6 → gate: restore drill + retention job under test. M3 = P1-1 → gate: sandbox contract tests for two vendors. M4 = P1-2 + P1-3 + P1-8 → gate: staging deployment with dashboards and a passing readiness/rollback rehearsal. M5 = P1-4 + P1-10 → gate: published load results and an accuracy threshold. M6 = P1-7 + P1-9 → gate: pen-test findings closed.

---

## 17. Exact commands and results (appendix)

All test/coverage artifacts were written to the OS temp directory; the repository was never written to.

```bash
# Baseline
git rev-parse --abbrev-ref HEAD                  # main
git rev-parse HEAD                               # b671119e588b104490d452eee11d3e87901529a4
git status --porcelain --branch                  # ## main...origin/main   (no file lines)
git remote -v                                    # origin https://github.com/Abhirupmandal/Casefile.git
git tag --list | wc -l                           # 0
git stash list | wc -l                           # 0
git ls-files | wc -l                             # 412

# Quality gates (CI-equivalent)
poetry check                                     # exit 0 (3 deprecation warnings)
poetry run black --check .                       # 274 files unchanged, exit 0
poetry run ruff check .                          # All checks passed, exit 0
poetry run mypy src tests                        # Success: no issues in 261 files, exit 0

# Collection
poetry run pytest --collect-only -q --no-cov -p no:cacheprovider
# 1373 tests collected in 9.22s

# Suites (each with COVERAGE_FILE outside the repo)
pytest tests/unit       --cov=casefile ...   # 1044 passed in 460.39s
pytest tests/integration --cov=casefile ...  # 141 passed, 2 skipped in 116.16s
pytest tests/security   --cov=casefile ...   # 162 passed in 327.86s
pytest tests/evaluation --cov=casefile ...   # 24 passed in 111.33s

# Union coverage
coverage combine <unit> <integration> <security> <evaluation>
coverage report --precision=2
# TOTAL 15189 statements, 1568 missed, 89.68%

# GitHub state (unauthenticated)
GET /repos/Abhirupmandal/Casefile            # 200, public, default_branch main
GET /repos/.../releases                      # 200, 0 releases
GET /repos/.../branches/main/protection      # 401 (requires auth) → NOT VERIFIED
GET /repos/.../actions/runs?per_page=1       # run 47594363278, b671119, conclusion failure
```

CI job outcomes for run #102 (via the Actions jobs API): Code Quality success 30 s; Unit Tests **failure** 96 s; Integration Tests success 69 s; Security Tests success 55 s; Evaluation Tests success 58 s; Security Lint success 23 s; Frontend success 38 s; Dependency Vulnerabilities **failure** 21 s; Coverage Gate skipped.

---

## 18. Limitations and unverified claims

1. **CI logs are not readable anonymously.** GitHub requires sign-in to view job logs and returns `403 Must have admin rights` on the job-log API. The unit-test failure was therefore reproduced locally under WSL Ubuntu 24.04 (Python 3.12.3) rather than read from the CI console; the test name and exception are identical to the reproduced failure, but the exact CI stack trace was not observed.
2. **Branch protection, required reviewers and merge policy**: `GET /branches/main/protection` returned `401`. NOT VERIFIED.
3. **Docker image not built or run** during this audit (Docker daemon stopped; building would write to the daemon and is out of read-only scope). Container behaviour is assessed by inspection only.
4. **Frontend tests not executed**: `npm ci` would install dependencies, which the audit rules forbid. UI results are taken from the last CI run (last known green) and from `ui/vite.config.ts` thresholds.
5. **Live infrastructure integration tests are skipped** (2 skips) because Redis/Jaeger were not running; CI also skips them.
6. **Coverage**: the union was computed across all four suites (89.68%). The documented 89.5% figure uses the three-suite union the CI gate enforces; it could not be recombined separately after `coverage combine` consumed the inputs, so the exact three-suite number was not recomputed.
7. **Vendor behaviour**: no vendor sandbox was contacted, by rule. All integration statements are structural.
8. **Performance**: no numbers exist and none were invented; no load test was run.
9. **Host difference**: local runs are Windows/Python 3.11.16; CI is Linux/Python 3.11. That difference is itself a finding (§5.5), not a defect of the measurement.
10. **`AGENTS.md`** is treated as a project specification with an inaccurate status paragraph; the roadmap and README were treated as claims to verify, not as evidence.

---

## 19. Final verdict

**C. NOT PRODUCTION READY.**

The codebase is development-complete and feature-complete for its documented scope, and it is technically deployable in a local container with fixture-backed vendors. Mandatory production requirements remain incomplete or unverified: CI is red on `main`, the production database dialect is untested, cross-replica idempotency is unimplemented, no vendor integration is live, there is no cloud infrastructure, no dashboards or alerts, no load evidence, no backup/restore or DR, no retention/erasure policy for claim PII, no runbooks, and no external security assessment.

**Not conditionally production-ready either:** at least one P0 (the red gate) is an active blocker, and the data-integrity items (Postgres semantics, idempotency, backup/restore) are prerequisites rather than conditions that could be waived for a limited launch.

---

### Final safety verification

- `git status --porcelain` at the end of the audit: **only this report is new**; no tracked file was modified.
- No `git add`, `commit`, `push`, `reset`, `clean`, `stash`, `checkout` or branch operation was performed.
- No dependency was installed or upgraded in the project environment; no `.env` or secret was read, written or printed; no external service was contacted with project credentials.
- No database was written to; the connection artifacts present (`casefile.db`, `casefile_test.db`, `runner.db`) predate the audit and are git-ignored.
- Only permitted artifact created: `docs/phase-14-production-readiness-audit.md`.
