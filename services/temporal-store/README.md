# Temporal-Store Service

The Eidos Temporal-Store Service is a temporal event store with a SQLite
index for Hindsight, supporting dual-write sync and periodic reconciliation.
It exposes a Hindsight-compatible v1 recall/retain API alongside its MCP
tool surface.

Note on port 8888: that is the **external Hindsight memory bank** (a Hermes
platform component, default `hindsight_url` in
`eidos_shared.config.BaseServiceSettings`) — not an eidos `services/*`
entity, with no systemd unit, and not listening on this host. It does not
collide with temporal-store. Older catalog rows listing temporal-store as
8888 were a docs error, resolved in the port audit.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point (MCP server):** `python -m temporal_store.mcp_server`
- **Entry point (reconcile):** `python -m temporal_store.reconcile` (oneshot)
- **Port:** 8782 (MCP). Hardcoded in `uvicorn.run` (`mcp_server.py:210`);
  `.env` `MCP_PORT=8782` agrees.
- **systemd:** `temporal-store.service` (`Type=simple`, no
  `EnvironmentFile`), symlinked from `services/temporal-store/systemd/`.
- **Dependencies:** none.
- **Live state (snapshot 2026-12-19):** ✅ `active/running`, listening on
  8782 (pid 1916).

## systemd Units

| Unit | Type | Repo file | Dependencies | Live state |
|------|------|-----------|--------------|------------|
| `temporal-store.service` | service (`Type=simple`) | `services/temporal-store/systemd/temporal-store.service` | `network.target` | `active/running` |
| `temporal-reconcile.service` + `.timer` | oneshot + timer (`OnCalendar=*:0/6`, every 6h) | `services/temporal-store/systemd/temporal-reconcile.*` | `Requires=temporal-store.service` | inactive/dead; timer `active/waiting` |

## Panel Endpoints (health / metrics / streams)

Live-probed 2026-12-19:

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health` | GET | ✅ 200 (custom handler; `{"status": "healthy", ...}`) |
| `/metrics` | GET | ✅ 200 (custom handler, shared registry) |
| `/events/stream` | WebSocket | ✅ code-wired event stream (panel-readable; unprobed) |
| `/mcp` | POST | ✅ MCP endpoint |
| `/ready`, `/live` | GET | ❌ 404 — not wired (custom handlers replace the shared trio) |

Hindsight-compatible v1 API (per `docs/services/service_catalog.md`):

- `POST /v1/default/banks/{bank_id}/memories/recall` — recall
- `POST /v1/default/banks/{bank_id}/memories` — retain

The reconcile timer has no listener by design — check unit/timer state, not
ports.

## Tests

```bash
cd services/temporal-store && uv run python -m pytest tests/ -q
```