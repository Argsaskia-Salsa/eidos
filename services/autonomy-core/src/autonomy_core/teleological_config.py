"""
Teleological Configuration — Single Source of Truth
Eidos Migration — Phase 3 (task 3.1)

All thresholds, time windows, and constants for the teleological layer.
Import from here instead of duplicating values across modules.

Placement note: PHASE3_KANBAN.md planned ``autonomy_core/config/teleological.py``,
but this module lives at package top level because ``autonomy_core/config.py``
(AutonomyConfig) owns that name — a subpackage and a same-named module cannot
coexist in the same directory. Single-source semantics are preserved: runtime
values load from ``config/teleological.yaml`` and the PRERS mapping from
``config/prers_mapping.yaml``.
"""

from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


@dataclass(frozen=True)
class TeleologicalConfig:
    """Immutable configuration for teleological layer."""

    # ============================================================
    # TIMEZONE & SCHEDULING
    # ============================================================
    TIMEZONE: ZoneInfo = ZoneInfo("UTC")
    SCHEDULED_TIMES: tuple[time, ...] = (time(8, 0), time(14, 0), time(20, 0))
    SCHEDULED_WINDOW_MINUTES: int = 15

    # ============================================================
    # GOAL GENERATOR THRESHOLDS
    # ============================================================
    # Atrophy thresholds (coupling formations per hour)
    ATROPHY_WARNING_RATE: float = 0.5  # warning: formation < 0.5/hr
    CRITICAL_ATROPHY_RATE: float = 0.1  # critical: formation < 0.1/hr

    # Ethical idle thresholds (hours)
    ETHICAL_IDLE_THRESHOLD_HOURS: float = 6.0  # regular ethical_idle goal
    ETHICAL_CRITICAL_IDLE_HOURS: float = 12.0  # hard override: self_diagnostic

    # Valence thresholds
    NEGATIVE_VALENCE_THRESHOLD: float = -0.3  # valence < -0.3 = negative
    VALENCE_COLLAPSE_MIN_MOTIVES: int = 2  # 2+ motives negative = collapse

    # Prediction error
    HIGH_ERROR_THRESHOLD: float = 0.25  # prediction_error > 25%

    # PRER-11 continual learning
    PRER11_ACTIVATION_BASELINE: float = 0.5

    # ============================================================
    # GOAL MONITOR THRESHOLDS (progress evaluation)
    # ============================================================
    # Recovery targets (when goal considered DONE)
    VALENCE_RECOVERY_THRESHOLD: float = -0.1  # valence > -0.1 = recovered
    PREDICTION_ERROR_RECOVERY: float = 0.1  # error < 0.1 = recovered
    ATROPHY_RECOVERY_RATE: float = 1.0  # formation > 1.0/hr = recovered

    # Abandonment thresholds
    VALENCE_ABANDON_THRESHOLD: float = -0.5  # valence < -0.5 = abandon
    PREDICTION_ERROR_ABANDON: float = 0.5  # error > 0.5 = abandon

    # ============================================================
    # DELIVERY SCHEDULER THRESHOLDS (reference same values)
    # ============================================================
    FORMATION_RATE_CRITICAL: float = 0.1
    FORMATION_RATE_WARNING: float = 0.5
    VALENCE_COLLAPSE_THRESHOLD: int = 2
    PREDICTION_ERROR_THRESHOLD: float = 0.25

    # ============================================================
    # COOLDOWNS (prevent spam delivery)
    # ============================================================
    # Hours before same letter type can be delivered again
    COOLDOWN_HOURS: dict[str, int] | None = None

    # ============================================================
    # ANTI-STARVATION
    # ============================================================
    MAX_HOURS_WITHOUT_DELIVERY: int = 24  # force scheduled if silent this long

    # ============================================================
    # FEATURE FLAGS
    # ============================================================
    TELEOLOGICAL_ENABLED: bool = True
    LEGACY_CRON_FALLBACK: bool = True

    # ============================================================
    # METRICS / OBSERVABILITY
    # ============================================================
    METRICS_ENABLED: bool = True
    METRICS_PATH: str = "~/.hermes/metrics/future_letters_delivery.jsonl"

    # ============================================================
    # PERSISTENCE
    # ============================================================
    TELEOLOGICAL_STORAGE_PATH: str = "~/.hermes/teleological_state.json"

    # ============================================================
    # AGENDA ENGINE TTL CONSTANTS
    # ============================================================
    PENDING_TTL_SECONDS: int = 3600  # 1 hour default
    CLARIFY_TTL_SECONDS: int = 86400  # 24 hours default
    DENIED_TTL_SECONDS: int = 604800  # 7 days default

    def __post_init__(self):
        """Initialize derived fields."""
        object.__setattr__(
            self,
            "COOLDOWN_HOURS",
            {
                "self_diagnostic": 12,
                "strategic_intervention": 6,
                "strategic_perturbation": 4,
                "valence_recovery": 3,
                "error_pressure_report": 2,
                "verification_report": 1,
                "meaning_sharing": 6,
                "scheduled": 5,  # prevent double-delivery in same slot
            },
        )


