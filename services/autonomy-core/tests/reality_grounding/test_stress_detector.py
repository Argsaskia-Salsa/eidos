"""Phase 4.6 — CouplingStressDetector 3-channel tests (G2/G3 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.6 (~125 test target) in a single
file per repo convention (siblings 4.2/4.3/4.4/4.5 use one file per module):

* StressEvent schema (G1 §5) + JSONL event store + rotation
* A_W channel — RealityTestingLayer tool reliability integration (4.6.3)
* A_O channel — SocialModel intent reliability integration (4.6.4)
* A_A channel — SOULManager signature drift integration (4.6.5)
* Priority resolution A_A > A_W > A_O (4.6.7)
* Cooldown / anti-flapping per channel (4.6.8)
* ARC-AGI-3 action efficiency metric (4.6.6)
* Voice attribution + voice profile updates from config (4.6.9, G1 §5)
* Evolution-modulation threshold scaling (4.4 handoff)
* StateVector ``stress_3channel`` contract (G1 §4)
* Backward compatibility with the legacy StressDetector API
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from eidos_shared.types import CouplingType, StressSignal, StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.social_model import SocialModel
from autonomy_core.stress import (
    CHANNEL_A_A,
    CHANNEL_A_O,
    CHANNEL_A_W,
    CHANNEL_COUPLING_TYPE,
    CHANNEL_PRIORITY,
    CHANNEL_SOURCE_MODULE,
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_STRESS_THRESHOLDS,
    STRESS_CHANNELS,
    ArcAgi3Metric,
    CouplingStressDetector,
    StressDetector,
    StressEvent,
    VoiceProfile,
    default_events_path,
    parse_voice_profiles,
    read_stress_events_file,
)

try:
    from identity.soul_manager import SOULManager
except Exception:  # pragma: no cover
    SOULManager = None

CONFIG_DIR = Path(__file__).parents[2] / "config"

VOICES = ("tatsuya", "miyuki", "erika", "mikihiko", "pixie")


# ============================================================================
# HELPERS / FIXTURES
# ============================================================================


class FakeClock:
    """Deterministic clock for cooldown tests."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


class FakeReliabilityLayer:
    """Controllable stand-in for RealityTestingLayer reports."""

    def __init__(self, tools: dict | None = None, mean_error=None, least_reliable=None):
        self._tools = tools or {}
        self._mean_error = mean_error
        self._least_reliable = least_reliable or []

    def get_coupling_quality_report(self):
        return {
            "tools": self._tools,
            "mean_aw_error": self._mean_error,
            "least_reliable": self._least_reliable,
        }


class FakeSocialModel:
    """Controllable stand-in for SocialModel reports."""

    def __init__(self, intents: dict | None = None, mean_error=None, least_reliable=None):
        self._intents = intents or {}
        self._mean_error = mean_error
        self._least_reliable = least_reliable or []

    def get_social_coupling_report(self):
        return {
            "intents": self._intents,
            "mean_ao_error": self._mean_error,
            "least_reliable": self._least_reliable,
        }


class FakeSoulManager:
    """Controllable stand-in for SOULManager drift/modulation."""

    def __init__(self, drift=None, modulation=None, drift_event=None, raise_on=None):
        self._drift = drift if drift is not None else {"cosine_distance": 0.0}
        self._modulation = modulation
        self._drift_event = drift_event
        self._raise_on = raise_on

    def measure_signature_drift(self):
        if self._raise_on == "drift":
            raise RuntimeError("drift failure")
        return self._drift

    def get_evolution_modulation(self):
        if self._raise_on == "modulation":
            raise RuntimeError("modulation failure")
        if self._modulation is None:
            return {"stress_threshold_mod": {"A_W": 1.0, "A_O": 1.0, "A_A": 1.0}}
        return self._modulation

    def drift_stress_event(self):
        if self._drift_event is not None:
            return self._drift_event
        return {"voice_id": "pixie", "channel": "A_A", "context": {"magnitude_change": 0.1}}


def make_state(valence: float = 0.2, couplings: dict | None = None) -> SystemState:
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=valence,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source="A_W",
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={},
        active_couplings=couplings
        if couplings is not None
        else {
            "tactical_A_W": 0.5,
            "strategic_A_W": 0.5,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.5,
            "intrinsic_A_A": 0.5,
            "tactical_A_A": 0.5,
        },
    )


def low_tool_layer(reliability: float = 0.2) -> FakeReliabilityLayer:
    return FakeReliabilityLayer(
        tools={"terminal": {"total_count": 10, "reliability": reliability}},
        least_reliable=[{"tool": "terminal", "reliability": reliability}],
    )


def low_social_model(reliability: float = 0.2) -> FakeSocialModel:
    return FakeSocialModel(
        intents={"coordinate": {"total_count": 10, "reliability": reliability}},
        least_reliable=[{"intent": "coordinate", "reliability": reliability}],
    )


def make_detector(tmp_path: Path, **kwargs) -> CouplingStressDetector:
    """Detector wired to an isolated event store (never ~/.config in tests).

    Cooldown is NOT defaulted here: tests that need zero-cooldown pass
    ``cooldown_seconds=0.0`` explicitly so config-loaded values stay intact.
    """
    kwargs.setdefault("events_path", tmp_path / "stress_events.jsonl")
    return CouplingStressDetector(**kwargs)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def detector(tmp_path: Path, clock: FakeClock) -> CouplingStressDetector:
    return make_detector(tmp_path, clock=clock)


# ============================================================================
# 1. StressEvent schema (G1 §5)
# ============================================================================


