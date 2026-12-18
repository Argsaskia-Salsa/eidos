"""
Neuromodulator State & Estimation — Autonomous Core v2

Anokhin-inspired neuromodulator estimation from valence/arousal/clarity/stress.
Ported from coupling_architecture.autonomous_v2.core.state_manager._estimate_neuromodulator_state.

NOTE: NeuromodulatorState dataclass is defined in eidos_shared.types (shared across services).
This module only provides the estimation function.
"""

from typing import Any

from eidos_shared.types import _clip01, NeuromodulatorState


def estimate_neuromodulator_state(
    actual_valence: float,
    actual_arousal: float,
    actual_clarity: float,
    stress_level: float,
) -> NeuromodulatorState:
    """
    Estimate neuromodulator levels from system observations.

    Anokhin-inspired formulation:
    - Serotonin: inversely related to stress/rumination, positively to clarity
      Low stress + high clarity = high serotonin
    - Dopamine: reward prediction error proxy
      Positive valence + low arousal = DA phasic burst (reward)
      We use valence as a proxy for RPE in the absence of explicit prediction
    - Norepinephrine: arousal + novelty (stress as novelty proxy)
      High stress/arousal = high NE (phasic orienting + tonic vigilance)

    All outputs clipped to [0, 1] bounds.
    """
    # Serotonin: inversely related to stress/rumination, positively to clarity
    # Low stress + high clarity = high serotonin
    serotonin = _clip01(0.5 + 0.3 * (actual_clarity - stress_level))

    # Dopamine: reward prediction error proxy
    # Positive valence + low arousal = DA phasic burst (reward)
    # We'll use valence as a proxy for RPE in the absence of explicit prediction
    dopamine = _clip01(0.5 + 0.4 * (actual_valence - 0.2 * actual_arousal))

    # Norepinephrine: arousal + novelty (stress as novelty proxy)
    # High stress/arousal = high NE (phasic orienting + tonic vigilance)
    norepinephrine = _clip01(0.5 + 0.4 * (actual_arousal + stress_level * 0.5))

    return NeuromodulatorState(
        serotonin=serotonin, dopamine=dopamine, norepinephrine=norepinephrine
    )


# --- Measurement helper functions ---


def measure_actual_valence(motive_signatures: list[Any]) -> float:
    """Measure actual system valence from coupling monitor valence gradients."""
    if not motive_signatures:
        return 0.0
    valences = [sig.valence for sig in motive_signatures]
    return sum(valences) / len(valences)


def measure_actual_arousal(stress_level: float) -> float:
    """Measure actual system arousal from stress level."""
    return min(1.0, stress_level * 1.2)


def measure_actual_clarity(apperception_layer: Any | None) -> float:
    """Measure actual system clarity from apperception coherence."""
    if apperception_layer and hasattr(apperception_layer, "last_coherence"):
        return getattr(apperception_layer, "last_coherence", 0.7)
    return 0.7  # Default baseline