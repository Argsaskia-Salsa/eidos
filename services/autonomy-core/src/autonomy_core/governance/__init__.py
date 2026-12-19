"""
Governance Module — Coupling Architecture v2 ported to eidos autonomy-core

Exports:
- ThreeFilter: Carroll → Sheckley-1 → Sheckley-2 governance
- ContractValidator: Fail-closed contract validation
- ComponentContract: Component-level contracts with validation
- InvariantRegistry/InvariantEnforcer: Invariant execution with snapshots
- ToolRegistry: Tool specifications with coupling gates
- VoiceContract: Voice-level constraints with DSL
- MAAT: Governance stack integration
- GovernanceEngine: Main governance engine
"""

from .types import (
    # ThreeFilter types
    FilterVerdict,
    FilterResult,
    ThreeFilterResult,
    # Coupling gate types (Phase 4.10)
    GateCheckResult,
    GateResult,
    # Tool Registry types
    EffectType,
    Effect,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ActionPlan,
    ToolSpec,
    # Contract Validator types
    CheckStatus,
    CheckResult,
    ContractValidationResult,
    ContractViolationError,
    # Component Contract types
    ComponentInterface,
    ComponentContract,
    ComponentValidationResult,
    ValidationResult,
    # Invariant types
    InvariantStatus,
    InvariantResult,
    SystemSnapshot,
    # Voice Contract types
    ConstraintType,
    ConstraintScope,
    VoiceConstraint,
    VoiceContractRegistry,
    get_voice_contract_registry,
    reset_voice_contract_registry,
    validate_voice_constraints,
    cleanup_dead_voice_constraints,
    parse_voice_contracts_from_file,
    write_voice_contracts_to_file,
)
from .invariants import InvariantCheck, InvariantRegistry, InvariantEnforcer
from .voice_contract import (
    DEFAULT_PROTECTED_CONSTRAINTS,
    ETHICAL_MIN_COUPLING_STRENGTH,
    PROTECTED_COUPLINGS,
    VOICE_INVARIANT_NAME,
    EthicalFloorSpec,
    FloorWeakeningError,
    TacticalBoundsSpec,
    VoiceContract,
    VoiceContractSet,
    check_tactical_bounds,
    ensure_default_voice_contracts,
    evaluate_ethical_floor,
    get_voice_contract_set,
    register_voice_invariant,
    reset_voice_contract_set,
)

from .carroll_filter import CarrollFilter
from .sheckley1_filter import Sheckley1Filter
from .sheckley2_filter import Sheckley2Filter
from .three_filter import ThreeFilter, get_three_filter, reset_three_filter
from .contract_validator import ContractValidator, get_contract_validator, reset_contract_validator
from .action_contract import (
    BUILTIN_BASE_CHECKS,
    ActionContract,
    ActionContractBuilder,
    ActionContractRegistry,
    build_action_contract,
    get_action_contract_builder,
    get_action_contract_registry,
    reset_action_contract_registry,
)
from .composition_validator import (
    DEFAULT_CRITICAL_INVARIANTS,
    CompositionIssue,
    CompositionIssueType,
    CompositionReport,
    CompositionSeverity,
    CompositionValidator,
    get_composition_validator,
    reset_composition_validator,
    validate_contract_composition,
)
from .component_contract import (
    ComponentContractRegistry,
    ComponentContractValidator,
    get_component_registry,
    get_component_validator,
    reset_component_registry,
    validate_all_components,
)
from .invariants import (
    get_invariant_registry,
    get_invariant_enforcer,
    reset_invariant_registry,
)
from .tool_registry import (
    REVERSIBILITY_CLASS_MAP,
    SANDBOX_CLASS_MAP,
    ToolRegistry,
    get_tool_registry,
    reset_tool_registry,
    reversibility_class,
    sandbox_class,
    validate_params,
)
from .maat import MaatGovernance, GovernanceConfig, get_maat_governance, setup_governance_in_core
from .engine import GovernanceEngine, EthicsGate, EthicsResult, FilterResultLegacy, ThreeFilterLegacy

