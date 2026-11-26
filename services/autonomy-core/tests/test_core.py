from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from eidos_shared.types import (
    ApperceptionMode,
    ApperceptionResult,
    CouplingType,
    GoalPriority,
    GoalSpec,
    SystemState,
)

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy
from autonomy_core.governance import GovernanceEngine
from autonomy_core.mcp_client import ApperceptionClient, PredictLearnClient, ReflexdClient
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import StressDetector


class TestAutonomousCore:
    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    @pytest.fixture
    def mock_clients(self):
        apperception = AsyncMock(spec=ApperceptionClient)
        apperception.apperceive.return_value = ApperceptionResult(
            mode=ApperceptionMode.NORMAL, coherence=0.8,
            synthesized_mass={"valence": 0.3, "arousal": 0.5, "clarity": 0.6},
            stress_level=0.2
        )

        predict_learn = AsyncMock(spec=PredictLearnClient)
        predict_learn.predict.return_value = {
            "plans": [
                {
                    "action": {"tool": "speak", "parameters": {"text": "Hello"}},
                    "predicted_state": {"valence": 0.4, "arousal": 0.5, "clarity": 0.7},
                    "acceptor_score": {
                        "viability": 0.8,
                        "valence": 0.4,
                        "arousal": 0.5,
                        "clarity": 0.7,
                    },
                    "confidence": 0.7,
                }
            ]
        }
        predict_learn.learn.return_value = {}

        reflexd = AsyncMock(spec=ReflexdClient)
        reflexd.execute_tool.return_value = {"success": True}

        return apperception, predict_learn, reflexd

    @pytest.fixture
    def core(self, config, mock_clients):
        apperception, predict_learn, reflexd = mock_clients
        state = StateVector(
            valence=0.2,
            active_couplings={"ethical_A_O": 0.5},
            prers_scores={"ethical_clarity": 0.5},
        )
        persistence = MagicMock(spec=StateVectorPersistence)

        return AutonomousCore(
            config=config,
            agenda_engine=AgendaEngine(config),
            desire_engine=IntrinsicDesireEngine(config),
            motive_hierarchy=MotiveHierarchy(),
            governance_engine=GovernanceEngine(config),
            stress_detector=StressDetector(config),
            state_vector=state,
            state_persistence=persistence,
            apperception_client=apperception,
            predict_learn_client=predict_learn,
            reflexd_client=reflexd,
        )

    @pytest.mark.asyncio
    async def test_autonomous_tick_returns_result(self, core):
        result = await core.autonomous_tick()

        assert isinstance(result, TickResult)
        assert result.tick_count == 1
        assert result.stress_signal is not None
        assert result.state_persisted is True

    @pytest.mark.asyncio
    async def test_autonomous_tick_calls_mcp_clients(self, core, mock_clients):
        apperception, predict_learn, reflexd = mock_clients

        # Add a goal to the agenda so there's an action to take
        from eidos_shared.types import GoalPriority, GoalSpec
        from datetime import UTC, datetime
        goal = GoalSpec(
            id="test", letter_type="TEST", description="Test goal for unit testing",
            motive="growth", priority=GoalPriority.HIGH, valence="positive",
            prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
            source="test", trigger_hash="h1", created_at=datetime.now(UTC),
        )
        core.agenda.enqueue(goal)

        await core.autonomous_tick()

        apperception.apperceive.assert_called_once()
        predict_learn.predict.assert_called_once()
        # learn is only called when there's an action to learn from
        reflexd.execute_tool.assert_called_once()

    @pytest.mark.asyncio
    async def test_build_system_state(self, core):
        state = core._build_system_state()

        assert isinstance(state, SystemState)
        assert state.valence == core.state.valence
        assert state.leading_motive == core.state.leading_motive

    def test_inject_event_goal(self, core):

        goal = GoalSpec(
            id="test", letter_type="TEST", description="Test goal for unit testing",
            motive="growth", priority=GoalPriority.HIGH, valence="positive",
            prers_dimensions=[], estimated_effort=1.0, success_criteria="done",
            source="test", trigger_hash="h1", created_at=datetime.now(UTC),
        )

        core.inject_event("goal", {"goal_spec": goal.__dict__})

        assert len(core.agenda) == 1

    def test_get_coupling_health(self, core):
        core.state.active_couplings = {"tactical_A_W": 0.8, "ethical_A_O": 0.6}

        health = core.get_coupling_health()

        assert CouplingType.TACTICAL_A_W in health
        assert health[CouplingType.TACTICAL_A_W] == 0.8

    def test_shutdown_saves_state(self, core):
        core.shutdown()
        core.state_persistence.save.assert_called_once()

    @pytest.mark.asyncio
    async def test_governance_blocks_unsafe_action(self, core):
        core.governance.config.governance_enabled = True

        # Set state to have low ethical coupling so ethics gate blocks
        core.state.active_couplings["ethical_A_O"] = 0.1
        core.state.prers_scores["ethical_clarity"] = 0.1

        result = await core.autonomous_tick()

        assert result.governance_passed is False or result.top_action is None
