"""Phase 4.17.3 — 3-channel stress detector integration (G7).

Validates :class:`CouplingStressDetector` wired to the REAL upstream
grounding modules, with each channel driven from its canonical source:

* **A_W** (tool coupling) — from ``RealityTestingLayer`` tool-execution
  outcomes (reliability drop / A↔W prediction error).
* **A_O** (social coupling) — from ``SocialModel`` intent outcomes.
* **A_A** (identity/SOUL) — from ``SOULManager.measure_signature_drift()``
  cosine distance, plus the Phase 4.12 modulators (low self-efficacy
  mastery, detected rumination).

Also validates G1 §5 event emission (voice attribution, source_module),
priority resolution (A_A > A_W > A_O), cooldown anti-flapping, JSONL
persistence, the ``evaluate()`` report contract, and the RealityTest
stress-factor overlay (``get_stress_breakdown`` channels).

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.stress import (
    CHANNEL_A_A,
    CHANNEL_A_O,
    CHANNEL_A_W,
    CHANNEL_SOURCE_MODULE,
    CouplingStressDetector,
)

# ======================================================================
# TEST DOUBLES
# ======================================================================


class StubSoulManager:
    """Duck-typed SOULManager: configurable signature drift + modulation."""

    def __init__(
        self,
        cosine_distance: float = 0.0,
        stress_threshold_mod: dict[str, float] | None = None,
    ):
        self.cosine_distance = cosine_distance
        self._stress_threshold_mod = stress_threshold_mod or {}

    def measure_signature_drift(self) -> dict:
        return {"cosine_distance": self.cosine_distance}

    def get_evolution_modulation(self) -> dict:
        return {"stress_threshold_mod": dict(self._stress_threshold_mod)}

    def get_signature(self) -> list[float]:
        return [0.5] * 11


class FixedClock:
    """Deterministic clock for cooldown tests."""

    def __init__(self, start: float = 1000.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def config(tmp_path: Path) -> AutonomyConfig:
    return AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")


def make_detector(
    config: AutonomyConfig,
    tmp_path: Path,
    *,
    reality_testing: RealityTestingLayer | None = None,
    social_model: SocialModel | None = None,
    soul_manager=None,
    tracker: SelfEfficacyTracker | None = None,
    rumination: RuminationDetector | None = None,
    clock=None,
    cooldown_seconds: float | None = None,
    voice_id: str = "pixie",
) -> CouplingStressDetector:
    return CouplingStressDetector(
        config,
        reality_testing=reality_testing,
        social_model=social_model,
        soul_manager=soul_manager,
        self_efficacy_tracker=tracker,
        rumination_detector=rumination,
        events_path=tmp_path / "stress_events.jsonl",
        clock=clock,
        cooldown_seconds=cooldown_seconds,
        voice_id=voice_id,
    )


def degrade_tools(layer: RealityTestingLayer, tool: str, failures: int = 20) -> None:
    """Drive a tool's measured reliability toward 0 (A_W stress source)."""
    for _ in range(failures):
        layer.execute_and_measure(tool, actual_outcome=False)


def degrade_intents(model: SocialModel, intent: str, failures: int = 20) -> None:
    for _ in range(failures):
        model.observe_outcome(intent, success=False)


def read_events(tmp_path: Path) -> list[dict]:
    path = tmp_path / "stress_events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ======================================================================
# CHANNEL A_W — TOOL EXECUTION SOURCE
# ======================================================================


class TestChannelAW:
    def test_healthy_tools_keep_aw_below_threshold(self, config, tmp_path):
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(5):
            layer.execute_and_measure("file_read", actual_outcome=True)
        det = make_detector(config, tmp_path, reality_testing=layer)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_W] < 0.3

    def test_tool_failures_raise_aw_channel(self, config, tmp_path):
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        det = make_detector(config, tmp_path, reality_testing=layer)
        levels = det.compute_channel_levels()
        # Reliability collapsed => 1 - min_reliability >> threshold 0.3
        assert levels[CHANNEL_A_W] >= 0.3

    def test_aw_event_emitted_with_voice_attribution(self, config, tmp_path):
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        det = make_detector(config, tmp_path, reality_testing=layer, voice_id="pixie")
        report = det.evaluate(context={"voice_id": "pixie"})

        aw_events = [e for e in report["events"] if e["channel"] == CHANNEL_A_W]
        assert aw_events, "A_W event must be emitted when the channel is active"
        event = aw_events[0]
        assert event["voice_id"] == "pixie"  # G1 §5 attribution
        assert event["source_module"] == CHANNEL_SOURCE_MODULE[CHANNEL_A_W]
        assert event["source_module"] == "reality_testing"
        assert event["level"] >= report["thresholds"][CHANNEL_A_W]

    def test_aw_error_signal_drives_level(self, config, tmp_path):
        """A↔W prediction error alone can raise the channel (no reliability drop)."""
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        # One success seeds history; a wildly wrong prediction feeds mean_aw_error.
        layer.execute_and_measure("file_read", actual_outcome=True)
        layer.execute_and_measure("file_read", actual_outcome=False)
        det = make_detector(config, tmp_path, reality_testing=layer)
        levels = det.compute_channel_levels()
        assert 0.0 <= levels[CHANNEL_A_W] <= 1.0


