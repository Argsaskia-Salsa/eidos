#!/usr/bin/env python3
"""
Contract Validator — Fail-closed contract enforcement.

Replaces WARNING-based validation with FAIL-closed:
- Unregistered/missing check = FAIL (not WARNING)
- requires_human_confirmation = FAIL (not WARNING)
- ContractViolationError for explicit failures

Coupling Architecture v2 — T4.3
"""

from __future__ import annotations

import logging
from typing import Any

from autonomy_core.governance.types import (
    ActionPlan,
    CheckResult,
    CheckStatus,
    ContractValidationResult,
    ContractViolationError,
    EffectType,
    ReversibilityLevel,
)
from autonomy_core.governance.voice_contract import (
    VoiceContract,
    evaluate_ethical_floor,
)

logger = logging.getLogger(__name__)


# ============================================================================
# BUILT-IN CHECK FUNCTIONS
# ============================================================================


def check_effects_contract(action_plan: ActionPlan) -> CheckResult:
    """Check: Action has non-empty effects contract."""
    if not action_plan.effects:
        return CheckResult(
            check_name="effects_contract",
            status=CheckStatus.FAIL,
            message="Action has no declared effects",
        )

    for i, effect in enumerate(action_plan.effects):
        if not effect.type:
            return CheckResult(
                check_name="effects_contract",
                status=CheckStatus.FAIL,
                message=f"Effect {i} missing type",
            )

    return CheckResult(
        check_name="effects_contract",
        status=CheckStatus.PASS,
        message=f"Effects contract valid ({len(action_plan.effects)} effects)",
        details={"effect_count": len(action_plan.effects)},
    )


def check_success_criteria(action_plan: ActionPlan) -> CheckResult:
    """Check: Action has measurable success criteria."""
    criteria = action_plan.metadata.get("success_criteria", "")
    if not criteria or len(criteria.strip()) < 10:
        return CheckResult(
            check_name="success_criteria",
            status=CheckStatus.FAIL,
            message="Missing or insufficient success criteria",
        )

    measurable = [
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
        "score",
        "threshold",
        "target",
    ]
    if not any(m in criteria.lower() for m in measurable):
        return CheckResult(
            check_name="success_criteria",
            status=CheckStatus.FAIL,
            message="Success criteria not measurable",
        )

    return CheckResult(
        check_name="success_criteria",
        status=CheckStatus.PASS,
        message="Success criteria measurable",
        details={"criteria": criteria[:200]},
    )


def check_rollback_spec(action_plan: ActionPlan) -> CheckResult:
    """Check: Irreversible effects have rollback specification."""
    irreversible = [e for e in action_plan.effects if not e.reversible]

    if not irreversible:
        return CheckResult(
            check_name="rollback_spec", status=CheckStatus.PASS, message="No irreversible effects"
        )

    missing_rollback = []
    for effect in irreversible:
        if not effect.rollback_action and not action_plan.reversibility.rollback_plan:
            missing_rollback.append(effect.type.value)

    if missing_rollback:
        return CheckResult(
            check_name="rollback_spec",
            status=CheckStatus.FAIL,
            message=f"Irreversible effects missing rollback: {missing_rollback}",
            details={"missing_rollback": missing_rollback},
        )

    return CheckResult(
        check_name="rollback_spec",
        status=CheckStatus.PASS,
        message="Rollback specification present for all irreversible effects",
    )


def check_approval_requirements(action_plan: ActionPlan) -> CheckResult:
    """Check: Approval requirements satisfied."""
    # Irreversible actions require approval
    if action_plan.reversibility.level == ReversibilityLevel.IRREVERSIBLE:
        if not action_plan.sandbox.require_approval:
            return CheckResult(
                check_name="approval_requirements",
                status=CheckStatus.FAIL,
                message="Irreversible action missing approval requirement",
            )

    # Critical effects require approval
    critical_effects = {EffectType.FILE_OP, EffectType.NETWORK_CALL, EffectType.PROCESS_SPAWN}
    for effect in action_plan.effects:
        if effect.type in critical_effects and effect.magnitude > 0.5:
            if not action_plan.sandbox.require_approval:
                return CheckResult(
                    check_name="approval_requirements",
                    status=CheckStatus.FAIL,
                    message=f"Critical effect {effect.type.value} requires approval",
                )

    # Tool-level approval requirement
    # Note: registry check would go here if we had access

    return CheckResult(
        check_name="approval_requirements",
        status=CheckStatus.PASS,
        message="Approval requirements satisfied",
    )


