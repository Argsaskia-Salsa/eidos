"""Unit tests for the thinking reflex.

Contract under test (as of the Pose Stream Server migration, e730037/8bb9e69):
- Head poses go through the Pose Stream Server (HTTP); direct MCP ``move_head``
  is only a FALLBACK when the pose server is unavailable.
- LED patterns go through the LED Stream Server (HTTP); direct MCP
  ``set_all_leds`` is only a FALLBACK.
- ``move_head``/``set_avatar``/``clear_leds`` fallback calls pass through
  ``reflexd.call`` and are clamped by ``safe_call`` (pitch_min=5).
- Face values: "thinking" / "happy" / "idle" (ae3a67b: 'neutral' -> 'idle').

Stream clients are mocked: unit tests must NOT touch live hardware services
(pose stream :8775 / LED stream :8773 may be running on the host).
"""

import asyncio
import importlib
from unittest.mock import AsyncMock, patch

import pytest

from reflexd.registry import clear, get_handler


@pytest.fixture(autouse=True)
def reset_registry():
    clear()
    yield
    clear()


class MockPoseClient:
    """Mock PoseStreamClient (async context manager)."""

    def __init__(self, fail: bool = False):
        self.set_pose = AsyncMock()
        if fail:
            self.set_pose.side_effect = ConnectionError("pose server down")
        self.set_fps = AsyncMock()
        self.set_smoothing = AsyncMock()
        self.status = AsyncMock()
        self.list_poses = AsyncMock()
        self._fail = fail

    async def __aenter__(self):
        if self._fail:
            raise ConnectionError("pose server down")
        return self

    async def __aexit__(self, *args):
        pass


class FailingPoseClient(MockPoseClient):
    """Pose client whose set_pose always raises (server unreachable)."""

    def __init__(self):
        super().__init__(fail=True)


class MockLEDClient:
    """Mock LEDStreamClient (async context manager)."""

    def __init__(self, fail: bool = False):
        self.set_pattern = AsyncMock()
        if fail:
            self.set_pattern.side_effect = ConnectionError("led server down")
        self.set_fps = AsyncMock()
        self.set_brightness = AsyncMock()
        self.reload_patterns = AsyncMock()
        self.status = AsyncMock()
        self.list_patterns = AsyncMock()
        self._fail = fail

    async def __aenter__(self):
        if self._fail:
            raise ConnectionError("led server down")
        return self

    async def __aexit__(self, *args):
        pass


def _reload_thinking():
    import reflexes.thinking as thinking_module

    return importlib.reload(thinking_module)


def _patch_streams(thinking_module, pose_client, led_client):
    """Patch the stream-client factories used inside reflexes.thinking."""
    return (
        patch.object(thinking_module, "get_pose_stream_client", lambda cfg: pose_client),
        patch.object(thinking_module, "LEDStreamClient", lambda url: led_client),
    )


@pytest.mark.asyncio
async def test_thinking_start_sets_avatar_pose_and_led():
    """thinking_start: thinking pose via Pose Stream Server + rainbow LED + thinking face."""
    mock_call = AsyncMock()
    pose = MockPoseClient()
    led = MockLEDClient()

    with patch("reflexd.call", mock_call):
        thinking_module = _reload_thinking()
        p1, p2 = _patch_streams(thinking_module, pose, led)
        with p1, p2:
            handler = get_handler("thinking_start")
            assert handler is not None
            await handler({})

            # Head pose via Pose Stream Server (not direct MCP)
            pose.set_pose.assert_awaited_with("thinking", yaw=30, pitch=0)
            pose.set_fps.assert_awaited_with(20)

            # Face expression via MCP fallback path (always direct)
            calls = mock_call.call_args_list
            tools_called = [c.args[0] for c in calls]
            assert "set_avatar" in tools_called
            avatar_call = next(c for c in calls if c.args[0] == "set_avatar")
            assert avatar_call.kwargs == {"face": "thinking"}

            # No direct move_head when the pose server is available
            assert "move_head" not in tools_called

            # LED rainbow via LED Stream Server
            led.set_pattern.assert_awaited_once_with("rainbow")
            led.set_fps.assert_awaited_once_with(20)
            led.set_brightness.assert_awaited_once_with(1.0)

            # State machine entered THINKING with micro-movement task
            from reflexes.thinking import ThinkingState

            assert thinking_module._thinking_reflex.state_data.state == ThinkingState.THINKING
            assert thinking_module._thinking_reflex.state_data.thinking_task is not None

            # Cancel background task to avoid dangling-task warnings
            thinking_module._thinking_reflex.state_data.thinking_task.cancel()
            try:
                await thinking_module._thinking_reflex.state_data.thinking_task
            except asyncio.CancelledError:
                pass


