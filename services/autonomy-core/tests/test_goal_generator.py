"""
Autonomous Goal Generator — Phase 3.3.7 unit tests (plan §3, subtasks 3.3.1–3.3.6).

Covers ALL 12 goal sources of plan §3.3.2 plus:
- priority ordering, deduplication via used_sources
- trigger_hash SHA256 determinism + letter_type mapping (create_goal_specs)
- _create_valence_recovery_goal motive-specific configs
- create_goal(spec) (FL-002 Variant V), update_goal_state lifecycle stub
- generation_history tracking + get_generation_stats

Test isolation: fixtures set ``intrinsic_desires_processed = True`` by default
so the intrinsic-desires branch never touches the real notes.md (handoff
audit gap #5 from t_af421350). Intrinsic tests monkeypatch
``future_letters.notes`` at the module attribute (goal.py imports inside the
function at call time, so patching works).
"""

import hashlib
import json
from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, GoalSpec, StressSource, SystemState

from autonomy_core.goal import (
    AutonomousGoalGenerator,
    Goal,
    _active_goals,
    _create_valence_recovery_goal,
    create_goal_generator,
    generate_goals_from_state,
)
from autonomy_core.teleological_config import get_prers_mapping

# ============================================================================
# HELPERS / FIXTURES
# ============================================================================


def make_state(**overrides) -> SystemState:
    """Realistic SystemState with the intrinsic-desires branch isolated."""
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
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        # GAP1-P0-2: prer11_activation default moved 0.0 → 1.0 (coupling-arch
        # baseline). Fixtures that isolate other branches opt out explicitly;
        # PRER-11 tests pass an override.
        prer11_activation=0.0,
    )
    base.update(overrides)
    state = SystemState(**base)
    # Isolate from the real notes.md unless a test explicitly exercises it.
    state.intrinsic_desires_processed = True
    return state


def make_plain_state(**overrides) -> SystemState:
    """SystemState WITHOUT the intrinsic flag (default getattr -> False)."""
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
        valence_gradients={},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        prer11_activation=0.0,  # GAP1-P0-2: see make_state
    )
    base.update(overrides)
    return SystemState(**base)


def make_letter(**overrides) -> dict:
    base = dict(
        letter_type="INTRINSIC_DESIRE",
        state="PENDING",
        trigger="",
        letter_id="L1",
        suggested_goal="",
        action_required="",
        related_motive="",
    )
    base.update(overrides)
    return base


@pytest.fixture
def intrinsic_env(monkeypatch):
    """Patch future_letters.notes so the intrinsic branch never touches disk."""
    letters: list[dict] = []
    updates: list[dict] = []

    def fake_parse(content=None, config=None):
        return list(letters)

    def fake_update(config, letter_id, new_state, **extra):
        updates.append({"letter_id": letter_id, "new_state": new_state, **extra})
        return True

    monkeypatch.setattr("future_letters.notes.parse_letters", fake_parse)
    monkeypatch.setattr("future_letters.notes.update_letter_state", fake_update)
    return letters, updates


def crisis_state() -> SystemState:
    """Multiple simultaneous triggers: critical atrophy + self-diagnostic +
    error pressure + two negative valences + epistemic."""
    return make_state(
        coupling_formation_rate=0.05,
        ethical_A_O_idle_hours=13.0,
        prediction_error_rate=0.3,
        valence_gradients={"strategic_A_W": -0.5, "ethical_A_O": -0.45},
    )


# ============================================================================
# Source 1: Critical atrophy (formation < 0.1/hr) — CRITICAL
# ============================================================================


class TestCriticalAtrophy:
    def test_below_critical_generates_critical_rescue(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.05))
        rescue = [g for g in goals if g.source == "atrophy"]
        assert len(rescue) == 1
        assert rescue[0].priority == GoalPriority.CRITICAL

    def test_at_critical_boundary_falls_to_warning(self):
        # 0.1 is NOT < CRITICAL_ATROPHY_RATE (exclusive) but IS < warning rate:
        # exactly one atrophy goal, HIGH (not CRITICAL).
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.1))
        atrophy = [g for g in goals if g.source == "atrophy"]
        assert len(atrophy) == 1
        assert atrophy[0].priority == GoalPriority.HIGH

    def test_just_below_critical_fires(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.099))
        assert any(g.source == "atrophy" for g in goals)

    def test_critical_rescue_fields(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.05))
        rescue = next(g for g in goals if g.source == "atrophy")
        assert rescue.id.startswith("critical_topology_rescue_")
        assert rescue.motive == "strategic_A_W"
        assert rescue.valence == "growth"
        assert rescue.estimated_effort == 0.8
        assert "1.0/hr" in rescue.success_criteria