class TestStressEventSchema:
    def test_required_fields(self):
        event = StressEvent(
            voice_id="pixie",
            channel="A_W",
            level=0.5,
            timestamp=1234.5,
            source_module="reality_testing",
        )
        assert event.voice_id == "pixie"
        assert event.channel == "A_W"
        assert event.level == 0.5
        assert event.timestamp == 1234.5
        assert event.source_module == "reality_testing"

    def test_frozen(self):
        event = StressEvent(voice_id="pixie", channel="A_O", level=0.1, timestamp=1.0)
        with pytest.raises(Exception):
            event.level = 0.9  # type: ignore[misc]

    def test_context_defaults_empty(self):
        event = StressEvent(voice_id="pixie", channel="A_A", level=0.0, timestamp=0.0)
        assert event.context == {}
        assert event.source_module == "unknown"

    def test_to_dict_keys(self):
        event = StressEvent(
            voice_id="erika", channel="A_O", level=0.4, timestamp=99.0,
            context={"intent_type": "request"}, source_module="social_model",
        )
        data = event.to_dict()
        assert set(data) == {
            "voice_id", "channel", "level", "timestamp", "context", "source_module"
        }

    def test_to_dict_copies_context(self):
        context = {"tool_name": "terminal"}
        event = StressEvent(
            voice_id="pixie", channel="A_W", level=0.5, timestamp=1.0, context=context
        )
        data = event.to_dict()
        data["context"]["injected"] = True
        assert "injected" not in event.context

    def test_json_serializable(self):
        event = StressEvent(voice_id="pixie", channel="A_A", level=0.05, timestamp=1.0)
        line = json.dumps(event.to_dict())
        assert json.loads(line)["channel"] == "A_A"

    def test_channel_values(self):
        for channel in (CHANNEL_A_W, CHANNEL_A_O, CHANNEL_A_A):
            event = StressEvent(voice_id="pixie", channel=channel, level=0.1, timestamp=0.0)
            assert event.channel in STRESS_CHANNELS

    def test_voice_ids_cover_canonical_set(self):
        for voice in VOICES:
            event = StressEvent(voice_id=voice, channel="A_W", level=0.1, timestamp=0.0)
            assert event.voice_id == voice

    def test_source_module_mapping(self):
        assert CHANNEL_SOURCE_MODULE == {
            "A_W": "reality_testing",
            "A_O": "social_model",
            "A_A": "soul_manager",
        }

    def test_coupling_type_mapping(self):
        assert CHANNEL_COUPLING_TYPE["A_W"] == CouplingType.TACTICAL_A_W
        assert CHANNEL_COUPLING_TYPE["A_O"] == CouplingType.ETHICAL_A_O
        assert CHANNEL_COUPLING_TYPE["A_A"] == CouplingType.INTRINSIC_A_A


# ============================================================================
# 2. Construction / configuration
# ============================================================================


class TestDetectorConstruction:
    def test_is_stress_detector_subclass(self):
        assert issubclass(CouplingStressDetector, StressDetector)

    def test_defaults_without_config(self, tmp_path):
        detector = make_detector(tmp_path)
        assert detector.thresholds == DEFAULT_STRESS_THRESHOLDS
        assert detector.cooldown_seconds == DEFAULT_COOLDOWN_SECONDS
        assert detector.voice_id == "pixie"
        assert detector.has_upstream is False

    def test_default_events_path_is_g1_location(self):
        assert default_events_path() == Path.home() / ".config" / "eidos" / "stress_events.jsonl"

    def test_custom_events_path(self, tmp_path):
        path = tmp_path / "custom" / "events.jsonl"
        detector = make_detector(tmp_path, events_path=path)
        assert detector.events_path == path

    def test_thresholds_override_kwargs(self, tmp_path):
        detector = make_detector(tmp_path, thresholds={"A_W": 0.9, "BOGUS": 0.1})
        assert detector.thresholds["A_W"] == 0.9
        assert "BOGUS" not in detector.thresholds

    def test_threshold_override_clamped(self, tmp_path):
        detector = make_detector(tmp_path, thresholds={"A_O": 5.0})
        assert detector.thresholds["A_O"] == 1.0

    def test_cooldown_override(self, tmp_path):
        detector = make_detector(tmp_path, cooldown_seconds=7.5)
        assert detector.cooldown_seconds == 7.5

    def test_real_config_loads_yaml(self, tmp_path):
        config = AutonomyConfig(
            thresholds_path=CONFIG_DIR / "thresholds.yaml",
            stress_detector_path=CONFIG_DIR / "stress_detector.yaml",
            teleological_path=CONFIG_DIR / "teleological.yaml",
            surfaces_path=CONFIG_DIR / "surfaces.yaml",
        )
        detector = make_detector(tmp_path, config=config)
        assert detector.thresholds == {"A_W": 0.3, "A_O": 0.4, "A_A": 0.05}
        assert detector.cooldown_seconds == 30.0
        assert detector.arc_agi3_enabled is True
        assert detector.arc_agi3_efficiency_threshold == 0.7

    def test_real_config_voice_profiles(self, tmp_path):
        config = AutonomyConfig(
            stress_detector_path=CONFIG_DIR / "stress_detector.yaml",
        )
        detector = make_detector(tmp_path, config=config)
        assert set(detector.voice_profiles) >= {"erika", "tatsuya", "miyuki", "mikihiko", "pixie"}
        assert detector.apply_voice_profile_update("erika") == {"PRER-5": 0.15}

    def test_missing_config_file_fail_soft(self, tmp_path):
        config = AutonomyConfig(stress_detector_path=tmp_path / "absent.yaml")
        detector = make_detector(tmp_path, config=config)
        # Fail-soft: defaults remain, no exception
        assert detector.thresholds == DEFAULT_STRESS_THRESHOLDS

    def test_has_upstream_each_module(self, tmp_path):
        assert make_detector(tmp_path, reality_testing=FakeReliabilityLayer()).has_upstream is True
        assert make_detector(tmp_path, social_model=FakeSocialModel()).has_upstream is True
        assert make_detector(tmp_path, soul_manager=FakeSoulManager()).has_upstream is True

    def test_legacy_channels_still_present(self, tmp_path):
        detector = make_detector(tmp_path)
        assert detector.channel_A_W.source == StressSource.A_W
        assert detector.channel_A_O.source == StressSource.A_O
        assert detector.channel_A_A.source == StressSource.A_A


# ============================================================================
# 3. A_W channel — tool reliability (4.6.3)
# ============================================================================


