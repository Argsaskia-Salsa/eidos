"""
Goal Types — Phase 3.2.7 unit tests (plan §2, subtasks 3.2.1–3.2.6).

Covers:
- GoalPriority enum (values LOW=1, MEDIUM=2, HIGH=3, CRITICAL=4)
- GoalSpec extensions in eidos_shared.types (trigger_hash, valence,
  prers_dimensions, estimated_effort, success_criteria, source, created_at)
- SystemState.meaning_stats field (epistemic-goal trigger input)
- Goal dataclass in autonomy_core.goal (plan 3.2.2: NOT shared types)
- GoalStatus / GoalEvaluation / CouplingState / Decision — canonical location
  autonomy_core.goal_monitor per plan; drift-compatibility with the
  eidos_shared.types copies (agenda.py types against the shared copies).
"""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from eidos_shared import types as shared_types
from eidos_shared.types import GoalPriority, GoalSpec, StressSource, SystemState

from autonomy_core.goal import Goal
from autonomy_core.goal_monitor import (
    CouplingState,
    Decision,
    GoalEvaluation,
    GoalStatus,
)

# ============================================================================
# HELPERS
# ============================================================================


def make_state(**overrides) -> SystemState:
    base = dict(
        timestamp=datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.6,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="adaptive_A_A",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={"strategic_A_W": 0.1, "ethical_A_O": 0.2},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        prer11_activation=0.0,  # GAP1-P0-2: isolate non-PRER-11 branches
    )
    base.update(overrides)
    return SystemState(**base)


def make_spec(**overrides) -> GoalSpec:
    base = dict(
        id="spec_test",
        letter_type="strategic_perturbation",
        description="test spec",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-11", "PRER-7"],
        estimated_effort=0.5,
        success_criteria="formation rate > 0.5/hr",
        source="atrophy",
        trigger_hash="0123456789abcdef",
        created_at=datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )
    base.update(overrides)
    return GoalSpec(**base)


def make_goal(**overrides) -> Goal:
    base = dict(
        id="goal_test",
        description="test goal",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-11"],
        estimated_effort=0.4,
        success_criteria="formation rate > 0.5/hr",
        source="atrophy",
    )
    base.update(overrides)
    return Goal(**base)


# ============================================================================
# GoalPriority (plan 3.2.1)
# ============================================================================


class TestGoalPriority:
    def test_values_match_coupling_architecture(self):
        assert GoalPriority.LOW.value == 1
        assert GoalPriority.MEDIUM.value == 2
        assert GoalPriority.HIGH.value == 3
        assert GoalPriority.CRITICAL.value == 4

    def test_exactly_four_members(self):
        assert len(list(GoalPriority)) == 4

    def test_member_names(self):
        assert {m.name for m in GoalPriority} == {"LOW", "MEDIUM", "HIGH", "CRITICAL"}

    def test_ordering_by_value(self):
        # GoalPriority is a plain Enum — ordering is via .value
        order = [GoalPriority.LOW, GoalPriority.MEDIUM, GoalPriority.HIGH, GoalPriority.CRITICAL]
        assert [m.value for m in order] == sorted(m.value for m in order)
        assert GoalPriority.LOW.value < GoalPriority.MEDIUM.value < GoalPriority.HIGH.value < GoalPriority.CRITICAL.value

    def test_construction_from_int(self):
        assert GoalPriority(3) is GoalPriority.HIGH
        assert GoalPriority(1) is GoalPriority.LOW

    def test_invalid_value_raises(self):
        with pytest.raises(ValueError):
            GoalPriority(99)

    def test_all_values_unique(self):
        values = [m.value for m in GoalPriority]
        assert len(values) == len(set(values))


# ============================================================================
# GoalSpec (plan 3.2.3)
# ============================================================================


