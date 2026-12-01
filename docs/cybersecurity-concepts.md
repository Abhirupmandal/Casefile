# CASEFILE as a Cybersecurity Project

This document frames CASEFILE through the security concepts a reviewer, auditor
or new engineer would expect: what the system protects, which principles shape
the design, how each control maps to recognised frameworks, and what is still
open. Every claim below points at code or a test in this repository; nothing is
listed as "implemented" because it is planned.

Companion documents: [`threat-model.md`](threat-model.md) (STRIDE analysis),
[`security.md`](security.md) (policy), [`advanced-security.md`](advanced-security.md)
(phase-13 hardening controls), [`security-inventory.md`](security-inventory.md)
(findings and status).

---

## 1. Security objectives

| Objective | Meaning here | Primary controls |
|---|---|---|
| **Confidentiality** | Claim PII, evidence and credentials stay inside the adjudication boundary | RBAC on every route, sanitized telemetry, redacted security events, `no-store` API responses, CSP/CORP |
| **Integrity** | Decisions, workflow state and the audit trail cannot be silently altered | Terminal-state immutability, append-only audit trail, checkpoint integrity checks, replay isolation, idempotency keys |
| **Availability** | A hostile or broken client cannot exhaust the service | Request-size limits, per-principal rate limits, auth-failure lockout, bounded budgets per workflow |
| **Authenticity** | The actor is who the credential says | Bearer/API-key authentication, digest-stored tokens, production provider that ignores spoofable identity headers |
| **Non-repudiation** | A decision can be attributed after the fact | Actor-bound approval records, transition log, security event stream |
| **Privacy** | Personal data is minimised in every sink that is not the claim itself | Attribute sanitizer, hashed client fingerprints, PII sanitised at write time |
| **Accountability** | Privilege is bounded and observable | Role→permission matrix, tool authorization matrix, audit of approvals and denials |

## 2. Design principles

### 2.1 Defense in depth

Six independent layers; a failure in one does not grant the next.

| Layer | Control | Code |
|---|---|---|
| L1 Edge / transport | Host allowlist, HSTS, strict CSP, COOP/CORP, no server banner | `api/middleware.py`, `api/app.py` |
| L2 Request | Body-size limit, correlation-ID validation, cross-origin mutation guard | `api/middleware.py` |
| L3 Authentication | Bearer/API-key provider, digest-only tokens, constant-time compare, failure lockout | `api/auth.py`, `api/security.py` |
| L4 Authorization | Role and permission dependencies, approval role levels, claim-bound lookups | `api/auth.py`, `api/routes/` |
| L5 Domain | Separation of duties, terminal immutability, budgets, tool authorization | `approval/`, `budget/`, `workflow/`, `tools/` |
| L6 Data & audit | Append-only audit trail, sanitized logs, shared security event stream | `persistence/`, `observability/`, `api/security.py` |

### 2.2 Least privilege

- Seven roles (`VIEWER`, `CLAIMANT`, `OPERATOR`, `CLAIM_REVIEWER`,
  `SENIOR_REVIEWER`, `CLAIM_SUPERVISOR`, `ADMIN`) map to explicit permission
  sets (`ROLE_PERMISSIONS` in `api/auth.py`); `ADMIN` is the only wildcard.
- Approvals additionally require a role *level* (`APPROVAL_ROLE_LEVELS`), so a
  reviewer cannot satisfy a supervisor-only decision.
- Agents are sandboxed to a tool subset (`allowed_tools`), re-checked by
  `ToolRegistry` before every call — the Extractor cannot reach fraud data, and
  the Reviewer cannot reach claim history.
- The operations console holds no privileged channel: it speaks only the public
  REST surface and cannot widen its own role.

### 2.3 Separation of duties

A claim's requester cannot approve it (`SELF_APPROVAL_PROHIBITED`), agents can
never satisfy a human approval gate, and approval requires a human role — the
decision path is enforced in the domain layer, not just the route.

### 2.4 Zero trust / verify explicitly

No request is trusted because of its network position or a header it sends:

- Every request is authenticated; identity is derived server-side, never from a
  body field (`actor_id` is ignored on decisions).
- `X-Principal-Id` / `X-Principal-Role` are inert unless development header
  identity is explicitly enabled, and are impossible in production.
- Claim/document reads are bound to the authenticated principal rather than to
  client-supplied identifiers.
- The console itself is subject to the same RBAC and CORS rules as any client.

### 2.5 Fail closed, secure by default

- Development authentication refuses to start unless `allow_dev_auth` (or
  `CASEFILE_ALLOW_DEV_AUTH`) is set; production requires a configured token map.
- `validate_production()` rejects debug mode, wildcard CORS with credentials,
  wildcard hosts, missing host enforcement, missing HSTS, dev header identity,
  and memory-only security state.
- Unknown tokens, malformed schemes and spoofed headers return `401`, never a
  permissive fallback.

