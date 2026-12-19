# Future-Letters Service

The Eidos Future-Letters Service manages future-self letters:
add/read/process/review/clear/heartbeat. Review actions support
prioritize / link-desire / delete / merge, and letters link to SOUL.md
desires (PRERS deltas). A teleological scheduler and a cron delivery
pipeline dispatch pending letters on a fixed schedule.

## Entry points

Commands run from `services/future-letters/` in the uv-managed
environment (`uv run python ...`, or
`%h/projects/eidos/.venv/bin/python`).

| Component | Command | Transport / port |
|-----------|---------|------------------|
| MCP server | `python -m future_letters.mcp_server --transport streamable-http --port 8786` | streamable-http on 8786 |
| HTTP monitor | `python -m future_letters.http_monitor` | HTTP on 8784 |
| Cron delivery (oneshot) | `python src/future_letters/cron_deliver.py` | invoked by `future-letters-cron.timer` |
| Pre-session check (repo template, not installed) | `python -m future_letters.mcp_server --tool pre_session_check` | oneshot unit only |

Port `8783` is the legacy argparse default and has **no owner** — it must
not be probed or used. The deployed services bind `8786` (MCP) and
`8784` (monitor) exclusively.

Config: `FutureLettersConfig` (pydantic-settings) reads only
`FUTURE_LETTERS_`-prefixed variables (e.g. `FUTURE_LETTERS_WINDOW_MINUTES`)
from the service-local `.env` — git-ignored, never committed; committed
template: `.env.example`. The template lists `MCP_PORT` /
`HTTP_MONITOR_PORT`, but no code path consumes them: runtime ports are
fixed by the systemd `ExecStart` (`--port 8786` for MCP) and the
monitor's code default (8784).

## Ports

| Port | Role | Bind | Live state |
|------|------|------|------------|
| 8786 | MCP server (streamable HTTP) | 127.0.0.1 | listening, `active/running` (`--port 8786` in cmdline) |
| 8784 | HTTP monitor | 0.0.0.0 | listening, `active/running` |
| 8783 | legacy default — unowned | — | free, no process bound |

## systemd units (user-level, `~/.config/systemd/user/`)

Repo copies live under `services/future-letters/systemd/`.

| Unit | Type | Dependencies | Live state |
|------|------|--------------|------------|
| `future-letters.service` | `Type=simple` | `Wants=autonomy-core.service`; `After=network.target autonomy-core.service` | active (running), enabled |
| `future-letters-monitor.service` | `Type=simple` | `Wants=future-letters.service` | active (running), enabled |
| `future-letters-cron.timer` | timer | `OnCalendar=*-*-* 08:00:00, 14:00:00, 20:00:00 UTC` | active (waiting), enabled |
| `future-letters-cron.service` | oneshot | `Requires=future-letters.service` | inactive between runs (normal for a oneshot) |
| `future-letters-pre-session.service` | oneshot | `Requires=autonomy-core.service` | **NOT installed** on host |

`future-letters-pre-session.service` exists in the repo but was never
symlinked into `~/.config/systemd/user/`; there is no unit to probe via
systemd — treat it as "repo template, not installed".

## Endpoint verification (live-probed, 2026-12-19)

| Port | Endpoint | Method | Status | Note |
|------|----------|--------|--------|------|
| 8786 | `/mcp` | POST (MCP `initialize`) | 200 | streamable-http handshake |
| 8786 | `/mcp` | GET (bare) | 400 | `Missing session ID` — protocol-correct streamable-http behavior |
| 8786 | `/health` | GET | 404 | not wired into the served FastMCP app |
| 8786 | `/metrics` | GET | 404 | not wired into the served FastMCP app |
| 8784 | `/health` | GET | 200 | shared health/metrics routes |
| 8784 | `/metrics` | GET | 200 | |
| 8784 | `/ready` | GET | 200 | |
| 8784 | `/live` | GET | 200 | |
| 8784 | `/api/letters` | GET | 200 | real letter data |
| 8784 | `/api/summary` | GET | 200 | |
| 8784 | `/debug` | GET | 403 | deviation — `add_static("/debug/", …)` shadows the redirect handler |
| 8784 | `/debug/future_letters_monitor.html` | GET | 200 | debug UI itself is reachable |

The MCP port 8786 exposes `/mcp` only; health/metrics live on the monitor
port 8784. Full verification details:
`services/future-letters/VERIFY_FINDINGS.md` (commit 650b203).

## Tests

```bash
cd services/future-letters && uv run python -m pytest tests/ -q
```

Latest run (2026-12-19, Python 3.11.16, uv-managed env, commit 5da117f):

| Metric | Value |
|--------|-------|
| Exit code | 0 |
| Passed | 71 |
| Failed | 0 |
| Errors | 0 |
| Skipped | 0 |
| Duration | 0.72s |

Verdict: **suite passes**. Tests are unit-level and require no live
services (ports 8784/8786 not needed). Result matches the 2026-12-17
repository-wide audit (future-letters: 71 passed). Full output:

```
.......................................................................  [100%]
71 passed in 0.72s
```

Details: `services/future-letters/TEST_RESULTS.md`.
