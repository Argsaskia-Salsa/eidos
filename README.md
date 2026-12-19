# Eidos — Expressive Robotics Platform

> **⚠️ Outdated document.** This root README describes a legacy five-component layout (Hermes Gateway, `body_expression_bridge`, reflexd, LED Stream, Pose Stream) and predates the current Eidos service topology. It is kept for historical reference only — **do not rely on it for ports, components, or event-flow details.**
>
> Authoritative sources:
> - `docs/architecture.md` — system architecture, Mermaid diagrams, service ports table (all ports verified live)
> - `docs/services/service_catalog.md` — all 27 Eidos services: types, purposes, ports, deployment status

Eidos is a modular platform for expressive robotic behaviors, combining natural language dialogue with real-time physical expression (animations, gestures, LED patterns, head movements).

## Architecture Overview

```
┌─────────────────┐     ┌──────────────────────┐     ┌──────────────────┐
│   Telegram      │────▶│ Hermes Agent Gateway  │────▶│  body_expression │
│   Discord       │     │   (Admission, LLM)   │     │  _bridge Plugin  │
│   Slack...      │     │                      │     │  (Publisher)     │
└─────────────────┘     └──────────────────────┘     └─────────┬────────┘
                                                               │ HTTP POST /events
                                                               ▼
┌─────────────────┐     ┌──────────────────────┐     ┌──────────────────┐
│   LED Stream    │◀────│                      │     │                  │
│   (WS 8772)     │     │    reflexd           │◀────│  /events         │
│   (HTTP 8773)   │     │  (Event Processor)   │     │  /events/stream  │
└─────────────────┘     └──────────────────────┘     │  (WebSocket)     │
                                                     └────────┬─────────┘
                                                              │
                                                              ▼
                                                     ┌──────────────────┐
                                                     │  Debug UI        │
                                                     │  (Browser)       │
                                                     └──────────────────┘
```

### Components

| Component                  | Role                                         | Ports                           |
|----------------------------|----------------------------------------------|---------------------------------|
| **Hermes Agent Gateway**   | Central message broker, LLM orchestration    | WS 8765, Capture 8766, MCP 8767 |
| **body_expression_bridge** | Hermes plugin, publishes dialogue events     | —                               |
| **reflexd**                | Event processor, reflex executor, MCP server | MCP 8770, Events HTTP 8770      |
| **LED Stream**             | Real-time LED pattern streaming              | WS 8772, HTTP 8773              |
| **Pose Stream**            | Real-time head/body pose streaming           | WS 8774, HTTP 8775              |

## Event Flow

1. **User sends message** → Hermes Agent Gateway receives it
2. **Post-admission hook** → `body_expression_bridge` fires `user_message` event
3. **LLM execution middleware** → Fires `thinking_start` / `thinking_end`
4. **Post-LLM hook** → Fires `user_response` event
5. **Events POSTed to reflexd** → `/events` endpoint queues them
6. **Event processor** → Routes to reflex handlers (`thinking_start`, `thinking_end`, etc.)
7. **Reflexes execute** → Control LEDs, head pose, animations via MCP tools
8. **Real-time streaming** → Events broadcast via WebSocket `/events/stream`

## Event Types

| Event              | Source                     | Description                      |
|--------------------|----------------------------|----------------------------------|
| `user_message`     | `post_gateway_admission`   | Incoming user message after auth |
| `user_response`    | `post_llm_call`            | Assistant response after LLM     |
| `thinking_start`   | `llm_execution` middleware | LLM generation begins            |
| `thinking_end`     | `llm_execution` middleware | LLM generation ends              |
| `platform_event`   | `gateway_platform_event`   | Telegram reactions, edits        |
| `stream_start`     | `on_stream_start`          | Streaming generation begins      |
| `stream_delta`     | `on_stream_delta`          | Streaming text delta (throttled) |
| `stream_end`       | `on_stream_end`            | Streaming generation ends        |
| `session_end`      | `on_session_end`           | Per-turn session close           |
| `session_finalize` | `on_session_finalize`      | Session boundary cleanup         |
| `api_error`        | `api_request_error`        | LLM API failures                 |

## Configuration

### Root `.env`
```bash
EVENTS_ENDPOINT_URL=http://localhost:8770/events
```

### `body_expression_bridge` `.env`
```bash
EVENTS_ENDPOINT_URL=http://localhost:8770/events
EVENTS_TIMEOUT_SECONDS=1.0
EVENTS_MAX_PENDING=256
EVENTS_SKIP_PLATFORMS=local,desktop,cli
EVENTS_BREAKER_THRESHOLD=5
EVENTS_BREAKER_COOLDOWN=10
```

### `reflexd` `.env`
```bash
GATEWAY_MCP_URL=http://127.0.0.1:8767/mcp
STACKCHAN_TOKEN=your-token

# MCP server port (default 8770)
REFLEXD_MCP_PORT=8770

# Maximum concurrent WebSocket connections for /events/stream
EVENTS_WS_MAX_CLIENTS=10

# REFLEXES_DIR: Use absolute path (systemd expands %h to home dir)
# In systemd: REFLEXES_DIR=%h/projects/eidos/services/reflexd/reflexes
# For manual runs: REFLEXES_DIR=/home/youruser/projects/eidos/services/reflexd/reflexes
REFLEXES_DIR=/home/youruser/projects/eidos/services/reflexd/reflexes
```

