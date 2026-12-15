#!/usr/bin/env python3
"""Phase 4.10 — ToolRegistry public import path (plan §4.10.1).

The implementation lives in ``autonomy_core.governance.tool_registry``: the
registry has been part of the governance stack since the Phase 2/3 port and
is wired into ``GovernanceEngine``, ``ThreeFilter`` and ``ContractValidator``.
This module is a THIN RE-EXPORT so downstream consumers (EffectGateway §4.9,
Tick ACTIVATE §4.15) can use the import path named in the migration plan
without a second, divergent ToolRegistry — G1 §8 keeps
``config/policies/tools.yaml`` the single policy source for all of them.

Do not add logic here; extend ``governance.tool_registry`` instead.
"""

from autonomy_core.governance.tool_registry import (
    REVERSIBILITY_CLASS_MAP,
    SANDBOX_CLASS_MAP,
    ToolRegistry,
    get_tool_registry,
    reset_tool_registry,
    reversibility_class,
    sandbox_class,
    validate_params,
)
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    GateCheckResult,
    GateResult,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ToolSpec,
)

__all__ = [
    "REVERSIBILITY_CLASS_MAP",
    "SANDBOX_CLASS_MAP",
    "ActionPlan",
    "ActionType",
    "Effect",
    "EffectType",
    "GateCheckResult",
    "GateResult",
    "ResourceCost",
    "ReversibilityLevel",
    "ReversibilitySpec",
    "SandboxMode",
    "SandboxSpec",
    "ToolRegistry",
    "ToolSpec",
    "get_tool_registry",
    "reset_tool_registry",
    "reversibility_class",
    "sandbox_class",
    "validate_params",
]
