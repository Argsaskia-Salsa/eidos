"""Unit tests for PredictLearnConfig."""

import pytest

from predict_learn.config import PredictLearnConfig


class TestPredictLearnConfig:
    """Tests for PredictLearnConfig."""

    def test_default_values(self) -> None:
        """Test default configuration values."""
        config = PredictLearnConfig()

        assert config.predict_horizon_hours == 6
        assert config.predict_weight == 0.3
        assert config.viability_threshold == 0.5
        assert config.learning_rate == 0.01
        assert config.replay_interval == 50
        assert config.mlp_hidden_dims == [64, 64]
        assert config.mlp_input_dim == 50
        assert config.mlp_output_dim == 3
        assert config.hindsight_recall_budget == "mid"
        assert config.hindsight_recall_top_k == 5
        assert config.mcp_port == 8781

    def test_custom_values(self) -> None:
        """Test custom configuration values."""
        config = PredictLearnConfig(
            predict_horizon_hours=12,
            viability_threshold=0.7,
            learning_rate=0.001,
            mlp_hidden_dims=[128, 128],
            mlp_input_dim=100,
        )

        assert config.predict_horizon_hours == 12
        assert config.viability_threshold == 0.7
        assert config.learning_rate == 0.001
        assert config.mlp_hidden_dims == [128, 128]
        assert config.mlp_input_dim == 100

    def test_env_override(self, monkeypatch) -> None:
        """Test environment variable override."""
        monkeypatch.setenv("PREDICT_LEARN_PREDICT_HORIZON_HOURS", "24")
        monkeypatch.setenv("PREDICT_LEARN_VIABILITY_THRESHOLD", "0.8")
        monkeypatch.setenv("PREDICT_LEARN_LEARNING_RATE", "0.005")

        config = PredictLearnConfig()

        assert config.predict_horizon_hours == 24
        assert config.viability_threshold == 0.8
        assert config.learning_rate == 0.005

    def test_model_config(self) -> None:
        """Test Pydantic model config."""
        config = PredictLearnConfig()

        assert config.model_config["env_prefix"] == "PREDICT_LEARN_"
        assert config.model_config["env_file"] == ".env"
        assert config.model_config["extra"] == "ignore"
        assert config.model_config["case_sensitive"] is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
