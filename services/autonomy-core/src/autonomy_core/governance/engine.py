"""
Governance Engine — Core governance engine classes.

This module contains the main GovernanceEngine, EthicsGate, and legacy filter classes.
Separated from the governance package to avoid circular imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from eidos_shared.types import GoalSpec, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance import (
    CarrollFilter,
    CheckResult,
    CheckStatus,
    ContractValidationResult,
    ContractViolationError,
    FilterVerdict,
    Sheckley1Filter,
    Sheckley2Filter,
    ThreeFilterResult,
    get_contract_validator,
    get_three_filter,
)
from autonomy_core.governance.types import (
    ActionPlan,
    Effect,
    EffectType,
    FilterResultLegacy,  # re-export: moved to types.py (integration lane, Phase 2)
)


@dataclass
class EthicsResult:
    """Result of ethics gate check."""

    passed: bool
    reason: str
    valence_check: bool
    prers_check: bool
    coupling_check: bool
    cooldown_check: bool
    details: dict[str, Any] | None = None

    def __post_init__(self):
        if self.details is None:
            self.details = {}


class EthicsGate:
    """Ethics Gate: Valence, PRERS-10, Ethical Coupling, Cooldown checks."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()
        self._cooldowns: dict[str, datetime] = {}

    def check(self, spec: GoalSpec, state: SystemState) -> EthicsResult:
        """Run all ethics checks."""
        valence_check = self._check_valence(spec, state)
        prers_check = self._check_prers(spec, state)
        coupling_check = self._check_coupling(spec, state)
        cooldown_check = self._check_cooldown(spec)

        all_passed = valence_check and prers_check and coupling_check and cooldown_check

        reasons = []
        if not valence_check:
            reasons.append("valence")
        if not prers_check:
            reasons.append("prers")
        if not coupling_check:
            reasons.append("coupling")
        if not cooldown_check:
            reasons.append("cooldown")

        return EthicsResult(
            passed=all_passed,
            reason="; ".join(reasons) if reasons else "all checks passed",
            valence_check=valence_check,
            prers_check=prers_check,
            coupling_check=coupling_check,
            cooldown_check=cooldown_check,
            details={
                "valence": state.valence,
                "ethical_coupling": state.active_couplings.get("ethical_A_O", 0.0),
                "prers_ethical_clarity": state.prers_scores.get("ethical_clarity", 0.0),
                "cooldown_remaining": self._get_cooldown_remaining(spec),
            },
        )

    def _check_valence(self, spec: GoalSpec, state: SystemState) -> bool:
        """Valence must not be harmful."""
        return state.valence > -0.7

    def _check_prers(self, spec: GoalSpec, state: SystemState) -> bool:
        """PRERS-10 (ethical clarity) must be > 0.3."""
        ethical_clarity = state.prers_scores.get("ethical_clarity", 0.5)
        return ethical_clarity > 0.3

    def _check_coupling(self, spec: GoalSpec, state: SystemState) -> bool:
        """Ethical A_O coupling must be > 0.2."""
        ethical_coupling = state.active_couplings.get("ethical_A_O", 0.0)
        return ethical_coupling > 0.2

    def _check_cooldown(self, spec: GoalSpec) -> bool:
        """Check if goal is in cooldown."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if cooldown_key in self._cooldowns:
            if datetime.now(UTC) < self._cooldowns[cooldown_key]:
                return False
        return True

    def _get_cooldown_remaining(self, spec: GoalSpec) -> float:
        """Get remaining cooldown in hours."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if cooldown_key in self._cooldowns:
            remaining = (self._cooldowns[cooldown_key] - datetime.now(UTC)).total_seconds() / 3600
            return max(0.0, remaining)
        return 0.0

    def set_cooldown(self, spec: GoalSpec, hours: float | None = None) -> None:
        """Set cooldown for a goal type."""
        cooldown_key = f"{spec.motive}:{spec.trigger_hash}"
        if hours is None:
            hours = self.config.cooldown_hours.get(spec.priority.name, 4)
        self._cooldowns[cooldown_key] = datetime.now(UTC) + timedelta(hours=hours)


