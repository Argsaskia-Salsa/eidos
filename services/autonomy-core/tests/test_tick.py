import asyncio
import socket
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.tick import create_core, main, run_service, run_tick


def _find_free_port_pair() -> tuple[int, int]:
    """Return a pair of consecutive free ports (P, P+1).

    run_service binds the WebSocket monitor on ``monitor_port`` and the HTTP
    server on ``monitor_port + 1``; both must be free for the test to run on
    a host where other eidos services occupy the usual 87xx range.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    while True:
        sockets = []
        try:
            for candidate in (port, port + 1):
                s = socket.socket()
                s.bind(("127.0.0.1", candidate))
                sockets.append(s)
            return port, port + 1
        except OSError:
            for s in sockets:
                s.close()
            port += 1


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
        # metrics_port=0 -> OS-assigned ephemeral port; monitor ports chosen
        # dynamically because the host's 87xx range is occupied by live
        # eidos services (default 8783/8784 would collide).
        ws_port, http_port = _find_free_port_pair()
        config = AutonomyConfig(
            tick_interval=1, monitor_port=ws_port, metrics_port=0
        )
        assert http_port == ws_port + 1

        with patch("autonomy_core.tick.create_core") as mock_create:
            mock_core = AsyncMock()
            call_count = 0

            async def mock_tick(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                return TickResult(
                    tick_count=call_count, timestamp=datetime.now(UTC),
                    stress_signal=None, apperception_mode=None, coherence=None,
                    desire_cycle_run=False, goals_generated=0, preventive_plans=0,
                    top_action=None, governance_passed=True, governance_reason=None,
                    action_executed=False, learn_signal=None, state_persisted=True,
                    dream_cycle_triggered=False, error=None
                )

            mock_core.autonomous_tick = mock_tick
            mock_core.tick_count = 0
            mock_core.shutdown = MagicMock()
            mock_core.apperception_client = AsyncMock()
            mock_core.apperception_client.close = AsyncMock()
            mock_core.predict_learn_client = AsyncMock()
            mock_core.predict_learn_client.close = AsyncMock()
            mock_core.reflexd_client = AsyncMock()
            mock_core.reflexd_client.close = AsyncMock()
            mock_create.return_value = mock_core

            # NOTE: run_service registers real SIGTERM/SIGINT handlers on the
            # running loop; they die with the function-scoped test loop. (The
            # previous get_running_loop patch was a no-op — it was restored
            # before run_service was ever called — and, when active, breaks
            # websockets.serve's internal create_server.)

            # Run the service as a task, let the tick loop execute at
            # least two ticks, then stop it via cancellation. (The
            # previous KeyboardInterrupt-in-tick design aborted the whole
            # event loop instead of stopping run_service cleanly.)
            service_task = asyncio.create_task(run_service(config))
            for _ in range(200):  # up to ~10s at tick_interval=1
                if call_count >= 2:
                    break
                await asyncio.sleep(0.05)
            service_task.cancel()
            try:
                await service_task
            except asyncio.CancelledError:
                pass

        assert call_count >= 2  # the tick loop ran and was stopped cleanly


class TestMain:
    def test_main_runs_service(self):
        with patch("autonomy_core.tick.load_config") as mock_load:
            mock_load.return_value = AutonomyConfig()
            with patch("autonomy_core.tick.asyncio.run") as mock_run:
                main()
                mock_run.assert_called_once()
