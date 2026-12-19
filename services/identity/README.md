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
`scripts/run_crystallization.py`). The Dream Cycle is driven by an installed
systemd timer (`dream-cycle.timer`, active); the Crystallization timer unit
exists in the repo but is **not installed** on this host (see systemd
section).

## Entry Point

| Role | Command |
|------|---------|
| MCP server (port 8785) | `python -m identity.mcp_server` |
| HTTP monitor (port 8776) | `python -m identity.http_monitor` |
| Dream Cycle (oneshot) | `python scripts/run_dream_cycle.py` |
| Crystallization (oneshot) | `python scripts/run_crystallization.py` |

## Ports

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00) and by
direct re-probe on 2026-12-19 ~22:45 EET.

| Port | Role | Bind | Live state (2026-12-19 snapshot) |
|------|------|------|----------------------------------|
| 8785 | MCP server (streamable HTTP) | 0.0.0.0 | listening; systemd user service `identity.service` active/running (pid 1470121) |
| 8776 | HTTP monitor | 0.0.0.0 | listening; systemd user service `identity-monitor.service` active/running (pid 146780) |

Notes:

- The MCP port is hardcoded in `uvicorn.run` (`mcp_server.py`, 8785);
  `.env` `IDENTITY_MCP_PORT=8785` agrees but is not the effective source.
- 8782 is **temporal-store's** port — older docs listed identity as 8782;
  that was a docs error, resolved in the port audit.
- `.env` client refs: `HINDSIGHT_URL=http://localhost:8888` (external
  Hindsight memory bank), `LLM_GATEWAY_URL=http://localhost:8768/mcp`
  (Eidos LLM Gateway — correct).

## systemd Units

User-level units; repo copies under `services/identity/systemd/`, installed
via symlink into `~/.config/systemd/user/`. Live state re-verified
2026-12-19 ~22:45 EET (`systemctl --user`):

| Unit | Type | Dependencies | Live state (2026-12-19 snapshot) |
|------|------|--------------|----------------------------------|
| `identity.service` | service (`Type=simple`) | `network.target` | `active/running`, enabled, since 2026-12-13 15:42 EET; ExecMainPID 1470121 (MCP :8785) |
| `identity-monitor.service` | service (`Type=simple`) | `Wants=identity.service` | `active/running`, enabled, since 2026-12-10 16:26 EET; ExecMainPID 146780 (HTTP :8776); installed copy identical to repo |
| `dream-cycle.service` + `.timer` | oneshot + timer (`OnCalendar=05:00`) | `Requires=identity.service` | service `inactive/dead` (linked); timer `active/waiting`, enabled, since 2026-12-10 13:19 EET |
| `identity-crystallization.service` + `.timer` | oneshot + timer (`OnCalendar=06:30`) | `After=identity.service` | **not installed** (`LoadState=not-found`); unit files exist in the repo only — symlink + `daemon-reload` required to activate |

Both live listeners run inside their systemd user unit scopes (verified via
`/proc/<pid>/cgroup` → `app.slice/identity.service` and
`app.slice/identity-monitor.service`); they are not bare processes.

`identity.service` `EnvironmentFile` now points at `services/identity/.env`
(corrected from the earlier `services/eidos-gateway/.env` reference — see
kanban task t_7f87508d; unit file fixed and `daemon-reload` applied). The
running instance (started 2026-12-13) predates the fix, so it still carries
the old environment; one `systemctl --user restart identity.service` will
pick up the corrected directive — restart deferred to the operator.

## Panel Endpoints (health / metrics / streams)

**MCP server, 8785** (live-probed 2026-12-19):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health` | GET | ✅ 200 — `{"status": "healthy", "service": "identity", "port": 8785}` |
| `/mcp` | POST | ✅ MCP streamable-HTTP endpoint |
| `/metrics` | GET | ❌ 404 — not wired in the MCP server (known route-surface gap, not an outage) |

**HTTP monitor, 8776** (live-probed 2026-12-19, re-probed ~22:45 EET):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health`, `/metrics`, `/ready`, `/live` | GET | ✅ all 200 (shared `add_metrics_routes`) |
| `/api/identity`, `/api/voices`, `/api/processes`, `/api/soul` | GET | ✅ 200 |
| `/api/deliberate` | POST | ✅ registered (`http_monitor.py:194`) |
| `/api/deliberate/stream` | POST | ✅ SSE-style chunked streaming (not WebSocket) |
| `/api/deliberate/history` | GET | ✅ 200 |
| `/api/dream/status` | GET | ✅ 200 |
| `/api/dream/run` | POST | ✅ registered (`http_monitor.py:198`) |
| `/debug/identity_monitor.html` | GET | ✅ 200 — debug UI |
| `/debug` (bare) | GET | ⚠️ 403 in the live instance (static mount active; redirect route not effective in the running process); use the full `.html` path |
| `/` | GET | ✅ 302 → `/debug/identity_monitor.html` |
| `/mcp` | — | ❌ 404 — not present on the monitor |

No WebSocket endpoints on either port. For panel scraping use 8776
(`/metrics`); 8785 exposes `/health` (and the MCP protocol on `/mcp`) only —
metrics live exclusively on the 8776 HTTP monitor.

## Tests

```bash
cd services/identity && ../../.venv/bin/python -m pytest tests -q
```

Last run: 2026-12-19 ~22:45 EET — **842 passed, 4 skipped, 0 failed** in
10.27s (exit code 0).