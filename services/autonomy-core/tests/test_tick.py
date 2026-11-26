from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.tick import create_core, main, run_service, run_tick


class TestCreateCore:
    @pytest.mark.asyncio
    async def test_create_core_returns_configured_instance(self):
        config = AutonomyConfig()
        core = await create_core(config)

        assert isinstance(core, AutonomousCore)
        assert core.config == config
        assert core.agenda is not None
        assert core.desire_engine is not None
        assert core.motive_hierarchy is not None
        assert core.governance is not None
        assert core.stress_detector is not None
        assert core.state is not None
        assert core.state_persistence is not None
        assert core.apperception_client is not None
        assert core.predict_learn_client is not None
        assert core.reflexd_client is not None

    @pytest.mark.asyncio
    async def test_create_core_with_none_uses_defaults(self):
        core = await create_core(None)

        assert isinstance(core, AutonomousCore)
        assert core.config.tick_interval == 30


class TestRunTick:
    @pytest.mark.asyncio
    async def test_run_tick_delegates_to_core(self):
        core = MagicMock(spec=AutonomousCore)
        core.autonomous_tick = AsyncMock(return_value=TickResult(
            tick_count=1, timestamp=datetime.now(UTC),
            stress_signal=None, apperception_mode=None, coherence=None,
            desire_cycle_run=False, goals_generated=0, preventive_plans=0,
            top_action=None, governance_passed=True, governance_reason=None,
            action_executed=False, learn_signal=None, state_persisted=True,
            dream_cycle_triggered=False, error=None
        ))

        result = await run_tick(core, {"test": "input"})

        assert isinstance(result, TickResult)
        core.autonomous_tick.assert_called_once_with({"test": "input"})


class TestRunService:
    @pytest.mark.asyncio
    async def test_run_service_creates_core_and_runs(self):
        config = AutonomyConfig(tick_interval=1)

        with patch("autonomy_core.tick.create_core") as mock_create:
            mock_core = AsyncMock()
            call_count = 0

            async def mock_tick(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    return TickResult(
                        tick_count=1, timestamp=datetime.now(UTC),
                        stress_signal=None, apperception_mode=None, coherence=None,
                        desire_cycle_run=False, goals_generated=0, preventive_plans=0,
                        top_action=None, governance_passed=True, governance_reason=None,
                        action_executed=False, learn_signal=None, state_persisted=True,
                        dream_cycle_triggered=False, error=None
                    )
                else:
                    # Raise an exception to break the loop on second call
                    raise KeyboardInterrupt("Test interrupt")

            mock_core.autonomous_tick = mock_tick
            mock_core.tick_count = 1
            mock_core.shutdown = MagicMock()
            mock_core.apperception_client = AsyncMock()
            mock_core.apperception_client.close = AsyncMock()
            mock_core.predict_learn_client = AsyncMock()
            mock_core.predict_learn_client.close = AsyncMock()
            mock_core.reflexd_client = AsyncMock()
            mock_core.reflexd_client.close = AsyncMock()
            mock_create.return_value = mock_core

            with patch("autonomy_core.tick.asyncio.get_running_loop") as mock_loop:
                mock_loop.return_value.add_signal_handler = MagicMock()

            await run_service(config)

            assert call_count == 2  # Called once successfully, then raised exception


class TestMain:
    def test_main_runs_service(self):
        with patch("autonomy_core.tick.load_config") as mock_load:
            mock_load.return_value = AutonomyConfig()
            with patch("autonomy_core.tick.asyncio.run") as mock_run:
                main()
                mock_run.assert_called_once()
