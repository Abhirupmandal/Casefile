# Advanced Security Controls

This document describes the hardening layer that sits around the CASEFILE API
surface (`src/casefile/api/`): what each control stops, where it lives, how it
is configured, and how to verify it. Every control below is covered by
`tests/security/test_advanced_hardening.py`.

The design assumption is that the perimeter has already failed somewhere: a
config file leaks, an attacker can reach the API directly, a hostile page is
open in the operator's browser. Each control is therefore independent, fails
closed, and records what it did.

---

## 1. Control map

| Threat | Control | Location |
|---|---|---|
| Leaked configuration exposes usable bearer tokens | Bearer tokens stored as `sha256:` digests; plaintext never required | `api/security.py::digest_token` |
| Timing oracle recovers a token byte by byte | Constant-time compare plus full-scan lookup (no early exit) | `api/security.py::tokens_equal`, `lookup_token` |
| Online brute force / credential stuffing | Progressive per-client lockout, `429` with `Retry-After` | `api/security.py::AuthFailureThrottle`, `api/auth.py` |
| Log injection via `X-Request-ID` / `X-Correlation-ID` | Identifiers must match `^[A-Za-z0-9._:-]{1,64}$` or are regenerated | `api/middleware.py::_safe_identifier` |
| Cross-site forced actions against the API | Unsafe-method requests from a foreign `Origin` or `Sec-Fetch-Site: cross-site` are refused | `api/middleware.py::OriginGuardMiddleware` |
| Host-header poisoning | Host allowlist, enforced by configuration | `TrustedHostMiddleware` wired in `api/app.py` |
| Authenticated payload cached by a proxy | `Cache-Control: no-store, private` on `/api/` responses | `api/middleware.py::SecurityHeadersMiddleware` |
| Clickjacking, MIME sniffing, cross-origin leaks | CSP (`object-src`/`base-uri`/`frame-ancestors`/`form-action`), COOP, CORP, `X-Frame-Options`, `nosniff`, `X-Permitted-Cross-Domain-Policies` | `api/middleware.py::SecurityHeadersMiddleware` |
| Information disclosure in responses | `Server` / `X-Powered-By` are stripped | `api/middleware.py::SecurityHeadersMiddleware` |
| Blind spots after an incident | Redacted, bounded, SIEM-ready security event stream | `api/security.py::SecurityEventLog` |

---

## 2. Token handling

Production tokens may be configured as plaintext, but the recommended form is a
digest:

```bash
python -c "from casefile.api.security import digest_token; print(digest_token('the-real-token'))"
# sha256:9f2c...
```

```json
{
  "sha256:9f2c...": {
    "principal_id": "ops-1",
    "role": "OPERATOR",
    "display_name": "Ops One"
  }
}
```

`tokens_equal` hashes the presented credential when the stored value is a
digest and compares with `hmac.compare_digest`; `lookup_token` compares every
configured entry even after a match, so response time depends on how many
tokens exist, not on which one matched. A stolen configuration yields digests,
not credentials.

Rotating a token is therefore a config change plus a deploy: add the new
digest, remove the old one.

## 3. Authentication failure throttle

Failed authentications are counted per hashed client address. The next failure
after `auth_failure_threshold` (default 8) inside `auth_failure_window_seconds`
(default 60) locks the client out for one window, and each subsequent lockout
doubles up to `auth_failure_lockout_cap_seconds` (default 300). A successful
authentication clears the client's history, so a busy NAT or shared office
address is not punished once a legitimate operator signs in.

Lockouts return `429` with `Retry-After` and `WWW-Authenticate: Bearer`, so
well-behaved clients back off instead of hammering. Set
`enable_auth_throttle: false` only for load tests.

