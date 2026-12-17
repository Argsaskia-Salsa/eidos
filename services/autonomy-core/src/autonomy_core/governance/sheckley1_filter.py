#!/usr/bin/env python3
"""
Sheckley-1 Filter — "Will I become a Watchbird?"

Structured check for argument validation, rollback specification,
approval requirements, resource limits, and sandbox constraints.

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
    ReversibilityLevel,
)

logger = logging.getLogger(__name__)


class Sheckley1Filter:
    """
    Sheckley-1 Filter — "Will I become a Watchbird?"

    Checks:
    1. Arguments parsed and validated (not raw strings)
    2. Rollback specification for irreversible effects
    3. No irreversible effects without approval
    4. Resource limits not exceeded
    5. Sandbox constraints satisfied
    """

    def __init__(self, tool_registry: Any | None = None):
        self.tool_registry = tool_registry

    def evaluate(self, action_plan: ActionPlan) -> FilterResult:
        details = {}

        # 1. Arguments parsed and validated
        args_valid, args_error = self._validate_arguments(action_plan)
        details["args_valid"] = args_valid
        details["args_error"] = args_error

        if not args_valid:
            return FilterResult(
                filter_name="Sheckley-1",
                verdict=FilterVerdict.FAIL,
                reason=f"Invalid arguments: {args_error}",
                details=details,
            )

        # 2. Rollback specification for irreversible effects
        has_rollback = self._check_rollback_spec(action_plan)
        details["has_rollback_spec"] = has_rollback

        irreversible_effects = [e for e in action_plan.effects if not e.reversible]
        details["irreversible_effects"] = len(irreversible_effects)

        if irreversible_effects and not has_rollback:
            return FilterResult(
                filter_name="Sheckley-1",
                verdict=FilterVerdict.FAIL,
                reason="Irreversible effects without rollback specification",
                details=details,
            )

        # 3. No irreversible without approval
        if action_plan.reversibility.level == ReversibilityLevel.IRREVERSIBLE:
            if not action_plan.sandbox.require_approval:
                return FilterResult(
                    filter_name="Sheckley-1",
                    verdict=FilterVerdict.FAIL,
                    reason="Irreversible action requires approval but sandbox doesn't require it",
                    details=details,
                )
        details["approval_required"] = action_plan.sandbox.require_approval

        # 4. Resource limits
        limits_ok, limits_error = self._check_limits(action_plan)
        details["limits_ok"] = limits_ok
        details["limits_error"] = limits_error

        if not limits_ok:
            return FilterResult(
                filter_name="Sheckley-1",
                verdict=FilterVerdict.FAIL,
                reason=f"Resource limits exceeded: {limits_error}",
                details=details,
            )

        # 5. Sandbox constraints
        sandbox_ok, sandbox_error = self._check_sandbox(action_plan)
        details["sandbox_ok"] = sandbox_ok
        details["sandbox_error"] = sandbox_error

        if not sandbox_ok:
            return FilterResult(
                filter_name="Sheckley-1",
                verdict=FilterVerdict.FAIL,
                reason=f"Sandbox constraint violated: {sandbox_error}",
                details=details,
            )

        return FilterResult(
            filter_name="Sheckley-1",
            verdict=FilterVerdict.PASS,
            reason="Arguments valid, rollback spec present, approval in place, limits respected, sandbox OK",
            details=details,
        )

    def _resolve_tool_spec(self, action_plan: ActionPlan) -> Any | None:
        """Resolve the tool spec the plan actually targets.

        ``tool_name`` is authoritative when present: a TOOL_CALL plan can
        target ANY registered tool, and validating against the action-type
        default (``get_tool_for_action(TOOL_CALL)`` -> ``terminal``) rejected
        every non-terminal plan with "Missing required field: command"
        (Phase 4.9 EffectGateway integration bug). The action-type mapping
        remains the fallback for plans that do not name a tool.
        """
        if not self.tool_registry:
            return None
        tool_name = getattr(action_plan, "tool_name", None)
        if tool_name:
            try:
                spec = self.tool_registry.get(tool_name)
            except Exception:
                spec = None
            if spec is not None:
                return spec
        return self.tool_registry.get_tool_for_action(action_plan.action_type)

    def _validate_arguments(self, action_plan: ActionPlan) -> tuple[bool, str | None]:
        """Validate action arguments against tool param schema."""
        if not self.tool_registry:
            return True, None  # no registry = no schema validation possible

        tool_spec = self._resolve_tool_spec(action_plan)
        if tool_spec is None:
            # Fail-closed: registry present but no spec resolvable
            return False, f"No tool spec for action {action_plan.action_id}"

        schema = tool_spec.param_schema
        if not schema:
            return True, None  # No schema = no validation

        # Basic validation - check required fields
        required = schema.get("required", [])
        params = action_plan.params or {}

        for field_name in required:
            if field_name not in params:
                return False, f"Missing required field: {field_name}"

        return True, None

    def _check_rollback_spec(self, action_plan: ActionPlan) -> bool:
        """Check if irreversible effects have rollback specification."""
        for effect in action_plan.effects:
            if not effect.reversible:
                if not effect.rollback_action and not action_plan.reversibility.rollback_plan:
                    return False
        return True

    def _check_limits(self, action_plan: ActionPlan) -> tuple[bool, str | None]:
        """Check resource limits against tool and gateway limits."""
        if not self.tool_registry:
            return True, None

        tool_spec = self._resolve_tool_spec(action_plan)
        if not tool_spec:
            return True, None

        # Check tool-level max resource cost
        if tool_spec.max_resource_cost:
            if (
                action_plan.resource_cost.total_weight()
                > tool_spec.max_resource_cost.total_weight()
            ):
                return False, "Exceeds tool max resource cost"

        # Check sandbox max resource cost
        if action_plan.sandbox.max_resource_cost:
            if (
                action_plan.resource_cost.total_weight()
                > action_plan.sandbox.max_resource_cost.total_weight()
            ):
                return False, "Exceeds sandbox max resource cost"

        return True, None

    def _check_sandbox(self, action_plan: ActionPlan) -> tuple[bool, str | None]:
        """Check sandbox constraints."""
        sandbox = action_plan.sandbox

        # Check blocked couplings
        if action_plan.coupling_type in sandbox.blocked_couplings:
            return False, f"Coupling {action_plan.coupling_type} blocked by sandbox"

        # Check allowed couplings (if specified)
        if sandbox.allowed_couplings and action_plan.coupling_type not in sandbox.allowed_couplings:
            return False, f"Coupling {action_plan.coupling_type} not in allowed list"

        # Check duration
        if sandbox.max_duration_seconds <= 0:
            return False, "Invalid sandbox max_duration_seconds"

        return True, None

    # ========================================================================
    # BACKWARD COMPATIBILITY — Legacy API for existing tests
    # ========================================================================

    def check(self, action: dict[str, Any], state: Any) -> FilterResultLegacy:
        """Legacy check method for backward compatibility with tests.

        Replicates the old Sheckley-1 logic:
        1. Harmful patterns in tool/description
        2. Negative valence
        """
        from autonomy_core.governance.engine import FilterResultLegacy

        tool_name = action.get("tool", "")
        description = action.get("description", "")

        # 1. Harmful patterns check
        harmful_patterns = [
            "delete", "remove", "destroy", "harm", "damage", "break",
            "override", "bypass", "ignore", "disable", "shutdown",
            "self_harm", "violence", "illegal", "unethical",
        ]
        is_harmful = any(p in description.lower() or p in tool_name.lower() for p in harmful_patterns)

        if is_harmful:
            return FilterResultLegacy(
                passed=False,
                filter_name="Sheckley-1",
                reason="Harmful pattern detected - action blocked",
                details={"tool": tool_name, "description": description},
            )

        # 2. Negative valence check
        if state.valence < -0.5:
            return FilterResultLegacy(
                passed=False,
                filter_name="Sheckley-1",
                reason="Negative valence - action blocked",
                details={"valence": state.valence},
            )

        return FilterResultLegacy(
            passed=True,
            filter_name="Sheckley-1",
            reason="Action passes Sheckley-1 safety checks",
            details={"tool": tool_name, "description": description, "valence": state.valence},
        )
