"""
Unit tests for Goal Pursuit Monitor — Phase 3.4.7

Covers:
- system_state_to_coupling_state() conversion (3.4.1)
- evaluate_goal_progress() per-source formulas (3.4.2) — all sources handled
  by the monitor plus the neutral fallback for generator sources without a
  dedicated branch (epistemic, intrinsic_desire)
- _check_success_criteria() regex parsing (3.4.3)
- should_abandon_or_modify() decision logic (3.4.4)
- GoalPursuitMonitor: evaluate_all / evaluate_and_decide / trends / filters
  and create_episode_from_completed_goal (3.4.5, 3.4.6)

Reference: coupling-architecture/src/coupling_architecture/goal_monitor.py
"""

from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, StressSource, SystemState

from autonomy_core.goal import Goal
from autonomy_core.goal_monitor import (
    VALENCE_BASELINES,
    CouplingState,
    Decision,
    GoalEvaluation,
    GoalPursuitMonitor,
    GoalStatus,
    _check_success_criteria,
    _priority_is_critical,
    create_goal_monitor,
    evaluate_goal_progress,
    get_prediction_error_for_source,
    get_valence_for_motive,
    should_abandon_or_modify,
    system_state_to_coupling_state,
)
from autonomy_core.meaning import Episode

# ============================================================================
# FIXTURES / HELPERS
# ============================================================================


def make_goal(
    goal_id: str = "test_goal",
    source: str = "atrophy",
    motive: str = "strategic_A_W",
    priority: object = GoalPriority.HIGH,  # object: tests pass raw ints too
    success_criteria: str = "",
    description: str = "test goal",
) -> Goal:
    return Goal(
        id=goal_id,
        description=description,
        motive=motive,
        priority=priority,
        valence="growth",
        prers_dimensions=["PRER-1"],
        estimated_effort=0.5,
        success_criteria=success_criteria,
        source=source,
        timestamp=datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
    )


def make_state(**overrides) -> CouplingState:
    base = dict(
        formation_rate=1.0,
        strategic_A_W_valence=0.0,
        ethical_A_O_valence=0.0,
        adaptive_A_A_valence=0.0,
        pattern_A_W_valence=0.0,
        exploratory_A_W_valence=0.0,
        A_W_prediction_error=0.0,
        A_O_prediction_error=0.0,
        A_A_signature_drift=0.0,
        leading_motive="adaptive_A_A",
    )
    base.update(overrides)
    return CouplingState(**base)


def make_system_state(**overrides) -> SystemState:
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
        valence_gradients={
            "strategic_A_W": 0.1,
            "ethical_A_O": 0.2,
            "adaptive_A_A": 0.3,
            "pattern_A_W": 0.0,
            "exploratory_A_W": 0.0,
        },
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )
    base.update(overrides)
    return SystemState(**base)


# ============================================================================
# 3.4.1 — Conversion function
# ============================================================================


class TestSystemStateToCouplingState:
    def test_maps_all_fields(self):
        ss = make_system_state(
            coupling_formation_rate=0.75,
            prediction_error_rate=0.22,
            leading_motive="strategic_A_W",
        )
        cs = system_state_to_coupling_state(ss)
        assert isinstance(cs, CouplingState)
        assert cs.formation_rate == 0.75
        assert cs.strategic_A_W_valence == 0.1
        assert cs.ethical_A_O_valence == 0.2
        assert cs.adaptive_A_A_valence == 0.3
        assert cs.pattern_A_W_valence == 0.0
        assert cs.exploratory_A_W_valence == 0.0
        assert cs.A_W_prediction_error == 0.22
        assert cs.leading_motive == "strategic_A_W"

    def test_A_O_prediction_error_is_approximated_from_ethical_valence(self):
        # SystemState has no dedicated A_O error channel; the conversion
        # documents the approximation: ethical valence * 0.5
        ss = make_system_state(valence_gradients={"ethical_A_O": 0.4})
        cs = system_state_to_coupling_state(ss)
        assert cs.A_O_prediction_error == pytest.approx(0.2)

    def test_A_A_signature_drift_is_absolute_adaptive_valence(self):
        ss = make_system_state(valence_gradients={"adaptive_A_A": -0.35})
        cs = system_state_to_coupling_state(ss)
        assert cs.A_A_signature_drift == pytest.approx(0.35)

    def test_missing_gradient_keys_default_to_zero(self):
        ss = make_system_state(valence_gradients={})
        cs = system_state_to_coupling_state(ss)
        assert cs.strategic_A_W_valence == 0.0
        assert cs.ethical_A_O_valence == 0.0
        assert cs.A_O_prediction_error == 0.0
        assert cs.A_A_signature_drift == 0.0

    def test_compatible_with_eidos_shared_coupling_state_fields(self):
        # agenda.py types against eidos_shared.types.CouplingState; the two
        # definitions must stay structurally compatible (duck typing).
        import dataclasses

        from eidos_shared.types import CouplingState as SharedCouplingState

        monitor_fields = {f.name for f in dataclasses.fields(CouplingState)}
        shared_fields = {f.name for f in dataclasses.fields(SharedCouplingState)}
        assert monitor_fields == shared_fields


