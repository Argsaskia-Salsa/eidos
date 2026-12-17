"""
PRERS Service Configuration
"""
from pathlib import Path

from eidos_shared.config import BaseServiceSettings
from eidos_shared.types import PRERS_DIMENSIONS, IRTModelType
from pydantic import Field, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

# Default per-dimension pass thresholds (ported from coupling-architecture
# PRERSScoringEngine._dimension_thresholds; PRER-11 added for Phase 6).
_DEFAULT_DIMENSION_THRESHOLDS: dict[str, float] = {
    "PRER-1": 0.6,   # Objectness
    "PRER-2": 0.6,   # Agentness
    "PRER-3": 0.6,   # Geometry
    "PRER-4": 0.6,   # Topology
    "PRER-5": 0.7,   # Numbers
    "PRER-6": 0.6,   # Social
    "PRER-7": 0.5,   # Compositionality
    "PRER-8": 0.6,   # Abstraction
    "PRER-9": 0.5,   # Causal
    "PRER-10": 0.5,  # Meta-learning
    "PRER-11": 0.5,  # Reflexivity
}

_PRERS_DATA_DIR = Path.home() / ".config" / "eidos" / "prers"


class PRERSConfig(BaseServiceSettings):
    """Configuration for PRERS Service.

    Single source for the whole PRERS psychometric stack (Phase 6.1):
    ``config/prers.yaml`` supplies every field below; env vars with the
    ``PRERS_`` prefix override individual settings; the dataclass defaults
    keep the service startable with no config file at all.
    """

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

    # Per-dimension pass thresholds (Phase 6.1.1) — keys are canonical
    # PRER-1..PRER-11 ids from eidos_shared.types.PRERS_DIMENSIONS (Decision 1).
    dimension_thresholds: dict[str, float] = Field(
        default_factory=lambda: dict(_DEFAULT_DIMENSION_THRESHOLDS),
        description="Minimum mean item score to pass each PRER dimension",
    )

    # IRT
    irt_max_iterations: int = Field(default=20, ge=1, description="IRT max iterations")
    irt_convergence_threshold: float = Field(default=1e-4, ge=0.0, description="IRT convergence")
    irt_model: str = Field(
        default=IRTModelType.PL_3.value,
        description="IRT model: 1PL | 2PL | 3PL (Decision 4)",
    )
    irt_tolerance: float = Field(default=1e-4, gt=0.0, description="IRT parameter tolerance")
    irt_quadrature_points: int = Field(
        default=41, ge=5, description="Gauss-Hermite quadrature points for theta integration",
    )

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
    data_dir: Path = Field(default=_PRERS_DATA_DIR, description="Data directory")

    # Persistent artifact paths (Phase 6.1.1)
    item_bank_path: Path = Field(
        default=_PRERS_DATA_DIR / "items.jsonl",
        description="PRERS item bank (JSONL, versioned header)",
    )
    calibration_path: Path = Field(
        default=_PRERS_DATA_DIR / "calibration.json",
        description="IRT calibration file (Decision 4 schema)",
    )
    reliability_path: Path = Field(
        default=_PRERS_DATA_DIR / "reliability.json",
        description="Reliability report output path",
    )
    normative_db_path: Path = Field(
        default=_PRERS_DATA_DIR / "norms.jsonl",
        description="Normative baselines (JSONL)",
    )
    test_battery_path: Path = Field(
        default=_PRERS_DATA_DIR / "sessions.jsonl",
        description="Test session persistence (JSONL)",
    )

    # Scheduling
    cron_schedule: str = Field(
        default="0 * * * *",
        description="Hourly PRERS baseline collection (5-field cron expression)",
    )

    # MCP
    mcp_timeout: float = Field(default=30.0, ge=0.1, description="MCP call timeout")
    mcp_max_retries: int = Field(default=3, ge=0, description="Max MCP retries")

    @field_validator(
        "data_dir", "item_bank_path", "calibration_path",
        "reliability_path", "normative_db_path", "test_battery_path",
        mode="before",
    )
    @classmethod
    def _expand_user(cls, value: object) -> object:
        """Expand ``~`` in YAML/env path values (pydantic does not do it)."""
        if isinstance(value, str) and value.startswith("~"):
            return str(Path(value).expanduser())
        return value

    @model_validator(mode="after")
    def _validate_phase6_fields(self) -> "PRERSConfig":
        """Startup validation (Phase 6.1.4): reject unknown dimensions,
        out-of-range thresholds and unsupported IRT models."""
        unknown = set(self.dimension_thresholds) - set(PRERS_DIMENSIONS)
        if unknown:
            msg = f"unknown dimension_thresholds keys: {sorted(unknown)}"
            raise ValueError(msg)
        for dim, value in self.dimension_thresholds.items():
            if not 0.0 <= value <= 1.0:
                msg = f"dimension_thresholds[{dim}]={value} outside [0, 1]"
                raise ValueError(msg)
        valid_models = {m.value for m in IRTModelType}
        if self.irt_model not in valid_models:
            msg = f"irt_model={self.irt_model!r} not in {sorted(valid_models)}"
            raise ValueError(msg)
        if len(self.cron_schedule.split()) != 5:
            msg = f"cron_schedule must be a 5-field cron expression, got {self.cron_schedule!r}"
            raise ValueError(msg)
        return self


def load_config(config_path: Path | None = None) -> PRERSConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults.

    The YAML file is validated on construction: unknown dimension keys,
    out-of-range thresholds, unsupported IRT models and malformed cron
    expressions raise ``ValidationError`` (Phase 6.1.4 startup validation).
    """
    if config_path and config_path.exists():
        import yaml
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return PRERSConfig(**data)
    return PRERSConfig()
