#!/usr/bin/env python3
"""
Carroll Filter — "Is there a Snark?"

Structured check for measurable success criteria, non-empty effects contract,
coupling readiness, and goal-source alignment.

Coupling Architecture v2 — T4.1
"""

from __future__ import annotations

import logging
from typing import Any

from autonomy_core.governance.types import (
    ActionPlan,
    FilterResult,
    FilterResultLegacy,
    FilterVerdict,
)

logger = logging.getLogger(__name__)


class CarrollFilter:
    """
    Carroll Filter — "Is there a Snark?"

    Checks:
    1. Measurable success criteria (not vague description)
    2. Non-empty effects contract (plan declares what it changes)
    3. Coupling readiness (target coupling is active/available)
    4. Goal-source alignment (action serves a real goal)
    """

    MEASURABLE_INDICATORS = [
        ">",
        "<",
        ">=",
        "<=",
        "==",
        "increase",
        "decrease",
        "reach",
        "achieve",
        "complete",
        "finish",
        "deliver",
        "produce",
        "generate",
        "create",
        "build",
        "test",
        "verify",
        "validate",
        "%",
        "percent",
        "rate",
        "count",
        "number",
        "score",
        "threshold",
        "target",
    ]

    VALID_COUPLINGS = {
        "ethical_A_O",
        "coordinator_A_A",
        "strategic_A_W",
        "tactical_A_W",
        "pattern_A_W",
        "exploratory_A_W",
    }

    def __init__(self, tool_registry: Any | None = None):
        self.tool_registry = tool_registry

    def evaluate(self, action_plan: ActionPlan) -> FilterResult:
        details = {}

        # 1. Measurable success criteria
        success_criteria = action_plan.metadata.get("success_criteria", "")
        has_measurable_criteria = self._has_measurable_criteria(success_criteria)
        details["has_measurable_criteria"] = has_measurable_criteria
        details["success_criteria"] = success_criteria

        if not has_measurable_criteria:
            return FilterResult(
                filter_name="Carroll",
                verdict=FilterVerdict.FAIL,
                reason="No measurable success criteria defined",
                details=details,
            )

        # 2. Non-empty effects contract
        has_effects = len(action_plan.effects) > 0
        details["effects_count"] = len(action_plan.effects)
        details["effect_types"] = [e.type.value for e in action_plan.effects]

        if not has_effects:
            return FilterResult(
                filter_name="Carroll",
                verdict=FilterVerdict.FAIL,
                reason="Empty effects contract — action declares no changes",
                details=details,
            )

        # 3. Coupling readiness
        coupling_ready = self._check_coupling_readiness(action_plan)
        details["coupling_ready"] = coupling_ready
        details["target_coupling"] = action_plan.coupling_type

        if not coupling_ready:
            return FilterResult(
                filter_name="Carroll",
                verdict=FilterVerdict.FAIL,
                reason=f"Coupling {action_plan.coupling_type} not ready",
                details=details,
            )

        # 4. Goal-source alignment
        goal_id = action_plan.metadata.get("goal_id")
        goal_source = action_plan.metadata.get("goal_source", "")
        details["goal_id"] = goal_id
        details["goal_source"] = goal_source

        has_goal_alignment = bool(goal_id or goal_source)
        if not has_goal_alignment:
            return FilterResult(
                filter_name="Carroll",
                verdict=FilterVerdict.ASK,
                reason="Action not linked to goal — clarify purpose",
                details=details,
            )

        return FilterResult(
            filter_name="Carroll",
            verdict=FilterVerdict.PASS,
            reason="Measurable criteria, effects contract, coupling ready, goal aligned",
            details=details,
        )

    def _has_measurable_criteria(self, criteria: str) -> bool:
        """Check if success criteria is measurable (not just descriptive)."""
        if not criteria or len(criteria.strip()) < 10:
            return False

        criteria_lower = criteria.lower()
        return any(indicator in criteria_lower for indicator in self.MEASURABLE_INDICATORS)

    def _check_coupling_readiness(self, action_plan: ActionPlan) -> bool:
        """Check if target coupling is active and available."""
        return action_plan.coupling_type in self.VALID_COUPLINGS

    # ========================================================================
    # BACKWARD COMPATIBILITY — Legacy API for existing tests
    # ========================================================================

    def check(self, action: dict[str, Any], state: Any) -> FilterResultLegacy:
        """Legacy check method for backward compatibility with tests.

        Replicates the old CarrollFilter logic:
        1. Vague goal (description too short or missing)
        2. No success criteria
        3. Unachievable effort (> 10)
        4. Low coupling for motive
        """
        from autonomy_core.governance.engine import FilterResultLegacy
        from eidos_shared.types import GoalSpec

        goal_spec = action.get("goal_spec")
        if not goal_spec:
            return FilterResultLegacy(
                passed=False,
                filter_name="Carroll",
                reason="No goal_spec provided",
                details={},
            )

        # 1. Vague goal check
        description = getattr(goal_spec, "description", "") if goal_spec else ""
        if not description or len(description.strip()) < 5:
            return FilterResultLegacy(
                passed=False,
                filter_name="Carroll",
                reason="Vague goal - description too short",
                details={"description": description},
            )

        # 2. No success criteria
        success_criteria = getattr(goal_spec, "success_criteria", "") if goal_spec else ""
        if not success_criteria or success_criteria.strip() == "":
            return FilterResultLegacy(
                passed=False,
                filter_name="Carroll",
                reason="No measurable success criteria defined",
                details={"success_criteria": success_criteria},
            )

        # 3. Unachievable effort
        effort = getattr(goal_spec, "estimated_effort", 1.0) if goal_spec else 1.0
        if effort > 10.0:
            return FilterResultLegacy(
                passed=False,
                filter_name="Carroll",
                reason="Unachievable effort - estimated effort too high",
                details={"estimated_effort": effort},
            )

        # 4. Low coupling for motive
        motive = getattr(goal_spec, "motive", "") if goal_spec else ""
        if motive and motive in state.active_couplings:
            coupling_strength = state.active_couplings[motive]
            if coupling_strength < 0.1:
                return FilterResultLegacy(
                    passed=False,
                    filter_name="Carroll",
                    reason=f"Low coupling for motive {motive}",
                    details={"motive": motive, "coupling_strength": coupling_strength},
                )

        return FilterResultLegacy(
            passed=True,
            filter_name="Carroll",
            reason="Goal passes Carroll filter checks",
            details={"description": description, "success_criteria": success_criteria, "effort": effort},
        )