Counters live in Redis when `shared_state_backend` is `auto` or `redis`, so a
client locked out by one worker is locked out by all of them; see
[§10](#10-shared-state-across-workers). With `memory`, or when Redis is
unreachable, the throttle keeps its history in-process.

## 4. Security event stream

`SecurityEventLog` records `auth.failure`, `auth.lockout`, `request.cross_origin`,
`request.too_large` and `ratelimit.exceeded`. Each event carries:

- `event_type`, `outcome`, `severity`
- `principal_id` when known (never the credential)
- `client`: a salted `sha256:` fingerprint of the address, never the raw IP
- `request_id` for correlation with the request log
- `detail`: sanitized scalar fields, with denylisted keys (`token`, `api_key`,
  `authorization`, …) dropped by `casefile.observability.sanitize`

The buffer is bounded (`security_event_buffer_size`, default 512) so a flood
cannot exhaust memory. To ship events to a collector, set
`security_event_log_path` to a JSON-lines file and forward that file; a broken
sink is swallowed rather than failing the request.

Every event is written to the local buffer first and then mirrored into the
shared Redis stream (see [§10](#10-shared-state-across-workers)), so a Redis
outage loses nothing that happened in this process.

## 5. Cross-origin mutation guard

Browsers attach `Origin` to cross-origin `POST`/`PUT`/`PATCH`/`DELETE` requests
and mark them `Sec-Fetch-Site: cross-site`. `OriginGuardMiddleware` refuses
those unless the origin appears in `cors_allowed_origins` or matches the
request's own origin. Non-browser clients (CLI, service-to-service) send no
`Origin` and are unaffected, which is why the guard is safe to enable by
default (`enforce_same_origin: true`).

This is defense in depth, not a cookie CSRF token: the API authenticates with
bearer credentials, so a hostile page cannot attach them anyway. The guard
closes the case where a future cookie-based session is introduced without a
matching CSRF design.

## 6. Correlation identifier validation

`X-Request-ID` and `X-Correlation-ID` are attacker-controlled input that ends up
in logs and response headers. Values failing `^[A-Za-z0-9._:-]{1,64}$` (CRLF,
quotes, spaces, overlong values) are discarded and replaced with a fresh
`uuid4().hex`, so a crafted header cannot forge a log line or split a response.

## 7. Host allowlist

`enforce_allowed_hosts: true` activates Starlette's `TrustedHostMiddleware`
against `allowed_hosts`. Production validation requires it:

- `allowed_hosts` must not contain `*`
- `enforce_allowed_hosts` must be `true`
- `strict_transport_security` must be `true`
- `allow_dev_header_auth` must be `false`

## 8. Response hardening

Every response carries `X-Content-Type-Options`, `X-Frame-Options`,
`Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`,
`Cross-Origin-Resource-Policy`, `X-Permitted-Cross-Domain-Policies` and the
configured CSP, and omits `Server`/`X-Powered-By`. `/api/` responses are marked
`Cache-Control: no-store, private` with `Pragma: no-cache`.

The default CSP contains no `unsafe-inline` for scripts and no remote script
origin; the vendored Swagger UI page loads only same-origin assets so it runs
under this policy without loosening it.

## 9. Configuration reference

```yaml
security:
  enforce_allowed_hosts: true
  allowed_hosts: [localhost, 127.0.0.1, casefile.internal]
  enforce_same_origin: true
  enable_auth_throttle: true
  auth_failure_threshold: 8
  auth_failure_window_seconds: 60
  auth_failure_lockout_cap_seconds: 300
  no_store_api_responses: true
  security_event_buffer_size: 4096
  security_event_log_path: null      # JSON-lines file for SIEM forwarding
  shared_state_backend: redis        # auto | memory | redis
```

`config/production.yaml` ships with these values set, plus HSTS enabled.
`shared_state_backend: memory` is rejected by production validation.

## 10. Shared state across workers

Running `uvicorn --workers N` (or several replicas) would otherwise give each
process its own lockout counters and its own audit buffer, so an attacker could
get N attempts per client and a lockout would only apply to whichever worker
happened to answer. `shared_state_backend` moves both onto Redis, using the
`redis:` block in the configuration:

```yaml
security:
  shared_state_backend: auto     # auto | memory | redis
redis:
  host: ${REDIS_HOST:-redis}
  port: 6379
  db: 0
  socket_timeout: 5
```

| Mode | Behaviour |
|---|---|
| `auto` (default) | Pings Redis at startup with a sub-second timeout; uses it when it answers, otherwise keeps state in-process and records `security.state_degraded` |
| `redis` | Same as `auto`, but logs a warning when Redis is unreachable instead of silently degrading |
| `memory` | Never contacts Redis; single-process only. Rejected in production |

**Keys** (all under `casefile:security:`):

- `auth:fail:<client>` — sorted set of failure timestamps inside the window
- `auth:count:<client>` — lockout escalation counter
- `auth:lock:<client>` — TTL key holding the active lockout
- `events:stream` — capped list of redacted events (newest first)
- `events:counts` — per-event-type totals

**Atomicity and failure behaviour**: the throttle reads the sorted set and then
writes in a short sequence, so under extreme concurrent guessing the count can be
off by one request in either direction; the lockout still triggers on the next
attempt. Any Redis error falls back to the in-process implementation for that
call and is logged at debug level — losing shared state degrades protection, it
does not reject traffic. `reset_security_state()` clears both the shared keys
(prefix-scoped) and the local buffers, which is how the test suite isolates
cases.

**Verification**: `tests/security/test_shared_security_state.py` drives two
worker instances over a fake Redis to prove the lockout and the event stream are
shared, and drives a failing client to prove the fallback and the degraded-mode
event.

## 11. Verification

```bash
poetry run pytest tests/security -v
poetry run pytest tests/security/test_advanced_hardening.py -v
```

The suite asserts the lockout path returns `429`, the cross-origin guard returns
`403 CROSS_ORIGIN_DENIED`, injected correlation identifiers are replaced,
digest-only tokens authenticate, the event stream redacts denylisted fields and
stays bounded, and the production config validator rejects wildcard hosts,
missing host enforcement and missing HSTS.

## 12. Operations tooling

The controls are also exposed as commands, so they can be used during a review,
a deploy or an incident rather than only read about:

```bash
casefile security posture                  # audit the loaded configuration
casefile security posture --env production # audit a specific environment
casefile security posture --strict         # treat warnings as failures (CI gate)
casefile security posture --json-output    # machine-readable report

casefile security digest --stdin           # sha256 digest to store instead of a token
casefile security verify "$TOKEN" --digest sha256:...

casefile security events --limit 50        # recent events + per-type totals
casefile security events --json-output     # ship to a SIEM or a ticket
```

**`posture`** evaluates thirteen controls against a loaded `AppConfig`:
development authentication, header identity, production credentials, the
failure lockout, the request body limit, security headers, the CSP directives,
HSTS, the Host allowlist, CORS, shared state, the audit sink, the cross-origin
guard. Each result is `PASS`, `WARN` or `FAIL` with the observed value and a
remediation hint. It reads configuration only — no network, no database, no
secret values — and exits non-zero on any failure, so it can gate CI or a
release pipeline. `--strict` turns warnings into failures too.

**`digest`** refuses tokens shorter than 16 characters, because a token that
weak does not need to be attacked. **`verify`** answers in constant time,
accepting either a plaintext stored token or a `sha256:` digest, and exits `1`
on a mismatch.

**`events`** reads through the same backend selection as the API
(`shared_state_backend`), so a multi-worker deployment shows the shared Redis
stream and a local run shows the in-process buffer. It is read-only.

The commands live in `src/casefile/secops/` (`posture.py`, `tokens.py`,
`events.py`) and are covered by `tests/security/test_secops_tooling.py`
(28 tests). They import only the security modules, so running them never
constructs the API application, opens the database or probes Redis.