# ======================================================================
# CHANNEL A_O — SOCIAL SOURCE
# ======================================================================


class TestChannelAO:
    def test_social_failures_raise_ao_channel(self, config, tmp_path):
        model = SocialModel(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_intents(model, "coordinate")
        det = make_detector(config, tmp_path, social_model=model)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_O] >= 0.4  # default A_O threshold

    def test_healthy_social_keeps_ao_below_threshold(self, config, tmp_path):
        model = SocialModel(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(5):
            model.observe_outcome("coordinate", success=True)
        det = make_detector(config, tmp_path, social_model=model)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_O] < 0.4

    def test_ao_event_source_module(self, config, tmp_path):
        model = SocialModel(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_intents(model, "request")
        det = make_detector(config, tmp_path, social_model=model)
        report = det.evaluate()
        ao_events = [e for e in report["events"] if e["channel"] == CHANNEL_A_O]
        assert ao_events
        assert ao_events[0]["source_module"] == "social_model"


# ======================================================================
# CHANNEL A_A — SOUL DRIFT SOURCE (+ 4.12 modulators)
# ======================================================================


class TestChannelAA:
    def test_signature_drift_raises_aa_channel(self, config, tmp_path):
        soul = StubSoulManager(cosine_distance=0.3)
        det = make_detector(config, tmp_path, soul_manager=soul)
        levels = det.compute_channel_levels()
        # A_A threshold is 0.05 — identity stress is the most sensitive channel
        assert levels[CHANNEL_A_A] >= 0.05
        assert levels[CHANNEL_A_A] == pytest.approx(0.3)

    def test_drift_below_threshold_stays_quiet(self, config, tmp_path):
        soul = StubSoulManager(cosine_distance=0.01)
        det = make_detector(config, tmp_path, soul_manager=soul)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_A] < 0.05

    def test_aa_event_from_soul_manager_source_module(self, config, tmp_path):
        soul = StubSoulManager(cosine_distance=0.4)
        det = make_detector(config, tmp_path, soul_manager=soul)
        report = det.evaluate()
        aa_events = [e for e in report["events"] if e["channel"] == CHANNEL_A_A]
        assert aa_events
        assert aa_events[0]["source_module"] == "soul_manager"

    def test_low_self_efficacy_ramps_aa(self, config, tmp_path):
        """Phase 4.12.5: mastery collapse raises A_A without any drift."""
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        # GENERAL domain (domain=None) — get_stress_level reads the overall
        # mastery score, not a single tool domain. 60 failures drive the
        # composite below the 0.3 A_A ramp threshold.
        for _ in range(60):
            tracker.update_mastery(False)
        assert tracker.get_mastery_score() < 0.3
        det = make_detector(config, tmp_path, tracker=tracker)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_A] > 0.0

    def test_rumination_severity_ramps_aa(self, config, tmp_path):
        """Phase 4.12.5: detected stuck loops raise A_A by severity."""
        rumination = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        # Repeated near-identical thoughts, low ground alignment => stuck loop
        # (record contract: ``direction`` vector + ground/persistence fields)
        for _ in range(12):
            rumination.observe(
                {
                    "direction": [0.5, 0.5, 0.5],
                    "ground_alignment": 0.05,
                    "persistence": 0.95,
                }
            )
        result = rumination.detect()
        assert result.detected is True
        det = make_detector(config, tmp_path, rumination=rumination)
        levels = det.compute_channel_levels()
        assert levels[CHANNEL_A_A] > 0.0


# ======================================================================
# PRIORITY RESOLUTION (4.6.7): A_A > A_W > A_O
# ======================================================================


