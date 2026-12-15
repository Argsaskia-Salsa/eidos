"""Phase 4.12 — RuminationDetector stuck thought-loop tests (G3/G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.8 rumination detection in a single
file per repo convention (siblings 4.2-4.7 use one file per module):

* Detection patterns — repeated ThoughtVectors, low ground_alignment,
  high persistence, negative affect (4.12.1/4.12.2)
* Severity blend + monotonicity + bounds
* Duck-typed inputs (ThoughtVector objects, mappings, numpy/list directions)
* Rolling window behavior (eviction, truncation, min-history gate)
* G1 §7 snapshot persistence (``rumination`` section, coexistence, fail-soft)
* G1 §4 StateVector ``rumination_status`` contract
* Config hook (thresholds.yaml ``rumination`` section, fail-soft)
* CouplingStressDetector A_A integration (4.12.5 — detected rumination
  increases identity stress)
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import (
    DEFAULT_AFFECT_THRESHOLD,
    DEFAULT_GROUND_THRESHOLD,
    DEFAULT_MIN_HISTORY,
    DEFAULT_PERSISTENCE_THRESHOLD,
    DEFAULT_SEVERITY_WEIGHTS,
    DEFAULT_SIMILARITY_THRESHOLD,
    DEFAULT_WINDOW,
    PATTERN_HIGH_PERSISTENCE,
    PATTERN_LOW_GROUND_ALIGNMENT,
    PATTERN_NEGATIVE_AFFECT,
    PATTERN_REPEATED_THOUGHTS,
    RuminationDetector,
    RuminationResult,
    _signal_key_for_pattern,
)
from autonomy_core.state import StateVector
from autonomy_core.stress import CouplingStressDetector

CONFIG_DIR = Path(__file__).parents[2] / "config"


# ======================================================================
# HELPERS
# ======================================================================


def thought(
    direction,
    persistence: float = 0.5,
    ground_alignment: float = 1.0,
    magnitude: float = 1.0,
    birth_step: int = 0,
    metadata: dict | None = None,
):
    """Build a ThoughtVector-shaped record (attribute access)."""
    return SimpleNamespace(
        direction=np.asarray(direction, dtype=float),
        persistence=persistence,
        ground_alignment=ground_alignment,
        magnitude=magnitude,
        birth_step=birth_step,
        metadata=metadata if metadata is not None else {},
    )


def dict_thought(direction, persistence=0.5, ground_alignment=1.0, **kwargs):
    """Build a ThoughtVector-shaped record as a plain mapping."""
    record = {
        "direction": list(direction),
        "persistence": persistence,
        "ground_alignment": ground_alignment,
        "magnitude": kwargs.get("magnitude", 1.0),
        "birth_step": kwargs.get("birth_step", 0),
        "metadata": kwargs.get("metadata", {}),
    }
    return record


def fake_state(valence: float = 0.0, arousal: float = 0.5):
    """Minimal SystemState-like object for the affect signal."""
    return SimpleNamespace(valence=valence, arousal=arousal)


def stuck_loop_records(n: int = 4):
    """n identical directions, ungrounded, persistent, negative-affect state."""
    return [
        thought([1.0, 0.0], persistence=0.9, ground_alignment=0.1) for _ in range(n)
    ]


@pytest.fixture
def detector(tmp_path: Path) -> RuminationDetector:
    """Fresh detector with isolated snapshot dir."""
    return RuminationDetector(state_dir=tmp_path, session_id="test")


@pytest.fixture
def config() -> AutonomyConfig:
    """AutonomyConfig with the real thresholds.yaml (rumination section)."""
    return AutonomyConfig(thresholds_path=CONFIG_DIR / "thresholds.yaml")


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


# ======================================================================
# RESULT DATA CLASS
# ======================================================================


class TestRuminationResult:
    def test_defaults_and_to_dict(self):
        result = RuminationResult(detected=False, severity=0.0, pattern="")
        data = result.to_dict()
        assert data["detected"] is False
        assert data["severity"] == 0.0
        assert data["pattern"] == ""
        assert data["signals"] == {}
        assert data["patterns"] == []
        assert data["window_size"] == 0
        assert data["mean_similarity"] is None

    def test_to_dict_is_json_safe(self, detector):
        result = detector.detect(None, stuck_loop_records())
        # Must serialize without numpy scalar leakage.
        text = json.dumps(result.to_dict())
        assert json.loads(text)["detected"] is True

    def test_frozen(self, detector):
        result = detector.detect(None, stuck_loop_records())
        with pytest.raises(Exception):
            result.detected = False  # type: ignore[misc]


# ======================================================================
# DETECTION PATTERNS (4.12.1 / 4.12.2 acceptance criteria)
# ======================================================================


class TestDetectionPatterns:
    def test_stuck_loop_detected_all_signals(self, detector):
        result = detector.detect(
            fake_state(valence=-1.0, arousal=1.0), stuck_loop_records()
        )
        assert result.detected is True
        assert set(result.patterns) == {
            PATTERN_REPEATED_THOUGHTS,
            PATTERN_LOW_GROUND_ALIGNMENT,
            PATTERN_HIGH_PERSISTENCE,
            PATTERN_NEGATIVE_AFFECT,
        }
        # All four signals active (rep 1.0, ground (0.3-0.1)/0.3,
        # persistence (0.9-0.7)/0.3, affect 1.0).
        assert result.signals["repetition"] == pytest.approx(1.0)
        assert result.signals["ground"] == pytest.approx((0.3 - 0.1) / 0.3)
        assert result.signals["persistence"] == pytest.approx((0.9 - 0.7) / 0.3)
        assert result.signals["affect"] == pytest.approx(1.0)
        # Severity = the weighted blend of the reported signals.
        expected = sum(
            DEFAULT_SEVERITY_WEIGHTS[name] * score
            for name, score in result.signals.items()
        )
        assert result.severity == pytest.approx(expected)
        assert result.severity > 0.8
        # Repetition (1.0) dominates the blend → canonical primary pattern.
        assert result.pattern == PATTERN_REPEATED_THOUGHTS

    def test_repeated_vectors_low_ground_alignment(self, detector):
        records = [
            thought([1.0, 0.0], persistence=0.2, ground_alignment=0.1)
            for _ in range(4)
        ]
        result = detector.detect(None, records)
        assert result.detected is True
        assert PATTERN_LOW_GROUND_ALIGNMENT in result.patterns
        assert result.signals["ground"] == pytest.approx(
            (DEFAULT_GROUND_THRESHOLD - 0.1) / DEFAULT_GROUND_THRESHOLD
        )

    def test_repeated_vectors_high_persistence(self, detector):
        records = [
            thought([1.0, 0.0], persistence=0.85, ground_alignment=0.9)
            for _ in range(4)
        ]
        result = detector.detect(None, records)
        assert result.detected is True
        assert PATTERN_HIGH_PERSISTENCE in result.patterns
        assert result.signals["persistence"] == pytest.approx(
            (0.85 - DEFAULT_PERSISTENCE_THRESHOLD)
            / (1.0 - DEFAULT_PERSISTENCE_THRESHOLD)
        )

    def test_repeated_vectors_negative_affect_only(self, detector):
        # Grounded + decaying, but strongly negative affect corroborates.
        records = [
            thought([1.0, 0.0], persistence=0.2, ground_alignment=0.9)
            for _ in range(4)
        ]
        result = detector.detect(fake_state(valence=-0.8, arousal=0.9), records)
        assert result.detected is True
        assert PATTERN_NEGATIVE_AFFECT in result.patterns
        assert result.signals["affect"] == pytest.approx(0.8)

    def test_repetition_alone_is_not_rumination(self, detector):
        # Focused attention: repeated, well-grounded, decaying, neutral state.
        records = [
            thought([1.0, 0.0], persistence=0.1, ground_alignment=1.0)
            for _ in range(4)
        ]
        result = detector.detect(None, records)
        assert result.detected is False
        assert result.pattern == ""
        assert result.patterns == (PATTERN_REPEATED_THOUGHTS,)
        assert result.signals["repetition"] == pytest.approx(1.0)

    def test_diverse_thoughts_not_detected(self, detector):
        records = [
            thought([1.0, 0.0, 0.0], ground_alignment=0.0, persistence=1.0),
            thought([0.0, 1.0, 0.0], ground_alignment=0.0, persistence=1.0),
            thought([0.0, 0.0, 1.0], ground_alignment=0.0, persistence=1.0),
        ]
        result = detector.detect(fake_state(valence=-1.0, arousal=1.0), records)
        assert result.detected is False
        assert result.signals["repetition"] == 0.0
        assert result.mean_similarity == pytest.approx(0.0)

    def test_min_history_gate(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test", min_history=3)
        pair = stuck_loop_records(2)
        assert det.detect(None, pair).detected is False  # below min_history
        triple = stuck_loop_records(3)
        assert det.detect(None, triple).detected is True

    def test_window_eviction(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test", window=3)
        # Two diverse thoughts, then three identical ones — the window must
        # hold only the identical tail.
        det.observe(thought([1.0, 0.0], ground_alignment=0.9))
        det.observe(thought([0.0, 1.0], ground_alignment=0.9))
        for _ in range(3):
            result = det.observe(
                thought([1.0, 0.0], persistence=0.9, ground_alignment=0.1),
                fake_state(valence=-0.6, arousal=0.8),
            )
        assert det.history_size == 3
        assert result.detected is True

    def test_explicit_history_truncated_to_window(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test", window=3)
        result = det.detect(None, stuck_loop_records(5))
        assert result.window_size == 3

    def test_empty_explicit_history(self, detector):
        result = detector.detect(None, [])
        assert result.detected is False
        assert result.window_size == 0
        assert result.mean_similarity is None

    def test_similarity_threshold_boundary(self):
        # Exact threshold → ramp score 0 (signal not active).
        assert RuminationDetector._ramp_above(0.7, 0.7) == 0.0
        assert RuminationDetector._ramp_above(0.71, 0.7) > 0.0
        assert RuminationDetector._ramp_below(0.3, 0.3) == 0.0
        assert RuminationDetector._ramp_below(0.29, 0.3) > 0.0


# ======================================================================
# SEVERITY
# ======================================================================


class TestSeverity:
    def test_severity_weights_exact(self, detector):
        # Repetition only (grounded, decaying, neutral): 0.45 * 1.0.
        records = [
            thought([1.0, 0.0], persistence=0.1, ground_alignment=1.0)
            for _ in range(4)
        ]
        result = detector.detect(None, records)
        assert result.severity == pytest.approx(DEFAULT_SEVERITY_WEIGHTS["repetition"])

    def test_severity_blend_exact(self, detector):
        # rep 1.0, ground (0.3-0.15)/0.3, persistence (0.85-0.7)/0.3, affect 0.
        records = [
            thought([1.0, 0.0], persistence=0.85, ground_alignment=0.15)
            for _ in range(4)
        ]
        result = detector.detect(None, records)
        expected = (
            0.45 * 1.0
            + 0.25 * ((0.3 - 0.15) / 0.3)
            + 0.15 * ((0.85 - 0.7) / 0.3)
        )
        assert result.severity == pytest.approx(expected)

    def test_severity_bounds(self, detector):
        for state in (None, fake_state(1.0, 0.0), fake_state(-1.0, 1.0)):
            result = detector.detect(state, stuck_loop_records())
            assert 0.0 <= result.severity <= 1.0

    def test_severity_monotonic_in_similarity(self, detector):
        low = [
            thought([1.0, 0.0]),
            thought([0.9, 0.4358898943540674]),  # cos ≈ 0.917
            thought([0.5, 0.8660254037844387]),  # mixed
        ]
        high = [thought([1.0, 0.0]) for _ in range(3)]
        sev_low = detector.detect(None, low).severity
        sev_high = detector.detect(None, high).severity
        assert sev_high > sev_low

    def test_get_rumination_score_parity(self, detector):
        assert detector.get_rumination_score() == 0.0
        detector.detect(None, stuck_loop_records())
        last = detector.get_last_result()
        assert detector.get_rumination_score() == last.severity > 0.0

    def test_initial_last_result(self, detector):
        result = detector.get_last_result()
        assert result.detected is False
        assert result.severity == 0.0
        assert result.pattern == ""


# ======================================================================
# DUCK-TYPED INPUTS
# ======================================================================


class TestDuckTypedInputs:
    def test_mapping_records_accepted(self, detector):
        records = [dict_thought([1.0, 0.0], persistence=0.9, ground_alignment=0.1)] * 4
        result = detector.detect(fake_state(-0.6, 0.8), records)
        assert result.detected is True

    def test_mixed_record_types(self, detector):
        records = [
            thought([1.0, 0.0], ground_alignment=0.1),
            dict_thought([1.0, 0.0], ground_alignment=0.1),
        ] * 2
        result = detector.detect(None, records)
        assert result.detected is True

    def test_state_as_mapping(self, detector):
        result = detector.detect(
            {"valence": -0.8, "arousal": 1.0}, stuck_loop_records()
        )
        # valence -0.8 → 0.8; arousal 1.0 → 1.0; mean = 0.9.
        assert result.signals["affect"] == pytest.approx(0.9)

    def test_state_none_no_affect(self, detector):
        result = detector.detect(None, stuck_loop_records())
        assert result.signals["affect"] == 0.0

    def test_state_without_affect_fields(self, detector):
        result = detector.detect(SimpleNamespace(valence=None, arousal=None), stuck_loop_records())
        assert result.signals["affect"] == 0.0

    def test_invalid_state_type_ignored(self, detector):
        result = detector.detect("not a state", stuck_loop_records())
        assert result.signals["affect"] == 0.0

    def test_zero_norm_directions_skipped(self, detector):
        records = [thought([0.0, 0.0]) for _ in range(4)]
        result = detector.detect(None, records)
        assert result.mean_similarity is None
        assert result.signals["repetition"] == 0.0

    def test_mismatched_dimensions_skipped(self, detector):
        records = [
            thought([1.0, 0.0]),
            thought([1.0, 0.0, 0.0]),
            thought([1.0, 0.0]),
        ]
        result = detector.detect(None, records)
        # Only the (0, 2) pair is valid → similarity 1.0 → repetition active.
        assert result.mean_similarity == pytest.approx(1.0)

    def test_missing_optional_fields(self, detector):
        records = [{"direction": [1.0, 0.0]} for _ in range(4)]
        result = detector.detect(None, records)
        assert result.mean_ground_alignment is None
        assert result.mean_persistence is None
        assert result.signals["ground"] == 0.0
        assert result.signals["persistence"] == 0.0
        assert result.signals["repetition"] == pytest.approx(1.0)

    def test_invalid_direction_becomes_none(self, detector):
        records = [{"direction": "not-a-vector"} for _ in range(4)]
        result = detector.detect(None, records)
        assert result.mean_similarity is None

    def test_invalid_thought_type_raises(self, detector):
        with pytest.raises(TypeError):
            detector.detect(None, [42])

    def test_numpy_and_list_directions_equivalent(self, detector):
        np_records = [thought(np.array([1.0, 0.0]), ground_alignment=0.1) for _ in range(4)]
        list_records = [dict_thought([1.0, 0.0], ground_alignment=0.1) for _ in range(4)]
        sev_np = detector.detect(None, np_records).severity
        sev_list = detector.detect(None, list_records).severity
        assert sev_np == pytest.approx(sev_list)


# ======================================================================
# PERSISTENCE (G1 §7)
# ======================================================================


class TestRuminationPersistence:
    def test_save_load_roundtrip(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        for record in stuck_loop_records():
            det.observe(record, fake_state(-0.6, 0.8))
        before = det.detect()
        info = det.save_state()
        assert info["history_size"] == 4
        assert Path(info["path"]).exists()

        restored = RuminationDetector(state_dir=tmp_path, session_id="test")
        assert restored.load_state() is True
        assert restored.load_error is None
        assert restored.history_size == 4
        after = restored.detect()
        assert after.detected == before.detected
        assert after.severity == pytest.approx(before.severity)

    def test_snapshot_sections_coexist(self, tmp_path):
        # G1 §7: one shared snapshot file; sections must not clobber each other.
        layer = RealityTestingLayer(state_dir=tmp_path, session_id="test")
        layer.save_state()
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        det.observe(thought([1.0, 0.0]))
        det.save_state()
        data = json.loads((tmp_path / "snapshot_test.json").read_text())
        assert "reality_testing" in data
        assert "rumination" in data
        assert data["rumination"]["history"]

    def test_save_recovers_from_corrupt_foreign_snapshot(self, tmp_path):
        target = tmp_path / "snapshot_test.json"
        target.write_text("{not json", encoding="utf-8")
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        det.observe(thought([1.0, 0.0]))
        info = det.save_state()  # must not raise
        data = json.loads(Path(info["path"]).read_text())
        assert "rumination" in data

    def test_load_missing_returns_false(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        assert det.load_state() is False
        assert det.load_error is not None
        assert "no snapshot" in det.load_error

    def test_load_corrupt_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text("{oops", encoding="utf-8")
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        assert det.load_state() is False
        assert "unreadable" in det.load_error

    def test_load_invalid_section_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text(
            json.dumps({"rumination": "nope"}), encoding="utf-8"
        )
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        assert det.load_state() is False
        assert "no rumination section" in det.load_error

    def test_load_history_not_list_returns_false(self, tmp_path):
        (tmp_path / "snapshot_test.json").write_text(
            json.dumps({"rumination": {"history": {"bad": 1}}}), encoding="utf-8"
        )
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        assert det.load_state() is False
        assert "must be a list" in det.load_error

    def test_load_latest_snapshot_fallback(self, tmp_path):
        det_a = RuminationDetector(state_dir=tmp_path, session_id="a")
        det_a.observe(thought([1.0, 0.0]))
        det_a.save_state()
        # A different session loads with no explicit path → newest snapshot.
        det_b = RuminationDetector(state_dir=tmp_path, session_id="b")
        assert det_b.load_state() is True
        assert det_b.history_size == 1

    def test_reset_clears_window(self, detector):
        for record in stuck_loop_records():
            detector.observe(record)
        detector.reset()
        assert detector.history_size == 0
        assert len(detector) == 0
        assert detector.get_last_result().detected is False

    def test_hindsight_payload_prepared(self, detector):
        detector.observe(thought([1.0, 0.0]))
        info = detector.save_state()
        hindsight = info["hindsight"]
        assert hindsight is not None
        assert "Rumination Snapshot" in hindsight["content"]
        assert "rumination" in hindsight["tags"]
        assert detector._hindsight_context == "rumination"


# ======================================================================
# STATEVECTOR CONTRACT (G1 §4)
# ======================================================================


class TestRuminationStateVector:
    def test_sync_writes_rumination_status(self, detector):
        for record in stuck_loop_records():
            detector.observe(record, fake_state(-0.6, 0.8))
        sv = StateVector()
        status = detector.sync_to_state_vector(sv)
        assert sv.rumination_status is status
        assert status["detected"] is True
        assert status["severity"] > 0.5
        assert status["pattern"] == PATTERN_REPEATED_THOUGHTS
        assert "updated_at" in status

    def test_state_vector_roundtrip(self, detector):
        for record in stuck_loop_records():
            detector.observe(record)
        sv = StateVector()
        detector.sync_to_state_vector(sv)
        restored = StateVector.from_dict(sv.to_dict())
        assert restored.rumination_status == sv.rumination_status
        assert restored.rumination_status["detected"] is True

    def test_sync_without_detection(self, detector):
        sv = StateVector()
        status = detector.sync_to_state_vector(sv)
        assert status["detected"] is False
        assert status["severity"] == 0.0


# ======================================================================
# CONFIG HOOK (Phase 4.1 — fail-soft)
# ======================================================================


class TestRuminationConfig:
    def test_real_thresholds_section_no_warnings(self, config):
        det = RuminationDetector(config=config)
        assert det.config_warnings == []
        # thresholds.yaml values mirror the module defaults.
        assert det.window == DEFAULT_WINDOW
        assert det.min_history == DEFAULT_MIN_HISTORY
        assert det.similarity_threshold == DEFAULT_SIMILARITY_THRESHOLD
        assert det.ground_threshold == DEFAULT_GROUND_THRESHOLD
        assert det.persistence_threshold == DEFAULT_PERSISTENCE_THRESHOLD
        assert det.affect_threshold == DEFAULT_AFFECT_THRESHOLD

    def test_stub_config_overrides_applied(self):
        stub = StubConfig(
            {"rumination": {"window": 5, "similarity_threshold": 0.9, "min_history": 2}}
        )
        det = RuminationDetector(config=stub)
        assert det.window == 5
        assert det.similarity_threshold == 0.9
        assert det.min_history == 2
        assert det.config_warnings == []

    def test_min_history_clamped_to_window(self):
        stub = StubConfig({"rumination": {"window": 2, "min_history": 8}})
        det = RuminationDetector(config=stub)
        assert det.min_history == 2
        assert any("clamped" in warning for warning in det.config_warnings)

    def test_invalid_section_failsoft(self):
        stub = StubConfig(
            {
                "rumination": {
                    "window": "ten",
                    "similarity_threshold": 1.5,
                    "severity_weights": {"repetition": -1.0},
                }
            }
        )
        det = RuminationDetector(config=stub)
        assert det.window == DEFAULT_WINDOW
        assert det.similarity_threshold == DEFAULT_SIMILARITY_THRESHOLD
        assert det.severity_weights == DEFAULT_SEVERITY_WEIGHTS
        assert len(det.config_warnings) >= 3

    def test_section_not_mapping_failsoft(self):
        stub = StubConfig({"rumination": ["not", "a", "mapping"]})
        det = RuminationDetector(config=stub)
        assert det.config_warnings and "invalid" in det.config_warnings[0]

    def test_thresholds_load_failure_failsoft(self):
        det = RuminationDetector(config=RaisingConfig())
        assert any("thresholds load failed" in warning for warning in det.config_warnings)

    def test_invalid_constructor_args_raise(self):
        with pytest.raises(ValueError):
            RuminationDetector(window=0)
        with pytest.raises(ValueError):
            RuminationDetector(window=-3)
        with pytest.raises(ValueError):
            RuminationDetector(min_history=0)
        with pytest.raises(ValueError):
            RuminationDetector(min_history=11, window=10)
        with pytest.raises(ValueError):
            RuminationDetector(similarity_threshold=1.5)
        with pytest.raises(ValueError):
            RuminationDetector(ground_threshold="low")
        with pytest.raises(ValueError):
            # Sum <= 0 only when ALL weights are zeroed (merge keeps others).
            RuminationDetector(
                severity_weights={
                    "repetition": 0.0,
                    "ground": 0.0,
                    "persistence": 0.0,
                    "affect": 0.0,
                }
            )
        with pytest.raises(ValueError):
            RuminationDetector(severity_weights="heavy")


# ======================================================================
# STRESS INTEGRATION (4.12.5 — rumination increases A_A stress)
# ======================================================================


class StuckDetector:
    """Duck-typed detector returning a fixed dict result."""

    def __init__(self, detected: bool, severity: float):
        self._result = {"detected": detected, "severity": severity, "pattern": "x"}

    def detect(self):
        return self._result


class RaisingDetector:
    def detect(self):
        raise RuntimeError("detector offline")


class TestRuminationStressIntegration:
    def _wired_detector(self, tmp_path, records, state=None):
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        for record in records:
            det.observe(record, state)
        return det

    def test_rumination_raises_aa_channel(self, tmp_path):
        det = self._wired_detector(
            tmp_path, stuck_loop_records(), fake_state(-0.6, 0.8)
        )
        sd = CouplingStressDetector(
            rumination_detector=det, events_path=tmp_path / "events.jsonl"
        )
        aa = sd.compute_channel_levels()["A_A"]
        assert aa == pytest.approx(det.get_rumination_score())
        assert aa > 0.05  # above the A_A emission threshold

    def test_no_detection_zero_aa(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        for record in [
            thought([1.0, 0.0, 0.0]),
            thought([0.0, 1.0, 0.0]),
            thought([0.0, 0.0, 1.0]),
        ]:
            det.observe(record)
        sd = CouplingStressDetector(
            rumination_detector=det, events_path=tmp_path / "events.jsonl"
        )
        assert sd.compute_channel_levels()["A_A"] == 0.0

    def test_aa_event_context_attribution(self, tmp_path):
        det = self._wired_detector(
            tmp_path, stuck_loop_records(), fake_state(-0.6, 0.8)
        )
        sd = CouplingStressDetector(
            rumination_detector=det, events_path=tmp_path / "events.jsonl"
        )
        report = sd.evaluate(persist=False)
        aa_events = [event for event in report["events"] if event["channel"] == "A_A"]
        assert aa_events, "rumination must emit an A_A stress event"
        context = aa_events[0]["context"]
        assert context["rumination_detected"] is True
        assert context["rumination_severity"] == pytest.approx(
            det.get_rumination_score()
        )
        assert context["rumination_pattern"] == PATTERN_REPEATED_THOUGHTS

    def test_dict_result_duck_typing(self, tmp_path):
        sd = CouplingStressDetector(
            rumination_detector=StuckDetector(True, 0.42),
            events_path=tmp_path / "events.jsonl",
        )
        assert sd.compute_channel_levels()["A_A"] == pytest.approx(0.42)

    def test_raising_detector_failsoft(self, tmp_path):
        sd = CouplingStressDetector(
            rumination_detector=RaisingDetector(),
            events_path=tmp_path / "events.jsonl",
        )
        assert sd.compute_channel_levels()["A_A"] == 0.0

    def test_has_upstream_with_rumination_only(self, tmp_path):
        det = RuminationDetector(state_dir=tmp_path, session_id="test")
        sd = CouplingStressDetector(
            rumination_detector=det, events_path=tmp_path / "events.jsonl"
        )
        assert sd.has_upstream is True

    def test_drift_and_rumination_compose(self, tmp_path):
        # A_A = max(drift, rumination) — drift still wins when higher.
        class DriftSoul:
            def measure_signature_drift(self):
                return {"cosine_distance": 0.9}

        det = self._wired_detector(tmp_path, stuck_loop_records())
        sd = CouplingStressDetector(
            soul_manager=DriftSoul(),
            rumination_detector=det,
            events_path=tmp_path / "events.jsonl",
        )
        assert sd.compute_channel_levels()["A_A"] == pytest.approx(0.9)

    def test_signal_key_mapping(self):
        assert _signal_key_for_pattern(PATTERN_REPEATED_THOUGHTS) == "repetition"
        assert _signal_key_for_pattern(PATTERN_LOW_GROUND_ALIGNMENT) == "ground"
        assert _signal_key_for_pattern(PATTERN_HIGH_PERSISTENCE) == "persistence"
        assert _signal_key_for_pattern(PATTERN_NEGATIVE_AFFECT) == "affect"
        assert _signal_key_for_pattern("unknown") == "repetition"
