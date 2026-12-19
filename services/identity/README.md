# Identity Service

The Eidos Identity Service is the foundational identity and deliberation
service. It manages bicameral deliberation across five voices (Tatsuya,
Miyuki, Erika, Mikihiko, Pixie), the evolution vector (PRERS dimensions),
SOUL.md persistence, and deliberation history. LLM access goes through the
Eidos LLM Gateway (`eidos-gateway`, MCP 8768) via
`eidos_shared.llm_gateway_client.SharedLLMGateway`.

The service also hosts the nightly consciousness pipeline: Dream Cycle v2
(NREM → REM → Postmortem → Mental Model Audit, `scripts/run_dream_cycle.py`)
and Offline Crystallization (WhiteNoiseField synthesis,
`scripts/run_crystallization.py`), both driven by systemd timers.

## Entry Point

| Role | Command |
|------|---------|
| MCP server (port 8785) | `python -m identity.mcp_server` |
| HTTP monitor (port 8776) | `python -m identity.http_monitor` |
| Dream Cycle (oneshot) | `python scripts/run_dream_cycle.py` |
| Crystallization (oneshot) | `python scripts/run_crystallization.py` |

## Ports

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

| Port | Role | Bind | Live state (snapshot) |
|------|------|------|-----------------------|
| 8785 | MCP server (streamable HTTP) | 0.0.0.0 | listening, `active/running` |
| 8776 | HTTP monitor | 0.0.0.0 | listening, `active/running` (NRestarts=1862, historical) |

Notes:

- The MCP port is hardcoded in `uvicorn.run` (`mcp_server.py`, 8785);
  `.env` `IDENTITY_MCP_PORT=8785` agrees but is not the effective source.
- 8782 is **temporal-store's** port — older docs listed identity as 8782;
  that was a docs error, resolved in the port audit.
- `.env` client refs: `HINDSIGHT_URL=http://localhost:8888` (external
  Hindsight memory bank), `LLM_GATEWAY_URL=http://localhost:8768/mcp`
  (Eidos LLM Gateway — correct).

## systemd Units

User units; repo copies under `services/identity/systemd/`, installed via
symlink into `~/.config/systemd/user/`.

| Unit | Type | Dependencies | Live state (snapshot) |
|------|------|--------------|-----------------------|
| `identity.service` | service (`Type=simple`) | `network.target` | `active/running` |
| `identity-monitor.service` | service (`Type=simple`) | `Wants=identity.service` | `active/running` |
| `dream-cycle.service` + `.timer` | oneshot + timer (`OnCalendar=05:00`) | `Requires=identity.service` | inactive/dead; timer `active/waiting` |
| `identity-crystallization.service` + `.timer` | oneshot + timer (`OnCalendar=06:30`) | `After=identity.service` | (timer-driven, no port) |

Known anomaly (documented, out of scope for docs): `identity.service`
`EnvironmentFile` points at `services/eidos-gateway/.env` instead of
`services/identity/.env`. Port-wise harmless (8785 is hardcoded), likely a
mistake worth fixing — see `docs/port_audit.json` → `operational_findings`.

## Panel Endpoints (health / metrics / streams)

**MCP server, 8785** (live-probed 2026-12-19):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health` | GET | ✅ 200 — `{"status": "healthy", "service": "identity", "port": 8785}` |
| `/mcp` | POST | ✅ MCP streamable-HTTP endpoint |
| `/metrics` | GET | ❌ 404 — not wired in the MCP server |

**HTTP monitor, 8776** (live-probed 2026-12-19):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health`, `/metrics`, `/ready`, `/live` | GET | ✅ all 200 (shared `add_metrics_routes`) |
| `/api/identity`, `/api/voices`, `/api/processes`, `/api/soul` | GET | ✅ |
| `/api/deliberate` | POST | ✅ |
| `/api/deliberate/stream` | POST | ✅ SSE-style chunked streaming (not WebSocket) |
| `/api/deliberate/history`, `/api/dream/status` | GET | ✅ |
| `/api/dream/run` | POST | ✅ |
| `/debug` → `/debug/identity_monitor.html` | GET | ✅ debug UI |

No WebSocket endpoints on either port. For panel scraping use 8776
(`/metrics`); 8785 exposes `/health` only.

## Tests

```bash
cd services/identity && ../../.venv/bin/python -m pytest tests -q
```