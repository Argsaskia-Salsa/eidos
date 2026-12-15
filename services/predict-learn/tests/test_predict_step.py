"""Unit tests for PredictStep."""

from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from predict_learn.acceptor import Acceptor
from predict_learn.config import PredictLearnConfig
from predict_learn.forward_model import ForwardModel
from predict_learn.free_energy import ExpectedFreeEnergy
from predict_learn.hindsight_client import HindsightClient, Memory
from predict_learn.predict_step import (
    PredictStep,
    PreventivePlan,
    ScoredCandidate,
)
from predict_learn.surfaces import SurfaceEncoder


class StubForwardModel:
    """Deterministic forward model for exact-value trajectory/UCB tests."""

    def __init__(
        self,
        outputs: list[list[float]] | None = None,
        constant: list[float] | None = None,
    ):
        self.outputs = outputs
        self.constant = constant
        self.calls: list[np.ndarray] = []

    def predict(self, features):
        self.calls.append(np.asarray(features, dtype=np.float32).copy())
        if self.constant is not None:
            return np.asarray(self.constant, dtype=np.float32)
        idx = min(len(self.calls) - 1, len(self.outputs) - 1)
        return np.asarray(self.outputs[idx], dtype=np.float32)

    def get_input_dim(self) -> int:
        return 53


class EffectValueStub(StubForwardModel):
    """Value keyed on the effect_network_call slot (flat index 39):

    candidates carrying effects={"network_call": >0.5} predict valence 0.9,
    all others predict 0.1 — used to make UCB winner identity deterministic.
    """

    def predict(self, features):
        self.calls.append(np.asarray(features, dtype=np.float32).copy())
        high = float(np.asarray(features).reshape(-1)[39]) > 0.5
        return np.asarray([0.9 if high else 0.1, 0.0, 0.5], dtype=np.float32)