class TestAWChannel:
    def test_no_layer_zero(self, detector):
        assert detector.compute_channel_levels()["A_W"] == 0.0

    def test_low_reliability_raises_level(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        level = detector.compute_channel_levels()["A_W"]
        assert level == pytest.approx(0.8)

    def test_high_reliability_low_level(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.95))
        assert detector.compute_channel_levels()["A_W"] < 0.3

    def test_min_across_tools(self, tmp_path):
        layer = FakeReliabilityLayer(
            tools={
                "terminal": {"total_count": 5, "reliability": 0.6},
                "read_file": {"total_count": 5, "reliability": 0.1},
            }
        )
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] == pytest.approx(0.9)

    def test_unmeasured_tools_excluded(self, tmp_path):
        layer = FakeReliabilityLayer(
            tools={
                "terminal": {"total_count": 5, "reliability": 0.9},
                "never_used": {"total_count": 0, "reliability": 0.0},
            }
        )
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] == pytest.approx(0.1)

    def test_empty_history_zero(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=FakeReliabilityLayer(tools={}))
        assert detector.compute_channel_levels()["A_W"] == 0.0

    def test_mean_error_contributes(self, tmp_path):
        layer = FakeReliabilityLayer(
            tools={"terminal": {"total_count": 5, "reliability": 0.95}},
            mean_error=0.5,
        )
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] == pytest.approx(0.5)

    def test_level_clamped(self, tmp_path):
        layer = FakeReliabilityLayer(
            tools={"terminal": {"total_count": 1, "reliability": 0.0}},
            mean_error=2.0,
        )
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] == 1.0

    def test_layer_exception_fail_soft(self, tmp_path):
        class Broken:
            def get_coupling_quality_report(self):
                raise RuntimeError("boom")

        detector = make_detector(tmp_path, reality_testing=Broken())
        assert detector.compute_channel_levels()["A_W"] == 0.0

    def test_event_emitted_on_drop(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        assert report["active"]["A_W"] is True
        assert len(report["events"]) == 1
        assert report["events"][0]["source_module"] == "reality_testing"

    def test_event_context_has_tool(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        context = report["events"][0]["context"]
        assert context["tool_name"] == "terminal"
        assert context["tool_reliability"] == pytest.approx(0.2)

    def test_real_layer_failures_raise_level(self, tmp_path):
        layer = RealityTestingLayer(state_dir=tmp_path, session_id="test")
        for _ in range(40):
            layer.execute_and_measure("terminal", None, False)
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] >= 0.3

    def test_real_layer_successes_keep_level_low(self, tmp_path):
        layer = RealityTestingLayer(state_dir=tmp_path, session_id="test")
        for _ in range(40):
            layer.execute_and_measure("terminal", None, True)
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] < 0.3

    def test_real_layer_zero_history_zero(self, tmp_path):
        layer = RealityTestingLayer(state_dir=tmp_path, session_id="test")
        detector = make_detector(tmp_path, reality_testing=layer)
        assert detector.compute_channel_levels()["A_W"] == 0.0


# ============================================================================
# 4. A_O channel — social reliability (4.6.4)
# ============================================================================


class TestAOChannel:
    def test_no_model_zero(self, detector):
        assert detector.compute_channel_levels()["A_O"] == 0.0

    def test_low_reliability_raises_level(self, tmp_path):
        detector = make_detector(tmp_path, social_model=low_social_model(0.2))
        assert detector.compute_channel_levels()["A_O"] == pytest.approx(0.8)

    def test_high_reliability_low_level(self, tmp_path):
        detector = make_detector(tmp_path, social_model=low_social_model(0.95))
        assert detector.compute_channel_levels()["A_O"] < 0.4

    def test_min_across_intents(self, tmp_path):
        model = FakeSocialModel(
            intents={
                "coordinate": {"total_count": 5, "reliability": 0.7},
                "request": {"total_count": 5, "reliability": 0.15},
            }
        )
        detector = make_detector(tmp_path, social_model=model)
        assert detector.compute_channel_levels()["A_O"] == pytest.approx(0.85)

    def test_unmeasured_intents_excluded(self, tmp_path):
        model = FakeSocialModel(
            intents={
                "coordinate": {"total_count": 5, "reliability": 0.9},
                "delegate": {"total_count": 0, "reliability": 0.0},
            }
        )
        detector = make_detector(tmp_path, social_model=model)
        assert detector.compute_channel_levels()["A_O"] == pytest.approx(0.1)

    def test_empty_observations_zero(self, tmp_path):
        detector = make_detector(tmp_path, social_model=FakeSocialModel(intents={}))
        assert detector.compute_channel_levels()["A_O"] == 0.0

    def test_mean_error_contributes(self, tmp_path):
        model = FakeSocialModel(
            intents={"coordinate": {"total_count": 5, "reliability": 0.95}},
            mean_error=0.6,
        )
        detector = make_detector(tmp_path, social_model=model)
        assert detector.compute_channel_levels()["A_O"] == pytest.approx(0.6)

    def test_model_exception_fail_soft(self, tmp_path):
        class Broken:
            def get_social_coupling_report(self):
                raise RuntimeError("boom")

        detector = make_detector(tmp_path, social_model=Broken())
        assert detector.compute_channel_levels()["A_O"] == 0.0

    def test_event_emitted_on_prediction_error(self, tmp_path):
        detector = make_detector(tmp_path, social_model=low_social_model(0.1))
        report = detector.evaluate()
        assert report["active"]["A_O"] is True
        event = report["events"][0]
        assert event["source_module"] == "social_model"

    def test_event_context_has_intent(self, tmp_path):
        detector = make_detector(tmp_path, social_model=low_social_model(0.1))
        report = detector.evaluate()
        context = report["events"][0]["context"]
        assert context["intent_type"] == "coordinate"

    def test_real_social_model_failures_raise_level(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, session_id="test")
        for _ in range(40):
            model.observe_outcome("coordinate", False)
        detector = make_detector(tmp_path, social_model=model)
        assert detector.compute_channel_levels()["A_O"] >= 0.4

    def test_real_social_model_zero_history_zero(self, tmp_path):
        model = SocialModel(state_dir=tmp_path, session_id="test")
        detector = make_detector(tmp_path, social_model=model)
        assert detector.compute_channel_levels()["A_O"] == 0.0


