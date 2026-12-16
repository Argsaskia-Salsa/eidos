"""GAP1-P0-2 — SystemState extension + coupling-architecture state types.

Covers phase1_gap_report_desire.md §3 acceptance criteria:

* All new SystemState fields present with correct types and defaults
* ``prer11_activation`` baseline default 1.0 (coupling-arch target)
* Advanced fields (neuromodulator / self_efficacy / rhythmic_state /
  affordance_space_summary) are Optional with ``None`` defaults so the
  phased producers can land later without breaking consumers
* Mutable defaults isolated per instance; ``None`` normalised in
  ``__post_init__``
* Backward-compatible legacy construction (positional order unchanged)
* NeuromodulatorState / SelfEfficacyState / RhythmicState semantics
  (mirrors coupling_architecture.types / generative_types)
* ``metadata`` documented keys (aw_error, ao_error, aa_error,
  voice_attribution, prers_profile, dream_log)
* ``valence_gradients`` per-motive population contract (dict shape)
"""

from dataclasses import asdict, fields
from datetime import datetime
from typing import Any

from eidos_shared.types import (
    NeuromodulatorState,
    RhythmicState,
    SelfEfficacyState,
    StressSource,
    SystemState,
)

# The 13 legacy required fields, in declaration order (positional contract).
_LEGACY_REQUIRED = [
    "timestamp",
    "valence",
    "arousal",
    "clarity",
    "stress_level",
    "stress_source",
    "leading_motive",
    "coupling_formation_rate",
    "ethical_A_O_idle_hours",
    "valence_gradients",
    "prediction_error_rate",
    "prers_scores",
    "active_couplings",
]


def make_state(**overrides) -> SystemState:
    """Build a legacy-complete SystemState with optional overrides."""
    base: dict[str, Any] = dict(
        timestamp=datetime.now(),
        valence=0.5,
        arousal=0.3,
        clarity=0.8,
        stress_level=0.2,
        stress_source=StressSource.A_W,
        leading_motive="test_motive",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=5.0,
        valence_gradients={"strategic_A_W": 0.3, "ethical_A_O": -0.4},
        prediction_error_rate=0.05,
        prers_scores={"dim1": 0.8},
        active_couplings={"c1": 0.5},
    )
    base.update(overrides)
    return SystemState(**base)


# ======================================================================
# SystemState — new fields and defaults
# ======================================================================


def test_prer11_activation_baseline_default_is_one() -> None:
    """Coupling-arch target: PRER-11 continual-learning baseline = 1.0."""
    state = make_state()
    assert state.prer11_activation == 1.0


def test_core_field_defaults() -> None:
    state = make_state()
    assert state.strategic_A_W_idle_hours == 0.0
    assert state.A_W_prediction_error == 0.0
    assert state.A_O_prediction_error == 0.0
    assert state.A_A_signature_drift == 0.0
    assert state.actual_valence == 0.0
    assert state.actual_arousal == 0.0
    assert state.actual_clarity == 0.0
    assert state.rumination_score == 0.0
    assert state.time_of_day == ""
    assert state.body_state == {}
    assert state.body_desire is None
    assert state.metadata == {}


def test_advanced_fields_default_to_none() -> None:
    """Phased producers land later; consumers must handle None."""
    state = make_state()
    assert state.neuromodulator is None
    assert state.self_efficacy is None
    assert state.rhythmic_state is None
    assert state.affordance_space_summary is None


def test_mutable_defaults_are_isolated_per_instance() -> None:
    a = make_state()
    b = make_state()
    a.metadata["dream_log"] = ["entry"]
    a.body_state["posture"] = "sit"
    a.valence_gradients["ethical_A_O"] = 0.9
    assert b.metadata == {}
    assert b.body_state == {}
    assert "ethical_A_O" not in b.valence_gradients or b.valence_gradients["ethical_A_O"] == -0.4


def test_none_normalised_in_post_init() -> None:
    state = make_state(meaning_stats=None, body_state=None, metadata=None)
    assert state.meaning_stats == {}
    assert state.body_state == {}
    assert state.metadata == {}


def test_legacy_positional_order_unchanged() -> None:
    """The first 13 declared fields keep their historical order."""
    names = [f.name for f in fields(SystemState)][:13]
    assert names == _LEGACY_REQUIRED


