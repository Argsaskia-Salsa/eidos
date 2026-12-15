"""Phase 4.17.5 — Rumination + SelfEfficacy integration (G7).

Validates the Phase 4.12 cognitive lane end-to-end:

    detection (stuck loops / Bandura mastery history)
      -> stress modulation (A_A channel ramps: rumination severity,
         low self-efficacy mastery)
      -> RealityTest factor (factor 7 ``self_efficacy`` blocks the action;
         factor ``stress`` blocks when the A_A ramp crosses the threshold)

Acceptance criteria covered:
- RuminationDetector detects stuck loops (repetition + ground + persistence
  + negative affect signals)
- SelfEfficacyTracker updates mastery / vicarious / verbal / physiological
  (all four Bandura sources)
- Detection feeds stress modulation (CouplingStressDetector A_A channel)
- RealityTest gates on self-efficacy mastery (fail-closed, blocking factor)

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from eidos_shared.types import StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
)
from autonomy_core.reality_test import RealityTest
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import (
    PATTERN_LOW_GROUND_ALIGNMENT,
    PATTERN_REPEATED_THOUGHTS,
    RuminationDetector,
)
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.stress import CHANNEL_A_A, CouplingStressDetector

# ======================================================================
# TEST DOUBLES
# ======================================================================


class StubSoulManager:
    def __init__(self, signature_value: float = 0.8):
        self.signature_value = signature_value

    def get_signature(self) -> list[float]:
        return [self.signature_value] * 11


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def config(tmp_path: Path) -> AutonomyConfig:
    return AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")


def stuck_thought() -> dict:
    """One record of a stuck loop: repetition + low ground + high persistence."""
    return {
        "direction": [0.5, 0.5, 0.5],
        "ground_alignment": 0.02,
        "persistence": 0.95,
    }


def fresh_thought(i: int) -> dict:
    """A divergent, well-grounded thought (no rumination)."""
    return {
        "direction": [float(i % 3) * 0.3, float((i + 1) % 4) * 0.2, 0.1 * i],
        "ground_alignment": 0.9,
        "persistence": 0.1,
    }


def negative_state() -> SystemState:
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=-0.6,
        arousal=0.8,
        clarity=0.3,
        stress_level=0.7,
        stress_source=StressSource.A_A,
        leading_motive="growth",
        coupling_formation_rate=0.2,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={},
        prediction_error_rate=0.3,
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


def calm_state() -> SystemState:
    state = negative_state()
    state.valence = 0.4
    state.arousal = 0.4
    state.clarity = 0.7
    state.stress_level = 0.2
    return state


def make_file_read_plan(tmp_path: Path, action_id: str = "a-se") -> ActionPlan:
    target = tmp_path / "target.txt"
    target.write_text("content")
    return ActionPlan(
        action_id=action_id,
        action_type=ActionType.TOOL_CALL,
        coupling_type="tactical_A_W",
        tool_name="file_read",
        params={"path": str(target)},
        effects=[
            Effect(
                type=EffectType.KNOWLEDGE_READ,
                coupling_type="tactical_A_W",
                magnitude=0.2,
                reversible=True,
            )
        ],
    )


def build_wired_reality_test(
    config: AutonomyConfig,
    tmp_path: Path,
    *,
    tracker: SelfEfficacyTracker | None = None,
    rumination: RuminationDetector | None = None,
    seed_tool_successes: int = 5,
    soul: StubSoulManager | None = None,
) -> tuple[RealityTest, RealityTestingLayer, CouplingStressDetector]:
    """All-real wiring: calm grounding surfaces + injected 4.12 modules."""
    layer = RealityTestingLayer(
        config=config, state_dir=tmp_path / "snap", session_id="t"
    )
    for _ in range(seed_tool_successes):
        layer.execute_and_measure("file_read", actual_outcome=True)
    social = SocialModel(config=config, state_dir=tmp_path / "snap", session_id="t")
    stress = CouplingStressDetector(
        config,
        reality_testing=layer,
        social_model=social,
        soul_manager=soul,
        self_efficacy_tracker=tracker,
        rumination_detector=rumination,
        events_path=tmp_path / "stress_events.jsonl",
    )
    rt = RealityTest(
        config=config,
        reality_testing=layer,
        social_model=social,
        soul_manager=soul if soul is not None else StubSoulManager(),
        stress_detector=stress,
        self_efficacy_tracker=tracker,
    )
    return rt, layer, stress


# ======================================================================
# RUMINATION DETECTION (4.12.2)
# ======================================================================


class TestRuminationDetection:
    def test_stuck_loop_detected(self, config, tmp_path):
        det = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(10):
            result = det.observe(stuck_thought(), state=negative_state())
        assert result.detected is True
        assert result.severity > 0.0
        assert PATTERN_REPEATED_THOUGHTS in result.patterns or result.pattern

    def test_divergent_thoughts_not_detected(self, config, tmp_path):
        det = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for i in range(10):
            result = det.observe(fresh_thought(i), state=calm_state())
        assert result.detected is False
        assert result.severity == 0.0

    def test_low_ground_alignment_pattern(self, config, tmp_path):
        det = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(10):
            result = det.observe(stuck_thought())
        assert result.detected is True
        assert PATTERN_LOW_GROUND_ALIGNMENT in result.patterns


# ======================================================================
# SELF-EFFICACY — ALL FOUR BANDURA SOURCES
# ======================================================================


class TestSelfEfficacySources:
    def test_mastery_experience_moves_belief(self, config, tmp_path):
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        before = tracker.get_mastery("file_read")
        after_success = tracker.update_mastery(True, domain="file_read")
        assert after_success > before
        after_failure = tracker.update_mastery(False, domain="file_read")
        assert after_failure < after_success

    def test_vicarious_scaled_by_credibility(self, config, tmp_path):
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        base = tracker.get_mastery("x")
        credible = tracker.update_vicarious(True, domain="x", credibility=1.0)
        non_credible = tracker.update_vicarious(True, domain="x", credibility=0.05)
        assert credible > base
        # A non-credible model barely moves the belief (Bandura)
        assert abs(non_credible - credible) < abs(credible - base)

    def test_verbal_persuasion_and_physiological(self, config, tmp_path):
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        encouraged = tracker.update_verbal_persuasion(True, domain="y")
        assert encouraged > tracker.prior or encouraged >= 0.5
        discouraged = tracker.update_verbal_persuasion(False, domain="y")
        assert discouraged < encouraged
        # Physiological: high arousal is debilitative
        physio = tracker.update_physiological(arousal=0.95, stress=0.9)
        assert physio <= tracker.prior or physio < encouraged

    def test_mastery_collapse_blocks_reality_test_factor7(self, config, tmp_path):
        """30 mastery failures => factor 7 ``self_efficacy`` blocks the action."""
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(30):
            tracker.update_mastery(False, domain="file_read")
        assert tracker.get_mastery("file_read") < 0.3

        rt, _, _ = build_wired_reality_test(
            config, tmp_path, tracker=tracker
        )
        result = rt.test(make_file_read_plan(tmp_path), calm_state())
        factor = result.factors["self_efficacy"]
        assert factor.passed is False
        assert result.blocking_factor == "self_efficacy"
        assert result.viable is False
        assert result.confidence == pytest.approx(6 / 7)

    def test_mastery_recovery_unblocks(self, config, tmp_path):
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(30):
            tracker.update_mastery(False, domain="file_read")
        for _ in range(60):
            tracker.update_mastery(True, domain="file_read")

        rt, _, _ = build_wired_reality_test(config, tmp_path, tracker=tracker)
        result = rt.test(make_file_read_plan(tmp_path), calm_state())
        assert result.factors["self_efficacy"].passed is True

    def test_untracked_tool_not_blocked(self, config, tmp_path):
        """Neutral prior: a fresh tool passes factor 7 (new tools not blocked)."""
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        rt, _, _ = build_wired_reality_test(config, tmp_path, tracker=tracker)
        result = rt.test(make_file_read_plan(tmp_path), calm_state())
        assert result.factors["self_efficacy"].passed is True

    def test_no_tracker_neutral_factor(self, config, tmp_path):
        rt, _, _ = build_wired_reality_test(config, tmp_path, tracker=None)
        result = rt.test(make_file_read_plan(tmp_path), calm_state())
        assert result.factors["self_efficacy"].passed is True
        assert "neutral" in result.factors["self_efficacy"].details


# ======================================================================
# DETECTION → STRESS MODULATION (4.12.5 A_A channel)
# ======================================================================


class TestStressModulation:
    def test_rumination_severity_raises_aa_channel(self, config, tmp_path):
        det_rum = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(10):
            det_rum.observe(stuck_thought(), state=negative_state())
        # The stress detector calls detect() WITHOUT state — mirror that
        result = det_rum.detect()
        assert result.detected is True

        stress = CouplingStressDetector(
            config,
            rumination_detector=det_rum,
            events_path=tmp_path / "stress_events.jsonl",
        )
        levels = stress.compute_channel_levels()
        # A_A == max(drift=0, mastery ramp=0, rumination severity)
        assert levels[CHANNEL_A_A] == pytest.approx(result.severity)
        assert levels[CHANNEL_A_A] > 0.0

    def test_low_mastery_raises_aa_channel(self, config, tmp_path):
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(60):
            tracker.update_mastery(False)
        stress = CouplingStressDetector(
            config,
            self_efficacy_tracker=tracker,
            events_path=tmp_path / "stress_events.jsonl",
        )
        levels = stress.compute_channel_levels()
        assert levels[CHANNEL_A_A] == pytest.approx(
            tracker.get_stress_level(stress.self_efficacy_mastery_threshold)
        )
        assert levels[CHANNEL_A_A] > 0.0

    def test_rumination_blocks_via_reality_test_stress_factor(
        self, config, tmp_path
    ):
        """Detected rumination ramps A_A; with the stress threshold at the
        ramp level the RealityTest stress factor fails closed."""
        det_rum = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        for _ in range(10):
            det_rum.observe(stuck_thought(), state=negative_state())
        severity = det_rum.detect(state=negative_state()).severity
        assert severity > 0.0

        rt, _, stress = build_wired_reality_test(
            config, tmp_path, rumination=det_rum
        )
        # Threshold exactly at the A_A ramp => channel at/over threshold
        rt.stress_threshold = max(0.05, severity)
        result = rt.test(make_file_read_plan(tmp_path), negative_state())
        factor = result.factors["stress"]
        if stress.compute_channel_levels()[CHANNEL_A_A] >= rt.stress_threshold:
            assert factor.passed is False
            assert result.viable is False
        else:
            # severity below the floor clamp: factor still computed from channels
            assert factor.score == pytest.approx(
                1.0 - max(stress.compute_channel_levels().values())
            )

    def test_missing_upstream_modules_degrade_to_zero(self, config, tmp_path):
        """Fail-soft: no rumination/mastery wiring => A_A contributes 0."""
        stress = CouplingStressDetector(
            config, events_path=tmp_path / "stress_events.jsonl"
        )
        levels = stress.compute_channel_levels()
        assert levels[CHANNEL_A_A] == 0.0


# ======================================================================
# FULL 4.12 LANE — detection → modulation → gate
# ======================================================================


class TestFullRuminationLane:
    def test_stuck_loop_then_gate_block_then_recovery(self, config, tmp_path):
        """One narrative arc: rumination detected, A_A ramps, RealityTest
        stress factor blocks; after the loop clears, the gate opens again."""
        det_rum = RuminationDetector(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snap", session_id="t"
        )
        rt, _, stress = build_wired_reality_test(
            config, tmp_path, tracker=tracker, rumination=det_rum
        )
        rt.stress_threshold = 0.05  # identity stress is the sensitive channel

        # Stuck phase
        for _ in range(10):
            det_rum.observe(stuck_thought(), state=negative_state())
        levels = stress.compute_channel_levels()
        assert levels[CHANNEL_A_A] > 0.05
        result = rt.test(make_file_read_plan(tmp_path, "a-stuck"), negative_state())
        assert result.factors["stress"].passed is False
        assert result.viable is False

        # Recovery phase: divergent thoughts + calm state + mastery wins
        det_rum2 = RuminationDetector(
            config=config, state_dir=tmp_path / "snap2", session_id="t"
        )
        for i in range(12):
            det_rum2.observe(fresh_thought(i), state=calm_state())
        assert det_rum2.detect(state=calm_state()).detected is False
        for _ in range(30):
            tracker.update_mastery(True, domain="file_read")
        rt2, _, _stress2 = build_wired_reality_test(
            config, tmp_path / "t2", tracker=tracker, rumination=det_rum2
        )
        result2 = rt2.test(make_file_read_plan(tmp_path, "a-recover"), calm_state())
        assert result2.factors["stress"].passed is True
        assert result2.factors["self_efficacy"].passed is True