class TestGoalSpec:
    def test_has_all_plan_323_fields(self):
        names = {f.name for f in dataclasses.fields(GoalSpec)}
        assert names == {
            "id",
            "letter_type",
            "description",
            "motive",
            "priority",
            "valence",
            "prers_dimensions",
            "estimated_effort",
            "success_criteria",
            "source",
            "trigger_hash",
            "created_at",
        }

    def test_construct_with_all_fields(self):
        spec = make_spec()
        assert spec.id == "spec_test"
        assert spec.trigger_hash == "0123456789abcdef"
        assert spec.created_at.tzinfo is not None

    def test_asdict_roundtrip(self):
        spec = make_spec()
        restored = GoalSpec(**dataclasses.asdict(spec))
        assert restored == spec

    @pytest.mark.parametrize("valence", ["growth", "protection", "maintenance"])
    def test_valence_accepts_plan_values(self, valence):
        spec = make_spec(valence=valence)
        assert spec.valence == valence

    def test_trigger_hash_is_str(self):
        assert isinstance(make_spec().trigger_hash, str)

    def test_created_at_is_datetime(self):
        assert isinstance(make_spec().created_at, datetime)

    def test_priority_is_goal_priority_enum(self):
        assert isinstance(make_spec().priority, GoalPriority)

    def test_equality_and_inequality(self):
        assert make_spec() == make_spec()
        assert make_spec(id="other") != make_spec()


# ============================================================================
# SystemState.meaning_stats (plan 3.2.4)
# ============================================================================


class TestSystemStateMeaningStats:
    def test_field_exists_on_system_state(self):
        names = {f.name for f in dataclasses.fields(SystemState)}
        assert "meaning_stats" in names

    def test_default_none_normalized_to_empty_dict(self):
        state = make_state()  # meaning_stats not passed
        assert state.meaning_stats == {}
        assert isinstance(state.meaning_stats, dict)

    def test_explicit_dict_preserved(self):
        state = make_state(meaning_stats={"total_meanings": 5, "episodes_processed": 2})
        assert state.meaning_stats["total_meanings"] == 5
        assert state.meaning_stats["episodes_processed"] == 2

    def test_mutable_after_construction(self):
        state = make_state()
        state.meaning_stats["total_meanings"] = 1
        assert state.meaning_stats == {"total_meanings": 1}

    def test_asdict_roundtrip_preserves_meaning_stats(self):
        state = make_state(meaning_stats={"total_meanings": 3})
        restored = SystemState(**dataclasses.asdict(state))
        assert restored.meaning_stats == {"total_meanings": 3}
        assert restored == state

    def test_epistemic_read_pattern_defaults_to_zero(self):
        # The epistemic goal trigger reads these keys with .get(..., 0).
        state = make_state()
        assert state.meaning_stats.get("total_meanings", 0) == 0
        assert state.meaning_stats.get("episodes_processed", 0) == 0

    def test_full_phase2_construction_still_works(self):
        # Dataclass compatibility: Phase 2 fields unaffected by the extension.
        state = make_state()
        assert state.valence == 0.2
        assert state.leading_motive == "adaptive_A_A"
        # GAP1-P0-2: the dataclass default moved 0.0 → 1.0 (coupling-arch
        # baseline); make_state opts out explicitly, override preserved.
        assert state.prer11_activation == 0.0
        assert state.curiosity_drive == 0.3


# ============================================================================
# Goal dataclass (plan 3.2.2 — in autonomy_core.goal, NOT shared types)
# ============================================================================


class TestGoalDataclass:
    def test_fields_match_plan_322(self):
        names = [f.name for f in dataclasses.fields(Goal)]
        assert names == [
            "id",
            "description",
            "motive",
            "priority",
            "valence",
            "prers_dimensions",
            "estimated_effort",
            "success_criteria",
            "source",
            "timestamp",
        ]

    def test_lives_in_autonomy_core_goal(self):
        assert Goal.__module__ == "autonomy_core.goal"

    def test_not_in_shared_types(self):
        assert not hasattr(shared_types, "Goal")

    def test_timestamp_defaults_to_tz_aware_utc_now(self):
        goal = make_goal()
        assert goal.timestamp.tzinfo is not None
        assert abs(goal.timestamp - datetime.now(UTC)) < timedelta(seconds=5)

    def test_explicit_timestamp_preserved(self):
        ts = datetime(2026, 1, 1, tzinfo=UTC)
        goal = make_goal(timestamp=ts)
        assert goal.timestamp == ts

    def test_asdict_roundtrip(self):
        goal = make_goal()
        restored = Goal(**dataclasses.asdict(goal))
        assert restored == goal

    def test_construction_with_all_fields(self):
        goal = make_goal(
            id="g1",
            description="d",
            motive="ethical_A_O",
            priority=GoalPriority.CRITICAL,
            valence="protection",
            prers_dimensions=["PRER-2", "PRER-6"],
            estimated_effort=0.7,
            success_criteria="c",
            source="self_diagnostic",
        )
        assert goal.priority is GoalPriority.CRITICAL
        assert goal.prers_dimensions == ["PRER-2", "PRER-6"]

    def test_equality_and_inequality(self):
        ts = datetime(2026, 1, 1, tzinfo=UTC)
        assert make_goal(timestamp=ts) == make_goal(timestamp=ts)
        assert make_goal(id="other", timestamp=ts) != make_goal(timestamp=ts)


