from __future__ import annotations

from pathlib import Path
from typing import Any

from eidos_shared.config import BaseServiceSettings
from identity.voice_config import (
    VOICE_IDENTITY_YAML,
    VOICE_SAFETY_YAML,
    VoiceIdentityStoreConfig,
    VoiceSafetyConfig,
    validate_voice_configs,
)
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
    # Phase 5.8.6: session identity snapshot injection target — the compressed
    # Evolution Log (identity.md) is written here at dream-cycle end and read
    # back by autonomy_core.session_context.SessionContextLoader at tick startup.
    session_context_dir: Path = Field(
        default_factory=lambda: Path.home() / ".hermes" / "session_context",
        description="Directory for session context injection (identity.md)",
    )

    # Phase 5.0.4 — single-source voice configs (no service-local overrides)
    voice_identity_config_path: Path = Field(
        default=VOICE_IDENTITY_YAML,
        description="Path to voice_identity.yaml (VoiceIdentityStore config, Phase 5.0.1)",
    )
    voice_safety_config_path: Path = Field(
        default=VOICE_SAFETY_YAML,
        description="Path to voice_safety.yaml (VoiceSafetyMonitor config, Phase 5.0.2)",
    )

    # Cached typed Phase 5 voice configs (private attrs, pydantic v2 pattern)
    _voice_identity_cache: VoiceIdentityStoreConfig | None = None
    _voice_safety_cache: VoiceSafetyConfig | None = None

    def load_voice_identity_config(self) -> VoiceIdentityStoreConfig:
        """Load and validate voice_identity.yaml (cached, Phase 5.0.4).

        Raises:
            VoiceConfigError: If the file is missing, unparseable or invalid.
        """
        if self._voice_identity_cache is not None:
            return self._voice_identity_cache
        from identity.voice_config import load_voice_identity_config

        self._voice_identity_cache = load_voice_identity_config(self.voice_identity_config_path)
        return self._voice_identity_cache

    def load_voice_safety_config(self) -> VoiceSafetyConfig:
        """Load and validate voice_safety.yaml (cached, Phase 5.0.4).

        Raises:
            VoiceConfigError: If the file is missing, unparseable or invalid.
        """
        if self._voice_safety_cache is not None:
            return self._voice_safety_cache
        from identity.voice_config import load_voice_safety_config

        self._voice_safety_cache = load_voice_safety_config(self.voice_safety_config_path)
        return self._voice_safety_cache

    def validate_configs(self) -> dict[str, Any]:
        """Validate both Phase 5 voice configs at startup (Phase 5.0.4).

        Reads voice_identity.yaml and voice_safety.yaml fresh, parses them
        into frozen dataclasses and raises :class:`VoiceConfigError`
        aggregating every issue found; on success returns the raw mappings
        keyed ``voice_identity`` / ``voice_safety``.
        """
        return validate_voice_configs(
            self.voice_identity_config_path, self.voice_safety_config_path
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


def load_identity_config(config_path: Path | None = None) -> IdentityConfig:
    """Load IdentityConfig from YAML (if provided) and validate Phase 5 configs.

    Startup validation hook (Phase 5.0.4): after constructing the settings
    object, validates ``voice_identity.yaml`` + ``voice_safety.yaml`` and
    raises :class:`identity.voice_config.VoiceConfigError` on any issue —
    mirroring ``autonomy_core.config.load_config`` (Phase 4.1.5).

    Priority: env vars > YAML > defaults (pydantic-settings semantics).
    """
    if config_path and config_path.exists():
        import yaml

        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        config = IdentityConfig(**data)
    else:
        config = IdentityConfig()
    config.validate_configs()
    return config
