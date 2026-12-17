"""
PRERS Service Configuration
"""
from pathlib import Path

from eidos_shared.config import BaseServiceSettings
from pydantic import Field
from pydantic_settings import SettingsConfigDict


class PRERSConfig(BaseServiceSettings):
    """Configuration for PRERS Service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_prefix="PRERS_",
    )

    # Service
    host: str = Field(default="0.0.0.0", description="MCP server host")
    port: int = Field(default=8795, ge=1, le=65535, description="MCP server port")
    log_level: str = Field(default="INFO", description="Log level")

    # Assessment
    assessment_interval_hours: int = Field(default=24, ge=1, description="Assessment interval")
    enable_irt: bool = Field(default=True, description="Enable IRT calibration")
    enable_reliability: bool = Field(default=True, description="Enable reliability analysis")
    enable_norms: bool = Field(default=True, description="Enable normative baselines")

    # Thresholds
    liveness_threshold: float = Field(default=0.5, ge=0.0, le=1.0, description="Liveness alert threshold")
    dimension_flag_threshold: float = Field(default=0.4, ge=0.0, le=1.0, description="Dimension flag threshold")
    validity_penalty: float = Field(default=0.5, ge=0.0, le=1.0, description="Validity penalty factor")

    # IRT
    irt_max_iterations: int = Field(default=20, ge=1, description="IRT max iterations")
    irt_convergence_threshold: float = Field(default=1e-4, ge=0.0, description="IRT convergence")

    # Reliability
    cronbach_alpha_threshold: float = Field(default=0.7, ge=0.0, le=1.0, description="Minimum Cronbach α")
    test_retest_interval_days: int = Field(default=7, ge=1, description="Test-retest interval")

    # Norms
    norm_update_min_samples: int = Field(default=30, ge=5, description="Min samples for norm update")
    norm_decay_days: int = Field(default=30, ge=1, description="Norm decay period")

    # Dashboard
    dashboard_port: int = Field(default=8796, ge=1, le=65535, description="Dashboard HTTP port")
    dashboard_enabled: bool = Field(default=True, description="Enable dashboard")

    # Data
    data_dir: Path = Field(default=Path.home() / ".config" / "eidos" / "prers",
                           description="Data directory")

    # MCP
    mcp_timeout: float = Field(default=30.0, ge=0.1, description="MCP call timeout")
    mcp_max_retries: int = Field(default=3, ge=0, description="Max MCP retries")


def load_config(config_path: Path | None = None) -> PRERSConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults."""
    if config_path and config_path.exists():
        import yaml
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return PRERSConfig(**data)
    return PRERSConfig()