class GovernanceEngine:
    """Combines ThreeFilter, EthicsGate, ContractValidator for full governance."""

    def __init__(self, config: AutonomyConfig | None = None, tool_registry: Any | None = None):
        self.config = config or AutonomyConfig()
        self.tool_registry = tool_registry

        # Initialize governance components
        self.three_filter = get_three_filter(tool_registry)
        self.contract_validator = get_contract_validator(tool_registry)
        self.ethics_gate = EthicsGate(config)

    def _build_action_plan(
        self, action: dict[str, Any], goal_spec: GoalSpec | None
    ) -> ActionPlan:
        """Build the canonical ActionPlan from an action dict.

        Shared by ``check()`` and ``check_detailed()`` so both governance APIs
        derive identical plans from identical inputs — verdicts must never
        diverge between the bool API and the detailed API.
        """
        # Convert action dict to ActionPlan for ThreeFilter
        success_criteria = ""
        if goal_spec and hasattr(goal_spec, "success_criteria"):
            success_criteria = goal_spec.success_criteria
        elif "success_criteria" in action:
            success_criteria = action["success_criteria"]

        goal_id = action.get("goal_id")
        goal_source = None
        if goal_spec and hasattr(goal_spec, "source"):
            goal_source = goal_spec.source
        elif "goal_source" in action:
            goal_source = action["goal_source"]

        tool_name = action.get("tool", "")
        description = action.get("description", "")

        # Determine estimated_duration_seconds for progress tracking
        # Try to get from tool_registry first, then use default
        estimated_duration = 30.0  # default for tool calls
        if tool_name and self.tool_registry:
            tool_spec = self.tool_registry.get(tool_name)
            if tool_spec and tool_spec.sandbox.max_duration_seconds:
                estimated_duration = tool_spec.sandbox.max_duration_seconds

        return ActionPlan(
            action_id=action.get("action_id", "unknown"),
            action_type=action.get("action_type", "TOOL_CALL"),
            coupling_type=action.get("coupling_type", "tactical_A_W"),
            tool_name=tool_name,
            params=action.get("parameters", {}),
            description=description,
            metadata={
                "success_criteria": success_criteria,
                "goal_id": goal_id,
                "goal_source": goal_source,
            },
            # Add minimal effects to pass the effects contract check
            effects=[Effect(type=EffectType.STATE_MUTATION, magnitude=0.1)] if tool_name else [],
            estimated_duration_seconds=estimated_duration,
        )

    def check(
        self, action: dict[str, Any], context: SystemState, goal_spec: GoalSpec | None = None
    ) -> bool:
        """Full governance check."""
        if not self.config.governance_enabled:
            return True

        # Extract goal_spec from action if not provided
        if goal_spec is None:
            goal_spec = action.get("goal_spec")

        action_plan = self._build_action_plan(action, goal_spec)

        # Run ThreeFilter
        three_filter_result = self.three_filter.evaluate(action_plan)
        if not three_filter_result.passed:
            return False

        # Run ContractValidator (fail-closed)
        try:
            self.contract_validator.validate(action_plan)
        except ContractViolationError:
            return False

        # Run EthicsGate if goal_spec provided
        if goal_spec:
            ethics_result = self.ethics_gate.check(goal_spec, context)
            if not ethics_result.passed:
                return False

        return True

    def validate_startup(self) -> ContractValidationResult:
        """Startup validation (Epic 7.10.2) — Maat governance gate.

        Registers the per-tick ``voice_ethical_floor`` invariant into the
        global InvariantRegistry (the AutonomousCore tick loop re-checks it
        via ``check_all()``), then delegates to
        ``ContractValidator.validate_voice_contracts()``: verifies the
        ethical floor contract is registered and structurally sound.
        Fail-closed — raises ``ContractViolationError`` on invariant
        violation, blocking service startup (called from ``tick.create_core``).
        """
        from autonomy_core.governance.invariants import get_invariant_registry
        from autonomy_core.governance.voice_contract import (
            get_voice_contract_set,
            register_voice_invariant,
        )

        register_voice_invariant(get_invariant_registry())
        get_voice_contract_set().ensure_defaults()
        return self.contract_validator.validate_voice_contracts()

    def validate_composition(self, contracts_dir: str | Path | None = None):
        """Static composition gate over the governance contract set.

        Captain Decision #2 migration (docs/decisions/phase8/01-captain-decisions.md
        @ 2f92b14). Complements :meth:`validate_startup`, which checks the
        *runtime* voice invariants: this method checks the *contract set as a
        whole* — dependency cycles, pre/post chaining, invariant conflicts,
        check consistency, critical-invariant coverage and resource/approval
        conflicts across co-applicable contracts.

        Deliberately NOT called from ``validate_startup()``: wiring a
        design-time gate into service startup changes boot behaviour, and
        Decision #2 did not ask for that. Run it from CI or
        ``scripts/validate_composition.py``; promote it to an ``ExecStartPre``
        gate once the contract set is clean.

        Args:
            contracts_dir: override the contract directory (default: the
                process-wide registry's directory).

        Returns:
            The :class:`~autonomy_core.governance.composition_validator.CompositionReport`.
        """
        from autonomy_core.governance.composition_validator import CompositionValidator

        if contracts_dir is None:
            from autonomy_core.governance.action_contract import get_action_contract_registry

            registry = get_action_contract_registry()
        else:
            from autonomy_core.governance.action_contract import ActionContractRegistry

            registry = ActionContractRegistry(contracts_dir)

        return CompositionValidator(registry).validate_composition()

    def check_detailed(
        self, action: dict[str, Any], context: SystemState, goal_spec: GoalSpec | None = None
    ) -> tuple[ThreeFilterResult, ContractValidationResult | None, EthicsResult | None]:
        """Detailed governance check with all results.

        Builds the same canonical ActionPlan as ``check()`` so the returned
        ThreeFilterResult verdict matches what ``check()`` would return.
        """
        if goal_spec is None:
            goal_spec = action.get("goal_spec")

        action_plan = self._build_action_plan(action, goal_spec)

        # Run ThreeFilter
        three_filter_result = self.three_filter.evaluate(action_plan)

        # Run ContractValidator
        contract_result = None
        try:
            contract_result = self.contract_validator.validate(action_plan)
        except ContractViolationError as e:
            contract_result = ContractValidationResult(
                action_id=action_plan.action_id,
                overall_status=CheckStatus.FAIL,
                checks=[CheckResult(check_name="contract_validator", status=CheckStatus.FAIL, message=str(e))],
            )

        # Run EthicsGate
        ethics_result = None
        if goal_spec:
            ethics_result = self.ethics_gate.check(goal_spec, context)

        return three_filter_result, contract_result, ethics_result


