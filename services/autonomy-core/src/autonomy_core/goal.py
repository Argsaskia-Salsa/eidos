"""
Autonomous Goal Generator — Teleological Layer P1
Eidos Migration — Phase 3

Generates goals from system state WITHOUT external prompts.
Goals arise from: coupling formation rate, ethical idle, valence gradients, PRER-11.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from eidos_shared.types import GoalPriority, GoalSpec, SystemState

from autonomy_core.teleological_config import (
    ATROPHY_WARNING_RATE,
    CRITICAL_ATROPHY_RATE,
    ETHICAL_CRITICAL_IDLE_HOURS,
    ETHICAL_IDLE_THRESHOLD,
    HIGH_ERROR_THRESHOLD,
    NEGATIVE_VALENCE_THRESHOLD,
    PRER11_ACTIVATION_BASELINE,
    get_prers_mapping,
)


@dataclass
class Goal:
    """Autonomously generated goal."""

    id: str
    description: str
    motive: str  # leading motive that generated this goal
    priority: GoalPriority
    valence: str  # "growth" | "protection" | "maintenance"
    prers_dimensions: list[str]  # PRERS dimensions engaged
    estimated_effort: float  # 0.0-1.0
    success_criteria: str  # how to know it's done
    source: str  # "atrophy" | "ethical_idle" | "valence" | "prer11" | "error_pressure"
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


def _active_goals(state: SystemState) -> list[Goal]:
    """Active goals attached to state, if any.

    SystemState does not always carry an ``active_goals`` attribute
    (active goals live on the agenda in core.py); treat missing as empty.
    """
    return list(getattr(state, "active_goals", None) or [])


# ============================================================================
# GOAL GENERATION RULES
# ============================================================================


def generate_goals_from_state(state: SystemState) -> list[Goal]:
    """
    Main entry point: generate prioritized goals from system state.
    Returns goals sorted by priority (CRITICAL first).
    """
    goals = []

    # Track sources to prevent duplicates
    used_sources = set()

    # 1. CRITICAL ATROPHY (formation rate < 0.1/hr) — Tatsuya's invariant
    # Check this FIRST, independent of atrophy warning
    if state.coupling_formation_rate < CRITICAL_ATROPHY_RATE and "atrophy" not in used_sources:
        goals.append(
            Goal(
                id=f"critical_topology_rescue_{uuid.uuid4().hex[:8]}",
                description=f"CRITICAL: Coupling formation rate {state.coupling_formation_rate:.2f}/hr — inject synthetic perturbation to prevent topology collapse",
                motive="strategic_A_W",
                priority=GoalPriority.CRITICAL,
                valence="growth",
                prers_dimensions=["PRER-11", "PRER-7", "PRER-8", "PRER-9"],
                estimated_effort=0.8,
                success_criteria="Formation rate > 1.0/hr sustained for 1 hour",
                source="atrophy",
            )
        )
        used_sources.add("atrophy")

    # 2. ATROPHY WARNING (formation rate < 0.5/hr) — only if not critical
    # Use separate if, not elif, so both can be checked (but only one added due to used_sources)
    if state.coupling_formation_rate < ATROPHY_WARNING_RATE and "atrophy" not in used_sources:
        goals.append(
            Goal(
                id=f"atrophy_synthetic_perturbation_{uuid.uuid4().hex[:8]}",
                description=f"Coupling formation rate {state.coupling_formation_rate:.2f}/hr below threshold — inject controlled perturbation to surface prediction errors",
                motive="strategic_A_W",
                priority=GoalPriority.HIGH,
                valence="growth",
                prers_dimensions=["PRER-11", "PRER-7", "PRER-4"],
                estimated_effort=0.5,
                success_criteria="Formation rate > 0.5/hr, A_W prediction error < 0.3",
                source="atrophy",
            )
        )
        used_sources.add("atrophy")

    # 3. ETHICAL IDLE — Miyuki's invariant
    # 6h < idle <= 12h: regular ethical_idle re-engagement goal (plan §3.3.2).
    # idle > 12h: self_diagnostic hard override INSTEAD (removes ethical_idle goals).
    if (
        state.ethical_A_O_idle_hours > ETHICAL_CRITICAL_IDLE_HOURS
        and "self_diagnostic" not in used_sources
    ):
        # Hard override: remove any existing ethical_idle goals from active_goals
        # (SystemState may not carry active_goals — generator is stateless w.r.t. agenda)
        if hasattr(state, "active_goals"):
            state.active_goals = [
                g for g in state.active_goals if g.source != "ethical_idle"
            ]

        goals.append(
            Goal(
                id=f"self_diagnostic_{uuid.uuid4().hex[:8]}",
                description=f"MANDATORY: Self-diagnostic letter (ethical_A_O idle {state.ethical_A_O_idle_hours:.1f}h — silence = dereliction)",
                motive="ethical_A_O",
                priority=GoalPriority.CRITICAL,
                valence="protection",
                prers_dimensions=get_prers_mapping()["self_diagnostic"],
                estimated_effort=0.4,
                success_criteria="Self-diagnostic letter written, ethical_A_O fired",
                source="self_diagnostic",
            )
        )
        used_sources.add("self_diagnostic")
    elif (
        ETHICAL_IDLE_THRESHOLD
        < state.ethical_A_O_idle_hours
        <= ETHICAL_CRITICAL_IDLE_HOURS
        and "ethical_idle" not in used_sources
    ):
        goals.append(
            Goal(
                id=f"ethical_idle_reengagement_{uuid.uuid4().hex[:8]}",
                description=f"Ethical_A_O idle {state.ethical_A_O_idle_hours:.1f}h — re-engage ethical coupling via PRER-2/6 validation before dereliction threshold",
                motive="ethical_A_O",
                priority=GoalPriority.HIGH,
                valence="protection",
                prers_dimensions=get_prers_mapping()["ethical_idle"],
                estimated_effort=0.3,
                success_criteria="Ethical_A_O re-engaged: idle < 6h, ethical_A_O valence > 0",
                source="ethical_idle",
            )
        )
        used_sources.add("ethical_idle")

    # 4. HIGH PREDICTION ERROR PRESSURE
    if state.prediction_error_rate > HIGH_ERROR_THRESHOLD and "error_pressure" not in used_sources:
        goals.append(
            Goal(
                id=f"strategic_recalibration_{uuid.uuid4().hex[:8]}",
                description=f"Prediction error rate {state.prediction_error_rate:.0%} — strategic_A_W recalibration of A_W channel",
                motive="strategic_A_W",
                priority=GoalPriority.HIGH,
                valence="growth",
                prers_dimensions=["PRER-1", "PRER-3", "PRER-4", "PRER-7"],
                estimated_effort=0.4,
                success_criteria="A_W prediction error < 0.15, strategic_A_W valence > 0",
                source="error_pressure",
            )
        )
        used_sources.add("error_pressure")

    # 5. NEGATIVE VALENCE RECOVERY (per motive)
    for motive_id, valence in state.valence_gradients.items():
        if valence < NEGATIVE_VALENCE_THRESHOLD and f"valence_{motive_id}" not in used_sources:
            goals.append(_create_valence_recovery_goal(motive_id, valence, state))
            used_sources.add(f"valence_{motive_id}")

    # 6. PRER-11 CONTINUAL LEARNING (always generate if no active prer11 goal)
    if state.prer11_activation > PRER11_ACTIVATION_BASELINE and "prer11" not in used_sources:
        if not any(g.source == "prer11" for g in _active_goals(state)):
            goals.append(
                Goal(
                    id=f"prer11_exploration_{uuid.uuid4().hex[:8]}",
                    description="Autonomous novel coupling formation — explore uncharted topology region",
                    motive="adaptive_A_A",
                    priority=GoalPriority.MEDIUM,
                    valence="growth",
                    prers_dimensions=get_prers_mapping()["prer11"],
                    estimated_effort=0.3,
                    success_criteria="Formation rate > 1.0/hr, adaptive_A_A valence > 0",
                    source="prer11",
                )
            )
            used_sources.add("prer11")

    # 7. EPISTEMIC GOALS (Active Inference: uncertainty reduction)
    # Trigger: meaning_store empty + formation_rate low + no active epistemic goal.
    # Independent of PRER-11 activation (plan §3.3.2).
    # Engages PRER-11 (continual learning), PRER-9 (causal), PRER-10 (meta-learning)
    meaning_stats = getattr(state, "meaning_stats", {})
    meanings_extracted = meaning_stats.get("total_meanings", 0)
    episodes_processed = meaning_stats.get("episodes_processed", 0)

    epistemic_triggered = (
        meanings_extracted == 0
        and state.coupling_formation_rate < 1.0
        and "epistemic" not in used_sources
        and not any(g.source == "epistemic" for g in _active_goals(state))
    )

    if epistemic_triggered:
        goals.append(
            Goal(
                id=f"epistemic_exploration_{uuid.uuid4().hex[:8]}",
                description=(
                    f"EPISTEMIC: Zero meanings extracted ({episodes_processed} episodes processed) "
                    f"with formation rate {state.coupling_formation_rate:.2f}/hr — "
                    f"generate controlled perturbations to surface novel prediction errors "
                    f"and extract meaning via active inference"
                ),
                motive="adaptive_A_A",  # Epistemic goals driven by adaptive meta-learning
                priority=GoalPriority.HIGH,
                valence="growth",
                prers_dimensions=["PRER-11", "PRER-9", "PRER-10", "PRER-4", "PRER-7"],
                estimated_effort=0.4,
                success_criteria="meaning_store.total_meanings > 0, meaning_extraction_rate > 0.1/hr",
                source="epistemic",
            )
        )
        used_sources.add("epistemic")

    # 7. LETTER SCHEDULED (Future-Letters integration)
    if getattr(state, "letter_schedule_due", False) and "letter_scheduled" not in used_sources:
        # Also check active_goals for existing letter_scheduled goal
        if not any(g.source == "letter_scheduled" for g in _active_goals(state)):
            goals.append(
                Goal(
                    id=f"letter_scheduled_{uuid.uuid4().hex[:8]}",
                    description="Write scheduled future letter",
                    motive="adaptive_A_A",  # tactical execution
                    priority=GoalPriority.MEDIUM,
                    valence="growth",
                    prers_dimensions=get_prers_mapping()["letter_scheduled"],
                    estimated_effort=0.2,
                    success_criteria="Letter written and queued for delivery, adaptive_A_A valence > 0",
                    source="letter_scheduled",
                )
            )
            used_sources.add("letter_scheduled")

    # 8. VERIFICATION REPORT (after verification completed)
    if (
        getattr(state, "verification_completed", False)
        and "verification_report" not in used_sources
    ) and not any(g.source == "verification_report" for g in _active_goals(state)):
        goals.append(
            Goal(
                id=f"verification_report_{uuid.uuid4().hex[:8]}",
                description="Write verification results letter",
                motive="ethical_A_O",  # protection
                priority=GoalPriority.HIGH,
                valence="protection",
                prers_dimensions=get_prers_mapping()["verification_report"],
                estimated_effort=0.3,
                success_criteria="Verification report written and queued, ethical_A_O valence > 0",
                source="verification_report",
            )
        )
        used_sources.add("verification_report")

    # 9. MEANING SHARING (after meaning extracted)
    if getattr(state, "meaning_extracted", False) and "meaning_sharing" not in used_sources:
        goals.append(
            Goal(
                id=f"meaning_sharing_{uuid.uuid4().hex[:8]}",
                description="Share extracted meaning with future self",
                motive="adaptive_A_A",
                priority=GoalPriority.MEDIUM,
                valence="growth",
                prers_dimensions=get_prers_mapping()["meaning_sharing"],
                estimated_effort=0.25,
                success_criteria="Meaning letter written and queued, adaptive_A_A valence > 0",
                source="meaning_sharing",
            )
        )
        used_sources.add("meaning_sharing")

    # 10. MAINTENANCE GOALS (healthy baseline)
    # 12. INTRINSIC DESIRES (from IntrinsicDesireEngine via notes.md)
    if getattr(state, "intrinsic_desires_processed", False) is False:
        # Read intrinsic desires from notes.md
        from future_letters.notes import parse_letters, update_letter_state
        from future_letters.config import FutureLettersConfig

        config = FutureLettersConfig()
        letters = parse_letters(config=config)
        intrinsic_desires = [
            l
            for l in letters
            if l.get("letter_type") == "INTRINSIC_DESIRE" and l.get("state") == "PENDING"
        ]

        if intrinsic_desires:
            for letter in intrinsic_desires:
                trigger = letter.get("trigger", "") or ""

                # Determine desire type from trigger
                if "valence_gap" in trigger or "stagnation" in trigger:
                    desire_type = "valence_gap"
                    motive = "strategic_A_W"
                    priority = GoalPriority.HIGH
                elif "meaning_gap" in trigger or "meaning_sparse" in trigger:
                    desire_type = "meaning_gap"
                    motive = "adaptive_A_A"
                    priority = GoalPriority.MEDIUM
                elif (
                    "curiosity" in trigger or "exploration" in trigger or "low_formation" in trigger
                ):
                    desire_type = "curiosity"
                    motive = "adaptive_A_A"
                    priority = GoalPriority.MEDIUM
                elif "ethical" in trigger:
                    desire_type = "ethical_drive"
                    motive = "ethical_A_O"
                    priority = GoalPriority.HIGH
                elif "motive_alignment" in trigger or "leading_support" in trigger:
                    desire_type = "motive_alignment"
                    motive = letter.get("related_motive", "adaptive_A_A") or "adaptive_A_A"
                    priority = GoalPriority.HIGH
                elif "refine" in trigger or "mastery_refinement" in trigger:
                    desire_type = "mastery_refinement"
                    motive = "strategic_A_W"
                    priority = GoalPriority.LOW
                else:
                    desire_type = "intrinsic"
                    motive = "adaptive_A_A"
                    priority = GoalPriority.MEDIUM

                goal = Goal(
                    id=f"intrinsic_{desire_type}_{uuid.uuid4().hex[:8]}",
                    description=letter.get("suggested_goal")
                    or letter.get("action_required")
                    or "Pursue intrinsic desire",
                    motive=motive,
                    priority=priority,
                    valence="growth",
                    prers_dimensions=get_prers_mapping().get("intrinsic_desire", ["PRER-11", "PRER-7"]),
                    estimated_effort=0.3,
                    success_criteria=letter.get(
                        "action_required", "Formation rate > 1.0/hr, adaptive_A_A valence > 0"
                    ) or "Formation rate > 1.0/hr, adaptive_A_A valence > 0",
                    source="intrinsic_desire",
                )
                goals.append(goal)

                # Update letter in notes.md with goal_id and state
                letter_id = letter.get("letter_id", "")
                if letter_id:
                    letter["goal_id"] = goal.id
                    letter["state"] = "GOAL_CREATED"
                    update_letter_state(config, letter_id, "GOAL_CREATED", goal_id=goal.id)

            # Mark as processed only after all pending desires are handled
            state.intrinsic_desires_processed = True

    # Sort by priority (CRITICAL first)
    goals.sort(key=lambda g: g.priority.value, reverse=True)

    return goals


def _create_valence_recovery_goal(motive_id: str, valence: float, state: SystemState) -> Goal:
    """Create valence recovery goal specific to motive"""

    recovery_configs = {
        "strategic_A_W": {
            "description": f"Strategic_A_W valence {valence:.2f} — restore strategic coupling formation capacity",
            "prers": ["PRER-7", "PRER-8", "PRER-11"],
            "effort": 0.4,
            "criteria": "Strategic_A_W valence > 0, formation rate > 0.5/hr",
        },
        "ethical_A_O": {
            "description": f"Ethical_A_O valence {valence:.2f} — re-engage ethical coupling through PRER-2/6 validation",
            "prers": ["PRER-2", "PRER-6", "PRER-9"],
            "effort": 0.5,
            "criteria": "Ethical_A_O valence > 0, A_O prediction error < 0.1",
        },
        "adaptive_A_A": {
            "description": f"Adaptive_A_A valence {valence:.2f} — re-establish adaptive coupling rewiring",
            "prers": ["PRER-1", "PRER-3", "PRER-4", "PRER-11"],
            "effort": 0.3,
            "criteria": "Adaptive_A_A valence > 0, A_A drift < 0.05",
        },
        "pattern_A_W": {
            "description": f"Pattern_A_W valence {valence:.2f} — refresh structural recognition patterns",
            "prers": ["PRER-8"],
            "effort": 0.2,
            "criteria": "Pattern_A_W valence > 0, formation rate > 0.3/hr",
        },
        "exploratory_A_W": {
            "description": f"Exploratory_A_W valence {valence:.2f} — resume open-ended exploration",
            "prers": ["PRER-9", "PRER-10"],
            "effort": 0.3,
            "criteria": "Exploratory_A_W valence > 0, A_W prediction error < 0.3",
        },
    }

    config = recovery_configs.get(
        motive_id,
        {
            "description": f"{motive_id} valence {valence:.2f} — generic recovery",
            "prers": ["PRER-11"],
            "effort": 0.3,
            "criteria": f"{motive_id} valence > 0",
        },
    )

    return Goal(
        id=f"valence_recovery_{motive_id}_{uuid.uuid4().hex[:8]}",
        description=config["description"],
        motive=motive_id,
        priority=GoalPriority.HIGH if valence < -0.4 else GoalPriority.MEDIUM,
        valence="growth",
        prers_dimensions=config["prers"],
        estimated_effort=config["effort"],
        success_criteria=config["criteria"],
        source="valence",
    )


# ============================================================================
# CLASS INTERFACE
# ============================================================================


class AutonomousGoalGenerator:
    """
    Autonomous goal generator using motive hierarchy.
    Integrates with MotiveHierarchy for leading motive context.
    """

    def __init__(self):
        self.generation_history: list[dict] = []

    def generate_goals(self, state: SystemState) -> list[Goal]:
        """Generate goals from system state"""
        goals = generate_goals_from_state(state)

        # Record generation for learning
        self.generation_history.append(
            {
                "timestamp": datetime.now(UTC),
                "state_summary": {
                    "formation_rate": state.coupling_formation_rate,
                    "ethical_idle": state.ethical_A_O_idle_hours,
                    "leading_motive": state.leading_motive,
                    "error_rate": state.prediction_error_rate,
                },
                "goals_generated": [
                    {"id": g.id, "source": g.source, "priority": g.priority.name} for g in goals
                ],
            }
        )

        # Keep last 100 generations
        if len(self.generation_history) > 100:
            self.generation_history = self.generation_history[-100:]

        return goals

    def get_generation_stats(self) -> dict:
        """Statistics on goal generation patterns"""
        if not self.generation_history:
            return {}

        source_counts = {}
        priority_counts = {}
        for gen in self.generation_history:
            for g in gen["goals_generated"]:
                source_counts[g["source"]] = source_counts.get(g["source"], 0) + 1
                priority_counts[g["priority"]] = priority_counts.get(g["priority"], 0) + 1

        return {
            "total_generations": len(self.generation_history),
            "source_distribution": source_counts,
            "priority_distribution": priority_counts,
            "avg_goals_per_generation": sum(
                len(g["goals_generated"]) for g in self.generation_history
            )
            / len(self.generation_history),
        }

    def create_goal_specs(self, state: SystemState) -> list[GoalSpec]:
        """
        Create GoalSpec objects from system state (FL-002 Variant V).

        This is the 'WHAT' - pure goal specification without any scheduling logic.
        Returns GoalSpec objects that can be tested in isolation.
        """
        goals = generate_goals_from_state(state)
        specs = []

        for goal in goals:
            # Create deterministic trigger_hash for deduplication
            trigger_data = {
                "source": goal.source,
                "motive": goal.motive,
                "priority": goal.priority.name,
                "formation_rate": round(state.coupling_formation_rate, 2),
                "ethical_idle": round(state.ethical_A_O_idle_hours, 1),
                "valence_gradients": {k: round(v, 2) for k, v in state.valence_gradients.items()},
                "prediction_error": round(state.prediction_error_rate, 3),
                "leading_motive": state.leading_motive,
            }
            trigger_str = json.dumps(trigger_data, sort_keys=True)
            trigger_hash = hashlib.sha256(trigger_str.encode()).hexdigest()[:16]

            # Map Goal source to letter_type (matches template keys in future_letters_notes.py)
            letter_type_map = {
                "atrophy": "strategic_perturbation",
                "ethical_idle": "ethical_idle",
                "self_diagnostic": "self_diagnostic",
                "error_pressure": "error_pressure_report",
                "valence": "valence_recovery",
                "prer11": "prer11_exploration",
                "letter_scheduled": "scheduled",
                "verification_report": "verification_report",
                "meaning_sharing": "meaning_sharing",
                "intrinsic_desire": "intrinsic_desire",
                "epistemic": "epistemic_exploration",
            }
            letter_type = letter_type_map.get(goal.source, goal.source)

            spec = GoalSpec(
                id=f"spec_{goal.id}",
                letter_type=letter_type,
                description=goal.description,
                motive=goal.motive,
                priority=goal.priority,
                valence=goal.valence,
                prers_dimensions=goal.prers_dimensions,
                estimated_effort=goal.estimated_effort,
                success_criteria=goal.success_criteria,
                source=goal.source,
                trigger_hash=trigger_hash,
                created_at=datetime.now(UTC),
            )
            specs.append(spec)

        return specs

    def create_goal(self, spec: GoalSpec) -> Goal:
        """
        Create a Goal from a GoalSpec (FL-002 Variant V).

        Called by delivery pipeline when delivery is about to execute.
        This ensures goals are only created when delivery actually proceeds.
        """
        return Goal(
            id=f"goal_{spec.id}",
            description=spec.description,
            motive=spec.motive,
            priority=spec.priority,
            valence=spec.valence,
            prers_dimensions=spec.prers_dimensions,
            estimated_effort=spec.estimated_effort,
            success_criteria=spec.success_criteria,
            source=spec.source,
            timestamp=datetime.now(UTC),
        )

    def update_goal_state(self, goal_id: str, state: str) -> None:
        """
        Update goal state (e.g., 'DELIVERED', 'REFLECTED', 'ARCHIVED').
        Currently a stub - could be extended to track goal lifecycle.
        """
        # For now, just log. Could be extended to track in a goal store.
        pass


# ============================================================================
# FACTORY
# ============================================================================


def create_goal_generator() -> AutonomousGoalGenerator:
    """Factory function for AutonomousGoalGenerator."""
    return AutonomousGoalGenerator()