# Browser interface and HTTP APIs

OSINT Beast contains multiple HTTP-facing modules. They are separate implementations with different routes and authentication models. Do not mix their configuration examples.

The opt-in Python [normalized result contract](DEVELOPMENT.md#normalized-results) does not change these HTTP responses. Normalized endpoints and shared rendering are future work; current result fields retain their existing formats.

## Browser interface: `web_ui`

The browser interface is the primary interactive web experience. It uses the background-run service and provides a local UI for launching checks and reviewing recent runs.

Configure two distinct tokens and start the server:

```bash
export OSINTBEAST_OPERATOR_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export OSINTBEAST_VIEWER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m web_ui
```

Open `http://127.0.0.1:8000`. Tokens must be 32–256 URL-safe characters and must differ. The application validates format and separation; it does not estimate entropy. Generate unpredictable values and protect them.

- **Operator:** may launch checks and view runs and results.
- **Viewer:** may view runs and results but cannot launch checks.
- The browser prompts for a bearer token and retains it in tab session storage.
- The server binds only to a loopback address. Do not expose it through a proxy, tunnel, port forward, or public interface.
- Run submissions require same-origin requests and explicit confirmation that the operator is authorized to assess the target.
- Runnable tools are Holehe, Maigret, Helix, and Sherlock. Optional integrations must be installed separately.

The background service defaults to at most two concurrent runs, a 300-second timeout, a 254-character maximum query, and a 1,000,000-byte output limit. These values are configurable through `RunLimits` when constructing the service.

### Browser API routes

All API routes require bearer authentication. Read operations accept operator or viewer credentials; run submission requires the operator role.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/tools` | List runnable tools |
| `GET` | `/api/runs?limit=20` | List recent runs |
| `GET` | `/api/runs/{run_id}` | Retrieve run details |
| `POST` | `/api/runs` | Submit an authorized run |

The POST body is JSON with `tool`, `input`, optional per-tool `options`, and `authorized: true`. It also requires an `Idempotency-Key` header. The `GET /api/tools` response includes each tool's option schema. The browser renders Helix controls for source selection, NSFW inclusion, concurrency, disabled sites, recovery retries, browser mode, and purpose. Tool output focuses on positive findings and omits routine negative checks. Helix shows confirmed accounts and unconfirmed matches separately. Repeating the same key and request returns the existing run; reusing a key for a different request returns HTTP 409. Capacity exhaustion and some startup/persistence failures return HTTP 503. Request bodies are limited to 16 KiB.

## Standalone API: `web_api`

The standalone API is a separate loopback-only HTTP service. It uses a JSON object of bearer tokens and roles in `OSINTBEAST_API_TOKENS`.

Generate an example value:

```bash
python -c 'import json,secrets; print(json.dumps({secrets.token_urlsafe(32):"operator",secrets.token_urlsafe(32):"viewer"}))'
```

Set the resulting JSON privately in `OSINTBEAST_API_TOKENS`, then run `python -m web_api`. Tokens must be 32–256 URL-safe characters and map to `operator` or `viewer`. The application validates syntax and roles, not entropy.

| Method | Route | Access |
| --- | --- | --- |
| `POST` | `/api/runs` | Operator; JSON body contains `tool` and `query` |
| `GET` | `/api/runs` | Operator or viewer |
| `GET` | `/api/results` | Operator or viewer |

This API performs synchronous checks through the run helper and is distinct from the background-run browser UI. It binds to IPv4 loopback only. It does not provide HTTPS or remote access.

## Flask API module: `web`

The repository also contains a Flask application factory in `web.py`. It uses a single `OSINTBEAST_API_TOKEN` bearer token and provides a smaller compatibility API. It is not the browser UI and does not share the role-based configuration above. Treat it as an experimental compatibility interface.

## Background-run service

`BackgroundRuns` is a service used by the browser interface, not an HTTP server. It provides bounded process-isolated execution, cancellation, persisted run state, leases, recovery, durable outcome spooling, and idempotent submission.

The service is designed for Linux single-host deployment. Database and spool must be on the same host and use local storage with atomic rename, durable fsync, and restrictive permissions. Concurrency limits are per service instance, not coordinated across processes or hosts. Recovery may repeat execution; this is at-least-once execution, not exactly-once execution.

## Security boundary

These are experimental local interfaces, not internet-facing services. Do not bypass loopback binding with a proxy or tunnel. Remote deployment requires a separate design including HTTPS, authentication, authorization, CSRF protections where applicable, resource limits, and operational controls.