class TestPredictStepTrajectory:
    """Tests for Phase 4.8 predict_trajectory (horizon=5, discount=0.95)."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(mlp_input_dim=53)

    @pytest.fixture
    def system_state(self) -> dict:
        return {"valence": 0.1, "arousal": 0.3, "clarity": 0.8}

    def test_default_horizon_is_5(self, config: PredictLearnConfig) -> None:
        assert config.predict_horizon_steps == 5
        stub = StubForwardModel(constant=[0.4, -0.2, 0.6])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        traj = step.predict_trajectory(np.zeros(53, dtype=np.float32))
        assert traj.horizon == 5
        assert len(traj.steps) == 5
        assert [s.step for s in traj.steps] == [1, 2, 3, 4, 5]

    def test_default_discount_is_095(self, config: PredictLearnConfig) -> None:
        assert config.predict_discount == 0.95
        stub = StubForwardModel(constant=[0.4, -0.2, 0.6])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        traj = step.predict_trajectory(np.zeros(53, dtype=np.float32))
        assert traj.discount == pytest.approx(0.95)

    def test_discount_applied_exact(self, config: PredictLearnConfig) -> None:
        """Constant prediction v: step t discounted value == 0.95^t * v."""
        stub = StubForwardModel(constant=[0.4, -0.2, 0.6])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        traj = step.predict_trajectory(np.zeros(53, dtype=np.float32))
        for s in traj.steps:
            assert s.value == pytest.approx(0.4)
            assert s.discounted_value == pytest.approx((0.95**s.step) * 0.4)
        expected_total = 0.4 * sum(0.95**t for t in range(1, 6))
        assert traj.total_discounted_value == pytest.approx(expected_total)

    def test_state_rolled_forward_between_steps(self, config: PredictLearnConfig) -> None:
        """Each step's prediction overwrites the state block for the next step."""
        stub = StubForwardModel(
            outputs=[
                [0.1, 0.2, 0.3],
                [0.4, 0.5, 0.6],
                [0.7, 0.8, 0.9],
                [-0.1, -0.2, -0.3],
                [0.0, 0.0, 1.0],
            ]
        )
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        vec = np.full(53, 0.5, dtype=np.float32)
        traj = step.predict_trajectory(vec)
        assert len(stub.calls) == 5
        # First call sees the original state block
        assert stub.calls[0][0:3].tolist() == [0.5, 0.5, 0.5]
        # Second call sees the first prediction as its state
        assert stub.calls[1][0:3].tolist() == pytest.approx([0.1, 0.2, 0.3])
        assert stub.calls[2][0:3].tolist() == pytest.approx([0.4, 0.5, 0.6])
        # Context features stay fixed
        assert np.all(stub.calls[1][3:] == 0.5)
        # Original vector not mutated
        assert np.all(vec == 0.5)
        assert [s.predicted_valence for s in traj.steps] == pytest.approx(
            [0.1, 0.4, 0.7, -0.1, 0.0]
        )

    def test_custom_horizon_and_discount(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[1.0, 0.0, 0.0])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        traj = step.predict_trajectory(np.zeros(53, dtype=np.float32), horizon=3, discount=0.5)
        assert len(traj.steps) == 3
        assert traj.total_discounted_value == pytest.approx(0.5 + 0.25 + 0.125)

    def test_invalid_horizon_raises(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.0, 0.0, 0.0])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        with pytest.raises(ValueError):
            step.predict_trajectory(np.zeros(53, dtype=np.float32), horizon=0)
        with pytest.raises(ValueError):
            step.predict_trajectory(np.zeros(53, dtype=np.float32), horizon=-3)

    def test_invalid_discount_raises(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.0, 0.0, 0.0])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        for bad in (0.0, -0.5, 1.5):
            with pytest.raises(ValueError):
                step.predict_trajectory(np.zeros(53, dtype=np.float32), discount=bad)

    def test_trajectory_to_dict(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.2, 0.3, 0.4])
        step = PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)
        traj = step.predict_trajectory(np.zeros(53, dtype=np.float32), horizon=2)
        d = traj.to_dict()
        assert d["horizon"] == 2
        assert len(d["steps"]) == 2
        assert set(d["steps"][0]) == {
            "step",
            "predicted_valence",
            "predicted_arousal",
            "predicted_clarity",
            "value",
            "discounted_value",
        }

    def test_real_model_produces_valid_predictions(self, config: PredictLearnConfig) -> None:
        """G3: horizon=5 produces valid (finite, 3-channel) predictions."""
        model = ForwardModel(
            PredictLearnConfig(
                mlp_input_dim=53, mlp_hidden_dims=[16, 16], mlp_output_dim=3, learning_rate=0.01
            )
        )
        step = PredictStep(forward_model=model, acceptor=MagicMock(), config=config)
        encoder = SurfaceEncoder()
        vec = encoder.encode({"valence": 0.2, "arousal": 0.4}, {"id": "a1", "op": "tool_call"})
        traj = step.predict_trajectory(vec)
        assert traj.horizon == 5
        for s in traj.steps:
            assert np.isfinite(s.predicted_valence)
            assert np.isfinite(s.predicted_arousal)
            assert np.isfinite(s.predicted_clarity)
            assert np.isfinite(s.discounted_value)
        assert np.isfinite(traj.total_discounted_value)


