#!/usr/bin/env python3
"""
Invariants — Execution of system invariants with snapshots.

Invariants are executable checks with before/after snapshots.
Violation => alert + action rollback + NO_SELF_MODIFICATION mode.

Coupling Architecture v2 — T4.6
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from autonomy_core.governance.types import (
    ActionPlan,
    InvariantCheck,
    InvariantEnforcer,
    InvariantRegistry,
    InvariantResult,
    InvariantStatus,
    ReversibilityLevel,
    SystemSnapshot,
)

logger = logging.getLogger(__name__)


# Re-export for convenience
__all__ = [
    "InvariantStatus",
    "InvariantResult",
    "SystemSnapshot",
    "InvariantCheck",
    "InvariantRegistry",
    "InvariantEnforcer",
    "get_invariant_registry",
    "get_invariant_enforcer",
    "reset_invariant_registry",
]


# The classes are already defined in types.py and imported above


# Global instances
_invariant_registry: InvariantRegistry | None = None
_invariant_enforcer: InvariantEnforcer | None = None


def get_invariant_registry() -> InvariantRegistry:
    """Get global InvariantRegistry instance."""
    global _invariant_registry
    if _invariant_registry is None:
        _invariant_registry = InvariantRegistry()
    return _invariant_registry


def get_invariant_enforcer(registry: InvariantRegistry | None = None) -> InvariantEnforcer:
    """Get global InvariantEnforcer instance."""
    global _invariant_enforcer
    if _invariant_enforcer is None:
        _invariant_enforcer = InvariantEnforcer(registry or get_invariant_registry())
    return _invariant_enforcer


def reset_invariant_registry() -> None:
    """Reset for testing."""
    global _invariant_registry, _invariant_enforcer
    _invariant_registry = None
    _invariant_enforcer = None