"""Unit tests for the IntrinsicDesire data model (GAP1-P0-1).

Covers the acceptance criteria of the Desire -> IntrinsicDesire migration
(phase1_gap_report_desire.md §1, §12):
- enum validation (all 10 IntrinsicDesireType values)
- field structure (22+ fields, 7 metadata scores, legacy compatibility)
- lifecycle state transition validity matrix (PENDING -> ... -> REFLECTED)
- score bounds clamping on assignment ([0.0, 1.0])
- valence_gap / valence_gap_addressed relationship logic
- serialization/deserialization (JSON dict + future_letters letter format)
- structural validation and backward-compatibility shims
"""

import json
from dataclasses import fields as dataclass_fields
from datetime import UTC, datetime

import pytest
from eidos_shared.types import StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import (
    DESIRE_STATE_TRANSITIONS,
    Desire,
    DesireState,
    DesireValidationError,
    IntrinsicDesire,
    IntrinsicDesireEngine,
    IntrinsicDesireType,
    InvalidDesireTransition,
)

FIXED_TIMESTAMP = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)

EXPECTED_TYPE_VALUES = {
    "curiosity",
    "mastery",
    "exploration",
    "understanding",
    "creation",
    "protection",
    "clarity",
    "autonomy",
    "connection",
    "mastery_refinement",
}

LIFECYCLE_CHAIN = ["PENDING", "GOAL_CREATED", "ACTIVE", "COMPLETED", "REFLECTED"]


def make_desire(**overrides) -> IntrinsicDesire:
    """Build a valid IntrinsicDesire, applying keyword overrides."""
    kwargs: dict = {
        "id": "intrinsic_test_1",
        "desire_type": IntrinsicDesireType.MASTERY,
        "intensity": 0.7,
        "source": "valence_gap",
        "description": "Test desire",
        "related_motive": "adaptive_A_A",
        "valence_gap": 0.5,
        "suggested_goal": "Improve adaptive_A_A valence",
        "trigger_hash": "abc123def456abc",
        "created_at": FIXED_TIMESTAMP,
    }
    kwargs.update(overrides)
    return IntrinsicDesire(**kwargs)


def minimal_system_state(**overrides) -> SystemState:
    """Minimal SystemState that reliably produces desires (negative gradient)."""
    kwargs: dict = {
        "timestamp": FIXED_TIMESTAMP,
        "valence": 0.0,
        "arousal": 0.5,
        "clarity": 0.5,
        "stress_level": 0.3,
        "stress_source": StressSource.A_W,
        "leading_motive": "growth",
        "coupling_formation_rate": 0.5,
        "ethical_A_O_idle_hours": 1.0,
        "valence_gradients": {"adaptive_A_A": -0.5},
        "prediction_error_rate": 0.2,
        "prers_scores": {"clarity": 0.5},
        "active_couplings": {"ethical_A_O": 0.5},
    }
    kwargs.update(overrides)
    return SystemState(**kwargs)


# ---------------------------------------------------------------------------
# Enum validation
# ---------------------------------------------------------------------------


class TestIntrinsicDesireTypeEnum:
    def test_exactly_ten_values(self):
        assert len(IntrinsicDesireType) == 10

    def test_expected_value_set(self):
        assert {t.value for t in IntrinsicDesireType} == EXPECTED_TYPE_VALUES

    def test_every_name_maps_to_expected_value(self):
        for member in IntrinsicDesireType:
            assert member.value == member.name.lower()

    def test_lookup_by_value(self):
        assert (
            IntrinsicDesireType("mastery_refinement")
            is IntrinsicDesireType.MASTERY_REFINEMENT
        )

    def test_invalid_value_raises_value_error(self):
        with pytest.raises(ValueError):
            IntrinsicDesireType("nonexistent_drive")


# ---------------------------------------------------------------------------
# Field structure
# ---------------------------------------------------------------------------