class TestPredictStepUCB:
    """Tests for Phase 4.8 UCB-style select_action."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(mlp_input_dim=53, ucb_exploration_weight=1.0)

    @pytest.fixture
    def system_state(self) -> dict:
        return {"valence": 0.1, "arousal": 0.3, "clarity": 0.8}

    def _step(self, stub: StubForwardModel, config: PredictLearnConfig) -> PredictStep:
        return PredictStep(forward_model=stub, acceptor=MagicMock(), config=config)

    def test_select_action_returns_all_sorted(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        candidates = [{"id": "b2", "type": "goal"}, {"id": "a1", "type": "exploration"}]
        ranked = step.select_action(candidates, {"valence": 0.1})
        assert len(ranked) == 2
        # Equal values + equal bonuses -> deterministic tie-break by candidate_id
        assert [s.candidate_id for s in ranked] == ["a1", "b2"]
        assert all(isinstance(s, ScoredCandidate) for s in ranked)

    def test_score_is_value_plus_bonus(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.3, 0.1, 0.7])
        step = self._step(stub, config)
        ranked = step.select_action([{"id": "x"}], {})
        s = ranked[0]
        assert s.value == pytest.approx(0.3)
        assert s.score == pytest.approx(s.value + s.exploration_bonus)
        assert s.predicted_state["valence"] == pytest.approx(0.3)
        assert s.predicted_state["arousal"] == pytest.approx(0.1)
        assert s.predicted_state["clarity"] == pytest.approx(0.7)

    def test_selection_recorded(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        step.select_action([{"id": "a1"}, {"id": "a2"}], {})
        assert step.get_visit_counts() == {"a1": 1}

    def test_note_selection_false_records_nothing(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        step.select_action([{"id": "a1"}], {}, note_selection=False)
        assert step.get_visit_counts() == {}

    def test_unvisited_bonus_exceeds_visited(self, config: PredictLearnConfig) -> None:
        """UCB: after a1 is selected once, its bonus decays below unvisited a2."""
        import math

        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        candidates = [{"id": "a1"}, {"id": "a2"}]
        round1 = step.select_action(candidates, {})
        # Round 1: t=1, all unvisited -> bonus = sqrt(log(2)/1)
        expected_first_bonus = math.sqrt(math.log(2))
        for s in round1:
            assert s.exploration_bonus == pytest.approx(expected_first_bonus)
        assert step.get_visit_counts() == {"a1": 1}

        round2 = step.select_action(candidates, {})
        by_id = {s.candidate_id: s for s in round2}
        # t=2: visited a1 -> sqrt(log(3)/2); unvisited a2 -> sqrt(log(3)/1)
        assert by_id["a1"].exploration_bonus == pytest.approx(math.sqrt(math.log(3) / 2))
        assert by_id["a2"].exploration_bonus == pytest.approx(math.sqrt(math.log(3)))
        assert by_id["a2"].exploration_bonus > by_id["a1"].exploration_bonus

    def test_bonus_decays_for_repeated_winner(self, config: PredictLearnConfig) -> None:
        import math

        # 'hi' candidate always predicts higher value -> wins every round
        step = self._step(EffectValueStub(), config)
        candidates = [{"id": "hi", "effects": {"network_call": 1.0}}, {"id": "lo"}]
        for _ in range(4):
            step.select_action(candidates, {})
        counts = step.get_visit_counts()
        assert counts == {"hi": 4}  # 'lo' never selected -> no key

        ranked = step.select_action(candidates, {}, note_selection=False)
        by_id = {s.candidate_id: s for s in ranked}
        # t=5: hi visited 4x -> sqrt(log(6)/5); lo never -> sqrt(log(6)/1)
        assert by_id["hi"].exploration_bonus == pytest.approx(math.sqrt(math.log(6) / 5))
        assert by_id["lo"].exploration_bonus == pytest.approx(math.sqrt(math.log(6)))
        # hi still wins: value gap 0.8 > bonus gap 0.74
        assert ranked[0].candidate_id == "hi"

    def test_value_gap_dominates_ranking(self, config: PredictLearnConfig) -> None:
        """A large value gap outranks the exploration bonus."""
        step = self._step(EffectValueStub(), config)
        ranked = step.select_action(
            [{"id": "hi", "effects": {"network_call": 1.0}}, {"id": "lo"}], {}
        )
        by_id = {s.candidate_id: s for s in ranked}
        assert by_id["hi"].value == pytest.approx(0.9)
        assert by_id["lo"].value == pytest.approx(0.1)
        # 0.8 value gap dominates: both unvisited -> equal bonus, hi ranks first
        assert ranked[0].candidate_id == "hi"

    def test_empty_candidates(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.0, 0.0, 0.0])
        step = self._step(stub, config)
        assert step.select_action([], {}) == []

    def test_missing_id_gets_positional_fallback(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        ranked = step.select_action([{"type": "goal"}], {})
        assert ranked[0].candidate_id == "cand_0"

    def test_reset_visits(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        step.select_action([{"id": "a1"}], {})
        assert step.get_visit_counts() != {}
        step.reset_visits()
        assert step.get_visit_counts() == {}

    def test_get_visit_counts_is_copy(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        step.select_action([{"id": "a1"}], {})
        counts = step.get_visit_counts()
        counts["a1"] = 999
        assert step.get_visit_counts()["a1"] == 1

    def test_select_action_uses_53dim_surface(self, config: PredictLearnConfig) -> None:
        stub = StubForwardModel(constant=[0.5, 0.0, 0.5])
        step = self._step(stub, config)
        step.select_action(
            [{"id": "a1", "op": "tool_call", "effects": {"network_call": 0.3}}],
            {"valence": 0.2, "stress": {"source": "A_W"}},
        )
        assert len(stub.calls) == 1
        assert stub.calls[0].shape == (53,)


class TestExpectedFreeEnergy:
    """Tests for Phase 4.8 ExpectedFreeEnergy (epistemic + pragmatic value)."""

    @pytest.fixture
    def efe(self) -> ExpectedFreeEnergy:
        return ExpectedFreeEnergy()

    def test_risk_exact(self, efe: ExpectedFreeEnergy) -> None:
        predicted = {"valence": 0.8, "arousal": 0.2, "clarity": 0.5}
        desired = {"valence": 0.5, "arousal": 0.3, "clarity": 0.7}
        # uniform channel weights (1/3 each): (0.3 + 0.1 + 0.2) / 3
        assert efe.compute_risk(predicted, desired) == pytest.approx(0.2)

    def test_risk_missing_channel_treated_as_zero(self, efe: ExpectedFreeEnergy) -> None:
        risk = efe.compute_risk({"valence": 0.5}, {"valence": 0.0, "arousal": 0.0, "clarity": 0.0})
        # only valence contributes: (1/3)*0.5
        assert risk == pytest.approx(0.5 / 3)

    def test_ambiguity_low_confidence_is_high(self, efe: ExpectedFreeEnergy) -> None:
        # confidence 0 + formation 0 + novelty 1 -> all three terms max -> 1.0
        assert efe.compute_ambiguity(0.0, formation_rate=0.0, novelty=1.0) == pytest.approx(1.0)
        # confidence 0 alone contributes 1/3 of the mixture
        assert efe.compute_ambiguity(0.0) == pytest.approx(1.0 / 3)

    def test_ambiguity_high_confidence_hits_floor(self, efe: ExpectedFreeEnergy) -> None:
        # confidence 1, formation 1, novelty 0 -> 0 clamped to min_ambiguity
        assert efe.compute_ambiguity(1.0, formation_rate=1.0, novelty=0.0) == pytest.approx(0.1)

    def test_ambiguity_novelty_increases(self, efe: ExpectedFreeEnergy) -> None:
        low = efe.compute_ambiguity(0.5, novelty=0.0)
        high = efe.compute_ambiguity(0.5, novelty=1.0)
        assert high > low

    def test_ambiguity_low_formation_rate_increases(self, efe: ExpectedFreeEnergy) -> None:
        low = efe.compute_ambiguity(0.5, formation_rate=1.0)
        high = efe.compute_ambiguity(0.5, formation_rate=0.0)
        assert high > low

    def test_ambiguity_clamped_to_unit(self, efe: ExpectedFreeEnergy) -> None:
        assert efe.compute_ambiguity(0.0, formation_rate=0.0, novelty=1.0) == pytest.approx(1.0)

    def test_G_decomposition(self, efe: ExpectedFreeEnergy) -> None:
        breakdown = efe.compute_G(
            predicted_outcome={"valence": 0.8, "arousal": 0.2, "clarity": 0.5},
            desired_state={"valence": 0.5, "arousal": 0.3, "clarity": 0.7},
            prediction_confidence=0.5,
        )
        assert breakdown.G == pytest.approx(breakdown.pragmatic_value + breakdown.epistemic_value)
        assert breakdown.pragmatic_value == pytest.approx(breakdown.risk)  # weight 1.0
        assert breakdown.epistemic_value == pytest.approx(breakdown.ambiguity)

    def test_custom_weights(self) -> None:
        efe = ExpectedFreeEnergy(risk_weight=2.0, ambiguity_weight=0.5)
        breakdown = efe.compute_G(
            predicted_outcome={"valence": 1.0, "arousal": 0.0, "clarity": 0.0},
            desired_state={"valence": 0.0, "arousal": 0.0, "clarity": 0.0},
            prediction_confidence=1.0,
        )
        # risk = (1/3)*1.0; pragmatic = 2/3; ambiguity = 0.1 (floor); epistemic = 0.05
        assert breakdown.pragmatic_value == pytest.approx(2.0 / 3)
        assert breakdown.epistemic_value == pytest.approx(0.05)
        assert breakdown.G == pytest.approx(2.0 / 3 + 0.05)

    def test_rank_candidates_sorted_by_G(self, efe: ExpectedFreeEnergy) -> None:
        candidates = [
            {"id": "bad", "predicted_outcome": {"valence": -1.0}, "prediction_confidence": 0.1},
            {"id": "good", "predicted_outcome": {"valence": 0.5}, "prediction_confidence": 0.9},
            {"id": "mid", "predicted_outcome": {"valence": 0.0}, "prediction_confidence": 0.5},
        ]
        ranked = efe.rank_candidates(candidates)
        assert [c["id"] for c in ranked] == ["good", "mid", "bad"]
        assert ranked[0]["free_energy"].G < ranked[-1]["free_energy"].G

    def test_rank_candidates_empty(self, efe: ExpectedFreeEnergy) -> None:
        assert efe.rank_candidates([]) == []

    def test_breakdown_to_dict(self, efe: ExpectedFreeEnergy) -> None:
        breakdown = efe.compute_G({}, {"valence": 0.0}, 0.5)
        d = breakdown.to_dict()
        assert set(d) == {"G", "risk", "ambiguity", "pragmatic_value", "epistemic_value"}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestPredictStep:
    """Tests for PredictStep class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            viability_threshold=0.5,
            predict_horizon_hours=6,
            hindsight_recall_budget="mid",
            hindsight_recall_top_k=5,
        )

    @pytest.fixture
    def forward_model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    @pytest.fixture
    def acceptor(self, config: PredictLearnConfig) -> Acceptor:
        return Acceptor(config)

    @pytest.fixture
    def hindsight_client(self) -> HindsightClient:
        client = MagicMock(spec=HindsightClient)
        client.recall = AsyncMock(return_value=[])
        return client

    @pytest.fixture
    def predict_step(
        self,
        forward_model: ForwardModel,
        acceptor: Acceptor,
        hindsight_client: HindsightClient,
        config: PredictLearnConfig,
    ) -> PredictStep:
        return PredictStep(
            forward_model=forward_model,
            acceptor=acceptor,
            hindsight_client=hindsight_client,
            config=config,
        )

    @pytest.fixture
    def system_state(self) -> dict:
        return {
            "valence": 0.1,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.2,
            "coupling_formation_rate": 1.0,
            "valence_gradients": {"tactical_A_W": 0.2, "ethical_A_O": 0.1},
            "leading_motive": "strategic",
            "active_goals": [
                {"id": "goal1", "source": "valence"},
                {"id": "goal2", "source": "error_pressure"},
            ],
            "stress": {"source": "A_W", "couplings_affected": ["tactical_A_W"]},
        }

    @pytest.fixture
    def action_candidates(self) -> list[dict]:
        return [
            {
                "id": "act1",
                "type": "valence_recovery",
                "description": "Engage ethical_A_O coupling for valence recovery",
                "params": {"intensity": "moderate"},
            },
            {
                "id": "act2",
                "type": "goal_pursuit",
                "description": "Pursue goal goal1 via tactical_A_W",
                "params": {"goal_id": "goal1"},
            },
            {
                "id": "act3",
                "type": "exploration",
                "description": "Exploratory coupling formation for continual learning",
                "params": {"intensity": "low"},
            },
        ]

    def test_generates_plans(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
    ) -> None:
        """Test that preventive_branching generates plans."""
        plans = predict_step.preventive_branching(action_candidates, system_state)

        assert isinstance(plans, list)
        # At least some plans should be generated (depends on viability)
        for plan in plans:
            assert isinstance(plan, PreventivePlan)
            assert "id" in plan.action
            assert "type" in plan.action
            assert "predicted_state" in plan.__dict__
            assert "acceptor_score" in plan.__dict__
            assert "confidence" in plan.__dict__

    def test_filters_by_viability(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
    ) -> None:
        """Test that plans are filtered by viability threshold."""
        plans = predict_step.preventive_branching(action_candidates, system_state)

        for plan in plans:
            assert plan.acceptor_score.viability >= predict_step.viability_threshold

    def test_confidence_boost_from_hindsight(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
        hindsight_client: HindsightClient,
    ) -> None:
        """Test Hindsight confidence boost is applied."""
        # Mock Hindsight to return memories with scores
        hindsight_client.recall.return_value = [
            Memory(id="m1", content="memory1", score=0.8, tags=[], metadata={}),
            Memory(id="m2", content="memory2", score=0.6, tags=[], metadata={}),
        ]

        plans = predict_step.preventive_branching(action_candidates, system_state)

        # Should have called Hindsight recall
        assert hindsight_client.recall.call_count == len(action_candidates)

        for plan in plans:
            # Confidence should include hindsight boost
            assert plan.hindsight_confidence_boost >= 0.0

    def test_predicted_state_has_required_keys(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
    ) -> None:
        """Test predicted state contains valence, arousal, clarity, confidence."""
        plans = predict_step.preventive_branching(action_candidates, system_state)

        for plan in plans:
            state = plan.predicted_state
            assert "valence" in state
            assert "arousal" in state
            assert "clarity" in state
            assert "confidence" in state
            assert isinstance(state["valence"], float)
            assert isinstance(state["arousal"], float)
            assert isinstance(state["clarity"], float)
            assert isinstance(state["confidence"], float)
            assert 0.0 <= state["confidence"] <= 1.0

    def test_acceptor_score_in_plan(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
    ) -> None:
        """Test each plan includes acceptor score."""
        plans = predict_step.preventive_branching(action_candidates, system_state)

        for plan in plans:
            score = plan.acceptor_score
            assert hasattr(score, "viability")
            assert hasattr(score, "valence")
            assert hasattr(score, "arousal")
            assert hasattr(score, "clarity")
            assert 0.0 <= score.viability <= 1.0

    def test_empty_candidates_returns_empty_list(
        self,
        predict_step: PredictStep,
        system_state: dict,
    ) -> None:
        """Test empty action candidates returns empty list."""
        plans = predict_step.preventive_branching([], system_state)
        assert plans == []

    def test_features_built_correctly(
        self,
        predict_step: PredictStep,
        action_candidates: list[dict],
        system_state: dict,
    ) -> None:
        """Test feature vector has correct dimension."""
        candidate = action_candidates[0]
        features = predict_step._build_features(candidate, system_state)

        assert features.shape == (50,)
        assert features.dtype == np.float32


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
