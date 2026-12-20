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

## Source of truth

Claims in this document were verified against `services/prers-service/`
in repository `/home/erika/projects/eidos` at commit `cbb3d2d`, plus live
probes of the running unit (2026-12-19, ~23:03–23:06 EET). Each section
carries a traceability note to the parent verification tasks (see
«Claim traceability» below); items that could not be confirmed as
repository-stable facts are marked explicitly in «Unchecked items».

## Deployment

- **Entry point (server):** `python -m prers_service serve` (what the
  systemd unit executes); CLI subcommands via `python -m prers_service
  <subcommand>` (see «CLI»).
- **Ports:** 8795 (MCP, streamable HTTP — code default `port: 8795` in
  `config/prers.yaml:9`, `PRERS_` env prefix; `.env.example` only, no
  `.env`: `PRERS_PORT=8795`, `PRERS_DASHBOARD_PORT=8796`). 8796
  (dashboard subsystem) — **not running** at snapshot time: no listener on
  the port (connection refused); do not configure the panel against it.
- **systemd:** `prers-service.service` (`Type=exec`, `Restart=always`,
  `RestartSec=5`), symlinked from
  `services/prers-service/systemd/` into `~/.config/systemd/user/`.
  `prers-baseline.service` is duplicated under both
  `prers-service/systemd/` (`--once`) and `autonomy-core/systemd/`
  (`--daemon`) — see D3 below.
- **Live state (2026-12-19, post-fix):** unit `active/running` on commit
  `cbb3d2d`; port 8795 answers `/health`, `/metrics` and `GET /mcp` with
  200 (verified live, zero `TypeError` in the journal of the new pid).

### Endpoint anomaly — resolved 2026-12-19 (t_7d848568)

Until 2026-12-19 every path answered **500** with
`TypeError: 'FastMCP' object is not callable`: the running process (started
2026-12-12 as `-m prers_service.main`) predated the repo code and had been
handed the bare `FastMCP` object as its uvicorn ASGI app. The current code
composes the proper stack (`build_asgi_app`): the FastMCP
`streamable_http_app()` wrapped by `MCPProbeASGIMiddleware` →
`HealthASGIMiddleware` → fail-soft `MetricsASGIMiddleware`. The unit was
restarted onto this code and all three endpoints verified 200. The errors
remain in the journal only as residue of the old pid.

### Panel endpoints (verified live, 2026-12-19 ~23:03–23:06 EET)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/health` | GET | 200 JSON | `{"status": "healthy", "service": "prers-service"}`; `HealthASGIMiddleware` answers without touching the MCP stack (systemd watchdog) |
| `/metrics` | GET | 200 | Prometheus `text/plain`, 1633 B, 15 metric families; fail-soft `MetricsASGIMiddleware` |
| `/mcp` | GET | 200 JSON | `MCPProbeASGIMiddleware` probe: service description + tool surface (session-less, non-SSE) |
| `/mcp` | POST | 200 | MCP streamable-HTTP JSON-RPC; full handshake verified (initialize 200 SSE, `tools/list` 200 = 9 tools, `DELETE` 200) |

Protocol boundaries confirmed: session-bound GET + `Accept: text/event-stream` → 200 SSE stream; session-bound GET + `Accept: application/json` → 406; session-less GET + SSE → 400 (`Missing session ID`); WebSocket upgrade → 403; `GET /` → 404. **No WebSocket endpoints.**

## CLI

```bash
python -m prers_service <subcommand> [options]
```

| Subcommand | Purpose | Key options |
|------------|---------|-------------|
| `assess` | Full assessment (battery + scorer + IRT θ/SE + norms) | `--agent-id` (req), `--responses` (JSON, fail-closed), `--system-state`, `--coupling-state`, `--dimension`, `--output` |
| `calibrate` | MML-EM IRT calibration from session JSONL (2PL/3PL) | `--sessions` (req), `--output` (req), `--model` (2PL\|3PL, default 3PL), `--max-iter`, `--tolerance` |
| `reliability` | CTT α/ω/SEM + Mantel-Haenszel/logistic DIF | `--sessions` (req), `--dimension`, `--bootstrap`, `--seed`, `--dif-group` |
| `dashboard` | Latest profile, persisted trends, norm summaries | `--agent-id` (req), `--n-trends` (default 10), `--output` |
| `test` | Administer the battery; print session + result | `--agent-id` (req), `--responses` (req), `--dimension`, `--no-save`, `--output` |
| `norms` | Show or update persistent normative baselines | `--dimension` (req), `--scores`, `--output` |
| `report` | Export a psychometric report (json/csv/report) | `--agent-id` (req), `--format` (json\|csv\|report, default json), `--output` |
| `serve` | Run the MCP server (streamable HTTP + `/health`, `/metrics`, `/mcp` probe) | `--host`, `--port` |

