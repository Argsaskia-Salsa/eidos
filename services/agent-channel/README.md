# Agent-Channel Service

## Purpose

The `agent-channel` service is Eidos's push-observation side. It is a
Server-Sent Events (SSE) broadcast node: instead of polling the API
periodically, a client subscribes once to `/events/stream` and receives
events as they occur. Typed events are fed through
`broadcast_event(event_type, payload)` and dispatched to all connected
clients as `event: <type>` frames carrying a `meta.ts` envelope (event
timestamp). Dashboard clients should use the standard browser `EventSource`
API — this service is SSE, not WebSocket.

**Document accuracy (verified by t_8a8cff5b, 2026-12-19).** At the time of
verification `/events/stream` emits a single `event: connected` frame and
then closes the connection — the keep-alive loop on `request.content` does
not hold a bodyless GET, so a persistent SSE stream does not work yet.
`broadcast_event()` is declared but has zero callers repo-wide, and there
is no HTTP ingest endpoint. This document describes the verified state of
the service, not the planned one.

## Deployment

Source of truth: verification t_8a8cff5b (2026-12-19).

- **Entry point:** `python -m agent_channel.server`
- **Port:** 8769. Environment variables: `AGENT_CHANNEL_PORT=8769`,
  `AGENT_CHANNEL_HOST=0.0.0.0`; prefix `AGENT_CHANNEL_` (see
  `src/agent_channel/config.py`, pydantic-settings, `env_file = ".env"`).
  The coded defaults (8769 / 0.0.0.0) match `.env`.
- **Dependencies:** `aiohttp>=3.9`, `pydantic>=2.0`,
  `pydantic-settings>=2.0`, `python-dotenv>=1.0`.
- **systemd:** `agent-channel.service` (`Type=simple`, `EnvironmentFile`
  on the service's own `.env`), installed directly in
  `~/.config/systemd/user/`; state `active/running` since 2026-12-10,
  listening on `0.0.0.0:8769` (pid 1896 at verification time).

## systemd unit

| Field | Value |
| --- | --- |
| Unit file | `services/agent-channel/systemd/agent-channel.service` |
| `Type` | `simple` |
| `EnvironmentFile` | `%h/projects/eidos/services/agent-channel/.env` (service's own `.env`) |
| `WorkingDirectory` | `%h/projects/eidos/services/agent-channel` (declared twice — lines 9 and 11; no functional impact) |
| `ExecStart` | `%h/projects/eidos/.venv/bin/python -m agent_channel.server` |
| Installed as | user unit `~/.config/systemd/user/agent-channel.service` |
| Live state | `active/running` (since 2026-12-10) |

## Endpoint table

Verified 2026-12-19:

| Endpoint | Method | Status | Notes |
| --- | --- | --- | --- |
| `/events/stream` | GET | `text/event-stream` | SSE stream; in practice closes immediately after the `event: connected` frame (keep-alive does not hold a bodyless GET) |
| `/health` | GET | 200 | `{"status": "healthy", "service": "agent-channel", "port": 8769}` |
| `/metrics` | GET | 200 | via `add_metrics_routes`, service label `agent-channel` |
| `/ready` | GET | 200 | via `add_metrics_routes` |
| `/live` | GET | 200 | via `add_metrics_routes` |

The custom `/health` handler is registered first and takes precedence over
the shared health route.

## Clients: EventSource

Clients connect to `/events/stream` via `EventSource` (the standard browser
SSE client). The stream is served with `Content-Type: text/event-stream`.
No WebSocket transport is used by this service.

## Client management

- `_sse_clients: set[StreamResponse]` — the set of connected clients is
  kept in-process in server memory.
- A client is added on connection (`sse_handler`) and removed in `finally`
  after the handler completes.
- A dead client is discarded on failed write: `_sse_clients.discard(ws)`
  in the error-handling block of `broadcast_event()` (`server.py` lines
  32–33).

## Tests

There are no tests in the service directory: the service tree contains only
`pyproject.toml`, `src/`, and `systemd/`.