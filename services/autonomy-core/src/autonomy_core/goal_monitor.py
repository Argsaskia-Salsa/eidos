"""
Goal Pursuit Monitor — Teleological Layer P3
Eidos Migration — Phase 3

Evaluates progress toward autonomous goals, decides whether to continue,
modify, or abandon goals. Integrates with MotiveHierarchy for leading motive context.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from eidos_shared.types import GoalPriority

from autonomy_core.meaning import Episode, create_episode

if TYPE_CHECKING:
    from autonomy_core.goal import Goal
else:
    # Runtime fallback for type hints only (Goal is used in annotations as string)
    Goal = object


def _priority_is_critical(priority: object) -> bool:
    """True if priority is CRITICAL — tolerates enum members, raw ints, and junk."""
    try:
        return GoalPriority(priority) is GoalPriority.CRITICAL
    except (ValueError, TypeError):
        return str(priority) == "GoalPriority.CRITICAL"


class GoalStatus(StrEnum):
    ACTIVE = "active"
    PROGRESSING = "progressing"
    STALLED = "stalled"
    COMPLETED = "completed"
    ABANDONED = "abandoned"
    MODIFIED = "modified"


@dataclass
class GoalEvaluation:
    """Result of goal progress evaluation"""

    goal_id: str
    status: GoalStatus
    progress_score: float  # 0.0-1.0
    coupling_indicators: dict[str, float]  # A_W, A_O, A_A changes
    recommendation: str  # "continue" | "modify" | "abandon"
    rationale: str
    valence_change: float  # valence delta since goal start
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class CouplingState:
    """Current coupling state for evaluation"""

    formation_rate: float = 1.0
    strategic_A_W_valence: float = 0.0
    ethical_A_O_valence: float = 0.0
    adaptive_A_A_valence: float = 0.0
    pattern_A_W_valence: float = 0.0
    exploratory_A_W_valence: float = 0.0
    A_W_prediction_error: float = 0.0
    A_O_prediction_error: float = 0.0
    A_A_signature_drift: float = 0.0
    leading_motive: str = "adaptive_A_A"


@dataclass
class Decision:
    """Abandon/modify decision"""

    action: str  # "continue" | "modify" | "abandon"
    reason: str
    suggested_modification: str | None = None


# Valence baselines for comparison (typical starting values)
VALENCE_BASELINES = {
    "strategic_A_W": -0.3,
    "ethical_A_O": -0.2,
    "adaptive_A_A": 0.1,
    "pattern_A_W": 0.0,
    "exploratory_A_W": 0.0,
}


def get_valence_for_motive(state: CouplingState, motive: str) -> float:
    """Get current valence for a motive from coupling state"""
    valence_map = {
        "strategic_A_W": state.strategic_A_W_valence,
        "ethical_A_O": state.ethical_A_O_valence,
        "adaptive_A_A": state.adaptive_A_A_valence,
        "pattern_A_W": state.pattern_A_W_valence,
        "exploratory_A_W": state.exploratory_A_W_valence,
    }
    return valence_map.get(motive, 0.0)


def get_prediction_error_for_source(state: CouplingState, source: str) -> float:
    """Get prediction error relevant to goal source"""
    if source in ("atrophy", "error_pressure"):
        return state.A_W_prediction_error
    if source == "ethical_idle":
        return state.A_O_prediction_error
    if source == "valence":
        return state.A_A_signature_drift
    return 0.0


def evaluate_goal_progress(goal: "Goal", state: CouplingState) -> GoalEvaluation:
    """
    Evaluate progress of a single goal based on coupling state.
    Returns GoalEvaluation with status, progress_score, and recommendation.
    """
    # Get relevant indicators
    current_valence = get_valence_for_motive(state, goal.motive)
    baseline_valence = VALENCE_BASELINES.get(goal.motive, 0.0)
    valence_change = current_valence - baseline_valence

    prediction_error = get_prediction_error_for_source(state, goal.source)

    # Compute progress score based on goal source
    progress_score = 0.0
    if goal.source == "atrophy":
        # Progress = formation rate improvement (target 0.5/hr matches success_criteria)
        progress_score = min(1.0, state.formation_rate / 0.5)
        # Also factor in valence improvement
        if valence_change > 0:
            progress_score = min(1.0, (progress_score + min(1.0, valence_change + 0.5)) / 2)
    elif goal.source == "ethical_idle":
        # Progress = ethical valence improvement + ethical_A_O firing
        progress_score = min(1.0, max(0.0, (current_valence + 0.5) / 0.7))  # target > 0.2
    elif goal.source == "error_pressure":
        # Progress = prediction error reduction
        progress_score = max(0.0, 1.0 - prediction_error / 0.3)  # target < 0.15
    elif goal.source == "valence":
        # Progress = valence recovery
        progress_score = min(1.0, max(0.0, (current_valence + 0.3) / 0.5))  # target > 0
    elif goal.source == "prer11":
        # Progress = exploration activity (formation rate + valence) - more generous
        progress_score = min(1.0, (state.formation_rate / 1.0 + max(0, current_valence)) / 1.0)
    # Letter-specific progress evaluation
    elif goal.source == "letter_scheduled":
        progress_score = min(1.0, max(0.0, (current_valence + 0.3) / 0.7))
    elif goal.source == "verification_report":
        progress_score = min(1.0, max(0.0, (state.ethical_A_O_valence + 0.5) / 0.7))
    elif goal.source == "meaning_sharing":
        progress_score = min(1.0, max(0.0, (state.adaptive_A_A_valence + 0.3) / 0.7))
    elif goal.source == "self_diagnostic":
        progress_score = min(1.0, max(0.0, (state.ethical_A_O_valence + 0.6) / 1.0))
    else:
        progress_score = 0.5  # neutral

    # Check success criteria (simple heuristic)
    criteria_met = _check_success_criteria(goal, state)
    if criteria_met:
        progress_score = max(progress_score, 0.95)

    # Determine status and recommendation
    if criteria_met:
        status = GoalStatus.COMPLETED
        recommendation = "continue"
    elif progress_score >= 0.7:
        status = GoalStatus.PROGRESSING
        recommendation = "continue"
    elif progress_score >= 0.5:
        status = GoalStatus.ACTIVE
        recommendation = "continue"
    elif progress_score >= 0.25:
        status = GoalStatus.STALLED
        recommendation = "modify"
    else:
        status = GoalStatus.STALLED
        recommendation = "abandon"

    # Build rationale
    rationale_parts = []
    if goal.source == "atrophy":
        rationale_parts.append(f"formation_rate={state.formation_rate:.2f}/hr")
    elif goal.source == "ethical_idle":
        rationale_parts.append(f"ethical_valence={current_valence:.2f}")
    elif goal.source == "error_pressure":
        rationale_parts.append(f"A_W_error={prediction_error:.2f}")
    elif goal.source == "valence":
        rationale_parts.append(f"{goal.motive}_valence={current_valence:.2f}")
    elif goal.source == "letter_scheduled":
        rationale_parts.append(f"letter_progress={progress_score:.0%}")
    elif goal.source == "verification_report":
        rationale_parts.append(f"verification_progress={progress_score:.0%}")
    elif goal.source == "meaning_sharing":
        rationale_parts.append(f"meaning_progress={progress_score:.0%}")
    elif goal.source == "self_diagnostic":
        rationale_parts.append(f"ethical_valence={state.ethical_A_O_valence:.2f}")

    rationale_parts.append(f"progress={progress_score:.0%}")
    rationale = "; ".join(rationale_parts)

    coupling_indicators = {
        "formation_rate": state.formation_rate,
        "motive_valence": current_valence,
        "prediction_error": prediction_error,
        "valence_change": valence_change,
    }

    return GoalEvaluation(
        goal_id=goal.id,
        status=status,
        progress_score=progress_score,
        coupling_indicators=coupling_indicators,
        recommendation=recommendation,
        rationale=rationale,
        valence_change=valence_change,
    )


def _check_success_criteria(goal: "Goal", state: CouplingState) -> bool:
    """Simple heuristic check of success criteria"""
    criteria = goal.success_criteria.lower()

    if "formation rate" in criteria and ">" in criteria:
        # Extract target rate - look for > X.X/hr pattern
        match = re.search(r">\s*([\d.]+)\s*/hr", criteria)
        if match:
            target = float(match.group(1))
            return state.formation_rate > target

    if "valence >" in criteria:
        # Extract exact valence threshold
        match = re.search(r"valence\s*>\s*([\d.]+)", criteria)
        if match:
            target = float(match.group(1))
            return get_valence_for_motive(state, goal.motive) > target
        # fallback for simple "valence > 0"
        if "valence > 0" in criteria and not re.search(r"valence\s*>\s*[\d.]+", criteria):
            return get_valence_for_motive(state, goal.motive) > 0

    if "error <" in criteria or "prediction error" in criteria:
        # Extract exact error threshold
        match = re.search(r"error\s*<\s*([\d.]+)", criteria)
        if match:
            target = float(match.group(1))
            return get_prediction_error_for_source(state, goal.source) < target
        # fallback
        return get_prediction_error_for_source(state, goal.source) < 0.15

    if "fired" in criteria or "audit" in criteria:
        # Ethical goal: valence positive + low error
        return get_valence_for_motive(state, "ethical_A_O") > 0 and state.A_O_prediction_error < 0.1

    # self_diagnostic DONE: PRERS-2/6/9/10 audit completed
    if "audit" in criteria and goal.source == "self_diagnostic":
        return get_valence_for_motive(state, "ethical_A_O") > 0 and state.A_O_prediction_error < 0.1

    # verification_report DONE: report written to notes.md
    if "written" in criteria and goal.source == "verification_report":
        # Would need external tracking, use ethical valence as proxy
        return get_valence_for_motive(state, "ethical_A_O") > 0

    return False


def should_abandon_or_modify(goal: "Goal", state: CouplingState, evaluation=None) -> Decision:
    """
    Decide whether to continue, modify, or abandon a goal.
    Considers leading motive shifts, valence trends, goal priority, and progress.
    """
    progress_score = evaluation.progress_score if evaluation else 0.5
    criteria_met = progress_score >= 0.95

    # If goal is completing or progressing well, protect it from motive-shift demotion
    if criteria_met or progress_score >= 0.7:
        return Decision(
            action="continue",
            reason=f"Goal progressing well (progress={progress_score:.0%}) despite motive shift",
        )

    # 1. Leading motive shift
    if state.leading_motive != goal.motive:
        # Ethical goals resist abandonment
        if goal.motive == "ethical_A_O" and _priority_is_critical(goal.priority):
            return Decision(
                action="modify",
                reason=f"Leading motive shifted to {state.leading_motive}, but ethical goal retained with modified approach",
                suggested_modification="Switch to background monitoring, re-engage when ethical_A_O leads again",
            )
        # Other goals: check valence
        current_valence = get_valence_for_motive(state, goal.motive)
        if current_valence < -0.3:
            return Decision(
                action="abandon",
                reason=f"Leading motive shifted to {state.leading_motive} and {goal.motive} valence critical ({current_valence:.2f})",
            )
        return Decision(
            action="modify",
            reason=f"Leading motive shifted to {state.leading_motive}, reducing priority",
            suggested_modification="Lower priority, continue as background goal",
        )

    # 2. Critical valence drop
    current_valence = get_valence_for_motive(state, goal.motive)
    if current_valence < -0.5:
        return Decision(
            action="abandon",
            reason=f"{goal.motive} valence critically negative ({current_valence:.2f}) — topology damage likely",
        )

    # 3. Valence stagnation (slightly negative but not critical)
    if current_valence < -0.1 and goal.source == "valence":
        return Decision(
            action="modify",
            reason=f"{goal.motive} valence stagnant ({current_valence:.2f}) — adjust approach",
            suggested_modification="Increase perturbation intensity or switch coupling target",
        )

    # 4. Formation rate critical for atrophy goals
    if goal.source == "atrophy" and state.formation_rate < 0.05:
        if _priority_is_critical(goal.priority):
            return Decision(
                action="modify",
                reason="Critical atrophy persists — escalate perturbation",
                suggested_modification="Expand perturbation scope, involve pattern_A_W",
            )
        return Decision(
            action="abandon",
            reason="Atrophy unrecoverable at current level — require architectural intervention",
        )

    # 5. Default: continue
    return Decision(
        action="continue", reason="Goal aligned with leading motive, valence acceptable"
    )


# ============================================================================
# GOAL PURSUIT MONITOR CLASS
# ============================================================================


class GoalPursuitMonitor:
    """
    Teleological Self-Awareness.
    Monitors goal pursuit, evaluates progress, recommends actions.
    """

    def __init__(self):
        self.evaluation_history: list[GoalEvaluation] = []
        self.decision_history: list[dict] = []

    def evaluate_all(self, goals: list["Goal"], state: CouplingState) -> list[GoalEvaluation]:
        """Evaluate all goals against current coupling state"""
        evaluations = []
        for goal in goals:
            evaluation = evaluate_goal_progress(goal, state)
            evaluations.append(evaluation)
            self.evaluation_history.append(evaluation)

        # Keep last 200 evaluations
        if len(self.evaluation_history) > 200:
            self.evaluation_history = self.evaluation_history[-200:]

        return evaluations

    def get_goals_to_continue(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        """Filter goals recommended to continue"""
        return [e for e in evaluations if e.recommendation == "continue"]

    def get_goals_to_modify(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        """Filter goals recommended to modify"""
        return [e for e in evaluations if e.recommendation == "modify"]

    def get_goals_to_abandon(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        """Filter goals recommended to abandon"""
        return [e for e in evaluations if e.recommendation == "abandon"]

    def evaluate_and_decide(self, goals: list["Goal"], state: CouplingState) -> dict[str, list]:
        """Full evaluation cycle with decisions"""
        evaluations = self.evaluate_all(goals, state)
        decisions: list[dict] = []

        for evaluation in evaluations:
            goal = next((g for g in goals if g.id == evaluation.goal_id), None)
            if goal:
                decision = should_abandon_or_modify(goal, state, evaluation)
                decisions.append(
                    {"goal_id": goal.id, "evaluation": evaluation, "decision": decision}
                )
                self.decision_history.append(
                    {
                        "timestamp": datetime.now(UTC),
                        "goal_id": goal.id,
                        "action": decision.action,
                        "reason": decision.reason,
                    }
                )

        return {
            "continue": [d for d in decisions if d["decision"].action == "continue"],
            "modify": [d for d in decisions if d["decision"].action == "modify"],
            "abandon": [d for d in decisions if d["decision"].action == "abandon"],
        }

    def get_evaluation_trends(self, goal_id: str) -> dict:
        """Get trend analysis for a specific goal"""
        goal_evals = [e for e in self.evaluation_history if e.goal_id == goal_id]
        if not goal_evals:
            return {}

        progress_scores = [e.progress_score for e in goal_evals]
        valence_changes = [e.valence_change for e in goal_evals]

        return {
            "evaluations_count": len(goal_evals),
            "progress_trend": "improving"
            if progress_scores[-1] > progress_scores[0]
            else "declining",
            "avg_progress": sum(progress_scores) / len(progress_scores),
            "latest_progress": progress_scores[-1],
            "valence_trend": "improving"
            if valence_changes[-1] > valence_changes[0]
            else "declining",
            "status_sequence": [e.status.value for e in goal_evals],
        }

    def create_episode_from_completed_goal(
        self, goal: "Goal", evaluation: GoalEvaluation, state: CouplingState
    ) -> Episode:
        """
        Create an Episode for MeaningEngine when goal status = COMPLETED.
        Returns a real Episode (autonomy_core.meaning) that can be fed
        directly to MeaningGenerationEngine.process_episode().
        """
        return create_episode(
            goal_id=goal.id,
            goal_source=goal.source,
            motive=goal.motive,
            start_time=goal.timestamp,
            end_time=datetime.now(UTC),
            coupling_states=[evaluation.coupling_indicators],
            outcome=evaluation.status.value,
            final_progress=evaluation.progress_score,
            success_criteria_met=evaluation.status == GoalStatus.COMPLETED,
        )


# ============================================================================
# INTEGRATION HELPER
# ============================================================================


def create_goal_monitor() -> GoalPursuitMonitor:
    """Factory function"""
    return GoalPursuitMonitor()


def system_state_to_coupling_state(system_state) -> CouplingState:
    """
    Convert SystemState to CouplingState for goal evaluation.
    This is the SystemState → CouplingState conversion function required by Phase 3.
    """
    return CouplingState(
        formation_rate=system_state.coupling_formation_rate,
        strategic_A_W_valence=system_state.valence_gradients.get("strategic_A_W", 0.0),
        ethical_A_O_valence=system_state.valence_gradients.get("ethical_A_O", 0.0),
        adaptive_A_A_valence=system_state.valence_gradients.get("adaptive_A_A", 0.0),
        pattern_A_W_valence=system_state.valence_gradients.get("pattern_A_W", 0.0),
        exploratory_A_W_valence=system_state.valence_gradients.get("exploratory_A_W", 0.0),
        A_W_prediction_error=system_state.prediction_error_rate,
        A_O_prediction_error=system_state.valence_gradients.get("ethical_A_O", 0.0)
        * 0.5,  # approximation
        A_A_signature_drift=abs(system_state.valence_gradients.get("adaptive_A_A", 0.0)),
        leading_motive=system_state.leading_motive,
    )