# ============================================================================
# Source 2: Atrophy warning (formation < 0.5/hr) — HIGH
# ============================================================================


class TestAtrophyWarning:
    def test_between_thresholds_generates_high_warning(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.3))
        atrophy = [g for g in goals if g.source == "atrophy"]
        assert len(atrophy) == 1
        assert atrophy[0].priority == GoalPriority.HIGH

    def test_at_warning_boundary_no_goal(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.5))
        assert not any(g.source == "atrophy" for g in goals)

    def test_critical_suppresses_warning(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.05))
        atrophy = [g for g in goals if g.source == "atrophy"]
        assert len(atrophy) == 1
        assert atrophy[0].priority == GoalPriority.CRITICAL

    def test_warning_fields(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.3))
        warning = next(g for g in goals if g.source == "atrophy")
        assert warning.id.startswith("atrophy_synthetic_perturbation_")
        assert warning.estimated_effort == 0.5


# ============================================================================
# Sources 3+4: Ethical idle (6-12h) / critical idle (>12h) hard override
# ============================================================================


class TestEthicalIdle:
    def test_idle_above_six_generates_ethical_idle(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=8.0))
        assert len(goals) == 1
        g = goals[0]
        assert g.source == "ethical_idle"
        assert g.priority == GoalPriority.HIGH
        assert g.motive == "ethical_A_O"
        assert g.valence == "protection"

    def test_idle_at_six_boundary_no_goal(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=6.0))
        assert goals == []

    def test_idle_just_above_six_fires(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=6.1))
        assert any(g.source == "ethical_idle" for g in goals)

    def test_idle_at_twelve_still_regular_ethical_idle(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=12.0))
        assert len(goals) == 1 and goals[0].source == "ethical_idle"

    def test_idle_above_twelve_generates_self_diagnostic_only(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=13.0))
        assert len(goals) == 1
        assert goals[0].source == "self_diagnostic"
        assert goals[0].priority == GoalPriority.CRITICAL

    def test_ethical_idle_prers_from_mapping(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=8.0))
        assert goals[0].prers_dimensions == get_prers_mapping()["ethical_idle"]

    def test_self_diagnostic_prers_from_mapping(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=13.0))
        assert goals[0].prers_dimensions == get_prers_mapping()["self_diagnostic"]


class TestSelfDiagnosticOverride:
    def test_override_removes_existing_ethical_idle_goals(self):
        state = make_state(ethical_A_O_idle_hours=13.0)
        ethical_idle = Goal(
            id="old_ei", description="d", motive="ethical_A_O",
            priority=GoalPriority.HIGH, valence="protection", prers_dimensions=[],
            estimated_effort=0.3, success_criteria="c", source="ethical_idle",
        )
        other = Goal(
            id="keep", description="d", motive="strategic_A_W",
            priority=GoalPriority.HIGH, valence="growth", prers_dimensions=[],
            estimated_effort=0.3, success_criteria="c", source="atrophy",
        )
        state.active_goals = [ethical_idle, other]
        goals = generate_goals_from_state(state)
        assert any(g.source == "self_diagnostic" for g in goals)
        assert [g.id for g in state.active_goals] == ["keep"]

    def test_override_without_active_goals_attribute_no_crash(self):
        state = make_plain_state(ethical_A_O_idle_hours=13.0)
        assert not hasattr(state, "active_goals")
        goals = generate_goals_from_state(state)
        assert any(g.source == "self_diagnostic" for g in goals)
        assert not hasattr(state, "active_goals")  # mutation guarded by hasattr

    def test_self_diagnostic_fields(self):
        goals = generate_goals_from_state(make_state(ethical_A_O_idle_hours=13.0))
        g = goals[0]
        assert g.id.startswith("self_diagnostic_")
        assert g.motive == "ethical_A_O"
        assert g.valence == "protection"
        assert g.estimated_effort == 0.4


# ============================================================================
# Source 5: High prediction error (> 0.25) — HIGH
# ============================================================================


