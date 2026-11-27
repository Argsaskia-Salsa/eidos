"""Full integration test for autonomy-core tick cycle."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.state import StateVector
from autonomy_core.mcp_client import (
    ApperceptionClient,
    PredictLearnClient,
    ReflexdClient,
)
from autonomy_core.tick import create_core
from eidos_shared.types import ApperceptionResult, ApperceptionMode, PreventivePlan, SystemState, StressSource


class TestFullTickCycle:
    """Integration test for full tick cycle: PERCEIVE → PREDICT → GOVERNANCE → ACTIVATE → LEARN → PERSIST"""

    @pytest.fixture
    def mock_apperception_client(self):
        client = MagicMock(spec=ApperceptionClient)
        client.apperceive = AsyncMock(return_value=ApperceptionResult(
            mode=ApperceptionMode.NORMAL,
            coherence=0.8,
            synthesized_mass={"action": {"type": "test_action"}},
            stress_level=0.2,
        ))
        client.health_check = AsyncMock(return_value=True)
        return client

    @pytest.fixture
    def mock_predict_learn_client(self):
        client = MagicMock(spec=PredictLearnClient)
        client.predict = AsyncMock(return_value=[
            PreventivePlan(
                action={"type": "preventive", "target": "atrophy"},
                predicted_state={"formation_rate": 1.0},
                acceptor_score={"score": 0.8},
                confidence=0.75,
            )
        ])
        client.learn = AsyncMock(return_value={"learned": True})
        client.model_status = AsyncMock(return_value={"status": "ready"})
        client.health_check = AsyncMock(return_value=True)
        return client

    @pytest.fixture
    def mock_reflexd_client(self):
        client = MagicMock(spec=ReflexdClient)
        client.execute_tool = AsyncMock(return_value={"success": True})
        client.move_head = AsyncMock(return_value={"success": True})
        client.set_face = AsyncMock(return_value={"success": True})
        client.set_led = AsyncMock(return_value={"success": True})
        client.speak = AsyncMock(return_value={"success": True})
        client.get_robot_state = AsyncMock(return_value={"status": "ok"})
        client.health_check = AsyncMock(return_value=True)
        return client

    @pytest.fixture
    def autonomy_core(self, mock_apperception_client, mock_predict_learn_client, mock_reflexd_client):
        with patch("autonomy_core.tick.ApperceptionClient", return_value=mock_apperception_client):
            with patch("autonomy_core.tick.PredictLearnClient", return_value=mock_predict_learn_client):
                with patch("autonomy_core.tick.ReflexdClient", return_value=mock_reflexd_client):
                    core = asyncio.run(create_core())
                    yield core

    @pytest.mark.asyncio
    async def test_full_tick_cycle_perceive_predict_governance(
        self, autonomy_core, mock_apperception_client, mock_predict_learn_client
    ):
        """Test tick cycle: PERCEIVE → PREDICT → GOVERNANCE (no action due to empty agenda)"""
        initial_state = StateVector(
            timestamp=datetime.now(UTC),
            valence=0.1,
            arousal=0.2,
            clarity=0.8,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="exploration",
            coupling_formation_rate=0.8,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={"exploration": 0.5, "safety": -0.1},
            prediction_error_rate=0.1,
            prers_scores={},
            active_couplings={},
        )

        autonomy_core.state = initial_state

        result = await autonomy_core.autonomous_tick(external_input={"test": "input"})

        assert result is not None
        assert isinstance(result, TickResult)

        mock_apperception_client.apperceive.assert_called_once()
        mock_predict_learn_client.predict.assert_called_once()

        updated_state = autonomy_core.state
        assert updated_state is not None
        assert updated_state.timestamp >= initial_state.timestamp

    @pytest.mark.asyncio
    async def test_state_vector_persists_every_tick(self, autonomy_core, tmp_path):
        """Test StateVector persists every tick via state_persistence"""
        initial_state = StateVector(
            timestamp=datetime.now(UTC),
            valence=0.1,
            arousal=0.2,
            clarity=0.8,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="exploration",
            coupling_formation_rate=0.8,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={"exploration": 0.5, "safety": -0.1},
            prediction_error_rate=0.1,
            prers_scores={},
            active_couplings={},
        )

        autonomy_core.state = initial_state
        # Use tmp_path for the state file - ensure parent directory exists
        state_path = tmp_path / "state_vector.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        autonomy_core.state_persistence.path = state_path

        result = await autonomy_core.autonomous_tick(external_input={"test": "input"})

        # Check if state was persisted successfully
        assert result.state_persisted is True, f"State not persisted, error: {result.error}"

        # State is saved at the end of the tick
        assert state_path.exists(), f"State file not created at {state_path}"

        import json
        with open(state_path, "r") as f:
            saved_data = json.load(f)

        assert "valence" in saved_data
        assert "arousal" in saved_data
        assert "clarity" in saved_data

    @pytest.mark.asyncio
    async def test_governance_blocks_unsafe_actions(self, autonomy_core, mock_reflexd_client):
        """Test Three-Filter Protocol blocks unsafe actions in integration test"""
        autonomy_core.state = StateVector(
            timestamp=datetime.now(UTC),
            valence=-0.8,
            arousal=0.9,
            clarity=0.1,
            stress_level=0.9,
            stress_source=StressSource.A_W,
            leading_motive="distress",
            coupling_formation_rate=0.05,
            ethical_A_O_idle_hours=15.0,
            valence_gradients={"exploration": -0.8, "safety": -0.9},
            prediction_error_rate=0.5,
            prers_scores={},
            active_couplings={},
        )

        result = await autonomy_core.autonomous_tick(external_input={"dangerous": "action"})

        assert result is not None
        mock_reflexd_client.execute_tool.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_errors_in_logs_during_tick(self, autonomy_core, caplog):
        """Test no errors in logs during tick cycle"""
        autonomy_core.state = StateVector(
            timestamp=datetime.now(UTC),
            valence=0.1,
            arousal=0.2,
            clarity=0.8,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="exploration",
            coupling_formation_rate=0.8,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={"exploration": 0.5, "safety": -0.1},
            prediction_error_rate=0.1,
            prers_scores={},
            active_couplings={},
        )

        with caplog.at_level("ERROR"):
            await autonomy_core.autonomous_tick(external_input={"test": "input"})

        error_logs = [record for record in caplog.records if record.levelname == "ERROR"]
        assert len(error_logs) == 0, f"Errors found in logs: {[r.message for r in error_logs]}"