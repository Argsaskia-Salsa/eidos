"""Unit tests for LearnStep (Epic 7.2.9) — acceptor, mastery, SOUL seams."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from eidos_shared.types import NeuromodulatorState

from autonomy_core.steps import AcceptorComparison, LearnResult, LearnStep
from autonomy_core.steps.mastery_detector import MasteryDetector


def make_eval(goal_id: str, status_value: str = "completed"):
    return SimpleNamespace(
        goal_id=goal_id,
        status=SimpleNamespace(value=status_value),
        recommendation="continue",
    )


def make_state(**overrides):
    state = SimpleNamespace(
        actual_valence=None,
        actual_arousal=None,
        actual_clarity=None,
        neuromodulator=None,
        self_efficacy=None,
        metadata={},
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def make_pred_context(valence=0.4, arousal=0.5, clarity=0.7):
    return SimpleNamespace(
        predicted_valence=valence,
        predicted_arousal=arousal,
        predicted_clarity=clarity,
        training_features=None,
        fs=None,
    )


class TestLearnStepEpisodeFinalization:
    def test_completed_goal_finalized_and_tracked(self):
        step = LearnStep(meaning_engine=None)
        episodes = {"g1": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None}}
        step.goal_episodes = episodes

        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
        )

        assert result.completed_goals == ["g1"]
        assert "g1" not in episodes  # cleaned up (source contract)

    def test_meaning_extraction_via_meaning_engine(self):
        meaning = object()
        engine = MagicMock()
        engine.process_episode.return_value = meaning
        integrate = MagicMock()
        step = LearnStep(meaning_engine=engine, integrate_meaning_fn=integrate)
        episodes = {"g1": {"goal": SimpleNamespace(source="valence", motive="m"), "start_time": None, "coupling_states": [], "outcome": None}}

        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            goal_episodes=episodes,
        )

        engine.process_episode.assert_called_once()
        episode_arg = engine.process_episode.call_args[0][0]
        assert episode_arg.outcome == "completed"
        assert episode_arg.final_progress == 1.0
        integrate.assert_called_once()
        assert result.extracted_meanings == [meaning]

    def test_abandoned_and_modified_outcomes(self):
        engine = MagicMock()
        engine.process_episode.return_value = None
        step = LearnStep(meaning_engine=engine)
        episodes = {
            "g1": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None},
            "g2": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None},
        }

        result = step.execute(
            evaluations=[],
            decisions={"continue": [], "modify": [make_eval("g1")], "abandon": [make_eval("g2", "abandoned")]},
            goal_episodes=episodes,
        )

        # Source loop order: continue → abandon → modify
        outcomes = [call[0][0].outcome for call in engine.process_episode.call_args_list]
        assert outcomes == ["abandoned", "modified"]
        assert sorted(result.completed_goals) == ["g1", "g2"]

    def test_unknown_goal_id_is_noop(self):
        step = LearnStep()
        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("ghost")], "modify": [], "abandon": []},
            goal_episodes={},
        )
        assert result.completed_goals == ["ghost"]
        assert result.extracted_meanings == []

    def test_meaning_integration_failure_fail_soft(self):
        engine = MagicMock()
        engine.process_episode.return_value = object()
        integrate = MagicMock(side_effect=RuntimeError("integration down"))
        step = LearnStep(meaning_engine=engine, integrate_meaning_fn=integrate)

        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            goal_episodes={"g1": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None}},
        )

        assert result.completed_goals == ["g1"]  # step did not break


class TestLearnStepAcceptorComparator:
    def test_prediction_errors_computed(self):
        step = LearnStep()
        pred = make_pred_context(valence=0.4, arousal=0.5, clarity=0.7)
        state = make_state(actual_valence=0.1, actual_arousal=0.2, actual_clarity=0.6)
        goal = SimpleNamespace(id="g1", name="grow")
        step.active_goals_ref = [goal]

        errors = step._compare_predicted_vs_actual(
            pred, {"continue": [make_eval("g1")], "modify": [], "abandon": []}, state
        )

        assert "g1" in errors
        assert errors["g1"]["valence_error"] == pytest.approx(0.3)
        assert errors["g1"]["total_error"] == pytest.approx((0.3 + 0.3 + 0.1) / 3)

    def test_motivation_index_scales_learning_rate(self):
        step = LearnStep()
        neuromod = NeuromodulatorState(serotonin=0.5, dopamine=0.8, norepinephrine=0.5)
        pred = make_pred_context()
        state = make_state(actual_valence=0.0, actual_arousal=0.0, actual_clarity=0.0, neuromodulator=neuromod)
        step.active_goals_ref = [SimpleNamespace(id="g1")]

        errors = step._compare_predicted_vs_actual(
            pred, {"continue": [make_eval("g1")], "modify": [], "abandon": []}, state
        )

        expected_scale = 0.5 + neuromod.motivation_index
        assert errors["g1"]["motivation_index"] == neuromod.motivation_index
        assert errors["g1"]["learning_rate_scale"] == expected_scale
        assert errors["g1"]["scaled_total_error"] == pytest.approx(
            errors["g1"]["total_error"] * expected_scale
        )

    def test_fs_outcome_record_used_when_no_state_actuals(self):
        step = LearnStep()
        outcome = SimpleNamespace(measured_valence=0.2, measured_arousal=0.3, measured_clarity=0.4)
        pred = make_pred_context(valence=0.0, arousal=0.0, clarity=0.0)
        pred.fs = SimpleNamespace(outcome_records=[SimpleNamespace(fs_id="g1", **{"measured_valence": 0.2, "measured_arousal": 0.3, "measured_clarity": 0.4})])
        state = make_state()
        step.active_goals_ref = [SimpleNamespace(id="g1")]

        errors = step._compare_predicted_vs_actual(
            pred, {"continue": [make_eval("g1")], "modify": [], "abandon": []}, state
        )

        assert errors["g1"]["valence_error"] == 0.2

    def test_supervised_forward_model_update(self):
        model = MagicMock()
        model.update_from_transition.return_value = 0.05
        step = LearnStep(forward_model=model)
        pred = make_pred_context()
        pred.training_features = [0.1] * 50
        state = make_state(actual_valence=0.1, actual_arousal=0.2, actual_clarity=0.3)
        step.active_goals_ref = [SimpleNamespace(id="g1")]

        errors = step._compare_predicted_vs_actual(
            pred, {"continue": [make_eval("g1")], "modify": [], "abandon": []}, state
        )

        model.update_from_transition.assert_called_once()
        assert errors["g1"]["forward_model_loss"] == 0.05


class TestLearnStepMastery:
    def test_mastery_detection_and_application(self):
        efficacy = MagicMock()
        detector = MagicMock(spec=MasteryDetector)
        detector.detect_from_acceptor_comparison.return_value = [SimpleNamespace(axis="structure", signal=0.6, source="acceptor_comparison", timestamp="t", goal_id="g1")]
        step = LearnStep(mastery_detector=detector)
        step.active_goals_ref = [SimpleNamespace(id="g1", name="grow", description="", motive="structure")]
        state = make_state(self_efficacy=efficacy, actual_valence=0.4, actual_arousal=0.5, actual_clarity=0.7)

        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            predictive_context=make_pred_context(),
            system_state=state,
        )

        detector.detect_from_acceptor_comparison.assert_called_once()
        detector.apply_mastery_events.assert_called_once_with(
            state, detector.detect_from_acceptor_comparison.return_value
        )
        assert result.prediction_errors  # acceptor ran

    def test_mastery_skipped_without_self_efficacy(self):
        detector = MagicMock(spec=MasteryDetector)
        step = LearnStep(mastery_detector=detector)

        step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            predictive_context=make_pred_context(),
            system_state=make_state(),  # self_efficacy None
        )

        detector.detect_from_acceptor_comparison.assert_not_called()


class TestLearnStepSOULSeams:
    def test_update_soul_fn_preferred(self):
        update_soul = MagicMock()
        step = LearnStep(update_soul_fn=update_soul)

        result = step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            goal_episodes={"g1": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None}},
        )

        assert result.soul_updated is True
        update_soul.assert_called_once()
        payload = update_soul.call_args[0][0]
        assert payload["completed_goals"] == ["g1"]

    def test_soul_manager_fallback_signature(self):
        soul_manager = MagicMock()
        step = LearnStep(soul_manager=soul_manager)

        result = step.execute(
            evaluations=[],
            decisions={"continue": [], "modify": [], "abandon": []},
        )

        assert result.soul_updated is True
        soul_manager.update_signature.assert_called_once()

    def test_soul_failure_fail_soft(self):
        update_soul = MagicMock(side_effect=RuntimeError("soul down"))
        step = LearnStep(update_soul_fn=update_soul)

        result = step.execute(
            evaluations=[],
            decisions={"continue": [], "modify": [], "abandon": []},
        )

        assert result.soul_updated is False  # fail-soft, no crash

    def test_outcome_ledger_record_measurement(self):
        ledger = MagicMock()
        step = LearnStep(outcome_ledger=ledger)

        step.execute(
            evaluations=[],
            decisions={"continue": [make_eval("g1")], "modify": [], "abandon": []},
            goal_episodes={"g1": {"goal": None, "start_time": None, "coupling_states": [], "outcome": None}},
            system_state=make_state(actual_valence=0.2, actual_arousal=0.3, actual_clarity=0.4),
        )

        ledger.record_measurement.assert_called_once()
        kwargs = ledger.record_measurement.call_args.kwargs
        assert kwargs["prediction_id"] == "g1"
        assert kwargs["measured_valence"] == 0.2
        assert kwargs["measurement_source"] == "heuristic"