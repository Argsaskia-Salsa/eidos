#!/usr/bin/env python3
"""Idle Reflex — gentle swaying during inactivity.

Events:
- idle_tick: 60s of no user interaction → start gentle swaying
- cleanup: return to neutral pose

Design:
- Runs only when no other reflex is active (conflict_group="head_movement")
- Gentle, slow movements — breathing-like sway
- Returns to center on any interrupt
- Respects sleep schedule (disabled during sleep hours)
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import httpx

from reflexd import call, on_cleanup, on_event

# =============================================================================
# Configuration
# =============================================================================


@dataclass(frozen=True)
class SleepPeriod:
    """A single sleep/rest period with associated behavior."""

    name: str
    start_hour: int          # 0-23
    end_hour: int            # 0-23
    start_minute: int = 0    # 0-59
    end_minute: int = 0      # 0-59
    sleep_type: Literal["deep", "light", "power_nap"] = "deep"
    behavior: Literal["full_sleep", "light_sway", "still"] = "full_sleep"
    # behavior: "full_sleep" = idle off + pose neutral + LEDs off
    #           "light_sway" = мягкое качание
    #           "still" = полностью неподвижно


@dataclass(frozen=True)
class IdleConfig:
    """Idle reflex configuration."""

    # Neutral position
    center_yaw: int = 0
    center_pitch: int = 12
    move_speed: int = 40

    # Sway parameters
    sway_interval: tuple[float, float] = (3.0, 6.0)  # random interval between sways
    sway_yaw_range: tuple[int, int] = (-20, 20)
    sway_pitch_range: tuple[int, int] = (-5, 5)
    sway_speed: int = 20

    # Sleep schedule (None = disabled)
    # Default: night sleep 22:00-08:00
    # Format: (start_hour, start_minute, end_hour, end_minute, sleep_type, behavior)
    sleep_periods: tuple[tuple[int, int, int, int, str, str], ...] = (
        (22, 0, 8, 0, "deep", "full_sleep"),      # night sleep 22:00-08:00
    )

    # Safety
    max_head_speed: int = 200
    pitch_min: int = 5
    pitch_max: int = 85
    yaw_min: int = -90
    yaw_max: int = 90

    # Pose Stream Server connection
    pose_stream_server_url: str = "http://127.0.0.1:8775"

    # LED Stream Server connection
    led_stream_server_url: str = "http://127.0.0.1:8773"


def _is_sleep_time(config: IdleConfig) -> bool:
    """Check if current time falls within any sleep period."""
    now = datetime.now()
    current_minutes = now.hour * 60 + now.minute
    for start_h, start_m, end_h, end_m, _, _ in config.sleep_periods:
        start = start_h * 60 + start_m
        end = end_h * 60 + end_m
        if start > end:  # spans midnight (e.g., 22:00-08:00)
            if current_minutes >= start or current_minutes < end:
                return True
        else:
            if start <= current_minutes < end:
                return True
    return False


def _get_sleep_behavior(config: IdleConfig) -> tuple[str, str] | None:
    """Get sleep type and behavior for current time, or None if not sleep time."""
    now = datetime.now()
    current_minutes = now.hour * 60 + now.minute
    for start_h, start_m, end_h, end_m, sleep_type, behavior in config.sleep_periods:
        start = start_h * 60 + start_m
        end = end_h * 60 + end_m
        if start > end:  # spans midnight
            if current_minutes >= start or current_minutes < end:
                return (sleep_type, behavior)
        else:
            if start <= current_minutes < end:
                return (sleep_type, behavior)
    return None


DEFAULT_CONFIG = IdleConfig()


# =============================================================================
# State
# =============================================================================


@dataclass
class IdleStateData:
    """Mutable state for idle reflex."""

    sway_task: asyncio.Task | None = None
    is_active: bool = False


# =============================================================================
# Pose Stream Server Client (HTTP API for head poses)
# =============================================================================


class PoseStreamClient:
    """HTTP client for Pose Stream Server (stackchan_follow_pose_stream)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8775"):
        self.base_url = base_url.rstrip("/")
        self._session: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._session = httpx.AsyncClient(timeout=5.0)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.aclose()
            self._session = None

    def _require_session(self):
        if self._session is None:
            raise RuntimeError("Use async with PoseStreamClient() as client:")
        return self._session

    async def set_pose(self, name: str, **args) -> dict:
        """Set pose (wave, nod, track, idle, off, thinking, thinking_idle, shake)."""
        return await self._post("/pose", {"pose": name, "args": args})

    async def set_fps(self, fps: float) -> dict:
        """Set FPS (1-60)."""
        return await self._post("/fps", {"fps": fps})

    async def set_smoothing(self, smoothing: float) -> dict:
        """Set smoothing (0.0-1.0)."""
        return await self._post("/smoothing", {"smoothing": smoothing})

    async def status(self) -> dict:
        """Get server status."""
        return await self._get("/status")

    async def list_poses(self) -> dict:
        """List available poses."""
        return await self._get("/poses")

    async def _get(self, path: str) -> dict:
        session = self._require_session()
        resp = await session.get(f"{self.base_url}{path}")
        resp.raise_for_status()
        return resp.json()

    async def _post(self, path: str, data: dict) -> dict:
        session = self._require_session()
        resp = await session.post(f"{self.base_url}{path}", json=data)
        resp.raise_for_status()
        return resp.json()


