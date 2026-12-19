# Generative-FS Service

The Eidos Generative-FS Service is an AI-powered generative file system: file operations (create/read/update/search over the workspace) assisted by LLM composition, exposed as MCP tools. It runs as a daemon over MCP streamable HTTP.

## Deployment

Source of truth: the current repo code under `services/generative-fs/src/` and the service test suite under `services/generative-fs/tests/` (commit `b2f19a5`, 22 passed / 0 failed). Endpoint claims below are verified by the test suite, not by a stale runtime snapshot.

- **Entry point:** `python -m generative_fs.main` (`main()` at `src/generative_fs/main.py:234`). Uvicorn is given the callable ASGI object built by `create_app()` (`main.py:239-244`), not the bare `FastMCP` instance — the bare instance is not callable and would answer 500 to every request.
- **Port:** 8797 (MCP). Code default via `GENFS_`-prefixed config: `config.port`, default `8797`, host `0.0.0.0` (`src/generative_fs/config.py:24`).
- **Environment:** **no `.env`** is read at runtime. The directory contains only `.env.example` (with `GENFS_PORT=8797`); pydantic-settings is configured with `env_file=".env"`, but since the file is absent, the code default is the effective value. No `EnvironmentFile=` in the systemd unit either.
- **systemd:** `generative-fs.service` (`Type=exec`, no `EnvironmentFile`), symlinked from `services/generative-fs/systemd/`; `WorkingDirectory` and `PYTHONPATH` point at the service source tree; `ExecStart=%h/projects/eidos/.venv/bin/python -m generative_fs.main`.
- **Dependencies:** none beyond the shared `eidos_shared` package and the service venv.

## Endpoints

All route registrations live in `create_app()` (`src/generative_fs/main.py:215-231`), applied once to a single Starlette app:

- `app = mcp.streamable_http_app()` — the callable Starlette app serving MCP under `/mcp`
- `add_metrics_routes(app, "generative-fs")` — imported from `eidos_shared.mcp`, wrapped fail-soft ("metrics must never break MCP serving"); attaches the LB-03 health/metrics set

|| Endpoint | Method | Code wiring | Test verification ||
|---|---|---|---|---|
| `/mcp` | POST (streamable HTTP) | `mcp.streamable_http_app()` at main.py:223; MCP tools via `@mcp.tool()`: `create_file`, `write_file`, `read_file`, `delete_file`, `list_files`, `register_template`, `list_templates`, `get_history`, `get_state` | `tests/test_http_routes.py::test_route_table_contains_metrics_and_mcp_routes` — route present; `test_create_app_returns_callable_asgi_app` — app is callable ASGI |
| `/health` | GET | `add_metrics_routes(app, "generative-fs")` at main.py:227 | `tests/test_http_routes.py::test_health_endpoint_returns_200` — 200 `{"status": "healthy", "service": "generative-fs"}` |
| `/metrics` | GET | same shared helper (main.py:227) | `tests/test_http_routes.py::test_metrics_endpoint_returns_200` — 200, `text/plain`, non-empty body |
| `/ready`, `/live` | GET | same shared helper (LB-03 set attached by `add_metrics_routes`) | `tests/test_http_routes.py::test_route_table_contains_metrics_and_mcp_routes` — routes present on the app |

No other route registrations exist in the service.

### WebSocket

**Not implemented — out of scope for the panel.** No WebSocket route registrations exist in `services/generative-fs/src/` or `tests/`, and none are planned for this service. The observation panel should not expect a WebSocket endpoint from generative-fs.

## Tests

Exact command:

```bash
cd services/generative-fs
../../.venv/bin/python -m pytest tests -q
```

- Test directory: `services/generative-fs/tests/` — `test_http_routes.py` covers the ASGI app wiring: callable app, route table (`/mcp`, `/health`, `/metrics`, `/ready`, `/live`), and 200 responses for `/health` and `/metrics`.
- Verified result (parent task t_ecc30ae6, commit `b2f19a5`): **22 passed / 0 failed, exit code 0** (0.43 s).
- Two non-blocking deprecation warnings only: `pytest-asyncio` `asyncio_default_fixture_loop_scope` unset, and Starlette TestClient httpx vs httpx2. Neither affects results.

## Source of truth

`services/generative-fs/src/generative_fs/main.py` (248 lines), `services/generative-fs/src/generative_fs/config.py` (56 lines), `services/generative-fs/tests/test_http_routes.py` (43 lines), and `services/generative-fs/.env.example` (28 lines) as of commit `b2f19a5`.
