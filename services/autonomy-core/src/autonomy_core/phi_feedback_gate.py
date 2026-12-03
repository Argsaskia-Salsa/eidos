"""
Phi Feedback Gate — Bidirectional PRERS ↔ Φ coupling with explicit gating.

ADR-006: No silent drift. All Φ→PRERS changes logged with reason.
"""

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from autonomy_core.phi_monitor import PhiResult

logger = logging.getLogger(__name__)


@dataclass
class PhiFeedbackConfig:
    """Configuration for phi_feedback_gate thresholds and behavior."""
    # Minimum delta from current PRERS value to trigger update (10% = 0.1)
    update_threshold: float = 0.1
    # Maximum PRERS update magnitude per cycle (prevents overshoot)
    max_update_per_cycle: float = 0.2
    # Minimum Φ to consider for architectural_clarity update
    min_phi_for_architectural: float = 0.05
    # Minimum stability for long_term_coherence update
    min_stability_for_coherence: float = 0.5
    # Minimum mice count for exploratory_A_W update
    min_mice_for_exploration: int = 1
    # Cooldown cycles between feedback applications (0 = no cooldown)
    cooldown_cycles: int = 1
    # Valence dampening factor (0-1): reduces feedback when valence is negative
    valence_dampening: float = 0.5


@dataclass
class PhiFeedbackResult:
    """Result of phi_feedback_gate computation."""
    updates: dict[str, float]  # PRERS dimension -> new value
    reasons: dict[str, str]    # PRERS dimension -> human-readable reason
    skipped: dict[str, str]    # PRERS dimension -> reason skipped
    phi_value: float
    mice_count: int
    crystallized_count: int
    cooldown_remaining: int


