#!/usr/bin/env python3
"""
Thinking Reflex — head/face/LED animation for request/response cycle.

Events (from body_expression_bridge via reflexd MCP):
- thinking_start: LLM generation starts → thinking pose + LED rainbow + micro-movements
- thinking_end: LLM generation ends → happy pose + green LED, stop micro-movements
- user_message: fallback for thinking_start (if LLM middleware not used)
- user_response: fallback for thinking_end (if LLM middleware not used)

Architecture:
- Uses Pose Stream Server (HTTP API) for head poses via stackchan_follow_pose_stream
- Uses LED Stream Server (HTTP API) for LED patterns via stackchan_follow_led_stream
- State machine for clear lifecycle management
- Reflexes are additional layer over behavior patterns (not base)
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from enum import Enum
from typing import Any

from reflexd import call, on_cleanup, on_event
from reflexes.shared import (
    PoseStreamClient,
    LEDStreamClient,
    safe_call,
    get_pose_stream_client,
    get_led_stream_client,
)

# =============================================================================
# Configuration (dataclass, in code — easy to find and modify)
# =============================================================================


@dataclass(frozen=True)
class ThinkingConfig:
    """Thinking reflex configuration. All values in code — easy to find and modify."""

    # Head movement via Pose Stream Server
    thinking_yaw: int = 30
    thinking_pitch: int = 0
    center_yaw: int = 0
    center_pitch: int = 0
    move_speed: int = 80

    # Micro-movements during thinking (prevent idle timeout)
    micro_move_interval: float = 1.5  # seconds between micro-moves (was 3.0)
    micro_yaw_range: tuple[int, int] = (-8, 8)      # was (-15, 15)
    micro_pitch_range: tuple[int, int] = (-3, 2)    # was (-5, 10), keep servo pitch in 12-17°
    micro_speed: int = 20       # was 30, slower for smoothness

    # Return to neutral after thinking_end
    return_to_neutral_delay: float = 60.0  # seconds before neutral
    return_steps: int = 10
    return_delay: float = 3.5

    # LED pattern via LED Stream Server
    led_pattern: str = "rainbow"  # pattern name in LED Stream Server
    led_fps: int = 20
    led_brightness: float = 1.0
    led_cycle_interval: float = 2.0  # seconds per frame for rainbow

    # LED Stream Server connection
    led_stream_server_url: str = "http://127.0.0.1:8773"

    # Pose Stream Server connection
    pose_stream_server_url: str = "http://127.0.0.1:8775"

    # Safety
    max_head_speed: int = 200
    pitch_min: int = 5
    pitch_max: int = 85
    yaw_min: int = -90
    yaw_max: int = 90


# Default config instance (can be overridden for tests)
DEFAULT_CONFIG = ThinkingConfig()


# =============================================================================
# State Machine
# =============================================================================


class ThinkingState(Enum):
    """Thinking reflex states."""

    IDLE = "idle"
    THINKING = "thinking"
    RETURNING = "returning"


@dataclass
class ThinkingStateData:
    """Mutable state data for the reflex."""

    state: ThinkingState = ThinkingState.IDLE
    thinking_task: asyncio.Task | None = None
    led_task: asyncio.Task | None = None
    return_task: asyncio.Task | None = None
    current_yaw: float = 0.0
    current_pitch: float = 12.0  # DEFAULT_PITCH


# =============================================================================
# State Machine Logic
# =============================================================================


class ThinkingReflex:
    """Thinking reflex with state machine."""

    def __init__(self, config: ThinkingConfig = DEFAULT_CONFIG):
        self.config = config
        self.state_data = ThinkingStateData()
        self._led_client: LEDStreamClient | None = None
        self._led_client_cm: Any | None = None  # context manager
        self._pose_client: PoseStreamClient | None = None
        self._pose_client_cm: Any | None = None

    async def _get_led_client(self) -> LEDStreamClient:
        """Get or create LED Stream Client."""
        if self._led_client is None:
            self._led_client = get_led_stream_client(self.config)
            self._led_client_cm = self._led_client.__aenter__()
            await self._led_client_cm
        return self._led_client

    async def _get_pose_client(self) -> PoseStreamClient:
        """Get or create Pose Stream Client."""
        if self._pose_client is None:
            self._pose_client = get_pose_stream_client(self.config)
            self._pose_client_cm = self._pose_client.__aenter__()
            await self._pose_client_cm
        return self._pose_client

    async def _cleanup_led_client(self):
        # LEDStreamClient context manager handles cleanup
        pass

    async def _cleanup_pose_client(self):
        # PoseStreamClient context manager handles cleanup
        pass

    # ----- State transitions -----

    async def _enter_thinking(self):
        """Enter THINKING state: pose + LED + micro-movements.

        Uses Pose Stream Server for head movement.
        Uses LED Stream Server for LED patterns.
        """
        cfg = self.config
        sd = self.state_data

        # Cancel any existing tasks
        await self._cancel_all_tasks()

        # Head pose via Pose Stream Server
        try:
            pose_client = await self._get_pose_client()
            await pose_client.set_pose("thinking", yaw=cfg.thinking_yaw, pitch=cfg.thinking_pitch)
            await pose_client.set_fps(20)
        except Exception:
            # Fallback to direct MCP if Pose Stream Server unavailable
            await safe_call("move_head", config=self.config,
                yaw=cfg.thinking_yaw,
                pitch=cfg.thinking_pitch,
                speed=cfg.move_speed,
            )

        # Face expression
        await safe_call("set_avatar", config=self.config, face="thinking")

        # LED: start rainbow pattern via LED Stream Server
        try:
            async with LEDStreamClient(self.config.led_stream_server_url) as client:
                await client.set_pattern(self.config.led_pattern)
                await client.set_fps(self.config.led_fps)
                await client.set_brightness(self.config.led_brightness)
        except Exception:  # noqa: BLE001
            # Fallback to direct MCP if LED Stream Server unavailable
            await safe_call("set_all_leds", config=self.config, r=255, g=0, b=0)

        # Start micro-movements task
        sd.thinking_task = asyncio.create_task(self._micro_movements_loop())
        sd.state = ThinkingState.THINKING

    async def _enter_returning(self):
        """Enter RETURNING state: green LED, happy face, return to neutral after delay."""
        sd = self.state_data

        # Cancel thinking tasks
        if sd.thinking_task and not sd.thinking_task.done():
            sd.thinking_task.cancel()
            try:
                await sd.thinking_task
            except asyncio.CancelledError:
                pass

        # Return to neutral pose via Pose Stream Server
        try:
            pose_client = await get_pose_stream_client(self.config)
            async with pose_client:
                await pose_client.set_pose("off")  # neutral position
        except Exception:
            # Fallback to direct MCP
            await safe_call("move_head", config=self.config,
                yaw=self.config.center_yaw,
                pitch=self.config.center_pitch,
                speed=self.config.move_speed,
            )

        # Happy pose + green LED
        await safe_call("set_all_leds", config=self.config, r=0, g=255, b=0)
        await safe_call("set_avatar", config=self.config, face="happy")

        # LED: switch to cycle pattern via LED Stream Server
        try:
            async with LEDStreamClient(self.config.led_stream_server_url) as client:
                await client.set_pattern("cycle")
        except Exception:  # noqa: BLE001, S110
            pass

        # Schedule return to neutral (face/LED only, pose already set)
        sd.return_task = asyncio.create_task(self._return_to_neutral_after_delay())
        sd.state = ThinkingState.RETURNING

    async def _enter_idle(self):
        """Enter IDLE state: neutral pose, LEDs off."""
        await self._cancel_all_tasks()

        # Neutral pose via Pose Stream Server
        try:
            pose_client = await get_pose_stream_client(self.config)
            async with pose_client:
                await pose_client.set_pose("off")
        except Exception:
            # Fallback to direct MCP
            await safe_call("move_head", config=self.config,
                yaw=self.config.center_yaw,
                pitch=self.config.center_pitch,
                speed=self.config.move_speed,
            )

        # LED: turn off via LED Stream Server
        try:
            async with LEDStreamClient(self.config.led_stream_server_url) as client:
                await client.set_pattern("off")
        except Exception:  # noqa: BLE001
            pass
        await safe_call("clear_leds", config=self.config)
        await safe_call("set_avatar", config=self.config, face="idle")
        self.state_data.state = ThinkingState.IDLE

    async def _cancel_all_tasks(self):
        """Cancel all running tasks."""
        sd = self.state_data
        for task in [sd.thinking_task, sd.return_task]:
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self.state_data.thinking_task = None
        self.state_data.return_task = None

    # ----- Background tasks -----

    async def _micro_movements_loop(self):
        """Background micro-movements during thinking to prevent idle timeout.

        Uses Pose Stream Server for smooth micro-movements around thinking pose.
        """
        cfg = self.config
        sd = self.state_data

        try:
            while sd.state == ThinkingState.THINKING:
                await asyncio.sleep(cfg.micro_move_interval)

                if sd.state != ThinkingState.THINKING:
                    break

                # Small random movement around thinking pose via Pose Stream Server
                yaw = cfg.thinking_yaw + random.randint(*cfg.micro_yaw_range)
                pitch = cfg.thinking_pitch + random.randint(*cfg.micro_pitch_range)
                yaw = max(cfg.yaw_min, min(cfg.yaw_max, yaw))
                pitch = max(cfg.pitch_min, min(cfg.pitch_max, pitch))

                try:
                    pose_client = get_pose_stream_client(self.config)
                    async with pose_client:
                        await pose_client.set_pose("thinking_idle", base_yaw=yaw, base_pitch=pitch, jitter_yaw=0, jitter_pitch=0)
                except Exception:
                    # Fallback to direct MCP
                    await safe_call("move_head", config=self.config, yaw=yaw, pitch=pitch, speed=cfg.micro_speed)

        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001, S110
            pass

    async def _return_to_neutral_after_delay(self):
        """Return to neutral after delay."""
        try:
            await asyncio.sleep(self.config.return_to_neutral_delay)
            await self._enter_idle()
        except asyncio.CancelledError:
            pass

    # ----- Event Handlers -----

    async def on_thinking_start(self, event: dict):
        """thinking_start: LLM generation started."""
        await self._enter_thinking()

    async def on_thinking_end(self, event: dict):
        """thinking_end: LLM generation finished."""
        await self._enter_returning()

    async def on_user_message(self, event: dict):
        """user_message: fallback for thinking_start."""
        if self.state_data.state == ThinkingState.IDLE:
            await self._enter_thinking()

    async def on_user_response(self, event: dict):
        """user_response: fallback for thinking_end."""
        if self.state_data.state == ThinkingState.THINKING:
            await self._enter_returning()

    # Cleanup handlers
    async def cleanup_thinking(self):
        await self._enter_idle()

    async def cleanup_thinking_end(self):
        if self.state_data.return_task and not self.state_data.return_task.done():
            self.state_data.return_task.cancel()
            try:
                await self.state_data.return_task
            except asyncio.CancelledError:
                pass


# =============================================================================
# Reflex Registration
# =============================================================================

# Global instance
_thinking_reflex = ThinkingReflex()


@on_event("thinking_start", priority=10, conflict_group="head_movement")
async def on_thinking_start(event: dict):
    """thinking_start: LLM generation started."""
    await _thinking_reflex.on_thinking_start(event)


@on_event("thinking_end", priority=10, conflict_group="head_movement")
async def on_thinking_end(event: dict):
    """thinking_end: LLM generation finished."""
    await _thinking_reflex.on_thinking_end(event)


@on_event("user_message", priority=5, conflict_group="head_movement")
async def on_user_message(event: dict):
    """user_message: fallback for thinking_start."""
    await _thinking_reflex.on_user_message(event)


@on_event("user_response", priority=5, conflict_group="head_movement")
async def on_user_response(event: dict):
    """user_response: fallback for thinking_end."""
    await _thinking_reflex.on_user_response(event)


@on_cleanup("thinking_start")
async def cleanup_thinking_start():
    await _thinking_reflex.cleanup_thinking()


@on_cleanup("thinking_end")
async def cleanup_thinking_end():
    await _thinking_reflex.cleanup_thinking_end()