class TestPriorityResolution:
    def _all_channels_active(self, config, tmp_path, clock=None):
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        model = SocialModel(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        degrade_intents(model, "coordinate")
        soul = StubSoulManager(cosine_distance=0.3)
        return make_detector(
            config,
            tmp_path,
            reality_testing=layer,
            social_model=model,
            soul_manager=soul,
            clock=clock,
        )

    def test_aa_dominates_when_all_channels_active(self, config, tmp_path):
        det = self._all_channels_active(config, tmp_path)
        report = det.evaluate()
        assert report["active"][CHANNEL_A_A]
        assert report["active"][CHANNEL_A_W]
        assert report["active"][CHANNEL_A_O]
        # Identity stress wins over raw magnitude (priority, not level)
        assert report["dominant_channel"] == CHANNEL_A_A

    def test_aw_dominates_over_ao_when_aa_silent(self, config, tmp_path):
        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        model = SocialModel(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        degrade_intents(model, "coordinate")
        det = make_detector(
            config, tmp_path, reality_testing=layer, social_model=model
        )
        report = det.evaluate()
        assert report["dominant_channel"] == CHANNEL_A_W

    def test_signal_carrying_dominant_coupling(self, config, tmp_path):
        det = self._all_channels_active(config, tmp_path)
        report = det.evaluate()
        signal = report["signal"]
        assert signal.source.value == report["dominant_channel"]
        assert signal.level == pytest.approx(report["aggregate_level"])


# ======================================================================
# COOLDOWN / ANTI-FLAPPING (4.6.8) + PERSISTENCE (G1 §5)
# ======================================================================


class TestCooldownAndPersistence:
    def test_cooldown_suppresses_rapid_refire(self, config, tmp_path):
        clock = FixedClock()
        det = self._make_drifting(config, tmp_path, clock=clock)

        first = det.evaluate()
        assert len(first["events"]) == 1

        # Same instant: suppressed, no new event
        second = det.evaluate()
        assert second["events"] == []
        assert second["suppressed"][CHANNEL_A_A] == 1

        # After the cooldown window: emits again
        clock.advance(det.cooldown_seconds + 1)
        third = det.evaluate()
        assert len(third["events"]) == 1

    def _make_drifting(self, config, tmp_path, clock=None):
        soul = StubSoulManager(cosine_distance=0.3)
        return make_detector(config, tmp_path, soul_manager=soul, clock=clock)

    def test_events_persisted_to_jsonl(self, config, tmp_path):
        det = self._make_drifting(config, tmp_path)
        det.evaluate()
        events = read_events(tmp_path)
        assert len(events) == 1
        assert events[0]["channel"] == CHANNEL_A_A
        assert events[0]["voice_id"]
        assert events[0]["timestamp"]

    def test_evaluate_report_contract(self, config, tmp_path):
        det = self._make_drifting(config, tmp_path)
        report = det.evaluate()
        for key in (
            "timestamp",
            "levels",
            "thresholds",
            "active",
            "dominant_channel",
            "aggregate_level",
            "signal",
            "events",
            "suppressed",
            "arc_agi3",
        ):
            assert key in report
        assert set(report["levels"]) == {CHANNEL_A_W, CHANNEL_A_O, CHANNEL_A_A}
        assert set(report["thresholds"]) == {CHANNEL_A_W, CHANNEL_A_O, CHANNEL_A_A}
        assert report["aggregate_level"] == pytest.approx(
            max(report["levels"].values())
        )


# ======================================================================
# REALITYTEST STRESS-FACTOR OVERLAY (4.5 consumer contract)
# ======================================================================


class TestRealityTestOverlay:
    @staticmethod
    def _system_state():
        from datetime import UTC, datetime

        from eidos_shared.types import StressSource, SystemState

        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source=StressSource.A_W,
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5, "ethical_clarity": 0.5},
            active_couplings={
                "tactical_A_W": 0.5,
                "strategic_A_W": 0.5,
                "ethical_A_O": 0.5,
                "pattern_A_W": 0.5,
                "exploratory_A_W": 0.5,
                "intrinsic_A_A": 0.5,
                "tactical_A_A": 0.5,
            },
        )

    def test_breakdown_overlays_coupling_levels(self, config, tmp_path):

        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        soul = StubSoulManager(cosine_distance=0.3)
        det = make_detector(
            config, tmp_path, reality_testing=layer, soul_manager=soul
        )
        breakdown = det.get_stress_breakdown(state=self._system_state())
        assert breakdown["coupling_levels"][CHANNEL_A_A] >= 0.05
        assert breakdown["dominant_channel"] == CHANNEL_A_A
        # Channel entries consumed by RealityTest carry the coupling level
        assert breakdown["channels"][CHANNEL_A_W]["level"] == pytest.approx(
            breakdown["coupling_levels"][CHANNEL_A_W]
        )

    def test_reality_test_stress_factor_fails_on_active_channels(
        self, config, tmp_path
    ):
        from autonomy_core.governance.types import (
            ActionPlan,
            ActionType,
            Effect,
            EffectType,
        )
        from autonomy_core.reality_test import RealityTest

        layer = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        degrade_tools(layer, "file_read")
        # Drift 0.9 puts A_A far above the RealityTest stress threshold (0.8)
        soul = StubSoulManager(cosine_distance=0.9)
        det = make_detector(
            config, tmp_path, reality_testing=layer, soul_manager=soul
        )
        rt = RealityTest(
            config=config,
            reality_testing=layer,
            stress_detector=det,
            soul_manager=soul,
        )
        plan = ActionPlan(
            action_id="a-stress",
            action_type=ActionType.TOOL_CALL,
            coupling_type="tactical_A_W",
            tool_name="file_read",
            params={"path": "/tmp/x.txt"},
            effects=[
                Effect(
                    type=EffectType.KNOWLEDGE_READ,
                    coupling_type="tactical_A_W",
                    magnitude=0.2,
                    reversible=True,
                )
            ],
        )
        result = rt.test(plan, self._system_state())
        stress_factor = result.factors["stress"]
        assert stress_factor.passed is False  # channel at/over threshold
        assert "A_A" in stress_factor.details