class TestErrorPressure:
    def test_error_above_threshold(self):
        goals = generate_goals_from_state(make_state(prediction_error_rate=0.3))
        err = [g for g in goals if g.source == "error_pressure"]
        assert len(err) == 1
        assert err[0].priority == GoalPriority.HIGH

    def test_error_at_boundary_no_goal(self):
        goals = generate_goals_from_state(make_state(prediction_error_rate=0.25))
        assert not any(g.source == "error_pressure" for g in goals)

    def test_error_just_above_fires(self):
        goals = generate_goals_from_state(make_state(prediction_error_rate=0.26))
        assert any(g.source == "error_pressure" for g in goals)

    def test_error_pressure_fields(self):
        goals = generate_goals_from_state(make_state(prediction_error_rate=0.3))
        g = next(g for g in goals if g.source == "error_pressure")
        assert g.id.startswith("strategic_recalibration_")
        assert g.motive == "strategic_A_W"


# ============================================================================
# Source 6: Negative valence per motive — HIGH/MEDIUM
# ============================================================================


class TestNegativeValence:
    def test_recovery_high_below_minus_04(self):
        goal = _create_valence_recovery_goal("strategic_A_W", -0.5, make_state())
        assert goal.priority == GoalPriority.HIGH

    def test_recovery_medium_above_minus_04(self):
        goal = _create_valence_recovery_goal("adaptive_A_A", -0.35, make_state())
        assert goal.priority == GoalPriority.MEDIUM

    def test_valence_above_threshold_no_goal(self):
        goals = generate_goals_from_state(
            make_state(valence_gradients={"ethical_A_O": -0.2})
        )
        assert not any(g.source == "valence" for g in goals)

    def test_multiple_negative_motives_one_goal_each(self):
        goals = generate_goals_from_state(
            make_state(
                valence_gradients={"strategic_A_W": -0.5, "ethical_A_O": -0.45}
            )
        )
        valence_goals = [g for g in goals if g.source == "valence"]
        assert len(valence_goals) == 2
        assert {g.motive for g in valence_goals} == {"strategic_A_W", "ethical_A_O"}

    def test_valence_goal_source_and_id(self):
        goals = generate_goals_from_state(
            make_state(valence_gradients={"strategic_A_W": -0.5})
        )
        g = next(g for g in goals if g.source == "valence")
        assert g.id.startswith("valence_recovery_strategic_A_W_")
        assert g.valence == "growth"

    @pytest.mark.parametrize(
        "motive,prers,effort",
        [
            ("strategic_A_W", ["PRER-7", "PRER-8", "PRER-11"], 0.4),
            ("ethical_A_O", ["PRER-2", "PRER-6", "PRER-9"], 0.5),
            ("adaptive_A_A", ["PRER-1", "PRER-3", "PRER-4", "PRER-11"], 0.3),
            ("pattern_A_W", ["PRER-8"], 0.2),
            ("exploratory_A_W", ["PRER-9", "PRER-10"], 0.3),
        ],
    )
    def test_motive_specific_configs(self, motive, prers, effort):
        goal = _create_valence_recovery_goal(motive, -0.5, make_state())
        assert goal.prers_dimensions == prers
        assert goal.estimated_effort == effort
        assert goal.id.startswith(f"valence_recovery_{motive}_")
        assert goal.description.lower().startswith(motive.lower())
        assert goal.motive == motive
        assert goal.source == "valence"

    def test_unknown_motive_generic_config(self):
        goal = _create_valence_recovery_goal("mystery_X", -0.5, make_state())
        assert goal.prers_dimensions == ["PRER-11"]
        assert goal.estimated_effort == 0.3
        assert "generic recovery" in goal.description
        assert goal.priority == GoalPriority.HIGH  # -0.5 < -0.4


# ============================================================================
# Source 7: PRER-11 continual learning (activation > baseline 0.5) — MEDIUM
# ============================================================================


class TestPrer11:
    def test_activation_above_baseline_generates_medium(self):
        goals = generate_goals_from_state(make_state(prer11_activation=0.8))
        g = [x for x in goals if x.source == "prer11"]
        assert len(g) == 1
        assert g[0].priority == GoalPriority.MEDIUM

    def test_activation_at_baseline_no_goal(self):
        goals = generate_goals_from_state(make_state(prer11_activation=0.5))
        assert not any(g.source == "prer11" for g in goals)

    def test_active_prer11_goal_suppresses(self):
        state = make_state(prer11_activation=0.8)
        active = Goal(
            id="p1", description="d", motive="adaptive_A_A",
            priority=GoalPriority.MEDIUM, valence="growth", prers_dimensions=[],
            estimated_effort=0.3, success_criteria="c", source="prer11",
        )
        state.active_goals = [active]
        goals = generate_goals_from_state(state)
        assert not any(g.source == "prer11" for g in goals)

    def test_prer11_prers_from_mapping(self):
        goals = generate_goals_from_state(make_state(prer11_activation=0.8))
        g = next(x for x in goals if x.source == "prer11")
        assert g.prers_dimensions == get_prers_mapping()["prer11"]


