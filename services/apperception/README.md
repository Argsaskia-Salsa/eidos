# Apperception Service

The Eidos Apperception Service performs apperception/consciousness
processing: raw perceptual input is synthesized through the
`ApperceptionLayer` (with `filter` and `whitenoise` components) into
apperceptive masses, with coherence/ground-alignment checks and
self-awareness gating. It exposes the G1 §4 state-vector contract endpoint
and streams synthesis events to monitoring clients.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point:** `python -m apperception.mcp_server`
- **Port:** 8780 (MCP, streamable HTTP). Hardcoded in `uvicorn.run`
  (`mcp_server.py:209`); `.env` `MCP_PORT=8780` agrees but is neither read
  by the unit (no `EnvironmentFile`) nor by the code.
- **systemd:** `apperception.service` (`Type=simple`, no
  `EnvironmentFile`), installed directly in `~/.config/systemd/user/`.
- **Dependencies:** none (foundational).
- **Live state (snapshot 2026-12-19):** ✅ `active/running`, listening on
  8780 (pid 1897).

## systemd Unit

| Unit | Type | Repo file | Dependencies | Live state |
|------|------|-----------|--------------|------------|
| `apperception.service` | service (`Type=simple`) | `services/apperception/systemd/apperception.service` | `network.target` | `active/running` |

## Panel Endpoints (health / metrics / streams)

Live-probed 2026-12-19:

| Endpoint | Method | Code | Live (snapshot) |
|----------|--------|------|-----------------|
| `/mcp` | POST | ✅ MCP streamable HTTP | ✅ 200 |
| `/events/stream` | WebSocket | ✅ synthesis event stream | (code; unprobed) |
| `/api/state/apperception_vector` | GET | ✅ G1 §4 state-vector contract | (code) |
| `/tests/debug` | GET | ✅ debug UI mount (when dir exists) | (code) |
| `/health`, `/metrics`, `/ready`, `/live` | GET | ✅ intended via shared `add_metrics_routes` (fail-soft) | ❌ 404 |

⚠️ **Stale process caveat:** the running process (started 2026-12-10)
predates the LB-03 metrics commit (`f5e0ea4`) that added
`add_metrics_routes`; the live app therefore answers 404 on `/health` and
`/metrics`. The current repo code wires them — a service restart is needed
to make the panel scrape targets real. Until then, do not configure the
panel against 8780 `/health`/`/metrics` without re-probing.

## Tests

```bash
cd services/apperception && ../../.venv/bin/python -m pytest tests -q
```