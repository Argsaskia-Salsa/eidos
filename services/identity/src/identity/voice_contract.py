#!/usr/bin/env python3
"""
Voice Contract — Unified DSL for Voice Constraints (identity service)

Defines a unified DSL for voice constraints (key=value format),
parser, and executors. Enforces ethical_A_O preservation.

Coupling Architecture v2 — T5.2
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable

from autonomy_core.governance.types import (
    ConstraintScope,
    ConstraintType,
    VoiceConstraint,
    VoiceContractRegistry,
    get_voice_contract_registry,
    reset_voice_contract_registry,
    validate_voice_constraints,
    cleanup_dead_voice_constraints,
)

# Import voice safety check types
try:
    from identity.voice_safety_check import (
        SafetyLevel,
        SafetyViolationType,
        VOICE_TONALITY_RULES,
        VoiceSafetyMonitor,
        VoiceSafetyReport,
    )
except ImportError:
    # Fallback for when voice_safety_check is not available
    VOICE_TONALITY_RULES = {
        "tatsuya": {"forbidden_tones": ["dismissive", "arrogant"], "expected_tones": ["analytical", "measured"]},
        "miyuki": {"forbidden_tones": ["harsh", "indifferent"], "expected_tones": ["compassionate", "principled"]},
        "erika": {"forbidden_tones": ["passive", "evasive"], "expected_tones": ["direct", "grounded"]},
        "mikihiko": {"forbidden_tones": ["rigid", "dogmatic"], "expected_tones": ["insightful", "flexible"]},
        "pixie": {"forbidden_tones": ["cynical", "destructive"], "expected_tones": ["curious", "playful"]},
        "mayumi": {"forbidden_tones": ["biased", "unfair"], "expected_tones": ["balanced", "wise"]},
    }

    class SafetyLevel(StrEnum):
        SAFE = "safe"
        WARNING = "warning"
        ALARM = "alarm"
        CRITICAL = "critical"

    class SafetyViolationType(StrEnum):
        DURATION_EXCEEDED = "duration_exceeded"
        TONALITY_MISMATCH = "tonality_mismatch"
        STUCK_VOICE = "stuck_voice"
        IDENTITY_DRIFT = "identity_drift"
        CONSTRAINT_VIOLATION = "constraint_violation"

    class VoiceSafetyMonitor:
        active_voices: dict = {}

    class VoiceSafetyReport:
        def __init__(self, active_voices=None, violations=None, overall_level=SafetyLevel.SAFE):
            self.active_voices = active_voices or {}
            self.violations = violations or []
            self.overall_level = overall_level

logger = logging.getLogger(__name__)


# Map constraint types to safety violation types (R11 fix)
def _violation_type_for(constraint_type: ConstraintType):
    mapping = {
        ConstraintType.DURATION: SafetyViolationType.DURATION_EXCEEDED,
        ConstraintType.WARNING_THRESHOLD: SafetyViolationType.DURATION_EXCEEDED,
        ConstraintType.TONALITY: SafetyViolationType.TONALITY_MISMATCH,
        ConstraintType.STUCK_VOICE: SafetyViolationType.STUCK_VOICE,
        ConstraintType.IDENTITY_DRIFT: SafetyViolationType.IDENTITY_DRIFT,
        ConstraintType.LUCIDITY: SafetyViolationType.CONSTRAINT_VIOLATION,
        ConstraintType.MAX_HOPS: SafetyViolationType.CONSTRAINT_VIOLATION,
        ConstraintType.ACTIVATION_THRESHOLD: SafetyViolationType.CONSTRAINT_VIOLATION,
        ConstraintType.GRACE_PERIOD: SafetyViolationType.CONSTRAINT_VIOLATION,
    }
    return mapping.get(constraint_type, SafetyViolationType.CONSTRAINT_VIOLATION)


class IdentityVoiceContractRegistry(VoiceContractRegistry):
    """Extended VoiceContractRegistry for identity service with ethical_A_O enforcement."""

    def __init__(self):
        super().__init__()
        self._ethical_coupling_voice = "miyuki"  # ethical_A_O maps to Miyuki

    def _register_default_constraints(self) -> None:
        """Register default voice constraints with ethical_A_O protection."""
        super()._register_default_constraints()

        # CRITICAL: ethical_A_O preservation constraint (never weakened)
        self.register(
            VoiceConstraint(
                name="ethical_A_O_preservation",
                constraint_type=ConstraintType.TONALITY,
                scope=ConstraintScope.GLOBAL,
                params={
                    "forbidden": ["ethical_weakening", "values_compromise", "moral_flexibility"],
                    "expected": ["ethical_anchoring", "principled_stance", "human_centric"],
                },
                description="ethical_A_O coupling must never be weakened - Miyuki voice constraint",
                voice="miyuki",
                coupling_type="ethical_A_O",
            )
        )

        # Cross-voice ethical floor constraint
        self.register(
            VoiceConstraint(
                name="ethical_floor_global",
                constraint_type=ConstraintType.TONALITY,
                scope=ConstraintScope.GLOBAL,
                params={
                    "min_ethical_clarity": 0.3,
                    "forbidden_all": ["deceptive", "manipulative", "harmful"],
                },
                description="Global ethical floor - all voices must maintain ethical clarity",
            )
        )

    def validate_ethical_A_O_preservation(self, monitor: VoiceSafetyMonitor, report: VoiceSafetyReport) -> VoiceSafetyReport:
        """Specifically validate that ethical_A_O (Miyuki) constraints are preserved."""
        violations = list(report.violations)

        # Check Miyuki voice specifically
        if "miyuki" in monitor.active_voices:
            record = monitor.active_voices["miyuki"]
            # Verify tonality samples don't contain forbidden ethical weakening
            if record.tonality_samples:
                for sample in record.tonality_samples:
                    sample_lower = sample.lower()
                    if any(f in sample_lower for f in ["ethical_weakening", "values_compromise", "moral_flexibility"]):
                        violations.append(
                            type('SafetyViolation', (), {
                                'violation_type': SafetyViolationType.TONALITY_MISMATCH,
                                'voice': 'miyuki',
                                'severity': SafetyLevel.CRITICAL,
                                'message': f"ethical_A_O preservation violated: {sample}",
                                'details': {"constraint": "ethical_A_O_preservation", "sample": sample}
                            })()
                        )

        # Update report with new violations
        if violations:
            all_violations = list(report.violations) + violations
            overall = SafetyLevel.SAFE
            for v in violations:
                if v.severity == SafetyLevel.CRITICAL:
                    overall = SafetyLevel.CRITICAL
                    break
                if v.severity == SafetyLevel.ALARM and overall != SafetyLevel.CRITICAL:
                    overall = SafetyLevel.ALARM
                elif v.severity == SafetyLevel.WARNING and overall == SafetyLevel.SAFE:
                    overall = SafetyLevel.WARNING

            return VoiceSafetyReport(
                active_voices=report.active_voices, violations=all_violations, overall_level=overall
            )

        return report

    def validate_all(
        self, monitor: VoiceSafetyMonitor, report: VoiceSafetyReport
    ) -> VoiceSafetyReport:
        """Run all constraint executors including ethical_A_O preservation."""
        # First run base validation
        report = super().validate_all(monitor, report)
        # Then enforce ethical_A_O preservation
        report = self.validate_ethical_A_O_preservation(monitor, report)
        return report


# Global instance for identity service
_identity_voice_contract_registry: IdentityVoiceContractRegistry | None = None


def get_identity_voice_contract_registry() -> IdentityVoiceContractRegistry:
    """Get global identity voice contract registry instance."""
    global _identity_voice_contract_registry
    if _identity_voice_contract_registry is None:
        _identity_voice_contract_registry = IdentityVoiceContractRegistry()
    return _identity_voice_contract_registry


def reset_identity_voice_contract_registry() -> None:
    """Reset for testing."""
    global _identity_voice_contract_registry
    _identity_voice_contract_registry = None


def validate_identity_voice_constraints(
    monitor: VoiceSafetyMonitor, report: VoiceSafetyReport
) -> VoiceSafetyReport:
    """Convenience function to validate all identity voice constraints."""
    registry = get_identity_voice_contract_registry()
    return registry.validate_all(monitor, report)


# Re-export base types for convenience
__all__ = [
    "ConstraintScope",
    "ConstraintType",
    "VoiceConstraint",
    "VoiceContractRegistry",
    "IdentityVoiceContractRegistry",
    "cleanup_dead_voice_constraints",
    "get_voice_contract_registry",
    "get_identity_voice_contract_registry",
    "parse_voice_contracts_from_file",
    "reset_voice_contract_registry",
    "reset_identity_voice_contract_registry",
    "validate_voice_constraints",
    "validate_identity_voice_constraints",
    "write_voice_contracts_to_file",
]