def test_legacy_positional_construction() -> None:
    """Positional construction with exactly the 13 legacy args still works."""
    ts = datetime.now()
    state = SystemState(
        ts,                      # timestamp
        0.4,                     # valence
        0.6,                     # arousal
        0.7,                     # clarity
        0.1,                     # stress_level
        StressSource.A_O,        # stress_source
        "growth",                # leading_motive
        1.0,                     # coupling_formation_rate
        2.0,                     # ethical_A_O_idle_hours
        {"strategic_A_W": 0.2},  # valence_gradients
        0.0,                     # prediction_error_rate
        {},                      # prers_scores
        {},                      # active_couplings
    )
    assert state.timestamp == ts
    assert state.valence == 0.4
    assert state.stress_source == StressSource.A_O
    # New fields still receive their defaults.
    assert state.prer11_activation == 1.0
    assert state.metadata == {}


def test_metadata_documented_keys_accepted() -> None:
    state = make_state(
        metadata={
            "aw_error": 0.11,
            "ao_error": 0.02,
            "aa_error": 0.07,
            "voice_attribution": "pixie",
            "prers_profile": {"PRER-1": 0.5, "PRER-11": 0.9},
            "dream_log": [{"cycle": 1, "summary": "ok"}],
        }
    )
    assert state.metadata["aw_error"] == 0.11
    assert state.metadata["ao_error"] == 0.02
    assert state.metadata["aa_error"] == 0.07
    assert state.metadata["voice_attribution"] == "pixie"
    assert state.metadata["prers_profile"]["PRER-11"] == 0.9
    assert state.metadata["dream_log"][0]["cycle"] == 1


def test_body_autonomy_fields_roundtrip() -> None:
    state = make_state(
        time_of_day="evening",
        body_state={"fatigue": 0.4, "posture": "stand"},
        body_desire="walk",
    )
    assert state.time_of_day == "evening"
    assert state.body_state["fatigue"] == 0.4
    assert state.body_desire == "walk"


def test_valence_gradients_per_motive_shape() -> None:
    """valence_gradients carries one float per motive id (not a scalar)."""
    state = make_state(
        valence_gradients={
            "strategic_A_W": 0.3,
            "ethical_A_O": -0.4,
            "adaptive_A_A": 0.1,
            "pattern_A_W": 0.0,
            "exploratory_A_W": 0.2,
        }
    )
    assert len(state.valence_gradients) == 5
    assert all(isinstance(v, float) for v in state.valence_gradients.values())


def test_asdict_roundtrip_includes_new_fields() -> None:
    state = make_state(
        neuromodulator=NeuromodulatorState(serotonin=0.7, dopamine=0.4, norepinephrine=0.6),
        self_efficacy=SelfEfficacyState(structure=0.8),
        rhythmic_state=RhythmicState(coherence=0.9),
        affordance_space_summary={"regions": 3},
    )
    data = asdict(state)
    assert data["neuromodulator"]["serotonin"] == 0.7
    assert data["self_efficacy"]["structure"] == 0.8
    assert data["rhythmic_state"]["coherence"] == 0.9
    assert data["affordance_space_summary"] == {"regions": 3}
    assert data["prer11_activation"] == 1.0
    assert data["strategic_A_W_idle_hours"] == 0.0


def test_advanced_fields_accept_full_instances() -> None:
    state = make_state(
        neuromodulator=NeuromodulatorState(),
        self_efficacy=SelfEfficacyState(),
        rhythmic_state=RhythmicState(),
        affordance_space_summary={},
    )
    assert isinstance(state.neuromodulator, NeuromodulatorState)
    assert isinstance(state.self_efficacy, SelfEfficacyState)
    assert isinstance(state.rhythmic_state, RhythmicState)
    assert state.affordance_space_summary == {}


# ======================================================================
# NeuromodulatorState
# ======================================================================


def test_neuromodulator_defaults() -> None:
    neo = NeuromodulatorState()
    assert neo.serotonin == 0.5
    assert neo.dopamine == 0.5
    assert neo.norepinephrine == 0.5


def test_neuromodulator_derived_indices() -> None:
    neo = NeuromodulatorState(serotonin=0.8, dopamine=0.6, norepinephrine=0.4)
    assert abs(neo.flexibility_index - (0.8 * 0.6 + 0.6 * 0.4)) < 1e-9
    assert abs(neo.motivation_index - (0.6 * (1 - 0.8 * 0.3))) < 1e-9
    assert neo.vigilance_index == 0.4


