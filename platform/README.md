# Eidos Platform — Observability (LB-03)

Phase 8 launch-blocker artifacts. The platform lane (Alertmanager deployment,
notification routing, HA) is tracked on its own card; this directory holds the
rule/dashboard contracts that lane and the service exporters agree on.

## Contents

| Path | Purpose |
|------|---------|
| `prometheus/alerts.yml` | The 3 critical alert rules (task LB-03) |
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

Scrape config sketch (Prometheus):

```yaml
scrape_configs:
  - job_name: autonomy-core
    static_configs:
      - targets: ["localhost:9090"]   # metrics.py registry (tick + approvals + memory)
  - job_name: eidos-services
    static_configs:
      - targets:                      # shared-registry endpoints (request metrics)
          - "localhost:8781"          # example; per-service monitor_port + 1
  - job_name: prers-baseline
    static_configs:
      - targets: ["localhost:9091"]
```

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