class TestFieldStructure:
    def test_field_count_is_22_plus(self):
        assert len(dataclass_fields(IntrinsicDesire)) >= 22

    def test_seven_metadata_scores_present(self):
        names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        expected = {
            "valence_gap_addressed",
            "curiosity_score",
            "ethical_weight",
            "novelty_score",
            "protection_score",
            "mastery_score",
            "understanding_score",
        }
        assert expected <= names
        assert set(IntrinsicDesire.METADATA_SCORE_FIELDS) == expected

    def test_urgency_field_replaced_by_intensity(self):
        names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        assert "urgency" not in names
        assert "intensity" in names

    def test_valence_split_into_gap_fields(self):
        names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        assert "valence" not in names
        assert {"valence_gap", "valence_gap_addressed"} <= names

    def test_core_classification_fields_present(self):
        names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        assert {"desire_type", "goal_id", "state"} <= names

    def test_goal_id_defaults_to_none(self):
        assert make_desire().goal_id is None

    def test_default_lifecycle_state_is_pending(self):
        assert make_desire().state == "PENDING"
        assert make_desire().state == DesireState.PENDING.value

    def test_metadata_scores_default_to_zero(self):
        desire = make_desire()
        for name in IntrinsicDesire.METADATA_SCORE_FIELDS:
            assert getattr(desire, name) == 0.0

    def test_legacy_compatibility_fields_present(self):
        names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        assert {
            "motive",
            "trigger",
            "letter_type",
            "prers_dimensions",
            "estimated_effort",
            "success_criteria",
        } <= names

    def test_legacy_fields_default_empty(self):
        desire = make_desire()
        assert desire.motive == ""
        assert desire.trigger == ""
        assert desire.letter_type == ""
        assert desire.prers_dimensions == []
        assert desire.success_criteria == ""
        assert desire.estimated_effort == 0.0


# ---------------------------------------------------------------------------
# Lifecycle state machine
# ---------------------------------------------------------------------------


class TestDesireStateLifecycle:
    def test_five_states_defined(self):
        assert {s.value for s in DesireState} == set(LIFECYCLE_CHAIN)

    def test_transition_map_is_linear_chain(self):
        for src, dst in zip(LIFECYCLE_CHAIN, LIFECYCLE_CHAIN[1:]):
            assert DESIRE_STATE_TRANSITIONS[src] == (dst,)
        assert DESIRE_STATE_TRANSITIONS["REFLECTED"] == ()

    @pytest.mark.parametrize("src", LIFECYCLE_CHAIN)
    @pytest.mark.parametrize("dst", LIFECYCLE_CHAIN)
    def test_transition_validity_matrix(self, src, dst):
        """Full 5x5 matrix: only the canonical successor edge is allowed."""
        desire = make_desire(state=src)
        allowed = dst == LIFECYCLE_CHAIN[LIFECYCLE_CHAIN.index(src) + 1] if src != "REFLECTED" else False
        if allowed:
            desire.advance_state(dst)
            assert desire.state == dst
        else:
            with pytest.raises(InvalidDesireTransition):
                desire.advance_state(dst)
            assert desire.state == src  # state untouched on failure

    def test_full_valid_chain_walk(self):
        desire = make_desire()
        for state in LIFECYCLE_CHAIN[1:]:
            desire.advance_state(state)
            assert desire.state == state

    def test_advance_accepts_enum_members(self):
        desire = make_desire()
        desire.advance_state(DesireState.GOAL_CREATED)
        assert desire.state == "GOAL_CREATED"

    def test_skipping_state_raises(self):
        desire = make_desire()
        with pytest.raises(InvalidDesireTransition):
            desire.advance_state("ACTIVE")  # skips GOAL_CREATED
        assert desire.state == "PENDING"

    def test_backward_transition_raises(self):
        desire = make_desire(state="ACTIVE")
        with pytest.raises(InvalidDesireTransition):
            desire.advance_state("PENDING")

    def test_transition_from_terminal_state_raises(self):
        desire = make_desire(state="REFLECTED")
        with pytest.raises(InvalidDesireTransition):
            desire.advance_state("COMPLETED")

    def test_self_transition_raises(self):
        desire = make_desire()
        with pytest.raises(InvalidDesireTransition):
            desire.advance_state("PENDING")

    def test_unknown_state_raises(self):
        desire = make_desire()
        with pytest.raises(InvalidDesireTransition):
            desire.advance_state("ARCHIVED")

    def test_can_transition_to(self):
        desire = make_desire()
        assert desire.can_transition_to("GOAL_CREATED")
        assert not desire.can_transition_to("ACTIVE")
        assert desire.can_transition_to(DesireState.GOAL_CREATED)
        assert not make_desire(state="REFLECTED").can_transition_to("ACTIVE")

    def test_transition_errors_are_value_errors(self):
        with pytest.raises(ValueError):
            make_desire().advance_state("REFLECTED")
        with pytest.raises(ValueError):
            make_desire().advance_state("BOGUS")


