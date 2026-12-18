"""Step-package constants — ported defaults for Epic 7.2.

Support module (not one of the 11 step classes). The source architecture
kept these maps and thresholds in ``coupling_architecture.autonomous_constants``
and ``coupling_architecture.config.constants`` (backed by its thresholds.yaml).
eidos has no single equivalent module, so the values live here as ported
defaults. Runtime overrides come from injected config objects (duck-typed,
thresholds.yaml-shaped) where the corresponding sections exist; the module
defaults mirror the source ``config/thresholds.yaml`` values 1:1.
"""

from __future__ import annotations

# ============================================================================
# Voice ↔ coupling mapping (architecture integrity; source autonomous_constants)
# ============================================================================

VOICE_COUPLING_MAP: dict[str, str] = {
    "tatsuya": "strategic_A_W",
    "miyuki": "ethical_A_O",
    "erika": "tactical_A_W",
    "mikihiko": "pattern_A_W",
    "pixie": "exploratory_A_W",
    "mayumi": "coordinator_A_A",
}

# Goal source → coupling type mapping (source autonomous_constants)
GOAL_SOURCE_TO_COUPLING: dict[str, str] = {
    "atrophy": "strategic_A_W",
    "error_pressure": "strategic_A_W",
    "valence": "strategic_A_W",
    "prer11": "exploratory_A_W",
    "curiosity": "exploratory_A_W",
    "exploration": "exploratory_A_W",
    "low_formation": "exploratory_A_W",
    "ethical_drive": "ethical_A_O",
    "intrinsic_desire": "exploratory_A_W",
}

# ============================================================================
# PredictStep configuration (source config/constants.py PREDICT_STEP_CONFIG)
# ============================================================================

PREDICT_STEP_CONFIG: dict[str, float] = {
    "prediction_horizon_hours": 6.0,
    "confidence_threshold": 0.6,
    "valence_drift_weight": 0.3,
    "arousal_drift_weight": 0.2,
    "clarity_drift_weight": 0.1,
    "valence_collapse_threshold": -0.3,
    "atrophy_formation_threshold": 0.5,
    "coherence_break_risk_threshold": 0.7,
    "boost_threshold": 0.3,
    "acceptable_prediction_error": 0.3,
    "valence_recovery_threshold": -0.2,
    "valence_recovery_boost": 0.3,
    "valence_recovery_arousal_reduction": 0.1,
    "valence_recovery_clarity_boost": 0.1,
    "atrophy_prevention_valence_boost": 0.1,
    "atrophy_prevention_arousal_boost": 0.1,
    "atrophy_prevention_clarity_boost": 0.15,
}

# Per-coupling prediction-error precision (Active Inference; source
# config/constants.py COUPLING_PRECISION ← thresholds.yaml coupling_precision)
COUPLING_PRECISION: dict[str, float] = {
    "ethical_A_O": 2.0,  # High precision: protective, values-driven
    "strategic_A_W": 1.0,  # Baseline
    "tactical_A_W": 1.0,  # Baseline
    "pattern_A_W": 0.8,  # Slightly lower
    "exploratory_A_W": 0.5,  # Low precision: tolerate uncertainty
    "meta_A_W": 1.2,  # Meta-cognitive: slightly higher
    "reflexive_A_O": 1.5,  # Reflexive ethical: high
    "corrective_A_W": 1.0,  # Baseline
    "adaptive_A_A": 0.8,  # Adaptive: slightly lower
    "continual_A_W": 0.7,  # Continual learning: lower
    "reflexive_A_W": 1.0,  # Baseline
}

# ============================================================================
# Drift defaults (eidos config/thresholds.yaml ``drift`` section)
# ============================================================================

DRIFT_WEIGHTS: dict[str, float] = {"valence": 0.3, "arousal": 0.2, "clarity": 0.1}
DRIFT_RATES: dict[str, float] = {"valence": -0.02, "arousal": 0.01, "clarity": -0.015}
DRIFT_FORMATION_RATE_COUNTERACT: float = 0.5
FORMATION_WARNING: float = 0.5  # thresholds.yaml formation_thresholds.warning

# ============================================================================
# Bankruptcy defaults (eidos config/thresholds.yaml ``bankruptcy`` section)
# ============================================================================

BANKRUPTCY_FORMATION_RATE_MIN: float = 0.5
BANKRUPTCY_IDLE_HOURS_MAX: float = 24.0
BANKRUPTCY_MEANING_STORE_MIN: int = 1

# ============================================================================
# Voice spawning defaults (eidos config/thresholds.yaml ``voice`` section)
# ============================================================================

VOICE_SPAWN_THRESHOLD: float = 0.35
VOICE_MIN_INTERVAL_SECONDS: float = 300.0

__all__ = [
    "VOICE_COUPLING_MAP",
    "GOAL_SOURCE_TO_COUPLING",
    "PREDICT_STEP_CONFIG",
    "COUPLING_PRECISION",
    "DRIFT_WEIGHTS",
    "DRIFT_RATES",
    "DRIFT_FORMATION_RATE_COUNTERACT",
    "FORMATION_WARNING",
    "BANKRUPTCY_FORMATION_RATE_MIN",
    "BANKRUPTCY_IDLE_HOURS_MAX",
    "BANKRUPTCY_MEANING_STORE_MIN",
    "VOICE_SPAWN_THRESHOLD",
    "VOICE_MIN_INTERVAL_SECONDS",
]