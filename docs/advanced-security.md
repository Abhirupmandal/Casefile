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

The throttle is in-process. Behind multiple replicas, pair it with the Redis
rate limiter (`api/rate_limit.py`) or move the counters into shared storage.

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
```

`config/production.yaml` ships with these values set, plus HSTS enabled.

## 10. Verification

```bash
poetry run pytest tests/security -v
poetry run pytest tests/security/test_advanced_hardening.py -v
```

The suite asserts the lockout path returns `429`, the cross-origin guard returns
`403 CROSS_ORIGIN_DENIED`, injected correlation identifiers are replaced,
digest-only tokens authenticate, the event stream redacts denylisted fields and
stays bounded, and the production config validator rejects wildcard hosts,
missing host enforcement and missing HSTS.