### LED Stream `.env`
```bash
WS_HOST=0.0.0.0
WS_PORT=8772
HTTP_PORT=8773
DEFAULT_FPS=20
DEFAULT_BRIGHTNESS=1.0
NUM_LEDS=12
COLOR_ORDER=grb
GATEWAY_MCP_URL=http://127.0.0.1:8767/mcp
STACKCHAN_TOKEN=your-token
TARGET=base_ring
MAX_FPS=20
HOST_IP=127.0.0.1
```

### Pose Stream `.env`
```bash
WS_HOST=0.0.0.0
WS_PORT=8774
HTTP_PORT=8775
DEFAULT_FPS=20
GATEWAY_MCP_URL=http://127.0.0.1:8767/mcp
STACKCHAN_TOKEN=your-token
HOST_IP=127.0.0.1
```

### Hermes Agent Gateway `.env`
```bash
STACKCHAN_TOKEN=your-token-here
HOST=0.0.0.0
WS_PORT=8765
CAPTURE_PORT=8766
MCP_HTTP_HOST=127.0.0.1
MCP_HTTP_PORT=8767
MCP_HTTP_ALLOWED_HOSTS=
```

## Debug UI — Real-Time Event Monitor

A standalone HTML page for visualizing events in real-time via WebSocket.

### Access
- **Via reflexd**: `http://localhost:8770/tests/debug/event_monitor.html`
- **Direct file**: Open `services/reflexd/tests/debug/event_monitor.html` in browser (add `?host=localhost:8770`)

### Features
- Real-time event table with timestamps
- Color-coded event types (blue=user_message, orange=thinking_start, green=thinking_end, etc.)
- Collapsible JSON payload/meta inspection
- Pause/Resume, Clear, Filter by event type
- Connection status with auto-reconnect (exponential backoff)
- Event counters per type in sidebar
- Persists filter/pause state in localStorage
- Responsive design (works on mobile)

### WebSocket Protocol
```
Connect: GET ws://localhost:8770/events/stream

Server → Client (welcome):
{"type": "connected", "event_types": ["user_message", "thinking_start", ...]}

Server → Client (per event):
{"type": "event", "event_type": "user_message", "payload": {...}, "meta": {...}}
```

## Running Locally

```bash
# Terminal 1: Start reflexd
cd services/reflexd
pip install -e ".[dev]"
cp .env.example .env
# Edit .env with your STACKCHAN_TOKEN
python -m reflexd

# Terminal 2: Test event posting
curl -X POST http://localhost:8770/events \
  -H "Content-Type: application/json" \
  -d '{"event_type":"user_message","payload":{"text":"Hello","platform":"telegram","chat_id":"1","user_id":"1"},"meta":{}}'

# Terminal 3: Open Debug UI
# Browser: http://localhost:8770/tests/debug/event_monitor.html
```

## Testing

```bash
# body_expression_bridge publisher tests
cd hermes/plugins/body_expression_bridge
pip install -e ".[dev]"
python -m pytest tests/test_publisher.py -v

# reflexd integration tests
cd services/reflexd
pip install -e ".[dev]"
python -m pytest tests/ -v

# All tests
python -m pytest tests/ -v
```

### Full monorepo suite (canonical runner)

The repo shares one virtualenv at the root (`.venv`, Python 3.11). Most services
are editable-installed into it; a few are not and need `PYTHONPATH=src`. The
canonical, reproducible way to run every suite is:

```bash
scripts/run_all_tests.sh        # runs all 16 suites, prints a per-suite summary
scripts/run_all_tests.sh -x     # stop on first failing suite
```

Environment notes (audit 2026-12-17 §6):

- **Shared venv**: created with `uv sync` (or `uv pip install -e <service>` per
  service). `time-service` additionally needs `ntplib` + `tzdata`:
  `~/.hermes/bin/uv pip install --python .venv/bin/python ntplib tzdata`.
- **Not editable-installed** (run with `PYTHONPATH=src`, as the runner does):
  `curiosity`, `prers-service`, `time-service`, `generative-fs`, `reflexd`,
  `stackchan-gateway`. `temporal-store` **is** installed (no `PYTHONPATH` needed).
- **Excluded**: `hermes/plugins/hindsight` (needs the live Hermes runtime) and
  `services/stackchan-gateway` (no tests yet — R3 candidate).

## Reflex Development

Reflexes are Python modules in `services/reflexd/reflexes/` decorated with `@on_event`:

```python
from reflexd import on_event

@on_event("thinking_start", priority=10, conflict_group="expression")
async def thinking_animation(data):
    await set_avatar("thinking")
    await start_led_pattern("pulse", color="blue")
```

Metadata options:
- `priority`: Higher runs first, preempts lower
- `conflict_group`: Only one runs at a time per group
- `cleanup`: Async function called on preemption/completion

## License

MIT