# ============================================================================
# Goal monitor types — canonical location autonomy_core.goal_monitor (plan 3.2.5/3.2.6)
# ============================================================================


class TestGoalMonitorTypes:
    def test_goal_status_members(self):
        assert {m.name for m in GoalStatus} == {
            "ACTIVE",
            "PROGRESSING",
            "STALLED",
            "COMPLETED",
            "ABANDONED",
            "MODIFIED",
        }

    def test_goal_status_values(self):
        assert GoalStatus.ACTIVE.value == "active"
        assert GoalStatus.PROGRESSING.value == "progressing"
        assert GoalStatus.STALLED.value == "stalled"
        assert GoalStatus.COMPLETED.value == "completed"
        assert GoalStatus.ABANDONED.value == "abandoned"
        assert GoalStatus.MODIFIED.value == "modified"

    def test_goal_status_is_str_enum(self):
        assert isinstance(GoalStatus.ACTIVE, str)
        assert GoalStatus("active") is GoalStatus.ACTIVE

    def test_goal_evaluation_fields(self):
        names = {f.name for f in dataclasses.fields(GoalEvaluation)}
        assert names == {
            "goal_id",
            "status",
            "progress_score",
            "coupling_indicators",
            "recommendation",
            "rationale",
            "valence_change",
            "timestamp",
        }

    def test_goal_evaluation_timestamp_defaults_tz_aware(self):
        ev = GoalEvaluation(
            goal_id="g1",
            status=GoalStatus.ACTIVE,
            progress_score=0.5,
            coupling_indicators={"A_W": 0.1},
            recommendation="continue",
            rationale="r",
            valence_change=0.0,
        )
        assert ev.timestamp.tzinfo is not None

    def test_coupling_state_defaults(self):
        cs = CouplingState()
        assert cs.formation_rate == 1.0
        assert cs.strategic_A_W_valence == 0.0
        assert cs.ethical_A_O_valence == 0.0
        assert cs.adaptive_A_A_valence == 0.0
        assert cs.pattern_A_W_valence == 0.0
        assert cs.exploratory_A_W_valence == 0.0
        assert cs.A_W_prediction_error == 0.0
        assert cs.A_O_prediction_error == 0.0
        assert cs.A_A_signature_drift == 0.0
        assert cs.leading_motive == "adaptive_A_A"

    def test_coupling_state_construction(self):
        cs = CouplingState(formation_rate=0.4, leading_motive="strategic_A_W")
        assert cs.formation_rate == 0.4
        assert cs.leading_motive == "strategic_A_W"

    def test_decision_defaults(self):
        d = Decision(action="continue", reason="on track")
        assert d.suggested_modification is None

    def test_decision_construction(self):
        d = Decision(action="modify", reason="shift", suggested_modification="re-scope")
        assert d.action == "modify"
        assert d.suggested_modification == "re-scope"


# ============================================================================
# Drift-compatibility: goal_monitor copies vs eidos_shared.types copies
# (agenda.py and future-letters type against the shared copies; the two
#  definitions must stay structurally compatible — duck typing.)
# ============================================================================


class TestMonitorTypesSharedCompat:
    def test_coupling_state_fields_match_shared(self):
        monitor_fields = {f.name for f in dataclasses.fields(CouplingState)}
        shared_fields = {f.name for f in dataclasses.fields(shared_types.CouplingState)}
        assert monitor_fields == shared_fields

    def test_goal_evaluation_fields_match_shared(self):
        monitor_fields = {f.name for f in dataclasses.fields(GoalEvaluation)}
        shared_fields = {f.name for f in dataclasses.fields(shared_types.GoalEvaluation)}
        assert monitor_fields == shared_fields

    def test_decision_fields_match_shared(self):
        monitor_fields = {f.name for f in dataclasses.fields(Decision)}
        shared_fields = {f.name for f in dataclasses.fields(shared_types.Decision)}
        assert monitor_fields == shared_fields

    def test_goal_status_members_match_shared(self):
        monitor_map = {m.name: m.value for m in GoalStatus}
        shared_map = {m.name: m.value for m in shared_types.GoalStatus}
        assert monitor_map == shared_map
