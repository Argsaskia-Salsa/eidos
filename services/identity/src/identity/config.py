from __future__ import annotations

from pathlib import Path
from typing import Any

from eidos_shared.config import BaseServiceSettings
from pydantic import Field

try:
    from gateway.config import GatewayConfig
    GATEWAY_CONFIG_AVAILABLE = True
except ImportError:
    GatewayConfig = None
    GATEWAY_CONFIG_AVAILABLE = False


class IdentityConfig(BaseServiceSettings):
    """Configuration for the Identity service."""

    soul_path: Path = Field(
        default_factory=lambda: Path.home() / ".config" / "eidos" / "identity" / "SOUL.md",
        description="Path to SOUL.md file",
    )
    dream_hour: int = Field(
        default=5,
        ge=0,
        le=23,
        description="UTC hour for dream cycle (0-23)",
    )
    consolidation_window_days: int = Field(
        default=7,
        ge=1,
        description="Days of logs to consolidate in dream cycle",
    )
    voice_configs: dict[str, dict[str, Any]] = Field(
        default_factory=lambda: {
            "tatsuya": {"role": "Strategic_A_W", "style": "analytical", "model_type": "simple", "provider": "litellm", "model": "litellm/harness:free"},
            "miyuki": {"role": "Ethical_A_O", "style": "ethical", "model_type": "simple", "provider": "litellm", "model": "litellm/harness:free"},
            "erika": {"role": "Tactical_A_W", "style": "tactical", "model_type": "simple", "provider": "litellm", "model": "litellm/harness:free"},
            "mikihiko": {"role": "Pattern_A_W", "style": "intuitive", "model_type": "simple", "provider": "litellm", "model": "litellm/harness:free"},
            "pixie": {"role": "Exploratory_A_W", "style": "exploratory", "model_type": "creative", "provider": "strata", "model": "qwen4-35b-a3b-ud-iq4_xs"},
        },
        description="Configuration for each voice",
    )
    llm_gateway_url: str = Field(
        default="http://localhost:8768/mcp",
        description="URL for LLM Gateway MCP server (legacy, kept for compat)",
    )
    hindsight_url: str = Field(
        default="http://localhost:8888",
        description="URL for Hindsight server",
    )

    def get_voice_config(self, voice_id: str) -> dict[str, Any]:
        """Get configuration for a specific voice."""
        return self.voice_configs.get(voice_id, {})

    def create_gateway_config(self) -> "GatewayConfig":
        """Create GatewayConfig for in-process LLMGateway.
        
        Reads from environment variables (same as GatewayConfig does).
        """
        if not GATEWAY_CONFIG_AVAILABLE:
            raise RuntimeError("eidos-gateway not installed. Run: pip install -e ../eidos-gateway")
        return GatewayConfig()