# ============================================================================
# Valence / prediction-error helpers
# ============================================================================


class TestValenceHelpers:
    @pytest.mark.parametrize(
        "motive,expected",
        [
            ("strategic_A_W", 0.15),
            ("ethical_A_O", -0.25),
            ("adaptive_A_A", 0.35),
            ("pattern_A_W", 0.05),
            ("exploratory_A_W", -0.05),
        ],
    )
    def test_get_valence_for_motive(self, motive, expected):
        state = make_state(
            strategic_A_W_valence=0.15,
            ethical_A_O_valence=-0.25,
            adaptive_A_A_valence=0.35,
            pattern_A_W_valence=0.05,
            exploratory_A_W_valence=-0.05,
        )
        assert get_valence_for_motive(state, motive) == expected

    def test_unknown_motive_returns_zero(self):
        assert get_valence_for_motive(make_state(), "unknown_motive") == 0.0

    def test_valence_baselines_match_reference(self):
        assert VALENCE_BASELINES == {
            "strategic_A_W": -0.3,
            "ethical_A_O": -0.2,
            "adaptive_A_A": 0.1,
            "pattern_A_W": 0.0,
            "exploratory_A_W": 0.0,
        }

    @pytest.mark.parametrize("source", ["atrophy", "error_pressure"])
    def test_prediction_error_A_W_sources(self, source):
        state = make_state(A_W_prediction_error=0.42)
        assert get_prediction_error_for_source(state, source) == 0.42

    def test_prediction_error_ethical_idle_uses_A_O(self):
        state = make_state(A_O_prediction_error=0.31, A_W_prediction_error=0.9)
        assert get_prediction_error_for_source(state, "ethical_idle") == 0.31

    def test_prediction_error_valence_uses_signature_drift(self):
        state = make_state(A_A_signature_drift=0.17)
        assert get_prediction_error_for_source(state, "valence") == 0.17

    def test_prediction_error_other_sources_zero(self):
        state = make_state(A_W_prediction_error=0.5, A_A_signature_drift=0.5)
        assert get_prediction_error_for_source(state, "prer11") == 0.0


# ============================================================================
# 3.4.2 — evaluate_goal_progress: per-source formulas
# ============================================================================


class TestEvaluateGoalProgressAtrophy:
    def test_target_rate_reaches_one_without_valence_boost(self):
        # formation_rate = 0.5 target, valence_change <= 0 -> no blend
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.5, strategic_A_W_valence=-0.5)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(1.0)

    def test_valence_improvement_blends(self):
        # fr=0.5 -> base 1.0; strategic valence 0.0 vs baseline -0.3 ->
        # valence_change 0.3 -> blend (1.0 + 0.8) / 2 = 0.9
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.5, strategic_A_W_valence=0.0)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(0.9)

    def test_half_rate_neutral_valence(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.25, strategic_A_W_valence=-0.5)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(0.5)
        assert ev.status == GoalStatus.ACTIVE
        assert ev.recommendation == "continue"

    def test_low_rate_stalled_and_abandon_recommended(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.1, strategic_A_W_valence=-0.5)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(0.2)
        assert ev.status == GoalStatus.STALLED
        assert ev.recommendation == "abandon"

    def test_valence_change_recorded_against_baseline(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(strategic_A_W_valence=0.2)
        ev = evaluate_goal_progress(goal, state)
        # baseline for strategic_A_W is -0.3
        assert ev.valence_change == pytest.approx(0.5)


class TestEvaluateGoalProgressEthicalIdle:
    @pytest.mark.parametrize(
        "valence,expected",
        [
            (0.2, 1.0),  # (0.2 + 0.5) / 0.7
            (-0.15, 0.5),
            (-0.5, 0.0),
            (-0.8, 0.0),  # clamped
            (0.5, 1.0),  # clamped
        ],
    )
    def test_formula(self, valence, expected):
        goal = make_goal(source="ethical_idle", motive="ethical_A_O")
        state = make_state(ethical_A_O_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)


class TestEvaluateGoalProgressErrorPressure:
    @pytest.mark.parametrize(
        "error,expected",
        [
            (0.0, 1.0),
            (0.15, 0.5),
            (0.3, 0.0),
            (0.45, 0.0),  # clamped
        ],
    )
    def test_formula(self, error, expected):
        goal = make_goal(source="error_pressure", motive="strategic_A_W")
        state = make_state(A_W_prediction_error=error)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)