# ============================================================================
# Source 8: Epistemic goals (zero meanings + low formation + no active) — HIGH
# ============================================================================


class TestEpistemic:
    def test_fires_independent_of_prer11(self):
        # Regression for the mis-nested block: prer11_activation at default 0.0
        # must NOT suppress the epistemic trigger (plan §3.3.2 item 8).
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.5))
        assert any(g.source == "epistemic" for g in goals)
        assert not any(g.source == "prer11" for g in goals)

    def test_no_fire_when_meanings_exist(self):
        goals = generate_goals_from_state(
            make_state(coupling_formation_rate=0.5, meaning_stats={"total_meanings": 3})
        )
        assert not any(g.source == "epistemic" for g in goals)

    def test_no_fire_when_formation_high(self):
        goals = generate_goals_from_state(
            make_state(coupling_formation_rate=1.0)
        )
        assert not any(g.source == "epistemic" for g in goals)

    def test_no_fire_when_active_epistemic(self):
        state = make_state(coupling_formation_rate=0.5)
        active = Goal(
            id="e1", description="d", motive="adaptive_A_A",
            priority=GoalPriority.HIGH, valence="growth", prers_dimensions=[],
            estimated_effort=0.4, success_criteria="c", source="epistemic",
        )
        state.active_goals = [active]
        goals = generate_goals_from_state(state)
        assert not any(g.source == "epistemic" for g in goals)

    def test_description_mentions_episodes_processed(self):
        goals = generate_goals_from_state(
            make_state(
                coupling_formation_rate=0.5,
                meaning_stats={"episodes_processed": 7},
            )
        )
        g = next(x for x in goals if x.source == "epistemic")
        assert "7 episodes processed" in g.description

    def test_epistemic_fields(self):
        goals = generate_goals_from_state(make_state(coupling_formation_rate=0.5))
        g = next(x for x in goals if x.source == "epistemic")
        assert g.id.startswith("epistemic_exploration_")
        assert g.priority == GoalPriority.HIGH
        assert g.motive == "adaptive_A_A"
        assert g.valence == "growth"


# ============================================================================
# Source 9: Letter scheduled (Future-Letters integration) — MEDIUM
# ============================================================================


class TestLetterScheduled:
    def test_due_generates_medium(self):
        state = make_state()
        state.letter_schedule_due = True
        goals = generate_goals_from_state(state)
        g = [x for x in goals if x.source == "letter_scheduled"]
        assert len(g) == 1
        assert g[0].priority == GoalPriority.MEDIUM

    def test_not_due_no_goal(self):
        goals = generate_goals_from_state(make_state())
        assert not any(g.source == "letter_scheduled" for g in goals)

    def test_active_letter_scheduled_suppresses(self):
        state = make_state()
        state.letter_schedule_due = True
        active = Goal(
            id="ls1", description="d", motive="adaptive_A_A",
            priority=GoalPriority.MEDIUM, valence="growth", prers_dimensions=[],
            estimated_effort=0.2, success_criteria="c", source="letter_scheduled",
        )
        state.active_goals = [active]
        goals = generate_goals_from_state(state)
        assert not any(g.source == "letter_scheduled" for g in goals)


# ============================================================================
# Source 10: Verification report (after verification_completed) — HIGH
# ============================================================================


class TestVerificationReport:
    def test_completed_generates_high(self):
        goals = generate_goals_from_state(make_state(verification_completed=True))
        g = [x for x in goals if x.source == "verification_report"]
        assert len(g) == 1
        assert g[0].priority == GoalPriority.HIGH
        assert g[0].motive == "ethical_A_O"
        assert g[0].valence == "protection"

    def test_not_completed_no_goal(self):
        goals = generate_goals_from_state(make_state())
        assert not any(g.source == "verification_report" for g in goals)

    def test_active_verification_report_suppresses(self):
        state = make_state(verification_completed=True)
        active = Goal(
            id="v1", description="d", motive="ethical_A_O",
            priority=GoalPriority.HIGH, valence="protection", prers_dimensions=[],
            estimated_effort=0.3, success_criteria="c", source="verification_report",
        )
        state.active_goals = [active]
        goals = generate_goals_from_state(state)
        assert not any(g.source == "verification_report" for g in goals)