def test_neuromodulator_indices_clipped_to_unit_range() -> None:
    high = NeuromodulatorState(serotonin=5.0, dopamine=5.0, norepinephrine=9.0)
    assert high.flexibility_index == 1.0
    # motivation = DA*(1 - 5-HT*0.3) = 5*(1-1.5) = -2.5 → clipped to 0.0
    assert high.motivation_index == 0.0
    assert high.vigilance_index == 1.0
    low = NeuromodulatorState(serotonin=-2.0, dopamine=-1.0, norepinephrine=-0.5)
    assert low.flexibility_index == 0.0
    assert low.vigilance_index == 0.0


# ======================================================================
# SelfEfficacyState
# ======================================================================


def test_self_efficacy_defaults_and_axes() -> None:
    se = SelfEfficacyState()
    assert len(se.all_axes()) == 11
    assert se.to_dict() == {axis: 0.5 for axis in se.all_axes()}
    # AXES is a ClassVar, not a dataclass field.
    assert "AXES" not in {f.name for f in fields(SelfEfficacyState)}


def test_self_efficacy_get_unknown_axis_defaults_half() -> None:
    se = SelfEfficacyState()
    assert se.get("nonexistent_axis") == 0.5


def test_self_efficacy_update_directions() -> None:
    se = SelfEfficacyState()
    se.update("structure", 1.0, weight=0.1)
    assert abs(se.get("structure") - 0.6) < 1e-9
    se.update("ethics", -1.0, weight=0.2)
    assert abs(se.get("ethics") - 0.3) < 1e-9
    se.update("cost", 0.0, weight=0.1)  # neutral signal = no change
    assert se.get("cost") == 0.5


def test_self_efficacy_update_clipped() -> None:
    se = SelfEfficacyState(structure=0.95)
    se.update("structure", 1.0, weight=0.5)
    assert se.get("structure") == 1.0
    se = SelfEfficacyState(ethics=0.05)
    se.update("ethics", -1.0, weight=0.5)
    assert se.get("ethics") == 0.0


# ======================================================================
# RhythmicState
# ======================================================================


def test_rhythmic_state_defaults() -> None:
    rs = RhythmicState()
    assert rs.coherence == 0.5
    assert rs.entrainment_strength == 0.3
    assert rs.current_fs_id == ""
    assert rs.kata_progress == 0.0
    assert rs.inter_beat_interval == 10.0
    assert rs.base_horizon_hours == 6.0
    assert rs.anchor_ts == 0.0


def test_rhythmic_state_phase_zero_without_anchor() -> None:
    rs = RhythmicState()
    assert rs.phase == 0.0
    assert rs.is_beat is True  # phase 0.0 is a beat boundary


def test_rhythmic_state_phase_setter_roundtrip() -> None:
    rs = RhythmicState(inter_beat_interval=10.0)
    rs.phase = 0.4
    # anchor_ts is rebased so the wall-clock-derived phase reads back ~0.4
    assert abs(rs.phase - 0.4) < 0.05
    # 0.4 is mid-kata: neither planning (<0.3) nor execution (>0.7)
    assert rs.is_planning_phase is False
    assert rs.is_execution_phase is False


def test_rhythmic_state_phase_phases() -> None:
    rs = RhythmicState(inter_beat_interval=100.0)
    rs.phase = 0.1  # early kata
    assert rs.is_planning_phase is True
    assert rs.is_execution_phase is False
    rs.phase = 0.9  # late kata
    assert rs.is_execution_phase is True
    assert rs.is_planning_phase is False
    assert rs.is_beat is False


def test_rhythmic_state_effective_horizon() -> None:
    rs = RhythmicState(base_horizon_hours=6.0, coherence=1.0)
    rs.phase = 0.0  # start of kata → longest horizon
    # phase_mod = 1 + 0.5*(0.3-0.0) = 1.15; coherence_mod = 0.5+0.5*1.0 = 1.0
    assert abs(rs.effective_horizon_hours - 6.9) < 0.05
    rs.phase = 0.5
    # phase_mod = 1 + 0.5*(0.3-0.5) = 0.9; coherence_mod = 1.0 → 5.4
    assert abs(rs.effective_horizon_hours - 5.4) < 0.1
    # default coherence 0.5 → coherence_mod 0.75 shortens the horizon
    rs2 = RhythmicState(base_horizon_hours=6.0)  # coherence=0.5
    rs2.phase = 0.5
    assert abs(rs2.effective_horizon_hours - 6.0 * 0.9 * 0.75) < 0.1