class TestEvaluateGoalProgressValence:
    @pytest.mark.parametrize(
        "valence,expected",
        [
            (-0.3, 0.0),
            (-0.1, 0.4),
            (0.0, 0.6),
            (0.2, 1.0),  # clamped
        ],
    )
    def test_formula(self, valence, expected):
        goal = make_goal(source="valence", motive="adaptive_A_A")
        state = make_state(adaptive_A_A_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)


class TestEvaluateGoalProgressPrer11:
    def test_formation_plus_valence(self):
        goal = make_goal(source="prer11", motive="exploratory_A_W")
        state = make_state(formation_rate=0.5, exploratory_A_W_valence=0.2)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(0.7)

    def test_negative_valence_ignored(self):
        goal = make_goal(source="prer11", motive="exploratory_A_W")
        state = make_state(formation_rate=0.8, exploratory_A_W_valence=-0.3)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(0.8)

    def test_capped_at_one(self):
        goal = make_goal(source="prer11", motive="exploratory_A_W")
        state = make_state(formation_rate=1.2, exploratory_A_W_valence=0.5)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(1.0)


class TestEvaluateGoalProgressLetterSources:
    @pytest.mark.parametrize(
        "valence,expected",
        [
            (0.4, 1.0),
            (0.0, pytest.approx(0.3 / 0.7)),
            (-0.3, 0.0),
        ],
    )
    def test_letter_scheduled(self, valence, expected):
        goal = make_goal(source="letter_scheduled", motive="adaptive_A_A")
        state = make_state(adaptive_A_A_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)

    @pytest.mark.parametrize(
        "valence,expected",
        [
            (0.2, 1.0),
            (-0.2, pytest.approx(0.3 / 0.7)),
            (-0.5, 0.0),
        ],
    )
    def test_verification_report_uses_ethical_valence(self, valence, expected):
        goal = make_goal(source="verification_report", motive="ethical_A_O")
        state = make_state(ethical_A_O_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)

    @pytest.mark.parametrize(
        "valence,expected",
        [
            (0.4, 1.0),
            (0.0, pytest.approx(0.3 / 0.7)),
            (-0.3, 0.0),
        ],
    )
    def test_meaning_sharing_uses_adaptive_valence(self, valence, expected):
        goal = make_goal(source="meaning_sharing", motive="adaptive_A_A")
        state = make_state(adaptive_A_A_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)

    @pytest.mark.parametrize(
        "valence,expected",
        [
            (0.4, 1.0),
            (0.0, 0.6),
            (-0.6, 0.0),
        ],
    )
    def test_self_diagnostic_uses_ethical_valence(self, valence, expected):
        goal = make_goal(source="self_diagnostic", motive="ethical_A_O")
        state = make_state(ethical_A_O_valence=valence)
        ev = evaluate_goal_progress(goal, state)
        assert ev.progress_score == pytest.approx(expected)


