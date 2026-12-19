#!/usr/bin/env python3
"""Synthetic eidos metric-contract exporter for LB-03 verification (t_b9489698).

Serves the FULL eidos_* metric exposition contract (every metric referenced by
platform/prometheus/alerts.yml and platform/grafana/eidos-overview.json) on
GET /metrics, with injectable failure scenarios — the "inject failure" side of
the live alert-firing tests.

NOT a production component: this exists so the alert rules and the Grafana
dashboard can be verified against a known metric contract without restarting
the live eidos stack (whose processes predate the exporter builds).

Scenarios are read from a JSON file on EVERY scrape (flip scenarios live
without restarting):

    {"tick_failure": false, "stale_dream": false, "stale_prers": false}

      tick_failure  — eidos_autonomy_tick_failure_total climbs +1/10s
                      (rate ~0.1/s > 0.01 -> AutonomyCoreTickFailure fires)
      stale_dream   — dream-cycle heartbeat pinned ~27.8h in the past
                      (> 26h -> DreamCycleFailure fires)
      stale_prers   — PRERS baseline heartbeat pinned ~2.8h in the past
                      (> 2h -> PRERSBaselineFailure fires)

Guard phase (never-initialized gauges, ts == 0): write the scenario file as
    {"guard": true}
and the exporter serves ts == 0 for both heartbeat metrics — the live harness
then asserts the `ts > 0` fresh-deploy guards keep the staleness alerts quiet.

Counters are time-derived (monotonic) so rate() has real motion; histogram
bucket counts grow proportionally so histogram_quantile() returns stable
percentiles.

Usage:
    EIDOS_TEST_EXPORTER_PORT=19091 \
    EIDOS_TEST_EXPORTER_SCENARIO=/path/to/scenario.json \
    python3 test_exporter.py
"""

from __future__ import annotations

import json
import math
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_SCENARIO = {"tick_failure": False, "stale_dream": False, "stale_prers": False}

# Tick-duration histogram (mirrors autonomy_core.metrics.TICK_DURATION buckets)
TICK_BUCKETS = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0]
# Cumulative share of observations below each bucket edge (monotonic)
TICK_CUM_SHARE = {0.01: 0.05, 0.025: 0.15, 0.05: 0.35, 0.1: 0.60, 0.25: 0.82,
                  0.5: 0.93, 1.0: 0.98, 2.5: 0.997, 5.0: 1.0}
# LLM latency histogram (mirrors eidos_shared.mcp.LLM_LATENCY buckets)
LLM_BUCKETS = [0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0]
LLM_CUM_SHARE = {0.1: 0.02, 0.25: 0.08, 0.5: 0.20, 1.0: 0.45, 2.5: 0.72,
                 5.0: 0.88, 10.0: 0.96, 30.0: 0.995, 60.0: 1.0}

# Services covered by the contract (matches prometheus.yml jobs + build_info)
MEMORY_SERVICES = {
    "autonomy-core": 187.4,
    "identity": 96.2,
    "eidos-gateway": 231.8,
    "reflexd": 54.1,
    "apperception": 102.7,
    "prers-service": 61.3,
}
BUILD_INFO_SERVICES = sorted(set(MEMORY_SERVICES) | {
    "future-letters", "temporal-store", "predict-learn",
    "curiosity-daemon", "curiosity-monitor", "agent-channel",
})


def _scenario() -> dict:
    path = os.environ.get("EIDOS_TEST_EXPORTER_SCENARIO", "")
    if not path:
        return dict(DEFAULT_SCENARIO)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else dict(DEFAULT_SCENARIO)
    except (OSError, ValueError):
        return dict(DEFAULT_SCENARIO)


