# Eidos Platform — Observability (LB-03)

Phase 8 launch-blocker artifacts. The platform lane (Alertmanager deployment,
notification routing, HA) is tracked on its own card; this directory holds the
rule/dashboard contracts that lane and the service exporters agree on.

## Contents

| Path | Purpose |
|------|---------|
| `prometheus/alerts.yml` | The 3 critical alert rules (task LB-03) |
| `prometheus/prometheus.yml` | Scrape config: all instrumented jobs + rule_files wiring (task t_58c78e6b) |
| `grafana/eidos-overview.json` | Dashboard skeleton: tick latency, success/failure, stress, approval queue, memory, dream/PRERS age, LLM latency, health matrix |

## Metric sources (exporter contract)

| Metric | Type | Exposed by |
|--------|------|------------|
| `eidos_autonomy_tick_duration_seconds` | histogram | autonomy-core `:9090/metrics` |
| `eidos_autonomy_tick_total` / `eidos_autonomy_tick_failure_total` | counter | autonomy-core `:9090/metrics` |
| `eidos_autonomy_tick_stress` | gauge | autonomy-core `:9090/metrics` |
| `eidos_autonomy_dream_cycle_last_success_timestamp` | gauge (epoch s) | autonomy-core `:9090/metrics` |
| `eidos_prers_baseline_last_update_timestamp` | gauge (epoch s) | PRERS baseline collector `:9091/metrics` |
| `eidos_autonomy_approval_pending` / `eidos_autonomy_effect_gateway_queue_depth` | gauge | autonomy-core `:9090/metrics` |
| `eidos_process_memory_mb` | gauge | every instrumented service |
| `eidos_requests_total` / `eidos_request_latency_seconds` / `eidos_errors_total` | counter/histogram | shared `eidos_shared.mcp` registry (all instrumented services) |

Scrape config: `prometheus/prometheus.yml` (all jobs below, localhost defaults).

## Exporter coverage (LB-03 per-service slice, t_58c78e6b)

| Service | /metrics endpoint | Port | Wiring |
|---------|-------------------|------|--------|
| autonomy-core | tick.py `/metrics` | 9090 | core + shared registries combined |
| prers-baseline-collector | collector daemon | 9091 | core registry + baseline heartbeat |
| identity | `identity.http_monitor` | 8776 | `add_metrics_routes` (shared) |
| eidos-gateway (+ llm-gateway) | `gateway.mcp_server` | 8768 | combined body + live LLM request/health/latency/breaker recording |
| future-letters | mcp_server + http_monitor | 8786 / 8784 | `add_metrics_routes` (shared) |
| temporal-store | `temporal_store.mcp_server` | 8782 | combined body |
| reflexd | `reflexd.server` | 8770 | `add_metrics_routes` (shared) |
| apperception | `apperception.mcp_server` | 8780 | `add_metrics_routes` (shared) |
| predict-learn | `predict_learn.mcp_server` | 8781 | `add_metrics_routes` (shared) |
| prers-service | `prers_service serve` | 8795 | `MetricsASGIMiddleware` + `/health` middleware |
| curiosity-daemon | `curiosity.daemon` (FastMCP HTTP) | 8790 | `MetricsASGIMiddleware` via run_http_async |
| curiosity-monitor | `curiosity.monitor` | 8791 | `add_metrics_routes` (shared) |
| agent-channel | `agent_channel.server` | 8769 | `add_metrics_routes` (shared) |

### Label consistency

- `service` — per-metric label where the metric is service-scoped, plus the
  `eidos_build_info{service,version}` info metric (value always 1) every
  exporter sets at startup — the canonical Prometheus info-metric pattern
  for carrying version labels.
- `version` — `eidos_build_info` label, resolved from the installed
  distribution (`importlib.metadata`), fallback `0.0.0`.
- `instance` — added automatically by Prometheus at scrape time (nothing to
  instrument in code).

### Deferrals (documented exceptions to "all 15 services")

- **stackchan-gateway** — packaging stub (no `src/`); runs the third-party
  `stackchan-mcp` binary in its own venv. Upstream owns the HTTP surface;
  there is no eidos code to instrument (parent-task audit concurred).
- **hindsight** — Hermes plugin embedded in the agent runtime, not a
  standalone HTTP service; health is a `HealthChecker` ping of the Hindsight
  API, and metrics belong to the host runtime / upstream service.
- **llm-gateway** — not separate from eidos-gateway: `gateway/llm_gateway.py`
  lives inside the eidos-gateway package; its metrics
  (`eidos_llm_requests_total`, `eidos_llm_latency_seconds`,
  `eidos_llm_provider_health`, `eidos_llm_circuit_breaker_state`) are exposed
  on the eidos-gateway `/metrics` endpoint.

Services outside the LB-03 scope (time-service, generative-fs) remain
uninstrumented; agent-channel is instrumented despite also being out of scope.

## Alert semantics notes

- `DreamCycleFailure` / `PRERSBaselineFailure` use
  `(time() - metric > threshold) AND (metric > 0)`: a gauge that was never
  initialized (fresh deploy) does NOT fire. Exporters initialize the gauge at
  startup from persisted state (`PRERSBaselineState.last_save`, dream-cycle
  state) or, when no state exists, to *now* (grace window = one full
  threshold period before the first legitimate firing). Steady-state staleness
  detection is unaffected.
- `AutonomyCoreTickFailure` uses a RATE threshold (>1% of ticks failing over
  5m), so a single transient fail-soft step error does not page.

## Verification (Honoka's operational checklist feeds from here)

1. `curl -s localhost:9090/metrics | grep eidos_autonomy_tick_failure_total`
2. Inject a failing tick → alert fires in Alertmanager after `for:` window.
3. Stop the dream-cycle cron → `DreamCycleFailure` within 26h.
4. Stop prers-baseline timer → `PRERSBaselineFailure` within 2h.
5. Import `eidos-overview.json` into Grafana → 0 "No Data" panels with live data.