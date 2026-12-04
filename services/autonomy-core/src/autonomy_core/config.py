import os
from pathlib import Path

import yaml
from eidos_shared.config import BaseServiceSettings
from pydantic import Field
from pydantic_settings import SettingsConfigDict


class AutonomyConfig(BaseServiceSettings):
    """Configuration for Autonomy Core service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_prefix="AUTONOMY_",
    )

    tick_interval: int = Field(default=30, ge=1, description="Tick interval in seconds")
    monitor_port: int = Field(default=8783, ge=1, le=65535, description="Monitor HTTP/WebSocket port")
    scheduled_times: list[str] = Field(
        default=["08:00", "14:00", "20:00"],
        description="Scheduled delivery times (UTC)",
    )
    cooldown_hours: dict[str, int] = Field(
        default={"CRITICAL": 0, "HIGH": 2, "MEDIUM": 4, "LOW": 8},
        description="Cooldown hours per priority level",
    )
    compact_max_delivered_keep: int = Field(
        default=50, ge=1, description="Max delivered letters to keep after compaction"
    )
    compact_max_total_size_kb: int = Field(
        default=8, ge=1, description="Max total size in KB after compaction"
    )
    stress_threshold_high: float = Field(
        default=0.7, ge=0.0, le=1.0, description="High stress threshold"
    )
    stress_threshold_critical: float = Field(
        default=0.85, ge=0.0, le=1.0, description="Critical stress threshold"
    )
    governance_enabled: bool = Field(
        default=True, description="Enable governance filters"
    )
    desire_cycle_interval_hours: int = Field(
        default=6, ge=1, description="Desire cycle interval in hours"
    )
    dream_cycle_interval_hours: int = Field(
        default=24, ge=1, description="Dream cycle interval in hours"
    )

    apperception_mcp_url: str = Field(
        default="http://localhost:8780", description="Apperception MCP server URL"
    )
    predict_learn_mcp_url: str = Field(
        default="http://localhost:8781", description="Predict-Learn MCP server URL"
    )
    reflexd_mcp_url: str = Field(
        default="http://localhost:8770", description="Reflexd MCP server URL"
    )
    temporal_store_mcp_url: str = Field(
        default="http://localhost:8782", description="Temporal Store MCP server URL"
    )
    curiosity_mcp_url: str = Field(
        default="http://localhost:8790", description="Curiosity Service MCP server URL"
    )
    curiosity_tick_interval: int = Field(
        default=60, ge=1, description="Curiosity tick interval in seconds"
    )
    curiosity_enabled: bool = Field(
        default=True, description="Enable curiosity integration"
    )
    llm_temperature: float = Field(
        default=0.7, ge=0.0, le=2.0, description="LLM sampling temperature"
    )

    social_bonds: dict[str, float] = Field(
        default_factory=dict, description="Social bond strengths with other agents (0.0-1.0)"
    )

    mcp_timeout: float = Field(default=30.0, ge=0.1, description="MCP call timeout in seconds")
    mcp_max_retries: int = Field(default=3, ge=0, description="Max MCP call retries")

    state_vector_path: Path = Field(
        default=Path.home() / ".config" / "eidos" / "state_vector.json",
        description="Path to state vector JSON file",
    )
    state_backup_count: int = Field(
        default=5, ge=1, description="Number of state vector backups to keep"
    )


def load_config(config_path: Path | None = None) -> AutonomyConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults.
    Priority: env vars > YAML > defaults
    """
    if config_path and config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        # Manually apply env vars with AUTONOMY_ prefix
        env_overrides = {}
        for key, value in os.environ.items():
            if key.startswith("AUTONOMY_"):
                config_key = key[9:].lower()  # Remove AUTONOMY_ prefix
                # Convert to appropriate type
                if config_key in data:
                    original_value = data[config_key]
                    if isinstance(original_value, bool):
                        env_overrides[config_key] = value.lower() in ("true", "1", "yes")
                    elif isinstance(original_value, int):
                        env_overrides[config_key] = int(value)
                    elif isinstance(original_value, float):
                        env_overrides[config_key] = float(value)
                    elif isinstance(original_value, list):
                        env_overrides[config_key] = [v.strip() for v in value.split(",")]
                    else:
                        env_overrides[config_key] = value

        # Merge: env overrides take priority over YAML
        data.update(env_overrides)
        return AutonomyConfig(**data)
    return AutonomyConfig()