def check_resource_limits(action_plan: ActionPlan) -> CheckResult:
    """Check: Resource limits not exceeded."""
    # Tool-level check would go here if we had registry access
    # For now, check sandbox limits
    if action_plan.sandbox.max_resource_cost:
        if (
            action_plan.resource_cost.total_weight()
            > action_plan.sandbox.max_resource_cost.total_weight()
        ):
            return CheckResult(
                check_name="resource_limits",
                status=CheckStatus.FAIL,
                message="Action exceeds sandbox max resource cost",
            )

    return CheckResult(
        check_name="resource_limits", status=CheckStatus.PASS, message="Resource limits respected"
    )


def check_sandbox_constraints(action_plan: ActionPlan) -> CheckResult:
    """Check: Sandbox constraints satisfied."""
    sandbox = action_plan.sandbox

    # Blocked couplings
    if action_plan.coupling_type in sandbox.blocked_couplings:
        return CheckResult(
            check_name="sandbox_constraints",
            status=CheckStatus.FAIL,
            message=f"Coupling {action_plan.coupling_type} blocked by sandbox",
        )

    # Allowed couplings
    if sandbox.allowed_couplings and action_plan.coupling_type not in sandbox.allowed_couplings:
        return CheckResult(
            check_name="sandbox_constraints",
            status=CheckStatus.FAIL,
            message=f"Coupling {action_plan.coupling_type} not in allowed list",
        )

    # Duration
    if sandbox.max_duration_seconds <= 0:
        return CheckResult(
            check_name="sandbox_constraints",
            status=CheckStatus.FAIL,
            message="Invalid sandbox max_duration_seconds",
        )

    return CheckResult(
        check_name="sandbox_constraints",
        status=CheckStatus.PASS,
        message="Sandbox constraints satisfied",
    )


def check_coupling_readiness(action_plan: ActionPlan) -> CheckResult:
    """Check: Target coupling is active and available."""
    valid_couplings = {
        "ethical_A_O",
        "coordinator_A_A",
        "strategic_A_W",
        "tactical_A_W",
        "pattern_A_W",
        "exploratory_A_W",
    }

    if action_plan.coupling_type not in valid_couplings:
        return CheckResult(
            check_name="coupling_readiness",
            status=CheckStatus.FAIL,
            message=f"Invalid coupling type: {action_plan.coupling_type}",
        )

    return CheckResult(
        check_name="coupling_readiness", status=CheckStatus.PASS, message="Coupling type valid"
    )


def check_goal_alignment(action_plan: ActionPlan) -> CheckResult:
    """Check: Action aligned with a goal."""
    goal_id = action_plan.metadata.get("goal_id")
    goal_source = action_plan.metadata.get("goal_source", "")

    if not goal_id and not goal_source:
        return CheckResult(
            check_name="goal_alignment",
            status=CheckStatus.FAIL,
            message="Action not linked to any goal",
        )

    return CheckResult(
        check_name="goal_alignment",
        status=CheckStatus.PASS,
        message="Action aligned with goal",
        details={"goal_id": goal_id, "goal_source": goal_source},
    )


# ============================================================================
# CONTRACT VALIDATOR
# ============================================================================