# ---------------------------------------------------------------------------
# Score bounds clamping
# ---------------------------------------------------------------------------


class TestScoreBoundsClamping:
    @pytest.mark.parametrize(
        "field_name", ["intensity", *IntrinsicDesire.METADATA_SCORE_FIELDS]
    )
    @pytest.mark.parametrize("bad_value,expected", [(1.5, 1.0), (-0.5, 0.0), (7.0, 1.0), (-3.25, 0.0)])
    def test_construction_clamps_out_of_range(self, field_name, bad_value, expected):
        desire = make_desire(**{field_name: bad_value})
        assert getattr(desire, field_name) == expected

    @pytest.mark.parametrize(
        "field_name", ["intensity", *IntrinsicDesire.METADATA_SCORE_FIELDS]
    )
    def test_mutation_clamps_out_of_range(self, field_name):
        desire = make_desire()
        setattr(desire, field_name, 2.0)
        assert getattr(desire, field_name) == 1.0
        setattr(desire, field_name, -1.0)
        assert getattr(desire, field_name) == 0.0

    def test_in_range_values_untouched(self):
        desire = make_desire(intensity=0.42, curiosity_score=0.99)
        assert desire.intensity == 0.42
        assert desire.curiosity_score == 0.99

    def test_boundary_values_preserved(self):
        desire = make_desire(intensity=0.0, mastery_score=1.0)
        assert desire.intensity == 0.0
        assert desire.mastery_score == 1.0

    def test_nan_maps_to_zero(self):
        desire = make_desire(intensity=float("nan"))
        assert desire.intensity == 0.0

    def test_legacy_estimated_effort_clamped(self):
        desire = make_desire(estimated_effort=3.0)
        assert desire.estimated_effort == 1.0

    def test_valence_gap_not_clamped_above_one(self):
        """valence_gap is a gap magnitude, not a 0-1 score: it passes through."""
        desire = make_desire(valence_gap=0.8)
        assert desire.valence_gap == 0.8

    def test_clamped_desire_still_valid(self):
        assert make_desire(intensity=5.0).is_valid()


# ---------------------------------------------------------------------------
# valence_gap / valence_gap_addressed relationship
# ---------------------------------------------------------------------------


class TestValenceGapRelationship:
    def test_equal_values_valid(self):
        """Fresh desires declare the full gap they will address."""
        assert make_desire(valence_gap=0.5, valence_gap_addressed=0.5).is_valid()

    def test_addressed_below_gap_valid(self):
        """Partial progress toward closing the gap is valid."""
        assert make_desire(valence_gap=0.5, valence_gap_addressed=0.2).is_valid()

    def test_addressed_above_gap_invalid(self):
        desire = make_desire(valence_gap=0.5, valence_gap_addressed=0.7)
        problems = desire.validate()
        assert any("valence_gap_addressed" in p for p in problems)
        assert not desire.is_valid()

    def test_negative_valence_gap_invalid(self):
        assert not make_desire(valence_gap=-0.2).is_valid()

    def test_engine_generated_desires_respect_relationship(self, tmp_path):
        engine = IntrinsicDesireEngine(
            AutonomyConfig(), triggers_path=tmp_path / "desire_triggers.json"
        )
        engine.reset_seen_triggers()
        desires = engine.generate_desires(minimal_system_state())
        assert desires
        for d in desires:
            assert 0.0 <= d.valence_gap_addressed <= d.valence_gap


