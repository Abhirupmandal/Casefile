# Vendored Swagger UI assets

Served at `/swagger-static/*` and used by the `/docs` page.

| File | Source |
|---|---|
| `swagger-ui-bundle.js` | `swagger-ui-dist@5.17.14` |
| `swagger-ui.css` | `swagger-ui-dist@5.17.14` |
| `swagger-init.js` | CASEFILE (initializes the UI against `/openapi.json`) |

## Why vendored

The application sets a strict Content-Security-Policy
(`script-src 'self'; style-src 'self' …`). FastAPI's default docs page loads
Swagger UI from `cdn.jsdelivr.net` and bootstraps it with an inline `<script>`,
so under that policy the page rendered blank — the bundle, the stylesheet and
the inline initializer were all refused. Vendoring keeps the policy unchanged:

- every asset is same-origin, so `script-src 'self'` applies as-is;
- the initializer is an external file, so no `'unsafe-inline'` or hash is needed;
- `/docs` works offline, which also matters because the test suite blocks
  non-localhost sockets.

## Updating

Fetch the same two files from a pinned `swagger-ui-dist` release and update this
table:

```bash
curl -sLO https://cdn.jsdelivr.net/npm/swagger-ui-dist@<version>/swagger-ui-bundle.js
curl -sLO https://cdn.jsdelivr.net/npm/swagger-ui-dist@<version>/swagger-ui.css
```

Swagger UI is Apache-2.0 (SmartBear Software); the bundled license notices are
preserved in the minified bundle header.
