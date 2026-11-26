"""Unit tests for MCP Server."""

from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from predict_learn.acceptor import Acceptor
from predict_learn.config import PredictLearnConfig
from predict_learn.continual import ContinualCouplingFormation
from predict_learn.forward_model import ForwardModel
from predict_learn.hindsight_client import HindsightClient
from predict_learn.learn_step import LearnStep
from predict_learn.mcp_server import (
    continual_step,
    health_check,
    initialize_services,
    learn,
    model_status,
    predict,
)
from predict_learn.predict_step import PredictStep


class TestMCPServer:
    """Tests for MCP Server tools."""

    @pytest.fixture(autouse=True)
    def reset_globals(self) -> None:
        """Reset global service instances before each test."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._forward_model = None
        mcp_module._acceptor = None
        mcp_module._predict_step = None
        mcp_module._learn_step = None
        mcp_module._continual = None
        mcp_module._hindsight_client = None
        mcp_module._config = None

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            viability_threshold=0.5,
            hindsight_url="http://localhost:8888",
            hindsight_bank="hermes",
        )

    @pytest.fixture
    def mock_hindsight(self) -> AsyncMock:
        mock = AsyncMock(spec=HindsightClient)
        mock.recall = AsyncMock(return_value=[])
        mock.retain = AsyncMock(return_value=True)
        mock.health_check = AsyncMock(return_value=True)
        return mock

    def test_initialize_services(self, config: PredictLearnConfig) -> None:
        """Test services initialize correctly."""
        initialize_services(config)

        from predict_learn.mcp_server import (
            _acceptor,
            _config,
            _continual,
            _forward_model,
            _hindsight_client,
            _learn_step,
            _predict_step,
        )

        assert _config is config
        assert isinstance(_forward_model, ForwardModel)
        assert isinstance(_acceptor, Acceptor)
        assert isinstance(_predict_step, PredictStep)
        assert isinstance(_learn_step, LearnStep)
        assert isinstance(_continual, ContinualCouplingFormation)
        assert isinstance(_hindsight_client, HindsightClient)

    @pytest.mark.asyncio
    async def test_predict_tool(
        self,
        config: PredictLearnConfig,
    ) -> None:
        """Test predict tool returns preventive plans."""
        import predict_learn.mcp_server as mcp_module

        # Use sync mock for Hindsight client
        class MockHindsightClient:
            def recall(self, query, budget="mid", top_k=5):
                return []
            def retain(self, content, context="", tags=None):
                return True
            async def health_check(self):
                return True

        mock_hindsight = MockHindsightClient()

        # Initialize with mock hindsight
        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = mock_hindsight
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=None,
            config=config,
        )

        # Mock forward model to return high viability predictions
        mcp_module._forward_model.predict = MagicMock(return_value=np.array([0.1, 0.3, 0.8], dtype=np.float32))

        candidates = [
            {
                "id": "act1",
                "type": "valence_recovery",
                "description": "Engage ethical_A_O coupling",
                "params": {"intensity": "moderate"},
            }
        ]
        state = {
            "valence": 0.1,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.2,
            "coupling_formation_rate": 1.0,
            "valence_gradients": {},
            "leading_motive": "strategic",
            "active_goals": [],
            "stress": {"source": "A_W", "couplings_affected": []},
        }

        result = await predict(candidates, state)

        assert isinstance(result, list)
        for plan in result:
            assert "action" in plan
            assert "predicted_state" in plan
            assert "acceptor_score" in plan
            assert "confidence" in plan
            assert "hindsight_confidence_boost" in plan

    @pytest.mark.asyncio
    async def test_learn_tool(
        self,
        config: PredictLearnConfig,
        mock_hindsight: AsyncMock,
    ) -> None:
        """Test learn tool returns learning signal."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = mock_hindsight
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=None,
            config=config,
        )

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
            "motivation_index": 0.5,
        }

        result = await learn(prediction, actual)

        assert "learning_signal" in result
        assert "forward_model_loss" in result
        assert "forward_model_updated" in result

        signal = result["learning_signal"]
        assert "valence_error" in signal
        assert "arousal_error" in signal
        assert "clarity_error" in signal
        assert "total_error" in signal
        assert "scaled_valence_error" in signal
        assert "scaled_arousal_error" in signal
        assert "scaled_clarity_error" in signal
        assert "scaled_total_error" in signal
        assert "motivation_index" in signal
        assert "learning_rate_scale" in signal

    @pytest.mark.asyncio
    async def test_learn_tool_with_training_features(
        self,
        config: PredictLearnConfig,
        mock_hindsight: AsyncMock,
    ) -> None:
        """Test learn tool updates forward model when training_features provided."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = mock_hindsight
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=None,
            config=config,
        )

        import numpy as np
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
            "motivation_index": 0.5,
            "training_features": np.random.randn(50).astype(np.float32).tolist(),
        }

        result = await learn(prediction, actual)

        assert result["forward_model_updated"] is True
        assert result["forward_model_loss"] is not None

    @pytest.mark.asyncio
    async def test_model_status_tool(
        self,
        config: PredictLearnConfig,
    ) -> None:
        """Test model_status tool returns forward model stats."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = MagicMock()
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mcp_module._hindsight_client,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mcp_module._hindsight_client,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=None,
            config=config,
        )

        result = await model_status()

        assert "forward_model" in result
        assert "continual_formation" in result
        assert "model_path" in result
        assert "is_trained_enough" in result

        fm_stats = result["forward_model"]
        assert "sample_count" in fm_stats
        assert "replay_buffer_size" in fm_stats
        assert "loss_mean" in fm_stats
        assert "loss_std" in fm_stats
        assert "recent_loss" in fm_stats

    @pytest.mark.asyncio
    async def test_continual_step_tool(
        self,
        config: PredictLearnConfig,
    ) -> None:
        """Test continual_step tool."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = MagicMock()
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mcp_module._hindsight_client,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mcp_module._hindsight_client,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=MagicMock(process_episode=MagicMock(return_value=MagicMock(confidence=0.9))),
            config=config,
        )

        result = await continual_step(
            stress_level=0.5,
            prediction_errors={"tactical_A_W": 0.5},
        )

        assert "new_couplings" in result
        assert "status" in result

    @pytest.mark.asyncio
    async def test_health_check_tool(
        self,
        config: PredictLearnConfig,
        mock_hindsight: AsyncMock,
    ) -> None:
        """Test health_check tool."""
        import predict_learn.mcp_server as mcp_module

        mcp_module._config = config
        mcp_module._forward_model = ForwardModel(config)
        mcp_module._acceptor = Acceptor(config)
        mcp_module._hindsight_client = mock_hindsight
        mcp_module._predict_step = PredictStep(
            forward_model=mcp_module._forward_model,
            acceptor=mcp_module._acceptor,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._learn_step = LearnStep(
            forward_model=mcp_module._forward_model,
            hindsight_client=mock_hindsight,
            config=config,
        )
        mcp_module._continual = ContinualCouplingFormation(
            forward_model=mcp_module._forward_model,
            meaning_engine=None,
            config=config,
        )

        result = await health_check()

        assert "status" in result
        assert "services" in result
        assert result["status"] == "healthy"
        assert result["services"]["forward_model"] is True
        assert result["services"]["acceptor"] is True
        assert result["services"]["predict_step"] is True
        assert result["services"]["learn_step"] is True
        assert result["services"]["continual_formation"] is True
        assert result["services"]["hindsight_client"] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
