# Eidos Platform — Observability (LB-03)

Phase 8 launch-blocker artifacts: the full observability lane — Prometheus
scrape config + 3 critical alert rules, Alertmanager with notification routing,
the Grafana overview dashboard, deployment units, and the verification harness.
Service-side exporters are covered by the per-service slice (commit f083f2a);
this directory holds everything the platform lane owns (card t_b9489698).

## Contents

| Path | Purpose |
|------|---------|
| `prometheus/alerts.yml` | The 3 critical alert rules (task LB-03) |
| `prometheus/prometheus.yml` | Scrape config: all instrumented jobs + rule_files + alerting wiring |
| `prometheus/alerts_test.yml` | promtool rule unit tests (injected-failure firing proofs) |
| `prometheus/test_exporter.py` | Synthetic full-contract exporter for verification (NOT production) |
| `prometheus/live_alert_verification.sh` | Live end-to-end alert-firing + delivery harness |
| `alertmanager/alertmanager.yml` | Alertmanager config: routing, receivers, inhibition rules |
| `alertmanager/notify_bridge.py` | Webhook bridge: systemd journal + Telegram delivery |
| `grafana/eidos-overview.json` | The Eidos Overview dashboard (12 panels, 4 variables) |
| `grafana/provisioning/` | Grafana datasource + dashboard provisioning (repo = source of truth) |
| `grafana/verify_dashboard_queries.py` | Per-panel "No Data" verifier against any Prometheus |
| `systemd/` | User-service units for the four platform daemons |

## Ports (single-host deployment)

| Component | Port | Why not the default |
|-----------|------|---------------------|
| Prometheus | **9095** | 9090 is held by autonomy-core itself |
| Alertmanager web | 9093 | default |
| Alertmanager gossip mesh | 9094 | default (do not put anything else on 9094) |
| Notification bridge | **9096** | moved off 9094 (mesh collision) |
| Grafana | 3000 | default |

Binaries live in `/home/erika/observability/bin/` (Prometheus 3.17.0,
Alertmanager 0.35.1, Grafana OSS 11.6.1, promtool, amtool); data in
`/home/erika/observability/data/`.

## Metric sources (exporter contract)