Exit codes: 0 success, 1 data/file/validation errors, 2 argparse usage.
Every subcommand supports `--help`.

**Response sources (D1 — see «Unchecked items» below):** `assess` accepts
responses from `--responses` JSON **or** from observed state via
`--system-state`/`--coupling-state` (`main.py:63-90`). `test` requires
`--responses` only — it does **not** support `--system-state`/`--coupling-state`
(`main.py:131-146`, parser `main.py:227-233`).

Artifact paths (sessions, calibration, norms, assessments) come from
`config/prers.yaml` / `PRERS_*` env vars; defaults live under
`~/.config/eidos/prers/`.

## MCP server

`python -m prers_service serve` exposes eight psychometric tools plus a
health check via FastMCP (streamable HTTP, default port 8795):
`run_prers_assessment`, `get_prers_dashboard`, `run_reliability_analysis`,
`run_irt_calibration`, `run_test_battery`, `update_norms`,
`generate_test_battery`, `export_prers_report`, `health_check`
(9 tools total). Server info: `prers-service` v1.30.0,
`protocolVersion 2025-06-18`.

The composed ASGI stack (`build_asgi_app`, `mcp_server.py:349`)
additionally answers `GET /health` (systemd watchdog), `GET /metrics`
(Prometheus, fail-soft) and plain `GET /mcp` (operational probe: JSON
service description + tool surface) with 200, while the MCP JSON-RPC
channel and SSE streams pass through untouched
(`MCPProbeASGIMiddleware`, `mcp_server.py:272`).

Input-validation failures return `{"error": ...}` payloads (graceful MCP
contract); `run_test_battery` is fail-closed — items missing from the
`responses` map are recorded as error responses, never fabricated.

## Systemd (user units)

`systemd/` contains user-service units using `%h` paths and the project
venv (`%h/projects/eidos/.venv/bin/python`):

- `prers-service.service` — the MCP server (`Type=exec`, `Restart=always`,
  `RestartSec=5`; `WorkingDirectory` and `PYTHONPATH` point at the service
  source tree).
- `prers-baseline.service` — oneshot baseline collection
  (`autonomy_core.prers_baseline_collector --once`; note D3 below about
  which copy is live).
- `prers-baseline.timer` — hourly with 5-minute randomization
  (`OnCalendar=hourly`, `RandomizedDelaySec=300`, `AccuracySec=1m`,
  `Persistent=true`; `WantedBy=timers.target`; note D2 below about the
  duplicated copy).
- `prers-baseline-evening.timer` — daily evening baseline collection
  (`OnCalendar=*-*-* 17:10:00`, `AccuracySec=1m`, `Persistent=true`; runs
  `prers-baseline.service --once` every evening at 17:10 local time).

