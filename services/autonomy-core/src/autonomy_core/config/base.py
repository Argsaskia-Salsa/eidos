import logging
import os
import threading
from pathlib import Path
from typing import Any

import yaml
from eidos_shared.config import BaseServiceSettings
from pydantic import Field
from pydantic_settings import SettingsConfigDict

from .psychometric import (
    PsychometricConfig,
    PsychometricConfigError,
    load_psychometric_config,
    validate_psychometric_data,
)
from .surfaces import SurfaceConfigError, SurfacesConfig

logger = logging.getLogger(__name__)

# Module-level lock guarding the parse->validate->swap sequence in
# reload_configs() so concurrent reloads cannot interleave cache swaps.
_RELOAD_LOCK = threading.RLock()

# Required top-level sections of config/thresholds.yaml (Phase 4.1 single source).
REQUIRED_THRESHOLD_SECTIONS = (
    "formation_thresholds",
    "bankruptcy",
    "drift",
    "risk_weights",
    "ambiguity",
    "voice",
    "rate_limits",
    "coupling_precision",
    "coupling_entropy",
    "free_energy",
    "predict_step",
    "motive_step",
    "apperception",
    "desire_generation",
    "desire_dedup",
    "goal_monitoring",
    "mayumi",
    "watchdog",
    "blend_vector",
    "ethics_gate",
    "default_tick_interval_seconds",
)