| Metric | Type | Exposed by |
|--------|------|------------|
| `eidos_autonomy_tick_duration_seconds` | histogram | autonomy-core `:9090/metrics` |
| `eidos_autonomy_tick_total` / `eidos_autonomy_tick_failure_total` | counter | autonomy-core `:9090/metrics` |
| `eidos_autonomy_tick_stress` | gauge | autonomy-core `:9090/metrics` |
| `eidos_autonomy_tick_stress_channel` | gauge (labels: service, channel=A_W/A_O/A_A) | autonomy-core `:9090/metrics` |
| `eidos_autonomy_dream_cycle_last_success_timestamp` | gauge (epoch s) | autonomy-core `:9090/metrics` |
| `eidos_prers_baseline_last_update_timestamp` | gauge (epoch s) | PRERS baseline collector `:9091/metrics` |
| `eidos_identity_dream_cycle_last_duration_seconds` | gauge (s) | identity-monitor `:8776/metrics` (state-file bridge from the oneshot dream cycle) |
| `eidos_autonomy_approval_pending` / `eidos_autonomy_effect_gateway_queue_depth` | gauge | autonomy-core `:9090/metrics` |
| `eidos_process_memory_mb` | gauge | every instrumented service |
| `eidos_requests_total` / `eidos_request_latency_seconds` / `eidos_errors_total` | counter/histogram | shared `eidos_shared.mcp` registry (all instrumented services) |
| `eidos_llm_latency_seconds` / `eidos_llm_requests_total` / `eidos_llm_provider_health` | histogram/counter/gauge | eidos-gateway `:8768/metrics` (also autonomy-core's own LLM metrics) |
| `eidos_build_info{service,version}` | gauge (=1) | every instrumented service |

Scrape config: `prometheus/prometheus.yml` (all jobs below, localhost defaults).

## Exporter coverage (LB-03 per-service slice, t_58c78e6b)

| Service | /metrics endpoint | Port | Wiring |
|---------|-------------------|------|--------|
| autonomy-core | tick.py `/metrics` | 9090 | core + shared registries combined |
| prers-baseline-collector | collector daemon | 9091 | core registry + baseline heartbeat |
| identity | `identity.http_monitor` | 8776 | `add_metrics_routes` (shared) + dream-duration collector |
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

## Alert rules (the 3 critical alerts)

`prometheus/alerts.yml` is the source of truth for metric names (`eidos_*`
prefix) — coordinate any label/name change on the exporter side BEFORE editing
it. `DreamCycleFailure` / `PRERSBaselineFailure` use
`(time() - metric > threshold) AND (metric > 0)`: a gauge that was never
initialized (fresh deploy) does NOT fire. Exporters initialize the gauge at
startup from persisted state (`PRERSBaselineState.last_save`, dream-cycle
state) or, when no state exists, to *now* (grace window = one full threshold
period before the first legitimate firing). `AutonomyCoreTickFailure` uses a
RATE threshold (>1% of ticks failing over 5m), so a single transient fail-soft
step error does not page.

## Alertmanager (platform lane, t_b9489698)

`alertmanager/alertmanager.yml`:

- **Routing** — default receiver `eidos-journal`; critical alerts fan out to
  journal AND `eidos-telegram` (Captain) via the `continue: true` pattern.
- **Storm guards** — (1) `group_by: [alertname, service]` dedupes by problem,
  not instance; (2) inhibition: a critical alert suppresses any lower-severity
  variant of the same (alertname, service); (3) cascade guard:
  `AutonomyCoreTickFailure` (root cause — the dream heartbeat is written BY
  the tick loop) inhibits `DreamCycleFailure` (downstream symptom).
  `PRERSBaselineFailure` is deliberately NOT inhibited (independent failure
  domain).
- **Receivers** — both are webhook posts to `notify_bridge.py`
  (127.0.0.1:9096): `/notify/journal` writes every alert to the systemd
  journal (`journalctl --user -t eidos-alerts`, priority mapped from
  severity); `/notify/telegram` forwards to the Telegram Bot API.
- **Telegram credentials** — NOT in the repo. Provision
  `/home/erika/observability/alert-bridge.env` (chmod 600) with
  `EIDOS_ALERT_TELEGRAM_BOT_TOKEN` / `EIDOS_ALERT_TELEGRAM_CHAT_ID`
  (+ optional `EIDOS_ALERT_TELEGRAM_DRY_RUN=1`); the unit loads it via
  `EnvironmentFile=-`. Without credentials the bridge degrades gracefully
  (journal-only + a logged notice), it does not crash or retry-storm.

### High availability — decision: single node

A 2-instance HA pair (gossip mesh) is intentionally NOT deployed: the eidos
stack is single-host, a second instance shares the failure domain, and
systemd `Restart=always` covers restart resilience. If eidos ever moves
multi-node, the mesh sketch is: same `alertmanager.yml` on both nodes,
`--cluster.listen-address=<node-ip>:9094` on each, `--cluster.peer=<other-node>:9094`
on the first, and a shared/LB'd webhook receiver — Alertmanager's gossip
replicates the notification log so a node failure loses nothing.

## Deployment (systemd user services)

Units live in `systemd/` and are installed to `~/.config/systemd/user/`:

```bash
cp platform/systemd/eidos-{prometheus,alertmanager,alert-bridge,grafana}.service \
   ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now \
   eidos-prometheus eidos-alertmanager eidos-alert-bridge eidos-grafana
```

Prometheus runs the repo config directly (`--config.file` points at
`platform/prometheus/prometheus.yml`); Grafana provisions dashboards FROM THE
REPO (`GF_PATHS_PROVISIONING=platform/grafana/provisioning`) — editing
`eidos-overview.json` updates the live dashboard within 30s, no manual import.
Alertmanager config reload: `systemctl --user reload eidos-alertmanager`
(SIGHUP).

## Verification

### 1. Static checks (no services needed)

```bash
cd platform/prometheus
/home/erika/observability/bin/promtool check config prometheus.yml
/home/erika/observability/bin/promtool check rules alerts.yml
/home/erika/observability/bin/promtool test rules alerts_test.yml
cd ../alertmanager
/home/erika/observability/bin/amtool check-config alertmanager.yml
```

`alerts_test.yml` proves the injected-failure firing contract for
`AutonomyCoreTickFailure` (rate-based, simulates cleanly). The two
wall-clock staleness alerts CANNOT be unit-tested: promtool simulates the
clock (`time()` returns the simulated evaluation time), so a staleness
expression can never become true inside a unit test with a positive
timestamp. Those are verified live instead (below).

### 2. Live end-to-end (real Prometheus + Alertmanager + journal)

```bash
WORKDIR=$(mktemp -d) bash platform/prometheus/live_alert_verification.sh
```

Phases: (0) fresh-deploy guards — ts=0 heartbeats produce no staleness match;
(1) injection — a synthetic exporter serves a climbing tick-failure rate +
heartbeats pinned ~27.8h/~2.8h in the past, and a REAL Prometheus evaluating
the shipped `alerts.yml` against the REAL wall clock shows all 3 alerts
FIRING (the 26h/2h thresholds are simulated by old timestamps, not waited
out); (2) Alertmanager holds all 3 critical alerts; (3) the notification
bridge wrote them to `journalctl --user -t eidos-alerts`; (4) the Telegram
receiver path is proven in dry-run mode (real send awaits credentials).

### 3. Dashboard "No Data" verifier

```bash
python3 platform/grafana/verify_dashboard_queries.py \
    --prometheus-url http://127.0.0.1:9095        # production
# or against the verification stack's synthetic full-contract Prometheus:
python3 platform/grafana/verify_dashboard_queries.py --strict
```

Every panel query is substituted with the template variables and executed;
panels returning zero series are reported. Against the synthetic verification
stack the criterion is 0 No-Data panels. Against PRODUCTION today, panels
backed by the new LB-03 metrics report No-Data **until the eidos services are
restarted with the exporter builds** (the live processes predate f5e0ea4 /
f083f2a) — that restart is Honoka's operational verification step
(t_8a7442c2); until then the verifier quantifies the residual gap explicitly
instead of hiding it.

### 4. Honoka's operational checklist

1. `curl -s localhost:9090/metrics | grep eidos_autonomy_tick_failure_total`
2. Restart the eidos services (loads the exporter builds) → dashboard panels
   fill in; re-run the verifier with `--strict`.
3. Inject a failing tick → `AutonomyCoreTickFailure` fires in Alertmanager
   after the `for:` window; check `journalctl --user -t eidos-alerts`.
4. Stop the dream-cycle cron → `DreamCycleFailure` within 26h.
5. Stop the prers-baseline timer → `PRERSBaselineFailure` within 2h.
6. Provision Telegram credentials → confirm a critical alert reaches the
   Captain's chat.