# ============================================================================
# 5. A_A channel — SOUL signature drift (4.6.5)
# ============================================================================


@pytest.mark.skipif(SOULManager is None, reason="identity service not importable")
class TestAAChannelRealSOUL:
    def test_no_drift_from_baseline(self, tmp_path):
        soul = SOULManager()  # starts at uniform baseline
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.compute_channel_levels()["A_A"] == pytest.approx(0.0, abs=1e-9)

    def test_drifted_signature_raises_level(self, tmp_path):
        soul = SOULManager()
        dim = soul.signature_dim
        skewed = [0.0] * dim
        skewed[0] = 1.0
        soul.set_signature(skewed)
        detector = make_detector(tmp_path, soul_manager=soul)
        level = detector.compute_channel_levels()["A_A"]
        assert level > 0.05
        assert level <= 1.0

    def test_drift_level_equals_cosine_distance(self, tmp_path):
        soul = SOULManager()
        soul.set_signature([1.0, 0.3] + [0.0] * (soul.signature_dim - 2))
        detector = make_detector(tmp_path, soul_manager=soul)
        drift = soul.measure_signature_drift()
        assert detector.compute_channel_levels()["A_A"] == pytest.approx(
            drift["cosine_distance"]
        )

    def test_event_emitted_above_threshold(self, tmp_path):
        soul = SOULManager()
        skewed = [0.0] * soul.signature_dim
        skewed[0] = 1.0
        soul.set_signature(skewed)
        detector = make_detector(tmp_path, soul_manager=soul)
        report = detector.evaluate()
        assert report["active"]["A_A"] is True
        event = report["events"][0]
        assert event["channel"] == "A_A"
        assert event["source_module"] == "soul_manager"

    def test_event_context_from_drift_event(self, tmp_path):
        soul = SOULManager()
        skewed = [0.0] * soul.signature_dim
        skewed[0] = 1.0
        soul.set_signature(skewed)
        detector = make_detector(tmp_path, soul_manager=soul)
        report = detector.evaluate()
        context = report["events"][0]["context"]
        assert "magnitude_change" in context
        assert "current_magnitude" in context

    def test_small_perturbation_below_threshold(self, tmp_path):
        soul = SOULManager()
        base = soul.baseline_signature.tolist()
        perturbed = list(base)
        perturbed[0] += 0.02
        soul.set_signature(perturbed)
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.compute_channel_levels()["A_A"] < 0.05


class TestAAChannelFake:
    def test_no_manager_zero(self, detector):
        assert detector.compute_channel_levels()["A_A"] == 0.0

    def test_drift_passthrough(self, tmp_path):
        soul = FakeSoulManager(drift={"cosine_distance": 0.12})
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.compute_channel_levels()["A_A"] == pytest.approx(0.12)

    def test_drift_clamped(self, tmp_path):
        soul = FakeSoulManager(drift={"cosine_distance": 3.0})
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.compute_channel_levels()["A_A"] == 1.0

    def test_manager_exception_fail_soft(self, tmp_path):
        soul = FakeSoulManager(raise_on="drift")
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.compute_channel_levels()["A_A"] == 0.0

    def test_missing_method_fail_soft(self, tmp_path):
        class Bare:
            pass

        detector = make_detector(tmp_path, soul_manager=Bare())
        assert detector.compute_channel_levels()["A_A"] == 0.0

    def test_a_a_threshold_most_sensitive(self, tmp_path):
        detector = make_detector(tmp_path)
        assert detector.thresholds["A_A"] < detector.thresholds["A_W"] < detector.thresholds["A_O"]


# ============================================================================
# 6. Priority resolution (4.6.7): A_A > A_W > A_O
# ============================================================================


class TestPriorityResolution:
    def test_priority_order_constant(self):
        assert CHANNEL_PRIORITY == ("A_A", "A_W", "A_O")

    def test_all_active_identity_wins(self, detector):
        levels = {"A_W": 0.9, "A_O": 0.9, "A_A": 0.1}
        assert detector.resolve_priority(levels) == "A_A"

    def test_aw_beats_ao(self, detector):
        levels = {"A_W": 0.5, "A_O": 0.9, "A_A": 0.0}
        assert detector.resolve_priority(levels) == "A_W"

    def test_ao_only(self, detector):
        levels = {"A_W": 0.0, "A_O": 0.5, "A_A": 0.0}
        assert detector.resolve_priority(levels) == "A_O"

    def test_none_active_returns_none(self, detector):
        levels = {"A_W": 0.1, "A_O": 0.1, "A_A": 0.01}
        assert detector.resolve_priority(levels) is None

    def test_magnitude_does_not_override_priority(self, detector):
        # A_O huge, A_A barely active → A_A still dominant
        levels = {"A_W": 0.3, "A_O": 1.0, "A_A": 0.06}
        assert detector.resolve_priority(levels) == "A_A"
        assert detector.dominant_channel(levels) == "A_A"

    def test_dominant_fallback_max_level(self, detector):
        levels = {"A_W": 0.29, "A_O": 0.1, "A_A": 0.0}
        assert detector.resolve_priority(levels) is None
        assert detector.dominant_channel(levels) == "A_W"

    def test_dominant_fallback_ties_use_priority(self, detector):
        levels = {"A_W": 0.2, "A_O": 0.2, "A_A": 0.0}
        assert detector.dominant_channel(levels) == "A_W"

    def test_missing_keys_treated_as_zero(self, detector):
        assert detector.resolve_priority({}) is None
        assert detector.dominant_channel({}) in STRESS_CHANNELS

    def test_explicit_thresholds_override(self, detector):
        levels = {"A_W": 0.5, "A_O": 0.0, "A_A": 0.0}
        thresholds = {"A_W": 0.9, "A_O": 0.9, "A_A": 0.9}
        assert detector.resolve_priority(levels, thresholds) is None

    def test_signal_source_follows_priority(self, tmp_path):
        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            social_model=low_social_model(0.2),
            soul_manager=FakeSoulManager(drift={"cosine_distance": 0.5}),
        )
        signal = detector.detect(make_state())
        assert signal.source == StressSource.A_A
        assert signal.coupling_type == CouplingType.INTRINSIC_A_A

    def test_signal_without_a_a_follows_aw(self, tmp_path):
        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            social_model=low_social_model(0.2),
        )
        signal = detector.detect(make_state())
        assert signal.source == StressSource.A_W

    def test_evaluate_dominant_report(self, tmp_path):
        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            social_model=low_social_model(0.2),
        )
        report = detector.evaluate()
        assert report["dominant_channel"] == "A_W"
        assert report["signal"].source == StressSource.A_W


