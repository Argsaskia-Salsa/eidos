"""Pose Stream configuration.
Class attributes - no dataclasses/Pydantic needed.
"""

import os
from pathlib import Path

# Load .env file if exists
try:
    from dotenv import load_dotenv

    env_path = Path(__file__).parent.parent.parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass  # dotenv not installed, rely on environment variables


class PoseConfig:
    """Pose Stream configuration from environment variables."""

    # Network
    WS_HOST: str = os.getenv("POSE_WS_HOST", os.getenv("WS_HOST", "0.0.0.0"))
    WS_PORT: int = int(os.getenv("POSE_WS_PORT", os.getenv("WS_PORT", "8774")))
    HTTP_PORT: int = int(os.getenv("POSE_HTTP_PORT", os.getenv("HTTP_PORT", "8775")))

    # Defaults
    DEFAULT_FPS: float = float(os.getenv("POSE_DEFAULT_FPS", os.getenv("DEFAULT_FPS", "20")))
    DEFAULT_SMOOTHING: float = float(os.getenv("POSE_DEFAULT_SMOOTHING", os.getenv("DEFAULT_SMOOTHING", "0.5")))

    # Hardware
    NUM_JOINTS: int = int(os.getenv("POSE_NUM_JOINTS", os.getenv("NUM_JOINTS", "3")))

    # Gateway/MCP
    GATEWAY_MCP_URL: str = os.getenv("GATEWAY_MCP_URL", "http://127.0.0.1:8767/mcp")
    STACKCHAN_TOKEN: str = os.getenv("STACKCHAN_TOKEN", "")
    TARGET: str = os.getenv("POSE_TARGET", os.getenv("TARGET", "head"))
    MAX_FPS: float = float(os.getenv("POSE_MAX_FPS", os.getenv("MAX_FPS", "20")))
    HOST_IP: str = os.getenv("POSE_HOST_IP", os.getenv("HOST_IP", "127.0.0.1"))

    @property
    def WS_SERVER_URL(self) -> str:
        return f"ws://{self.HOST_IP}:{self.WS_PORT}"

    @property
    def HTTP_SERVER_URL(self) -> str:
        return f"http://{self.HOST_IP}:{self.HTTP_PORT}"


# Singleton config instance
CONFIG = PoseConfig()
