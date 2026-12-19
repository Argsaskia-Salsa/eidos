# Agent-Channel Service

The Eidos Agent-Channel Service is the agent communication channel: a
Server-Sent Events (SSE) broadcast hub. Producers push typed events via
`broadcast_event()`; the server fans them out to every connected SSE client
as `event: <type>` frames with a `meta.ts` timestamp envelope. It is the
push side of Eidos observability — the monitoring panel can subscribe once
and receive live events instead of polling.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point:** `python -m agent_channel.server`
- **Port:** 8769 (SSE server). `.env`: `AGENT_CHANNEL_PORT=8769`,
  `AGENT_CHANNEL_HOST=0.0.0.0` — env prefix `AGENT_CHANNEL_`, code default
  agrees, live listener confirms (verdict: consistent).
- **systemd:** `agent-channel.service` (`Type=simple`,
  `EnvironmentFile=services/agent-channel/.env`), installed directly in
  `~/.config/systemd/user/`.
- **Dependencies:** none.
- **Live state (snapshot 2026-12-19):** ✅ `active/running`, listening on
  8769 (pid 1896).

## systemd Unit

| Unit | Type | Repo file | Dependencies | Live state |
|------|------|-----------|--------------|------------|
| `agent-channel.service` | service (`Type=simple`) | `services/agent-channel/systemd/agent-channel.service` | `network.target` | `active/running` |

## Panel Endpoints (health / metrics / streams)

Live-probed 2026-12-19:

| Endpoint | Method | Status |
|----------|--------|--------|
| `/events/stream` | GET (SSE) | ✅ event stream — `text/event-stream`, one frame per broadcast event. **SSE, not WebSocket** — panel clients should use `EventSource`, not a WS socket |
| `/health` | GET | ✅ 200 — `{"status": "healthy", "service": "agent-channel", "port": 8769}` |
| `/metrics`, `/ready`, `/live` | GET | ✅ all 200 (shared `add_metrics_routes`, service label `agent-channel`) |

Notes:

- The custom `/health` handler is registered first and takes precedence
  over the shared health route.
- No WebSocket endpoints — the only streaming surface is SSE on
  `/events/stream`.
- Client bookkeeping: connected SSE streams are tracked in-process
  (`_sse_clients`); dead clients are discarded on write failure.

## Tests

No test suite in this service directory (per repo layout: `pyproject.toml`,
`src/`, `systemd/` only).