def _histogram_lines(name: str, labels: str, total: int, buckets: list[float],
                     cum: dict, mean: float) -> list[str]:
    lines = []
    count = max(0, int(total))
    for edge in buckets:
        bucket_count = int(count * cum[edge])
        lines.append(
            f'{name}_bucket{{{labels},le="{edge}"}} {bucket_count}'
        )
    lines.append(f'{name}_bucket{{{labels},le="+Inf"}} {count}')
    lines.append(f"{name}_sum{{{labels}}} {count * mean:.6f}")
    lines.append(f"{name}_count{{{labels}}} {count}")
    return lines


def render_metrics() -> str:
    now = time.time()
    scen = _scenario()
    guard = bool(scen.get("guard"))
    lines: list[str] = []

    def emit(name: str, mtype: str, help_text: str, samples: list[str]) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {mtype}")
        lines.extend(samples)

    # --- autonomy-core tick contract ---------------------------------------
    tick_total = int(now / 5)  # +1 every 5s
    emit("eidos_autonomy_tick_total", "counter",
         "Total number of tick cycles completed",
         [f'eidos_autonomy_tick_total{{service="autonomy-core"}} {tick_total}'])

    if scen.get("tick_failure") and not guard:
        failure_total = int((now - _epoch_start()) / 10)  # +1 every 10s
    else:
        failure_total = 0
    emit("eidos_autonomy_tick_failure_total", "counter",
         "Total number of failed ticks",
         [f'eidos_autonomy_tick_failure_total{{service="autonomy-core"}} {failure_total}'])

    emit("eidos_autonomy_tick_duration_seconds", "histogram",
         "Tick cycle duration in seconds",
         _histogram_lines("eidos_autonomy_tick_duration_seconds",
                          'service="autonomy-core"', tick_total * 2,
                          TICK_BUCKETS, TICK_CUM_SHARE, 0.045))

    stress = 0.20 + 0.05 * math.sin(now / 60.0)
    emit("eidos_autonomy_tick_stress", "gauge",
         "Current stress level from tick",
         [f'eidos_autonomy_tick_stress{{service="autonomy-core"}} {stress:.4f}'])
    emit("eidos_autonomy_tick_stress_channel", "gauge",
         "Per-channel stress level (3-channel coupling architecture)",
         [f'eidos_autonomy_tick_stress_channel{{service="autonomy-core",channel="A_W"}} {0.15 + 0.03 * math.sin(now / 90.0):.4f}',
          f'eidos_autonomy_tick_stress_channel{{service="autonomy-core",channel="A_O"}} {0.25 + 0.04 * math.sin(now / 120.0):.4f}',
          f'eidos_autonomy_tick_stress_channel{{service="autonomy-core",channel="A_A"}} {0.10 + 0.02 * math.sin(now / 75.0):.4f}'])
    emit("eidos_autonomy_tick_coherence", "gauge",
         "Current coherence level from tick",
         [f'eidos_autonomy_tick_coherence{{service="autonomy-core"}} 0.8123'])

    # --- dream cycle --------------------------------------------------------
    if guard:
        dream_ts = 0.0
    elif scen.get("stale_dream"):
        dream_ts = now - 100000  # ~27.8h — past the 26h threshold
    else:
        dream_ts = now - 3600    # healthy: last success 1h ago
    emit("eidos_autonomy_dream_cycle_last_success_timestamp", "gauge",
         "Epoch seconds of the last successful dream cycle",
         [f'eidos_autonomy_dream_cycle_last_success_timestamp{{service="autonomy-core"}} {dream_ts:.0f}'])
    emit("eidos_autonomy_dream_cycle_total", "counter",
         "Dream cycle invocations",
         [f'eidos_autonomy_dream_cycle_total{{service="autonomy-core",status="completed"}} {int(now / 86400)}'])
    emit("eidos_identity_dream_cycle_last_duration_seconds", "gauge",
         "Duration of the last completed dream cycle, in seconds",
         [f'eidos_identity_dream_cycle_last_duration_seconds{{service="identity"}} 42.7'])

    # --- PRERS baseline -----------------------------------------------------
    if guard:
        prers_ts = 0.0
    elif scen.get("stale_prers"):
        prers_ts = now - 10000  # ~2.8h — past the 2h threshold
    else:
        prers_ts = now - 1800   # healthy: updated 30m ago
    emit("eidos_prers_baseline_last_update_timestamp", "gauge",
         "Epoch seconds of the last PRERS baseline persistence",
         [f'eidos_prers_baseline_last_update_timestamp{{service="prers-baseline-collector"}} {prers_ts:.0f}'])

    # --- EffectGateway / approvals ------------------------------------------
    emit("eidos_autonomy_approval_pending", "gauge",
         "Pending approvals awaiting human decision",
         [f'eidos_autonomy_approval_pending{{service="autonomy-core"}} 3'])
    emit("eidos_autonomy_effect_gateway_queue_depth", "gauge",
         "Effect gateway queue depth (pending + hindsight)",
         [f'eidos_autonomy_effect_gateway_queue_depth{{service="autonomy-core"}} 5'])

    # --- process memory -----------------------------------------------------
    emit("eidos_process_memory_mb", "gauge",
         "Resident memory of the exporting process in MB",
         [f'eidos_process_memory_mb{{service="{svc}"}} {mb + 2.5 * math.sin(now / 300.0 + i):.1f}'
          for i, (svc, mb) in enumerate(sorted(MEMORY_SERVICES.items()))])

    # --- shared HTTP contract ----------------------------------------------
    req_total = int(now / 7)
    emit("eidos_requests_total", "counter",
         "Total number of requests",
         [f'eidos_requests_total{{service="{svc}"}} {req_total + i}'
          for i, svc in enumerate(sorted(MEMORY_SERVICES))])
    latency_lines: list[str] = []
    for i, svc in enumerate(sorted(MEMORY_SERVICES)):
        latency_lines += _histogram_lines(
            "eidos_request_latency_seconds", f'service="{svc}"',
            req_total + i, LLM_BUCKETS, LLM_CUM_SHARE, 0.08)
    emit("eidos_request_latency_seconds", "histogram",
         "Request latency in seconds", latency_lines)
    emit("eidos_errors_total", "counter",
         "Total number of errors",
         [f'eidos_errors_total{{service="{svc}"}} 0' for svc in sorted(MEMORY_SERVICES)])

    # --- LLM gateway contract (eidos-gateway :8768) -------------------------
    llm_total = int(now / 11)
    emit("eidos_llm_requests_total", "counter",
         "Total LLM gateway requests",
         [f'eidos_llm_requests_total{{provider="strata",action_type="chat",status="success"}} {llm_total}',
          f'eidos_llm_requests_total{{provider="strata",action_type="chat",status="failure"}} 2'])
    emit("eidos_llm_latency_seconds", "histogram",
         "LLM request latency",
         _histogram_lines("eidos_llm_latency_seconds",
                          'provider="strata",action_type="chat"', llm_total,
                          LLM_BUCKETS, LLM_CUM_SHARE, 1.8))
    emit("eidos_llm_provider_health", "gauge",
         "LLM provider health (1 = last call healthy, 0 = last call failed)",
         [f'eidos_llm_provider_health{{provider="strata"}} 1'])

    # --- build info (version label source) ---------------------------------
    emit("eidos_build_info", "gauge",
         "Build information; value is always 1 (service/version carried in labels)",
         [f'eidos_build_info{{service="{svc}",version="0.1.0"}} 1'
          for svc in BUILD_INFO_SERVICES])

    return "\n".join(lines) + "\n"


_START = time.time()


def _epoch_start() -> float:
    return _START


class MetricsHandler(BaseHTTPRequestHandler):
    server_version = "eidos-test-exporter/1.0"

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") not in ("/metrics", ""):
            self.send_response(404)
            self.end_headers()
            return
        body = render_metrics().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # verification exporter stays quiet


def main() -> int:
    port = int(os.environ.get("EIDOS_TEST_EXPORTER_PORT", "19091"))
    server = ThreadingHTTPServer(("127.0.0.1", port), MetricsHandler)
    print(f"[test-exporter] listening on 127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())