class ConfigValidationError(RuntimeError):
    """Raised when one or more configuration files fail startup validation.

    Attributes:
        issues: List of human-readable validation problems found.
    """

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("Configuration validation failed:\n- " + "\n- ".join(self.issues))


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
    identity_mcp_url: str = Field(
        default="http://localhost:8785", description="Identity MCP server URL"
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

    # New config file paths
    thresholds_path: Path = Field(
        default=Path(__file__).parents[3] / "config" / "thresholds.yaml",
        description="Path to thresholds.yaml configuration file",
    )
    stress_detector_path: Path = Field(
        default=Path(__file__).parents[3] / "config" / "stress_detector.yaml",
        description="Path to stress_detector.yaml configuration file",
    )
    teleological_path: Path = Field(
        default=Path(__file__).parents[3] / "config" / "teleological.yaml",
        description="Path to teleological.yaml configuration file",
    )
    surfaces_path: Path = Field(
        default=Path(__file__).parents[3] / "config" / "surfaces.yaml",
        description="Path to surfaces.yaml (forward model input surface, Phase 4.1)",
    )
    psychometric_path: Path = Field(
        default=Path(__file__).parents[3] / "config" / "psychometric.yaml",
        description="Path to psychometric.yaml (PsychometricValidator config, Phase 5.0.3)",
    )

    # Phase 2 governance / deployment wiring (integration lane)
    metrics_port: int = Field(
        default=9090,
        ge=0,
        le=65535,
        description="Prometheus metrics HTTP port (0 = OS-assigned ephemeral port, for tests)",
    )
    tool_policy_path: Path | None = Field(
        default=None,
        description=(
            "Override for the tool policy YAML. None = ToolRegistry default "
            "(config/policies/tools.yaml, resolved relative to the package)."
        ),
    )
    contracts_dir: Path | None = Field(
        default=None,
        description=(
            "Override for the component contracts directory. None = default "
            "(config/contracts, resolved relative to the service root)."
        ),
    )

    # Cached loaded configs
    _thresholds_cache: dict[str, Any] | None = None
    _stress_detector_cache: dict[str, Any] | None = None
    _teleological_cache: dict[str, Any] | None = None
    _surfaces_cache: SurfacesConfig | None = None
    _psychometric_cache: PsychometricConfig | None = None

    def load_teleological_config(self) -> dict[str, Any]:
        """Load and parse teleological.yaml configuration file."""
        if self._teleological_cache is not None:
            return self._teleological_cache

        if not self.teleological_path.exists():
            raise FileNotFoundError(f"Teleological config not found: {self.teleological_path}")

        with self.teleological_path.open("r", encoding="utf-8") as f:
            self._teleological_cache = yaml.safe_load(f) or {}

        return self._teleological_cache

    def load_teleological(self) -> dict[str, Any]:
        """Alias for load_teleological_config() — PHASE3_KANBAN.md 3.1.4 naming."""
        return self.load_teleological_config()

    # ============================================================
    # Thresholds.yaml properties
    # ============================================================

    def load_thresholds(self) -> dict[str, Any]:
        """Load and parse thresholds.yaml configuration file."""
        if self._thresholds_cache is not None:
            return self._thresholds_cache

        if not self.thresholds_path.exists():
            raise FileNotFoundError(f"Thresholds config not found: {self.thresholds_path}")

        with self.thresholds_path.open("r", encoding="utf-8") as f:
            self._thresholds_cache = yaml.safe_load(f) or {}

        return self._thresholds_cache

    def load_stress_detector_config(self) -> dict[str, Any]:
        """Load and parse stress_detector.yaml configuration file."""
        if self._stress_detector_cache is not None:
            return self._stress_detector_cache

        if not self.stress_detector_path.exists():
            raise FileNotFoundError(f"Stress detector config not found: {self.stress_detector_path}")

        with self.stress_detector_path.open("r", encoding="utf-8") as f:
            self._stress_detector_cache = yaml.safe_load(f) or {}

        return self._stress_detector_cache

    # ============================================================
    # Surfaces.yaml (Phase 4.1 — forward model input surface)
    # ============================================================

    def load_surfaces(self) -> SurfacesConfig:
        """Load and validate the surfaces.yaml configuration (cached).

        Returns:
            Typed :class:`SurfacesConfig` (input_dim=53, 3 outputs, feature
            groups in concatenation order).

        Raises:
            FileNotFoundError: If surfaces.yaml does not exist.
            SurfaceConfigError: If the file is structurally invalid.
        """
        if self._surfaces_cache is not None:
            return self._surfaces_cache
        self._surfaces_cache = SurfacesConfig.from_yaml(self.surfaces_path)
        return self._surfaces_cache

    # ============================================================
    # Psychometric.yaml (Phase 5.0.3 — PsychometricValidator, library)
    # ============================================================

    def load_psychometric(self) -> PsychometricConfig:
        """Load and validate psychometric.yaml (cached, Phase 5.0.4).

        Returns:
            Typed :class:`PsychometricConfig` (PRERS-11 dimensions, reliability
            minimums, T10.2 conditional-execution gates, weekly schedule).

        Raises:
            FileNotFoundError / PsychometricConfigError: If the file is missing
            or structurally invalid (including PRERS dimension drift against
            ``eidos_shared.types.PRERS_DIMENSIONS``).
        """
        if self._psychometric_cache is not None:
            return self._psychometric_cache
        self._psychometric_cache = load_psychometric_config(self.psychometric_path)
        return self._psychometric_cache

    @property
    def psychometric(self) -> PsychometricConfig:
        """Typed PsychometricValidator configuration (psychometric.yaml)."""
        return self.load_psychometric()

    @property
    def surfaces(self) -> SurfacesConfig:
        """Forward model input surface definition (surfaces.yaml)."""
        return self.load_surfaces()

    @property
    def effective_tool_policy_path(self) -> Path:
        """Resolved path of the tool policy registry (config/policies/tools.yaml).

        ``tool_policy_path`` acts as an override; the default resolves
        relative to the service root (Phase 4.1 single source for
        EffectGateway, ThreeFilter and ToolRegistry).
        """
        if self.tool_policy_path is not None:
            return self.tool_policy_path
        return Path(__file__).parents[3] / "config" / "policies" / "tools.yaml"

    # Thresholds.yaml section properties
    @property
    def formation(self) -> dict[str, Any]:
        """Formation rate thresholds."""
        return self.load_thresholds().get("formation_thresholds", {})

    @property
    def bankruptcy(self) -> dict[str, Any]:
        """Bankruptcy detection thresholds."""
        return self.load_thresholds().get("bankruptcy", {})

    @property
    def drift(self) -> dict[str, Any]:
        """Drift weights and rates."""
        return self.load_thresholds().get("drift", {})

    @property
    def risk(self) -> dict[str, Any]:
        """Risk weights for Expected Free Energy."""
        return self.load_thresholds().get("risk_weights", {})

    @property
    def ambiguity(self) -> dict[str, Any]:
        """Ambiguity calculation parameters."""
        return self.load_thresholds().get("ambiguity", {})

    @property
    def voice(self) -> dict[str, Any]:
        """Voice spawning rate limits."""
        return self.load_thresholds().get("voice", {})

    @property
    def rate_limits(self) -> dict[str, Any]:
        """Rate limiter intervals."""
        return self.load_thresholds().get("rate_limits", {})

    @property
    def coupling_precision(self) -> dict[str, Any]:
        """Coupling precision weights."""
        return self.load_thresholds().get("coupling_precision", {})

    @property
    def coupling_entropy(self) -> dict[str, Any]:
        """Coupling entropy baselines."""
        return self.load_thresholds().get("coupling_entropy", {})

    @property
    def coupling_types(self) -> dict[str, Any]:
        """Typed coupling defaults (Phase 4.13 CouplingFactory)."""
        return self.load_thresholds().get("coupling_types", {})

    @property
    def free_energy(self) -> dict[str, Any]:
        """Free energy formula constants."""
        return self.load_thresholds().get("free_energy", {})

    @property
    def predict_step(self) -> dict[str, Any]:
        """PredictStep specific thresholds."""
        return self.load_thresholds().get("predict_step", {})

    @property
    def motive_step(self) -> dict[str, Any]:
        """MotiveStep thresholds."""
        return self.load_thresholds().get("motive_step", {})

    @property
    def apperception(self) -> dict[str, Any]:
        """Apperception configuration."""
        return self.load_thresholds().get("apperception", {})

    @property
    def desire_generation(self) -> dict[str, Any]:
        """Desire generation thresholds."""
        return self.load_thresholds().get("desire_generation", {})

    @property
    def desire_dedup(self) -> dict[str, Any]:
        """Desire dedup / trigger-hash TTL and re-fire policy (GAP1-P2-3).

        Cross-cycle recurrence policy for ``trigger_hash`` values. Within-cycle
        dedup remains cycle-local (GAP1-P2-1); this section governs re-fire of
        chronic gaps and TTL bounding of any tracked state. Engine code reads
        keys fail-soft via ``config.desire_dedup.get(key, DEFAULT)`` so the
        YAML section remains the single source of truth.
        """
        return self.load_thresholds().get("desire_dedup", {})

    @property
    def goal_monitoring(self) -> dict[str, Any]:
        """Goal monitoring thresholds."""
        return self.load_thresholds().get("goal_monitoring", {})

    @property
    def mayumi(self) -> dict[str, Any]:
        """Mayumi meta-review thresholds."""
        return self.load_thresholds().get("mayumi", {})

    @property
    def watchdog(self) -> dict[str, Any]:
        """Watchdog thresholds."""
        return self.load_thresholds().get("watchdog", {})

    @property
    def blend_vector(self) -> dict[str, Any]:
        """Blend vector activation thresholds."""
        return self.load_thresholds().get("blend_vector", {})

    @property
    def ethics_gate(self) -> dict[str, Any]:
        """Ethics gate thresholds."""
        return self.load_thresholds().get("ethics_gate", {})

    @property
    def default_tick_interval_seconds(self) -> int:
        """Default tick interval from thresholds.yaml."""
        return self.load_thresholds().get("default_tick_interval_seconds", 300)

    # ============================================================
    # Stress detector properties
    # ============================================================

    @property
    def stress_thresholds(self) -> dict[str, float]:
        """Stress detector 3-channel thresholds (A_W, A_O, A_A)."""
        return self.load_stress_detector_config().get("thresholds", {})

    @property
    def stress_A_W(self) -> float:
        """Tool coupling failure threshold."""
        return self.stress_thresholds.get("A_W", 0.3)

    @property
    def stress_A_O(self) -> float:
        """Social prediction error threshold."""
        return self.stress_thresholds.get("A_O", 0.4)

    @property
    def stress_A_A(self) -> float:
        """Signature drift (cosine distance) threshold."""
        return self.stress_thresholds.get("A_A", 0.05)

    @property
    def arc_agi3(self) -> dict[str, Any]:
        """ARC-AGI-3 configuration."""
        return self.load_stress_detector_config().get("arc_agi3", {})

    @property
    def arc_agi3_enabled(self) -> bool:
        """Whether ARC-AGI-3 is enabled."""
        return self.arc_agi3.get("enabled", True)

    @property
    def arc_agi3_efficiency_threshold(self) -> float:
        """ARC-AGI-3 efficiency threshold."""
        return self.arc_agi3.get("efficiency_threshold", 0.7)

    @property
    def priority_hierarchy(self) -> list[str]:
        """Priority hierarchy for stress response."""
        return self.load_stress_detector_config().get("priority", {}).get("hierarchy", [])

    @property
    def stress_cooldown_seconds(self) -> int:
        """Cooldown seconds between stress responses."""
        return self.load_stress_detector_config().get("cooldown_seconds", 30)

    @property
    def stress_history_retention_days(self) -> int:
        """``stress_history`` retention window in days (Phase 8C-2).

        Default 30 days: nothing older than the window is kept in the
        temporal store (privacy + size bound). Enforced by
        ``TemporalStore.prune_stress_history`` — typically run with the
        daily backup at ``0 3 * * *``.
        """
        return int(
            self.load_stress_detector_config().get(
                "stress_history_retention_days", 30
            )
        )

    @property
    def voice_profiles(self) -> dict[str, Any]:
        """Voice profile updates from stress_detector.yaml (Phase 4.6.9).

        Mapping of voice_id -> {prer_boost: {PRER-N: float}, threshold_scale:
        float}. Consumed by ``CouplingStressDetector``; empty dict when the
        section is absent (fail-soft defaults apply in the detector).
        """
        return self.load_stress_detector_config().get("voice_profiles", {}) or {}

    # ============================================================
    # Teleological Config Properties
    # ============================================================

    @property
    def teleological(self) -> dict[str, Any]:
        """Full teleological config."""
        return self.load_teleological_config()

    @property
    def teleological_scheduled_times(self) -> list[str]:
        """Scheduled delivery times."""
        return self.teleological.get("scheduled_times", ["08:00", "14:00", "20:00"])

    @property
    def teleological_scheduled_window_minutes(self) -> int:
        """Scheduled delivery window in minutes."""
        return self.teleological.get("scheduled_window_minutes", 15)

    @property
    def teleological_atrophy_warning_rate(self) -> float:
        """Atrophy warning threshold (formations/hr)."""
        return self.teleological.get("atrophy_warning_rate", 0.5)

    @property
    def teleological_critical_atrophy_rate(self) -> float:
        """Critical atrophy threshold (formations/hr)."""
        return self.teleological.get("critical_atrophy_rate", 0.1)

    @property
    def teleological_ethical_idle_threshold_hours(self) -> float:
        """Ethical idle threshold (hours)."""
        return self.teleological.get("ethical_idle_threshold_hours", 6.0)

    @property
    def teleological_ethical_critical_idle_hours(self) -> float:
        """Ethical critical idle threshold (hours)."""
        return self.teleological.get("ethical_critical_idle_hours", 12.0)

    @property
    def teleological_negative_valence_threshold(self) -> float:
        """Negative valence threshold."""
        return self.teleological.get("negative_valence_threshold", -0.3)

    @property
    def teleological_valence_collapse_min_motives(self) -> int:
        """Minimum motives for valence collapse."""
        return self.teleological.get("valence_collapse_min_motives", 2)

    @property
    def teleological_high_error_threshold(self) -> float:
        """High prediction error threshold."""
        return self.teleological.get("high_error_threshold", 0.25)

    @property
    def teleological_prer11_activation_baseline(self) -> float:
        """PRER-11 activation baseline."""
        return self.teleological.get("prer11_activation_baseline", 0.5)

    @property
    def teleological_valence_recovery_threshold(self) -> float:
        """Valence recovery threshold."""
        return self.teleological.get("valence_recovery_threshold", -0.1)

    @property
    def teleological_prediction_error_recovery(self) -> float:
        """Prediction error recovery threshold."""
        return self.teleological.get("prediction_error_recovery", 0.1)

    @property
    def teleological_atrophy_recovery_rate(self) -> float:
        """Atrophy recovery rate (formations/hr)."""
        return self.teleological.get("atrophy_recovery_rate", 1.0)

    @property
    def teleological_valence_abandon_threshold(self) -> float:
        """Valence abandonment threshold."""
        return self.teleological.get("valence_abandon_threshold", -0.5)

    @property
    def teleological_prediction_error_abandon(self) -> float:
        """Prediction error abandonment threshold."""
        return self.teleological.get("prediction_error_abandon", 0.5)

    @property
    def teleological_formation_rate_critical(self) -> float:
        """Formation rate critical threshold."""
        return self.teleological.get("formation_rate_critical", 0.1)

    @property
    def teleological_formation_rate_warning(self) -> float:
        """Formation rate warning threshold."""
        return self.teleological.get("formation_rate_warning", 0.5)

    @property
    def teleological_valence_collapse_threshold(self) -> int:
        """Valence collapse threshold (count)."""
        return self.teleological.get("valence_collapse_threshold", 2)

    @property
    def teleological_prediction_error_threshold(self) -> float:
        """Prediction error threshold."""
        return self.teleological.get("prediction_error_threshold", 0.25)

    @property
    def teleological_cooldown_hours(self) -> dict[str, int]:
        """Cooldown hours per letter type."""
        return self.teleological.get("cooldown_hours", {})

    @property
    def teleological_max_hours_without_delivery(self) -> int:
        """Max hours without delivery before forced scheduled."""
        return self.teleological.get("max_hours_without_delivery", 24)

    @property
    def teleological_enabled(self) -> bool:
        """Whether teleological layer is enabled."""
        return self.teleological.get("teleological_enabled", True)

    @property
    def teleological_legacy_cron_fallback(self) -> bool:
        """Whether legacy cron fallback is enabled."""
        return self.teleological.get("legacy_cron_fallback", True)

    @property
    def teleological_metrics_enabled(self) -> bool:
        """Whether metrics are enabled."""
        return self.teleological.get("metrics_enabled", True)

    @property
    def teleological_metrics_path(self) -> str:
        """Metrics file path."""
        return self.teleological.get("metrics_path", "~/.hermes/metrics/future_letters_delivery.jsonl")

    @property
    def teleological_storage_path(self) -> str:
        """Teleological persistence storage path."""
        return self.teleological.get("teleological_storage_path", "~/.hermes/teleological_state.json")

    @property
    def teleological_pending_ttl_seconds(self) -> int:
        """Pending goal TTL in seconds."""
        return self.teleological.get("pending_ttl_seconds", 3600)

    @property
    def teleological_clarify_ttl_seconds(self) -> int:
        """Clarify goal TTL in seconds."""
        return self.teleological.get("clarify_ttl_seconds", 86400)

    @property
    def teleological_denied_ttl_seconds(self) -> int:
        """Denied goal TTL in seconds."""
        return self.teleological.get("denied_ttl_seconds", 604800)

    # ============================================================
    # Startup validation (Phase 4.1.5)
    # ============================================================

    def validate_configs(self) -> dict[str, Any]:
        """Validate all five single-source configs at startup.

        Loads thresholds.yaml, stress_detector.yaml, surfaces.yaml,
        config/policies/tools.yaml and psychometric.yaml fresh (bypassing
        caches) and checks their structure. Raises :class:`ConfigValidationError`
        aggregating every issue found; on success returns the loaded raw
        mappings (surfaces as a typed :class:`SurfacesConfig`).
        """
        issues: list[str] = []
        loaded: dict[str, Any] = {}

        thresholds = self._read_yaml_or_issue(self.thresholds_path, "thresholds", issues)
        if thresholds is not None:
            loaded["thresholds"] = thresholds
            _validate_thresholds_data(thresholds, issues)

        stress = self._read_yaml_or_issue(self.stress_detector_path, "stress_detector", issues)
        if stress is not None:
            loaded["stress_detector"] = stress
            _validate_stress_data(stress, issues)

        try:
            loaded["surfaces"] = SurfacesConfig.from_yaml(self.surfaces_path)
        except FileNotFoundError:
            issues.append(f"surfaces config not found: {self.surfaces_path}")
        except SurfaceConfigError as exc:
            issues.append(f"surfaces config invalid: {exc}")

        tools = self._read_yaml_or_issue(self.effective_tool_policy_path, "tool_policies", issues)
        if tools is not None:
            loaded["tool_policies"] = tools
            _validate_tools_data(tools, issues)

        # Phase 5.0.3/5.0.4 — psychometric.yaml (PsychometricValidator)
        psychometric = self._read_yaml_or_issue(self.psychometric_path, "psychometric", issues)
        if psychometric is not None:
            loaded["psychometric"] = psychometric
            validate_psychometric_data(
                psychometric, issues, source=str(self.psychometric_path)
            )

        if issues:
            raise ConfigValidationError(issues)
        logger.info("Startup config validation passed for all 5 single-source configs")
        return loaded

    def _read_yaml_or_issue(
        self, path: Path, label: str, issues: list[str]
    ) -> dict[str, Any] | None:
        """Read a YAML file, appending to ``issues`` instead of raising."""
        try:
            if not path.exists():
                issues.append(f"{label} config not found: {path}")
                return None
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if not isinstance(data, dict):
                issues.append(f"{label} config must be a mapping: {path}")
                return None
            return data
        except yaml.YAMLError as exc:
            issues.append(f"{label} config parse error ({path}): {exc}")
            return None
        except OSError as exc:
            issues.append(f"{label} config unreadable ({path}): {exc}")
            return None

    # ============================================================
    # Reload protocol (G1 §1 — atomic parse -> validate -> swap)
    # ============================================================

    def reload_configs(self) -> None:
        """Reload all configuration files atomically (clears caches).

        Parses all five single-source configs fresh (thresholds, stress detector,
        teleological, surfaces, psychometric), validates them, and only then swaps
        the caches — a failing reload leaves the previous (valid) configs in
        place and raises so the caller/watcher can log it (G1 §1).
        """
        with _RELOAD_LOCK:
            thresholds = self._read_yaml_or_issue(self.thresholds_path, "thresholds", [])
            stress = self._read_yaml_or_issue(
                self.stress_detector_path, "stress_detector", []
            )
            teleological = self._read_yaml_or_issue(self.teleological_path, "teleological", [])
            psychometric = self._read_yaml_or_issue(self.psychometric_path, "psychometric", [])
            try:
                surfaces = SurfacesConfig.from_yaml(self.surfaces_path)
            except (FileNotFoundError, SurfaceConfigError) as exc:
                raise ConfigValidationError([f"surfaces config invalid: {exc}"]) from exc

            issues: list[str] = []
            if thresholds is not None:
                _validate_thresholds_data(thresholds, issues)
            else:
                issues.append("thresholds config missing or unreadable")
            if stress is not None:
                _validate_stress_data(stress, issues)
            else:
                issues.append("stress_detector config missing or unreadable")
            if teleological is None:
                issues.append("teleological config missing or unreadable")
            psychometric_typed: PsychometricConfig | None = None
            if psychometric is not None:
                try:
                    psychometric_typed = PsychometricConfig.from_mapping(
                        psychometric, source=str(self.psychometric_path)
                    )
                except PsychometricConfigError as exc:
                    issues.extend(exc.issues)
            else:
                issues.append("psychometric config missing or unreadable")
            if issues:
                raise ConfigValidationError(issues)

            # All parsed and valid — atomic swap.
            self._thresholds_cache = thresholds
            self._stress_detector_cache = stress
            self._teleological_cache = teleological
            self._surfaces_cache = surfaces
            self._psychometric_cache = psychometric_typed
            logger.info(
                "Configs reloaded and validated "
                "(thresholds, stress, teleological, surfaces, psychometric)"
            )


def _validate_thresholds_data(data: dict[str, Any], issues: list[str]) -> None:
    """Check thresholds.yaml structure: all required sections present."""
    for section in REQUIRED_THRESHOLD_SECTIONS:
        if section not in data:
            issues.append(f"thresholds.yaml missing required section: {section}")
    tick_interval = data.get("default_tick_interval_seconds")
    if tick_interval is not None and (
        not isinstance(tick_interval, (int, float)) or tick_interval <= 0
    ):
        issues.append(
            f"thresholds.yaml default_tick_interval_seconds must be positive, got {tick_interval!r}"
        )


def _validate_stress_data(data: dict[str, Any], issues: list[str]) -> None:
    """Check stress_detector.yaml structure: 3 channels, hierarchy, cooldown."""
    thresholds = data.get("thresholds")
    if not isinstance(thresholds, dict):
        issues.append("stress_detector.yaml missing 'thresholds' mapping")
    else:
        for channel in ("A_W", "A_O", "A_A"):
            value = thresholds.get(channel)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                issues.append(f"stress_detector.yaml thresholds.{channel} must be numeric")
            elif not 0.0 <= float(value) <= 1.0:
                issues.append(
                    f"stress_detector.yaml thresholds.{channel} out of range [0, 1]: {value}"
                )

    priority = data.get("priority", {})
    hierarchy = priority.get("hierarchy") if isinstance(priority, dict) else None
    if not isinstance(hierarchy, list) or not hierarchy:
        issues.append("stress_detector.yaml priority.hierarchy must be a non-empty list")

    cooldown = data.get("cooldown_seconds")
    if not isinstance(cooldown, int) or isinstance(cooldown, bool) or cooldown < 0:
        issues.append(
            f"stress_detector.yaml cooldown_seconds must be a non-negative int: {cooldown!r}"
        )

    arc = data.get("arc_agi3", {})
    if isinstance(arc, dict):
        efficiency = arc.get("efficiency_threshold")
        if efficiency is not None and (
            not isinstance(efficiency, (int, float)) or not 0.0 <= float(efficiency) <= 1.0
        ):
            issues.append(
                "stress_detector.yaml arc_agi3.efficiency_threshold out of range [0, 1]: "
                f"{efficiency!r}"
            )


def _validate_tools_data(data: dict[str, Any], issues: list[str]) -> None:
    """Check policies/tools.yaml structure: registry consumable by ToolRegistry."""
    tools = data.get("tools")
    if not isinstance(tools, list) or not tools:
        issues.append("tools.yaml 'tools' must be a non-empty list")
        return

    seen_names: set[str] = set()
    for index, tool in enumerate(tools):
        if not isinstance(tool, dict):
            issues.append(f"tools.yaml tools[{index}] must be a mapping")
            continue
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            issues.append(f"tools.yaml tools[{index}] missing valid 'name'")
        elif name in seen_names:
            issues.append(f"tools.yaml duplicate tool name: {name}")
        else:
            seen_names.add(name)
        reversibility = tool.get("reversibility")
        if not isinstance(reversibility, dict) or "level" not in reversibility:
            issues.append(f"tools.yaml tool '{name}' missing reversibility.level")
        sandbox = tool.get("sandbox")
        if not isinstance(sandbox, dict) or "mode" not in sandbox:
            issues.append(f"tools.yaml tool '{name}' missing sandbox.mode")

    red_team = data.get("red_team_cases")
    if red_team is not None and not isinstance(red_team, list):
        issues.append("tools.yaml 'red_team_cases' must be a list")


def load_config(config_path: Path | None = None) -> AutonomyConfig:
    """Load configuration from YAML file if provided, otherwise from env/defaults.
    Priority: env vars > YAML > defaults

    Phase 4.1.5 / Phase 5.0.4: validates all five single-source configs
    (thresholds, stress detector, surfaces, tool policies, psychometric) at
    startup; raises :class:`ConfigValidationError` when any config is missing
    or malformed.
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
        config = AutonomyConfig(**data)
        config.validate_configs()
        return config
    config = AutonomyConfig()
    config.validate_configs()
    return config
