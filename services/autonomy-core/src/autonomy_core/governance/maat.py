#!/usr/bin/env python3
"""
MAAT Integration — Governance stack integration helpers.

Provides integration helpers for governance:
- ThreeFilter + ContractValidator + InvariantEnforcer integration
- Default governance setup for autonomy-core

Coupling Architecture v2 — T4.4
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

from autonomy_core.governance.three_filter import ThreeFilter, get_three_filter
from autonomy_core.governance.contract_validator import ContractValidator, get_contract_validator
from autonomy_core.governance.invariants import (
    InvariantRegistry,
    InvariantEnforcer,
    get_invariant_registry,
    get_invariant_enforcer,
)
from autonomy_core.governance.component_contract import (
    ComponentContractRegistry,
    ComponentContractValidator,
    get_component_registry,
    get_component_validator,
)

logger = logging.getLogger(__name__)


@dataclass
class GovernanceConfig:
    """Configuration for governance stack."""

    enable_three_filter: bool = True
    enable_contract_validation: bool = True
    enable_invariants: bool = True
    enable_component_contracts: bool = True
    contracts_dir: str | None = None


class MaatGovernance:
    """
    MAAT Governance Stack — Complete contract governance integration.

    Combines:
    - ThreeFilter: Carroll → Sheckley-1 → Sheckley-2 pre-execution gate
    - ContractValidator: Fail-closed contract validation
    - InvariantEnforcer: Runtime invariant enforcement
    - ComponentContractValidator: Component contract validation
    """

    def __init__(self, config: GovernanceConfig | None = None):
        self.config = config or GovernanceConfig()
        self._initialized = False

        # Core components
        self._three_filter: ThreeFilter | None = None
        self._contract_validator: ContractValidator | None = None
        self._invariant_registry: InvariantRegistry | None = None
        self._invariant_enforcer: InvariantEnforcer | None = None
        self._component_registry: ComponentContractRegistry | None = None
        self._component_validator: ComponentContractValidator | None = None

    def initialize(self, tool_registry: Any | None = None) -> None:
        """Initialize all governance components."""
        if self._initialized:
            return

        logger.info("Initializing MAAT Governance stack...")

        # 1. ThreeFilter
        if self.config.enable_three_filter:
            self._three_filter = ThreeFilter(tool_registry)
            logger.info("ThreeFilter initialized")

        # 2. Contract Validator
        if self.config.enable_contract_validation:
            self._contract_validator = ContractValidator(tool_registry)
            logger.info("ContractValidator initialized")

        # 3. Invariant Registry & Enforcer
        if self.config.enable_invariants:
            self._invariant_registry = InvariantRegistry()
            self._invariant_enforcer = InvariantEnforcer(registry=self._invariant_registry)
            logger.info("InvariantRegistry and InvariantEnforcer initialized")

        # 4. Component Contract Registry & Validator
        if self.config.enable_component_contracts:
            self._component_registry = ComponentContractRegistry(
                contracts_dir=self.config.contracts_dir
            )
            self._component_validator = ComponentContractValidator(
                registry=self._component_registry
            )
            logger.info("ComponentContractRegistry and ComponentContractValidator initialized")

        self._initialized = True
        logger.info("MAAT Governance stack initialized successfully")

    def run_three_filter(self, action_plan: Any) -> Any:
        """Run ThreeFilter on action plan."""
        if not self._three_filter:
            raise RuntimeError("ThreeFilter not initialized")
        return self._three_filter.evaluate(action_plan)

    def validate_contract(self, action_plan: Any) -> Any:
        """Validate an action plan against all contracts."""
        if not self._contract_validator:
            raise RuntimeError("ContractValidator not initialized")
        return self._contract_validator.validate(action_plan)

    def check_invariants(self, before: Any, after: Any) -> list:
        """Check all invariants between before/after snapshots."""
        if not self._invariant_registry:
            raise RuntimeError("InvariantRegistry not initialized")
        return self._invariant_registry.check_all(before, after)

    def enforce_invariants(self, action_plan: Any, execute_fn: Callable, state: Any):
        """Execute action with invariant enforcement."""
        if not self._invariant_enforcer:
            raise RuntimeError("InvariantEnforcer not initialized")
        return self._invariant_enforcer.enforce(action_plan, execute_fn, state)

    def validate_components(self, component_instances: dict[str, Any] | None = None) -> Any:
        """Validate all component contracts."""
        if not self._component_validator:
            raise RuntimeError("ComponentContractValidator not initialized")
        return self._component_validator.validate_all()

    def get_three_filter(self) -> ThreeFilter:
        if not self._three_filter:
            raise RuntimeError("ThreeFilter not initialized")
        return self._three_filter

    def get_contract_validator(self) -> ContractValidator:
        if not self._contract_validator:
            raise RuntimeError("ContractValidator not initialized")
        return self._contract_validator

    def get_invariant_enforcer(self) -> InvariantEnforcer:
        if not self._invariant_enforcer:
            raise RuntimeError("InvariantEnforcer not initialized")
        return self._invariant_enforcer

    def get_component_validator(self) -> ComponentContractValidator:
        if not self._component_validator:
            raise RuntimeError("ComponentContractValidator not initialized")
        return self._component_validator

    def setup_autonomy_core(self, core: Any, tool_registry: Any | None = None) -> None:
        """Wire governance stack into autonomy-core."""
        if not self._initialized:
            self.initialize(tool_registry)

        core.three_filter = self._three_filter
        core.contract_validator = self._contract_validator
        core.invariant_enforcer = self._invariant_enforcer
        core.component_registry = self._component_registry
        core.component_validator = self._component_validator

        logger.info("MAAT Governance wired into autonomy-core")


# Convenience functions
_default_governance: MaatGovernance | None = None


def get_maat_governance(config: GovernanceConfig | None = None) -> MaatGovernance:
    """Get global MaatGovernance instance."""
    global _default_governance
    if _default_governance is None:
        _default_governance = MaatGovernance(config)
    return _default_governance


def reset_maat_governance() -> None:
    """Reset for testing."""
    global _default_governance
    _default_governance = None


def create_default_governance() -> MaatGovernance:
    """Create governance with default config."""
    return MaatGovernance(GovernanceConfig())


def create_production_governance(
    contracts_dir: str | None = None, tool_registry: Any | None = None
) -> MaatGovernance:
    """Create governance for production use."""
    config = GovernanceConfig(
        contracts_dir=contracts_dir,
        enable_three_filter=True,
        enable_contract_validation=True,
        enable_invariants=True,
        enable_component_contracts=True,
    )
    governance = MaatGovernance(config)
    governance.initialize(tool_registry)
    return governance


def setup_governance_in_core(core: Any, tool_registry: Any | None = None) -> None:
    """Set up governance in autonomy-core (legacy interface)."""
    governance = get_maat_governance()
    governance.setup_autonomy_core(core, tool_registry)