# Phase 15: CI Reliability Remediation Report

## Initial Repository Baseline

- **Current branch**: `main`
- **HEAD**: `11d9954ff7615c98e2a58f6d2405d2a1acdf5aea`
- **Configured remote**: `origin https://github.com/Abhirupmandal/Casefile.git`
- **Working-tree status**: modified tracked files plus untracked audit report
- **Existing untracked audit report**: `docs/phase-14-production-readiness-audit.md` (preserved intact)
- **Current CI workflow files**: `.github/workflows/ci.yml`
- **Dependency lockfile**: `poetry.lock`
- **Dependency configuration**: `pyproject.toml`

## Task 1: Linux Timing Failure Diagnosis and Fix

### Root Cause

The `test_drift_analyzer_calculates_agreement_and_drift` test failed because two
independently sampled `datetime.now(UTC)` values were compared: the fixture's
`decided_at` could be captured with finer resolution than the model default used
for `requested_at`, so on Linux the `decided_at cannot precede requested_at`
invariant fired. Windows' coarser clock hid the race.

### Fix Applied

- Commit `b733a12` made the test deterministic by sampling one `decided_at = datetime.now(UTC)`
  and deriving `requested_at = decided_at - timedelta(minutes=5)`
- Model timestamp invariants remain enforced (`decided_at >= requested_at`); no
  sleep, tolerance or assertion was added or removed
- Test remains meaningful: it still asserts explicit ordering

### Files Changed

- `tests/unit/test_active_learning.py`: no further change required (deterministic since `b733a12`)

## Task 2: Dependency Vulnerability Diagnosis and Fix

### Root Cause

`pip-audit` failed on vulnerable `opentelemetry` packages:

- **Package**: `opentelemetry-api` 1.44.0
- **Vulnerabilities**:
  - CVE-2026-114603 (GHSA-xcq7-p3pf-p88h): ReDoS in `TraceState.from_header`, fixed in 1.45.1
  - CVE-2026-126360 (GHSA-mf5v-w3w3-f6cg): ReDoS in `TraceContextTextMapPropagator.extract`, fixed in 1.45.2
- **Severity**: Medium (DoS via ReDoS)

### Fix Applied

- Upgraded `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp` from `^1.44.0` to `^1.46.1`
- Removed obsolete `opentelemetry-instrumentation 0.65b0` (incompatible with the newer stack)
- Regenerated `poetry.lock`; Python 3.11 compatibility preserved
- `pip-audit` now reports **"No known vulnerabilities found"** (exit 0)

### Files Changed

- `pyproject.toml`: opentelemetry stack pinned at 1.46.1
- `poetry.lock`: regenerated with the corrected resolution

## Task 3: Idempotency Remediation and Review

`IdempotencyStore` was converted from an in-memory dictionary to the durable,
ledger-backed implementation, and its API was simplified (`scope` removed). The
review of that work found six defects that the existing tests did not catch.

### Defects found and fixed

1. **Unbound store in the production entry point.** `create_app()` built
   `IdempotencyStore(engine)` where `engine` is an optional argument that is
   `None` for both `app = create_app()` (the ASGI entry point) and
   `create_app(database_url=...)`. The resulting session factory had no bind, so
   every request carrying an `Idempotency-Key` would have failed instead of
   claiming or replaying. The store is now bound to `service.engine`, which
   guarantees it shares the database (and the `:memory:` pool) with the request
   path.
2. **Routes still passing the removed `scope` argument.** `replay.py`,
   `approvals.py` and `counter_offers.py` (two call sites) still called
   `check(scope, key, payload)` / `record(scope, key, payload, ...)`. Mypy
   reported `Too many arguments for "check"`; at runtime these endpoints would
   have raised `TypeError` on every idempotent request. Calls and the now-unused
   `scope_key` locals were removed.
3. **`Decimal` responses were not serializable.** `record()` used
   `json.dumps(response_data)`, but `model_dump()` keeps `Decimal` (and `UUID`,
   `date`) values, so creating a counter-offer with an `Idempotency-Key` raised
   `TypeError: Object of type Decimal is not JSON serializable` → HTTP 500.
   Serialization now uses `default=str`, which is lossless for money (a decimal
   string, never a float) and re-parses correctly in Pydantic.
4. **Loss of `str()` coercion in `IdempotencyLedger.claim()`.** Callers holding
   UUID objects (the budget-ledger path and its tests) hit
   `sqlite3.ProgrammingError: type 'UUID' is not supported`. IDs are coerced to
   `str` at the persistence boundary again.
5. **`check()` crashed on rows without a stored body.** `json.loads(None)` was
   called unconditionally, but other writers claim the same
   `idempotency_ledger` table without a response payload. A matching hash with
   no stored body now raises a clear `409` instead of `TypeError` → 500.
6. **A test that named coverage it did not have.** `test_category_s_ttl_cleanup`
   asserted only `TTL_HOURS == 72` while no pruning code existed. It was removed
   and the module/class docstrings corrected to state that retention is a
   documented window (`TTL_HOURS`) enforced out of band, not pruned in-process.
   The test suite is not weaker: no behaviour lost coverage, because no TTL
   behaviour existed.

### Cross-replica guarantee, as verified