# ============================================================================
# 7. Cooldown / anti-flapping (4.6.8)
# ============================================================================


class TestCooldown:
    def test_first_event_emitted(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=30.0,
                                 reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        assert len(report["events"]) == 1

    def test_second_within_cooldown_suppressed(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=30.0,
                                 reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        clock.advance(10.0)
        report = detector.evaluate()
        assert report["events"] == []
        assert report["suppressed"]["A_W"] == 1

    def test_emits_after_cooldown_elapses(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=30.0,
                                 reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        clock.advance(30.0)
        report = detector.evaluate()
        assert len(report["events"]) == 1
        assert report["suppressed"]["A_W"] == 0

    def test_boundary_just_below_cooldown(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=30.0,
                                 reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        clock.advance(29.9)
        assert detector.evaluate()["events"] == []

    def test_zero_cooldown_emits_every_time(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=0.0,
                                 reality_testing=low_tool_layer(0.2))
        for _ in range(5):
            clock.advance(0.001)
            assert len(detector.evaluate()["events"]) == 1

    def test_channels_independent(self, tmp_path, clock):
        detector = make_detector(
            tmp_path, clock=clock, cooldown_seconds=30.0,
            reality_testing=low_tool_layer(0.2),
            social_model=low_social_model(0.2),
        )
        report = detector.evaluate()
        emitted_channels = {event["channel"] for event in report["events"]}
        assert emitted_channels == {"A_W", "A_O"}
        # A_W suppressed on the next pass, A_O also suppressed (both emitted)
        clock.advance(5.0)
        report2 = detector.evaluate()
        assert report2["suppressed"]["A_W"] == 1
        assert report2["suppressed"]["A_O"] == 1

    def test_identity_not_blocked_by_tool_cooldown(self, tmp_path, clock):
        detector = make_detector(
            tmp_path, clock=clock, cooldown_seconds=30.0,
            reality_testing=low_tool_layer(0.2),
        )
        detector.evaluate()  # A_W emits
        soul = FakeSoulManager(drift={"cosine_distance": 0.5})
        detector.soul_manager = soul
        clock.advance(1.0)
        report = detector.evaluate()
        assert [event["channel"] for event in report["events"]] == ["A_A"]

    def test_suppressed_counts_persist_across_evaluations(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=30.0,
                                 reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        for _ in range(3):
            clock.advance(1.0)
            detector.evaluate()
        assert detector.get_suppressed_counts()["A_W"] == 3

    def test_event_timestamp_from_clock(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=0.0,
                                 reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        assert report["events"][0]["timestamp"] == clock.now

    def test_in_memory_ring_trims(self, tmp_path, clock):
        detector = make_detector(tmp_path, clock=clock, cooldown_seconds=0.0,
                                 max_events=3, reality_testing=low_tool_layer(0.2))
        for _ in range(5):
            detector.evaluate()
        assert len(detector.get_stress_events()) == 3


# ============================================================================
# 8. ARC-AGI-3 action efficiency metric (4.6.6)
# ============================================================================


class TestArcAgi3Metric:
    def test_actions_per_unit_improvement(self):
        metric = ArcAgi3Metric()
        metric.record_action(4)
        metric.record_valence(0.2)
        metric.record_valence(0.5)
        report = metric.compute()
        assert report["valence_improvement"] == pytest.approx(0.3)
        assert report["actions_per_unit_valence_improvement"] == pytest.approx(4 / 0.3)

    def test_no_valence_no_improvement(self):
        metric = ArcAgi3Metric()
        metric.record_action(2)
        report = metric.compute()
        assert report["valence_improvement"] is None
        assert report["actions_per_unit_valence_improvement"] is None
        assert report["efficiency_ratio"] is None

    def test_no_actions_no_ratio(self):
        metric = ArcAgi3Metric()
        metric.record_valence(0.1)
        metric.record_valence(0.4)
        report = metric.compute()
        assert report["valence_improvement"] == pytest.approx(0.3)
        assert report["efficiency_ratio"] is None
        assert report["actions_per_unit_valence_improvement"] is None

    def test_zero_improvement_none_per_unit(self):
        metric = ArcAgi3Metric()
        metric.record_action(3)
        metric.record_valence(0.5)
        metric.record_valence(0.5)
        report = metric.compute()
        assert report["valence_improvement"] == 0.0
        assert report["actions_per_unit_valence_improvement"] is None
        assert report["efficiency_ratio"] == 0.0
        assert report["efficient"] is False

    def test_negative_improvement_clamped_zero(self):
        metric = ArcAgi3Metric()
        metric.record_action(1)
        metric.record_valence(0.8)
        metric.record_valence(0.3)
        assert metric.compute()["valence_improvement"] == 0.0

    def test_efficient_flag_above_threshold(self):
        metric = ArcAgi3Metric(efficiency_threshold=0.7)
        metric.record_action(1)
        metric.record_valence(0.0)
        metric.record_valence(1.0)
        report = metric.compute()
        assert report["efficiency_ratio"] == pytest.approx(1.0)
        assert report["efficient"] is True

    def test_efficient_flag_boundary_equality(self):
        metric = ArcAgi3Metric(efficiency_threshold=0.5)
        metric.record_action(2)
        metric.record_valence(0.0)
        metric.record_valence(1.0)
        assert metric.compute()["efficient"] is True  # ratio == threshold

    def test_inefficient_flag_below_threshold(self):
        metric = ArcAgi3Metric(efficiency_threshold=0.7)
        metric.record_action(10)
        metric.record_valence(0.0)
        metric.record_valence(0.1)
        assert metric.compute()["efficient"] is False

    def test_reset_clears_window(self):
        metric = ArcAgi3Metric()
        metric.record_action(5)
        metric.record_valence(0.1)
        metric.record_valence(0.9)
        metric.reset()
        report = metric.compute()
        assert report["actions"] == 0
        assert report["valence_improvement"] is None

    def test_record_action_cumulative(self):
        metric = ArcAgi3Metric()
        metric.record_action(2)
        metric.record_action(3)
        assert metric.compute()["actions"] == 5

    def test_record_action_rejects_negative(self):
        metric = ArcAgi3Metric()
        with pytest.raises(ValueError):
            metric.record_action(-1)

    def test_record_action_rejects_float(self):
        metric = ArcAgi3Metric()
        with pytest.raises(ValueError):
            metric.record_action(1.5)

    def test_record_action_rejects_bool(self):
        metric = ArcAgi3Metric()
        with pytest.raises(ValueError):
            metric.record_action(True)

    def test_enabled_flag_passthrough(self):
        metric = ArcAgi3Metric(enabled=False)
        assert metric.compute()["enabled"] is False

    def test_detector_delegation(self, detector):
        detector.record_action(2)
        detector.record_valence(0.3)
        detector.record_valence(0.6)
        report = detector.get_arc_agi3_report()
        assert report["actions"] == 2
        assert report["actions_per_unit_valence_improvement"] == pytest.approx(2 / 0.3)

    def test_report_included_in_evaluate(self, tmp_path):
        detector = make_detector(tmp_path)
        detector.record_action(1)
        report = detector.evaluate()
        assert "arc_agi3" in report
        assert report["arc_agi3"]["actions"] == 1

    def test_default_threshold_from_config(self, tmp_path):
        config = AutonomyConfig(stress_detector_path=CONFIG_DIR / "stress_detector.yaml")
        detector = make_detector(tmp_path, config=config)
        assert detector.arc_metric.efficiency_threshold == 0.7


# ============================================================================
# 9. Voice attribution (G1 §5)
# ============================================================================


class TestVoiceAttribution:
    def test_default_voice(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        assert report["events"][0]["voice_id"] == "pixie"

    def test_explicit_voice_override(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate(voice_id="erika")
        assert report["events"][0]["voice_id"] == "erika"

    def test_context_voice_id(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate(context={"voice_id": "miyuki"})
        assert report["events"][0]["voice_id"] == "miyuki"

    def test_explicit_beats_context(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate(voice_id="tatsuya", context={"voice_id": "miyuki"})
        assert report["events"][0]["voice_id"] == "tatsuya"

    def test_context_merged_into_event(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate(context={"coupling_id": "c-42"})
        context = report["events"][0]["context"]
        assert context["coupling_id"] == "c-42"
        assert context["tool_name"] == "terminal"

    def test_events_written_with_voice_id(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        detector.evaluate(voice_id="erika")
        stored = read_stress_events_file(detector.events_path)
        assert stored[0]["voice_id"] == "erika"

    def test_filter_by_voice(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0)
        detector.evaluate(voice_id="erika")
        detector.evaluate(voice_id="pixie")
        assert len(detector.get_stress_events(voice_id="erika")) == 1
        assert len(detector.get_stress_events(voice_id="pixie")) == 1

    def test_filter_by_channel(self, tmp_path):
        detector = make_detector(
            tmp_path, reality_testing=low_tool_layer(0.2), social_model=low_social_model(0.2)
        )
        detector.evaluate()
        assert len(detector.get_stress_events(channel="A_W")) == 1
        assert len(detector.get_stress_events(channel="A_A")) == 0

    def test_limit_keeps_most_recent(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0)
        for i in range(3):
            detector.evaluate(voice_id=f"voice{i}")
        events = detector.get_stress_events(limit=1)
        assert len(events) == 1
        assert events[0]["voice_id"] == "voice2"

    def test_voice_distribution_g1_validation(self, tmp_path):
        # G1 §5 validation: emit 100 events → correct voice_id distribution
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0, max_events=200)
        voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
        for i in range(100):
            detector.evaluate(voice_id=voices[i % len(voices)])
        events = detector.get_stress_events()
        assert len(events) == 100
        counts = {}
        for event in events:
            counts[event["voice_id"]] = counts.get(event["voice_id"], 0) + 1
        assert counts == dict.fromkeys(voices, 20)


# ============================================================================
# 10. Voice profiles from config (4.6.9)
# ============================================================================


class TestVoiceProfiles:
    def test_erika_prer5_boost(self, tmp_path):
        config = AutonomyConfig(stress_detector_path=CONFIG_DIR / "stress_detector.yaml")
        detector = make_detector(tmp_path, config=config)
        profile = detector.get_voice_profile("erika")
        assert profile is not None
        assert profile.prer_boost == {"PRER-5": 0.15}

    def test_apply_voice_profile_update(self, tmp_path):
        config = AutonomyConfig(stress_detector_path=CONFIG_DIR / "stress_detector.yaml")
        detector = make_detector(tmp_path, config=config)
        assert detector.apply_voice_profile_update("erika") == {"PRER-5": 0.15}
        assert detector.apply_voice_profile_update("tatsuya") == {}

    def test_unknown_voice_empty_boost(self, detector):
        assert detector.apply_voice_profile_update("stranger") == {}
        assert detector.get_voice_profile("stranger") is None

    def test_list_voice_profiles_sorted(self, tmp_path):
        config = AutonomyConfig(stress_detector_path=CONFIG_DIR / "stress_detector.yaml")
        detector = make_detector(tmp_path, config=config)
        voices = detector.list_voice_profiles()
        assert voices == sorted(voices)
        assert "erika" in voices

    def test_threshold_scale_modulates(self, tmp_path):
        detector = make_detector(tmp_path, voice_id="pixie")
        detector.voice_profiles["pixie"] = VoiceProfile("pixie", threshold_scale=0.5)
        thresholds = detector.effective_thresholds()
        assert thresholds["A_W"] == pytest.approx(0.15)
        assert thresholds["A_O"] == pytest.approx(0.2)
        assert thresholds["A_A"] == pytest.approx(0.025)

    def test_parse_none_yields_defaults(self):
        profiles = parse_voice_profiles(None)
        assert profiles["erika"].prer_boost == {"PRER-5": 0.15}

    def test_parse_non_mapping_yields_defaults(self):
        profiles = parse_voice_profiles("garbage")
        assert "erika" in profiles

    def test_parse_skips_invalid_entries(self):
        profiles = parse_voice_profiles({
            "good": {"prer_boost": {"PRER-5": 0.1}},
            "bad": "not-a-dict",
            "worse": {"prer_boost": "nope", "threshold_scale": -3},
        })
        assert "bad" not in profiles
        assert profiles["worse"].threshold_scale == 1.0
        assert profiles["worse"].prer_boost == {}

    def test_parse_skips_non_numeric_boosts(self):
        profiles = parse_voice_profiles({"v": {"prer_boost": {"PRER-1": "x", "PRER-2": 0.5}}})
        assert profiles["v"].prer_boost == {"PRER-2": 0.5}

    def test_config_property_voice_profiles(self):
        config = AutonomyConfig(stress_detector_path=CONFIG_DIR / "stress_detector.yaml")
        profiles = config.voice_profiles
        assert profiles["erika"]["prer_boost"]["PRER-5"] == 0.15


# ============================================================================
# 11. Evolution modulation of thresholds (4.4 handoff)
# ============================================================================


class TestEvolutionModulation:
    def test_mod_scales_thresholds(self, tmp_path):
        soul = FakeSoulManager(
            modulation={"stress_threshold_mod": {"A_W": 0.8, "A_O": 0.9, "A_A": 1.0}}
        )
        detector = make_detector(tmp_path, soul_manager=soul)
        thresholds = detector.effective_thresholds()
        assert thresholds["A_W"] == pytest.approx(0.24)
        assert thresholds["A_O"] == pytest.approx(0.36)
        assert thresholds["A_A"] == pytest.approx(0.05)

    def test_no_modulation_identity(self, tmp_path):
        detector = make_detector(tmp_path)
        assert detector.effective_thresholds() == detector.thresholds

    def test_mod_exception_fail_soft(self, tmp_path):
        soul = FakeSoulManager(raise_on="modulation")
        detector = make_detector(tmp_path, soul_manager=soul)
        assert detector.effective_thresholds() == detector.thresholds

    def test_invalid_mod_values_ignored(self, tmp_path):
        soul = FakeSoulManager(
            modulation={"stress_threshold_mod": {"A_W": "x", "A_O": -1.0, "A_A": True}}
        )
        detector = make_detector(tmp_path, soul_manager=soul)
        thresholds = detector.effective_thresholds()
        assert thresholds["A_W"] == pytest.approx(0.3)
        assert thresholds["A_O"] == pytest.approx(0.4)
        assert thresholds["A_A"] == pytest.approx(0.05)

    def test_modulation_changes_emission(self, tmp_path, clock):
        # Level 0.25: below default A_W threshold 0.3, above modulated 0.24
        layer = FakeReliabilityLayer(
            tools={"terminal": {"total_count": 10, "reliability": 0.75}}
        )
        soul = FakeSoulManager(
            modulation={"stress_threshold_mod": {"A_W": 0.8, "A_O": 1.0, "A_A": 1.0}}
        )
        detector = make_detector(tmp_path, clock=clock, reality_testing=layer, soul_manager=soul)
        report = detector.evaluate()
        assert report["active"]["A_W"] is True
        assert len(report["events"]) == 1


# ============================================================================
# 12. Event persistence / JSONL store (G1 §5)
# ============================================================================


class TestEventPersistence:
    def test_file_created_on_emit(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        assert detector.events_path.exists()
        lines = detector.events_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["channel"] == "A_W"

    def test_persist_false_writes_nothing(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        detector.evaluate(persist=False)
        assert not detector.events_path.exists()

    def test_rotation_at_max_events(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0, max_events=3)
        for _ in range(6):
            detector.evaluate()
        lines = detector.events_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 3
        assert len(detector.get_stress_events()) == 3

    def test_rotation_keeps_most_recent(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0, max_events=2)
        for i in range(4):
            detector.evaluate(context={"seq": i})
        stored = read_stress_events_file(detector.events_path)
        assert [entry["context"]["seq"] for entry in stored] == [2, 3]

    def test_read_file_missing_returns_empty(self, tmp_path):
        assert read_stress_events_file(tmp_path / "absent.jsonl") == []

    def test_read_file_skips_malformed(self, tmp_path):
        path = tmp_path / "events.jsonl"
        path.write_text(
            '{"voice_id": "pixie", "channel": "A_W", "level": 0.5, '
            '"timestamp": 1.0, "context": {}, "source_module": "reality_testing"}\n'
            "not json at all\n"
            "\n"
            "[1, 2, 3]\n",
            encoding="utf-8",
        )
        events = read_stress_events_file(path)
        assert len(events) == 1
        assert events[0]["voice_id"] == "pixie"

    def test_read_file_limit(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2),
                                 cooldown_seconds=0.0)
        for _ in range(5):
            detector.evaluate()
        assert len(read_stress_events_file(detector.events_path, limit=2)) == 2

    def test_parent_dirs_created(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "events.jsonl"
        detector = make_detector(tmp_path, events_path=path,
                                 reality_testing=low_tool_layer(0.2))
        detector.evaluate()
        assert path.exists()

    def test_unwritable_store_fail_soft(self, tmp_path):
        # A directory where the file should be → append raises OSError → fail-soft
        path = tmp_path / "blocked.jsonl"
        path.mkdir()
        detector = make_detector(tmp_path, events_path=path,
                                 reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()  # must not raise
        assert len(report["events"]) == 1
        assert len(detector.get_stress_events()) == 1


# ============================================================================
# 13. StateVector stress_3channel contract (G1 §4)
# ============================================================================


class TestStateVectorSync:
    def test_state_vector_default_empty(self):
        from autonomy_core.state import StateVector

        assert StateVector().stress_3channel == {}

    def test_sync_writes_stress_3channel(self, tmp_path):
        from autonomy_core.state import StateVector

        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            soul_manager=FakeSoulManager(drift={"cosine_distance": 0.4}),
        )
        sv = StateVector()
        written = detector.sync_to_state_vector(sv)
        assert sv.stress_3channel is written
        assert set(written) == {
            "levels", "thresholds", "active", "dominant_channel",
            "aggregate_level", "updated_at",
        }
        assert written["dominant_channel"] == "A_A"

    def test_sync_updates_stress_level_and_source(self, tmp_path):
        from autonomy_core.state import StateVector

        detector = make_detector(
            tmp_path, soul_manager=FakeSoulManager(drift={"cosine_distance": 0.4})
        )
        sv = StateVector()
        detector.sync_to_state_vector(sv)
        assert sv.stress_source == StressSource.A_A
        assert sv.stress_level == pytest.approx(0.4)

    def test_sync_roundtrip_to_dict(self, tmp_path):
        from autonomy_core.state import StateVector

        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        sv = StateVector()
        detector.sync_to_state_vector(sv)
        data = sv.to_dict()
        assert "stress_3channel" in data
        restored = StateVector.from_dict(data)
        assert restored.stress_3channel["dominant_channel"] == (
            data["stress_3channel"]["dominant_channel"]
        )

    def test_from_dict_without_key_backward_compatible(self):
        from autonomy_core.state import StateVector

        data = {
            "timestamp": datetime.now(UTC).isoformat(),
            "valence": 0.1, "arousal": 0.5, "clarity": 0.5,
            "stress_level": 0.0, "stress_source": "A_W",
        }
        sv = StateVector.from_dict(data)
        assert sv.stress_3channel == {}

    def test_sync_no_upstream_all_zero(self, tmp_path):
        from autonomy_core.state import StateVector

        detector = make_detector(tmp_path)
        sv = StateVector()
        written = detector.sync_to_state_vector(sv)
        assert written["levels"] == {"A_W": 0.0, "A_O": 0.0, "A_A": 0.0}
        assert written["active"] == {"A_W": False, "A_O": False, "A_A": False}


# ============================================================================
# 14. Legacy API compatibility
# ============================================================================


class TestLegacyCompat:
    def test_detect_falls_back_without_upstream(self, detector):
        signal = detector.detect(make_state())
        assert isinstance(signal, StressSignal)
        assert 0.0 <= signal.level <= 1.0
        assert isinstance(signal.source, StressSource)

    def test_breakdown_legacy_keys_without_upstream(self, detector):
        breakdown = detector.get_stress_breakdown(make_state())
        assert "aggregate_level" in breakdown
        assert "channels" in breakdown
        assert "weights" in breakdown
        assert breakdown["weights"]["A_W"] == 0.4

    def test_breakdown_overlay_with_upstream(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        breakdown = detector.get_stress_breakdown(make_state())
        assert breakdown["coupling_levels"]["A_W"] == pytest.approx(0.8)
        assert breakdown["channels"]["A_W"]["level"] == pytest.approx(0.8)
        assert breakdown["dominant_channel"] == "A_W"
        # legacy keys preserved
        assert "aggregate_level" in breakdown
        assert breakdown["weights"]["A_O"] == 0.3

    def test_breakdown_channels_use_coupling_levels(self, tmp_path):
        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            social_model=low_social_model(0.3),
        )
        breakdown = detector.get_stress_breakdown(make_state())
        assert breakdown["channels"]["A_O"]["level"] == pytest.approx(0.7)

    def test_reality_test_style_consumption(self, tmp_path):
        # 4.5 RealityTest._check_stress reads breakdown["channels"][ch]["level"]
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        breakdown = detector.get_stress_breakdown(make_state())
        levels = {ch: data["level"] for ch, data in breakdown["channels"].items()}
        assert set(levels) == {"A_W", "A_O", "A_A"}
        assert max(levels.values()) == pytest.approx(0.8)

    def test_legacy_stress_detector_unchanged(self):
        config = AutonomyConfig()
        detector = StressDetector(config)
        signal = detector.detect(make_state())
        assert isinstance(signal, StressSignal)
        assert detector.is_high_stress(make_state()) is False

    def test_evaluate_signal_type(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate()
        assert isinstance(report["signal"], StressSignal)

    def test_evaluate_aggregate_is_max_level(self, tmp_path):
        detector = make_detector(
            tmp_path,
            reality_testing=low_tool_layer(0.2),
            social_model=FakeSocialModel(
                intents={"coordinate": {"total_count": 5, "reliability": 0.8}}
            ),
        )
        report = detector.evaluate()
        assert report["aggregate_level"] == pytest.approx(
            max(report["levels"].values())
        )

    def test_evaluate_report_keys(self, tmp_path):
        detector = make_detector(tmp_path)
        report = detector.evaluate()
        assert set(report) == {
            "timestamp", "levels", "thresholds", "active", "dominant_channel",
            "aggregate_level", "signal", "events", "suppressed", "arc_agi3",
        }

    def test_evaluate_accepts_state_param(self, tmp_path):
        detector = make_detector(tmp_path, reality_testing=low_tool_layer(0.2))
        report = detector.evaluate(state=make_state())
        assert "levels" in report


# ============================================================================
# 15. Module constants / helpers
# ============================================================================


class TestModuleConstants:
    def test_channels_tuple(self):
        assert STRESS_CHANNELS == ("A_W", "A_O", "A_A")

    def test_default_thresholds_match_yaml(self):
        assert DEFAULT_STRESS_THRESHOLDS == {"A_W": 0.3, "A_O": 0.4, "A_A": 0.05}

    def test_default_cooldown(self):
        assert DEFAULT_COOLDOWN_SECONDS == 30.0

    def test_source_module_per_channel(self):
        for channel in STRESS_CHANNELS:
            assert CHANNEL_SOURCE_MODULE[channel] in (
                "reality_testing", "social_model", "soul_manager"
            )