# =============================================================================
# LED Stream Server Client (HTTP API for stackchan_follow_led_stream)
# =============================================================================


class LEDStreamClient:
    """HTTP client for LED Stream Server (stackchan_follow_led_stream)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8773"):
        self.base_url = base_url.rstrip("/")
        self._session: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._session = httpx.AsyncClient(timeout=5.0)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.aclose()
            self._session = None

    def _require_session(self):
        if self._session is None:
            raise RuntimeError("Use async with LEDStreamClient() as client:")
        return self._session

    async def set_pattern(self, pattern: str) -> dict:
        """Set LED pattern (cycle, rainbow, breathing, kitt, solid, off)."""
        return await self._post("/pattern", {"pattern": pattern})

    async def set_fps(self, fps: float) -> dict:
        """Set FPS (1-30)."""
        return await self._post("/fps", {"fps": fps})

    async def set_brightness(self, brightness: float) -> dict:
        """Set brightness (0.0-1.0)."""
        return await self._post("/brightness", {"brightness": brightness})

    async def reload_patterns(self) -> dict:
        """Reload custom patterns from custom/ directory."""
        return await self._post("/patterns/reload", {})

    async def status(self) -> dict:
        """Get server status."""
        return await self._get("/status")

    async def list_patterns(self) -> dict:
        """List available patterns."""
        return await self._get("/patterns")

    async def _get(self, path: str) -> dict:
        session = self._require_session()
        resp = await session.get(f"{self.base_url}{path}")
        resp.raise_for_status()
        return resp.json()

    async def _post(self, path: str, data: dict) -> dict:
        session = self._require_session()
        resp = await session.post(f"{self.base_url}{path}", json=data)
        resp.raise_for_status()
        return resp.json()


# =============================================================================
# Reflex Logic
# =============================================================================


class IdleReflex:
    """Idle reflex with gentle swaying."""

    def __init__(self, config: IdleConfig = DEFAULT_CONFIG):
        self.config = config
        self.state = IdleStateData()
        self._pose_client: PoseStreamClient | None = None
        self._pose_client_cm: Any | None = None

    async def _get_pose_client(self) -> PoseStreamClient:
        """Get or create Pose Stream Client."""
        if self._pose_client is None:
            self._pose_client = PoseStreamClient(self.config.pose_stream_server_url)
            self._pose_client_cm = self._pose_client.__aenter__()
            await self._pose_client_cm
        return self._pose_client

    async def _cleanup_pose_client(self):
        if self._pose_client_cm:
            await self._pose_client_cm.__aexit__(None, None, None)
            self._pose_client_cm = None
            self._pose_client = None

    async def _safe_call(self, tool: str, **kwargs):
        """Safe call with clamped values."""
        cfg = self.config
        if "yaw" in kwargs:
            kwargs["yaw"] = max(cfg.yaw_min, min(cfg.yaw_max, kwargs["yaw"]))
        if "pitch" in kwargs:
            kwargs["pitch"] = max(cfg.pitch_min, min(cfg.pitch_max, kwargs["pitch"]))
        if "speed" in kwargs:
            kwargs["speed"] = min(cfg.max_head_speed, max(1, kwargs["speed"]))

        try:
            await call(tool, **kwargs)
        except Exception:  # noqa: BLE001, S110
            pass

    async def _sway_loop(self):
        """Background gentle swaying loop.

        Uses Pose Stream Server 'idle' pose with jitter for natural movement.
        """
        cfg = self.config

        try:
            while self.state.is_active:
                # Check sleep time before each movement
                sleep_info = _get_sleep_behavior(self.config)
                if sleep_info is not None:
                    # Sleep time - stop swaying
                    await self.stop_swaying()
                    return

                # Random interval
                interval = random.uniform(*cfg.sway_interval)
                await asyncio.sleep(interval)

                if not self.state.is_active:
                    break

                # Gentle sway via Pose Stream Server 'idle' pose with jitter
                try:
                    pose_client = await self._get_pose_client()
                    await pose_client.set_pose("idle", jitter=2.0)
                except Exception:
                    # Fallback to direct MCP
                    yaw = random.randint(*cfg.sway_yaw_range)
                    pitch = cfg.center_pitch + random.randint(*cfg.sway_pitch_range)
                    yaw = max(cfg.yaw_min, min(cfg.yaw_max, yaw))
                    pitch = max(cfg.pitch_min, min(cfg.pitch_max, pitch))

                    await self._safe_call("move_head", yaw=yaw, pitch=pitch, speed=cfg.sway_speed)

        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001, S110
            pass

    async def start_swaying(self):
        """Start idle swaying."""
        if self.state.is_active:
            return

        cfg = self.config

        # Check if it's sleep time
        sleep_info = _get_sleep_behavior(self.config)
        if sleep_info is not None:
            sleep_type, behavior = sleep_info
            if behavior == "full_sleep":
                return  # Full sleep - don't sway at all
            elif behavior == "still":
                # Just go to neutral position, no swaying
                try:
                    pose_client = await self._get_pose_client()
                    await pose_client.set_pose("off")
                except Exception:
                    await self._safe_call(
                        "move_head",
                        yaw=cfg.center_yaw,
                        pitch=cfg.center_pitch,
                        speed=cfg.move_speed,
                    )
                self.state.is_active = True
                return
            # behavior == "light_sway" - proceed with gentle swaying

        self.state.is_active = True

        # Start from center using 'off' pose
        try:
            pose_client = await self._get_pose_client()
            await pose_client.set_pose("off")
        except Exception:
            await self._safe_call(
                "move_head",
                yaw=cfg.center_yaw,
                pitch=cfg.center_pitch,
                speed=cfg.move_speed,
            )

        # Start sway loop
        self.state.sway_task = asyncio.create_task(self._sway_loop())

    async def stop_swaying(self):
        """Stop swaying and return to center."""
        if not self.state.is_active:
            return

        self.state.is_active = False

        if self.state.sway_task and not self.state.sway_task.done():
            self.state.sway_task.cancel()
            try:
                await self.state.sway_task
            except asyncio.CancelledError:
                pass

        # Return to center using 'off' pose
        try:
            pose_client = await self._get_pose_client()
            await pose_client.set_pose("off")
        except Exception:
            cfg = self.config
            await self._safe_call(
                "move_head",
                yaw=cfg.center_yaw,
                pitch=cfg.center_pitch,
                speed=cfg.move_speed,
            )
        self.state.sway_task = None


# =============================================================================
# Global Instance & Event Handlers
# =============================================================================

_idle_reflex = IdleReflex()


@on_event("idle_tick", priority=1, conflict_group="head_movement")
async def on_idle_tick(event: dict):
    """idle_tick: 60s inactivity → start gentle swaying."""
    await _idle_reflex.start_swaying()


@on_cleanup("idle_tick")
async def cleanup_idle_tick():
    """Cleanup: stop swaying, return to center."""
    await _idle_reflex.stop_swaying()