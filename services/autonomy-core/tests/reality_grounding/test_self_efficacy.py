"""Phase 4.12 — SelfEfficacyTracker Bandura model tests (G3/G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.8 self-efficacy tracking +
Bandura mastery in a single file per repo convention (siblings 4.2-4.7
use one file per module):

* Four efficacy sources — mastery experiences, vicarious experiences,
  verbal persuasion, physiological states (4.12.3/4.12.4)
* Bandura potency ordering (mastery > vicarious > verbal > physiological)
* Efficacy belief composition, domain tracking, neutral prior semantics
* ``get_stress_level`` A_A ramp (4.12.5)
* RealityTest factor 7 integration with the REAL tracker (4.12.5)
* CouplingStressDetector A_A integration (4.12.5)
* G1 §7 snapshot persistence + G1 §4 StateVector ``self_efficacy_scores``
* Config hook (thresholds.yaml ``self_efficacy`` section, fail-soft)
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_test import RealityTest
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.self_efficacy import (
    DEFAULT_ALPHA,
    DEFAULT_EFFICACY_PRIOR,
    DEFAULT_MASTERY_THRESHOLD,
    DEFAULT_SOURCE_WEIGHTS,
    GENERAL_DOMAIN,
    DomainEfficacy,
    SelfEfficacyTracker,
)
from autonomy_core.state import StateVector
from autonomy_core.stress import CouplingStressDetector

CONFIG_DIR = Path(__file__).parents[2] / "config"


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def tracker(tmp_path: Path) -> SelfEfficacyTracker:
    """Fresh tracker with isolated snapshot dir."""
    return SelfEfficacyTracker(state_dir=tmp_path, session_id="test")


@pytest.fixture
def config() -> AutonomyConfig:
    """AutonomyConfig with the real thresholds.yaml (self_efficacy section)."""
    return AutonomyConfig(thresholds_path=CONFIG_DIR / "thresholds.yaml")


def negative_tracker(tmp_path: Path, domain: str = "terminal") -> SelfEfficacyTracker:
    """Tracker driven below the 0.3 mastery gate on one domain (30 updates)."""
    tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="neg")
    for _ in range(10):
        tracker.update_mastery(False, domain)
        tracker.update_vicarious(False, domain)
        tracker.update_verbal_persuasion(False, domain)
    return tracker


def positive_tracker(tmp_path: Path, domain: str = "terminal") -> SelfEfficacyTracker:
    """Tracker driven to high efficacy on one domain (30 updates)."""
    tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="pos")
    for _ in range(10):
        tracker.update_mastery(True, domain)
        tracker.update_vicarious(True, domain)
        tracker.update_verbal_persuasion(True, domain)
    return tracker


class StubConfig:
    """Config stub exposing load_thresholds() for fail-soft tests."""

    def __init__(self, thresholds):
        self._thresholds = thresholds

    def load_thresholds(self):
        return self._thresholds


class RaisingConfig:
    """Config stub whose load_thresholds() always raises."""

    def load_thresholds(self):
        raise RuntimeError("config offline")


class StubStressConfig:
    """Config stub for CouplingStressDetector settings loading."""

    def __init__(self, stress_config):
        self.stress_thresholds: dict = {}
        self.stress_cooldown_seconds = 30
        self.arc_agi3_enabled = True
        self.arc_agi3_efficiency_threshold = 0.7
        self._cfg = stress_config

    def load_stress_detector_config(self):
        return self._cfg


# ======================================================================
# DOMAIN EFFICACY
# ======================================================================


class TestDomainEfficacy:
    def test_roundtrip(self):
        entry = DomainEfficacy(domain="terminal", mastery_ewma=0.7, mastery_count=5)
        restored = DomainEfficacy.from_dict(entry.to_dict())
        assert restored.domain == "terminal"
        assert restored.mastery_ewma == 0.7
        assert restored.mastery_count == 5
        assert restored.last_updated is None

    def test_defaults_are_prior(self):
        entry = DomainEfficacy(domain="x")
        assert entry.mastery_ewma == DEFAULT_EFFICACY_PRIOR
        assert entry.vicarious_ewma == DEFAULT_EFFICACY_PRIOR
        assert entry.verbal_ewma == DEFAULT_EFFICACY_PRIOR

    def test_from_dict_invalid_raises(self):
        with pytest.raises(ValueError):
            DomainEfficacy.from_dict({"domain": ""})
        with pytest.raises(ValueError):
            DomainEfficacy.from_dict({"domain": "x", "mastery_ewma": 1.5})
        with pytest.raises(ValueError):
            DomainEfficacy.from_dict({"domain": "x", "mastery_count": -1})
        with pytest.raises(ValueError):
            DomainEfficacy.from_dict({"domain": "x", "verbal_ewma": "high"})


# ======================================================================
# BASICS + NEUTRAL PRIOR
# ======================================================================


class TestTrackerBasics:
    def test_fresh_tracker_neutral(self, tracker):
        assert tracker.get_mastery_score() == pytest.approx(DEFAULT_EFFICACY_PRIOR)
        assert tracker.get_mastery() == pytest.approx(DEFAULT_EFFICACY_PRIOR)
        assert tracker.get_mastery("never_seen") == pytest.approx(DEFAULT_EFFICACY_PRIOR)
        assert tracker.physio_ewma == DEFAULT_EFFICACY_PRIOR

    def test_invalid_alpha_raises(self):
        for bad in (0, -0.1, 1.5, "fast", True):
            with pytest.raises(ValueError):
                SelfEfficacyTracker(alpha=bad)

    def test_invalid_prior_raises(self):
        for bad in (-0.1, 1.5, "neutral", None):
            with pytest.raises(ValueError):
                SelfEfficacyTracker(prior=bad)

    def test_invalid_source_weights_raise(self):
        with pytest.raises(ValueError):
            SelfEfficacyTracker(source_weights={"mastery": 1.5})
        with pytest.raises(ValueError):
            SelfEfficacyTracker(source_weights={"mastery": "heavy"})
        with pytest.raises(ValueError):
            # Zero-mastery override leaves only positive others... force sum 0:
            SelfEfficacyTracker(
                source_weights={
                    "mastery": 0.0,
                    "vicarious": 0.0,
                    "verbal": 0.0,
                    "physiological": 0.0,
                }
            )
        with pytest.raises(ValueError):
            SelfEfficacyTracker(source_weights="balanced")

    def test_len_and_contains(self, tracker):
        tracker.update_mastery(True, "terminal")
        assert len(tracker) == 1
        assert "terminal" in tracker
        assert "git" not in tracker

    def test_reset(self, tracker):
        tracker.update_mastery(False, "terminal")
        tracker.update_physiological(arousal=1.0)
        tracker.reset()
        assert len(tracker) == 0
        assert tracker.physio_count == 0
        assert tracker.get_mastery_score() == pytest.approx(DEFAULT_EFFICACY_PRIOR)


# ======================================================================
# MASTERY EXPERIENCES (source 1 — most potent)
# ======================================================================


class TestMasteryExperiences:
    def test_success_raises_belief(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_mastery(True, "terminal")
        assert tracker.get_mastery("terminal") > before

    def test_failure_lowers_belief(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_mastery(False, "terminal")
        assert tracker.get_mastery("terminal") < before

    def test_belief_bounded(self, tracker):
        for _ in range(200):
            tracker.update_mastery(True, "terminal")
        # Mastery-only asymptote: 0.45*1 + 0.55*prior = 0.725 (never 1.0).
        assert tracker.get_mastery("terminal") < 0.725 + 1e-9
        assert tracker.get_mastery("terminal") > 0.7

    def test_partial_numeric_outcome(self, tracker):
        tracker.update_mastery(0.5, "terminal")
        entry = tracker.domains["terminal"]
        assert entry.mastery_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR + DEFAULT_ALPHA * (0.5 - DEFAULT_EFFICACY_PRIOR)
        )

    def test_out_of_range_outcomes_clamped(self, tracker):
        tracker.update_mastery(5.0, "a")
        tracker.update_mastery(-3.0, "b")
        assert tracker.get_mastery("a") > DEFAULT_EFFICACY_PRIOR
        assert tracker.get_mastery("b") < DEFAULT_EFFICACY_PRIOR

    def test_invalid_outcome_raises(self, tracker):
        for bad in ("success", None, [1], object()):
            with pytest.raises(ValueError):
                tracker.update_mastery(bad, "terminal")

    def test_general_domain_default(self, tracker):
        tracker.update_mastery(True)
        assert GENERAL_DOMAIN in tracker.domains
        assert tracker.get_mastery(None) == tracker.get_mastery(GENERAL_DOMAIN)

    def test_return_value_is_domain_belief(self, tracker):
        belief = tracker.update_mastery(True, "terminal")
        assert belief == pytest.approx(tracker.get_mastery("terminal"))

    def test_counts_increment(self, tracker):
        tracker.update_mastery(True, "terminal")
        tracker.update_mastery(False, "terminal")
        entry = tracker.domains["terminal"]
        assert entry.mastery_count == 2
        assert entry.last_updated is not None


# ======================================================================
# VICARIOUS EXPERIENCES (source 2 — modeling)
# ======================================================================


class TestVicariousExperiences:
    def test_observed_success_raises_belief(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_vicarious(True, "terminal")
        assert tracker.get_mastery("terminal") > before

    def test_credibility_scales_effect(self, tracker):
        high = SelfEfficacyTracker(state_dir=tracker._state_dir, session_id="h")
        low = SelfEfficacyTracker(state_dir=tracker._state_dir, session_id="l")
        high.update_vicarious(True, "terminal", credibility=1.0)
        low.update_vicarious(True, "terminal", credibility=0.1)
        assert high.get_mastery("terminal") > low.get_mastery("terminal")

    def test_credibility_zero_no_effect(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_vicarious(True, "terminal", credibility=0.0)
        assert tracker.get_mastery("terminal") == pytest.approx(before)

    def test_invalid_credibility_raises(self, tracker):
        for bad in (-0.1, 1.5, "expert"):
            with pytest.raises(ValueError):
                tracker.update_vicarious(True, "terminal", credibility=bad)

    def test_invalid_outcome_raises(self, tracker):
        with pytest.raises(ValueError):
            tracker.update_vicarious("maybe", "terminal")

    def test_count_increment(self, tracker):
        tracker.update_vicarious(True, "terminal")
        assert tracker.domains["terminal"].vicarious_count == 1


# ======================================================================
# VERBAL PERSUASION (source 3)
# ======================================================================


class TestVerbalPersuasion:
    def test_encouragement_raises_belief(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_verbal_persuasion(True, "terminal")
        assert tracker.get_mastery("terminal") > before

    def test_discouragement_lowers_belief(self, tracker):
        before = tracker.get_mastery("terminal")
        tracker.update_verbal_persuasion(False, "terminal")
        assert tracker.get_mastery("terminal") < before

    def test_credibility_scales_effect(self, tracker):
        expert = SelfEfficacyTracker(state_dir=tracker._state_dir, session_id="e")
        novice = SelfEfficacyTracker(state_dir=tracker._state_dir, session_id="n")
        expert.update_verbal_persuasion(True, "terminal", credibility=1.0)
        novice.update_verbal_persuasion(True, "terminal", credibility=0.2)
        assert expert.get_mastery("terminal") > novice.get_mastery("terminal")

    def test_invalid_inputs_raise(self, tracker):
        with pytest.raises(ValueError):
            tracker.update_verbal_persuasion(None, "terminal")
        with pytest.raises(ValueError):
            tracker.update_verbal_persuasion(True, "terminal", credibility=2.0)

    def test_count_increment(self, tracker):
        tracker.update_verbal_persuasion(True, "terminal")
        assert tracker.domains["terminal"].verbal_count == 1


# ======================================================================
# PHYSIOLOGICAL STATES (source 4)
# ======================================================================


class TestPhysiologicalStates:
    def test_high_arousal_stress_lowers_contribution(self, tracker):
        tracker.update_physiological(arousal=1.0, stress=1.0)
        assert tracker.physio_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR
            + DEFAULT_ALPHA * (0.0 - DEFAULT_EFFICACY_PRIOR),
        )

    def test_calm_raises_contribution(self, tracker):
        tracker.update_physiological(arousal=0.0, stress=0.0)
        assert tracker.physio_ewma > DEFAULT_EFFICACY_PRIOR

    def test_mapping_input(self, tracker):
        tracker.update_physiological({"arousal": 0.8, "stress": 0.4})
        expected = 1.0 - (0.5 * 0.8 + 0.5 * 0.4)  # 0.6
        assert tracker.physio_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR + DEFAULT_ALPHA * (expected - DEFAULT_EFFICACY_PRIOR)
        )

    def test_scalar_input_is_arousal(self, tracker):
        tracker.update_physiological(1.0)
        # arousal 1.0, stress defaults to 0.0 → contribution 0.5.
        expected = 0.5
        assert tracker.physio_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR + DEFAULT_ALPHA * (expected - DEFAULT_EFFICACY_PRIOR)
        )

    def test_kwargs_override_mapping(self, tracker):
        tracker.update_physiological({"arousal": 0.0, "stress": 0.0}, arousal=1.0)
        # Explicit arousal=1.0 wins; stress falls back to mapping's 0.0.
        assert tracker.physio_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR + DEFAULT_ALPHA * (0.5 - DEFAULT_EFFICACY_PRIOR)
        )

    def test_noop_returns_current_without_update(self, tracker):
        before = tracker.physio_ewma
        assert tracker.update_physiological() == before
        assert tracker.physio_count == 0

    def test_invalid_values_raise(self, tracker):
        with pytest.raises(ValueError):
            tracker.update_physiological(arousal=1.5)
        with pytest.raises(ValueError):
            tracker.update_physiological(stress="calm")
        with pytest.raises(ValueError):
            tracker.update_physiological(object())

    def test_mapping_missing_keys_use_baselines(self, tracker):
        tracker.update_physiological({"stress": 1.0})
        # arousal baseline 0.5, stress 1.0 → contribution 0.25.
        expected = 0.25
        assert tracker.physio_ewma == pytest.approx(
            DEFAULT_EFFICACY_PRIOR + DEFAULT_ALPHA * (expected - DEFAULT_EFFICACY_PRIOR)
        )

    def test_physio_moves_global_score(self, tracker):
        tracker.update_mastery(True, "terminal")
        before = tracker.get_mastery_score()
        tracker.update_physiological(arousal=1.0, stress=1.0)
        assert tracker.get_mastery_score() < before


# ======================================================================
# BANDURA POTENCY ORDERING + WEIGHTS
# ======================================================================


class TestBanduraOrdering:
    def test_mastery_most_potent(self):
        mastery = SelfEfficacyTracker()
        vicarious = SelfEfficacyTracker()
        verbal = SelfEfficacyTracker()
        mastery.update_mastery(True, "d")
        vicarious.update_vicarious(True, "d")
        verbal.update_verbal_persuasion(True, "d")
        deltas = {
            "mastery": mastery.get_mastery("d") - DEFAULT_EFFICACY_PRIOR,
            "vicarious": vicarious.get_mastery("d") - DEFAULT_EFFICACY_PRIOR,
            "verbal": verbal.get_mastery("d") - DEFAULT_EFFICACY_PRIOR,
        }
        assert deltas["mastery"] > deltas["vicarious"] > deltas["verbal"] > 0.0

    def test_all_four_sources_move_score(self):
        tracker = SelfEfficacyTracker()
        tracker.update_mastery(True, "d")
        after_mastery = tracker.get_mastery_score()
        tracker.update_vicarious(True, "d")
        after_vicarious = tracker.get_mastery_score()
        tracker.update_verbal_persuasion(True, "d")
        after_verbal = tracker.get_mastery_score()
        tracker.update_physiological(arousal=0.0, stress=0.0)
        after_physio = tracker.get_mastery_score()
        assert after_mastery < after_vicarious < after_verbal < after_physio

    def test_custom_weights_applied(self):
        custom = SelfEfficacyTracker(
            source_weights={"mastery": 0.85, "vicarious": 0.05, "verbal": 0.05}
        )
        default = SelfEfficacyTracker()
        assert custom.source_weights["mastery"] == 0.85
        custom.update_mastery(True, "d")
        default.update_mastery(True, "d")
        # A heavier mastery weight moves the belief further on one success.
        assert custom.get_mastery("d") > default.get_mastery("d")


# ======================================================================
# MASTERY SCORE + STRESS LEVEL
# ======================================================================


class TestMasteryScoreAndStressLevel:
    def test_score_is_mean_across_domains(self, tracker):
        tracker.update_mastery(True, "good")
        tracker.update_mastery(False, "bad")
        good = tracker.get_mastery("good")
        bad = tracker.get_mastery("bad")
        assert tracker.get_mastery_score() == pytest.approx((good + bad) / 2.0)

    def test_get_mastery_none_equals_score(self, tracker):
        tracker.update_mastery(True, "terminal")
        assert tracker.get_mastery() == tracker.get_mastery_score()

    def test_stress_zero_at_or_above_threshold(self):
        tracker = SelfEfficacyTracker(prior=DEFAULT_MASTERY_THRESHOLD)
        assert tracker.get_stress_level() == 0.0

    def test_stress_linear_ramp(self):
        tracker = SelfEfficacyTracker(prior=0.15)
        # score 0.15, threshold 0.3 → (0.3 - 0.15) / 0.3 = 0.5.
        assert tracker.get_stress_level() == pytest.approx(0.5)

    def test_stress_one_at_zero_score(self):
        tracker = SelfEfficacyTracker(prior=0.0)
        assert tracker.get_stress_level() == pytest.approx(1.0)

    def test_stress_custom_threshold(self, tracker):
        # Fresh tracker score = prior 0.5; threshold 0.6 → ramp 0.5/0.6.
        assert tracker.get_stress_level(0.6) == pytest.approx((0.6 - 0.5) / 0.6)

    def test_stress_invalid_threshold_raises(self, tracker):
        for bad in (0, -0.3, "low"):
            with pytest.raises(ValueError):
                tracker.get_stress_level(bad)

    def test_domain_breakdown(self, tracker):
        tracker.update_mastery(True, "terminal")
        breakdown = tracker.get_domain_breakdown()
        assert "terminal" in breakdown
        entry = breakdown["terminal"]
        assert 0.0 <= entry["belief"] <= 1.0
        assert entry["mastery_count"] == 1


# ======================================================================
# REALITY TEST FACTOR 7 INTEGRATION (4.12.5 — real tracker)
# ======================================================================


class FakeSoul:
    def get_signature(self):
        return [0.5] * 11


class FakeStress:
    def get_stress_breakdown(self, state):
        return {
            "channels": {
                "A_W": {"level": 0.1},
                "A_O": {"level": 0.1},
                "A_A": {"level": 0.1},
            }
        }


class FakeRealityTesting:
    def get_tool_reliability(self, tool_name):
        return 0.9


class FakeSocialModel:
    def classify_intent(self, action_plan):
        return "inform"

    def get_intent_reliability(self, intent):
        return 0.9


def action_plan(tool_name: str = "terminal"):
    return SimpleNamespace(tool_name=tool_name, params={}, coupling_type="tactical_A_W")


def neutral_state():
    return SimpleNamespace(valence=0.0, arousal=0.5, clarity=0.5)


class TestRealityTestIntegration:
    def test_factor7_fails_low_mastery(self, tmp_path):
        tracker = negative_tracker(tmp_path, "terminal")
        rt = RealityTest(self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(action_plan("terminal"), neutral_state())
        assert result.passed is False
        assert result.score == pytest.approx(tracker.get_mastery("terminal"))
        assert result.score < DEFAULT_MASTERY_THRESHOLD

    def test_factor7_passes_high_mastery(self, tmp_path):
        tracker = positive_tracker(tmp_path, "terminal")
        rt = RealityTest(self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(action_plan("terminal"), neutral_state())
        assert result.passed is True
        assert result.score >= DEFAULT_MASTERY_THRESHOLD

    def test_factor7_untracked_tool_neutral_prior(self, tmp_path):
        tracker = negative_tracker(tmp_path, "terminal")
        rt = RealityTest(self_efficacy_tracker=tracker)
        result = rt._check_self_efficacy(action_plan("brand_new_tool"), neutral_state())
        # Untracked domains hold the neutral prior → not blocked.
        assert result.passed is True
        assert result.score == pytest.approx(DEFAULT_EFFICACY_PRIOR)

    def test_full_gate_blocks_on_self_efficacy(self, tmp_path, config):
        tracker = negative_tracker(tmp_path, "terminal")
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        result = rt.test(
            action_plan("terminal"),
            neutral_state(),
            reality_testing=FakeRealityTesting(),
            social_model=FakeSocialModel(),
            soul_manager=FakeSoul(),
            stress_detector=FakeStress(),
        )
        assert result.viable is False
        assert result.blocking_factor == "self_efficacy"
        assert result.factors["self_efficacy"].passed is False
        # The other six factors pass → confidence 6/7.
        assert result.confidence == pytest.approx(6 / 7)

    def test_full_gate_viable_with_high_mastery(self, tmp_path, config):
        tracker = positive_tracker(tmp_path, "terminal")
        rt = RealityTest(config=config, self_efficacy_tracker=tracker)
        result = rt.test(
            action_plan("terminal"),
            neutral_state(),
            reality_testing=FakeRealityTesting(),
            social_model=FakeSocialModel(),
            soul_manager=FakeSoul(),
            stress_detector=FakeStress(),
        )
        assert result.viable is True
        assert result.blocking_factor is None
        assert result.confidence == pytest.approx(1.0)


# ======================================================================
# STRESS DETECTOR A_A INTEGRATION (4.12.5)
# ======================================================================


class RaisingTracker:
    def get_stress_level(self, threshold):
        raise RuntimeError("tracker offline")

    def get_mastery_score(self):
        raise RuntimeError("tracker offline")


class TestStressIntegration:
    def test_low_mastery_raises_aa(self, tmp_path):
        tracker = negative_tracker(tmp_path)
        sd = CouplingStressDetector(
            self_efficacy_tracker=tracker, events_path=tmp_path / "events.jsonl"
        )
        aa = sd.compute_channel_levels()["A_A"]
        assert aa == pytest.approx(tracker.get_stress_level(0.3))
        assert aa > 0.05  # above the A_A emission threshold

    def test_high_mastery_zero_aa(self, tmp_path):
        tracker = positive_tracker(tmp_path)
        sd = CouplingStressDetector(
            self_efficacy_tracker=tracker, events_path=tmp_path / "events.jsonl"
        )
        assert sd.compute_channel_levels()["A_A"] == 0.0

    def test_aa_event_context_attribution(self, tmp_path):
        tracker = negative_tracker(tmp_path)
        sd = CouplingStressDetector(
            self_efficacy_tracker=tracker, events_path=tmp_path / "events.jsonl"
        )
        report = sd.evaluate(persist=False)
        aa_events = [event for event in report["events"] if event["channel"] == "A_A"]
        assert aa_events, "low self-efficacy must emit an A_A stress event"
        assert aa_events[0]["context"]["self_efficacy_score"] == pytest.approx(
            tracker.get_mastery_score()
        )

    def test_raising_tracker_failsoft(self, tmp_path):
        sd = CouplingStressDetector(
            self_efficacy_tracker=RaisingTracker(),
            events_path=tmp_path / "events.jsonl",
        )
        assert sd.compute_channel_levels()["A_A"] == 0.0
        # Context augmentation must not raise either.
        report = sd.evaluate(persist=False)
        assert report["levels"]["A_A"] == 0.0

    def test_custom_mastery_threshold(self, tmp_path):
        tracker = SelfEfficacyTracker(prior=0.5)  # score 0.5
        sd = CouplingStressDetector(
            self_efficacy_tracker=tracker, events_path=tmp_path / "events.jsonl"
        )
        sd.self_efficacy_mastery_threshold = 0.6
        # 0.5 < 0.6 → ramp (0.6 - 0.5) / 0.6.
        assert sd.compute_channel_levels()["A_A"] == pytest.approx((0.6 - 0.5) / 0.6)

    def test_stub_config_mastery_threshold_loaded(self, tmp_path):
        stub = StubStressConfig(
            {"self_efficacy": {"mastery_threshold": 0.6}, "voice_profiles": {}}
        )
        sd = CouplingStressDetector(config=stub, events_path=tmp_path / "events.jsonl")
        assert sd.self_efficacy_mastery_threshold == 0.6

    def test_invalid_stub_threshold_ignored(self, tmp_path):
        stub = StubStressConfig({"self_efficacy": {"mastery_threshold": 5.0}})
        sd = CouplingStressDetector(config=stub, events_path=tmp_path / "events.jsonl")
        assert sd.self_efficacy_mastery_threshold == DEFAULT_MASTERY_THRESHOLD

    def test_real_config_matches_default(self, config, tmp_path):
        sd = CouplingStressDetector(config=config, events_path=tmp_path / "events.jsonl")
        # stress_detector.yaml self_efficacy.mastery_threshold == default.
        assert sd.self_efficacy_mastery_threshold == DEFAULT_MASTERY_THRESHOLD

    def test_has_upstream_with_tracker_only(self, tmp_path):
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        sd = CouplingStressDetector(
            self_efficacy_tracker=tracker, events_path=tmp_path / "events.jsonl"
        )
        assert sd.has_upstream is True


# ======================================================================
# PERSISTENCE (G1 §7)
# ======================================================================


class TestSelfEfficacyPersistence:
    def test_save_load_roundtrip(self, tmp_path):
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        tracker.update_mastery(False, "terminal")
        tracker.update_vicarious(True, "terminal", credibility=0.8)
        tracker.update_verbal_persuasion(True, "terminal")
        tracker.update_physiological(arousal=0.7, stress=0.2)
        info = tracker.save_state()
        assert info["domains_tracked"] == 1
        assert Path(info["path"]).exists()

        restored = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        assert restored.load_state() is True
        assert restored.load_error is None
        assert "terminal" in restored.domains
        assert restored.get_mastery("terminal") == pytest.approx(
            tracker.get_mastery("terminal")
        )
        assert restored.physio_ewma == pytest.approx(tracker.physio_ewma)
        assert restored.physio_count == tracker.physio_count

    def test_to_dict_from_dict_roundtrip(self, tracker):
        tracker.update_mastery(True, "terminal")
        tracker.update_physiological(arousal=0.6)
        data = tracker.to_dict()
        restored = SelfEfficacyTracker.from_dict(data)
        assert restored.get_mastery("terminal") == pytest.approx(
            tracker.get_mastery("terminal")
        )
        assert restored.physio_ewma == pytest.approx(tracker.physio_ewma)
        assert restored.alpha == tracker.alpha

    def test_from_dict_invalid_raises(self):
        with pytest.raises(ValueError):
            SelfEfficacyTracker.from_dict({"mastery_scores": "nope"})
        with pytest.raises(ValueError):
            SelfEfficacyTracker.from_dict(
                {"mastery_scores": {"terminal": {"domain": "", "mastery_ewma": 0.5}}}
            )
        with pytest.raises(ValueError):
            SelfEfficacyTracker.from_dict(
                {"mastery_scores": {"terminal": "not-a-mapping"}}
            )
        with pytest.raises(ValueError):
            SelfEfficacyTracker.from_dict({"source_weights": {"mastery": 2.0}})

    def test_from_dict_ignores_invalid_optional_fields(self):
        restored = SelfEfficacyTracker.from_dict(
            {"alpha": -1, "prior": 99, "physiological": {"ewma": "x", "count": -3}}
        )
        assert restored.alpha == DEFAULT_ALPHA
        assert restored.prior == DEFAULT_EFFICACY_PRIOR
        assert restored.physio_ewma == DEFAULT_EFFICACY_PRIOR

    def test_snapshot_sections_coexist(self, tmp_path):
        # G1 §7: one shared snapshot file; sections must not clobber.
        layer = RealityTestingLayer(state_dir=tmp_path, session_id="test")
        layer.save_state()
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        tracker.update_mastery(True, "terminal")
        tracker.save_state()
        data = json.loads((tmp_path / "snapshot_test.json").read_text())
        assert "reality_testing" in data
        assert "self_efficacy" in data
        assert "terminal" in data["self_efficacy"]["mastery_scores"]

    def test_mastery_scores_section_schema(self, tracker):
        # G1 §7 schema: "self_efficacy": { "mastery_scores": {...} }.
        tracker.update_mastery(True, "terminal")
        info = tracker.save_state()
        data = json.loads(Path(info["path"]).read_text())
        section = data["self_efficacy"]
        assert isinstance(section["mastery_scores"], dict)
        assert section["mastery_scores"]["terminal"]["domain"] == "terminal"

    def test_load_missing_returns_false(self, tmp_path):
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        assert tracker.load_state() is False
        assert "no snapshot" in tracker.load_error

    def test_load_corrupt_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text("{oops", encoding="utf-8")
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        assert tracker.load_state() is False
        assert "unreadable" in tracker.load_error

    def test_load_invalid_section_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text(
            json.dumps({"self_efficacy": {"mastery_scores": {"x": {"domain": ""}}}}),
            encoding="utf-8",
        )
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        assert tracker.load_state() is False
        assert "invalid" in tracker.load_error

    def test_load_physio_invalid_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text(
            json.dumps(
                {
                    "self_efficacy": {
                        "mastery_scores": {},
                        "physiological": {"ewma": 5.0},
                    }
                }
            ),
            encoding="utf-8",
        )
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        assert tracker.load_state() is False

    def test_save_recovers_from_corrupt_foreign_snapshot(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text("{broken", encoding="utf-8")
        tracker = SelfEfficacyTracker(state_dir=tmp_path, session_id="test")
        tracker.update_mastery(True, "terminal")
        info = tracker.save_state()  # must not raise
        data = json.loads(Path(info["path"]).read_text())
        assert "self_efficacy" in data

    def test_hindsight_payload_prepared(self, tracker):
        tracker.update_mastery(True, "terminal")
        info = tracker.save_state()
        hindsight = info["hindsight"]
        assert hindsight is not None
        assert "Self-Efficacy Snapshot" in hindsight["content"]
        assert "self_efficacy" in hindsight["tags"]
        assert tracker._hindsight_context == "self_efficacy"


# ======================================================================
# STATEVECTOR CONTRACT (G1 §4)
# ======================================================================


class TestSelfEfficacyStateVector:
    def test_sync_writes_scores(self, tracker):
        tracker.update_mastery(True, "terminal")
        sv = StateVector()
        scores = tracker.sync_to_state_vector(sv)
        assert sv.self_efficacy_scores is scores
        assert "global" in scores
        assert "terminal" in scores["mastery_scores"]
        assert "physiological" in scores
        assert "updated_at" in scores

    def test_state_vector_roundtrip(self, tracker):
        tracker.update_mastery(False, "terminal")
        sv = StateVector()
        tracker.sync_to_state_vector(sv)
        restored = StateVector.from_dict(sv.to_dict())
        assert restored.self_efficacy_scores == sv.self_efficacy_scores

    def test_sync_without_updates(self, tracker):
        sv = StateVector()
        scores = tracker.sync_to_state_vector(sv)
        assert scores["global"] == pytest.approx(DEFAULT_EFFICACY_PRIOR)
        assert scores["mastery_scores"] == {}


# ======================================================================
# CONFIG HOOK (Phase 4.1 — fail-soft)
# ======================================================================


class TestSelfEfficacyConfig:
    def test_real_thresholds_section_no_warnings(self, config):
        tracker = SelfEfficacyTracker(config=config)
        assert tracker.config_warnings == []
        assert tracker.alpha == DEFAULT_ALPHA
        assert tracker.prior == DEFAULT_EFFICACY_PRIOR
        assert tracker.source_weights == DEFAULT_SOURCE_WEIGHTS

    def test_stub_config_overrides_applied(self):
        stub = StubConfig(
            {
                "self_efficacy": {
                    "alpha": 0.3,
                    "prior": 0.6,
                    "source_weights": {"mastery": 0.7, "vicarious": 0.3},
                }
            }
        )
        tracker = SelfEfficacyTracker(config=stub)
        assert tracker.alpha == 0.3
        assert tracker.prior == 0.6
        assert tracker.source_weights["mastery"] == 0.7
        assert tracker.config_warnings == []

    def test_invalid_section_failsoft(self):
        stub = StubConfig(
            {
                "self_efficacy": {
                    "alpha": -1.0,
                    "prior": "high",
                    "source_weights": {"mastery": 2.0},
                }
            }
        )
        tracker = SelfEfficacyTracker(config=stub)
        assert tracker.alpha == DEFAULT_ALPHA
        assert tracker.prior == DEFAULT_EFFICACY_PRIOR
        assert tracker.source_weights == DEFAULT_SOURCE_WEIGHTS
        assert len(tracker.config_warnings) >= 3

    def test_section_not_mapping_failsoft(self):
        stub = StubConfig({"self_efficacy": 42})
        tracker = SelfEfficacyTracker(config=stub)
        assert tracker.config_warnings and "invalid" in tracker.config_warnings[0]

    def test_thresholds_load_failure_failsoft(self):
        tracker = SelfEfficacyTracker(config=RaisingConfig())
        assert any("thresholds load failed" in w for w in tracker.config_warnings)