def compute_phi_feedback(
    prers_scores: dict[str, float],
    phi_result: PhiResult,
    mice: list[dict],
    crystallized_concepts: list[dict],
    config: PhiFeedbackConfig | None = None,
    current_cycle: int = 0,
    last_feedback_cycle: int = -999,
    valence: float = 0.0,
) -> PhiFeedbackResult:
    """
    Explicit gated feedback from IIT Φ → PRERS.
    
    Returns PRERS dimension updates ONLY if conditions met.
    All updates are logged with reasons.
    
    Args:
        prers_scores: Current PRERS scores dict
        phi_result: Result of Φ computation
        mice: List of MICE concepts from Φ computation
        crystallized_concepts: List of concepts that crystallized this cycle
        config: PhiFeedbackConfig (uses defaults if None)
        current_cycle: Current dream cycle number
        last_feedback_cycle: Last cycle when feedback was applied
        valence: Current valence (for dampening)
        
    Returns:
        PhiFeedbackResult with updates, reasons, and skipped dimensions
    """
    config = config or PhiFeedbackConfig()
    
    updates = {}
    reasons = {}
    skipped = {}
    
    # Check cooldown
    if current_cycle - last_feedback_cycle < config.cooldown_cycles:
        cooldown_remaining = config.cooldown_cycles - (current_cycle - last_feedback_cycle)
        skipped["all"] = f"Cooldown active ({cooldown_remaining} cycles remaining)"
        return PhiFeedbackResult(
            updates={},
            reasons={},
            skipped=skipped,
            phi_value=phi_result.phi,
            mice_count=len(mice),
            crystallized_count=len(crystallized_concepts),
            cooldown_remaining=cooldown_remaining,
        )
    
    # Valence dampening
    dampening_factor = 1.0
    if valence < 0 and config.valence_dampening > 0:
        dampening_factor = 1.0 - (abs(valence) * config.valence_dampening)
        dampening_factor = max(0.1, dampening_factor)  # Floor at 10%
    
    # 1. architectural_clarity ← Φ level (gated)
    current_arch = prers_scores.get("architectural_clarity", 0.5)
    target_arch = phi_result.phi
    delta_arch = abs(target_arch - current_arch)
    
    if (
        phi_result.phi >= config.min_phi_for_architectural
        and delta_arch > config.update_threshold
    ):
        # Apply dampening and clamp update magnitude
        raw_update = target_arch
        # Dampen toward current value
        dampened_update = current_arch + (raw_update - current_arch) * dampening_factor
        # Clamp max change per cycle
        max_change = config.max_update_per_cycle
        clamped_update = max(current_arch - max_change, min(current_arch + max_change, dampened_update))
        # Final clamp to [0, 1]
        clamped_update = max(0.0, min(1.0, clamped_update))
        
        updates["architectural_clarity"] = clamped_update
        reasons["architectural_clarity"] = (
            f"Phi={phi_result.phi:.3f} shifted from {current_arch:.3f} to {clamped_update:.3f} "
            f"(delta={delta_arch:.3f}, dampening={dampening_factor:.2f})"
        )
        logger.info(
            "phi_feedback_gate: architectural_clarity = %.3f (phi=%.3f, "
            "delta=%.3f, dampening=%.2f, valence=%.2f)",
            clamped_update, phi_result.phi, delta_arch, dampening_factor, valence
        )
    else:
        skipped["architectural_clarity"] = (
            f"Phi={phi_result.phi:.3f} delta={delta_arch:.3f} <= threshold={config.update_threshold} "
            f"or phi < {config.min_phi_for_architectural}"
        )
    
    # 2. long_term_coherence ← concept stability (gated)
    if crystallized_concepts:
        avg_stability = sum(c.get("stability_score", 0.8) for c in crystallized_concepts) / len(crystallized_concepts)
        current_coherence = prers_scores.get("long_term_coherence", 0.5)
        delta_coherence = abs(avg_stability - current_coherence)
        
        if (
            avg_stability >= config.min_stability_for_coherence
            and delta_coherence > config.update_threshold
        ):
            raw_update = avg_stability
            dampened_update = current_coherence + (raw_update - current_coherence) * dampening_factor
            max_change = config.max_update_per_cycle
            clamped_update = max(current_coherence - max_change, min(current_coherence + max_change, dampened_update))
            clamped_update = max(0.0, min(1.0, clamped_update))
            
            updates["long_term_coherence"] = clamped_update
            reasons["long_term_coherence"] = (
                f"Crystallized={len(crystallized_concepts)}, avg_stability={avg_stability:.3f} "
                f"shifted from {current_coherence:.3f} to {clamped_update:.3f} "
                f"(delta={delta_coherence:.3f}, dampening={dampening_factor:.2f})"
            )
            logger.info(
                "phi_feedback_gate: long_term_coherence = %.3f (crystallized=%d, "
                "avg_stability=%.3f, delta=%.3f, dampening=%.2f)",
                clamped_update, len(crystallized_concepts), avg_stability, delta_coherence, dampening_factor
            )
        else:
            skipped["long_term_coherence"] = (
                f"Crystallized={len(crystallized_concepts)}, avg_stability={avg_stability:.3f} "
                f"delta={delta_coherence:.3f} <= threshold={config.update_threshold} "
                f"or stability < {config.min_stability_for_coherence}"
            )
    else:
        skipped["long_term_coherence"] = "No crystallized concepts this cycle"
    
    # 3. exploratory_A_W ← concept exploration rate (gated)
    mice_above_threshold = len([m for m in mice if m.get('phi', 0) > 0.3])
    exploration_rate = mice_above_threshold / 5.0  # 5 voices max
    current_exploratory = prers_scores.get("exploratory_A_W", 0.5)
    delta_exploratory = abs(exploration_rate - current_exploratory)
    
    if (
        mice_above_threshold >= config.min_mice_for_exploration
        and delta_exploratory > config.update_threshold
    ):
        raw_update = exploration_rate
        dampened_update = current_exploratory + (raw_update - current_exploratory) * dampening_factor
        max_change = config.max_update_per_cycle
        clamped_update = max(current_exploratory - max_change, min(current_exploratory + max_change, dampened_update))
        clamped_update = max(0.0, min(1.0, clamped_update))
        
        updates["exploratory_A_W"] = clamped_update
        reasons["exploratory_A_W"] = (
            f"MICE>0.3={mice_above_threshold}, rate={exploration_rate:.3f} "
            f"shifted from {current_exploratory:.3f} to {clamped_update:.3f} "
            f"(delta={delta_exploratory:.3f}, dampening={dampening_factor:.2f})"
        )
        logger.info(
            "phi_feedback_gate: exploratory_A_W = %.3f (mice_above_0.3=%d, "
            "rate=%.3f, delta=%.3f, dampening=%.2f)",
            clamped_update, mice_above_threshold, exploration_rate, delta_exploratory, dampening_factor
        )
    else:
        skipped["exploratory_A_W"] = (
            f"MICE>0.3={mice_above_threshold}, rate={exploration_rate:.3f} "
            f"delta={delta_exploratory:.3f} <= threshold={config.update_threshold} "
            f"or mice < {config.min_mice_for_exploration}"
        )
    
    # Log summary
    if updates:
        logger.info(
            "phi_feedback_gate: Applied %d PRERS updates (phi=%.3f, mice=%d, crystallized=%d, valence=%.2f)",
            len(updates), phi_result.phi, len(mice), len(crystallized_concepts), valence
        )
    else:
        logger.debug(
            "phi_feedback_gate: No updates applied (phi=%.3f, mice=%d, crystallized=%d)",
            phi_result.phi, len(mice), len(crystallized_concepts)
        )
    
    return PhiFeedbackResult(
        updates=updates,
        reasons=reasons,
        skipped=skipped,
        phi_value=phi_result.phi,
        mice_count=len(mice),
        crystallized_count=len(crystallized_concepts),
        cooldown_remaining=0,
    )


