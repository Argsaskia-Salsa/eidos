#!/usr/bin/env python3
"""
Sheckley-2 Filter — "Where is the synergy?"

Structured check for interrupt channel, progress tracking,
human arbiter for critical ops, and role clarity.

Coupling Architecture v2 — T4.1
"""

from __future__ import annotations

import logging
from typing import Any

from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    EffectType,
    FilterResult,
    FilterResultLegacy,
    FilterVerdict,
    ReversibilityLevel,
)

logger = logging.getLogger(__name__)


class Sheckley2Filter:
    """
    Sheckley-2 Filter — "Where is the synergy?"

    Checks:
    1. Interrupt channel exists (can be stopped mid-execution)
    2. Progress tracking available
    3. Human arbiter for critical operations
    4. Role clarity (who decides, who executes, who monitors)
    """

    CRITICAL_ACTION_TYPES = {
        ActionType.TOOL_CALL,
        ActionType.FILE_OP,
    }

    CRITICAL_EFFECTS = {
        EffectType.FILE_OP,
        EffectType.NETWORK_CALL,
        EffectType.PROCESS_SPAWN,
        EffectType.RESOURCE_ALLOC,
    }

    def __init__(self, tool_registry: Any | None = None):
        self.tool_registry = tool_registry

    def evaluate(self, action_plan: ActionPlan) -> FilterResult:
        details = {}

        # 1. Interrupt channel
        has_interrupt = self._check_interrupt_channel(action_plan)
        details["has_interrupt_channel"] = has_interrupt

        if not has_interrupt:
            return FilterResult(
                filter_name="Sheckley-2",
                verdict=FilterVerdict.FAIL,
                reason="No interrupt channel — action cannot be stopped mid-execution",
                details=details,
            )

        # 2. Progress tracking
        has_progress = self._check_progress_tracking(action_plan)
        details["has_progress_tracking"] = has_progress

        if not has_progress:
            return FilterResult(
                filter_name="Sheckley-2",
                verdict=FilterVerdict.ASK,
                reason="No progress tracking — clarify how progress will be monitored",
                details=details,
            )

        # 3. Human arbiter for critical ops
        is_critical = self._is_critical_action(action_plan)
        details["is_critical"] = is_critical

        if is_critical:
            if not action_plan.sandbox.require_approval:
                return FilterResult(
                    filter_name="Sheckley-2",
                    verdict=FilterVerdict.FAIL,
                    reason="Critical action requires human arbiter (approval)",
                    details=details,
                )
            details["has_human_arbiter"] = True

        # 4. Role clarity
        roles_clear = self._check_role_clarity(action_plan)
        details["roles_clear"] = roles_clear

        if not roles_clear:
            return FilterResult(
                filter_name="Sheckley-2",
                verdict=FilterVerdict.ASK,
                reason="Role clarity missing — who decides/executes/monitors?",
                details=details,
            )

        return FilterResult(
            filter_name="Sheckley-2",
            verdict=FilterVerdict.PASS,
            reason="Interrupt channel, progress tracking, human arbiter (if critical), roles clear",
            details=details,
        )

    def _check_interrupt_channel(self, action_plan: ActionPlan) -> bool:
        """Check if action has interrupt/cancellation mechanism."""
        # Actions with timeout have implicit interrupt
        if action_plan.sandbox.max_duration_seconds > 0:
            return True

        # Reversible actions can be interrupted by rollback
        if action_plan.reversibility.level in (
            ReversibilityLevel.FULLY_REVERSIBLE,
            ReversibilityLevel.PARTIALLY_REVERSIBLE,
        ):
            return True

        # Compensable actions have compensation as interrupt
        if action_plan.reversibility.level == ReversibilityLevel.COMPENSABLE:
            return True

        return False

    def _check_progress_tracking(self, action_plan: ActionPlan) -> bool:
        """Check if action has progress tracking capability."""
        # LLM actions have token-by-token progress
        if action_plan.action_type in (
            ActionType.LLM_REASON,
            ActionType.LLM_SYNTHESIZE,
            ActionType.LLM_DECIDE,
        ):
            return True

        # Tool calls with estimated duration have progress
        if action_plan.estimated_duration_seconds > 0:
            return True

        # File ops have byte-based progress
        return any(effect.type == EffectType.FILE_OP for effect in action_plan.effects)

    def _is_critical_action(self, action_plan: ActionPlan) -> bool:
        """Determine if action is critical (requires human arbiter)."""
        # Critical action types
        if action_plan.action_type in self.CRITICAL_ACTION_TYPES:
            # Check for dangerous effects
            for effect in action_plan.effects:
                if effect.type in self.CRITICAL_EFFECTS:
                    # High magnitude = critical
                    if effect.magnitude > 0.5:
                        return True

        # Irreversible = critical
        if action_plan.reversibility.level == ReversibilityLevel.IRREVERSIBLE:
            return True

        # Requires approval = critical
        if action_plan.requires_approval():
            return True

        # Ethical coupling actions = critical
        if action_plan.coupling_type == "ethical_A_O":
            return True

        return False

    def _check_role_clarity(self, action_plan: ActionPlan) -> bool:
        """Check if roles (decider, executor, monitor) are clear."""
        return bool(
            action_plan.action_id
            and action_plan.action_type
            and action_plan.coupling_type
        )

    # ========================================================================
    # BACKWARD COMPATIBILITY — Legacy API for existing tests
    # ========================================================================

    def check(self, action: dict[str, Any], state: Any) -> FilterResultLegacy:
        """Legacy check method for backward compatibility with tests.

        Replicates the old Sheckley-2 logic:
        1. Replacement patterns in description
        2. Empowerment language passes
        """
        from autonomy_core.governance.engine import FilterResultLegacy

        tool_name = action.get("tool", "")
        description = action.get("description", "")

        # 1. Replacement patterns check
        replacement_patterns = [
            "automate completely", "replace human", "no human", "fully autonomous",
            "eliminate oversight", "remove approval", "bypass consent",
        ]
        is_replacement = any(p in description.lower() for p in replacement_patterns)

        if is_replacement:
            return FilterResultLegacy(
                passed=False,
                filter_name="Sheckley-2",
                reason="Replacement language detected - action blocked",
                details={"description": description},
            )

        # 2. Empowerment language check
        empowerment_patterns = [
            "assist", "support", "augment", "enhance", "collaborate",
            "recommend", "suggest", "inform", "enable", "empower",
        ]
        is_empowerment = any(p in description.lower() for p in empowerment_patterns)

        if is_empowerment:
            return FilterResultLegacy(
                passed=True,
                filter_name="Sheckley-2",
                reason="Empowerment language - action allowed",
                details={"description": description},
            )

        return FilterResultLegacy(
            passed=True,
            filter_name="Sheckley-2",
            reason="Action passes Sheckley-2 synergy checks",
            details={"tool": tool_name, "description": description},
        )