@pytest.mark.asyncio
async def test_thinking_start_pose_server_down_falls_back_to_mcp():
    """When the Pose Stream Server is down, fall back to direct MCP move_head."""
    mock_call = AsyncMock()
    pose = FailingPoseClient()
    led = MockLEDClient()

    with patch("reflexd.call", mock_call):
        thinking_module = _reload_thinking()
        p1, p2 = _patch_streams(thinking_module, pose, led)
        with p1, p2:
            handler = get_handler("thinking_start")
            await handler({})

            calls = mock_call.call_args_list
            move_calls = [c for c in calls if c.args[0] == "move_head"]
            assert len(move_calls) == 1
            kwargs = move_calls[0].kwargs
            assert kwargs["yaw"] == 30
            # pitch=0 is clamped to pitch_min=5 by safe_call
            assert kwargs["pitch"] == 5
            assert kwargs["speed"] == 80

            thinking_module._thinking_reflex.state_data.thinking_task.cancel()
            try:
                await thinking_module._thinking_reflex.state_data.thinking_task
            except asyncio.CancelledError:
                pass


@pytest.mark.asyncio
async def test_thinking_end_sets_happy_green_and_schedules_neutral():
    """thinking_end: happy face + green LED; neutral return scheduled after delay."""
    mock_call = AsyncMock()
    pose = MockPoseClient()
    led = MockLEDClient()

    with patch("reflexd.call", mock_call):
        thinking_module = _reload_thinking()
        p1, p2 = _patch_streams(thinking_module, pose, led)
        with p1, p2:
            handler = get_handler("thinking_end")
            assert handler is not None
            await handler({})

            calls = mock_call.call_args_list
            tools_called = [c.args[0] for c in calls]
            assert "set_avatar" in tools_called
            assert "set_all_leds" in tools_called

            avatar_call = next(c for c in calls if c.args[0] == "set_avatar")
            assert avatar_call.kwargs == {"face": "happy"}

            led_call = next(c for c in calls if c.args[0] == "set_all_leds")
            assert led_call.kwargs == {"r": 0, "g": 255, "b": 0}

            # clear_leds must NOT be called immediately (after 60s delay)
            assert "clear_leds" not in tools_called

            # Neutral pose via Pose Stream Server
            off_calls = [c for c in pose.set_pose.await_args_list if c.args[0] == "off"]
            assert len(off_calls) >= 1

            # LED switched to cycle pattern via LED Stream Server
            led.set_pattern.assert_awaited_with("cycle")

            # Return-to-neutral task scheduled; state RETURNING
            from reflexes.thinking import ThinkingState

            assert thinking_module._thinking_reflex.state_data.state == ThinkingState.RETURNING
            assert thinking_module._thinking_reflex.state_data.return_task is not None

            thinking_module._thinking_reflex.state_data.return_task.cancel()
            try:
                await thinking_module._thinking_reflex.state_data.return_task
            except asyncio.CancelledError:
                pass


@pytest.mark.asyncio
async def test_idle_sets_idle_face_and_clears_leds():
    """cleanup_thinking -> IDLE: clear_leds + idle face + neutral pose via stream."""
    mock_call = AsyncMock()
    pose = MockPoseClient()
    led = MockLEDClient()

    with patch("reflexd.call", mock_call):
        thinking_module = _reload_thinking()
        p1, p2 = _patch_streams(thinking_module, pose, led)
        with p1, p2:
            # First enter THINKING
            start_handler = get_handler("thinking_start")
            await start_handler({})

            # Then cleanup (event cleanup -> idle)
            from reflexes.thinking import _thinking_reflex

            await _thinking_reflex.cleanup_thinking()

            calls = mock_call.call_args_list
            tools_called = [c.args[0] for c in calls]
            assert "clear_leds" in tools_called
            assert "set_avatar" in tools_called
            avatar_calls = [c for c in calls if c.args[0] == "set_avatar"]
            assert avatar_calls[-1].kwargs == {"face": "idle"}

            # Neutral pose via Pose Stream Server (last pose call = off)
            off_calls = [c for c in pose.set_pose.await_args_list if c.args[0] == "off"]
            assert len(off_calls) >= 1
            assert pose.set_pose.await_args_list[-1].args[0] == "off"

            # LED pattern switched off via LED Stream Server
            led.set_pattern.assert_any_await("off")


@pytest.mark.asyncio
async def test_micro_movements_use_pose_stream_server():
    """Micro-movement loop drives the Pose Stream Server around the thinking pose."""
    mock_call = AsyncMock()
    pose = MockPoseClient()
    led = MockLEDClient()

    with patch("reflexd.call", mock_call):
        thinking_module = _reload_thinking()

        # Fast micro-movement interval for the test
        fast_reflex = thinking_module.ThinkingReflex(
            thinking_module.ThinkingConfig(micro_move_interval=0.05)
        )
        p1, p2 = _patch_streams(thinking_module, pose, led)
        with p1, p2, patch.object(thinking_module, "_thinking_reflex", fast_reflex):
            handler = get_handler("thinking_start")
            assert handler is not None
            await handler({})

            # Let the micro-movement loop run a few iterations
            await asyncio.sleep(0.2)

            micro_calls = [
                c for c in pose.set_pose.await_args_list if c.args[0] == "thinking_idle"
            ]
            assert len(micro_calls) >= 1
            kwargs = micro_calls[0].kwargs
            # Micro movement stays around the thinking pose (yaw 30 +/- 8)
            assert 22 <= kwargs["base_yaw"] <= 38
            assert kwargs["jitter_yaw"] == 0
            assert kwargs["jitter_pitch"] == 0

            fast_reflex.state_data.thinking_task.cancel()
            try:
                await fast_reflex.state_data.thinking_task
            except asyncio.CancelledError:
                pass