Install:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/prers-*.service systemd/prers-baseline.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now prers-baseline.timer
```

Live states (snapshot): `prers-service.service` `active/running`;
`prers-baseline.timer` `active/running`; `prers-baseline.service` oneshot
`active/running` after trigger.

## Psychometrics

- **11 dimensions** (PRER-1..PRER-11; `scoring.py:300-312`,
  `config/prers.yaml:25-35`, Decision 1):

| Dimension | Name | Pass threshold (min mean item score) |
|-----------|------|--------------------------------------|
| PRER-1 | Objectness | 0.6 |
| PRER-2 | Agentness | 0.6 |
| PRER-3 | Geometry | 0.6 |
| PRER-4 | Topology | 0.6 |
| PRER-5 | Numbers | 0.7 |
| PRER-6 | Social | 0.6 |
| PRER-7 | Compositionality | 0.5 |
| PRER-8 | Abstraction | 0.6 |
| PRER-9 | Causal | 0.5 |
| PRER-10 | Meta-learning | 0.5 |
| PRER-11 | Reflexivity | 0.5 |

- **Item bank:** 34 items (31 ported + 3 new PRER-11), `items.py:99`,
  `config/items.jsonl`.
- **IRT:** EAP ability estimation θ/SE (`estimate_theta_eap`,
  `scoring.py:440-460`); MML-EM calibration, 2PL/3PL (`calibration.py`;
  config `irt_model: "3PL"` default).
- **CTT:** Cronbach α, McDonald ω, SEM, item-total
  (`reliability.py:88-105, 211-229, 262-290, 612-630`).
- **DIF:** Mantel-Haenszel + logistic regression
  (`reliability.py:380-443, 445-498`).
- **Normative base:** `NormativeDatabase` (`dashboard.py:76-242`),
  persistent baselines in `~/.config/eidos/prers/norms.jsonl`;
  `norm_update_min_samples: 30`, `norm_decay_days: 30`.
- **Legacy:** `prers.py` kept for backward compatibility only.

## Tests

```bash
cd services/prers-service
../../.venv/bin/python -m pytest tests -q
```

- Test directory: `services/prers-service/tests/` — full suite.
- Verified result (parent task t_510b550d, commit `cbb3d2d`, coverage
  7.18.0): **474 passed / 0 failed, 16.23 s**.
- Coverage gate: ≥90% per module (`dashboard`, `mcp_server`, `main`):

| Module | Stmts | Covered | Miss | Coverage | Gate ≥90% | Verdict |
|--------|-------|---------|------|----------|-----------|---------|
| `src/prers_service/dashboard.py` | 301 | 300 | 1 (L482) | 99.67% | PASS | ✅ passes |
| `src/prers_service/main.py` | 149 | 149 | 0 | 100.00% | PASS | ✅ passes |
| `src/prers_service/mcp_server.py` | 140 | 136 | 4 (L178-179, L369-370) | 97.14% | PASS | ✅ passes |
| **Total (3 modules)** | 590 | 585 | 5 | **99.15%** | PASS | ✅ |

Method: `coverage run -m pytest tests -q` (coverage 7.18.0, shared venv
py3.11, `env -u PYTHONPATH -u PYTHONHOME`; `COVERAGE_FILE` in task
workspace; repository untouched). Full report: parent task artifact
`coverage_report_1.md`.

## Unchecked items (explicit)

The following points were examined during audit/verification and could not
be confirmed as repository-stable facts; they are marked explicitly rather
than silently dropped:

- **D1 — `test` lacks `--system-state`/`--coupling-state`.** Earlier README
  text implied both `assess` and `test` derive answers from observed
  state. Fact: only `assess` supports those flags (`main.py:63-90`);
  `test` requires `--responses` only (`main.py:131-146`, parser
  `main.py:227-233`). The CLI table above reflects the corrected, split
  behaviour.

- **D2 — `RandomizedDelaySec` syntax differs between timer copies.**
  `services/prers-service/systemd/prers-baseline.timer:8`:
  `RandomizedDelaySec=300`; `services/autonomy-core/systemd/
  prers-baseline.timer:8`: `RandomizedDelaySec=5m`. Values are equivalent
  (300 s = 5 m); README documents the `prers-service` copy only.

- **D3 — Live baseline installation source.** Install instructions copy
  `prers-baseline.service` (`--once`) from
  `services/prers-service/systemd/`, but the live unit in
  `~/.config/systemd/user/` is symlinked to
  `services/autonomy-core/systemd/prers-baseline.service` (`--daemon`).
  `--once` vs `--daemon` remain two distinct deployment variants; choose
  the copy deliberately.

- **D4 — Coverage gate ≥90% is not fixed in repository config.** No
  `.coveragerc`, `setup.cfg`, `pytest.ini`, or
  `[tool.pytest.ini_options]` coverage section exists under
  `services/prers-service/`; the gate was verified externally (task
  t_510b550d) and is not enforced by CI config in the repo. To make it a
  hard gate, add e.g. `addopts = --cov=prers_service --cov-fail-under=90`
  to `pyproject.toml`.

## Claim traceability (assertions → parent tasks)

| Claim block | Verified in | Parent task |
|-------------|-------------|-------------|
| Ports 8795/8796, live unit state | live `curl` + `ss` + journal audit | t_e2b3db5f |
| Endpoints `/health`, `/metrics`, `/mcp` (GET/POST), protocol boundaries, 9 MCP tools | live handshake probes | t_e2b3db5f |
| Endpoint anomaly history (`FastMCP` TypeError, `build_asgi_app`) | journal + code | t_e2b3db5f, t_709d686b |
| 8 CLI subcommands + options; assess/test state flags (D1) | `main.py:196-250`, `--help` | t_709d686b |
| 11 PRER dimensions, IRT EAP, CTT/DIF, normative base, item bank | `scoring.py`, `reliability.py`, `dashboard.py`, `config/prers.yaml` | t_709d686b |
| systemd units (`Restart=always`, `--once`/`--daemon`, timer syntax D2) | `systemd/` + live symlinks | t_709d686b |
| Coverage per module ≥90% (474/0; D4) | `coverage run -m pytest`, coverage 7.18.0 | t_510b550d |

All other statements in this README were cross-checked against repository
files during audit t_709d686b with status «matches».

---
*Updated 2026-12-19 by Miyuki Shiba (profile `miyuki`, Hermes Agent) from
verified findings of parent tasks t_709d686b, t_e2b3db5f, t_510b550d.
Repository state: commit `cbb3d2d`, working tree of `prers-service`
unchanged by this rewrite.*
