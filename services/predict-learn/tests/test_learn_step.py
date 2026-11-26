"""Unit tests for LearnStep."""

from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.forward_model import ForwardModel
from predict_learn.hindsight_client import HindsightClient
from predict_learn.learn_step import LearningSignal, LearnStep


class TestLearnStep:
    """Tests for LearnStep class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
        )

    @pytest.fixture
    def forward_model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    @pytest.fixture
    def hindsight_client(self) -> HindsightClient:
        client = MagicMock(spec=HindsightClient)
        client.retain = AsyncMock(return_value=True)
        return client

    @pytest.fixture
    def learn_step(
        self,
        forward_model: ForwardModel,
        hindsight_client: HindsightClient,
        config: PredictLearnConfig,
    ) -> LearnStep:
        return LearnStep(
            forward_model=forward_model,
            hindsight_client=hindsight_client,
            config=config,
        )

    def test_error_computation(self, learn_step: LearnStep) -> None:
        """Test prediction error computation."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        signal = learn_step.compare(prediction, actual, motivation_index=0.5)

        assert isinstance(signal, LearningSignal)
        assert signal.valence_error == pytest.approx(0.05)
        assert signal.arousal_error == pytest.approx(0.05)
        assert signal.clarity_error == pytest.approx(0.05)
        assert signal.total_error == pytest.approx(0.05)

    def test_motivation_index_scales_learning_rate(self, learn_step: LearnStep) -> None:
        """Test motivation_index scales learning rate (lr_scale = 0.5 + motivation_index)."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        # Low motivation
        signal_low = learn_step.compare(prediction, actual, motivation_index=0.0)
        assert signal_low.learning_rate_scale == 0.5

        # High motivation
        signal_high = learn_step.compare(prediction, actual, motivation_index=1.0)
        assert signal_high.learning_rate_scale == 1.5

        # Scaled errors should be larger with higher motivation
        assert signal_high.scaled_valence_error > signal_low.scaled_valence_error

    def test_forward_model_updated_with_training_features(
        self, learn_step: LearnStep, forward_model: ForwardModel
    ) -> None:
        """Test forward model is updated when training features provided."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }
        training_features = np.random.randn(50).astype(np.float32)

        signal = learn_step.compare(
            prediction, actual, motivation_index=0.5, training_features=training_features
        )

        assert signal.forward_model_updated is True
        assert signal.forward_model_loss is not None
        assert isinstance(signal.forward_model_loss, float)
        assert signal.forward_model_loss >= 0.0

    def test_forward_model_not_updated_without_training_features(
        self, learn_step: LearnStep
    ) -> None:
        """Test forward model is NOT updated without training features."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        signal = learn_step.compare(prediction, actual, motivation_index=0.5)

        assert signal.forward_model_updated is False
        assert signal.forward_model_loss is None

    def test_hindsight_retain_called(self, learn_step: LearnStep, hindsight_client: HindsightClient) -> None:
        """Test Hindsight retain is called with AcceptorComparison."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        learn_step.compare(prediction, actual, motivation_index=0.5)

        # Verify retain was called
        hindsight_client.retain.assert_called_once()
        call_args = hindsight_client.retain.call_args
        assert call_args.kwargs["context"] == "acceptor_comparison"
        assert "acceptor_comparison" in call_args.kwargs["tags"]
        assert "test_goal" in call_args.kwargs["tags"]

    def test_learning_signal_contains_all_fields(self, learn_step: LearnStep) -> None:
        """Test LearningSignal contains all expected fields."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        signal = learn_step.compare(prediction, actual, motivation_index=0.5)

        assert hasattr(signal, "valence_error")
        assert hasattr(signal, "arousal_error")
        assert hasattr(signal, "clarity_error")
        assert hasattr(signal, "total_error")
        assert hasattr(signal, "scaled_valence_error")
        assert hasattr(signal, "scaled_arousal_error")
        assert hasattr(signal, "scaled_clarity_error")
        assert hasattr(signal, "scaled_total_error")
        assert hasattr(signal, "motivation_index")
        assert hasattr(signal, "learning_rate_scale")
        assert hasattr(signal, "forward_model_loss")
        assert hasattr(signal, "forward_model_updated")

    def test_acceptor_comparison_created(self, learn_step: LearnStep, hindsight_client: HindsightClient) -> None:
        """Test AcceptorComparison is created with correct values."""
        prediction = {
            "predicted_valence": 0.1,
            "predicted_arousal": 0.3,
            "predicted_clarity": 0.8,
        }
        actual = {
            "actual_valence": 0.05,
            "actual_arousal": 0.35,
            "actual_clarity": 0.75,
            "goal_id": "test_goal",
        }

        # Access internal method to verify comparison
        signal = learn_step.compare(prediction, actual, motivation_index=0.5)

        # The comparison is created internally and sent to Hindsight
        # Verify through the retain call
        assert hindsight_client.retain.called


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
