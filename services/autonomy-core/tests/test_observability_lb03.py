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
ALERTS_TEST_PATH = REPO_ROOT / "platform" / "prometheus" / "alerts_test.yml"
PROM_CONFIG_PATH = REPO_ROOT / "platform" / "prometheus" / "prometheus.yml"
ALERTMANAGER_PATH = REPO_ROOT / "platform" / "alertmanager" / "alertmanager.yml"
BRIDGE_PATH = REPO_ROOT / "platform" / "alertmanager" / "notify_bridge.py"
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

    def test_stress_channel_gauge_registered(self):
        # LB-03 platform lane (t_b9489698): 3-channel stress breakdown for
        # the Grafana "Stress levels (3-channel)" panel (A_W/A_O/A_A).
        assert (
            m.STRESS_CHANNEL._name == "eidos_autonomy_tick_stress_channel"
        )
        assert m.STRESS_CHANNEL._labelnames == ("service", "channel")
        m.STRESS_CHANNEL.labels(service="autonomy-core", channel="A_W").set(0.25)
        assert "eidos_autonomy_tick_stress_channel" in self._wire_names()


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

    def test_template_variables_defined(self, dashboard):
        # LB-03 card requirement: variables service, instance, version.
        variables = {v.get("name"): v for v in dashboard.get("templating", {}).get("list", [])}
        assert "service" in variables
        assert "instance" in variables
        assert "version" in variables
        # service/version resolve from the canonical info metric
        assert "eidos_build_info" in variables["service"].get("query", "")
        assert "eidos_build_info" in variables["version"].get("query", "")
        # instance resolves from the scrape health metric
        assert "up" in variables["instance"].get("query", "")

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
            # registered by identity.http_monitor at import time (dream-cycle
            # duration collector, t_b9489698) — not in this test process
            "eidos_identity_dream_cycle_last_duration_seconds",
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

    def test_card_panels_present(self, dashboard):
        """The full LB-03 card panel list (platform lane, t_b9489698)."""
        titles = " ".join(p.get("title", "") for p in dashboard["panels"]).lower()
        for expected in (
            "p999",                        # tick latency percentiles incl. p999
            "success rate",                # tick success rate
            "3-channel",                   # stress levels (3-channel)
            "effect gateway queue",        # Effect Gateway queue
            "approval pending",            # approval pending
            "memory usage",                # memory usage
            "dream cycle duration",        # dream cycle duration
            "prers baseline age",          # PRERS baseline age
            "llm latency",                 # LLM latency
            "health matrix",               # service health matrix
        ):
            assert expected in titles, f"dashboard missing card panel: {expected}"


# ============================================================================
# PLATFORM LANE (t_b9489698): Alertmanager config + Prometheus alerting wiring
# ============================================================================


@pytest.fixture(scope="module")
def alertmanager_config():
    assert ALERTMANAGER_PATH.exists(), f"missing {ALERTMANAGER_PATH}"
    return yaml.safe_load(ALERTMANAGER_PATH.read_text())


class TestAlertmanagerConfig:
    def test_route_and_receivers(self, alertmanager_config):
        route = alertmanager_config["route"]
        assert route["receiver"] == "eidos-journal"
        # storm guard: dedupe by problem, not instance
        assert set(route.get("group_by", [])) >= {"alertname", "service"}
        receiver_names = {r["name"] for r in alertmanager_config["receivers"]}
        assert receiver_names == {"eidos-journal", "eidos-telegram"}

    def test_critical_fans_out_to_journal_and_telegram(self, alertmanager_config):
        routes = alertmanager_config["route"].get("routes", [])
        critical = [
            r for r in routes
            if any("critical" in m for m in r.get("matchers", []))
        ]
        assert len(critical) >= 2, "critical alerts must fan out (journal + telegram)"
        assert any(r.get("continue") for r in critical), (
            "fan-out requires continue:true on the first matching sub-route"
        )
        receivers = {r["receiver"] for r in critical}
        assert receivers == {"eidos-journal", "eidos-telegram"}

    def test_inhibition_rules_present(self, alertmanager_config):
        rules = alertmanager_config.get("inhibit_rules", [])
        assert len(rules) >= 2, "expected severity-suppression + cascade guards"
        # severity suppression: critical inhibits non-critical, same problem
        sev_rule = next(
            (r for r in rules if any("severity" in m for m in r.get("source_matchers", []))),
            None,
        )
        assert sev_rule is not None
        assert set(sev_rule.get("equal", [])) >= {"alertname", "service"}
        # cascade guard: tick failure (root) inhibits dream failure (symptom)
        assert any(
            any("AutonomyCoreTickFailure" in m for m in r.get("source_matchers", []))
            and any("DreamCycleFailure" in m for m in r.get("target_matchers", []))
            for r in rules
        ), "missing tick-failure -> dream-failure cascade guard"

    def test_webhook_receivers_point_at_bridge(self, alertmanager_config):
        urls = set()
        for receiver in alertmanager_config["receivers"]:
            for webhook in receiver.get("webhook_configs", []):
                urls.add(webhook["url"])
        assert urls == {
            "http://127.0.0.1:9096/notify/journal",
            "http://127.0.0.1:9096/notify/telegram",
        }, "receiver webhooks must target the notification bridge"

    def test_bridge_serves_the_declared_endpoints(self):
        assert BRIDGE_PATH.exists(), f"missing {BRIDGE_PATH}"
        source = BRIDGE_PATH.read_text(encoding="utf-8")
        for endpoint in ("/notify/journal", "/notify/telegram", "/healthz"):
            assert endpoint in source, f"bridge missing endpoint {endpoint}"
        # journal delivery chain must be present
        assert "systemd-cat" in source and "eidos-alerts" in source


class TestPrometheusAlertingWiring:
    def test_alerting_section_targets_alertmanager(self):
        assert PROM_CONFIG_PATH.exists(), f"missing {PROM_CONFIG_PATH}"
        config = yaml.safe_load(PROM_CONFIG_PATH.read_text())
        alertmanagers = config.get("alerting", {}).get("alertmanagers", [])
        assert alertmanagers, "prometheus.yml must push alerts to Alertmanager"
        targets = {
            t
            for am in alertmanagers
            for sc in am.get("static_configs", [])
            for t in sc.get("targets", [])
        }
        assert "localhost:9093" in targets

    def test_rule_files_still_wire_alerts(self):
        config = yaml.safe_load(PROM_CONFIG_PATH.read_text())
        assert "alerts.yml" in config.get("rule_files", [])


class TestRuleUnitTestFile:
    def test_unit_test_file_covers_tick_failure_alert(self):
        assert ALERTS_TEST_PATH.exists(), f"missing {ALERTS_TEST_PATH}"
        data = yaml.safe_load(ALERTS_TEST_PATH.read_text())
        assert "alerts.yml" in data.get("rule_files", [])
        tested_alerts = {
            entry.get("alertname")
            for test in data.get("tests", [])
            for entry in test.get("alert_rule_test", [])
        }
        # The rate-based alert is unit-testable; the wall-clock staleness
        # alerts are verified by the live injection harness instead
        # (promtool simulates time() — see the file's scope note).
        assert "AutonomyCoreTickFailure" in tested_alerts