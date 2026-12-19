# Generative-FS Service

The Eidos Generative-FS Service is an AI-powered generative file system:
file operations (create/read/update/search over the workspace) assisted by
LLM composition, exposed as MCP tools. It runs as a daemon over MCP
streamable HTTP.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point:** `python -m generative_fs.main`
  (`uvicorn.run("generative_fs.main:mcp", ...)`)
- **Port:** 8797 (MCP). Code default via `GENFS_`-prefixed config
  (`config.port`, default 8797, host `0.0.0.0`); **no `.env`** (only
  `.env.example` with `GENFS_PORT=8797`), so the code default is the
  effective value — live-confirmed.
- **systemd:** `generative-fs.service` (`Type=exec`, no
  `EnvironmentFile`), symlinked from `services/generative-fs/systemd/`.
- **Dependencies:** none.
- **Live state (snapshot 2026-12-19):** unit `active/running`, port 8797
  listening — but see the endpoint anomaly below.

### ⚠️ Live endpoint anomaly (snapshot 2026-12-19)

Every path — including `POST /mcp` — currently answers **500** with
`TypeError: 'FastMCP' object is not callable` (uvicorn ASGI2 middleware
wrapping). Unlike sibling services, this is a **current-code bug, not a
stale process**: `main()` passes the import string `"generative_fs.main:mcp"`,
which resolves to the `FastMCP` instance itself — not a callable ASGI app.
`FastMCP` exposes `streamable_http_app() -> Starlette` for exactly this
purpose; the unit stays `active/running` while the HTTP layer fails.

Remediation (operational follow-up, out of scope for this docs ticket):
serve `mcp.streamable_http_app()` (the pattern prers-service uses) instead
of the bare FastMCP object. Until fixed, treat 8797 as *up but unhealthy*.

### Panel endpoints

| Endpoint | Method | Status |
|----------|--------|--------|
| `/mcp` | POST | ✅ MCP streamable HTTP (intended) — ❌ currently 500, see above |
| `/health` | GET | ❌ not wired in code (no custom health route) |
| `/metrics` | GET | ❌ not wired in code |
| WebSocket | — | ❌ none |

No `/health`, `/metrics`, or WebSocket endpoints exist in the current code.
If the observation panel needs health/metrics for this service, they must be
added (e.g. via the shared `eidos_shared.mcp.add_metrics_routes`
composition used by sibling services).

## Tests

```bash
cd services/generative-fs
../../.venv/bin/python -m pytest tests -q
```