"""Unit tests for PredictStep."""

from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from predict_learn.acceptor import Acceptor
from predict_learn.config import PredictLearnConfig
from predict_learn.forward_model import ForwardModel
from predict_learn.hindsight_client import HindsightClient, Memory
from predict_learn.predict_step import PredictStep, PreventivePlan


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
