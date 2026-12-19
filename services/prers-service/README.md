# PRERS Service

Psychometric Evaluation of Recursive Reasoning Systems (PRERS) — the eidos
service that measures agent reasoning ability across the 11 canonical PRER
dimensions (`PRER-1`..`PRER-11`, Decision 1).

Phase 6 delivered the full psychometric stack: configuration
(`config.py`), the 34-item canonical bank (`items.py`), graded scoring +
IRT EAP ability estimation (`scoring.py`), MML-EM calibration
(`calibration.py`), CTT reliability + DIF (`reliability.py`), session
administration + JSONL persistence (`test_battery.py`), the real-component
dashboard (`dashboard.py`), the MCP server (`mcp_server.py`) and the CLI
(`main.py`). The legacy simulation-backed `prers.py` remains for backward
compatibility only.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point (server):** `python -m prers_service serve` (what the
  systemd unit executes); CLI subcommands via `python -m prers_service
  <subcommand>` (see below).
- **Ports:** 8795 (MCP, streamable HTTP — code default, `PRERS_` env
  prefix; no `.env`, only `.env.example`: `PRERS_PORT=8795`,
  `PRERS_DASHBOARD_PORT=8796`). 8796 (dashboard subsystem) — **not running**
  at snapshot time; do not configure the panel against it.
- **systemd:** `prers-service.service` (`Type=exec`,
  `Restart=always`), symlinked from `services/prers-service/systemd/`.
  Note: `prers-baseline.service` is duplicated under both
  `prers-service/systemd/` (`--once`) and `autonomy-core/systemd/`
  (`--daemon`).
- **Live state (snapshot 2026-12-19):** unit `active/running`, port 8795
  listening — but see the endpoint anomaly below.

### ⚠️ Live endpoint anomaly (snapshot 2026-12-19)

Every path — including `GET /health` and `POST /mcp` — currently answers
**500** with `TypeError: 'FastMCP' object is not callable` (uvicorn ASGI2
middleware wrapping). The running process (started 2026-12-12,
`-m prers_service.main`) predates the current repo code, which wraps
`server.streamable_http_app()` in `HealthASGIMiddleware` (+ fail-soft
`MetricsASGIMiddleware`). A restart onto current code is required before
the panel can trust this service's endpoints; until then treat 8795 as
*up but unhealthy*.

### Panel endpoints (intended, from current code)

| Endpoint | Method | Status |
|----------|--------|--------|
| `/health` | GET | ✅ `HealthASGIMiddleware` answers without touching the MCP stack (systemd watchdog) |
| `/metrics` | GET | ✅ fail-soft `MetricsASGIMiddleware` (shared registry, build-info labels) |
| `/mcp` | POST | ✅ MCP streamable HTTP (8 psychometric tools + `health_check`) |

No WebSocket endpoints.

## CLI

```bash
python -m prers_service <subcommand> [options]
```

| Subcommand    | Purpose                                                        |
|---------------|----------------------------------------------------------------|
| `assess`      | Full assessment (battery + scorer + IRT θ/SE + norms)          |
| `calibrate`   | MML-EM IRT calibration from session JSONL (2PL/3PL)            |
| `reliability` | CTT α/ω/SEM + Mantel-Haenszel/logistic DIF                     |
| `dashboard`   | Latest profile, persisted trends, norm summaries               |
| `test`        | Administer the battery; print session + result                 |
| `norms`       | Show or update the persistent normative baselines              |
| `report`      | Export a psychometric report (json / csv / report)             |
| `serve`       | Run the MCP server (streamable HTTP + `/health`)               |

`assess` and `test` take responses from a JSON file (`--responses`,
fail-closed: unanswered items score as errors, never fabricated) or derive
them deterministically from observed state (`--system-state` /
`--coupling-state`). Every subcommand supports `--help`.

Artifact paths (sessions, calibration, norms, assessments) come from
`config/prers.yaml` / `PRERS_*` env vars; defaults live under
`~/.config/eidos/prers/`.

## MCP server

`python -m prers_service serve` exposes eight psychometric tools plus a
health check via FastMCP (streamable HTTP, default port 8795):
`run_prers_assessment`, `get_prers_dashboard`, `run_reliability_analysis`,
`run_irt_calibration`, `run_test_battery`, `update_norms`,
`generate_test_battery`, `export_prers_report`, `health_check`.
`GET /health` answers the systemd watchdog without touching the MCP stack.

## Systemd (user units)

`systemd/` contains user-service units using `%h` paths and the project
venv (`../.venv/bin/python`):

- `prers-service.service` — the MCP server (`Restart=always`).
- `prers-baseline.service` — oneshot collection via the autonomy-core
  baseline collector (`--once`).
- `prers-baseline.timer` — hourly with 5-minute randomization
  (`RandomizedDelaySec=300`, `Persistent=true`).

Install:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/prers-*.service systemd/prers-baseline.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now prers-baseline.timer
```

Live states (snapshot): `prers-service.service` `active/running`;
`prers-baseline.service` oneshot `active/running` after trigger;
`prers-baseline.timer` `active/running`.

## Tests

```bash
cd services/prers-service
../../.venv/bin/python -m pytest tests -q
```

Coverage gate: ≥90% per module (`dashboard`, `mcp_server`, `main`).