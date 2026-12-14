#!/usr/bin/env python3
"""
Component Contract Validator — Validates component contracts at startup.

Coupling Architecture v2 — T5.1
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from autonomy_core.governance.types import (
    ComponentContract,
    ComponentInterface,
    ComponentValidationResult,
    ComponentContractRegistry,
    ComponentContractValidator,
    ValidationResult,
)

logger = logging.getLogger(__name__)


# Re-export for convenience
__all__ = [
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
]

# Use the types from governance.types directly - they're already imported above
# The classes are re-exported from autonomy_core.governance.types


# Global instances
_component_registry: ComponentContractRegistry | None = None
_component_validator: ComponentContractValidator | None = None


def get_component_registry(contracts_dir: str | Path | None = None) -> ComponentContractRegistry:
    """Get global ComponentContractRegistry instance."""
    global _component_registry
    if _component_registry is None:
        _component_registry = ComponentContractRegistry(contracts_dir)
    return _component_registry


def get_component_validator(
    registry: ComponentContractRegistry | None = None,
    component_instances: dict[str, Any] | None = None,
) -> ComponentContractValidator:
    """Get global ComponentContractValidator instance."""
    global _component_validator
    if _component_validator is None:
        _component_validator = ComponentContractValidator(
            registry or get_component_registry(), component_instances
        )
    return _component_validator


def reset_component_registry() -> None:
    """Reset for testing."""
    global _component_registry, _component_validator
    _component_registry = None
    _component_validator = None


def validate_all_components(component_instances: dict[str, Any] | None = None) -> ValidationResult:
    """Convenience function to validate all components."""
    validator = get_component_validator(component_instances=component_instances)
    return validator.validate_all()