async def apply_phi_feedback(
    state_vector,
    phi_result: PhiResult,
    mice: list[dict],
    crystallized_concepts: list[dict],
    dream_cycle_count: int = 0,
    config: PhiFeedbackConfig | None = None,
) -> PhiFeedbackResult:
    """
    Apply phi feedback to StateVector.
    
    This is the main entry point for DreamCycle to apply PRERS ↔ Φ feedback.
    
    Args:
        state_vector: StateVector instance with prers_scores, valence, etc.
        phi_result: Result of Φ computation
        mice: List of MICE concepts
        crystallized_concepts: List of crystallized concepts
        dream_cycle_count: Current dream cycle number (for cooldown)
        config: PhiFeedbackConfig (uses defaults if None)
        
    Returns:
        PhiFeedbackResult with details of what was applied/skipped
    """
    config = config or PhiFeedbackConfig()
    
    # Get current PRERS scores
    prers_scores = dict(state_vector.prers_scores) if hasattr(state_vector, 'prers_scores') else {}
    
    # Get current valence
    valence = state_vector.valence if hasattr(state_vector, 'valence') else 0.0
    
    # Get last feedback cycle from state vector (stored in phi_history or similar)
    last_feedback_cycle = getattr(state_vector, '_last_phi_feedback_cycle', -999)
    
    # Compute feedback
    result = compute_phi_feedback(
        prers_scores=prers_scores,
        phi_result=phi_result,
        mice=mice,
        crystallized_concepts=crystallized_concepts,
        config=config,
        current_cycle=dream_cycle_count,
        last_feedback_cycle=last_feedback_cycle,
        valence=valence,
    )
    
    # Apply updates to StateVector if any
    if result.updates:
        for dim, value in result.updates.items():
            state_vector.prers_scores[dim] = value
        
        # Record last feedback cycle
        state_vector._last_phi_feedback_cycle = dream_cycle_count
        
        # Log to phi_history
        state_vector.phi_history.append({
            "cycle": dream_cycle_count,
            "phi": phi_result.phi,
            "mice_count": len(mice),
            "crystallized_count": len(crystallized_concepts),
            "prers_updates": result.updates,
            "reasons": result.reasons,
            "valence": valence,
        })
    
    return result


def get_phi_feedback_config() -> PhiFeedbackConfig:
    """Get default phi feedback configuration."""
    return PhiFeedbackConfig(
        update_threshold=0.1,
        max_update_per_cycle=0.2,
        min_phi_for_architectural=0.05,
        min_stability_for_coherence=0.5,
        min_mice_for_exploration=1,
        cooldown_cycles=1,
        valence_dampening=0.5,
    )