# Apperception Service

The Eidos Apperception Service performs apperception/consciousness processing: raw perceptual input is synthesized through the `ApperceptionLayer` (with `filter` and `whitenoise` components) into apperceptive masses, with coherence/ground-alignment checks and self-awareness gating. It exposes the G1 §4 state-vector contract endpoint and streams synthesis events to monitoring clients.

## Role in the system

- **Service-level dependencies:** none (foundational). The systemd unit declares only `After=`/`Wants=network.target`; no other eidos service is required to start apperception.
- **Reverse dependency:** `autonomy-core` consumes apperception — it polls `/api/state/apperception_vector` each tick (100 ms timeout) to obtain the synthesized state vector. Apperception is therefore a **Level 1 (foundational) component for autonomy-core**.
- **Python package dependencies** (`pyproject.toml`): `eidos-shared`, `numpy>=1.26.0`, `pyyaml>=6.0`, `fastmcp>=0.1.0`.
- **Entry point:** `python -m apperception.mcp_server` (`main()` at `src/apperception/mcp_server.py:205–209`).
- **systemd:** `apperception.service` (`Type=simple`, no `EnvironmentFile`), installed in `~/.config/systemd/user/`; repo file `services/apperception/systemd/apperception.service`.

## Port and environment configuration

- **Listen port:** `0.0.0.0:8780`, confirmed live via `ss -tlnp` (owner pid 1897, fd=6).
- **Port source:** HARDCODED at `src/apperception/mcp_server.py:209`:
  ```python
  uvicorn.run(create_app(), host="0.0.0.0", port=8780, log_level="info")
  ```
  The startup log line at :207 also prints "port 8780".
- **`.env` handling:** `.env` exists (`MCP_PORT=8780`, `LOG_LEVEL=INFO`) but is **never read for server startup**: no `load_dotenv`/`MCP_PORT` reference anywhere in apperception code, and the systemd unit has no `EnvironmentFile=`. The agreement between `.env` and the live port is coincidental.
- **Config fields:** `ApperceptionConfig()` (`mcp_server.py:20`) uses pydantic `BaseServiceSettings` with `env_file=".env"` (`shared/src/eidos_shared/config.py:19–21`), so config *fields* honor `.env` from cwd — but the port and log level passed to `uvicorn.run` in `main()` are hardcoded literals.

## Endpoints (code wiring vs. live status)

All route registrations are in `src/apperception/mcp_server.py` (verified by grep over `src/`). Live status below is from the probe of 2026-12-19 against the running process (pid 1897, started 2026-12-10 13:45, i.e. **stale relative to current code**).

Verification markers: `[verified: runtime]` = confirmed against the live process; `[verified: code]` = present in current repo code; `[pending restart]` = wired in code but absent at runtime until `apperception.service` is restarted; `[unverified]` = not yet confirmed.

| Endpoint | Method | Code wiring (`mcp_server.py`) | Live status (2026-12-19 probe) | Verification |
|---|---|---|---|---|
| `/mcp` | POST (streamable HTTP) | `app = mcp.http_app()` at :175; `mcp = FastMCP("apperception")` at :18; 5 tools via `@mcp.tool()` at :77, :110, :118, :126, :135 | POST `initialize` → 200 SSE (`serverInfo {name: apperception, version: 4.2.7}`, `protocolVersion 2025-03-26`); `tools/call health_check` → 200 `{"status":"healthy","service":"apperception"}`; bare GET → 400 `Missing session ID` (protocol-correct) | verified: runtime |
| `/events/stream` | WebSocket | `add_websocket_route("/events/stream", events_stream)` at :187; handler `events_stream` at :147–158; broadcasts to `_ws_clients` (:32) | WS connected; received `{"type":"connected","event_types":[10 types]}`; live broadcast of `health_check` event verified after MCP `tools/call` | verified: runtime (note: running process advertises 10 event types; current code lists 11 — stale-process lag) |
| `/api/state/apperception_vector` | GET | `add_route(..., methods=["GET"])` at :190–194; handler `apperception_vector_route` at :160–170 | 404 at runtime — process predates route commit `4b98f60` (2026-12-15). Even on current code returns 404 `{"status":"unavailable"}` by design until a vector is first synthesized | verified: runtime + code-wired; unavailable-by-design until first synthesis |
| `/tests/debug` | GET (mount) | `app.router.mount("/tests/debug", StaticFiles(...))` at :200, conditional on dir existing (:198–199) | Root → 307 → `/tests/debug/` → 404 (`StaticFiles html=True` needs `index.html`; dir has only `monitor.html` — defect present in current code too). Direct `GET /tests/debug/monitor.html` → 200 (23,288 B) | verified: runtime; defect in current code |
| `/health`, `/metrics` (plus `/ready`, `/live` via shared helper) | GET | `add_metrics_routes(app, "apperception")` at :182, imported from `eidos_shared.mcp` at :180; wrapped in fail-soft try/except at :179–184 ("metrics must never break synthesis") | 404 Not Found at runtime — process predates commit `f5e0ea4` (2026-12-18) that added `add_metrics_routes` | verified: runtime 404; [pending restart] to load current code |

No other route registrations exist in the service.

### Known runtime-pending items

1. **Restart `apperception.service`** to load current code, then re-probe: `/health` and `/metrics` are expected to come up; `/api/state/apperception_vector` becomes available (404-unavailable until first synthesis, then 200). The metrics attachment is fail-soft and untested at runtime — verify post-restart.
2. **`/tests/debug` root 404** is caused by missing `index.html` (only `monitor.html` exists). Fix option: add `index.html` or rename `monitor.html` → `index.html`.

## 5-stage synthesis

Canonical source: `ApperceptionLayer` class docstring, `src/apperception/layer.py:593–601`:

1. **PERCEPTION** — raw input
2. **APPERCEPTIVE MASS** — accumulated experience
3. **SYNTHESIS** — `WhiteNoiseField` + `ApperceptionFilter`
4. **SELF-AWARENESS** — "I am synthesizing this" (refusal space)
5. **CRYSTALLIZATION** → Action (or None)

Step implementations in `layer.py`: Step 1 PERCEPTION at :683; Step 3 SYNTHESIS at :702; Step 5 CRYSTALLIZATION→ACTION at :781.

## Tests

Exact command:

```bash
cd services/apperception && ../../.venv/bin/python -m pytest tests -q
```

- Test directory: `services/apperception/tests/` — `conftest.py` + 7 test modules (`test_apperception_layer`, `test_config`, `test_filter`, `test_integration`, `test_layer`, `test_mcp_server`, `test_whitenoise`) + `debug/monitor.html` (served at `/tests/debug`).
- Live-verified result (2026-12-19): **152 passed in 1.18s, exit code 0** (`verified: runtime`).
- `pyproject.toml` pytest config: `asyncio_default_fixture_loop_scope = "function"`, marker `slow`.
- Repo-wide caveat: `pytest-cov` breaks numpy in this repo's venv — use `coverage run -m pytest --no-cov` if coverage is needed.

## Source of truth

`docs/port_audit.json` (c0a7c53), live re-verified in `docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00). Line numbers in this README refer to `services/apperception/src/apperception/mcp_server.py` (213 lines) and `services/apperception/src/apperception/layer.py` (1277 lines) as of the probe date.