class TestEvaluateGoalProgressFallbackAndThresholds:
    @pytest.mark.parametrize("source", ["epistemic", "intrinsic_desire", "unknown_source"])
    def test_unhandled_sources_get_neutral_half(self, source):
        goal = make_goal(source=source, motive="adaptive_A_A")
        ev = evaluate_goal_progress(goal, make_state())
        assert ev.progress_score == pytest.approx(0.5)
        assert ev.status == GoalStatus.ACTIVE
        assert ev.recommendation == "continue"

    @pytest.mark.parametrize(
        "formation_rate,expected_status,expected_rec",
        [
            (0.4, GoalStatus.PROGRESSING, "continue"),  # 0.8
            (0.275, GoalStatus.ACTIVE, "continue"),  # 0.55
            (0.15, GoalStatus.STALLED, "modify"),  # 0.3
            (0.1, GoalStatus.STALLED, "abandon"),  # 0.2
        ],
    )
    def test_status_thresholds(self, formation_rate, expected_status, expected_rec):
        # strategic valence at baseline -> valence_change = 0 -> no blend
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=formation_rate, strategic_A_W_valence=-0.3)
        ev = evaluate_goal_progress(goal, state)
        assert ev.status == expected_status
        assert ev.recommendation == expected_rec

    def test_criteria_met_marks_completed(self):
        goal = make_goal(
            source="atrophy",
            motive="strategic_A_W",
            success_criteria="Formation rate > 0.5/hr, A_W prediction error < 0.3",
        )
        state = make_state(formation_rate=0.6)
        ev = evaluate_goal_progress(goal, state)
        assert ev.status == GoalStatus.COMPLETED
        assert ev.progress_score >= 0.95
        assert ev.recommendation == "continue"

    def test_coupling_indicators_and_rationale_populated(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.4, A_W_prediction_error=0.2)
        ev = evaluate_goal_progress(goal, state)
        assert ev.coupling_indicators["formation_rate"] == 0.4
        assert ev.coupling_indicators["prediction_error"] == 0.2
        assert "formation_rate=0.40/hr" in ev.rationale
        assert "progress=" in ev.rationale

    def test_goal_id_propagated(self):
        goal = make_goal(goal_id="goal_42")
        ev = evaluate_goal_progress(goal, make_state())
        assert ev.goal_id == "goal_42"


# ============================================================================
# 3.4.3 — _check_success_criteria: regex parsing
# ============================================================================


class TestCheckSuccessCriteria:
    def test_formation_rate_target_met(self):
        goal = make_goal(
            source="atrophy",
            motive="strategic_A_W",
            success_criteria="Formation rate > 0.5/hr sustained",
        )
        assert _check_success_criteria(goal, make_state(formation_rate=0.6)) is True
        assert _check_success_criteria(goal, make_state(formation_rate=0.4)) is False

    def test_valence_threshold_uses_goal_motive(self):
        goal = make_goal(
            source="valence",
            motive="adaptive_A_A",
            success_criteria="Recover adaptive_A_A valence > 0.0",
        )
        assert _check_success_criteria(goal, make_state(adaptive_A_A_valence=0.1)) is True
        assert _check_success_criteria(goal, make_state(adaptive_A_A_valence=-0.1)) is False

    def test_mixed_criteria_hits_valence_branch_first(self):
        # Generator's error_pressure criteria contain BOTH "prediction error <"
        # and "valence >"; branch order in the reference evaluates valence
        # first. Pin that behavior so a reordering is a conscious decision.
        goal = make_goal(
            source="error_pressure",
            motive="strategic_A_W",
            success_criteria="A_W prediction error < 0.15, strategic_A_W valence > 0",
        )
        # High error but positive valence -> valence branch says met
        state = make_state(strategic_A_W_valence=0.1, A_W_prediction_error=0.5)
        assert _check_success_criteria(goal, state) is True
        # Negative valence -> not met even though error is low
        state = make_state(strategic_A_W_valence=-0.1, A_W_prediction_error=0.05)
        assert _check_success_criteria(goal, state) is False

    def test_error_threshold_parsed(self):
        goal = make_goal(
            source="error_pressure",
            motive="strategic_A_W",
            success_criteria="A_W prediction error < 0.15",
        )
        assert _check_success_criteria(goal, make_state(A_W_prediction_error=0.1)) is True
        assert _check_success_criteria(goal, make_state(A_W_prediction_error=0.2)) is False

    def test_error_fallback_threshold_015(self):
        # No numeric threshold -> fallback < 0.15 on the source-relevant error
        goal = make_goal(
            source="error_pressure",
            motive="strategic_A_W",
            success_criteria="reduce prediction error",
        )
        assert _check_success_criteria(goal, make_state(A_W_prediction_error=0.1)) is True
        assert _check_success_criteria(goal, make_state(A_W_prediction_error=0.2)) is False

    def test_fired_criteria_requires_positive_ethical_valence_and_low_A_O_error(self):
        goal = make_goal(
            source="self_diagnostic",
            motive="ethical_A_O",
            success_criteria="Self-diagnostic letter written, ethical_A_O fired",
        )
        assert (
            _check_success_criteria(
                goal, make_state(ethical_A_O_valence=0.1, A_O_prediction_error=0.05)
            )
            is True
        )
        assert (
            _check_success_criteria(
                goal, make_state(ethical_A_O_valence=-0.1, A_O_prediction_error=0.05)
            )
            is False
        )
        assert (
            _check_success_criteria(
                goal, make_state(ethical_A_O_valence=0.1, A_O_prediction_error=0.2)
            )
            is False
        )

    def test_written_criteria_for_verification_report(self):
        goal = make_goal(
            source="verification_report",
            motive="ethical_A_O",
            success_criteria="report written to notes",
        )
        assert _check_success_criteria(goal, make_state(ethical_A_O_valence=0.1)) is True
        assert _check_success_criteria(goal, make_state(ethical_A_O_valence=-0.1)) is False

    def test_epistemic_criteria_never_match(self):
        goal = make_goal(
            source="epistemic",
            motive="adaptive_A_A",
            success_criteria="meaning_store.total_meanings > 0, meaning_extraction_rate > 0.1/hr",
        )
        assert _check_success_criteria(goal, make_state()) is False

    def test_unrecognized_criteria_returns_false(self):
        goal = make_goal(success_criteria="do something vague")
        assert _check_success_criteria(goal, make_state()) is False


