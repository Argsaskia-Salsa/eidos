# Eidos Observation Panel — Level 1: Always-On Service Set

**Repository:** `/home/erika/projects/eidos` (branch `main`)
**Task:** `t_b8263979` (completes the final point of the preparatory plan `t_5d615784`)
**Snapshot:** `2026-12-19`, live check performed during this task
**Author:** Honoka (assignee)
**Status:** documentation only — no system changes (no unit installation, no service restarts)

## Method

Live verification was performed against the running host, not against stale docs:

1. `systemctl --user is-active` and `systemctl --user is-enabled` for every eidos-* user unit.
2. `ss -tlnp` for the current TCP listener snapshot (port ownership).
3. `curl` probes of `/health` and `/metrics` on each bound loopback port to confirm which panel data sources are actually reachable.

Panel data sources (per the level-1 design): `/health`, `/metrics`, `state_vector.json` (`~/.config/eidos/state_vector.json`), reflexd WebSocket events (`/events/stream`), and systemd unit/timer status.

## 1. Level 1 — always-on set (minimal, verified live)

**Definition.** The smallest set of services whose live state the Level 1 panel must show at all times. A service qualifies when it is (a) currently stable (active + enabled, not crash-looping), (b) part of the core autonomy loop or foundational identity/state infrastructure, and/or (c) a direct panel data source.

| Service | Unit | Ports | Panel endpoints | systemd status (live) | Level 1 | Reason |
|---|---|---|---|---|---|---|
| **identity** | `identity.service` | 8785 (MCP) | `/health` 200; `/metrics` 404 | active / enabled | **Yes** | Foundational identity service, no dependencies, panel `/health` source. |
| **identity-monitor** | `identity-monitor.service` | 8776 (HTTP) | `/health` 200; `/metrics` 200 | active / enabled | **Yes** | Identity debug UI/REST; depends on `identity.service`; live panel source. |
| **Eidos LLM Gateway** | `eidos-gateway.service` | 8768 (MCP) | `/health` 200; `/metrics` 200 | active / enabled | **Yes** | LLM routing with circuit breakers; no dependencies; stable. |
| **temporal-store** | `temporal-store.service` | 8782 (MCP) | `/health` 200; `/metrics` 200 | active / enabled | **Yes** | Temporal event store (SQLite); no dependencies; stable. |
| **autonomy-core-simple** | `autonomy-core-simple.service` | 8788 (monitor WS), 8789 (monitor HTTP), 9090 (Prometheus metrics) | `/health` 200, `/metrics` 200 on 8789 and 9090 | active / enabled | **Yes** | Tick loop core; Prometheus metrics source for the panel. |
| **apperception** | `apperception.service` | 8780 (MCP) | `/health` 404 (MCP, GET unsupported); panel uses systemd status | active / enabled | **Yes** | 5-stage perception; direct systemd dependency of `autonomy-core-simple`. |
| **reflexd** | `reflexd.service` | 8770 (MCP + WS) | `/health` 200; `/metrics` 200; WebSocket `/events/stream` (panel event source) | active / enabled | **Yes** | Panel WebSocket event source; event processor. |
| **prers-baseline** | `prers-baseline.service` (+ `prers-baseline.timer`) | — (no port by design) | — (panel reads systemd service/timer state + logs) | active / enabled; timer active / enabled | **Yes** | PRERS baseline collector; no listener by design — panel uses unit/timer state. |
| **time-service** | `time-service.service` | — (no port) | — (updates `state_vector.json` every minute; panel reads that file) | active / enabled | **Yes** | Internal clock/StateVector source for `state_vector.json`. |

**Level 1 always-on services (9):** `identity`, `identity-monitor`, `eidos-gateway` (Eidos LLM Gateway), `temporal-store`, `autonomy-core-simple`, `apperception`, `reflexd`, `prers-baseline`, `time-service`.

## 2. Full live status snapshot (all catalogued units)

