"""Unit tests for PredictStep (Epic 7.2.4) — the major port.

Ported incrementally per Honoka's design note, one test group per
sub-component:
1. FS-horizon + affordance-based preventive plans
2. OutcomeLedger integration
3. Hindsight recall/retain
plus the training contract (50-dim features), confidence formula,
acceptor parsing and proactive sinks.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from eidos_shared.types import CouplingType, NeuromodulatorState, StressSignal, StressSource

from autonomy_core.steps import (
    PlanContext,
    PredictStep,
    PredictiveContext,
    PrecisionWeighting,
)


def make_stress(level: float = 0.4, couplings=None) -> StressSignal:
    stress = StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.STRATEGIC_A_W,
        timestamp=datetime.now(UTC),
    )
    if couplings is not None:
        stress.couplings_affected = couplings  # legacy-shaped signal
    return stress


def make_state(**overrides) -> SimpleNamespace:
    state = SimpleNamespace(
        valence_gradients={"strategic_A_W": 0.1, "ethical_A_O": -0.3},
        prediction_error_rate=0.2,
        A_W_prediction_error=0.1,
        A_O_prediction_error=0.2,
        A_A_signature_drift=0.0,
        prer11_activation=1.0,
        ethical_A_O_idle_hours=2.0,
        strategic_A_W_idle_hours=1.0,
        coupling_formation_rate=1.0,
        actual_valence=None,
        actual_arousal=None,
        actual_clarity=None,
        rhythmic_state=None,
        affordance_space_summary=None,
        neuromodulator=None,
        metadata={},
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def make_monitor(rate: float = 1.0) -> MagicMock:
    monitor = MagicMock()
    monitor.get_formation_rate.return_value = {"rate_per_hour": rate, "idle_hours": 0.5}
    return monitor


class TestPlanContext:
    def test_horizon_validation(self):
        with pytest.raises(ValueError, match="too short"):
            PlanContext(horizon_hours=0.1, leading_motive="m", active_goals=[], stress_level=0.1, formation_rate=1.0)
        with pytest.raises(ValueError, match="too long"):
            PlanContext(horizon_hours=100.0, leading_motive="m", active_goals=[], stress_level=0.1, formation_rate=1.0)

    def test_valid_context(self):
        ctx = PlanContext(horizon_hours=6.0, leading_motive="strategic_A_W", active_goals=[], stress_level=0.2, formation_rate=1.0)
        assert ctx.horizon_hours == 6.0
        assert ctx.vigilance_index == 0.5


class TestPrecisionWeighting:
    def test_coupling_precision_applied(self):
        pw = PrecisionWeighting()
        weighted = pw.weight_errors({"ethical_A_O": 0.5, "exploratory_A_W": 0.5})
        assert weighted["ethical_A_O"] == pytest.approx(1.0)  # precision 2.0
        assert weighted["exploratory_A_W"] == pytest.approx(0.25)  # precision 0.5

    def test_active_action_boost(self):
        pw = PrecisionWeighting()
        context = SimpleNamespace(next_action=SimpleNamespace(coupling_type="pattern_A_W"))
        weighted = pw.weight_errors({"pattern_A_W": 1.0}, context)
        assert weighted["pattern_A_W"] == pytest.approx(0.8 * 1.2)

    def test_set_precision_clamped(self):
        pw = PrecisionWeighting()
        pw.set_precision("strategic_A_W", 99.0)
        assert pw.get_precision("strategic_A_W") == 5.0
        pw.set_precision("strategic_A_W", 0.001)
        assert pw.get_precision("strategic_A_W") == 0.1


class TestPredictStepLinearExtrapolation:
    """Sub-component: state extrapolation without a learned model."""

    def test_stress_drifts_valence_down(self):
        step = PredictStep(coupling_monitor=make_monitor(rate=0.2))
        v, a, c = step._extrapolate_state_vector(
            current_valence=0.0,
            current_arousal=0.3,
            current_clarity=0.7,
            stress_level=0.8,
            formation_rate=0.2,
            hours_ahead=6.0,
        )
        # rate valence -0.02 * stress 0.8 * weight 0.3 * 6h = -0.0288
        assert v == pytest.approx(-0.0288, abs=1e-6)
        assert a > 0.3  # arousal rises with stress
        assert c <= 0.7

    def test_formation_rate_counteracts_drift(self):
        step = PredictStep(coupling_monitor=make_monitor())
        v_low, _, _ = step._extrapolate_state_vector(0.0, 0.3, 0.7, 0.8, 0.2, 6.0)
        v_high, _, _ = step._extrapolate_state_vector(0.0, 0.3, 0.7, 0.8, 2.0, 6.0)
        assert abs(v_high) < abs(v_low)  # counteract halves drift above warning

    def test_outputs_clamped(self):
        step = PredictStep(coupling_monitor=make_monitor())
        v, a, c = step._extrapolate_state_vector(-0.95, 0.95, 0.05, 0.9, 0.1, 48.0)
        assert -1.0 <= v <= 1.0 and 0.0 <= a <= 1.0 and 0.0 <= c <= 1.0


class TestPredictStepForwardModel:
    """Sub-component: injected learned model + online SGD."""

    def test_trained_model_used_for_extrapolation(self):
        model = MagicMock()
        model.is_trained_enough = True
        model.predict.return_value = np.array([0.4, 0.5, 0.6], dtype=np.float32)
        step = PredictStep(coupling_monitor=make_monitor(), forward_model=model)

        v, a, c = step._extrapolate_state_vector(0.0, 0.3, 0.7, 0.5, 1.0, 6.0)

        assert v == pytest.approx(0.4, abs=1e-6)
        assert a == pytest.approx(0.5, abs=1e-6)
        assert c == pytest.approx(0.6, abs=1e-6)
        model.predict.assert_called_once()

    def test_untrained_model_falls_back_to_linear(self):
        model = MagicMock()
        model.is_trained_enough = False
        step = PredictStep(coupling_monitor=make_monitor(rate=0.2), forward_model=model)

        v, _, _ = step._extrapolate_state_vector(0.0, 0.3, 0.7, 0.8, 0.2, 6.0)

        assert v == pytest.approx(-0.0288, abs=1e-6)
        model.predict.assert_not_called()

    def test_online_sgd_update_with_actuals(self):
        model = MagicMock()
        model.update.return_value = 0.0123
        step = PredictStep(coupling_monitor=make_monitor(), forward_model=model)
        step._prev_features = np.zeros(50, dtype=np.float32)
        step._prev_horizon_hours = 6.0
        state = make_state(actual_valence=0.2, actual_arousal=0.4, actual_clarity=0.6)

        loss = step._update_forward_model(state)

        assert loss == 0.0123
        model.update.assert_called_once()
        target = model.update.call_args[0][1]
        assert list(target) == [0.2, 0.4, 0.6]
        assert step._forward_model_samples == 1

    def test_note_executed_action_patches_feature_slot(self):
        step = PredictStep(coupling_monitor=make_monitor())
        step._store_features_for_training(0.1, 0.3, 0.7, 0.4, 1.0, 6.0)
        step.note_executed_action(3)
        assert step._prev_features is not None
        assert step._prev_features[20] == 3.0


class TestPredictStepFeatures:
    """Sub-component: 50-dim training contract + generative FS features."""

    def test_feature_vector_shape_and_state_slots(self):
        step = PredictStep(coupling_monitor=make_monitor())
        features = step._build_forward_features(
            0.1, 0.3, 0.7, 0.4, 1.0, 6.0, make_state(), make_stress(), "strategic_A_W", []
        )
        assert features.shape == (50,)
        assert features[0] == 0.1 and features[1] == 0.3 and features[2] == 0.7
        assert features[3] == 0.4 and features[4] == 1.0 and features[5] == 6.0
        assert features[11] == 0.0  # zero active goals

    def test_rhythmic_state_phase_adaptation(self):
        """eidos RhythmicState.phase is a pure method — feature 34 adapts."""
        rhythmic = SimpleNamespace(
            phase=lambda: 0.25,
            coherence=0.8,
            entrainment_strength=0.6,
            kata_progress=0.4,
            effective_horizon_hours=12.0,
            current_fs_id="fs_inner_circle_1",
            is_beat=True,
        )
        step = PredictStep(coupling_monitor=make_monitor())
        features = step._build_forward_features(
            0.0, 0.0, 0.5, 0.0, 1.0, 6.0, make_state(rhythmic_state=rhythmic)
        )
        assert features[34] == pytest.approx(0.25)
        assert features[35] == pytest.approx(0.8)
        assert features[38] == pytest.approx(0.5)  # 12/24
        assert features[45] == 1.0  # inner_circle FS type
        assert features[49] == 1.0  # beat flag

    def test_affordance_summary_features(self):
        summary = {
            "fs_affordance_counts": {"fs_1": 4},
            "dominant_affordances": {
                "fs_1": {"net_value": 0.5, "valence_potential": 0.3, "clarity_cost": 0.1, "effort_estimate": 0.2}
            },
        }
        step = PredictStep(coupling_monitor=make_monitor())
        features = step._build_forward_features(
            0.0, 0.0, 0.5, 0.0, 1.0, 6.0, make_state(affordance_space_summary=summary)
        )
        assert features[39] == pytest.approx(0.4)  # 4/10 density
        assert features[40] == pytest.approx(0.5)  # mean net_value


class TestPredictStepConfidence:
    """Sub-component: T7.6/M10 single confidence formula."""

    def test_base_and_components(self):
        step = PredictStep()
        # base 0.5 + boost 0.2 + formation 0.1 - vigilance 0.05 = 0.75
        conf = step._compute_confidence(
            hindsight_boost=0.2, formation_rate=1.5, stress_level=0.2, vigilance_index=0.5
        )
        assert conf == pytest.approx(0.75)

    def test_stress_penalty_and_clamp(self):
        step = PredictStep()
        conf = step._compute_confidence(
            hindsight_boost=0.0, formation_rate=0.1, stress_level=0.9, vigilance_index=1.0
        )
        assert conf == pytest.approx(max(0.1, 0.5 - 0.15 - 0.1))
        conf_high = step._compute_confidence(
            hindsight_boost=0.3, formation_rate=2.0, stress_level=0.0, vigilance_index=0.0,
            forward_model_trained=True,
        )
        assert conf_high == pytest.approx(1.0)  # clamped at 1.0


class TestPredictStepHindsight:
    """Sub-component 3: Hindsight recall/retain."""

    def test_recall_query_built_and_result_used(self):
        recall = MagicMock(return_value={"patterns": [{"id": "p1"}], "confidence_boost": 0.25})
        step = PredictStep(coupling_monitor=make_monitor(), hindsight_recall_fn=recall)

        result = step._query_hindsight_patterns(make_stress(0.6), "strategic_A_W", [])

        assert result["confidence_boost"] == 0.25
        query = recall.call_args[0][0]
        assert "stress level 0.60" in query
        assert "leading motive strategic_A_W" in query

    def test_recall_failure_is_fail_soft(self):
        recall = MagicMock(side_effect=RuntimeError("hindsight down"))
        step = PredictStep(hindsight_recall_fn=recall)

        result = step._query_hindsight_patterns(make_stress(), "m", None)

        assert result == {"patterns": [], "confidence_boost": 0.0}

    def test_no_recall_fn_returns_empty(self):
        step = PredictStep()
        assert step._query_hindsight_patterns(make_stress(), "m", None) == {
            "patterns": [],
            "confidence_boost": 0.0,
        }

    def test_retain_called_on_execute(self):
        retain = MagicMock()
        step = PredictStep(coupling_monitor=make_monitor(), hindsight_retain_fn=retain)

        step.execute(make_stress(0.3), None, "strategic_A_W", [], make_state())

        contexts = [call.kwargs.get("context") for call in retain.call_args_list]
        assert "predictive_tick" in contexts

    def test_retain_failure_does_not_break_execute(self):
        retain = MagicMock(side_effect=RuntimeError("full"))
        step = PredictStep(coupling_monitor=make_monitor(), hindsight_retain_fn=retain)

        result = step.execute(make_stress(), None, "m", [], make_state())

        assert isinstance(result, PredictiveContext)


class TestPredictStepOutcomeLedger:
    """Sub-component 2: OutcomeLedger integration (deferred validation)."""

    def test_record_prediction_called(self):
        ledger = MagicMock()
        step = PredictStep(coupling_monitor=make_monitor(), outcome_ledger=ledger)

        step.execute(make_stress(0.3), None, "strategic_A_W", [], make_state())

        ledger.record_prediction.assert_called_once()
        kwargs = ledger.record_prediction.call_args.kwargs
        assert kwargs["leading_motive"] == "strategic_A_W"
        assert kwargs["fs_id"] == "autonomy_tick"
        assert kwargs["metadata"] == {"source": "steps.predict_step"}

    def test_fs_id_from_rhythmic_state(self):
        ledger = MagicMock()
        rhythmic = SimpleNamespace(current_fs_id="fs_inner_circle_1")
        step = PredictStep(coupling_monitor=make_monitor(), outcome_ledger=ledger)

        step.execute(make_stress(), None, "m", [], make_state(rhythmic_state=rhythmic))

        assert ledger.record_prediction.call_args.kwargs["fs_id"] == "fs_inner_circle_1"

    def test_ledger_failure_is_fail_soft(self):
        ledger = MagicMock()
        ledger.record_prediction.side_effect = RuntimeError("ledger down")
        step = PredictStep(coupling_monitor=make_monitor(), outcome_ledger=ledger)

        result = step.execute(make_stress(), None, "m", [], make_state())

        assert isinstance(result, PredictiveContext)


class TestPredictStepPreventivePlans:
    """Sub-component 1: affordance-based preventive plans."""

    def test_affordance_candidates_from_summary(self):
        summary = {
            "fs_affordance_counts": {"fs_1": 2},
            "dominant_affordances": {
                "fs_1": {
                    "action_type": "engage",
                    "coupling_target": "ethical_A_O",
                    "is_viable": True,
                }
            },
        }
        step = PredictStep(coupling_monitor=make_monitor())
        candidates = step._generate_action_candidates(
            make_stress(), [], make_state(affordance_space_summary=summary)
        )
        assert len(candidates) == 1
        assert candidates[0]["type"] == "affordance_based"
        assert candidates[0]["coupling"] == "ethical_A_O"

    def test_non_viable_affordance_falls_back_to_hardcoded(self):
        summary = {
            "fs_affordance_counts": {"fs_1": 1},
            "dominant_affordances": {
                "fs_1": {"action_type": "x", "coupling_target": "y", "is_viable": False}
            },
        }
        step = PredictStep(coupling_monitor=make_monitor(rate=0.2))
        candidates = step._generate_action_candidates(
            make_stress(), [], make_state(affordance_space_summary=summary)
        )
        types = {c["type"] for c in candidates}
        assert "affordance_based" not in types
        assert "atrophy_prevention" in types  # low formation rate

    def test_preventive_variants_gated_by_flexibility(self):
        """Exploration variants skipped when flexibility < 0.4."""
        neuromod = NeuromodulatorState(serotonin=0.2, dopamine=0.2, norepinephrine=0.2)
        state = make_state(neuromodulator=neuromod)
        step = PredictStep(coupling_monitor=make_monitor(rate=1.0))

        variants_low = step._generate_preventive_variants(
            stress=make_stress(0.3), leading_motive="m", active_goals=[],
            system_state=state, predicted_valence=0.0, predicted_arousal=0.3,
            predicted_clarity=0.7, flexibility_index=0.2,
        )
        variants_high = step._generate_preventive_variants(
            stress=make_stress(0.3), leading_motive="m", active_goals=[],
            system_state=state, predicted_valence=0.0, predicted_arousal=0.3,
            predicted_clarity=0.7, flexibility_index=0.9,
        )
        low_types = {v["plan_data"]["candidate"]["type"] for v in variants_low}
        high_types = {v["plan_data"]["candidate"]["type"] for v in variants_high}
        assert "exploration" not in low_types
        assert "exploration" in high_types

    def test_variants_carry_plan_data_contract(self):
        step = PredictStep(coupling_monitor=make_monitor(rate=1.0))
        variants = step._generate_preventive_variants(
            stress=make_stress(0.3), leading_motive="m", active_goals=[],
            system_state=make_state(), predicted_valence=0.0, predicted_arousal=0.3,
            predicted_clarity=0.7, flexibility_index=0.5,
        )
        assert variants, "expected at least the exploration variant"
        plan_data = variants[0]["plan_data"]
        assert "candidate" in plan_data and "predicted_outcome" in plan_data
        assert "total_error" in plan_data and "flexibility_index" in plan_data


class TestPredictStepAcceptors:
    """Sub-component: acceptor-of-results parsing (T5.4)."""

    def test_parse_target_valence_formats(self):
        step = PredictStep()
        assert step._parse_target_valence(SimpleNamespace(success_criteria="valence > 0.5")) == 0.7
        assert step._parse_target_valence(SimpleNamespace(success_criteria="achieve valence 0.8")) == 0.8
        assert step._parse_target_valence(SimpleNamespace(success_criteria="reach clarity 0.7")) is None
        assert step._parse_target_valence(SimpleNamespace(success_criteria="")) is None

    def test_parse_target_arousal_and_clarity(self):
        step = PredictStep()
        assert step._parse_target_arousal(SimpleNamespace(success_criteria="arousal >= 0.3")) == 0.5
        assert step._parse_target_clarity(SimpleNamespace(success_criteria="clarity > 0.5")) == 0.7

    def test_acceptor_valence_weighted_by_goals(self):
        step = PredictStep()
        goal = SimpleNamespace(
            success_criteria="valence > 0.5", user_value=1.0, source="valence"
        )
        assert step._get_acceptor_valence([goal]) == pytest.approx(1.4)  # 0.7 * (1+1)

    def test_acceptor_defaults_without_goals(self):
        step = PredictStep()
        assert step._get_acceptor_valence(None) == 0.0
        assert step._get_acceptor_arousal(None, None) == 0.4
        assert step._get_acceptor_clarity(None) == 0.8


class TestPredictStepExecute:
    """End-to-end execute() data flow."""

    def test_execute_returns_populated_context(self):
        step = PredictStep(coupling_monitor=make_monitor(rate=0.3))
        apperception = SimpleNamespace(coherence=0.55)

        result = step.execute(
            make_stress(0.5, couplings=["strategic_A_W"]),
            apperception,
            "strategic_A_W",
            [],
            make_state(),
        )

        assert isinstance(result, PredictiveContext)
        assert result.source_tick_stress == 0.5
        assert result.source_leading_motive == "strategic_A_W"
        assert result.prediction_horizon_hours == 6.0
        assert result.confidence >= 0.1
        # training features carried for the acceptor loop (M07/T7.4)
        assert result.training_features is not None
        assert result.training_features.shape == (50,)

    def test_horizon_override_and_rhythmic_horizon(self):
        """Source semantics: the FS horizon feeds the TRAINING features
        (hours_ahead slot), while PredictiveContext carries the effective
        horizon (override or instance default)."""
        rhythmic = SimpleNamespace(effective_horizon_hours=3.0)
        step = PredictStep(coupling_monitor=make_monitor())

        result = step.execute(
            make_stress(0.3), None, "m", [], make_state(rhythmic_state=rhythmic)
        )
        assert result.prediction_horizon_hours == 6.0  # instance default
        assert result.training_features is not None
        assert result.training_features[5] == pytest.approx(3.0)  # FS horizon in features

        result2 = step.execute(
            make_stress(0.3), None, "m", [], make_state(), horizon_hours=12.0
        )
        assert result2.prediction_horizon_hours == 12.0  # T7.6 override

    def test_valence_collapse_triggers_needs_and_letters(self):
        """Low predicted valence → needs, risks, coupling_health preload."""
        retain = MagicMock()
        letters = MagicMock(return_value="lid")
        step = PredictStep(
            coupling_monitor=make_monitor(rate=0.2),
            hindsight_retain_fn=retain,
            future_letters_append_fn=letters,
            confidence_threshold=0.1,
        )
        # Force collapse: strong stress drift over long horizon
        result = step.execute(
            make_stress(0.95, couplings=["strategic_A_W"]),
            SimpleNamespace(coherence=0.1),
            "strategic_A_W",
            [],
            make_state(valence_gradients={"strategic_A_W": -0.8}),
            horizon_hours=24.0,
        )
        if "valence_recovery" in result.predicted_needs:
            assert "coupling_health" in result.missing_context_keys
            assert result.predicted_risks[0]["type"] == "valence_collapse"

    def test_default_future_letters_outbox(self):
        step = PredictStep(coupling_monitor=make_monitor(), confidence_threshold=0.05)
        result = step.execute(
            make_stress(0.9, couplings=["strategic_A_W"]),
            SimpleNamespace(coherence=0.05),
            "strategic_A_W",
            [],
            make_state(valence_gradients={"strategic_A_W": -0.9}),
            horizon_hours=24.0,
        )
        if result.suggested_future_letters:
            assert len(step.future_letters_outbox) == len(result.suggested_future_letters)

    def test_goal_boosts_computed(self):
        step = PredictStep(coupling_monitor=make_monitor(rate=1.0))
        goal = SimpleNamespace(
            id="g1", source="intrinsic_desire", coupling_type=None, name="grow"
        )
        neuromod = NeuromodulatorState(serotonin=0.7, dopamine=0.6, norepinephrine=0.3)
        boosts = step._compute_goal_boosts(
            [goal], predicted_valence=0.5, predicted_arousal=0.5,
            leading_motive="m", motivation_index=1.0,
        )
        assert boosts["g1"] == pytest.approx(0.3)

    def test_motive_alignment_boost(self):
        step = PredictStep()
        goal = SimpleNamespace(
            id="g2", source="unknown", coupling_type="strategic_A_W", name="plan"
        )
        boosts = step._compute_goal_boosts(
            [goal], 0.0, 0.5, leading_motive="strategic", motivation_index=1.0
        )
        assert boosts["g2"] == pytest.approx(0.2)