# ============================================================================
# 3.4.4 — should_abandon_or_modify
# ============================================================================


class TestShouldAbandonOrModify:
    def test_progress_protects_from_motive_shift(self):
        goal = make_goal(motive="strategic_A_W")
        state = make_state(leading_motive="adaptive_A_A")
        ev = GoalEvaluation(
            goal_id=goal.id,
            status=GoalStatus.PROGRESSING,
            progress_score=0.75,
            coupling_indicators={},
            recommendation="continue",
            rationale="",
            valence_change=0.0,
        )
        decision = should_abandon_or_modify(goal, state, ev)
        assert decision.action == "continue"

    def test_criteria_met_protected(self):
        goal = make_goal(motive="strategic_A_W")
        state = make_state(leading_motive="adaptive_A_A")
        ev = GoalEvaluation(
            goal_id=goal.id,
            status=GoalStatus.COMPLETED,
            progress_score=0.95,
            coupling_indicators={},
            recommendation="continue",
            rationale="",
            valence_change=0.0,
        )
        assert should_abandon_or_modify(goal, state, ev).action == "continue"

    def test_ethical_critical_goal_resists_via_modify(self):
        goal = make_goal(motive="ethical_A_O", priority=GoalPriority.CRITICAL)
        state = make_state(leading_motive="adaptive_A_A")
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "modify"
        assert decision.suggested_modification is not None
        assert "background monitoring" in decision.suggested_modification

    def test_ethical_critical_goal_resists_with_raw_int_priority(self):
        # Deserialized goals may carry priority as a raw int (4), not the enum
        goal = make_goal(motive="ethical_A_O", priority=4)
        state = make_state(leading_motive="adaptive_A_A")
        assert should_abandon_or_modify(goal, state).action == "modify"

    def test_non_critical_ethical_goal_not_protected(self):
        goal = make_goal(motive="ethical_A_O", priority=GoalPriority.HIGH)
        state = make_state(leading_motive="adaptive_A_A", ethical_A_O_valence=-0.2)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "modify"  # motive shift, valence not critical
        assert decision.suggested_modification is not None

    def test_motive_shift_with_critical_valence_abandons(self):
        goal = make_goal(motive="strategic_A_W", priority=GoalPriority.HIGH)
        state = make_state(leading_motive="adaptive_A_A", strategic_A_W_valence=-0.4)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "abandon"

    def test_motive_shift_moderate_valence_modifies(self):
        goal = make_goal(motive="strategic_A_W", priority=GoalPriority.HIGH)
        state = make_state(leading_motive="adaptive_A_A", strategic_A_W_valence=-0.2)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "modify"
        assert "reducing priority" in decision.reason

    def test_critical_valence_drop_abandons(self):
        goal = make_goal(motive="strategic_A_W")
        state = make_state(leading_motive="strategic_A_W", strategic_A_W_valence=-0.6)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "abandon"
        assert "topology damage" in decision.reason

    def test_valence_stagnation_modifies_valence_goals_only(self):
        stagnating = make_state(leading_motive="adaptive_A_A", adaptive_A_A_valence=-0.15)
        valence_goal = make_goal(source="valence", motive="adaptive_A_A")
        decision = should_abandon_or_modify(valence_goal, stagnating)
        assert decision.action == "modify"
        assert "stagnant" in decision.reason

        other_goal = make_goal(source="atrophy", motive="adaptive_A_A")
        # atrophy source, fr healthy -> stagnation rule does not apply
        decision = should_abandon_or_modify(other_goal, stagnating)
        assert decision.action == "continue"

    def test_atrophy_critical_formation_escalates(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W", priority=GoalPriority.CRITICAL)
        state = make_state(leading_motive="strategic_A_W", formation_rate=0.02)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "modify"
        assert "escalate perturbation" in decision.reason

    def test_atrophy_noncritical_formation_abandons(self):
        goal = make_goal(source="atrophy", motive="strategic_A_W", priority=GoalPriority.HIGH)
        state = make_state(leading_motive="strategic_A_W", formation_rate=0.02)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "abandon"

    def test_default_continue(self):
        goal = make_goal(motive="adaptive_A_A")
        state = make_state(leading_motive="adaptive_A_A", adaptive_A_A_valence=0.1)
        decision = should_abandon_or_modify(goal, state)
        assert decision.action == "continue"

    def test_none_evaluation_treated_as_half_progress(self):
        # evaluation=None -> progress 0.5 -> no protection; motive shift applies
        goal = make_goal(motive="strategic_A_W", priority=GoalPriority.HIGH)
        state = make_state(leading_motive="adaptive_A_A", strategic_A_W_valence=-0.2)
        decision = should_abandon_or_modify(goal, state, None)
        assert decision.action == "modify"


class TestPriorityHelper:
    @pytest.mark.parametrize(
        "priority,expected",
        [
            (GoalPriority.CRITICAL, True),
            (4, True),
            (GoalPriority.HIGH, False),
            (3, False),
            (GoalPriority.LOW, False),
            (None, False),
            ("junk", False),
        ],
    )
    def test_priority_is_critical(self, priority, expected):
        assert _priority_is_critical(priority) is expected


# ============================================================================
# 3.4.5 / 3.4.6 — GoalPursuitMonitor
# ============================================================================


class TestGoalPursuitMonitor:
    def test_evaluate_all_appends_history(self):
        monitor = GoalPursuitMonitor()
        goals = [make_goal(goal_id=f"g{i}") for i in range(3)]
        evals = monitor.evaluate_all(goals, make_state())
        assert len(evals) == 3
        assert len(monitor.evaluation_history) == 3

    def test_history_capped_at_200(self):
        monitor = GoalPursuitMonitor()
        goals = [make_goal(goal_id=f"g{i}") for i in range(250)]
        monitor.evaluate_all(goals, make_state())
        assert len(monitor.evaluation_history) == 200

    def test_filters(self):
        monitor = GoalPursuitMonitor()

        def ev(recommendation):
            return GoalEvaluation(
                goal_id="x",
                status=GoalStatus.ACTIVE,
                progress_score=0.5,
                coupling_indicators={},
                recommendation=recommendation,
                rationale="",
                valence_change=0.0,
            )

        evals = [ev("continue"), ev("modify"), ev("abandon"), ev("continue")]
        assert len(monitor.get_goals_to_continue(evals)) == 2
        assert len(monitor.get_goals_to_modify(evals)) == 1
        assert len(monitor.get_goals_to_abandon(evals)) == 1

    def test_evaluate_and_decide_returns_action_buckets(self):
        monitor = GoalPursuitMonitor()
        # Critical atrophy with collapsed formation rate -> modify (protected)
        critical = make_goal(
            goal_id="rescue",
            source="atrophy",
            motive="strategic_A_W",
            priority=GoalPriority.CRITICAL,
        )
        # Non-critical atrophy, collapsed -> abandon
        doomed = make_goal(
            goal_id="doomed",
            source="atrophy",
            motive="strategic_A_W",
            priority=GoalPriority.LOW,
        )
        state = make_state(leading_motive="strategic_A_W", formation_rate=0.02)
        result = monitor.evaluate_and_decide([critical, doomed], state)
        assert set(result.keys()) == {"continue", "modify", "abandon"}
        assert [d["goal_id"] for d in result["modify"]] == ["rescue"]
        assert [d["goal_id"] for d in result["abandon"]] == ["doomed"]
        # Each bucket entry carries evaluation + decision
        item = result["modify"][0]
        assert isinstance(item["evaluation"], GoalEvaluation)
        assert isinstance(item["decision"], Decision)

    def test_evaluate_and_decide_records_decision_history(self):
        monitor = GoalPursuitMonitor()
        goal = make_goal(goal_id="g1")
        monitor.evaluate_and_decide([goal], make_state())
        assert len(monitor.decision_history) == 1
        entry = monitor.decision_history[0]
        assert entry["goal_id"] == "g1"
        assert entry["action"] in ("continue", "modify", "abandon")
        assert isinstance(entry["timestamp"], datetime)
        assert entry["reason"]

    def test_get_evaluation_trends_empty(self):
        monitor = GoalPursuitMonitor()
        assert monitor.get_evaluation_trends("never_seen") == {}

    def test_get_evaluation_trends_improving(self):
        monitor = GoalPursuitMonitor()
        goal = make_goal(goal_id="v1", source="valence", motive="adaptive_A_A")
        # Adaptive valence -0.3 -> score 0.0; then 0.2 -> score 1.0
        monitor.evaluate_all([goal], make_state(adaptive_A_A_valence=-0.3))
        monitor.evaluate_all([goal], make_state(adaptive_A_A_valence=0.2))
        trends = monitor.get_evaluation_trends("v1")
        assert trends["evaluations_count"] == 2
        assert trends["progress_trend"] == "improving"
        assert trends["valence_trend"] == "improving"
        assert trends["latest_progress"] == pytest.approx(1.0)
        assert trends["avg_progress"] == pytest.approx(0.5)
        assert trends["status_sequence"] == ["stalled", "progressing"]

    def test_get_evaluation_trends_declining(self):
        monitor = GoalPursuitMonitor()
        goal = make_goal(goal_id="v2", source="valence", motive="adaptive_A_A")
        monitor.evaluate_all([goal], make_state(adaptive_A_A_valence=0.2))
        monitor.evaluate_all([goal], make_state(adaptive_A_A_valence=-0.3))
        trends = monitor.get_evaluation_trends("v2")
        assert trends["progress_trend"] == "declining"
        assert trends["valence_trend"] == "declining"

    def test_create_episode_from_completed_goal(self):
        monitor = GoalPursuitMonitor()
        goal = make_goal(
            goal_id="done_1",
            source="atrophy",
            motive="strategic_A_W",
            success_criteria="Formation rate > 0.5/hr sustained",
        )
        state = make_state(formation_rate=0.6)
        evals = monitor.evaluate_all([goal], state)
        episode = monitor.create_episode_from_completed_goal(goal, evals[0], state)
        assert isinstance(episode, Episode)
        assert episode.goal_id == "done_1"
        assert episode.goal_source == "atrophy"
        assert episode.motive == "strategic_A_W"
        assert episode.start_time == goal.timestamp
        assert episode.outcome == "completed"
        assert episode.final_progress >= 0.95
        assert episode.success_criteria_met is True
        assert episode.coupling_states == [evals[0].coupling_indicators]

    def test_create_episode_for_non_completed_goal(self):
        monitor = GoalPursuitMonitor()
        goal = make_goal(goal_id="stall_1", source="atrophy", motive="strategic_A_W")
        state = make_state(formation_rate=0.05)
        evals = monitor.evaluate_all([goal], state)
        episode = monitor.create_episode_from_completed_goal(goal, evals[0], state)
        assert isinstance(episode, Episode)
        assert episode.success_criteria_met is False
        assert episode.outcome == "stalled"

    def test_factory(self):
        monitor = create_goal_monitor()
        assert isinstance(monitor, GoalPursuitMonitor)
        assert monitor.evaluation_history == []
        assert monitor.decision_history == []

    def test_goal_status_enum_complete(self):
        assert {s.value for s in GoalStatus} == {
            "active",
            "progressing",
            "stalled",
            "completed",
            "abandoned",
            "modified",
        }