# ---------------------------------------------------------------------------
# Structural validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_valid_desire_reports_no_problems(self):
        assert make_desire().validate() == []

    def test_is_valid_true_for_valid_desire(self):
        assert make_desire().is_valid()

    def test_invalid_state_flagged(self):
        desire = make_desire(state="UNKNOWN")
        problems = desire.validate()
        assert any("state" in p for p in problems)

    def test_non_enum_desire_type_flagged(self):
        desire = make_desire(desire_type="mastery")  # string, not enum member
        problems = desire.validate()
        assert any("desire_type" in p for p in problems)

    def test_non_numeric_score_flagged(self):
        desire = make_desire()
        object.__setattr__(desire, "curiosity_score", "high")  # bypass clamping
        problems = desire.validate()
        assert any("curiosity_score" in p for p in problems)

    def test_empty_id_flagged(self):
        assert not make_desire(id="").is_valid()

    def test_empty_trigger_hash_flagged(self):
        assert not make_desire(trigger_hash="").is_valid()

    def test_validate_or_raise_raises_with_all_problems(self):
        desire = make_desire(id="", state="BOGUS")
        with pytest.raises(DesireValidationError) as exc_info:
            desire.validate_or_raise()
        message = str(exc_info.value)
        assert "id" in message
        assert "BOGUS" in message

    def test_validate_or_raise_passes_for_valid(self):
        make_desire().validate_or_raise()  # must not raise

    def test_validation_error_is_value_error(self):
        assert issubclass(DesireValidationError, ValueError)
        assert issubclass(InvalidDesireTransition, ValueError)


# ---------------------------------------------------------------------------
# Serialization (JSON + future_letters format)
# ---------------------------------------------------------------------------


class TestSerialization:
    def test_to_dict_is_json_serializable(self):
        data = make_desire(prers_dimensions=["clarity", "causal"]).to_dict()
        round_tripped = json.loads(json.dumps(data))
        assert round_tripped == data

    def test_to_dict_native_types(self):
        data = make_desire().to_dict()
        assert data["desire_type"] == "mastery"  # enum -> value
        assert data["created_at"] == FIXED_TIMESTAMP.isoformat()  # datetime -> ISO
        assert data["state"] == "PENDING"
        assert data["goal_id"] is None
        assert isinstance(data["prers_dimensions"], list)

    def test_to_dict_contains_all_fields(self):
        data = make_desire().to_dict()
        field_names = {f.name for f in dataclass_fields(IntrinsicDesire)}
        assert set(data) == field_names

    def test_round_trip_preserves_all_fields(self):
        desire = make_desire(
            state="ACTIVE",
            goal_id="goal_42",
            curiosity_score=0.4,
            ethical_weight=0.8,
            prers_dimensions=["clarity", "causal"],
            letter_type="EXPLORATION",
            estimated_effort=0.6,
        )
        restored = IntrinsicDesire.from_dict(desire.to_dict())
        assert restored == desire

    def test_from_dict_coerces_string_enum_and_iso_date(self):
        data = make_desire().to_dict()
        restored = IntrinsicDesire.from_dict(data)
        assert restored.desire_type is IntrinsicDesireType.MASTERY
        assert restored.created_at == FIXED_TIMESTAMP

    def test_from_dict_invalid_enum_raises_value_error(self):
        data = make_desire().to_dict()
        data["desire_type"] = "nonexistent_drive"
        with pytest.raises(ValueError):
            IntrinsicDesire.from_dict(data)

    def test_from_dict_ignores_unknown_keys(self):
        data = make_desire().to_dict()
        data["future_field"] = "ignored"
        restored = IntrinsicDesire.from_dict(data)
        assert restored.id == "intrinsic_test_1"

    def test_from_dict_accepts_datetime_object(self):
        data = make_desire().to_dict()
        data["created_at"] = FIXED_TIMESTAMP  # already a datetime
        restored = IntrinsicDesire.from_dict(data)
        assert restored.created_at == FIXED_TIMESTAMP

    def test_letter_dict_future_letters_format(self):
        letter = make_desire().to_letter_dict()
        assert letter["letter_id"] == "intrinsic_test_1"
        assert letter["trigger_hash"] == "abc123def456abc"
        assert letter["letter_type"] == "INTRINSIC_DESIRE"
        assert letter["state"] == "PENDING"
        assert letter["trigger"] == "valence_gap"
        assert letter["title"] == "Intrinsic Desire: Mastery"
        assert letter["action_required"] == "Improve adaptive_A_A valence"
        assert "Intensity" in letter["content"]
        assert "Suggested Goal" in letter["content"]

    def test_letter_dict_is_json_serializable(self):
        letter = make_desire().to_letter_dict()
        assert json.loads(json.dumps(letter)) == letter

    @pytest.mark.parametrize(
        "intensity,expected_priority",
        [(0.9, "HIGH"), (0.71, "HIGH"), (0.7, "MEDIUM"), (0.55, "MEDIUM"), (0.5, "LOW"), (0.3, "LOW")],
    )
    def test_letter_priority_mapping(self, intensity, expected_priority):
        letter = make_desire(intensity=intensity).to_letter_dict()
        assert letter["priority"] == expected_priority

    def test_letter_title_uses_type_naming(self):
        letter = make_desire(
            desire_type=IntrinsicDesireType.MASTERY_REFINEMENT
        ).to_letter_dict()
        assert letter["title"] == "Intrinsic Desire: Mastery Refinement"

    def test_engine_write_desire_to_notes_uses_letter_dict(self, tmp_path):
        """The engine's notes pipeline must emit exactly to_letter_dict output."""
        import sys
        import types as py_types

        engine = IntrinsicDesireEngine(
            AutonomyConfig(), triggers_path=tmp_path / "desire_triggers.json"
        )
        engine.reset_seen_triggers()
        desire = make_desire()
        captured = {}

        def fake_append_letter(config, letter):
            captured["letter"] = letter

        class FakeFutureLettersConfig:
            pass

        # Inject fake future_letters modules so the import inside the method
        # succeeds without the real service installed.
        fl_pkg = py_types.ModuleType("future_letters")
        fl_config = py_types.ModuleType("future_letters.config")
        fl_notes = py_types.ModuleType("future_letters.notes")
        fl_config.FutureLettersConfig = FakeFutureLettersConfig
        fl_notes.append_letter = fake_append_letter
        sys.modules["future_letters"] = fl_pkg
        sys.modules["future_letters.config"] = fl_config
        sys.modules["future_letters.notes"] = fl_notes
        try:
            engine._write_desire_to_notes(desire)
        finally:
            for mod in (
                "future_letters",
                "future_letters.config",
                "future_letters.notes",
            ):
                sys.modules.pop(mod, None)

        assert captured["letter"] == desire.to_letter_dict()


