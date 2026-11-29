"""Pose Stream Server - extends StreamServer for pose patterns.
WS format matches stackchan_follow_pose_stream expectations.
"""

import os
import time
from typing import Any

from aiohttp import web
from ..base.server import ServerConfig, StreamServer
from .config import CONFIG
from .registry import PoseRegistry


class PoseServerConfig(ServerConfig):
    WS_HOST = CONFIG.WS_HOST
    WS_PORT = CONFIG.WS_PORT
    HTTP_PORT = CONFIG.HTTP_PORT
    DEFAULT_FPS = CONFIG.DEFAULT_FPS
    DEFAULT_INTENSITY = CONFIG.DEFAULT_SMOOTHING


class PoseStreamServer(StreamServer):
    """Pose Stream Server with WebSocket (gateway) + HTTP (control)."""

    element_name = "pose"
    intensity_name = "smoothing"
    registry = PoseRegistry

    def get_config(self) -> ServerConfig:
        return PoseServerConfig()

    def make_frame(self, frame_angles: list[float], smoothing: float) -> dict:
            """Serialize to WS JSON format expected by stackchan_follow_pose_stream.
        
            Gateway expects flat angles with yaw/pitch fields:
            { "ts": ..., "yaw": ..., "pitch": ..., "roll": ... }
            """
            return {
                "ts": time.time(),
                "yaw": frame_angles[0] if len(frame_angles) > 0 else 0.0,
                "pitch": frame_angles[1] if len(frame_angles) > 1 else 0.0,
                "roll": frame_angles[2] if len(frame_angles) > 2 else 0.0,
            }

    def generate_frames(self, element_func: callable, **args: Any) -> list:  # type: ignore[valid-type,override]
        """Call pose function with num_joints and args."""
        return element_func(CONFIG.NUM_JOINTS, **args)  # type: ignore[misc]

    def _create_state(self):
        return PoseState(self)

    def _setup_routes(self, app: web.Application):
        """Setup HTTP routes including debug UI."""
        # Call parent setup for standard routes
        element = self.element_name
        intensity = self.intensity_name

        app.router.add_get("/status", self.http_status)
        app.router.add_post(f"/{element}", self.http_set_element)
        app.router.add_post("/fps", self.http_set_fps)
        app.router.add_post(f"/{intensity}", self.http_set_intensity)
        app.router.add_get(f"/{element}s", self.http_list_elements)
        app.router.add_post(f"/{element}s/reload", self.http_reload_elements)

        # Serve debug UI
        debug_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))), "tests", "debug")
        if os.path.exists(debug_path):
            app.router.add_static("/tests/debug", debug_path, name="debug")


class PoseState(StreamServer.StreamState):
    """Pose-specific state with smoothing handling."""

    def apply_intensity(self, frames: list) -> list:
        """Apply smoothing to frames.

        Smoothing interpolates between current and target angles.
        1.0 = no smoothing (direct), 0.0 = fully smoothed (stay at current).
        """
        if self.intensity >= 1.0:
            return frames

        # For poses, smoothing works differently than LED brightness
        # We apply smoothing as a factor to the angle values
        # This is a simple implementation - real smoothing would interpolate between frames
        smoothed_frames = []
        for frame in frames:
            smoothed_frame = [angle * self.intensity for angle in frame]
            smoothed_frames.append(smoothed_frame)
        return smoothed_frames