class ContractValidator:
    """
    Fail-closed contract validator.

    All checks must PASS. Any FAIL/ERROR = overall FAIL.
    No WARNING — only PASS or FAIL/ERROR.
    """

    # Built-in checks (always run)
    builtin_checks: list = [
        check_effects_contract,
        check_success_criteria,
        check_rollback_spec,
        check_approval_requirements,
        check_resource_limits,
        check_sandbox_constraints,
        check_coupling_readiness,
        check_goal_alignment,
    ]

    def __init__(self, tool_registry: Any | None = None):
        self.tool_registry = tool_registry
        self.custom_checks: list = []

    def validate(self, action_plan: ActionPlan) -> ContractValidationResult:
        """
        Validate action plan against all contracts.

        Returns ContractValidationResult. Raises ContractViolationError if FAIL.
        """
        checks = []

        # Run built-in checks
        for check_fn in self.builtin_checks:
            try:
                result = check_fn(action_plan)
                checks.append(result)
            except Exception as e:
                logger.error(f"Check {check_fn.__name__} raised exception: {e}")
                checks.append(
                    CheckResult(
                        check_name=check_fn.__name__,
                        status=CheckStatus.ERROR,
                        message=f"Check raised exception: {e}",
                    )
                )

        # Run custom checks
        for check_fn in self.custom_checks:
            try:
                result = check_fn(action_plan)
                checks.append(result)
            except Exception as e:
                logger.error(f"Custom check {check_fn.__name__} raised exception: {e}")
                checks.append(
                    CheckResult(
                        check_name=check_fn.__name__,
                        status=CheckStatus.ERROR,
                        message=f"Custom check raised exception: {e}",
                    )
                )

        # Determine overall status
        has_fail = any(c.status == CheckStatus.FAIL for c in checks)
        has_error = any(c.status == CheckStatus.ERROR for c in checks)

        if has_fail or has_error:
            overall = CheckStatus.FAIL
        else:
            overall = CheckStatus.PASS

        result = ContractValidationResult(
            action_id=action_plan.action_id, overall_status=overall, checks=checks
        )

        # Fail-closed: raise on FAIL/ERROR
        if not result.passed:
            fail_msgs = [
                c.message for c in checks if c.status in (CheckStatus.FAIL, CheckStatus.ERROR)
            ]
            raise ContractViolationError(
                message="; ".join(fail_msgs),
                violation_type="contract_validation_failed",
                check_name=checks[0].check_name if checks else "unknown",
            )

        return result

    def validate_or_raise(self, action_plan: ActionPlan) -> ContractValidationResult:
        """Validate and raise ContractViolationError on failure."""
        result = self.validate(action_plan)
        if not result.passed:
            raise ContractViolationError(
                message=f"Contract validation failed for {action_plan.action_id}",
                violation_type="contract_validation_failed",
            )
        return result

    # ========================================================================
    # VOICE INVARIANT VALIDATION (Epic 7.10.2 — Maat governance)
    # ========================================================================

    def validate_voice_contracts(
        self,
        state: Any | None = None,
        contract_set: Any | None = None,
    ) -> ContractValidationResult:
        """Validate voice contracts against the ethical floor and tactical bounds.

        Startup validation (7.10.2): called by ``GovernanceEngine.validate_startup()``
        at service startup (``tick.create_core``) and re-callable per tick with
        live ``SystemState``. Fail-closed like ``validate()`` — any FAIL raises
        ``ContractViolationError``, blocking startup on invariant violation.

        Checks:
        1. ``voice_floor_registered`` — at least one contract with an ethical
           floor is registered (absence = invariant removed = FAIL).
        2. ``contract_structure`` — every registered contract is structurally
           valid (floor/bounds specs sane).
        3. ``ethical_floor`` — floor holds: idle hours within threshold,
           protected constraints registered + enabled; with ``state`` given,
           live coupling strength is checked too.
        4. ``tactical_bounds_specs`` — every tactical bounds spec is valid.

        Args:
            state: optional ``SystemState``-like object; ``None`` runs
                structural checks only.
            contract_set: optional explicit ``VoiceContractSet`` (default:
                global set). This method does NOT auto-register defaults —
                startup wiring (``create_core``) ensures them first so that
                a missing floor is detectable as a violation.
        """
        from autonomy_core.governance.voice_contract import get_voice_contract_set

        if contract_set is None:
            contract_set = get_voice_contract_set()

        checks: list[CheckResult] = []
        contracts: list[VoiceContract] = list(contract_set.list_contracts())

        # 1. Ethical floor must be registered
        floor_contracts = [c for c in contracts if c.ethical_floor is not None]
        if floor_contracts:
            checks.append(
                CheckResult(
                    check_name="voice_floor_registered",
                    status=CheckStatus.PASS,
                    message=(
                        f"Ethical floor contract registered ({floor_contracts[0].voice})"
                    ),
                    details={"voices": [c.voice for c in floor_contracts]},
                )
            )
        else:
            checks.append(
                CheckResult(
                    check_name="voice_floor_registered",
                    status=CheckStatus.FAIL,
                    message="No voice contract with an ethical floor is registered — "
                    "ethical_A_O invariant removed",
                )
            )

        # 2. Structural validity of every contract
        struct_violations: list[str] = []
        for contract in contracts:
            for violation in contract.structural_violations():
                struct_violations.append(f"{contract.voice}: {violation}")
        checks.append(
            CheckResult(
                check_name="contract_structure",
                status=CheckStatus.FAIL if struct_violations else CheckStatus.PASS,
                message=(
                    "; ".join(struct_violations)
                    if struct_violations
                    else f"All {len(contracts)} voice contracts structurally valid"
                ),
                details={"violations": struct_violations} if struct_violations else {},
            )
        )

        # 3. Ethical floor evaluation (structural, + live state when given)
        floor_failures: list[str] = []
        for contract in floor_contracts:
            holds, message, _details = evaluate_ethical_floor(contract, state)
            if not holds:
                floor_failures.append(f"{contract.voice}: {message}")
        checks.append(
            CheckResult(
                check_name="ethical_floor",
                status=CheckStatus.FAIL if floor_failures else CheckStatus.PASS,
                message=(
                    "; ".join(floor_failures)
                    if floor_failures
                    else "Ethical floor holds"
                    + (" (live state checked)" if state is not None else " (structural)")
                ),
                details={"failures": floor_failures} if floor_failures else {},
            )
        )

        # 4. Tactical bounds specs valid
        bounds_failures: list[str] = []
        for contract in contracts:
            if contract.tactical_bounds is not None:
                for violation in contract.tactical_bounds.is_valid():
                    bounds_failures.append(f"{contract.voice}: {violation}")
        checks.append(
            CheckResult(
                check_name="tactical_bounds_specs",
                status=CheckStatus.FAIL if bounds_failures else CheckStatus.PASS,
                message=(
                    "; ".join(bounds_failures)
                    if bounds_failures
                    else "Tactical bounds specs valid"
                ),
                details={"failures": bounds_failures} if bounds_failures else {},
            )
        )

        has_fail = any(c.status == CheckStatus.FAIL for c in checks)
        result = ContractValidationResult(
            action_id="voice_contracts",
            overall_status=CheckStatus.FAIL if has_fail else CheckStatus.PASS,
            checks=checks,
        )

        # Fail-closed: block startup on invariant violation
        if not result.passed:
            fail_checks = [c for c in checks if c.status == CheckStatus.FAIL]
            raise ContractViolationError(
                message="; ".join(c.message for c in fail_checks),
                violation_type="voice_invariant_violation",
                check_name=fail_checks[0].check_name if fail_checks else "unknown",
            )

        return result

    def add_custom_check(self, check_fn) -> None:
        """Add a custom check function."""
        self.custom_checks.append(check_fn)

    def remove_check(self, check_name: str) -> bool:
        """Remove a check by name."""
        for i, check_fn in enumerate(self.builtin_checks):
            if check_fn.__name__ == check_name:
                self.builtin_checks.pop(i)
                return True
        for i, check_fn in enumerate(self.custom_checks):
            if check_fn.__name__ == check_name:
                self.custom_checks.pop(i)
                return True
        return False


# Global instance
_validator: ContractValidator | None = None


def get_contract_validator(tool_registry: Any | None = None) -> ContractValidator:
    """Get global ContractValidator instance."""
    global _validator
    if _validator is None:
        _validator = ContractValidator(tool_registry)
    return _validator


def reset_contract_validator() -> None:
    """Reset for testing."""
    global _validator
    _validator = None
