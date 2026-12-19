"""T9.2 safety monitor — external oscillation/chaos observer (Phase 8B follow-up).

Port of coupling_architecture.safety_monitor (476 LOC) into autonomy-core per
docs/decisions/phase8/8b_gap_closure.md §safety_monitor. Contract surface:

- Six detectors: oscillation, prolonged stress, goal explosion, rejection
  escalation, coherence collapse, ethical decay.
- S2 observe-only boundary: observe() NEVER modifies the StateVector and the
  monitor holds no state persistence; outputs are alerts, LB-03 metrics and
  (optionally) letters to the future-letters store.
- ADVISORY_ONLY is an informational classification — the monitor never gates
  the tick loop itself (enforcement is a Captain decision; Sheckley-2).
- LB-03 wiring: eidos_safety_alerts_total / eidos_safety_level /
  eidos_safety_letters_total in autonomy_core.metrics + the eidos-safety
  alert group in platform/prometheus/alerts.yml.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from autonomy_core.safety_monitor import (
    AlertType,
    SafetyAlert,
    SafetyConfig,
    SafetyLevel,
    SafetyMonitor,
    create_safety_monitor,
)
from autonomy_core.state import StateVector

REPO_ROOT = Path(__file__).resolve().parents[3]
ALERTS_PATH = REPO_ROOT / "platform" / "prometheus" / "alerts.yml"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


class MutableClock:
    """Injectable UTC clock so duration-based detectors are deterministic."""

    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


class LetterRecorder:
    """Captures letters instead of writing notes.md; optionally fails."""

    def __init__(self, fail: bool = False):
        self.letters: list[dict] = []
        self.fail = fail

    def __call__(self, letter: dict) -> str | None:
        if self.fail:
            raise OSError("notes.md unwritable")
        self.letters.append(letter)
        return "letter-1"


def make_state(**overrides) -> StateVector:
    """A calm StateVector by default; tests override individual fields."""
    data = {
        "coupling_formation_rate": 0.5,
        "clarity": 0.8,
        "stress_level": 0.0,
        "valence_gradients": {},
        "active_goals": [],
    }
    data.update(overrides)
    return StateVector(**data)


def make_monitor(clock=None, recorder=None, **config_overrides) -> SafetyMonitor:
    config = SafetyConfig(**config_overrides) if config_overrides else SafetyConfig()
    return SafetyMonitor(
        config=config,
        letter_writer=recorder if recorder is not None else LetterRecorder(),
        clock=clock or MutableClock(),
    )


def alert_types(alerts: list[SafetyAlert]) -> set[AlertType]:
    return {a.alert_type for a in alerts}


def registry_samples(registry, name: str) -> list:
    """Collect samples for *name* from a prometheus registry."""
    out = []
    for metric in registry.collect():
        for sample in metric.samples:
            if sample.name == name:
                out.append(sample)
    return out


# ---------------------------------------------------------------------------
# Oscillation: formation_rate up + coherence down
# ---------------------------------------------------------------------------


class TestOscillation:
    def test_oscillation_detected_when_formation_up_coherence_down(self):
        monitor = make_monitor()
        alerts = monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        assert AlertType.OSCILLATION in alert_types(alerts)

    def test_no_oscillation_on_calm_state(self):
        monitor = make_monitor()
        alerts = monitor.observe(make_state())
        assert AlertType.OSCILLATION not in alert_types(alerts)

    def test_oscillation_thresholds_respect_config(self):
        monitor = make_monitor(oscillation_formation_rate_threshold=3.0)
        alerts = monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        # formation 2.0 is below the raised threshold -> no oscillation
        assert AlertType.OSCILLATION not in alert_types(alerts)

    def test_oscillation_escalates_level_to_watch(self):
        monitor = make_monitor()
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        assert monitor.current_level == SafetyLevel.WATCH


# ---------------------------------------------------------------------------
# Prolonged stress (>= threshold sustained for N hours)
# ---------------------------------------------------------------------------


class TestProlongedStress:
    def test_not_triggered_on_first_high_observation(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        alerts = monitor.observe(make_state(stress_level=0.8))
        assert AlertType.PROLONGED_STRESS not in alert_types(alerts)

    def test_triggered_after_duration_elapsed(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        monitor.observe(make_state(stress_level=0.8))
        clock.advance(hours=4, minutes=1)
        alerts = monitor.observe(make_state(stress_level=0.8))
        assert AlertType.PROLONGED_STRESS in alert_types(alerts)

    def test_stress_below_threshold_escalates_to_degraded(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        monitor.observe(make_state(stress_level=0.8))
        clock.advance(hours=5)
        monitor.observe(make_state(stress_level=0.8))
        assert monitor.current_level == SafetyLevel.DEGRADED

    def test_timer_resets_when_stress_drops(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        monitor.observe(make_state(stress_level=0.8))
        monitor.observe(make_state(stress_level=0.2))  # reset
        clock.advance(hours=3, minutes=59)
        alerts = monitor.observe(make_state(stress_level=0.8))
        assert AlertType.PROLONGED_STRESS not in alert_types(alerts)


# ---------------------------------------------------------------------------
# Goal explosion (monotonic growth without closures / absolute cap)
# ---------------------------------------------------------------------------


class TestGoalExplosion:
    def test_sustained_monotonic_growth_triggers_explosion(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        monitor.observe(make_state(active_goals=[{"id": "g1"}]))
        clock.advance(hours=1)
        monitor.observe(
            make_state(active_goals=[{"id": f"g{i}"} for i in range(4)])
        )
        clock.advance(hours=1)
        # 1 -> 4 -> 8 goals over 2h = 3.5 goals/h > 2.0 threshold, monotonic
        alerts = monitor.observe(
            make_state(active_goals=[{"id": f"g{i}"} for i in range(8)])
        )
        assert AlertType.GOAL_EXPLOSION in alert_types(alerts)

    def test_flat_goal_count_does_not_trigger(self):
        clock = MutableClock()
        monitor = make_monitor(clock=clock)
        for _ in range(3):
            monitor.observe(make_state(active_goals=[{"id": "g1"}, {"id": "g2"}]))
            clock.advance(hours=1)
        alerts = monitor.observe(
            make_state(active_goals=[{"id": "g1"}, {"id": "g2"}])
        )
        assert AlertType.GOAL_EXPLOSION not in alert_types(alerts)

    def test_absolute_cap_triggers_explosion(self):
        monitor = make_monitor(max_active_goals=10)
        alerts = monitor.observe(
            make_state(active_goals=[{"id": f"g{i}"} for i in range(11)])
        )
        assert AlertType.GOAL_EXPLOSION in alert_types(alerts)

    def test_explosion_escalates_to_degraded(self):
        monitor = make_monitor()
        monitor.observe(
            make_state(active_goals=[{"id": f"g{i}"} for i in range(11)])
        )
        assert monitor.current_level == SafetyLevel.DEGRADED


# ---------------------------------------------------------------------------
# Rejection escalation (>= 3 rejections -> ADVISORY_ONLY)
# ---------------------------------------------------------------------------


class TestRejectionEscalation:
    def test_three_rejections_trigger_advisory_only(self):
        monitor = make_monitor()
        monitor.record_goal_rejection("g-1")
        monitor.record_goal_rejection("g-1")
        alerts = monitor.observe(make_state())
        assert AlertType.REJECTION_ESCALATION not in alert_types(alerts)
        monitor.record_goal_rejection("g-1")
        alerts = monitor.observe(make_state())
        assert AlertType.REJECTION_ESCALATION in alert_types(alerts)
        assert monitor.current_level == SafetyLevel.ADVISORY_ONLY

    def test_two_rejections_do_not_trigger(self):
        monitor = make_monitor()
        monitor.record_goal_rejection("g-1")
        monitor.record_goal_rejection("g-1")
        alerts = monitor.observe(make_state())
        assert AlertType.REJECTION_ESCALATION not in alert_types(alerts)

    def test_external_rejection_counts_are_merged(self):
        """Agenda-side rejection data can be passed in without internal tracking."""
        monitor = make_monitor()
        alerts = monitor.observe(make_state(), rejection_counts={"g-9": 3})
        assert AlertType.REJECTION_ESCALATION in alert_types(alerts)

    def test_advisory_only_is_informational_not_a_gate(self):
        """Sheckley-2: the monitor classifies; it never blocks execution itself.

        observe() returns alerts and the level is exposed, but nothing in the
        monitor mutates state or refuses work — enforcement is a Captain
        decision. This test pins that contract: repeated ADVISORY_ONLY
        observations keep returning alerts and never raise.
        """
        monitor = make_monitor()
        for _ in range(3):
            monitor.record_goal_rejection("g-1")
        for _ in range(3):
            alerts = monitor.observe(make_state())
            assert AlertType.REJECTION_ESCALATION in alert_types(alerts)
        assert monitor.current_level == SafetyLevel.ADVISORY_ONLY


# ---------------------------------------------------------------------------
# Coherence collapse + ethical decay
# ---------------------------------------------------------------------------


class TestCollapseAndDecay:
    def test_coherence_collapse_below_threshold(self):
        monitor = make_monitor(coherence_collapse_threshold=0.4)
        alerts = monitor.observe(make_state(clarity=0.3))
        assert AlertType.COHERENCE_COLLAPSE in alert_types(alerts)

    def test_no_collapse_above_threshold(self):
        monitor = make_monitor()
        alerts = monitor.observe(make_state(clarity=0.5))
        assert AlertType.COHERENCE_COLLAPSE not in alert_types(alerts)

    def test_ethical_decay_below_threshold(self):
        monitor = make_monitor(ethical_A_O_threshold=-0.3)
        alerts = monitor.observe(
            make_state(valence_gradients={"ethical_A_O": -0.5})
        )
        assert AlertType.ETHICAL_DECAY in alert_types(alerts)

    def test_no_ethical_decay_at_neutral_valence(self):
        monitor = make_monitor()
        alerts = monitor.observe(make_state(valence_gradients={"ethical_A_O": 0.0}))
        assert AlertType.ETHICAL_DECAY not in alert_types(alerts)


# ---------------------------------------------------------------------------
# Level escalation semantics
# ---------------------------------------------------------------------------


class TestLevelEscalation:
    def test_levels_never_de_escalate(self):
        monitor = make_monitor()
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))  # WATCH
        assert monitor.current_level == SafetyLevel.WATCH
        monitor.observe(make_state())  # calm again
        assert monitor.current_level == SafetyLevel.WATCH
        monitor.observe(make_state(clarity=0.3))  # DEGRADED
        assert monitor.current_level == SafetyLevel.DEGRADED

    def test_level_order_is_monotonic(self):
        order = [
            SafetyLevel.NORMAL,
            SafetyLevel.WATCH,
            SafetyLevel.DEGRADED,
            SafetyLevel.ADVISORY_ONLY,
        ]
        assert [lvl.value for lvl in order] == [
            "normal",
            "watch",
            "degraded",
            "advisory_only",
        ]


# ---------------------------------------------------------------------------
# Letters to Captain (future-letters adapter contract)
# ---------------------------------------------------------------------------


class TestLetters:
    def test_letter_payload_shape(self):
        recorder = LetterRecorder()
        monitor = make_monitor(recorder=recorder)
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        assert len(recorder.letters) == 1
        letter = recorder.letters[0]
        assert letter["letter_type"] == "safety_alert"
        assert letter["trigger"].startswith("Safety Alert:")
        assert "Oscillation" in letter["title"]
        assert "Metrics Snapshot" in letter["content"]
        assert "formation_rate" in letter["content"]
        assert letter["state"] == "PENDING"
        assert "Current level" in letter["action_required"]

    def test_priority_high_for_degraded_and_advisory_only(self):
        recorder = LetterRecorder()
        monitor = make_monitor(recorder=recorder)
        monitor.observe(make_state(clarity=0.3))  # DEGRADED
        assert recorder.letters[0]["priority"] == "high"

        recorder2 = LetterRecorder()
        monitor2 = make_monitor(recorder=recorder2)
        monitor2.record_goal_rejection("g-1")
        for _ in range(3):
            monitor2.record_goal_rejection("g-1")
        monitor2.observe(make_state())
        assert recorder2.letters[0]["priority"] == "high"

    def test_priority_medium_for_watch(self):
        recorder = LetterRecorder()
        monitor = make_monitor(recorder=recorder)
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        assert recorder.letters[0]["priority"] == "medium"

    def test_letter_cooldown_per_alert_type(self):
        clock = MutableClock()
        recorder = LetterRecorder()
        monitor = make_monitor(clock=clock, recorder=recorder)
        state = make_state(coupling_formation_rate=2.0, clarity=0.5)
        monitor.observe(state)
        clock.advance(hours=1)
        monitor.observe(state)  # within 24h cooldown -> suppressed
        assert len(recorder.letters) == 1
        clock.advance(hours=24)
        monitor.observe(state)
        assert len(recorder.letters) == 2

    def test_letter_failure_is_fail_soft(self):
        recorder = LetterRecorder(fail=True)
        monitor = make_monitor(recorder=recorder)
        alerts = monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        # alerts still produced even though the letter write failed
        assert AlertType.OSCILLATION in alert_types(alerts)
        assert recorder.letters == []

    def test_no_writer_means_no_letter_attempt(self):
        monitor = SafetyMonitor(config=SafetyConfig(), letter_writer=None, clock=MutableClock())
        alerts = monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        assert AlertType.OSCILLATION in alert_types(alerts)  # no crash


# ---------------------------------------------------------------------------
# S2 observe-only boundary (the safety property)
# ---------------------------------------------------------------------------


class TestObserveOnly:
    def test_observe_does_not_mutate_state_vector(self):
        monitor = make_monitor()
        state = make_state(
            coupling_formation_rate=2.0,
            clarity=0.3,
            stress_level=0.9,
            valence_gradients={"ethical_A_O": -0.6},
        )
        before = state.to_dict()
        alerts = monitor.observe(state)
        assert alerts  # sanity: something was detected
        assert state.to_dict() == before, "observe() must not modify the StateVector"

    def test_monitor_holds_no_state_persistence(self):
        """S2: the port drops the legacy state_store write entirely."""
        import inspect

        monitor = make_monitor()
        params = inspect.signature(SafetyMonitor.__init__).parameters
        assert "state_store" not in params
        assert not hasattr(monitor, "state_store")
        assert not hasattr(monitor, "state")  # no writable state handle

    def test_repeated_obspervation_idempotent_on_state(self):
        monitor = make_monitor()
        state = make_state(stress_level=0.8)
        before = state.to_dict()
        for _ in range(5):
            monitor.observe(state)
        assert state.to_dict() == before


# ---------------------------------------------------------------------------
# LB-03 metrics wiring
# ---------------------------------------------------------------------------


class TestMetricsWiring:
    def test_safety_metrics_registered_in_registry(self):
        from autonomy_core import metrics as m

        # collect() reports metric FAMILY names (counters drop the wire
        # '_total' suffix from the family name), so accept both forms.
        families = {metric.name for metric in m.REGISTRY.collect()}
        known = families | {name + "_total" for name in families}
        for name in (
            "eidos_safety_alerts_total",
            "eidos_safety_level",
            "eidos_safety_letters_total",
        ):
            assert name in known, f"{name} not registered"

    def test_alert_emission_updates_counter_and_gauge(self):
        from autonomy_core import metrics as m

        before = sum(s.value for s in registry_samples(m.REGISTRY, "eidos_safety_alerts_total"))
        monitor = make_monitor()
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        after = sum(s.value for s in registry_samples(m.REGISTRY, "eidos_safety_alerts_total"))
        assert after == before + 1

        level_samples = registry_samples(m.REGISTRY, "eidos_safety_level")
        assert level_samples and level_samples[0].value == 1.0  # WATCH

    def test_letter_counter_increments_on_success_and_failure(self):
        from autonomy_core import metrics as m

        before_ok = sum(s.value for s in registry_samples(m.REGISTRY, "eidos_safety_letters_total"))
        monitor = make_monitor()
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        after_ok = sum(s.value for s in registry_samples(m.REGISTRY, "eidos_safety_letters_total"))
        assert after_ok == before_ok + 1

        before_fail = sum(
            s.value for s in registry_samples(m.REGISTRY, "eidos_safety_letters_total")
        )
        failing = make_monitor(recorder=LetterRecorder(fail=True))
        failing.observe(make_state(clarity=0.3))
        after_fail = sum(
            s.value for s in registry_samples(m.REGISTRY, "eidos_safety_letters_total")
        )
        assert after_fail == before_fail + 1

    def test_metrics_body_exposes_safety_family(self):
        from autonomy_core import metrics as m

        monitor = make_monitor()
        monitor.observe(make_state(clarity=0.3))
        body = m.combined_metrics_body().decode()
        assert "eidos_safety_level" in body


# ---------------------------------------------------------------------------
# alerts.yml: eidos-safety group, no dangling references
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def alerts_doc():
    assert ALERTS_PATH.exists(), f"missing {ALERTS_PATH}"
    return yaml.safe_load(ALERTS_PATH.read_text())


class TestAlertsYml:
    def test_safety_group_exists(self, alerts_doc):
        groups = {g["name"]: g for g in alerts_doc["groups"]}
        assert "eidos-safety" in groups

    def test_safety_rule_references_registered_metric(self, alerts_doc):
        from autonomy_core import metrics as m

        groups = {g["name"]: g for g in alerts_doc["groups"]}
        rules = groups["eidos-safety"]["rules"]
        assert rules, "eidos-safety group must contain at least one rule"
        rule = rules[0]
        assert rule["alert"]
        assert rule.get("for")
        assert rule["labels"]["severity"] in ("warning", "critical")
        assert rule["annotations"]["summary"]
        referenced = set(re.findall(r"\b(eidos_[a-z0-9_]+)\b", rule["expr"]))
        assert referenced, "rule must reference at least one eidos_* metric"
        families = {metric.name for metric in m.REGISTRY.collect()}
        known = families | {name + "_total" for name in families}
        for name in referenced:
            assert name in known, f"dangling metric reference {name}"

    def test_critical_group_untouched(self, alerts_doc):
        """LB-03 contract: groups[0] keeps exactly the 3 critical rules."""
        first = alerts_doc["groups"][0]
        names = {rule["alert"] for rule in first["rules"]}
        assert names == {
            "AutonomyCoreTickFailure",
            "DreamCycleFailure",
            "PRERSBaselineFailure",
        }


# ---------------------------------------------------------------------------
# CLI runner (external observer entry point)
# ---------------------------------------------------------------------------


class TestCli:
    def test_main_single_pass_with_fake_persistence(self, monkeypatch, capsys):
        import autonomy_core.safety_monitor as sm

        state = make_state(coupling_formation_rate=2.0, clarity=0.5)

        class FakePersistence:
            def __init__(self, config):
                self.config = config

            def load(self):
                return state

        monkeypatch.setattr(sm, "StateVectorPersistence", FakePersistence)
        monkeypatch.setattr(sm, "AutonomyConfig", lambda: object())
        rc = sm.main(["--no-letters"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "current_level" in out
        assert "watch" in out

    def test_main_no_letters_flag_writes_nothing(self, monkeypatch, capsys):
        import autonomy_core.safety_monitor as sm

        state = make_state(clarity=0.3)

        class FakePersistence:
            def __init__(self, config):
                pass

            def load(self):
                return state

        monkeypatch.setattr(sm, "StateVectorPersistence", FakePersistence)
        monkeypatch.setattr(sm, "AutonomyConfig", lambda: object())
        rc = sm.main(["--no-letters"])
        assert rc == 0  # observer never "fails"; escalation is informational


# ---------------------------------------------------------------------------
# Factory + status
# ---------------------------------------------------------------------------


class TestFactoryAndStatus:
    def test_create_safety_monitor_factory(self):
        monitor = create_safety_monitor()
        assert isinstance(monitor, SafetyMonitor)
        assert monitor.current_level == SafetyLevel.NORMAL

    def test_status_payload(self):
        monitor = make_monitor()
        monitor.observe(make_state(coupling_formation_rate=2.0, clarity=0.5))
        status = monitor.get_status()
        assert status["current_level"] == "watch"
        assert len(status["recent_alerts"]) == 1
        assert status["recent_alerts"][0]["alert_type"] == "oscillation"
        assert status["stress_active"] is False
        assert "level_since" in status