| Service | Unit | Ports | Endpoints (/health, /metrics) | systemd status (live) | Level 1 | Reason |
|---|---|---|---|---|---|---|
| curiosity-daemon | `curiosity-daemon.service` | 8790 (MCP, 127.0.0.1) | 404 / 404 | active / enabled | No | SEEKING drive; stable but outside the minimal core (Level 2/optional). |
| curiosity-monitor | `curiosity-monitor.service` | 8791 | `/health` 200; `/metrics` 404 | active / enabled | No | Debug UI + MCP proxy for curiosity-daemon; optional. |
| future-letters | `future-letters.service` | 8786 (streamable-http, 127.0.0.1) | 404 / 404 | active / enabled | No | Future-self letters domain service; optional for Level 1. |
| future-letters-monitor | `future-letters-monitor.service` | 8784 | `/health` 200; `/metrics` 200 | active / enabled | No | Monitor for future-letters; optional. |
| future-letters-cron | `future-letters-cron.service` (+ timer) | — | — | service inactive; timer active / enabled | No | Scheduled delivery (08:00/14:00/20:00 UTC); timer state is the panel source, not an always-on service. |
| future-letters-pre-session | `future-letters-pre-session.service` | — | — | inactive / **not-found** (unit not installed on host) | No | Unit file exists in repo but was never symlinked into `~/.config/systemd/user/` (Finding 1). |
| eidos-pose-stream | `eidos-pose-stream.service` | 8774 (WS), 8775 (HTTP) | WebSocket streams | active / enabled | No | Robot pose stream; Level 2 robot-integration target. |
| eidos-led-stream | `eidos-led-stream.service` | 8772 (WS), 8773 (HTTP) | WebSocket streams | active / enabled | No | Robot LED stream; Level 2 robot-integration target. |
| StackChan Hardware Gateway | `stackchan-gateway.service` | 8767 (MCP, 127.0.0.1); 8765 (WS), 8766 (HTTP) | 404 / 404 (MCP, GET unsupported) | active / enabled | No | Robot MCP bridge; stable, but panel consumes systemd status; outside Level 1 core. |
| agent-channel | `agent-channel.service` | 8769 (SSE) | `/health` 200; `/metrics` 200 | active / enabled | No | Agent communication channel; optional for Level 1. |
| prers-service | `prers-service.service` | 8795 (MCP) | **500 / 500** | active / enabled | No | Endpoints return HTTP 500 — fix before panel scraping. |
| generative-fs | `generative-fs.service` | 8797 (MCP) | **500 / 500** | active / enabled | No | Endpoints return HTTP 500 — fix before panel scraping. |
| dream-cycle | `dream-cycle.service` (+ timer) | — | — | service inactive; timer active / enabled | No | Nightly consciousness cycle (05:00); timer-driven, not always-on. |
| temporal-reconcile | `temporal-reconcile.service` (+ timer) | — | — | service inactive; timer active / enabled | No | Every-6-hours reconciliation; timer-driven. |
| jedi-club-evening | `jedi-club-evening.service` (+ timer) | — | — | service inactive; timer active / enabled | No | Daily 21:00 scraper; timer-driven. |
| Hermes Agent Gateway | `hermes-gateway.service` | 9120 (platform) | — | active / enabled | No | Platform messaging component (Telegram/Discord/Slack), not an Eidos service. |

**Units not part of the 27-service catalog but observed active on the host (observability platform, task `t_b9489698`):** `eidos-prometheus` (9095), `eidos-grafana` (3000), `eidos-alertmanager` (9093), `eidos-alert-bridge`, `cron-health-monitor` (9092). They are active/enabled platform infrastructure; the Level 1 panel may scrape Prometheus (9095) but they are not Eidos services and are not in the Level 1 set above.

## 3. Services requiring fixes before panel inclusion

| Service | Problem (live evidence) | Blocked from Level 1 |
|---|---|---|
| **predict-learn** | Crash loop: `NRestarts≈131.8k`, port **8781 unbound** (no stable bind), repeatedly exiting with `AttributeError: 'UrlDispatcher' object has no attribute 'add_websocket_route'` in `services/predict-learn/src/predict_learn/mcp_server.py`. systemd shows `active` only between auto-restarts. | **Yes** — must not be shown as healthy until the crash is fixed; surface as crash-loop/down. |
| **eidos-monitors** | `inactive/dead` — aggregated monitoring dashboard launcher is not running; its UI must not be a panel dependency. | **Yes** — do not depend on it. |
| **future-letters-pre-session** | Unit not installed on host: `LoadState=not-found` (repo template exists at `services/future-letters/systemd/future-letters-pre-session.service`, never symlinked into `~/.config/systemd/user/`). | **Yes** — install the unit (`ln -s ... && systemctl --user daemon-reload`) or amend the catalog to "repo template, not installed". |
| **prers-service** | `/health` and `/metrics` return **HTTP 500** although the unit is active/running. | Fix endpoints before scraping for the panel. |
| **generative-fs** | `/health` and `/metrics` return **HTTP 500** although the unit is active/running. | Fix endpoints before scraping for the panel. |

## 4. Notes and known discrepancies (documentation debt, not system changes)

- `docs/architecture.md` mermaid section "Core Services (Always Running)" still lists **predict-learn** as core. Live verification shows it is crash-looping with port 8781 unbound; per this document it is **excluded** from Level 1 until fixed. Reconcile `architecture.md` separately.
- `state_vector.json` exists at `~/.config/eidos/state_vector.json` but its timestamp is stale (`2026-12-18T11:15:52Z`, `last_tick: null`) — the panel should show file age, not assume freshness.
- Ports **8781** (predict-learn), **8783** (legacy default), and **8888** (external Hindsight endpoint) are confirmed **unbound**; do not configure the panel to probe them.
- `autonomy-core` repo unit name drift: the live unit is `autonomy-core-simple.service` (catalog already reflects this).
- `prers-baseline.timer` last triggered ~6 days ago at snapshot time although the timer unit is active/enabled — the panel should display "last triggered" rather than assuming hourly collection is current.
