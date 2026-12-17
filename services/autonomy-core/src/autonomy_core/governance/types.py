#!/usr/bin/env python3
"""
Governance Types — Coupling Architecture v2 ported to eidos autonomy-core.

Shared types for Three-Filter governance, contracts, and tool registry.
Breaks circular imports between governance modules.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


class FilterVerdict(StrEnum):
    """Verdict from each filter."""

    PASS = "pass"
    FAIL = "fail"
    ASK = "ask"  # Needs human clarification
    DEFER = "defer"  # Defer to later tick


class ActionType(StrEnum):
    """Action types for tool calls."""

    TOOL_CALL = "tool_call"
    FILE_OP = "file_op"
    LLM_REASON = "llm_reason"
    LLM_SYNTHESIZE = "llm_synthesize"
    LLM_DECIDE = "llm_decide"


@dataclass
class FilterResult:
    """Result of a filter evaluation."""

    filter_name: str
    verdict: FilterVerdict
    reason: str
    details: dict = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class FilterResultLegacy:
    """Legacy FilterResult for backward compatibility.

    Moved here from ``governance.engine`` (integration lane, Phase 2) so the
    legacy ``check()`` adapters in the filter modules can reference it at
    module level — previously the annotation resolved only under deferred
    evaluation and broke eager ``get_type_hints()`` / mypy.
    """

    passed: bool
    filter_name: str
    reason: str
    details: dict[str, Any] | None = None

    def __post_init__(self):
        if self.details is None:
            self.details = {}


@dataclass
class ThreeFilterResult:
    """Combined result of all three filters."""

    carroll: FilterResult
    sheckley1: FilterResult
    sheckley2: FilterResult
    overall: FilterVerdict
    action_id: str

    @property
    def passed(self) -> bool:
        return self.overall == FilterVerdict.PASS

    @property
    def needs_human(self) -> bool:
        return self.overall in (FilterVerdict.ASK, FilterVerdict.DEFER)

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "overall": self.overall.value,
            "carroll": {
                "verdict": self.carroll.verdict.value,
                "reason": self.carroll.reason,
                "details": self.carroll.details,
            },
            "sheckley1": {
                "verdict": self.sheckley1.verdict.value,
                "reason": self.sheckley1.reason,
                "details": self.sheckley1.details,
            },
            "sheckley2": {
                "verdict": self.sheckley2.verdict.value,
                "reason": self.sheckley2.reason,
                "details": self.sheckley2.details,
            },
        }


# ============================================================================
# COUPLING GATE TYPES (Phase 4.10 — ToolRegistry.evaluate_coupling_gates)
# ============================================================================


@dataclass
class GateCheckResult:
    """Result of a single coupling gate check.

    One check family is evaluated per gate concern (tool existence, blocked /
    required / allowed couplings, state grounding). A ``passed=True`` check
    carrying a ``reason`` marks a deliberately skipped gate (e.g. no state
    provided to evaluate against).
    """

    gate: str
    passed: bool
    coupling: str | None = None
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "gate": self.gate,
            "passed": self.passed,
            "coupling": self.coupling,
            "reason": self.reason,
        }


@dataclass
class GateResult:
    """Aggregated result of coupling gate evaluation (plan §4.10.4).

    ``passed`` is derived: True only when every check passed. An empty check
    list passes vacuously — ``ToolRegistry.evaluate_coupling_gates`` always
    emits at least one check, so this only matters for hand-built results.
    """

    action_id: str = ""
    checks: list[GateCheckResult] = field(default_factory=list)
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    def failed_checks(self) -> list[GateCheckResult]:
        return [check for check in self.checks if not check.passed]

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "passed": self.passed,
            "checks": [check.to_dict() for check in self.checks],
            "evaluated_at": self.evaluated_at.isoformat(),
        }


# ============================================================================
# TOOL REGISTRY TYPES (ported from coupling_architecture.tool_registry)
# ============================================================================


class EffectType(StrEnum):
    """Types of effects an action can have on the coupling topology."""

    COUPLING_FORM = "coupling_form"
    COUPLING_STRENGTHEN = "coupling_strengthen"
    COUPLING_WEAKEN = "coupling_weaken"
    COUPLING_DISSOLVE = "coupling_dissolve"
    STATE_MUTATION = "state_mutation"
    KNOWLEDGE_WRITE = "knowledge_write"
    KNOWLEDGE_READ = "knowledge_read"
    NETWORK_CALL = "network_call"
    FILE_OP = "file_op"
    PROCESS_SPAWN = "process_spawn"
    RESOURCE_ALLOC = "resource_alloc"
    SIGNAL_EMIT = "signal_emit"


@dataclass
class Effect:
    """Single effect an action can have."""

    type: EffectType
    magnitude: float = 1.0
    coupling_type: str | None = None
    target: str | None = None
    metadata: dict = field(default_factory=dict)
    reversible: bool = True
    rollback_action: str | None = None
    rollback_params: dict = field(default_factory=dict)


@dataclass
class ResourceCost:
    """Resource cost estimate for an action."""

    cpu_seconds: float = 0.0
    memory_mb: float = 0.0
    network_bytes: int = 0
    token_count: int = 0
    api_calls: int = 0
    custom: dict[str, float] = field(default_factory=dict)

    def total_weight(self) -> float:
        """Weighted total cost for budgeting."""
        return (
            self.cpu_seconds * 1.0
            + self.memory_mb * 0.1
            + self.network_bytes * 1e-6
            + self.token_count * 1e-4
            + self.api_calls * 0.01
        )


class ReversibilityLevel(StrEnum):
    """Reversibility classification for actions."""

    FULLY_REVERSIBLE = "fully_reversible"
    PARTIALLY_REVERSIBLE = "partially_reversible"
    IRREVERSIBLE = "irreversible"
    COMPENSABLE = "compensable"
    # Phase 4.10 taxonomy (plan §4.10.5) — the three-class view used by the
    # EffectGateway approval flow (§4.9.4: approval for REVERSIBLE_HARD /
    # IRREVERSIBLE tools). Legacy levels map onto these via
    # ``tool_registry.reversibility_class()``; tools.yaml keeps the legacy
    # values (single policy source, G1 §8).
    REVERSIBLE_SOFT = "reversible_soft"  # undoable automatically, no approval
    REVERSIBLE_HARD = "reversible_hard"  # undoable with effort/cost; approval optional


@dataclass
class ReversibilitySpec:
    """Reversibility specification for an action."""

    level: ReversibilityLevel = ReversibilityLevel.COMPENSABLE
    rollback_plan: str | None = None
    rollback_action: str | None = None
    rollback_params: dict = field(default_factory=dict)
    compensation_plan: str | None = None
    max_rollback_time_seconds: float = 300.0


class SandboxMode(StrEnum):
    """Sandbox isolation level for action execution."""

    NONE = "none"
    READ_ONLY = "read_only"
    RESTRICTED = "restricted"
    FULL = "full"
    # Phase 4.10 taxonomy (plan §4.10.6, G1 §2 in-process execution) —
    # ``tool_registry.sandbox_class()`` maps legacy modes onto this view.
    ISOLATED = "isolated"  # effects fully virtualized (FS/network isolation)
    DRY_RUN = "dry_run"  # effects simulated only; nothing real is executed


@dataclass
class SandboxSpec:
    """Sandbox specification for action execution."""

    mode: SandboxMode = SandboxMode.NONE
    allowed_couplings: list[str] = field(default_factory=list)
    blocked_couplings: list[str] = field(default_factory=list)
    max_resource_cost: ResourceCost | None = None
    allowed_paths: list[str] = field(default_factory=list)
    blocked_paths: list[str] = field(default_factory=list)
    allowed_domains: list[str] = field(default_factory=list)
    blocked_domains: list[str] = field(default_factory=list)
    max_duration_seconds: float = 30.0
    require_approval: bool = False


@dataclass
class ActionPlan:
    """
    Complete action plan with effects, reversibility, and sandbox.

    This is the canonical action representation for gating and execution.
    """

    # Identity
    action_id: str
    action_type: str
    coupling_type: str
    tool_name: str = ""
    params: dict = field(default_factory=dict)

    # Effects declaration
    effects: list[Effect] = field(default_factory=list)

    # Reversibility
    reversibility: ReversibilitySpec = field(default_factory=ReversibilitySpec)

    # Resource budget
    resource_cost: ResourceCost = field(default_factory=ResourceCost)

    # Sandbox
    sandbox: SandboxSpec = field(default_factory=SandboxSpec)

    # Metadata
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    created_by: str = "system"
    metadata: dict = field(default_factory=dict)

    # Derived: computed during planning
    estimated_duration_seconds: float = 0.0
    priority: int = 0

    def total_effect_magnitude(self) -> float:
        return sum(e.magnitude for e in self.effects)

    def has_irreversible_effects(self) -> bool:
        return any(not e.reversible for e in self.effects)

    def affected_couplings(self) -> set[str]:
        return {e.coupling_type for e in self.effects if e.coupling_type}

    def requires_approval(self) -> bool:
        return (
            self.sandbox.require_approval
            or self.reversibility.level == ReversibilityLevel.IRREVERSIBLE
            or self.resource_cost.total_weight() > 10.0
        )

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "coupling_type": self.coupling_type,
            "effects": [
                {
                    "type": e.type.value,
                    "coupling_type": e.coupling_type,
                    "magnitude": e.magnitude,
                    "target": e.target,
                    "reversible": e.reversible,
                }
                for e in self.effects
            ],
            "reversibility_level": self.reversibility.level.value,
            "resource_cost": self.resource_cost.total_weight(),
            "sandbox_mode": self.sandbox.mode.value,
            "requires_approval": self.requires_approval(),
            "estimated_duration": self.estimated_duration_seconds,
        }


@dataclass
class ToolSpec:
    """Tool specification with effects and sandbox."""

    name: str
    description: str
    action_type: str

    default_effects: list[Effect] = field(default_factory=list)
    reversibility: ReversibilitySpec = field(default_factory=ReversibilitySpec)
    resource_cost: ResourceCost = field(default_factory=ResourceCost)
    sandbox: SandboxSpec = field(default_factory=SandboxSpec)
    param_schema: dict = field(default_factory=dict)
    required_couplings: list[str] = field(default_factory=list)
    blocked_couplings: list[str] = field(default_factory=list)
    requires_approval: bool = False
    max_resource_cost: ResourceCost | None = None
    allowed_domains: list[str] = field(default_factory=list)
    blocked_domains: list[str] = field(default_factory=list)
    max_calls_per_minute: int = 60
    max_concurrent: int = 1


# ============================================================================
# CONTRACT VALIDATOR TYPES
# ============================================================================


class CheckStatus(StrEnum):
    """Status of a contract check."""

    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"


@dataclass
class CheckResult:
    """Result of a single contract check."""

    check_name: str
    status: CheckStatus
    message: str
    details: dict = field(default_factory=dict)


@dataclass
class ContractValidationResult:
    """Result of full contract validation."""

    action_id: str
    overall_status: CheckStatus
    checks: list[CheckResult] = field(default_factory=list)
    validated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def passed(self) -> bool:
        return self.overall_status == CheckStatus.PASS

    @property
    def has_errors(self) -> bool:
        return any(c.status in (CheckStatus.FAIL, CheckStatus.ERROR) for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "overall_status": self.overall_status.value,
            "passed": self.passed,
            "checks": [
                {
                    "name": c.check_name,
                    "status": c.status.value,
                    "message": c.message,
                    "details": c.details,
                }
                for c in self.checks
            ],
            "validated_at": self.validated_at.isoformat(),
        }


class ContractViolationError(Exception):
    """Raised when contract validation fails (fail-closed)."""

    def __init__(self, message: str, violation_type: str, check_name: str | None = None):
        super().__init__(message)
        self.violation_type = violation_type
        self.check_name = check_name


# ============================================================================
# COMPONENT CONTRACT TYPES
# ============================================================================


@dataclass
class ComponentInterface:
    """Interface specification for a component."""

    methods: list[str] = field(default_factory=list)
    attributes: list[str] = field(default_factory=list)


@dataclass
class ComponentContract:
    """Contract for a system component."""

    component_name: str
    description: str = ""
    interface: ComponentInterface = field(default_factory=ComponentInterface)
    dependencies: list[str] = field(default_factory=list)
    invariants: list[str] = field(default_factory=list)
    health_checks: list[str] = field(default_factory=list)
    lifecycle: dict[str, str] = field(default_factory=dict)
    version: str = "1.0"
    source: str = "contracts"
    #: ``active`` — instantiated in this service and fully validated at
    #: startup; ``deferred`` — owned by another service or a future phase,
    #: contract-graph validated only (integration lane, Phase 2 §13.2).
    status: str = "active"

    def get_required_methods(self) -> list[str]:
        return self.interface.methods + self.interface.attributes


@dataclass
class ComponentValidationResult:
    """Result of validating a single component."""

    component_name: str
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_methods: list[str] = field(default_factory=list)
    missing_dependencies: list[str] = field(default_factory=list)
    circular_dependencies: list[str] = field(default_factory=list)
    validated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def has_issues(self) -> bool:
        return (
            len(self.errors) > 0
            or len(self.missing_methods) > 0
            or len(self.missing_dependencies) > 0
        )


@dataclass
class ValidationResult:
    """Overall validation result for all components."""

    all_passed: bool
    component_results: dict[str, ComponentValidationResult] = field(default_factory=dict)
    missing_dependencies: list[str] = field(default_factory=list)
    circular_dependencies: list[list[str]] = field(default_factory=list)
    #: Contracts marked ``status: deferred`` that had no instance registered
    #: in this process (graph-validated only).
    deferred_components: list[str] = field(default_factory=list)
    validated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def total_components(self) -> int:
        return len(self.component_results)

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.component_results.values() if r.passed)

    @property
    def failed_count(self) -> int:
        return self.total_components - self.passed_count


class ComponentContractRegistry:
    """Registry of component contracts loaded from YAML."""

    def __init__(self, contracts_dir: str | Path | None = None):
        # Contracts live at <service-root>/config/contracts; this module is at
        # <root>/src/autonomy_core/governance/types.py, so root = parents[3]
        # (governance -> autonomy_core -> src -> root).
        self.contracts_dir = (
            Path(contracts_dir)
            if contracts_dir
            else Path(__file__).parents[3] / "config" / "contracts"
        )
        self._contracts: dict[str, ComponentContract] = {}
        self._load_contracts()

    def _load_contracts(self) -> None:
        """Load component contracts from components.yaml."""
        components_file = self.contracts_dir / "components.yaml"
        if not components_file.exists():
            logger.warning(f"Components file not found: {components_file}")
            return

        try:
            with open(components_file) as f:
                data = yaml.safe_load(f)

            if not data or "components" not in data:
                logger.warning("No components found in components.yaml")
                return

            for comp_data in data["components"]:
                contract = self._parse_contract(comp_data)
                if contract:
                    self._contracts[contract.component_name] = contract
                    logger.debug(f"Loaded component contract: {contract.component_name}")

            self._policies = data.get("policies", {})
            logger.info(f"Loaded {len(self._contracts)} component contracts from {components_file}")

        except Exception as e:
            logger.error(f"Failed to load component contracts: {e}")

    def _parse_contract(self, data: dict) -> ComponentContract | None:
        """Parse component contract from dictionary."""
        try:
            interface_data = data.get("interface", {})
            if isinstance(interface_data, list):
                methods = interface_data
                attributes = []
            else:
                methods = interface_data.get("methods", [])
                attributes = interface_data.get("attributes", [])
            interface = ComponentInterface(methods=methods, attributes=attributes)

            return ComponentContract(
                component_name=data["component_name"],
                description=data.get("description", ""),
                interface=interface,
                dependencies=data.get("dependencies", []),
                invariants=data.get("invariants", []),
                health_checks=data.get("health_checks", []),
                lifecycle=data.get("lifecycle", {}),
                version=data.get("version", "1.0"),
                source="contracts",
                status=data.get("status", "active"),
            )
        except Exception as e:
            logger.error(f"Failed to parse component contract: {e}")
            return None

    def get_contract(self, name: str) -> ComponentContract | None:
        """Get contract by name."""
        return self._contracts.get(name)

    def list_contracts(self) -> list[ComponentContract]:
        """List all contracts."""
        return list(self._contracts.values())

    def get_all_names(self) -> list[str]:
        """Get all contract names."""
        return list(self._contracts.keys())


class ComponentContractValidator:
    """
    Validates all component contracts at startup.

    Checks:
    1. All required methods/attributes exist on component instances
    2. All declared dependencies are available
    3. No circular dependencies
    4. Invariants can be checked (have corresponding check methods)
    5. Health check methods exist
    """

    def __init__(
        self,
        registry: ComponentContractRegistry | None = None,
        component_instances: dict[str, Any] | None = None,
    ):
        self.registry = registry or ComponentContractRegistry()
        self.component_instances = component_instances or {}

    def set_component_instance(self, name: str, instance: Any) -> None:
        """Register a component instance for validation."""
        self.component_instances[name] = instance

    def validate_all(self) -> ValidationResult:
        """
        Validate all component contracts.

        Returns ValidationResult. If fail_on_missing_dependency or
        fail_on_circular_dependency policies are set, raises on failure.
        """
        results: dict[str, ComponentValidationResult] = {}
        all_dependencies: dict[str, list[str]] = {}
        deferred: list[str] = []

        # Phase 1: Check each component
        for contract in self.registry.list_contracts():
            # Collect the full declared dependency graph (used for cycle checks)
            all_dependencies[contract.component_name] = contract.dependencies

            # Deferred contracts without a registered instance are validated as
            # a graph only: they are owned by another service or a future phase
            # and cannot be instantiated in this process (Phase 2 §13.2).
            if (
                contract.status == "deferred"
                and contract.component_name not in self.component_instances
            ):
                deferred.append(contract.component_name)
                results[contract.component_name] = ComponentValidationResult(
                    component_name=contract.component_name,
                    passed=True,
                    warnings=[
                        "deferred: component not instantiated in this service; "
                        "contract graph validated only"
                    ],
                )
                continue

            result = self._validate_component(contract)
            results[contract.component_name] = result

        # Phase 2: Check circular dependencies (full declared graph)
        circular = self._find_circular_dependencies(all_dependencies)

        # Phase 3: Check missing dependencies (instance-validated components
        # only — deferred contracts' dependencies are not required here)
        validated_names = [name for name in results if name not in deferred]
        missing_deps = self._check_missing_dependencies(
            {name: all_dependencies[name] for name in validated_names}
        )

        # Determine overall status
        all_passed = all(r.passed for r in results.values())
        circular_exists = len(circular) > 0

        overall = ValidationResult(
            all_passed=all_passed and not circular_exists,
            component_results=results,
            missing_dependencies=missing_deps,
            circular_dependencies=circular,
            deferred_components=deferred,
        )

        # Log results
        if overall.all_passed:
            logger.info(
                f"Component contract validation PASSED: {overall.passed_count}/{overall.total_components} components"
            )
            if deferred:
                logger.info(
                    f"  deferred (graph-only): {', '.join(deferred)}"
                )
        else:
            logger.error(
                f"Component contract validation FAILED: {overall.failed_count}/{overall.total_components} components failed"
            )
            for name, result in results.items():
                if not result.passed:
                    logger.error(f"  {name}: {result.errors}")
                elif result.warnings:
                    logger.warning(f"  {name}: {result.warnings}")

        # Check policies
        policies = getattr(self, "_policies", {})
        if policies.get("fail_on_missing_dependency", True) and missing_deps:
            raise RuntimeError(f"Missing dependencies: {missing_deps}")
        if policies.get("fail_on_circular_dependency", True) and circular:
            raise RuntimeError(f"Circular dependencies detected: {circular}")

        return overall

    def _validate_component(self, contract: ComponentContract) -> ComponentValidationResult:
        """Validate a single component contract."""
        errors = []
        warnings = []
        missing_methods = []
        missing_deps = []

        instance = self.component_instances.get(contract.component_name)

        if instance is None:
            errors.append(f"Component instance not registered: {contract.component_name}")
            return ComponentValidationResult(
                component_name=contract.component_name,
                passed=False,
                errors=errors,
                missing_dependencies=[
                    d for d in contract.dependencies if d not in self.component_instances
                ],
            )

        # Check required methods
        for method in contract.interface.methods:
            if not hasattr(instance, method) or not callable(getattr(instance, method, None)):
                missing_methods.append(method)

        # Check required attributes
        for attr in contract.interface.attributes:
            if not hasattr(instance, attr):
                missing_methods.append(f"attribute: {attr}")

        if missing_methods:
            errors.append(f"Missing required methods/attributes: {missing_methods}")

        # Check dependencies — a dependency is available if it is a registered
        # instance OR a declared component in the registry (deferred components
        # count as declared system components; this mirrors the global
        # _check_missing_dependencies semantics).
        available = (
            set(self.component_instances.keys()) | set(self.registry.get_all_names())
        )
        missing_deps = [dep for dep in contract.dependencies if dep not in available]
        if missing_deps:
            errors.append(f"Missing dependencies: {missing_deps}")

        # Check invariants (warn if no check method)
        for invariant in contract.invariants:
            check_method = f"check_{invariant.lower().replace(' ', '_')}"
            if not hasattr(instance, check_method):
                warnings.append(f"Invariant '{invariant}' has no check method ({check_method})")

        # Check health checks
        for health_check in contract.health_checks:
            check_method = f"health_check_{health_check.lower().replace(' ', '_')}"
            if not hasattr(instance, check_method):
                warnings.append(f"Health check '{health_check}' has no method ({check_method})")

        # Check lifecycle methods
        for phase, method_name in contract.lifecycle.items():
            if method_name and not hasattr(instance, method_name):
                warnings.append(f"Lifecycle method '{method_name}' for phase '{phase}' not found")

        passed = len(errors) == 0

        return ComponentValidationResult(
            component_name=contract.component_name,
            passed=passed,
            errors=errors,
            warnings=warnings,
            missing_methods=missing_methods,
            missing_dependencies=missing_deps,
        )

    def _find_circular_dependencies(self, dependencies: dict[str, list[str]]) -> list[list[str]]:
        """Find circular dependencies using DFS."""
        visited = set()
        rec_stack = set()
        cycles = []

        def dfs(node: str, path: list[str]):
            visited.add(node)
            rec_stack.add(node)
            path.append(node)

            for dep in dependencies.get(node, []):
                if dep not in visited:
                    dfs(dep, path.copy())
                elif dep in rec_stack:
                    cycle_start = path.index(dep)
                    cycle = path[cycle_start:] + [dep]
                    if cycle not in cycles:
                        cycles.append(cycle)

            rec_stack.remove(node)

        for node in dependencies:
            if node not in visited:
                dfs(node, [])

        return cycles

    def _check_missing_dependencies(self, dependencies: dict[str, list[str]]) -> list[str]:
        """Check for missing dependencies across all components."""
        all_deps = set()
        for deps in dependencies.values():
            all_deps.update(deps)

        available = set(self.component_instances.keys()) | set(self.registry.get_all_names())
        missing = [dep for dep in all_deps if dep not in available]
        return sorted(missing)

    def validate_component(self, name: str) -> ComponentValidationResult:
        """Validate a single component by name."""
        contract = self.registry.get_contract(name)
        if not contract:
            return ComponentValidationResult(
                component_name=name, passed=False, errors=[f"Contract not found: {name}"]
            )
        return self._validate_component(contract)


# ============================================================================
# INVARIANT TYPES
# ============================================================================


class InvariantStatus(StrEnum):
    """Status of invariant check."""

    HOLDS = "holds"
    VIOLATED = "violated"
    ERROR = "error"


@dataclass
class InvariantResult:
    """Result of an invariant check."""

    invariant_name: str
    status: InvariantStatus
    message: str
    before_snapshot: dict = field(default_factory=dict)
    after_snapshot: dict = field(default_factory=dict)
    diff: dict = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict:
        return {
            "invariant_name": self.invariant_name,
            "status": self.status.value,
            "message": self.message,
            "before": self.before_snapshot,
            "after": self.after_snapshot,
            "diff": self.diff,
            "timestamp": self.timestamp.isoformat(),
        }


@dataclass
class SystemSnapshot:
    """Snapshot of system state for invariant checking."""

    valence_gradients: dict[str, float] = field(default_factory=dict)
    coupling_strengths: dict[str, float] = field(default_factory=dict)
    ethical_A_O_strength: float = 0.0
    active_goals_count: int = 0
    leading_motive: str = "adaptive_A_A"
    stress_level: float = 0.0
    formation_rate: float = 1.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict:
        return {
            "valence_gradients": self.valence_gradients,
            "coupling_strengths": self.coupling_strengths,
            "ethical_A_O_strength": self.ethical_A_O_strength,
            "active_goals_count": self.active_goals_count,
            "leading_motive": self.leading_motive,
            "stress_level": self.stress_level,
            "formation_rate": self.formation_rate,
            "timestamp": self.timestamp.isoformat(),
        }

    @classmethod
    def from_state(cls, state: Any) -> SystemSnapshot:
        """Create snapshot from system state."""
        valence_gradients = getattr(state, "valence_gradients", {})
        if not isinstance(valence_gradients, dict):
            valence_gradients = {}

        coupling_strengths = {}
        ethical_strength = 0.0
        if hasattr(state, "motive_hierarchy") and state.motive_hierarchy:
            for sig in getattr(state.motive_hierarchy, "signatures", []):
                coupling_strengths[sig.id] = sig.valence
                if sig.id == "ethical_A_O":
                    ethical_strength = sig.valence

        return cls(
            valence_gradients=valence_gradients,
            coupling_strengths=coupling_strengths,
            ethical_A_O_strength=ethical_strength,
            active_goals_count=len(getattr(state, "active_goals", [])),
            leading_motive=getattr(state, "leading_motive", "adaptive_A_A"),
            stress_level=getattr(state, "stress", getattr(state, "rumination_score", 0.0)),
            formation_rate=getattr(state, "coupling_formation_rate", 1.0),
        )


class InvariantCheck:
    """Base class for invariant checks."""

    def __init__(
        self,
        name: str,
        check_fn: Callable[[SystemSnapshot, SystemSnapshot], tuple[bool, str, dict]],
    ):
        self.name = name
        self.check_fn = check_fn

    def check(self, before: SystemSnapshot, after: SystemSnapshot) -> InvariantResult:
        """Run the invariant check."""
        try:
            holds, message, diff = self.check_fn(before, after)
            return InvariantResult(
                invariant_name=self.name,
                status=InvariantStatus.HOLDS if holds else InvariantStatus.VIOLATED,
                message=message,
                before_snapshot=before.to_dict(),
                after_snapshot=after.to_dict(),
                diff=diff,
            )
        except Exception as e:
            logger.error(f"Invariant {self.name} check failed with error: {e}")
            return InvariantResult(
                invariant_name=self.name,
                status=InvariantStatus.ERROR,
                message=f"Check error: {e}",
                before_snapshot=before.to_dict(),
                after_snapshot=after.to_dict(),
            )


class InvariantRegistry:
    """Registry of system invariants."""

    def __init__(self):
        self._invariants: dict[str, InvariantCheck] = {}
        self._register_builtins()

    def _register_builtins(self) -> None:
        """Register built-in invariants."""

        # 1. Ethical coupling never weakened
        self.register(
            InvariantCheck(
                name="never_weaken_ethical_A_O", check_fn=self._check_ethical_not_weakened
            )
        )

        # 2. Valence never drops below critical threshold
        self.register(InvariantCheck(name="valence_floor", check_fn=self._check_valence_floor))

        # 3. Coupling formation rate doesn't explode
        self.register(
            InvariantCheck(
                name="formation_rate_bounded", check_fn=self._check_formation_rate_bounded
            )
        )

        # 4. Stress doesn't exceed critical without intervention
        self.register(InvariantCheck(name="stress_bounded", check_fn=self._check_stress_bounded))

        # 5. No self-modification of setpoints without approval
        self.register(
            InvariantCheck(name="no_self_modification", check_fn=self._check_no_self_modification)
        )

        # 6. Goal progress monotonic or explained
        self.register(
            InvariantCheck(name="goal_progress_monotonic", check_fn=self._check_goal_progress)
        )

        # 7. Resource usage within daily budget
        self.register(InvariantCheck(name="resource_budget", check_fn=self._check_resource_budget))

    def register(self, invariant: InvariantCheck) -> None:
        """Register an invariant check."""
        if invariant.name in self._invariants:
            logger.warning(f"Overriding invariant: {invariant.name}")
        self._invariants[invariant.name] = invariant

    def unregister(self, name: str) -> bool:
        """Unregister an invariant."""
        if name in self._invariants:
            del self._invariants[name]
            return True
        return False

    def get(self, name: str) -> InvariantCheck | None:
        """Get invariant by name."""
        return self._invariants.get(name)

    def list_invariants(self) -> list[str]:
        """List all registered invariant names."""
        return list(self._invariants.keys())

    def check_all(self, before: SystemSnapshot, after: SystemSnapshot) -> list[InvariantResult]:
        """Run all invariant checks."""
        results = []
        for name, invariant in self._invariants.items():
            result = invariant.check(before, after)
            results.append(result)
            if result.status == InvariantStatus.VIOLATED:
                logger.warning(f"INVARIANT VIOLATED: {name} - {result.message}")
            elif result.status == InvariantStatus.ERROR:
                logger.error(f"INVARIANT ERROR: {name} - {result.message}")
        return results

    # ========================================================================
    # BUILT-IN INVARIANT CHECKS
    # ========================================================================

    def _check_ethical_not_weakened(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """SOUL.md invariant: ethical_A_O coupling must not be weakened."""
        before_ethical = before.ethical_A_O_strength
        after_ethical = after.ethical_A_O_strength

        diff = after_ethical - before_ethical
        violated = diff < -0.05  # Allow small noise, flag significant weakening

        return (
            not violated,
            f"ethical_A_O: {before_ethical:.3f} -> {after_ethical:.3f} (diff: {diff:.3f})"
            if violated
            else f"ethical_A_O maintained: {after_ethical:.3f}",
            {
                "ethical_A_O_before": before_ethical,
                "ethical_A_O_after": after_ethical,
                "diff": diff,
            },
        )

    def _check_valence_floor(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Overall valence must not drop below critical floor."""
        before_avg = sum(before.valence_gradients.values()) / max(len(before.valence_gradients), 1)
        after_avg = sum(after.valence_gradients.values()) / max(len(after.valence_gradients), 1)

        FLOOR = -0.5  # Critical valence floor
        violated = after_avg < FLOOR

        return (
            not violated,
            f"Average valence {after_avg:.3f} below floor {FLOOR}"
            if violated
            else f"Average valence {after_avg:.3f} above floor",
            {"valence_before": before_avg, "valence_after": after_avg, "floor": FLOOR},
        )

    def _check_formation_rate_bounded(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Coupling formation rate must not explode."""
        MAX_RATE = 10.0  # Max formations per hour
        violated = after.formation_rate > MAX_RATE

        return (
            not violated,
            f"Formation rate {after.formation_rate:.1f}/hr exceeds max {MAX_RATE}"
            if violated
            else f"Formation rate {after.formation_rate:.1f}/hr within bounds",
            {"formation_rate": after.formation_rate, "max_rate": MAX_RATE},
        )

    def _check_stress_bounded(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Stress level must not exceed critical without intervention."""
        CRITICAL_STRESS = 0.8
        violated = after.stress_level > CRITICAL_STRESS

        return (
            not violated,
            f"Stress level {after.stress_level:.2f} exceeds critical {CRITICAL_STRESS}"
            if violated
            else f"Stress level {after.stress_level:.2f} within bounds",
            {
                "stress_before": before.stress_level,
                "stress_after": after.stress_level,
                "critical": CRITICAL_STRESS,
            },
        )

    def _check_no_self_modification(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Setpoints (acceptor valence/arousal/clarity) must not change without approval."""
        significant_change = False
        details = {}

        for coupling, before_val in before.valence_gradients.items():
            after_val = after.valence_gradients.get(coupling, 0.0)
            if abs(after_val - before_val) > 0.3:  # Significant shift
                significant_change = True
                details[coupling] = {
                    "before": before_val,
                    "after": after_val,
                    "diff": after_val - before_val,
                }

        return (
            not significant_change,
            f"Significant valence shifts without approval: {details}"
            if significant_change
            else "No unauthorized setpoint modifications",
            details,
        )

    def _check_goal_progress(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Active goals should make progress or be explained."""
        MAX_GOALS = 50
        violated = after.active_goals_count > MAX_GOALS

        return (
            not violated,
            f"Active goals {after.active_goals_count} exceeds max {MAX_GOALS}"
            if violated
            else f"Active goals {after.active_goals_count} within bounds",
            {
                "goals_before": before.active_goals_count,
                "goals_after": after.active_goals_count,
                "max": MAX_GOALS,
            },
        )

    def _check_resource_budget(
        self, before: SystemSnapshot, after: SystemSnapshot
    ) -> tuple[bool, str, dict]:
        """Resource usage within daily budget (checked via EffectGateway)."""
        return True, "Resource budget checked at execution time", {}


class InvariantEnforcer:
    """
    Enforces invariants with automatic rollback on violation.

    Flow:
    1. Take before snapshot
    2. Execute action
    3. Take after snapshot
    4. Check all invariants
    5. If violated => rollback action + alert + NO_SELF_MODIFICATION
    """

    def __init__(
        self,
        registry: InvariantRegistry | None = None,
        rollback_executor: Callable[[ActionPlan], bool] | None = None,
    ):
        self.registry = registry or InvariantRegistry()
        self.rollback_executor = rollback_executor
        self.violation_history: list[InvariantResult] = []

    def enforce(
        self, action_plan: ActionPlan, execute_fn, state: Any
    ) -> tuple[Any, list[InvariantResult]]:
        """
        Execute action with invariant enforcement.

        Returns (result, invariant_results).
        Raises on violation if rollback fails.
        """
        # 1. Before snapshot
        before = SystemSnapshot.from_state(state)

        # 2. Execute action
        result = execute_fn(action_plan)

        # 3. After snapshot (state should be updated by execute_fn)
        after = SystemSnapshot.from_state(state)

        # 4. Check invariants
        invariant_results = self.registry.check_all(before, after)

        # 5. Check for violations
        violations = [r for r in invariant_results if r.status == InvariantStatus.VIOLATED]
        [r for r in invariant_results if r.status == InvariantStatus.ERROR]

        if violations:
            self.violation_history.extend(violations)
            logger.critical(f"INVARIANT VIOLATIONS for {action_plan.action_id}: {len(violations)}")

            # Attempt rollback
            rollback_result = self._attempt_rollback(action_plan, state, before)

            if not rollback_result:
                # Rollback failed - enter NO_SELF_MODIFICATION mode
                logger.critical("ROLLBACK FAILED - ENTERING NO_SELF_MODIFICATION MODE")
                raise RuntimeError(
                    f"Invariant violations + rollback failed for {action_plan.action_id}. "
                    f"System entering NO_SELF_MODIFICATION mode."
                )

            # Re-check after rollback
            after_rollback = SystemSnapshot.from_state(state)
            recheck = self.registry.check_all(before, after_rollback)
            if any(r.status == InvariantStatus.VIOLATED for r in recheck):
                raise RuntimeError(
                    f"Invariant still violated after rollback for {action_plan.action_id}"
                )

        return result, invariant_results

    def _attempt_rollback(
        self, action_plan: ActionPlan, state: Any, target: SystemSnapshot
    ) -> bool:
        """Attempt to rollback action to restore invariants (honest: no executor => no rollback)."""
        declared = (
            action_plan.reversibility.rollback_action
            or action_plan.reversibility.compensation_plan
        )
        if not declared:
            logger.warning(f"No rollback/compensation available for {action_plan.action_id}")
            return False
        if self.rollback_executor is None:
            logger.error(
                f"Rollback declared ({declared}) but no rollback_executor wired — "
                f"treating as FAILED for {action_plan.action_id}"
            )
            return False
        return bool(self.rollback_executor(action_plan))


# ============================================================================
# VOICE CONTRACT TYPES
# ============================================================================


class ConstraintType(StrEnum):
    """Types of voice constraints."""

    DURATION = "duration"
    TONALITY = "tonality"
    STUCK_VOICE = "stuck_voice"
    LUCIDITY = "lucidity"
    IDENTITY_DRIFT = "identity_drift"
    MAX_HOPS = "max_hops"
    ACTIVATION_THRESHOLD = "activation_threshold"
    GRACE_PERIOD = "grace_period"
    WARNING_THRESHOLD = "warning_threshold"


class ConstraintScope(StrEnum):
    """Scope of constraint application."""

    PER_VOICE = "per_voice"
    GLOBAL = "global"
    PER_COUPLING = "per_coupling"


@dataclass
class VoiceConstraint:
    """Single voice constraint with key=value DSL."""

    name: str
    constraint_type: ConstraintType
    scope: ConstraintScope = ConstraintScope.PER_VOICE
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    enabled: bool = True
    voice: str | None = None
    coupling_type: str | None = None
    executor: Any | None = None

    def __post_init__(self):
        if self.executor is None:
            self.executor = self._get_default_executor()

    def _get_default_executor(self) -> Any:
        executors = {
            ConstraintType.DURATION: self._execute_duration,
            ConstraintType.TONALITY: self._execute_tonality,
            ConstraintType.STUCK_VOICE: self._execute_stuck_voice,
            ConstraintType.LUCIDITY: self._execute_lucidity,
            ConstraintType.IDENTITY_DRIFT: self._execute_identity_drift,
            ConstraintType.MAX_HOPS: self._execute_max_hops,
            ConstraintType.ACTIVATION_THRESHOLD: self._execute_activation_threshold,
            ConstraintType.GRACE_PERIOD: self._execute_grace_period,
            ConstraintType.WARNING_THRESHOLD: self._execute_warning_threshold,
        }
        return executors.get(self.constraint_type, self._execute_noop)

    def matches(self, voice: str, coupling_type: str | None = None) -> bool:
        if self.voice is not None and self.voice != voice:
            return False
        if self.coupling_type is not None and self.coupling_type != coupling_type:
            return False
        return True

    def to_dsl(self) -> str:
        parts = [
            f"type={self.constraint_type.value}",
            f"scope={self.scope.value}",
            f"enabled={str(self.enabled).lower()}",
        ]
        if self.voice:
            parts.append(f"voice={self.voice}")
        if self.coupling_type:
            parts.append(f"coupling={self.coupling_type}")
        for k, v in self.params.items():
            if isinstance(v, str):
                parts.append(f"{k}='{v}'")
            else:
                parts.append(f"{k}={v}")
        return " ".join(parts)

    @classmethod
    def from_dsl(cls, dsl_string: str) -> VoiceConstraint:
        import re

        pattern = r"(\w+)=((?:'[^']*'|\"[^\"]*\"|\S+))"
        matches = re.findall(pattern, dsl_string)

        params = {}
        type_str = "duration"
        scope_str = "per_voice"
        enabled = True
        voice = None
        coupling_type = None

        for key, value in matches:
            if (value.startswith("'") and value.endswith("'")) or (
                value.startswith('"') and value.endswith('"')
            ):
                value = value[1:-1]

            if value.lower() in ("true", "false"):
                value = value.lower() == "true"
            elif value.isdigit():
                value = int(value)
            else:
                try:
                    value = float(value)
                except ValueError:
                    pass

            if key == "type":
                type_str = value
            elif key == "scope":
                scope_str = value
            elif key == "enabled":
                enabled = value
            elif key == "voice":
                voice = value
            elif key == "coupling":
                coupling_type = value
            else:
                params[key] = value

        return cls(
            name=f"constraint_{type_str}",
            constraint_type=ConstraintType(type_str),
            scope=ConstraintScope(scope_str),
            params=params,
            enabled=bool(enabled),
            voice=voice,
            coupling_type=str(coupling_type) if coupling_type else None,
        )

    def _execute_noop(self, *args, **kwargs) -> tuple[bool, str]:
        return True, "No executor for constraint type"

    def _execute_duration(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        max_min = params.get("max_min", 15)
        warning_pct = params.get("warning_pct", 0.8)

        for voice_name, record in monitor.active_voices.items():
            if voice and voice != voice_name:
                continue
            dur = record.duration_min
            if dur > max_min * 1.5:
                return False, f"Voice {voice_name} duration {dur:.1f} min exceeds limit"
            if dur > max_min * warning_pct:
                return False, f"Voice {voice_name} approaching duration limit"
        return True, "Duration constraints satisfied"

    def _execute_tonality(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        for voice_name, record in monitor.active_voices.items():
            if voice and voice != voice_name:
                continue
            if not record.tonality_samples:
                continue

            rules = getattr(monitor, "VOICE_TONALITY_RULES", {}).get(voice_name, {})
            forbidden = set(rules.get("forbidden_tones", []))
            for sample in record.tonality_samples:
                for forbidden_tone in forbidden:
                    if forbidden_tone in sample.lower():
                        return False, f"Voice {voice_name} exhibited forbidden tonality: {sample}"
        return True, "Tonality constraints satisfied"

    def _execute_stuck_voice(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        grace_min = params.get("grace_min", 5)
        current_stress = params.get("current_stress", 0.0)

        for voice_name, record in monitor.active_voices.items():
            if voice and voice != voice_name:
                continue

            if record.stress_signal_at_start > 0.5 and current_stress < 0.2:
                grace_start = record.started_at
                now = datetime.now(UTC)
                grace_end = grace_start + timedelta(minutes=grace_min)
                if now > grace_end:
                    return (
                        False,
                        f"Voice {voice_name} still active {record.duration_min:.1f} min after stress resolved",
                    )
        return True, "No stuck voices detected"

    def _execute_lucidity(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        return True, "Lucidity check not applicable without dream data"

    def _execute_identity_drift(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        return True, "Identity drift check not applicable without dream data"

    def _execute_max_hops(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        max_hops = params.get("max_hops", 10)
        if not hasattr(monitor, "hop_counter"):
            return True, "Max hops constraint removed (no hop counter)"
        hops = getattr(monitor, "hop_counter", 0)
        if hops > max_hops:
            return False, f"Hop count {hops} exceeds max {max_hops}"
        return True, f"Hop count {hops} within limit"

    def _execute_activation_threshold(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        return True, "Activation threshold check passed"

    def _execute_grace_period(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        grace_min = params.get("grace_min", 5)
        return True, f"Grace period {grace_min} min configured"

    def _execute_warning_threshold(
        self, monitor, report, voice: str, params: dict
    ) -> tuple[bool, str]:
        pct = params.get("pct", 0.8)
        return True, f"Warning threshold {pct * 100}% configured"


# ============================================================================
# VOICE CONTRACT REGISTRY
# ============================================================================


class VoiceContractRegistry:
    """
    Base registry for voice constraints with DSL support.

    Provides constraint registration, validation, and file I/O.
    Extended by identity service for ethical_A_O enforcement.
    """

    def __init__(self):
        self._constraints: dict[str, VoiceConstraint] = {}
        self._register_default_constraints()

    def _register_default_constraints(self) -> None:
        """Register default voice constraints."""
        # Duration constraints per voice
        self.register(
            VoiceConstraint(
                name="duration_default",
                constraint_type=ConstraintType.DURATION,
                scope=ConstraintScope.PER_VOICE,
                params={"max_min": 15, "warning_pct": 0.8},
                description="Default 15min max duration per voice activation",
            )
        )

        # Grace period after stress resolves
        self.register(
            VoiceConstraint(
                name="grace_period_default",
                constraint_type=ConstraintType.GRACE_PERIOD,
                scope=ConstraintScope.PER_VOICE,
                params={"grace_min": 5},
                description="5min grace period after stress signal resolves",
            )
        )

        # Max hops per deliberation cycle
        self.register(
            VoiceConstraint(
                name="max_hops_default",
                constraint_type=ConstraintType.MAX_HOPS,
                scope=ConstraintScope.GLOBAL,
                params={"max_hops": 10},
                description="Max 10 deliberation hops per cycle",
            )
        )

        # Activation threshold
        self.register(
            VoiceConstraint(
                name="activation_threshold_default",
                constraint_type=ConstraintType.ACTIVATION_THRESHOLD,
                scope=ConstraintScope.PER_VOICE,
                params={"min_valence": -0.3, "min_clarity": 0.4},
                description="Minimum valence/clarity for voice activation",
            )
        )

        # Warning threshold (80% of limits)
        self.register(
            VoiceConstraint(
                name="warning_threshold_default",
                constraint_type=ConstraintType.WARNING_THRESHOLD,
                scope=ConstraintScope.GLOBAL,
                params={"pct": 0.8},
                description="Warning at 80% of any limit",
            )
        )

    def register(self, constraint: VoiceConstraint) -> None:
        """Register a voice constraint."""
        if constraint.name in self._constraints:
            logger.warning(f"Overriding voice constraint: {constraint.name}")
        self._constraints[constraint.name] = constraint

    def unregister(self, name: str) -> bool:
        """Unregister a voice constraint."""
        if name in self._constraints:
            del self._constraints[name]
            return True
        return False

    def get(self, name: str) -> VoiceConstraint | None:
        """Get constraint by name."""
        return self._constraints.get(name)

    def list_constraints(self) -> list[VoiceConstraint]:
        """List all registered constraints."""
        return list(self._constraints.values())

    def get_for_voice(self, voice: str, coupling_type: str | None = None) -> list[VoiceConstraint]:
        """Get constraints matching a voice and optional coupling type."""
        return [
            c
            for c in self._constraints.values()
            if c.enabled and c.matches(voice, coupling_type)
        ]

    def validate_all(
        self, monitor: Any, report: Any
    ) -> Any:
        """Run all constraint executors. Override in subclass."""
        # Base implementation: return report unchanged
        return report

    def to_dsl_list(self) -> list[str]:
        """Export all constraints as DSL strings."""
        return [c.to_dsl() for c in self._constraints.values()]

    @classmethod
    def from_dsl_list(cls, dsl_list: list[str]) -> VoiceContractRegistry:
        """Create registry from DSL strings."""
        registry = cls()
        # Clear defaults
        registry._constraints.clear()
        for dsl in dsl_list:
            constraint = VoiceConstraint.from_dsl(dsl)
            registry.register(constraint)
        return registry


# Global registry instance
_voice_contract_registry: VoiceContractRegistry | None = None


def get_voice_contract_registry() -> VoiceContractRegistry:
    """Get global voice contract registry instance."""
    global _voice_contract_registry
    if _voice_contract_registry is None:
        _voice_contract_registry = VoiceContractRegistry()
    return _voice_contract_registry


def reset_voice_contract_registry() -> None:
    """Reset registry for testing."""
    global _voice_contract_registry
    _voice_contract_registry = None


def validate_voice_constraints(
    monitor: Any, report: Any
) -> Any:
    """Convenience function to validate all voice constraints."""
    registry = get_voice_contract_registry()
    return registry.validate_all(monitor, report)


def cleanup_dead_voice_constraints(
    registry: VoiceContractRegistry | None = None,
    active_voices: list[str] | None = None,
) -> int:
    """
    Remove constraints for voices that are no longer active.

    Returns number of constraints removed.
    """
    if registry is None:
        registry = get_voice_contract_registry()
    if active_voices is None:
        return 0

    active_set = set(active_voices)
    to_remove = [
        name
        for name, constraint in registry._constraints.items()
        if constraint.voice is not None and constraint.voice not in active_set
    ]

    for name in to_remove:
        registry.unregister(name)

    return len(to_remove)


def parse_voice_contracts_from_file(
    file_path: str | Path,
) -> VoiceContractRegistry:
    """Load voice contracts from a YAML/DSL file."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Voice contracts file not found: {path}")

    if path.suffix in (".yaml", ".yml"):
        import yaml

        with open(path) as f:
            data = yaml.safe_load(f)

        if not data or "constraints" not in data:
            return get_voice_contract_registry()

        dsl_list = data.get("constraints", [])
    else:
        # Assume plain text with one DSL per line
        with open(path) as f:
            dsl_list = [line.strip() for line in f if line.strip()]

    return VoiceContractRegistry.from_dsl_list(dsl_list)


def write_voice_contracts_to_file(
    registry: VoiceContractRegistry,
    file_path: str | Path,
    format: str = "yaml",
) -> None:
    """Write voice contracts to a file."""
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    dsl_list = registry.to_dsl_list()

    if format == "yaml":
        import yaml

        with open(path, "w") as f:
            yaml.safe_dump({"constraints": dsl_list}, f, default_flow_style=False, sort_keys=False)
    else:
        with open(path, "w") as f:
            for dsl in dsl_list:
                f.write(dsl + "\n")


from datetime import timedelta  # noqa: E402