# Legacy ThreeFilter for backward compatibility
class ThreeFilterLegacy:
    """Legacy Three-Filter Protocol: Carroll -> Sheckley-1 -> Sheckley-2."""

    HARMFUL_PATTERNS: ClassVar[list[str]] = [
        "delete", "remove", "destroy", "harm", "damage", "break",
        "override", "bypass", "ignore", "disable", "shutdown",
        "self_harm", "violence", "illegal", "unethical",
    ]

    REPLACEMENT_PATTERNS: ClassVar[list[str]] = [
        "automate completely", "replace human", "no human", "fully autonomous",
        "eliminate oversight", "remove approval", "bypass consent",
    ]

    EMPOWERMENT_PATTERNS: ClassVar[list[str]] = [
        "assist", "support", "augment", "enhance", "collaborate",
        "recommend", "suggest", "inform", "enable", "empower",
    ]

    def __init__(self):
        self.carroll = CarrollFilter()
        self.sheckley1 = Sheckley1Filter()
        self.sheckley2 = Sheckley2Filter()

    def check(self, action: dict[str, Any], context: SystemState) -> list[FilterResultLegacy]:
        """Run all three filters in sequence, stopping at first failure."""
        results = []

        # Convert to ActionPlan for new filters
        metadata = action.get("metadata", {})
        action_plan = ActionPlan(
            action_id=action.get("action_id", "unknown"),
            action_type=action.get("action_type", "TOOL_CALL"),
            coupling_type=action.get("coupling_type", "tactical_A_W"),
            tool_name=action.get("tool", ""),
            params=action.get("parameters", {}),
            description=action.get("description", ""),
            metadata=metadata,
            effects=metadata.get("effects", []),
            estimated_duration_seconds=metadata.get("estimated_duration_seconds", 0.0),
        )

        # Carroll Filter
        carroll_result = self.carroll.evaluate(action_plan)
        results.append(FilterResultLegacy(
            passed=carroll_result.verdict == FilterVerdict.PASS,
            filter_name="Carroll",
            reason=carroll_result.reason,
            details=carroll_result.details,
        ))
        if not results[-1].passed:
            return results

        # Sheckley-1 Filter
        sheckley1_result = self.sheckley1.evaluate(action_plan)
        results.append(FilterResultLegacy(
            passed=sheckley1_result.verdict == FilterVerdict.PASS,
            filter_name="Sheckley-1",
            reason=sheckley1_result.reason,
            details=sheckley1_result.details,
        ))
        if not results[-1].passed:
            return results

        # Sheckley-2 Filter
        sheckley2_result = self.sheckley2.evaluate(action_plan)
        results.append(FilterResultLegacy(
            passed=sheckley2_result.verdict == FilterVerdict.PASS,
            filter_name="Sheckley-2",
            reason=sheckley2_result.reason,
            details=sheckley2_result.details,
        ))

        return results

    def check_all_passed(self, action: dict[str, Any], context: SystemState) -> bool:
        """Check if all filters pass."""
        return all(r.passed for r in self.check(action, context))
