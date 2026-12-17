import os
from pathlib import Path

import yaml
from eidos_shared.config import BaseServiceSettings
from pydantic import Field
from pydantic_settings import SettingsConfigDict


class CuriosityConfig(BaseServiceSettings):
    """Configuration for Curiosity Service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_prefix="CURIOSITY_",
    )

    # MCP Server
    mcp_port: int = Field(default=8790, ge=1, le=65535, description="MCP server port")
    mcp_host: str = Field(default="0.0.0.0", description="MCP server host")

    # HTTP Monitor
    monitor_port: int = Field(default=8791, ge=1, le=65535, description="Monitor HTTP port")

    # Tick interval for curiosity cycle (seconds)
    tick_interval: int = Field(default=60, ge=1, description="Curiosity cycle interval in seconds")

    # Novelty Buffer
    novelty_max_size: int = Field(default=1000, ge=100, description="Max novelty buffer size")
    novelty_embedding_dim: int = Field(default=384, ge=64, description="Embedding dimension for novelty")
    novelty_surprise_threshold: float = Field(default=0.7, ge=0.0, le=1.0, description="Surprise threshold")
    novelty_decay_rate: float = Field(default=0.95, ge=0.0, le=1.0, description="Novelty decay rate per tick")
    novelty_max_age_hours: int = Field(default=24, ge=1, description="Max age of novelty entries in hours")

    # World Model Uncertainty
    wm_uncertainty_threshold: float = Field(default=0.6, ge=0.0, le=1.0, description="Uncertainty threshold")
    wm_max_frontier_states: int = Field(default=50, ge=10, description="Max frontier states to track")
    wm_planning_horizon: int = Field(default=5, ge=1, le=20, description="Planning horizon for info gain")
    wm_info_gain_threshold: float = Field(default=0.1, ge=0.0, description="Min info gain for exploration")

    # Relational Gap Detection
    rel_trust_uncertainty_threshold: float = Field(default=0.4, ge=0.0, le=1.0, description="Trust uncertainty threshold")
    rel_intention_entropy_threshold: float = Field(default=0.5, ge=0.0, le=1.0, description="Intention entropy threshold")
    rel_importance_weight: float = Field(default=1.5, ge=0.0, description="Weight for relational goals")

    # Competence Progress
    comp_learning_velocity_threshold: float = Field(default=0.05, ge=0.0, description="Learning velocity threshold")
    comp_mastery_threshold: float = Field(default=0.8, ge=0.0, le=1.0, description="Mastery threshold")
    comp_progress_weight: float = Field(default=1.0, ge=0.0, description="Weight for competence goals")

    # Safety Gate
    safety_stress_threshold: float = Field(default=0.7, ge=0.0, le=1.0, description="Stress threshold for safety")
    safety_coherence_threshold: float = Field(default=0.3, ge=0.0, le=1.0, description="Coherence threshold for safety")
    safety_min_margin: float = Field(default=0.1, ge=0.0, le=1.0, description="Minimum safety margin")

    # Curiosity Drive Output
    drive_baseline: float = Field(default=0.3, ge=0.0, le=1.0, description="Baseline curiosity drive")
    drive_max: float = Field(default=1.0, ge=0.0, le=1.0, description="Maximum curiosity drive")
    drive_decay_half_life_hours: float = Field(default=4.0, ge=0.1, description="Drive decay half-life in hours")

    # Goal Generation
    goals_max_candidates: int = Field(default=10, ge=1, description="Max candidates per tick")
    goals_max_selected: int = Field(default=3, ge=1, description="Max selected goals per tick")
    goals_diversity_weight: float = Field(default=0.3, ge=0.0, le=1.0, description="Diversity weight in selection")
    goals_ucb_exploration: float = Field(default=1.5, ge=0.0, description="UCB exploration parameter")

    # MCP Client timeouts
    mcp_timeout: float = Field(default=30.0, ge=0.1, description="MCP call timeout in seconds")
    mcp_max_retries: int = Field(default=3, ge=0, description="Max MCP call retries")

    # Dependencies
    autonomy_core_mcp_url: str = Field(default="http://localhost:8783", description="Autonomy Core MCP URL")
    identity_mcp_url: str = Field(default="http://localhost:8776", description="Identity Service MCP URL")
    predict_learn_mcp_url: str = Field(default="http://localhost:8781", description="Predict-Learn MCP URL")


def load_config(config_path: Path | None = None) -> CuriosityConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults.
    Priority: env vars > YAML > defaults
    """
    if config_path and config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        # Handle nested curiosity config
        if "curiosity" in data:
            data = data["curiosity"]

        # Manually apply env vars with CURIOSITY_ prefix
        env_overrides = {}
        for key, value in os.environ.items():
            if key.startswith("CURIOSITY_"):
                config_key = key[10:].lower()  # Remove CURIOSITY_ prefix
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

        data.update(env_overrides)
        return CuriosityConfig(**data)

    return CuriosityConfig()