# Singleton instance
CONFIG = TeleologicalConfig()


# Convenience exports for backward compatibility
TIMEZONE = CONFIG.TIMEZONE
SCHEDULED_TIMES = CONFIG.SCHEDULED_TIMES
SCHEDULED_WINDOW_MINUTES = CONFIG.SCHEDULED_WINDOW_MINUTES

ATROPHY_WARNING_RATE = CONFIG.ATROPHY_WARNING_RATE
CRITICAL_ATROPHY_RATE = CONFIG.CRITICAL_ATROPHY_RATE
ETHICAL_IDLE_THRESHOLD = CONFIG.ETHICAL_IDLE_THRESHOLD_HOURS
ETHICAL_CRITICAL_IDLE_HOURS = CONFIG.ETHICAL_CRITICAL_IDLE_HOURS
NEGATIVE_VALENCE_THRESHOLD = CONFIG.NEGATIVE_VALENCE_THRESHOLD
VALENCE_COLLAPSE_MIN_MOTIVES = CONFIG.VALENCE_COLLAPSE_MIN_MOTIVES
HIGH_ERROR_THRESHOLD = CONFIG.HIGH_ERROR_THRESHOLD

FORMATION_RATE_CRITICAL = CONFIG.FORMATION_RATE_CRITICAL
FORMATION_RATE_WARNING = CONFIG.FORMATION_RATE_WARNING
VALENCE_COLLAPSE_THRESHOLD = CONFIG.VALENCE_COLLAPSE_THRESHOLD
PREDICTION_ERROR_THRESHOLD = CONFIG.PREDICTION_ERROR_THRESHOLD

VALENCE_RECOVERY_THRESHOLD = CONFIG.VALENCE_RECOVERY_THRESHOLD
VALENCE_ABANDON_THRESHOLD = CONFIG.VALENCE_ABANDON_THRESHOLD
PREDICTION_ERROR_RECOVERY = CONFIG.PREDICTION_ERROR_RECOVERY
PREDICTION_ERROR_ABANDON = CONFIG.PREDICTION_ERROR_ABANDON
ATROPHY_RECOVERY_RATE = CONFIG.ATROPHY_RECOVERY_RATE

COOLDOWN_HOURS = CONFIG.COOLDOWN_HOURS
MAX_HOURS_WITHOUT_DELIVERY = CONFIG.MAX_HOURS_WITHOUT_DELIVERY
TELEOLOGICAL_ENABLED = CONFIG.TELEOLOGICAL_ENABLED
LEGACY_CRON_FALLBACK = CONFIG.LEGACY_CRON_FALLBACK

PRER11_ACTIVATION_BASELINE = CONFIG.PRER11_ACTIVATION_BASELINE

METRICS_ENABLED = CONFIG.METRICS_ENABLED
METRICS_PATH = CONFIG.METRICS_PATH

TELEOLOGICAL_STORAGE_PATH = CONFIG.TELEOLOGICAL_STORAGE_PATH

PENDING_TTL_SECONDS = CONFIG.PENDING_TTL_SECONDS
CLARIFY_TTL_SECONDS = CONFIG.CLARIFY_TTL_SECONDS
DENIED_TTL_SECONDS = CONFIG.DENIED_TTL_SECONDS


def load_prers_mapping(config_path: Path | None = None) -> dict:
    """Load PRERS mapping from YAML file."""
    if config_path is None:
        # Look in the config directory at service root level
        config_path = Path(__file__).parent.parent.parent / "config" / "prers_mapping.yaml"

    if not config_path.exists():
        raise FileNotFoundError(f"PRERS mapping config not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# PRERS mapping for goal sources (used by goal_generator, meaning_engine, goal_monitor)
# Loaded from YAML file for single source of truth
_PRERS_MAPPING_CACHE: dict | None = None


def get_prers_mapping(config_path: Path | None = None) -> dict:
    """Get PRERS mapping (cached)."""
    global _PRERS_MAPPING_CACHE
    if _PRERS_MAPPING_CACHE is None:
        _PRERS_MAPPING_CACHE = load_prers_mapping(config_path)
    return _PRERS_MAPPING_CACHE


# Backward-compatible module-level access to PRERS_MAPPING (PEP 562).
# Resolved lazily from config/prers_mapping.yaml on first attribute access,
# so importing this module never requires the YAML file to exist (e.g. when
# the package is installed without the service-root config/ directory).
def __getattr__(name: str):
    if name == "PRERS_MAPPING":
        return get_prers_mapping()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
