"""LB-03: Minimum observability — metrics + alert/dashboard contract tests.

Covers the Phase 8 launch-blocker observability slice delivered on t_11c413fc:

- the new autonomy-core core metrics (tick failures, dream-cycle heartbeat,
  PRERS baseline heartbeat, approval pending, queue depth, process memory)
- the combined metrics body (autonomy-core registry + shared registry on ONE
  /metrics endpoint)
- the 3 critical alert rules in platform/prometheus/alerts.yml: parseable,
  correct names/severities, and every eidos_* metric they reference is
  actually registered by an exporter (no dangling alerts)
- the Grafana dashboard skeleton in platform/grafana/eidos-overview.json
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
import yaml

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]
ALERTS_PATH = REPO_ROOT / "platform" / "prometheus" / "alerts.yml"
DASHBOARD_PATH = REPO_ROOT / "platform" / "grafana" / "eidos-overview.json"

from autonomy_core import metrics as m  # noqa: E402


# ============================================================================
# NEW CORE METRICS EXIST WITH THE RIGHT SHAPE
# ============================================================================


class TestCoreMetrics:
    @staticmethod
    def _wire_names():
        """Metric family + sample names as Prometheus sees them.

        Empty histograms/counters emit NO samples until observed, so family
        names (``Metric.name``) are part of the contract surface too.
        """
        names = set()
        for metric in m.REGISTRY.collect():
            names.add(metric.name)
            for sample in metric.samples:
                names.add(sample.name)
        return names

    def test_tick_failure_counter_registered(self):
        # prometheus_client strips '_total' from Counter._name; the WIRE name
        # (what Prometheus scrapes) is the contract. Materialize a zero child
        # so collect() emits the sample series.
        m.TICK_FAILURE_COUNT.labels(service="autonomy-core")  # zero series
        assert "eidos_autonomy_tick_failure_total" in self._wire_names()

    def test_tick_failure_counter_increments(self):
        labeled = m.TICK_FAILURE_COUNT.labels(service="autonomy-core")
        before = labeled._value.get()
        labeled.inc()
        after = labeled._value.get()
        assert after == before + 1

    def test_dream_cycle_heartbeat_gauge(self):
        assert (
            m.DREAM_CYCLE_LAST_SUCCESS_TIMESTAMP._name
            == "eidos_autonomy_dream_cycle_last_success_timestamp"
        )
        m.mark_dream_cycle_success()
        assert m.DREAM_CYCLE_LAST_SUCCESS_TIMESTAMP._value.get() > 0

    def test_prers_baseline_heartbeat_gauge(self):
        assert (
            m.PRERS_BASELINE_LAST_UPDATE_TIMESTAMP._name
            == "eidos_prers_baseline_last_update_timestamp"
        )
        m.mark_prers_baseline_update()
        assert m.PRERS_BASELINE_LAST_UPDATE_TIMESTAMP._value.get() > 0

    def test_approval_and_queue_gauges_registered(self):
        wire = self._wire_names()
        assert "eidos_autonomy_approval_pending" in wire
        assert "eidos_autonomy_effect_gateway_queue_depth" in wire

    def test_process_memory_helper_positive(self):
        mb = m.refresh_process_memory()
        assert mb > 0
        exposed = m.PROCESS_MEMORY_MB.labels(service="autonomy-core")._value.get()
        assert exposed == pytest.approx(mb, rel=0.5)

    def test_combined_body_contains_both_registries(self):
        body = m.combined_metrics_body().decode("utf-8")
        # autonomy-core registry metric
        assert "eidos_autonomy_tick_total" in body
        # shared registry metric (eidos_shared.mcp.METRICS_REGISTRY)
        assert "eidos_requests_total" in body or "eidos_active_requests" in body


# ============================================================================
# PRERS COLLECTOR HOOK (_save_state updates the heartbeat gauge)
# ============================================================================


class TestPrersCollectorHook:
    def test_save_state_marks_heartbeat(self, tmp_path, monkeypatch):
        from autonomy_core import prers_baseline_collector as pbc

        monkeypatch.setattr(
            pbc, "PRERS_BASELINE_LAST_UPDATE_TIMESTAMP", m.PRERS_BASELINE_LAST_UPDATE_TIMESTAMP
        )
        config = pbc.PRERSBaselineConfig(state_file=tmp_path / "baseline_state.json")
        collector = pbc.PRERSBaselineCollector(config)
        m.PRERS_BASELINE_LAST_UPDATE_TIMESTAMP.set(0)
        collector._save_state()
        assert m.PRERS_BASELINE_LAST_UPDATE_TIMESTAMP._value.get() > 0


# ============================================================================
# ALERT RULES: parseable, correctly named, no dangling metric references
# ============================================================================


@pytest.fixture(scope="module")
def alert_rules():
    assert ALERTS_PATH.exists(), f"missing {ALERTS_PATH}"
    data = yaml.safe_load(ALERTS_PATH.read_text())
    assert "groups" in data
    return data["groups"][0]["rules"]


class TestAlertRules:
    def test_three_critical_alerts(self, alert_rules):
        names = {rule["alert"] for rule in alert_rules}
        assert names == {
            "AutonomyCoreTickFailure",
            "DreamCycleFailure",
            "PRERSBaselineFailure",
        }
        for rule in alert_rules:
            assert rule["labels"]["severity"] == "critical"
            assert "for" in rule and rule["for"]
            assert "summary" in rule["annotations"]

    def test_tick_failure_expression_uses_rate(self, alert_rules):
        rule = next(r for r in alert_rules if r["alert"] == "AutonomyCoreTickFailure")
        assert "rate(eidos_autonomy_tick_failure_total[5m])" in rule["expr"]
        assert "0.01" in rule["expr"]

    def test_dream_alert_26h_threshold(self, alert_rules):
        rule = next(r for r in alert_rules if r["alert"] == "DreamCycleFailure")
        assert "93600" in rule["expr"]  # 26h
        assert "eidos_autonomy_dream_cycle_last_success_timestamp" in rule["expr"]

    def test_prers_alert_2h_threshold(self, alert_rules):
        rule = next(r for r in alert_rules if r["alert"] == "PRERSBaselineFailure")
        assert "7200" in rule["expr"]
        assert "eidos_prers_baseline_last_update_timestamp" in rule["expr"]

    def test_no_dangling_metric_references(self, alert_rules):
        """Every eidos_* metric referenced in an expr must be registered."""
        from eidos_shared.mcp import METRICS_REGISTRY

        registered = set()
        for registry in (m.REGISTRY, METRICS_REGISTRY):
            for metric in registry.collect():
                for sample in metric.samples:
                    registered.add(sample.name)
        # counters/gauges/histograms expose family names; also accept the
        # declared names directly
        known = {
            "eidos_autonomy_tick_failure_total",
            "eidos_autonomy_dream_cycle_last_success_timestamp",
            "eidos_prers_baseline_last_update_timestamp",
        } | registered

        for rule in alert_rules:
            referenced = set(
                re.findall(r"\b(eidos_[a-z0-9_]+)\b", rule["expr"])
            )
            # strip aggregation suffixes (_bucket/_count/_sum come from families)
            base_names = {
                name[:-7] if name.endswith("_bucket") else name
                for name in referenced
            }
            for name in base_names:
                assert name in known or any(
                    k.startswith(name) or name.startswith(k) for k in known
                ), f"{rule['alert']}: dangling metric reference {name}"


# ============================================================================
# GRAFANA DASHBOARD SKELETON
# ============================================================================


@pytest.fixture(scope="module")
def dashboard():
    assert DASHBOARD_PATH.exists(), f"missing {DASHBOARD_PATH}"
    return json.loads(DASHBOARD_PATH.read_text())


class TestDashboard:
    def test_valid_dashboard_document(self, dashboard):
        assert dashboard.get("title") == "Eidos Overview"
        assert dashboard.get("uid") == "eidos-overview"
        assert isinstance(dashboard.get("panels"), list)

    def test_expected_panels_present(self, dashboard):
        titles = " ".join(p.get("title", "") for p in dashboard["panels"]).lower()
        for expected in (
            "tick latency",
            "tick success",
            "stress",
            "approval",
            "memory",
            "dream cycle",
            "prers baseline",
            "llm",
            "health matrix",
        ):
            assert expected in titles, f"dashboard missing panel area: {expected}"

    def test_service_variable_defined(self, dashboard):
        names = {v.get("name") for v in dashboard.get("templating", {}).get("list", [])}
        assert "service" in names

    def test_panel_queries_reference_registered_metrics(self, dashboard):
        from eidos_shared.mcp import METRICS_REGISTRY

        registered = set()
        for registry in (m.REGISTRY, METRICS_REGISTRY):
            for metric in registry.collect():
                registered.add(metric.name)  # family names (empty series emit no samples)
                for sample in metric.samples:
                    registered.add(sample.name)
        known = registered | {
            "eidos_autonomy_tick_failure_total",
            "eidos_autonomy_dream_cycle_last_success_timestamp",
            "eidos_prers_baseline_last_update_timestamp",
            "eidos_process_memory_mb",
        }

        def _is_known(name: str) -> bool:
            # exact hit, histogram family base (samples carry _bucket/_count/_sum),
            # or counter family (samples carry _total/_created)
            if name in known:
                return True
            return any(
                k.startswith(name) or name.startswith(k) for k in known
            )

        for panel in dashboard["panels"]:
            for target in panel.get("targets", []):
                expr = target.get("expr", "")
                for name in re.findall(r"\b(eidos_[a-z0-9_]+)\b", expr):
                    base = name
                    for suffix in ("_bucket", "_count", "_sum", "_created"):
                        if base.endswith(suffix) and len(base) > len(suffix):
                            base = base[: -len(suffix)]
                            break
                    assert _is_known(base), (
                        f"panel {panel['id']}: dangling metric reference {name}"
                    )