__all__ = [
    # ThreeFilter
    "FilterVerdict",
    "FilterResult",
    "ThreeFilterResult",
    "CarrollFilter",
    "Sheckley1Filter",
    "Sheckley2Filter",
    "ThreeFilter",
    "get_three_filter",
    "reset_three_filter",
    # Contract Validator
    "CheckStatus",
    "CheckResult",
    "ContractValidationResult",
    "ContractViolationError",
    "ContractValidator",
    "get_contract_validator",
    "reset_contract_validator",
    # Action Contract (Captain Decision #2 — governance migration)
    "ActionContract",
    "ActionContractRegistry",
    "ActionContractBuilder",
    "BUILTIN_BASE_CHECKS",
    "get_action_contract_registry",
    "get_action_contract_builder",
    "reset_action_contract_registry",
    "build_action_contract",
    # Composition Validator (Captain Decision #2 — governance migration)
    "CompositionValidator",
    "CompositionIssue",
    "CompositionIssueType",
    "CompositionSeverity",
    "CompositionReport",
    "DEFAULT_CRITICAL_INVARIANTS",
    "get_composition_validator",
    "reset_composition_validator",
    "validate_contract_composition",
    # Component Contract
    "ComponentInterface",
    "ComponentContract",
    "ComponentValidationResult",
    "ValidationResult",
    "ComponentContractRegistry",
    "ComponentContractValidator",
    "get_component_registry",
    "get_component_validator",
    "reset_component_registry",
    "validate_all_components",
    # Invariants
    "InvariantStatus",
    "InvariantResult",
    "SystemSnapshot",
    "InvariantCheck",
    "InvariantRegistry",
    "InvariantEnforcer",
    "get_invariant_registry",
    "get_invariant_enforcer",
    "reset_invariant_registry",
    # Tool Registry
    "EffectType",
    "Effect",
    "ResourceCost",
    "ReversibilityLevel",
    "ReversibilitySpec",
    "SandboxMode",
    "SandboxSpec",
    "ActionPlan",
    "ToolSpec",
    "ToolRegistry",
    "get_tool_registry",
    "reset_tool_registry",
    "validate_params",
    # Coupling gate types (Phase 4.10)
    "GateCheckResult",
    "GateResult",
    "REVERSIBILITY_CLASS_MAP",
    "SANDBOX_CLASS_MAP",
    "reversibility_class",
    "sandbox_class",
    # Voice Contract
    "ConstraintType",
    "ConstraintScope",
    "VoiceConstraint",
    "VoiceContractRegistry",
    "get_voice_contract_registry",
    "reset_voice_contract_registry",
    "validate_voice_constraints",
    "cleanup_dead_voice_constraints",
    "parse_voice_contracts_from_file",
    "write_voice_contracts_to_file",
    # VoiceContract — contract-level governance (Epic 7.10)
    "VoiceContract",
    "VoiceContractSet",
    "EthicalFloorSpec",
    "TacticalBoundsSpec",
    "FloorWeakeningError",
    "ETHICAL_MIN_COUPLING_STRENGTH",
    "DEFAULT_PROTECTED_CONSTRAINTS",
    "PROTECTED_COUPLINGS",
    "VOICE_INVARIANT_NAME",
    "get_voice_contract_set",
    "reset_voice_contract_set",
    "ensure_default_voice_contracts",
    "register_voice_invariant",
    "evaluate_ethical_floor",
    "check_tactical_bounds",
    # MAAT Integration
    "MaatGovernance",
    "GovernanceConfig",
    "get_maat_governance",
    "setup_governance_in_core",
    # Governance Engine
    "GovernanceEngine",
    "EthicsGate",
    "EthicsResult",
    "FilterResultLegacy",
    "ThreeFilterLegacy",
]