### 2.6 Attack-surface reduction

- Six read-only tools, each authorized twice, with cache TTLs and rate limits.
- Swagger UI is vendored and served same-origin, so no CDN origin is allowed by
  the CSP.
- Error responses are a fixed structured envelope — no tracebacks, SQL, paths or
  secret material.

### 2.7 Input validation and canonicalization

Pydantic models bound every field (`description` ≤ 10,000 chars, `reason` ≤
2,000), UUID path parameters are typed, query parameters are constrained, and
`Idempotency-Key` is validated for length and shape. Untrusted document text is
quarantined in prompts rather than concatenated into instructions.

### 2.8 Cryptographic controls

| Use | Implementation | Note |
|---|---|---|
| Token storage | `sha256:` digests, `hmac.compare_digest`, full-scan lookup | A leaked config yields digests, not credentials |
| Client correlation | Salted SHA-256 fingerprint of the address | Raw IPs never reach the audit stream |
| Transit | HSTS required in production; headers forbid mixed content | TLS termination is a deployment concern |
| Integrity of state | Checkpoint integrity status + append-only audit records | No application-level encryption of the database |
| Secrets at rest | Environment/secret store, never committed | `tests/security/test_secrets.py` scans the tree |

Deliberately **not** implemented, and not claimed: application-level field
encryption, a KMS integration, client-side key management, or a custom
cryptographic protocol. The project uses library primitives only.

### 2.9 Resilience as a security property

Budget dimensions (tokens, cost, steps, wall clock, rework) make resource
exhaustion a *terminal state* rather than an outage; bounded retries and typed
failure categories keep a poisoned tool response from corrupting workflow state;
checkpoints allow recovery without re-running side effects.

### 2.10 Privacy by design

`sanitize_attributes` drops denylisted keys and masks secret-shaped values
before anything reaches a span, log line or security event; adjuster feedback is
sanitised at write time. The audit stream stores `sha256:`-truncated client
fingerprints instead of addresses.

### 2.11 Supply chain and secure SDLC

- `poetry.lock` pins every transitive dependency (122 packages).
- `pip-audit` findings are tracked with mitigations in
  [`security-inventory.md`](security-inventory.md) §1.14.
- CI gates: `black --check`, `ruff check`, `mypy src tests`, unit, integration
  and security suites as separate jobs.
- The suite runs offline behind a socket guard (`tests/conftest.py` `_netguard`),
  so no test can quietly reach the internet.

---

## 3. Framework mapping

### 3.1 STRIDE

Full analysis in [`threat-model.md`](threat-model.md). Summary of the current
posture:

| STRIDE | Representative threat | Control |
|---|---|---|
| **S**poofing | Forged `X-Principal-Role`, stolen config tokens | Production provider ignores identity headers; digest-only tokens |
| **T**ampering | Replay overwriting live state, log newline injection | Replay isolation; correlation-ID validation; append-only audit |
| **R**epudiation | Reviewer denies a decision | Actor-bound approval records + audit events |
| **I**nformation disclosure | PII in spans, secrets in errors | Sanitizer, redacted events, structured error envelope |
| **D**enial of service | Oversized bodies, request floods, credential guessing | Size limits, rate limits, lockout with `Retry-After` |
| **E**levation of privilege | Self-approval, agent tool escape | Separation of duties, dual tool authorization, role levels |

### 3.2 OWASP Top 10 (2021)

| Risk | How CASEFILE addresses it | Evidence |
|---|---|---|
| A01 Broken access control | Server-side RBAC per route, role levels, claim-bound lookups, deny-by-default permissions | `api/auth.py`, `api/routes/`, `tests/security/test_rbac_security.py` |
| A02 Cryptographic failures | Digest-stored tokens, constant-time compare, HSTS, no secrets in code | `api/security.py`, `tests/security/test_advanced_hardening.py` |
| A03 Injection | Pydantic validation and bounds, parameterized SQLAlchemy queries, no shell interpolation, prompt-injection quarantine | `api/schemas/`, `storage/`, `agents/prompts.py` |
| A04 Insecure design | Threat model, budgets, terminal states, separation of duties | `docs/threat-model.md`, `budget/`, `approval/` |
| A05 Security misconfiguration | Fail-closed production validation, strict CSP, Host allowlist, no server banner | `config.py`, `api/middleware.py` |
| A06 Vulnerable components | Pinned lockfile, pip-audit inventory, dependency bumps | `poetry.lock`, `docs/security-inventory.md` §1.14 |
| A07 Authentication failures | No dev tokens in production, lockout, constant-time lookup, `WWW-Authenticate` | `api/auth.py`, `api/security.py` |
| A08 Integrity failures | Append-only audit trail, terminal-state immutability, checkpoint integrity checksums | `persistence/`, `checkpoint/model.py` |
| A09 Logging/monitoring failures | Structured logs, sanitized telemetry, redacted security event stream | `observability/`, `api/security.py` |
| A10 SSRF | Read-only typed tools with fixed sources and authorization; no user-supplied URLs are fetched by the API | `tools/` |