`idempotency_ledger.idempotency_key` is the primary key, so the first insert
wins atomically and losers receive `IntegrityError`, which `claim()` reports as
`False` (no duplicate side effects). `check()` compares the stored
`result_ref` (SHA-256 of the request payload) and replays the stored
`response_data` on a match, raising `409` on a mismatch.

`test_category_s_cross_replica_idempotency` was extended to exercise this
end-to-end across two store instances over one database, rather than only
asserting `is_claimed()`:

- `store1.record(key, payload, 201, response)` then `store2.check(key, payload)`
  returns the identical response body
- `store2.check(key, {**payload, "claim_amount": "9999.00"})` raises `409`
- a different key on `store2` is still free

### Files Changed

- `src/casefile/api/idempotency.py`: real stored-response replay, NULL-body
  conflict, `default=str` serialization, truthful docstrings, no-op setter removed
- `src/casefile/checkpoint/ledger.py`: `str()` coercion at the persistence boundary
- `src/casefile/api/app.py`: store bound to the service engine
- `src/casefile/api/routes/{replay,approvals,counter_offers}.py`: `scope` removed
- `src/casefile/api/dependencies.py`: process-wide store accessors
- `src/casefile/models/persistence.py`: nullable `execution_id`, `response_data` column
- `tests/unit/test_phase7_acceptance.py`: fixture fixed, cross-replica test
  strengthened, vacuous TTL test removed
- `tests/integration/test_counter_offer_workflow.py`: store built from the service engine
- `tests/unit/test_api_docs.py`, `tests/integration/test_persistence_integration.py`: fixture cleanup

## Task 4: Verification Evidence

| Check | Command | Result |
|---|---|---|
| Full unit suite | `poetry run pytest tests/unit -q --no-cov` | **1045 passed**, exit 0 |
| Phase 7 acceptance | `poetry run pytest tests/unit/test_phase7_acceptance.py -q` | **45 passed** (exit 1 only from the 85% coverage gate, which a single-file run cannot reach) |
| Idempotency subset | `pytest tests/unit/test_phase7_acceptance.py -k idempotency --no-cov` | **2 passed** |
| Touched-file suites | `pytest tests/integration/test_counter_offer_workflow.py tests/unit/test_checkpoint_replay.py tests/unit/test_budget_persistence.py tests/unit/test_api_docs.py tests/integration/test_persistence_integration.py --no-cov` | **47 passed** |
| Ruff | `poetry run ruff check src tests` | All checks passed |
| Black | `poetry run black --check src tests` | 261 files unchanged |
| Mypy | `poetry run mypy src/casefile/api src/casefile/checkpoint src/casefile/models/persistence.py` | No issues in 37 source files |
| Poetry lock | `poetry check --lock` | exit 0 |
| pip-audit | `poetry run pip-audit` | No known vulnerabilities found |

The earlier "999 passed plus 47 errors" state is resolved: those errors were the
same `IdempotencyStore()` signature mismatch fixed here, and the suite is green.

## Task 5: CI Workflow Inspection

### Verified

- Unit tests run on `ubuntu-latest` in CI
- Dependency scanning uses `poetry.lock`
- `pip-audit` runs after `poetry install` and fails the job on findings
- Coverage thresholds remain enabled and unmodified
- Security checks (bandit) propagate their exit status

## Task 6: Documentation

- Preserved: `docs/phase-14-production-readiness-audit.md` (untracked, intact)
- Updated: `docs/phase-15-ci-reliability-report.md` (this report)

## Task 7: Remaining Known Limitations

None of these block deployment; they are recorded so the next phase starts from
an accurate picture.

- `CachedResponse.status_code` is not persisted. `record()` accepts `status_code`
  but the ledger schema has no column for it, so `check()` fills in `201`. Routes
  return their own route-level status code and ignore the field, so replays carry
  the correct status today; nothing should start relying on that field without
  adding the column.
- Removing `scope` makes the key a single global namespace. A client that reuses
  one `Idempotency-Key` across different endpoints now gets `409` instead of two
  independent entries. This is the intended simplification, but it is a behaviour
  change from the scoped implementation.
- Ledger rows are never pruned in process. `TTL_HOURS = 72` documents the
  retention window; enforcing it is an out-of-band job.
- `idempotency_ledger.workflow_run_id` is `NOT NULL`, so endpoints whose response
  has no `workflow_run_id` (for example counter-offers) store an empty string
  rather than a fabricated identifier.

## Status Values

- ✅ **VERIFIED**: Timing test deterministic; model invariant untouched
- ✅ **VERIFIED**: Dependency vulnerabilities resolved; `pip-audit` clean
- ✅ **VERIFIED**: Full unit suite green (1045 passed, exit 0)
- ✅ **VERIFIED**: Ruff, Black, Mypy, Poetry lock, pip-audit
- ✅ **VERIFIED**: Cross-replica claim, replay and conflict behaviour across two stores
- ❌ **NOT VERIFIED**: Behaviour against PostgreSQL (this environment is SQLite only)
- ❌ **NOT VERIFIED**: A live multi-replica API deployment

## Completion Criteria

- ✅ The timing-sensitive test is deterministic and passes on Linux
- ✅ The dependency vulnerability is resolved (opentelemetry 1.46.1, pip-audit clean)
- ✅ Quality gates pass without weakening security or coverage settings
- ✅ The Phase 14 audit report remains intact (untracked, preserved)
- ✅ No commits or pushes performed; all changes remain uncommitted in the working tree
