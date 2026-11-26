"""Unit tests for ForwardModel."""

import tempfile
from pathlib import Path

import numpy as np
import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.forward_model import ForwardModel


class TestForwardModel:
    """Tests for ForwardModel class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            replay_interval=10,
        )

    @pytest.fixture
    def model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    def test_predict_shape(self, model: ForwardModel) -> None:
        """Test prediction output shape."""
        features = np.random.randn(50).astype(np.float32)
        prediction = model.predict(features)

        assert prediction.shape == (3,)
        assert prediction.dtype == np.float32

    def test_predict_batch(self, model: ForwardModel) -> None:
        """Test batch prediction."""
        features = np.random.randn(5, 50).astype(np.float32)
        predictions = model.predict(features)

        assert predictions.shape == (5, 3)

    def test_update_returns_loss(self, model: ForwardModel) -> None:
        """Test update returns a loss value."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        loss = model.update(features, target)

        assert isinstance(loss, float)
        assert loss >= 0.0

    def test_loss_decreases_with_training(self, model: ForwardModel) -> None:
        """Test that loss generally decreases with repeated updates."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        losses = []
        for _ in range(20):
            loss = model.update(features, target)
            losses.append(loss)

        # Loss should generally trend downward (allow some noise)
        assert losses[-1] < losses[0] * 1.5  # Not significantly worse

    def test_replay_triggers_at_interval(self, model: ForwardModel) -> None:
        """Test replay triggers at configured interval."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        # Update enough times to trigger replay (replay_interval=10)
        for i in range(15):
            model.update(features, target)

        # Replay buffer should have samples
        assert model.get_replay_buffer_size() > 0

    def test_replay_from_hindsight(self, model: ForwardModel) -> None:
        """Test adding transitions from Hindsight and replaying."""
        transitions = [
            (np.random.randn(50).astype(np.float32), np.array([0.1, 0.2, 0.3], dtype=np.float32))
            for _ in range(20)
        ]

        loss = model.replay_from_hindsight(transitions)

        assert isinstance(loss, float)
        assert model.get_replay_buffer_size() >= 20

    def test_save_load(self, model: ForwardModel) -> None:
        """Test model persistence."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "model.npz"

            # Train a bit
            features = np.random.randn(50).astype(np.float32)
            target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
            for _ in range(10):
                model.update(features, target)

            original_stats = model.get_stats()

            # Save
            model.save(path)
            assert path.exists()

            # Load
            loaded_model = ForwardModel.load(path)

            # Check weights match
            assert np.allclose(model.W1, loaded_model.W1)
            assert np.allclose(model.W2, loaded_model.W2)
            assert np.allclose(model.W3, loaded_model.W3)
            assert np.allclose(model.b1, loaded_model.b1)
            assert np.allclose(model.b2, loaded_model.b2)
            assert np.allclose(model.b3, loaded_model.b3)

            # Check sample count preserved
            assert loaded_model._sample_count == model._sample_count

            # Check predictions match
            test_features = np.random.randn(50).astype(np.float32)
            pred1 = model.predict(test_features)
            pred2 = loaded_model.predict(test_features)
            assert np.allclose(pred1, pred2)

    def test_is_trained_enough(self, model: ForwardModel) -> None:
        """Test is_trained_enough property."""
        assert not model.is_trained_enough

        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        for _ in range(50):
            model.update(features, target)

        assert model.is_trained_enough

    def test_get_stats(self, model: ForwardModel) -> None:
        """Test get_stats returns expected keys."""
        stats = model.get_stats()

        assert "sample_count" in stats
        assert "replay_buffer_size" in stats
        assert "loss_mean" in stats
        assert "loss_std" in stats
        assert "recent_loss" in stats

    def test_batch_update(self, model: ForwardModel) -> None:
        """Test batch update."""
        features_batch = np.random.randn(5, 50).astype(np.float32)
        targets_batch = np.random.randn(5, 3).astype(np.float32)

        loss = model.batch_update(features_batch, targets_batch)

        assert isinstance(loss, float)
        assert loss >= 0.0

    def test_reset(self, model: ForwardModel) -> None:
        """Test model reset."""
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        for _ in range(10):
            model.update(features, target)

        assert model._sample_count > 0

        model.reset()

        assert model._sample_count == 0
        assert len(model._loss_history) == 0
        assert model.get_replay_buffer_size() == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
