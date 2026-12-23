# Eidos Services Catalog

**Complete list of all Eidos services with descriptions, types, and deployment status.**

---

## 📊 Quick Reference Table

| Service                                                   | Type            | Purpose                                                      | Port                       | Status                         |
|-----------------------------------------------------------|-----------------|--------------------------------------------------------------|----------------------------|--------------------------------|
| [identity](#identity-service)                             | MCP Server      | Core identity, bicameral deliberation, evolution vector      | 8785                       | ✅ Active                      |
| [identity-monitor](#identity-monitor)                     | HTTP Monitor    | Debug UI, REST API for identity service                      | 8776                       | ✅ Active                      |
| [dream-cycle](#dream-cycle)                               | Oneshot (Timer) | Nightly consciousness cycle (NREM→REM→Postmortem)            | —                          | ✅ Timer Active                |
| [autonomy-core-simple](#autonomy-core-simple)             | Daemon          | Autonomy tick loop, intent queue, curiosity integration      | 8788/8789/9090             | ✅ Active                      |
| [curiosity-daemon](#curiosity-daemon)                     | Daemon          | SEEKING drive, autonomous exploration, hypothesis generation | 8790                       | ✅ Active                      |
| [curiosity-monitor](#curiosity-monitor)                   | HTTP Monitor    | Debug UI, MCP proxy for curiosity daemon                     | 8791                       | ✅ Active                      |
| [Eidos LLM Gateway](#eidos-llm-gateway)                   | MCP Server      | Eidos LLM Gateway with circuit breakers, provider routing          | 8768                       | ✅ Active                      |
| [future-letters](#future-letters)                         | MCP Server      | Future-self letters, cron delivery, desire tracking          | 8786                       | ✅ Active                      |
| [future-letters-monitor](#future-letters-monitor)         | HTTP Monitor    | Debug UI, cron management for future-letters                 | 8784                       | ✅ Active                      |
| [future-letters-cron](#future-letters-cron)               | Oneshot (Timer) | Delivers letters at 08:00, 14:00, 20:00 UTC                  | —                          | ✅ Timer Active                |
| [future-letters-pre-session](#future-letters-pre-session) | Oneshot         | Pre-session check via MCP tool                               | —                          | Manual                         |
| [temporal-store](#temporal-store)                         | MCP Server      | Temporal event store, SQLite index, dual-write sync          | 8782                       | ✅ Active                      |
| [temporal-reconcile](#temporal-reconcile)                 | Oneshot (Timer) | Reconciliation every 6 hours                                 | —                          | ✅ Timer Active                |
| [reflexd](#reflexd)                                       | Daemon          | Three-tier robot architecture, sim, reflexd                  | 8770                       | ✅ Active                      |
| [eidos-pose-stream](#eidos-pose-stream)                   | Stream Server   | Robot pose streaming (systemd unit, reflexd module)          | 8774/8775                  | ✅ Active — verified 2026-12-19|
| [eidos-led-stream](#eidos-led-stream)                     | Stream Server   | Robot LED streaming (systemd unit, reflexd module)           | 8772/8773                  | ✅ Active — verified 2026-12-19|
| [StackChan Hardware Gateway](#stackchan-hardware-gateway) | MCP Gateway     | MCP hardware bridge to the StackChan robot                   | 8767                       | ✅ Active                      |
| [agent-channel](#agent-channel)                           | SSE Server      | Agent communication channel                                  | 8769                       | ✅ Active                      |
| [apperception](#apperception)                             | MCP Server      | Apperception/consciousness processing                        | 8780                       | ✅ Active                      |
| [predict-learn](#predict-learn)                           | MCP Server      | Predictive learning, hindsight integration                   | 8781                       | ⚠️ Crash loop (auto-restarting)|
| [prers-service](#prers-service)                           | MCP Server      | Psychometric evaluation (PRERS framework)                    | 8795                       | ✅ Active                      |
| [prers-baseline](#prers-baseline)                         | Daemon          | PRERS psychometric baseline collector (hourly + dream cycle) | —                          | ✅ Active                      |
| [generative-fs](#generative-fs)                           | Daemon          | AI-powered generative file system                            | 8797                       | ✅ Active                      |
| [time-service](#time-service)                             | Daemon          | Internal clock, NTP sync, StateVector updates                | —                          | ✅ Active                      |
| [eidos-monitors](#eidos-monitors)                         | Monitor         | Aggregated monitoring dashboard                              | —                          | ⚠️ Not Running                 |
| [metrics-dashboard](#metrics-dashboard)                   | Dashboard Server | Eidos Observability Dashboard: per-source snapshots, staleness alerts, PRERS view, Prometheus /metrics | 8798                       | ✅ Active                      |
| [jedi-club-evening](#jedi-club-evening)                   | Oneshot (Timer) | Daily Jedi Club scraper at 21:00                             | —                          | ✅ Timer Active                |
| [Hermes Agent Gateway](#hermes-agent-gateway)             | Platform Component | Hermes Agent messaging platform integration                  | —                          | ✅ Active                      |

---

## 🏷️ Service Categories

### Core Infrastructure (Always Running)

| Service                  | Description                                                                                                        |
|--------------------------|--------------------------------------------------------------------------------------------------------------------|
| **identity**             | Central identity service, bicameral deliberation, evolution vector management                                      |
| **identity-monitor**     | HTTP API + debug UI for identity service                                                                           |
| **Eidos LLM Gateway**        | Multi-provider LLM routing with circuit breakers                                                          |
| **temporal-store**       | Temporal event store with SQLite index and dual-write sync                                                         |
| **autonomy-core-simple** | Simplified autonomy core: tick loop, intent queue, curiosity integration                                           |
| **prers-baseline**       | PRERS psychometric baseline collector: hourly cron + dream cycle collection, IRT/CTT validation, regression alerts |

### Curiosity & SEEKING Drive

| Service               | Description                                                      |
|-----------------------|------------------------------------------------------------------|
| **curiosity-daemon**  | Autonomous SEEKING drive: observe/hypothesize/verify/consolidate |
| **curiosity-monitor** | Debug UI + MCP proxy for curiosity daemon                        |

### Future Letters & Desires

| Service                        | Description                                                |
|--------------------------------|------------------------------------------------------------|
| **future-letters**             | MCP server for future-self letters, cron delivery          |
| **future-letters-monitor**     | HTTP monitor for future-letters                            |
| **future-letters-cron**        | Timer: delivers letters 3x daily (08:00, 14:00, 20:00 UTC) |
| **future-letters-pre-session** | Pre-session check via MCP tool                             |

### Dream Cycle & Consciousness

| Service               | Description                                                                              |
|-----------------------|------------------------------------------------------------------------------------------|
| **dream-cycle**       | Nightly consciousness cycle (05:00 + 15m random): NREM→REM→Postmortem→Mental Model Audit |
| **dream-cycle.timer** | Timer for dream-cycle                                                                    |

### Robot Integration (reflexd stack)

| Service               | Description                                      |
|-----------------------|--------------------------------------------------|
| **reflexd**           | Three-tier architecture: planner → sim → reflexd |
| **eidos-pose-stream** | Pose streaming for robot — standalone systemd user service running reflexd module `reflexd.streams.pose` (ports 8774 WS / 8775 HTTP) |
| **eidos-led-stream**  | LED streaming for robot — standalone systemd user service running reflexd module `reflexd.streams.led` (ports 8772 WS / 8773 HTTP) |
| **StackChan Hardware Gateway** | MCP bridge to the StackChan robot                    |

### Learning & Prediction

| Service           | Description                                    |
|-------------------|------------------------------------------------|
| **predict-learn** | Predictive learning with hindsight integration |
| **apperception**  | Apperception/consciousness processing          |
| **prers-service** | Psychometric evaluation (PRERS framework)      |

### Time & Scheduling

| Service                      | Description                                                |
|------------------------------|------------------------------------------------------------|
| **time-service**             | Internal clock, NTP sync, updates StateVector every minute |
| **temporal-reconcile**       | Temporal reconciliation every 6 hours                      |
| **temporal-reconcile.timer** | Timer for temporal-reconcile                               |

### Communication & Monitoring

| Service            | Description                                 |
|--------------------|---------------------------------------------|
| **agent-channel**  | SSE server for agent communication          |
| **Eidos LLM Gateway**  | MCP server for LLM routing                      |
| **eidos-monitors** | Aggregated monitoring dashboard             |
| **metrics-dashboard** | Eidos Observability Dashboard — per-source snapshot store, change/staleness detection, PRERS view, Prometheus exposition on port 8798 |
| **Hermes Agent Gateway** | Hermes Agent messaging platform integration |

### External Integrations

| Service                     | Description                      |
|-----------------------------|----------------------------------|
| **jedi-club-evening**       | Daily Jedi Club scraper at 21:00 |
| **jedi-club-evening.timer** | Timer for jedi-club-evening      |

### Experimental / Not Currently Running

| Service               | Description                                       |
|-----------------------|---------------------------------------------------|
| **curiosity-monitor** | Debug UI + MCP proxy for curiosity daemon |
| **eidos-monitors**    | Aggregated monitoring dashboard                   |
| **generative-fs**     | AI-powered generative file system                 |

---

## 📋 Detailed Service Descriptions

### identity-service
**Type:** MCP Server (user service)  
**File:** `services/identity/systemd/identity.service` (symlinked)  
**Module:** `identity.mcp_server`  
**Purpose:** Core identity service managing bicameral deliberation with 5 voices (Tatsuya, Miyuki, Erika, Mikihiko, Pixie), evolution vector (PRERS dimensions), SOUL.md persistence, and deliberation history.  
**Dependencies:** None (foundational)  
**Ports:** 8785 (MCP); 8776 (HTTP monitor via identity-monitor)  
**State:** `~/.config/eidos/identity/SOUL.md`, `~/.config/eidos/identity/deliberation_history.jsonl`

### identity-monitor
**Type:** HTTP Monitor (user service)  
**File:** `~/.config/systemd/user/identity-monitor.service` (direct)  
**Module:** `identity.http_monitor`  
**Purpose:** REST API (`/health`, `/api/identity`, `/api/voices`, `/api/deliberate`, `/api/deliberate/stream` SSE, `/api/deliberate/history`, `/api/dream/status`, `/api/dream/run`, `/api/soul`) + debug UI at `/debug/identity_monitor.html`  
**Port:** 8776  
**Dependencies:** identity.service

### dream-cycle
**Type:** Oneshot + Timer (user service, symlinked)  
**Files:** `services/identity/systemd/dream-cycle.service`, `dream-cycle.timer`  
**Script:** `services/identity/scripts/run_dream_cycle.py`  
**Purpose:** Nightly consciousness cycle v2:
- **NREM:** Φ computation (IIT 3.0) + downscaling
- **REM:** MICE exploration if Φ > 0.1
- **Postmortem:** Aviation-style: EventClassifier → 5 voice postmortems → Mayumi cross-voice synthesis → persist to hindsight/wiki/future-letters/SOUL
**Schedule:** Daily 05:00 local + 15m randomized delay  
**Dependencies:** identity.service

### autonomy-core-simple
**Type:** Daemon (user service)  
**File:** `~/.config/systemd/user/autonomy-core-simple.service`  
**Module:** `autonomy_core` (simplified)  
**Purpose:** Single-writer tick loop + intent queue consumer. Calls `curiosity_tick` every 60s (every 2 ticks). Modulations: LLM temp +0.5, pixie weight +0.3, goal threshold -0.4. Safety gate at stress>0.7 or coherence<0.3.  
**Ports:** 8788 (monitor WS), 8789 (monitor HTTP), 9090 (Prometheus metrics)  
**Dependencies:** apperception.service, predict-learn.service, reflexd.service, temporal-store.service

### curiosity-daemon
**Type:** Daemon (system service — **exception**)  
**File:** `~/.config/systemd/user/curiosity-daemon.service` (direct, but system-style)  
**Module:** `curiosity.daemon`  
**Purpose:** Autonomous SEEKING drive for Coupling Architecture. Tools: observe, hypothesize, verify, consolidate, curiosity_tick. LLM via `eidos_shared.llm_gateway_client` → LiteLLM proxy (port 4000) → Nemotron-3-Ultra. Voice-specific prompts for 5 voices.  
**Note:** Runs as system service with `User=erika`, `ReadWritePaths` for `.hermes`, `.config/eidos/curiosity`. MemoryMax=2G, CPUQuota=200%.  
**Port:** 8790 (MCP)  
**Dependencies:** eidos-gateway.service, temporal-store.service, identity-monitor.service

### curiosity-monitor
**Type:** HTTP Monitor (system service — **exception**)  
**File:** `~/.config/systemd/user/curiosity-monitor.service` (direct, but system-style)  
**Module:** `curiosity.monitor`  
**Purpose:** Debug UI + MCP proxy on port 8791. Session retry logic for MCP connections.  
**Port:** 8791  
**Dependencies:** curiosity-daemon.service

### Eidos LLM Gateway
**Type:** MCP Server (user service)  
**File:** `~/.config/systemd/user/eidos-gateway.service`  
**Module:** `eidos_gateway` (or similar)  
**Purpose:** Eidos LLM Gateway with circuit breakers, provider routing (reasoning/coding/analysis/planning/creative → openrouter; simple/litellm → litellm). LiteLLM proxy on port 4000.  
**Port:** 8768 (MCP)  
**Dependencies:** None

### future-letters
**Type:** MCP Server (user service, symlinked)  
**File:** `services/future-letters/systemd/future-letters.service`  
**Module:** `future_letters.mcp_server`  
**Purpose:** Future-self letters management: add/read/process/review/clear/heartbeat. Review supports prioritize/link desire/delete/merge. Links to SOUL.md desires (PRERS deltas). MCP endpoint at `/mcp` with SSE.  
**Port:** 8786 (streamable-http)  
**Dependencies:** autonomy-core.service

### future-letters-monitor
**Type:** HTTP Monitor (user service, direct)  
**File:** `~/.config/systemd/user/future-letters-monitor.service`  
**Module:** `future_letters.http_monitor`  
**Purpose:** HTTP monitor for future-letters service  
**Port:** 8784 (HTTP monitor)  
**Dependencies:** future-letters.service

### future-letters-cron
**Type:** Oneshot + Timer (user service, symlinked)  
**Files:** `services/future-letters/systemd/future-letters-cron.service`, `future-letters-cron.timer`  
**Script:** `services/future-letters/src/future_letters/cron_deliver.py`  
**Schedule:** Daily at 08:00, 14:00, 20:00 UTC  
**Purpose:** Delivers pending future letters  
**Dependencies:** future-letters.service

### future-letters-pre-session
**Type:** Oneshot (user service, symlinked)  
**File:** `services/future-letters/systemd/future-letters-pre-session.service`  
**Purpose:** Pre-session check via MCP tool `pre_session_check`  
**Trigger:** Manual or via autonomy-core

### temporal-store
**Type:** MCP Server (user service, symlinked)  
**File:** `services/temporal-store/systemd/temporal-store.service`  
**Module:** `temporal_store.mcp_server`  
**Purpose:** Temporal event store with SQLite index for Hindsight. Dual-write sync.  
**API v1:** `recall` (POST /v1/default/banks/{bank_id}/memories/recall), `retain` (POST /v1/default/banks/{bank_id}/memories)  
**Port:** 8782 (MCP)  
**Dependencies:** None

### temporal-reconcile
**Type:** Oneshot + Timer (user service, direct)  
**Files:** `~/.config/systemd/user/temporal-reconcile.service`, `temporal-reconcile.timer`  
**Module:** `temporal_store.reconcile`  
**Schedule:** Every 6 hours (`*:0/6`)  
**Purpose:** Reconciles temporal store state  
**Dependencies:** temporal-store.service

### reflexd
**Type:** Daemon (user service, direct)  
**File:** `~/.config/systemd/user/reflexd.service`  
**Module:** `reflexd.main`  
**Purpose:** Three-tier robot architecture (planner → sim → reflexd). Loads `.env` from service dir.  
**Dependencies:** stackchan-gateway.service

### eidos-pose-stream
**Type:** Stream Server (user service, direct)  
**File:** `~/.config/systemd/user/eidos-pose-stream.service` (repo source: `services/reflexd/systemd/eidos-pose-stream.service`)  
**Module:** `reflexd.streams.pose` — entry point `python -m reflexd.streams.pose` (`services/reflexd/reflexd/streams/pose/__main__.py` → `PoseStreamServer`)  
**Purpose:** Robot pose streaming  
**Ports:** 8774 (WebSocket), 8775 (HTTP) — configured in `services/reflexd/.env` (`POSE_WS_PORT`, `POSE_HTTP_PORT`)  
**Dependencies:** stackchan-gateway.service  
**Status:** ✅ Verified 2026-12-19 — standalone systemd user service (enabled + active, ports listening), implemented as a reflexd module; no separate service directory required.

### eidos-led-stream
**Type:** Stream Server (user service, direct)  
**File:** `~/.config/systemd/user/eidos-led-stream.service` (repo source: `services/reflexd/systemd/eidos-led-stream.service`)  
**Module:** `reflexd.streams.led` — entry point `python -m reflexd.streams.led` (`services/reflexd/reflexd/streams/led/__main__.py` → `LEDStreamServer`)  
**Purpose:** Robot LED streaming  
**Ports:** 8772 (WebSocket), 8773 (HTTP) — configured in `services/reflexd/.env` (`LED_WS_PORT`, `LED_HTTP_PORT`)  
**Dependencies:** stackchan-gateway.service  
**Status:** ✅ Verified 2026-12-19 — standalone systemd user service (enabled + active, ports listening), implemented as a reflexd module; no separate service directory required.

### StackChan Hardware Gateway
**Type:** MCP Gateway (user service, direct)  
**File:** `~/.config/systemd/user/stackchan-gateway.service`  
**Module:** `stackchan_mcp`  
**Purpose:** StackChan Hardware Gateway — MCP bridge to the StackChan robot. Uses service-specific `.venv` and `.env`. Runs `connect_led_stream.py` on start.  
**Port:** 8767 (MCP streamable-http); 8765 (ESP32 WS), 8766 (HTTP capture)  
**Dependencies:** None

### agent-channel
**Type:** SSE Server (user service, direct)  
**File:** `~/.config/systemd/user/agent-channel.service`  
**Module:** `agent_channel.server`  
**Purpose:** Agent communication channel via SSE  
**Port:** 8769 (SSE)  
**Dependencies:** None

### apperception
**Type:** MCP Server (user service, direct)  
**File:** `~/.config/systemd/user/apperception.service`  
**Module:** `apperception.mcp_server`  
**Purpose:** Apperception/consciousness processing  
**Dependencies:** None

### predict-learn
**Type:** MCP Server (user service, direct)  
**File:** `~/.config/systemd/user/predict-learn.service`  
**Module:** `predict_learn.mcp_server`  
**Purpose:** Predictive learning with hindsight integration. Configures `PREDICT_LEARN_HINDSIGHT_URL=http://localhost:8888`, `PREDICT_LEARN_HINDSIGHT_BANK=hermes`  
**Port:** 8781 (MCP) — configured; service in crash loop, no stable bind at audit time  
**Dependencies:** None

### prers-service
**Type:** MCP Server (user service, symlinked)  
**File:** `services/prers-service/systemd/prers-service.service`  
**Module:** `prers_service.main`  
**Purpose:** Psychometric Evaluation of Recursive Reasoning Systems (PRERS framework)  
**Port:** 8795 (MCP streamable-http)  
**Status:** ✅ Active (fixed MCP 1.x compat by pinning mcp<2)

### prers-baseline
**Type:** Daemon (user service, symlinked)  
**Files:** `services/autonomy-core/systemd/prers-baseline.service`, `prers-baseline.timer`  
**Module:** `autonomy_core.prers_baseline_collector`  
**Purpose:** PRERS psychometric baseline collection service. Collects samples from multiple sources:
- `cron_hourly` — hourly scheduled collection (timer: hourly + 5m random)
- `dream_cycle` — at each dream cycle start
- `bicameral_deliberation` — after bicameral synthesis
- `stress_detector` — when stress threshold exceeded (A_A ≥ 0.5)
- `apperception_layer` — on Apperception focus changes

Validates via `PRERSValidator` (CTT/IRA reliability, IRT calibration, DIF analysis, dimensionality). Regression alerts at >2σ deviation. REST API available via FastAPI (optional).  
**Timer:** `prers-baseline.timer` (hourly + 5m random)  
**State:** `/home/erika/.local/share/prers/baseline_state.json` (samples, metadata, stats)  
**Dependencies:** None (reads live metrics via adapter)

### generative-fs
**Type:** Daemon (user service, symlinked)  
**File:** `services/generative-fs/systemd/generative-fs.service`  
**Module:** `generative_fs.main`  
**Purpose:** AI-powered generative file system with AI file operations  
**Port:** 8797 (MCP streamable-http)  
**Status:** ✅ Active

### time-service
**Type:** Daemon (user service, direct)  
**File:** `~/.config/systemd/user/time-service.service`  
**Module:** `time_service`  
**Purpose:** Internal clock for agent. NTP sync on startup + daily. Updates StateVector every minute. Maintains time without subprocess calls.  
**State:** `/home/erika/.hermes/state/time_state.json`, `/home/erika/.hermes/state/system_state.json`  
**Dependencies:** None

### eidos-monitors
**Type:** Monitor (user service, direct)  
**File:** `~/.config/systemd/user/eidos-monitors.service`  
**Purpose:** Aggregated monitoring dashboard  
**Status:** ⚠️ Not Running

### metrics-dashboard
**Type:** Dashboard Server (user service, direct)  
**File:** `~/.config/systemd/user/eidos-metrics-dashboard.service` (runs `platform/metrics_store/dashboard_server.py --host 0.0.0.0 --port 8798` from the repo venv)  
**Module:** `platform.metrics_store.dashboard_server`  
**Purpose:** Eidos Observability Dashboard — read-only observability over per-service metrics snapshots scraped every 5 minutes by `eidos-metrics-snapshot.timer` into `~/.local/share/eidos/metrics_snapshots.sqlite`. Shows current value + history + change-vs-previous per source; detects changed/new/disappeared/frozen sources; raises staleness alerts for sources silent >2h; serves the PRERS baseline view (`/prers`); exposes its own Prometheus `/metrics` (e.g. `eidos_metrics_source_last_success_timestamp`, `eidos_metrics_source_silent`). Prometheus scrapes the dashboard itself (`localhost:8798` job in prometheus.yml).  
**Port:** 8798 (HTTP, bound to 0.0.0.0; UI `http://127.0.0.1:8798`, PRERS view at `/prers`)  
**State:** `~/.local/share/eidos/metrics_snapshots.sqlite` (scraper writes; dashboard reads read-only). Retention: rows older than 7 days purged on every scraper run; DB file capped at 500 MB (oldest 20% purged + VACUUM).  
**Dependencies:** None — reads the SQLite store only.  
**API:** `GET /health`, `GET /api/snapshot` (per-source ok/latency/n_samples/error), `GET /api/changes` (changed/new/disappeared/frozen + top deltas), `GET /api/alerts` (staleness, >2h silent sources), `GET /api/prers`, `GET /api/history`, `GET /metrics`; UI pages `/` and `/prers`  
**Status:** ✅ Active — `eidos-metrics-dashboard.service` enabled, `Restart=on-failure`; verified live 2026-12-23 (`GET :8798/health` → `{"ok": true}`, timer armed with next run within ~5–10 min)

### jedi-club-evening
**Type:** Oneshot + Timer (user service, direct)  
**Files:** `~/.config/systemd/user/jedi-club-evening.service`, `jedi-club-evening.timer`  
**Schedule:** Daily at 21:00  
**Purpose:** Jedi Club article scraper → wiki migration  
**Status:** Timer active

### Hermes Agent Gateway
**Type:** Platform Component (user service, direct)  
**File:** `~/.config/systemd/user/hermes-gateway.service`  
**Purpose:** Hermes Agent Gateway — Hermes Agent messaging platform integration  
**Status:** Active

---

## ⚠️ Service Type Notes

### User Services (Standard)
Most services are **user services** (`systemctl --user`), installed in `~/.config/systemd/user/`. They use:
- `%h` paths (not `/home/erika`)
- Project `.venv` python (`%h/projects/eidos/.venv/bin/python`)
- `WantedBy=default.target`
- Security hardening **commented out** (see service_creation_guide.md)

### System-Style User Services (Exceptions)
**curiosity-daemon** and **curiosity-monitor** are installed in `~/.config/systemd/user/` but use system-service patterns:
- `User=erika`, `Group=erika`
- Absolute paths (`/home/erika/...`)
- `WantedBy=multi-user.target`
- Full security hardening with `ReadWritePaths` for `.hermes`, `.config/eidos/curiosity`
- Higher resource limits (MemoryMax=2G, CPUQuota=200%)

**Reason:** They need access to `.hermes` internals and run heavier workloads.

### Symlinked vs Direct

| Pattern                               | Services                                                                                                                                                                |
|---------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Symlinked from project**            | identity, identity-monitor, dream-cycle, future-letters*, temporal-store, temporal-reconcile, prers-service, prers-baseline, stackchan-gateway                          |
| **Direct in ~/.config/systemd/user/** | autonomy-core-simple, curiosity-*, eidos-gateway, reflexd*, agent-channel, apperception, predict-learn, time-service, eidos-monitors, jedi-club-evening, hermes-gateway |

---

## 🔧 Management Commands

```bash
# List all active Eidos services
systemctl --user list-units --type=service --state=active | grep -E '(eidos|identity|curiosity|future|autonomy|reflexd|temporal|stackchan|agent|apperception|predict|time|dream|hermes|jedi)'

# List all timers
systemctl --user list-timers | grep -E '(eidos|identity|curiosity|future|temporal|time|dream|jedi)'

# View logs for any service
journalctl --user -u <service-name> -f

# Restart a service
systemctl --user restart <service-name>

# Enable/start a new service
systemctl --user enable --now <service-name>.service
systemctl --user enable --now <service-name>.timer  # if timer

# Daemon reload after changes
systemctl --user daemon-reload
```

---

## 📝 Adding New Services

See [service_creation_guide.md](service_creation_guide.md) for complete template and rules.

**Key rules:**
1. User service only (`~/.config/systemd/user/`)
2. Use `%h` paths
3. Use project `.venv` python
4. Comment out security hardening
5. `WantedBy=default.target`
6. No `User=`/`Group=` lines

---

*Last updated: December 23, 2026 — metrics-dashboard entry added (port 8798; `GET :8798/health` → `{"ok": true}`, unit active+enabled, timer armed). Other entries synchronized with docs/architecture.md per prior live verification (ss -tlnp + systemctl --user).*