# ============================================================================
# Source 11: Meaning sharing (after meaning_extracted) — MEDIUM
# ============================================================================


class TestMeaningSharing:
    def test_extracted_generates_medium(self):
        goals = generate_goals_from_state(make_state(meaning_extracted=True))
        g = [x for x in goals if x.source == "meaning_sharing"]
        assert len(g) == 1
        assert g[0].priority == GoalPriority.MEDIUM
        assert g[0].id.startswith("meaning_sharing_")

    def test_not_extracted_no_goal(self):
        goals = generate_goals_from_state(make_state())
        assert not any(g.source == "meaning_sharing" for g in goals)


# ============================================================================
# Source 12: Intrinsic desires (notes.md INTRINSIC_DESIRE letters) — varies
# ============================================================================


class TestIntrinsicDesires:
    @pytest.mark.parametrize(
        "trigger,desire_motive,priority",
        [
            ("valence_gap detected", "strategic_A_W", GoalPriority.HIGH),
            ("stagnation in formation", "strategic_A_W", GoalPriority.HIGH),
            ("meaning_gap in store", "adaptive_A_A", GoalPriority.MEDIUM),
            ("meaning_sparse episodes", "adaptive_A_A", GoalPriority.MEDIUM),
            ("curiosity spike", "adaptive_A_A", GoalPriority.MEDIUM),
            ("exploration drive", "adaptive_A_A", GoalPriority.MEDIUM),
            ("low_formation rate", "adaptive_A_A", GoalPriority.MEDIUM),
            ("ethical duty signal", "ethical_A_O", GoalPriority.HIGH),
            ("refine the craft", "strategic_A_W", GoalPriority.LOW),
            ("mastery_refinement pass", "strategic_A_W", GoalPriority.LOW),
            ("unclassified impulse", "adaptive_A_A", GoalPriority.MEDIUM),
        ],
    )
    def test_trigger_maps_to_desire_type(self, intrinsic_env, trigger, desire_motive, priority):
        letters, _ = intrinsic_env
        letters.append(make_letter(trigger=trigger))
        state = make_plain_state()
        goals = generate_goals_from_state(state)
        intrinsic = [g for g in goals if g.source == "intrinsic_desire"]
        assert len(intrinsic) == 1
        assert intrinsic[0].motive == desire_motive
        assert intrinsic[0].priority == priority

    def test_motive_alignment_uses_related_motive(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(
            make_letter(trigger="motive_alignment shift", related_motive="pattern_A_W")
        )
        goals = generate_goals_from_state(make_plain_state())
        g = next(x for x in goals if x.source == "intrinsic_desire")
        assert g.motive == "pattern_A_W"
        assert g.priority == GoalPriority.HIGH

    def test_non_pending_letters_ignored(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(state="DELIVERED", trigger="curiosity"))
        goals = generate_goals_from_state(make_plain_state())
        assert not any(g.source == "intrinsic_desire" for g in goals)

    def test_non_intrinsic_letter_types_ignored(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(letter_type="LETTER", trigger="curiosity"))
        goals = generate_goals_from_state(make_plain_state())
        assert not any(g.source == "intrinsic_desire" for g in goals)

    def test_letters_marked_goal_created(self, intrinsic_env):
        letters, updates = intrinsic_env
        letters.append(make_letter(letter_id="L42", trigger="curiosity spike"))
        goals = generate_goals_from_state(make_plain_state())
        g = next(x for x in goals if x.source == "intrinsic_desire")
        assert len(updates) == 1
        assert updates[0]["letter_id"] == "L42"
        assert updates[0]["new_state"] == "GOAL_CREATED"
        assert updates[0]["goal_id"] == g.id
        assert letters[0]["goal_id"] == g.id
        assert letters[0]["state"] == "GOAL_CREATED"

    def test_processed_flag_set_after_handling(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(trigger="curiosity"))
        state = make_plain_state()
        assert not getattr(state, "intrinsic_desires_processed", False)
        generate_goals_from_state(state)
        assert state.intrinsic_desires_processed is True

    def test_no_letters_flag_not_set(self, intrinsic_env):
        # No pending desires: nothing handled, flag stays False (re-check
        # notes.md on the next generation — desires can appear later).
        state = make_plain_state()
        goals = generate_goals_from_state(state)
        assert goals == []
        assert not getattr(state, "intrinsic_desires_processed", False)

    def test_suggested_goal_fallback_chain(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(trigger="curiosity", suggested_goal="", action_required="Do X"))
        goals = generate_goals_from_state(make_plain_state())
        g = next(x for x in goals if x.source == "intrinsic_desire")
        assert g.description == "Do X"
        assert g.success_criteria == "Do X"

    def test_suggested_goal_preferred(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(
            make_letter(
                trigger="curiosity",
                suggested_goal="Explore sector 7",
                action_required="Do X",
            )
        )
        goals = generate_goals_from_state(make_plain_state())
        g = next(x for x in goals if x.source == "intrinsic_desire")
        assert g.description == "Explore sector 7"

    def test_intrinsic_goal_fields(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(trigger="curiosity"))
        goals = generate_goals_from_state(make_plain_state())
        g = next(x for x in goals if x.source == "intrinsic_desire")
        assert g.id.startswith("intrinsic_curiosity_")
        assert g.valence == "growth"
        assert g.estimated_effort == 0.3


# ============================================================================
# Priority ordering + deduplication
# ============================================================================


class TestPriorityOrderingAndDedup:
    def test_critical_first_sort(self):
        goals = generate_goals_from_state(crisis_state())
        values = [g.priority.value for g in goals]
        assert values == sorted(values, reverse=True)

    def test_crisis_state_source_coverage(self):
        goals = generate_goals_from_state(crisis_state())
        sources = {g.source for g in goals}
        assert sources == {
            "atrophy",
            "self_diagnostic",
            "error_pressure",
            "valence",
            "epistemic",
        }

    def test_deduplication_is_per_source_and_per_motive(self):
        # valence goals dedup per motive (used_sources key "valence_{motive}"),
        # so the crisis state legitimately yields 2 valence goals; every
        # (source, motive) pair must still be unique.
        goals = generate_goals_from_state(crisis_state())
        pairs = [(g.source, g.motive) for g in goals]
        assert len(pairs) == len(set(pairs))
        valence_goals = [g for g in goals if g.source == "valence"]
        assert len(valence_goals) == 2  # strategic_A_W + ethical_A_O
        others = [g.source for g in goals if g.source != "valence"]
        assert len(others) == len(set(others))

    def test_goal_ids_unique(self):
        goals = generate_goals_from_state(crisis_state())
        ids = [g.id for g in goals]
        assert len(ids) == len(set(ids))

    def test_repeated_calls_regenerate_independent_goals(self):
        state = crisis_state()
        first = generate_goals_from_state(state)
        second = generate_goals_from_state(state)
        assert {g.source for g in first} == {g.source for g in second}
        assert {g.id for g in first}.isdisjoint({g.id for g in second})


# ============================================================================
# _active_goals helper (gap #4 handoff audit)
# ============================================================================


class TestActiveGoalsHelper:
    def test_plain_state_returns_empty(self):
        assert _active_goals(make_plain_state()) == []

    def test_returns_attached_goals(self):
        state = make_state()
        g = Goal(
            id="x", description="d", motive="m", priority=GoalPriority.HIGH,
            valence="growth", prers_dimensions=[], estimated_effort=0.3,
            success_criteria="c", source="atrophy",
        )
        state.active_goals = [g]
        assert _active_goals(state) == [g]


# ============================================================================
# create_goal_specs — trigger_hash determinism + letter_type mapping (3.3.4)
# ============================================================================


EXPECTED_LETTER_TYPES = {
    "atrophy": "strategic_perturbation",
    "ethical_idle": "ethical_idle",
    "self_diagnostic": "self_diagnostic",
    "error_pressure": "error_pressure_report",
    "valence": "valence_recovery",
    "prer11": "prer11_exploration",
    "letter_scheduled": "scheduled",
    "verification_report": "verification_report",
    "meaning_sharing": "meaning_sharing",
    "epistemic": "epistemic_exploration",
}


class TestCreateGoalSpecs:
    @pytest.mark.parametrize(
        "kwargs,source",
        [
            ({"coupling_formation_rate": 0.05}, "atrophy"),
            ({"ethical_A_O_idle_hours": 8.0}, "ethical_idle"),
            ({"ethical_A_O_idle_hours": 13.0}, "self_diagnostic"),
            ({"prediction_error_rate": 0.3}, "error_pressure"),
            ({"valence_gradients": {"strategic_A_W": -0.5}}, "valence"),
            ({"prer11_activation": 0.8}, "prer11"),
            ({"coupling_formation_rate": 0.5}, "epistemic"),
            ({"verification_completed": True}, "verification_report"),
            ({"meaning_extracted": True}, "meaning_sharing"),
        ],
    )
    def test_letter_type_mapping(self, kwargs, source):
        state = make_state(**kwargs)
        if source == "letter_scheduled":
            state.letter_schedule_due = True
        specs = AutonomousGoalGenerator().create_goal_specs(state)
        by_source = {s.source: s for s in specs}
        assert source in by_source
        assert by_source[source].letter_type == EXPECTED_LETTER_TYPES[source]

    def test_letter_scheduled_mapping(self):
        state = make_state()
        state.letter_schedule_due = True
        specs = AutonomousGoalGenerator().create_goal_specs(state)
        s = next(x for x in specs if x.source == "letter_scheduled")
        assert s.letter_type == "scheduled"

    def test_intrinsic_desire_mapping(self, intrinsic_env):
        letters, _ = intrinsic_env
        letters.append(make_letter(trigger="curiosity"))
        specs = AutonomousGoalGenerator().create_goal_specs(make_plain_state())
        s = next(x for x in specs if x.source == "intrinsic_desire")
        assert s.letter_type == "intrinsic_desire"

    def test_spec_fields_mirror_goal(self):
        state = make_state(coupling_formation_rate=0.05)
        gen = AutonomousGoalGenerator()
        goals = generate_goals_from_state(state)
        specs = gen.create_goal_specs(state)
        assert len(specs) == len(goals)
        for spec in specs:
            assert spec.id.startswith("spec_")
            assert spec.description
            assert isinstance(spec.priority, GoalPriority)
            assert isinstance(spec.created_at, datetime)
            assert spec.created_at.tzinfo is not None

    def test_trigger_hash_is_16_hex_chars(self):
        specs = AutonomousGoalGenerator().create_goal_specs(crisis_state())
        for s in specs:
            assert len(s.trigger_hash) == 16
            int(s.trigger_hash, 16)  # valid hex

    def test_trigger_hash_deterministic_same_state(self):
        state = crisis_state()
        h1 = {s.source: s.trigger_hash for s in AutonomousGoalGenerator().create_goal_specs(state)}
        h2 = {s.source: s.trigger_hash for s in AutonomousGoalGenerator().create_goal_specs(state)}
        assert h1 == h2

    def test_trigger_hash_differs_across_states(self):
        h1 = {
            s.source: s.trigger_hash
            for s in AutonomousGoalGenerator().create_goal_specs(
                make_state(coupling_formation_rate=0.05)
            )
        }
        h2 = {
            s.source: s.trigger_hash
            for s in AutonomousGoalGenerator().create_goal_specs(
                make_state(coupling_formation_rate=0.3)
            )
        }
        assert h1["atrophy"] != h2["atrophy"]

    def test_trigger_hash_is_sha256_prefix_of_trigger_data(self):
        # Recompute the expected hash from the documented trigger_data shape.
        state = make_state(coupling_formation_rate=0.05)
        specs = AutonomousGoalGenerator().create_goal_specs(state)
        goal = next(g for g in generate_goals_from_state(state) if g.source == "atrophy")
        trigger_data = {
            "source": goal.source,
            "motive": goal.motive,
            "priority": goal.priority.name,
            "formation_rate": round(state.coupling_formation_rate, 2),
            "ethical_idle": round(state.ethical_A_O_idle_hours, 1),
            "valence_gradients": {k: round(v, 2) for k, v in state.valence_gradients.items()},
            "prediction_error": round(state.prediction_error_rate, 3),
            "leading_motive": state.leading_motive,
        }
        expected = hashlib.sha256(
            json.dumps(trigger_data, sort_keys=True).encode()
        ).hexdigest()[:16]
        spec = next(s for s in specs if s.source == "atrophy")
        assert spec.trigger_hash == expected


# ============================================================================
# create_goal(spec) — FL-002 Variant V (3.3.5)
# ============================================================================


class TestCreateGoal:
    def test_create_goal_copies_fields(self):
        spec = GoalSpec(
            id="spec_x",
            letter_type="strategic_perturbation",
            description="d",
            motive="strategic_A_W",
            priority=GoalPriority.HIGH,
            valence="growth",
            prers_dimensions=["PRER-11"],
            estimated_effort=0.5,
            success_criteria="c",
            source="atrophy",
            trigger_hash="abcdef0123456789",
            created_at=datetime.now(UTC),
        )
        goal = AutonomousGoalGenerator().create_goal(spec)
        assert isinstance(goal, Goal)
        assert goal.description == spec.description
        assert goal.motive == spec.motive
        assert goal.priority == spec.priority
        assert goal.valence == spec.valence
        assert goal.prers_dimensions == spec.prers_dimensions
        assert goal.estimated_effort == spec.estimated_effort
        assert goal.success_criteria == spec.success_criteria
        assert goal.source == spec.source

    def test_create_goal_id_prefixed(self):
        spec = GoalSpec(
            id="spec_x", letter_type="lt", description="d", motive="m",
            priority=GoalPriority.LOW, valence="growth", prers_dimensions=[],
            estimated_effort=0.1, success_criteria="c", source="s",
            trigger_hash="h", created_at=datetime.now(UTC),
        )
        goal = AutonomousGoalGenerator().create_goal(spec)
        assert goal.id == "goal_spec_x"

    def test_create_goal_timestamp_is_now(self):
        from datetime import timedelta

        spec = GoalSpec(
            id="spec_x", letter_type="lt", description="d", motive="m",
            priority=GoalPriority.LOW, valence="growth", prers_dimensions=[],
            estimated_effort=0.1, success_criteria="c", source="s",
            trigger_hash="h", created_at=datetime.now(UTC),
        )
        goal = AutonomousGoalGenerator().create_goal(spec)
        assert abs(goal.timestamp - datetime.now(UTC)) < timedelta(seconds=5)


# ============================================================================
# update_goal_state lifecycle stub (3.3.6)
# ============================================================================


class TestUpdateGoalState:
    @pytest.mark.parametrize("state", ["DELIVERED", "REFLECTED", "ARCHIVED"])
    def test_stub_accepts_lifecycle_states(self, state):
        gen = AutonomousGoalGenerator()
        assert gen.update_goal_state("goal_x", state) is None


# ============================================================================
# generation_history + get_generation_stats (3.3.1)
# ============================================================================


class TestGenerationHistory:
    def test_history_recorded_on_generate(self):
        gen = AutonomousGoalGenerator()
        state = make_state(coupling_formation_rate=0.05)
        goals = gen.generate_goals(state)
        assert len(gen.generation_history) == 1
        entry = gen.generation_history[0]
        assert entry["state_summary"]["formation_rate"] == 0.05
        assert entry["state_summary"]["ethical_idle"] == 1.0
        assert entry["state_summary"]["leading_motive"] == "adaptive_A_A"
        assert entry["state_summary"]["error_rate"] == 0.1
        assert len(entry["goals_generated"]) == len(goals)
        assert all(
            set(g.keys()) == {"id", "source", "priority"} for g in entry["goals_generated"]
        )

    def test_history_matches_module_function_output(self):
        gen = AutonomousGoalGenerator()
        state = crisis_state()
        via_class = gen.generate_goals(state)
        via_module = generate_goals_from_state(state)
        assert [g.source for g in via_class] == [g.source for g in via_module]

    def test_history_capped_at_100(self):
        gen = AutonomousGoalGenerator()
        state = make_state()
        for _ in range(105):
            gen.generate_goals(state)
        assert len(gen.generation_history) == 100

    def test_stats_empty_before_generation(self):
        gen = AutonomousGoalGenerator()
        assert gen.get_generation_stats() == {}

    def test_stats_counts_sources_and_priorities(self):
        gen = AutonomousGoalGenerator()
        gen.generate_goals(crisis_state())
        gen.generate_goals(make_state(coupling_formation_rate=0.05))
        stats = gen.get_generation_stats()
        assert stats["total_generations"] == 2
        assert stats["source_distribution"]["atrophy"] == 2
        assert stats["priority_distribution"]["CRITICAL"] >= 2
        expected_avg = sum(
            len(g["goals_generated"]) for g in gen.generation_history
        ) / 2
        assert stats["avg_goals_per_generation"] == expected_avg


# ============================================================================
# Factory
# ============================================================================


class TestFactory:
    def test_factory_returns_generator(self):
        gen = create_goal_generator()
        assert isinstance(gen, AutonomousGoalGenerator)
        assert gen.generation_history == []
