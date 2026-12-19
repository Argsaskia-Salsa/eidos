# Future-Letters Service

The Eidos Future-Letters Service manages future-self letters:
add/read/process/review/clear/heartbeat. Review actions support
prioritize / link-desire / delete / merge, and letters link to SOUL.md
desires (PRERS deltas). A teleological scheduler and a cron delivery
pipeline dispatch pending letters on a fixed schedule.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point (MCP server):**
  `python -m future_letters.mcp_server --transport streamable-http --port 8786`
  (the systemd unit passes the explicit `--port 8786`; the argparse default
  8783 is a **legacy value** — 8783 has no owner and must not be probed).
- **Entry point (monitor):** `python -m future_letters.http_monitor`
- **Entry point (cron delivery):** `python .../cron_deliver.py` (oneshot)
- **Entry point (pre-session check):**
  `python -m future_letters.mcp_server --tool pre_session_check` (oneshot)

## Ports

| Port | Role | Bind | Live state (snapshot) |
|------|------|------|-----------------------|
| 8786 | MCP server (streamable HTTP) | 127.0.0.1 | listening (`--port 8786` in cmdline), `active/running` |
| 8784 | HTTP monitor | 0.0.0.0 | listening, `active/running` |

`.env`: `MCP_PORT=8786`, `HTTP_MONITOR_PORT=8784` — both match reality.
Conflict resolved in the port audit: actual is 8786, **not** 8783 (the old
code default survives only in stale docs/clients).

## systemd Units

Repo copies under `services/future-letters/systemd/`:

| Unit | Type | Dependencies | Live state (snapshot) |
|------|------|--------------|-----------------------|
| `future-letters.service` | service (`Type=simple`) | `Wants=autonomy-core.service` | `active/running` |
| `future-letters-monitor.service` | service (`Type=simple`) | `Wants=future-letters.service` | `active/running` |
| `future-letters-cron.service` + `.timer` | oneshot + timer (`08:00 / 14:00 / 20:00 UTC`) | `Requires=future-letters.service` | inactive/dead; timer `active/waiting` |
| `future-letters-pre-session.service` | oneshot | `Requires=autonomy-core.service` | ⚠️ **NOT installed on host** (`LoadState=not-found`) |

⚠️ `future-letters-pre-session` exists in the repo but was never symlinked
into `~/.config/systemd/user/` — this is the single FAIL in
`docs/VERIFICATION_REPORT.md` (Finding 1). Remediation (team decision
pending): install the unit (`ln -s ... && systemctl --user daemon-reload`)
or amend the catalog to "repo template, not installed". Do not probe it via
systemd until resolved.

## Panel Endpoints (health / metrics / streams)

**MCP server, 8786** (live-probed 2026-12-19):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/mcp` | POST | ✅ 200 — MCP streamable HTTP |
| `/health`, `/metrics` | GET | ❌ 404 — server mode runs FastMCP's own app (`mcp.run`); the metrics/health `create_app()` is not wired into the served app |

**HTTP monitor, 8784** (live-probed 2026-12-19):

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health`, `/metrics`, `/ready`, `/live` | GET | ✅ all 200 (shared `add_metrics_routes`) |
| `/api/summary`, `/api/letters`, `/api/letters/{letter_id}`, `/api/scheduled`, `/api/delivery/history`, `/api/processes` | GET | ✅ |
| `/api/compact`, `/api/pre-session` | POST | ✅ |
| `/debug` → `/debug/future_letters_monitor.html` | GET | ✅ debug UI |

No WebSocket endpoints. For panel health/metrics use the monitor port
8784; the MCP port 8786 exposes `/mcp` only.

## Tests

```bash
cd services/future-letters && uv run python -m pytest tests/ -q
```