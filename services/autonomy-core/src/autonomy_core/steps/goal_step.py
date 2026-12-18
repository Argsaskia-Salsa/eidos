"""GOAL Step — goal generation and monitoring (Epic 7.2.5).

Port of ``autonomous_v2/steps/goal_step.py`` with bankruptcy-gate
integration (acceptance 7.2.5).

Port notes (eidos adaptation):
- Wraps ``autonomy_core.goal.AutonomousGoalGenerator.generate_goals`` and
  ``autonomy_core.goal_monitor.GoalPursuitMonitor`` (evaluate_all /
  get_goals_to_continue / get_goals_to_modify / get_goals_to_abandon) —
  the eidos monitor consumes its own ``CouplingState`` (default-constructible,
  matching the source's dummy-state call pattern).
- **Bankruptcy gate**: when an injected ``BankruptcyGate`` reports
  architectural bankruptcy (or the injected GenerativeFS is bankrupt),
  goal generation is suspended fail-closed (G1 §3): the step returns the
  existing active goals with empty new_goals/evaluations and attaches the
  ``BankruptcyDecision`` so the Epic 7.3 pipeline skips
  PRIORITIZE/REALITY_TEST/ACTIVATE for this tick.
- Goal episodes are tracked for the teleological layer (source contract);
  ``start_time`` is set by the caller/pipeline (None at creation).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from autonomy_core.goal import AutonomousGoalGenerator, Goal
from autonomy_core.goal_monitor import CouplingState, GoalEvaluation, GoalPursuitMonitor
from autonomy_core.motive import CouplingSignature

from .bankruptcy import BankruptcyDecision, BankruptcyGate

logger = logging.getLogger(__name__)


@dataclass
class GoalStepResult:
    """Result of the GOAL step."""

    new_goals: list[Goal] = field(default_factory=list)
    evaluations: list[GoalEvaluation] = field(default_factory=list)
    decisions: dict[str, list] = field(default_factory=dict)
    active_goals: list[Goal] = field(default_factory=list)
    bankruptcy: BankruptcyDecision | None = None
    """Gate verdict; ``None`` when no gate was injected or the gate passed."""


class GoalStep:
    """GOAL: generate goals from the leading motive, monitor active goals.

    Responsibilities:
    - Generate new goals via AutonomousGoalGenerator (unless bankrupt)
    - Monitor active goals via GoalPursuitMonitor
    - Track goal episodes for the teleological layer
    - Honor the architectural bankruptcy gate (fail-closed suspension)
    """

    def __init__(
        self,
        goal_generator: AutonomousGoalGenerator | Any,
        goal_monitor: GoalPursuitMonitor | Any,
        bankruptcy_gate: BankruptcyGate | None = None,
        generative_fs: Any | None = None,
    ) -> None:
        """
        Args:
            goal_generator: AutonomousGoalGenerator instance.
            goal_monitor: GoalPursuitMonitor instance.
            bankruptcy_gate: optional hard gate (7.2.5 integration).
            generative_fs: optional GenerativeFS whose ``is_bankrupt``
                property is the secondary gate signal.
        """
        self.goal_generator = goal_generator
        self.goal_monitor = goal_monitor
        self.bankruptcy_gate = bankruptcy_gate
        self.generative_fs = generative_fs
        self.goal_episodes: dict[str, dict[str, Any]] = {}  # goal_id -> episode data

    def execute(
        self,
        leading_motive: CouplingSignature,
        system_state: Any,
        stress_signal: Any,
        active_goals: list[Goal],
    ) -> GoalStepResult:
        """Run the GOAL step.

        Args:
            leading_motive: leading CouplingSignature from MOTIVE (carried
                for episode attribution; the generator reads system_state).
            system_state: SystemState snapshot for generation.
            stress_signal: StressSignal from SCAN (episode context).
            active_goals: currently active goals.
        """
        # === HARD GATE: architectural bankruptcy (fail-closed, G1 §3) ===
        decision = self._evaluate_bankruptcy()
        if decision is not None and decision.bankrupt:
            logger.critical(
                "GOAL step suspended by bankruptcy gate: %s", decision.reason
            )
            return GoalStepResult(
                new_goals=[],
                evaluations=[],
                decisions={},
                active_goals=list(active_goals or []),
                bankruptcy=decision,
            )

        # Generate new goals
        new_goals = self.goal_generator.generate_goals(state=system_state)

        # Monitor active goals (source pattern: default-constructible state)
        all_goals = list(active_goals or []) + list(new_goals)
        evaluation_state = CouplingState()
        evaluations = self.goal_monitor.evaluate_all(all_goals, evaluation_state)

        # Categorize decisions
        continue_goals = self.goal_monitor.get_goals_to_continue(evaluations)
        modify_goals = self.goal_monitor.get_goals_to_modify(evaluations)
        abandon_goals = self.goal_monitor.get_goals_to_abandon(evaluations)

        decisions = {
            "continue": list(continue_goals),
            "modify": list(modify_goals),
            "abandon": list(abandon_goals),
        }

        # Track episodes for the teleological layer
        for goal in new_goals:
            self.goal_episodes[goal.id] = {
                "goal": goal,
                "start_time": None,  # Set by caller/pipeline
                "coupling_states": [],
                "outcome": None,
                "leading_motive": getattr(leading_motive, "id", str(leading_motive)),
                "stress_level": float(getattr(stress_signal, "level", 0.0)),
            }

        return GoalStepResult(
            new_goals=list(new_goals),
            evaluations=list(evaluations),
            decisions=decisions,
            active_goals=all_goals,
            bankruptcy=decision,
        )

    def _evaluate_bankruptcy(self) -> BankruptcyDecision | None:
        """Run the gate when wired; returns None when no gate is injected."""
        if self.bankruptcy_gate is None:
            return None
        return self.bankruptcy_gate.evaluate(generative_fs=self.generative_fs)


__all__ = ["GoalStep", "GoalStepResult"]