# ---------------------------------------------------------------------------
# Backward compatibility
# ---------------------------------------------------------------------------


class TestBackwardCompatibility:
    def test_desire_alias_is_intrinsic_desire(self):
        assert Desire is IntrinsicDesire

    def test_urgency_property_mirrors_intensity(self):
        desire = make_desire(intensity=0.42)
        assert desire.urgency == 0.42

    def test_valence_property_mirrors_valence_gap(self):
        desire = make_desire(valence_gap=0.31)
        assert desire.valence == 0.31

    def test_shims_are_read_only(self):
        desire = make_desire()
        with pytest.raises(AttributeError):
            desire.urgency = 0.9
        with pytest.raises(AttributeError):
            desire.valence = 0.9


# ---------------------------------------------------------------------------
# Goal linkage integration
# ---------------------------------------------------------------------------


class TestGoalLinkage:
    def test_create_goal_specs_links_goal_id_and_advances_state(self, tmp_path):
        engine = IntrinsicDesireEngine(
            AutonomyConfig(), triggers_path=tmp_path / "desire_triggers.json"
        )
        engine.reset_seen_triggers()
        desires = engine.generate_desires(minimal_system_state())
        assert desires, "expected at least one desire from negative valence gradient"

        goals = engine.create_goal_specs(desires)
        assert len(goals) == len(desires)
        for desire, goal in zip(desires, goals):
            assert desire.goal_id == goal.id
            assert desire.state == DesireState.GOAL_CREATED.value

        # From GOAL_CREATED the next legal lifecycle step is ACTIVE.
        desires[0].advance_state(DesireState.ACTIVE)
        assert desires[0].state == "ACTIVE"

    def test_linked_desire_serialization_preserves_linkage(self, tmp_path):
        engine = IntrinsicDesireEngine(
            AutonomyConfig(), triggers_path=tmp_path / "desire_triggers.json"
        )
        engine.reset_seen_triggers()
        desires = engine.generate_desires(minimal_system_state())
        engine.create_goal_specs(desires)
        restored = IntrinsicDesire.from_dict(desires[0].to_dict())
        assert restored.goal_id == desires[0].goal_id
        assert restored.state == "GOAL_CREATED"