### 3.3 NIST Cybersecurity Framework 2.0

| Function | What the project does |
|---|---|
| **Govern** | Security policy, threat model, ADRs, documented residual risk, CI gates |
| **Identify** | Asset inventory, trust boundaries, STRIDE analysis, dependency audit |
| **Protect** | RBAC, least privilege, digest tokens, headers, CORS, host allowlist, input validation |
| **Detect** | Security event stream, audit trail, structured telemetry, evaluation harness regressions |
| **Respond** | Bounded retries, typed failure taxonomy, terminal states, operator console for pending approvals |
| **Recover** | Checkpoints and deterministic replay, graceful shutdown, idempotent claim intake |

### 3.4 MITRE ATT&CK techniques countered

| Technique | Countermeasure |
|---|---|
| **T1110** Brute force | Per-client failure lockout with escalating backoff, shared across workers |
| **T1078** Valid accounts | Least privilege, role levels, separation of duties, audit of every decision |
| **T1552** Unsecured credentials | Digest-only tokens, env/secret-store loading, secret scanning test |
| **T1190** Exploit public-facing application | Input bounds, strict CSP, security headers, request-size and rate limits |
| **T1499** Endpoint DoS | Size limits, rate limits, budget-exhaustion terminal states |
| **T1565** Data manipulation | Append-only audit, terminal immutability, replay isolation, checkpoint integrity |
| **T1557** Adversary-in-the-middle | HSTS in production, no CDN origins in CSP, same-origin assets only |

---

## 4. Verification matrix

| Control family | Tests |
|---|---|
| Authentication, RBAC, dev-auth gating | `tests/security/test_authentication_security.py`, `test_rbac_security.py`, `tests/unit/test_auth_configuration.py` |
| Advanced hardening (digests, lockout, origin guard, headers, hosts) | `tests/security/test_advanced_hardening.py` |
| Shared multi-worker state and fallback | `tests/security/test_shared_security_state.py` |
| Headers, CORS, request size, rate limits | `test_headers.py`, `test_cors.py`, `test_api_security.py`, `test_rate_limit_security.py` |
| Approval and counter-offer integrity | `test_approval_security.py`, `test_partial_approval_security.py`, `test_counter_offer_security.py` |
| Replay, checkpoints, explainability, fraud, batch | `test_replay_security.py`, `test_explainability_security.py`, `test_fraud_security.py`, `test_batch_security.py` |
| Secrets and audit | `test_secrets.py`, `test_audit_security.py` |
| Security tooling (posture audit, credential digests, event inspection) | `test_secops_tooling.py` |
| Behavioural regressions | `tests/evaluation/` (30-case dataset, golden scenarios) |

Run everything security-related locally:

```bash
poetry run pytest tests/security -v
poetry run black --check . && poetry run ruff check . && poetry run mypy src tests
```

The controls are also operable, not just testable: `casefile security posture`
audits a configuration against the hardening checks and exits non-zero on a
failure (so it can gate CI), `casefile security digest` / `verify` manage
credential digests, and `casefile security events` reads the audit stream from
the active backend. See [`advanced-security.md`](advanced-security.md) §12.

---

## 5. Residual risk and roadmap

| Risk | Current state | Next step |
|---|---|---|
| Rate limiting shares across workers via Redis in production; falls back to in-process if Redis is unreachable | `RedisRateLimiter` selected when `shared_state_backend != memory`, `InMemoryRateLimiter` otherwise | Alert on Redis unavailability and require Redis for published deployments |
| Lockouts and audit stream degrade to per-process when Redis is down | `shared_state_backend: auto` records `security.state_degraded` | Alert on that event and require Redis in production |
| No application-level encryption at rest | Relies on database/disk encryption | Document the deployment requirement, or add field-level encryption for PII |
| Dependency advisories | Tracked in the inventory, not auto-patched | Scheduled `pip-audit` job with an SLA per severity |
| Operator identity is token-based, not federated | `ProductionAuthProvider` token map | OIDC/SSO with short-lived credentials and MFA |
| Audit stream is capped | `security_event_buffer_size` bounds Redis history | Forward `security_event_log_path` to a retained collector |

---

## 6. Reading order for a security review

1. [`threat-model.md`](threat-model.md) — assets, actors, trust boundaries, STRIDE.
2. [`security-inventory.md`](security-inventory.md) — findings, severity, status.
3. [`security.md`](security.md) — policy and accepted risks.
4. [`advanced-security.md`](advanced-security.md) — phase-13 controls and operations.
5. `src/casefile/api/` — the enforcement point for everything above.
6. `tests/security/` — the executable specification of these claims.
