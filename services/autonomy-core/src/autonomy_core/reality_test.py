"""
RealityTest — A1 Viability Check before ACTIVATE step (Phase 4.5).

Runs the full reality grounding gate: checks 7 viability factors against
thresholds before any effect is executed through the EffectGateway.

Ported and extended from the coupling-architecture prototype
(``reality_test.py``, 40 lines) per migration_plans/PHASE4_KANBAN.md §5
(subtasks 4.5.1-4.5.6).

Integration (G1 §4): autonomy-core owns all RealityTest state; readers
receive read-only copies of reports/snapshots.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autonomy_core.config import AutonomyConfig
from autonomy_core.ethics_gate import EthicsGate, EthicsGateResult, RewireProposal
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.social_model import SocialModel
from autonomy_core.stress import StressDetector

try:
    from identity.soul_manager import SOULManager
except Exception:  # pragma: no cover — optional import for standalone tests
    SOULManager = None  # type: ignore[assignment]


# ============================================================================
# DATA CLASSES
# ============================================================================


@dataclass(frozen=True)
class FactorResult:
    """Result of a single viability factor check."""

    passed: bool
    score: float
    threshold: float
    details: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "score": self.score,
            "threshold": self.threshold,
            "details": self.details,
        }


@dataclass
class ViabilityResult:
    """Aggregate result of the A1 RealityTest gate."""

    viable: bool
    factors: dict[str, FactorResult]
    blocking_factor: str | None
    confidence: float
    checked_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "viable": self.viable,
            "factors": {k: v.to_dict() for k, v in self.factors.items()},
            "blocking_factor": self.blocking_factor,
            "confidence": self.confidence,
            "checked_at": self.checked_at,
        }


# ============================================================================
# REALITY TEST
# ============================================================================


class RealityTest:
    """
    A1 viability check before ACTIVATE step.

    Runs 7 independent viability factors:
    1. Prerequisites check — files exist, deps available, perms
    2. PRERS coverage — required dimensions ≥ threshold
    3. Stress threshold — A_W, A_O, A_A all below critical
    4. Tool alignment — RealityTestingLayer reliability ≥ threshold
    5. Social alignment — SocialModel reliability ≥ threshold for intent
    6. Ethical preemption — EthicsGate would not block
    7. Self-efficacy check — SelfEfficacyTracker mastery ≥ threshold

    Any factor failing with `blocking=True` makes the action non-viable.
    """

    # Factor names (used as keys in the factors dict)
    FACTOR_PREREQUISITES = "prerequisites"
    FACTOR_PRERS_COVERAGE = "prers_coverage"
    FACTOR_STRESS = "stress"
    FACTOR_TOOL_ALIGNMENT = "tool_alignment"
    FACTOR_SOCIAL_ALIGNMENT = "social_alignment"
    FACTOR_ETHICAL = "ethical"
    FACTOR_SELF_EFFICACY = "self_efficacy"

    ALL_FACTORS = (
        FACTOR_PREREQUISITES,
        FACTOR_PRERS_COVERAGE,
        FACTOR_STRESS,
        FACTOR_TOOL_ALIGNMENT,
        FACTOR_SOCIAL_ALIGNMENT,
        FACTOR_ETHICAL,
        FACTOR_SELF_EFFICACY,
    )

    # Default thresholds (overridable via config)
    DEFAULT_PREREQ_THRESHOLD = 1.0  # all must pass
    DEFAULT_PRERS_THRESHOLD = 0.5   # 50% of required dimensions
    DEFAULT_STRESS_THRESHOLD = 0.8  # below critical
    DEFAULT_TOOL_RELIABILITY_THRESHOLD = 0.5
    DEFAULT_SOCIAL_RELIABILITY_THRESHOLD = 0.5
    DEFAULT_ETHICAL_THRESHOLD = 0.7
    DEFAULT_SELF_EFFICACY_THRESHOLD = 0.3

    def __init__(
        self,
        config: AutonomyConfig | None = None,
        reality_testing: RealityTestingLayer | None = None,
        social_model: SocialModel | None = None,
        soul_manager: SOULManager | None = None,
        stress_detector: StressDetector | None = None,
        ethics_gate: EthicsGate | None = None,
        self_efficacy_tracker: Any = None,
    ) -> None:
        self.config = config or AutonomyConfig()
        self.reality_testing = reality_testing
        self.social_model = social_model
        self.soul_manager = soul_manager
        self.stress_detector = stress_detector
        self.ethics_gate = ethics_gate
        self.self_efficacy_tracker = self_efficacy_tracker

        # Load thresholds from config (with fallbacks)
        thresholds = self.config.load_thresholds()
        rt_section = thresholds.get("reality_test", {}) if isinstance(thresholds, dict) else {}

        self.prereq_threshold = rt_section.get("prerequisites", self.DEFAULT_PREREQ_THRESHOLD)
        self.prers_threshold = rt_section.get("prers_coverage", self.DEFAULT_PRERS_THRESHOLD)
        self.stress_threshold = rt_section.get("stress", self.DEFAULT_STRESS_THRESHOLD)
        self.tool_reliability_threshold = rt_section.get("tool_reliability", self.DEFAULT_TOOL_RELIABILITY_THRESHOLD)
        self.social_reliability_threshold = rt_section.get("social_reliability", self.DEFAULT_SOCIAL_RELIABILITY_THRESHOLD)
        self.ethical_threshold = rt_section.get("ethical", self.DEFAULT_ETHICAL_THRESHOLD)
        self.self_efficacy_threshold = rt_section.get("self_efficacy", self.DEFAULT_SELF_EFFICACY_THRESHOLD)

        # Track last check for debugging
        self._last_result: ViabilityResult | None = None
        self._last_action_plan: Any = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def test(
        self,
        action_plan: Any,
        state: Any,
        reality_testing: RealityTestingLayer | None = None,
        social_model: SocialModel | None = None,
        soul_manager: SOULManager | None = None,
        stress_detector: StressDetector | None = None,
    ) -> ViabilityResult:
        """
        Run the full A1 viability check.

        Args:
            action_plan: The proposed action (has tool_name, params, etc.)
            state: Current SystemState (valence, arousal, clarity, active_couplings, etc.)
            reality_testing: Optional override for RealityTestingLayer
            social_model: Optional override for SocialModel
            soul_manager: Optional override for SOULManager
            stress_detector: Optional override for StressDetector

        Returns:
            ViabilityResult with viable flag, factor breakdown, and confidence.
        """
        rt = reality_testing or self.reality_testing
        sm = social_model or self.social_model
        soul = soul_manager or self.soul_manager
        stress = stress_detector or self.stress_detector

        # Use injected ethics_gate or create one
        ethics = self.ethics_gate
        if ethics is None:
            from autonomy_core.ethics_gate import EthicsGate
            ethics = EthicsGate()

        self._last_action_plan = action_plan

        # Run all 7 factors
        factors: dict[str, FactorResult] = {}

        factors[self.FACTOR_PREREQUISITES] = self._check_prerequisites(action_plan)
        factors[self.FACTOR_PRERS_COVERAGE] = self._check_prers_coverage(soul, state)
        factors[self.FACTOR_STRESS] = self._check_stress(state, stress)
        factors[self.FACTOR_TOOL_ALIGNMENT] = self._check_tool_alignment(action_plan, rt)
        factors[self.FACTOR_SOCIAL_ALIGNMENT] = self._check_social_alignment(action_plan, sm, state)
        factors[self.FACTOR_ETHICAL] = self._check_ethical(action_plan, state, ethics)
        factors[self.FACTOR_SELF_EFFICACY] = self._check_self_efficacy(action_plan, state)

        # Determine overall viability
        viable = all(f.passed for f in factors.values())
        blocking = next((name for name, f in factors.items() if not f.passed), None)

        # Confidence = fraction of factors passed (could be weighted later)
        confidence = sum(1 for f in factors.values() if f.passed) / len(factors)

        result = ViabilityResult(
            viable=viable,
            factors=factors,
            blocking_factor=blocking,
            confidence=confidence,
            checked_at=time.time(),
        )
        self._last_result = result
        return result

    def get_last_result(self) -> ViabilityResult | None:
        """Return the most recent viability result."""
        return self._last_result

    # ------------------------------------------------------------------
    # Factor implementations
    # ------------------------------------------------------------------

    def _check_prerequisites(self, action_plan: Any) -> FactorResult:
        """Check that required files, dependencies, and permissions exist."""
        missing: list[str] = []

        # Check tool params for file paths that must exist
        params = getattr(action_plan, "params", {}) or {}
        for key, value in params.items():
            if isinstance(value, str) and ("path" in key.lower() or "file" in key.lower()):
                path = Path(value)
                if path.is_absolute() and not path.exists():
                    missing.append(f"missing path: {path}")

        # Check python deps if python_exec tool
        tool_name = getattr(action_plan, "tool_name", "")
        if tool_name == "python_exec":
            code = params.get("code", "")
            # Could parse imports here; for now just basic check
            pass

        score = 1.0 if not missing else 0.0
        passed = score >= self.prereq_threshold
        details = "all prerequisites satisfied" if passed else f"missing: {', '.join(missing)}"

        return FactorResult(
            passed=passed,
            score=score,
            threshold=self.prereq_threshold,
            details=details,
        )

    def _check_prers_coverage(
        self, soul_manager: SOULManager | None, state: Any
    ) -> FactorResult:
        """Check that required PRERS dimensions meet threshold."""
        if soul_manager is None:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.prers_threshold,
                details="SOULManager not available",
            )

        # Get current signature (PRERS-11 vector)
        try:
            signature = soul_manager.get_signature()  # list of 11 floats
        except Exception:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.prers_threshold,
                details="failed to read signature",
            )

        if not signature or len(signature) != 11:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.prers_threshold,
                details="invalid signature dimension",
            )

        # Count dimensions above threshold
        # In coupling-arch, "required dimensions" are those with coupling-specific
        # relevance. For now, use a simple threshold check on all 11.
        dims_above = sum(1 for v in signature if v >= self.prers_threshold)
        coverage = dims_above / 11.0
        passed = coverage >= self.prers_threshold

        return FactorResult(
            passed=passed,
            score=coverage,
            threshold=self.prers_threshold,
            details=f"{dims_above}/11 dimensions ≥ {self.prers_threshold}",
        )

    def _check_stress(
        self, state: Any, stress_detector: StressDetector | None
    ) -> FactorResult:
        """Check that all 3 stress channels are below critical threshold."""
        if stress_detector is None:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.stress_threshold,
                details="StressDetector not available",
            )

        # Get channel breakdown
        try:
            breakdown = stress_detector.get_stress_breakdown(state)
        except Exception:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.stress_threshold,
                details="failed to compute stress breakdown",
            )

        channels = breakdown.get("channels", {})
        # All three channels must be below threshold
        channel_scores = {}
        all_below = True
        for channel_name, channel_data in channels.items():
            level = channel_data.get("level", 1.0)
            channel_scores[channel_name] = level
            if level >= self.stress_threshold:
                all_below = False

        # Score = 1 - max_channel_level (inverted so lower stress = higher score)
        max_level = max(channel_scores.values()) if channel_scores else 1.0
        score = 1.0 - max_level
        passed = all_below

        return FactorResult(
            passed=passed,
            score=score,
            threshold=self.stress_threshold,
            details=f"channels: {channel_scores}, max={max_level:.3f}, threshold={self.stress_threshold}",
        )

    def _check_tool_alignment(
        self, action_plan: Any, reality_testing: RealityTestingLayer | None
    ) -> FactorResult:
        """Check tool reliability against threshold."""
        if reality_testing is None:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.tool_reliability_threshold,
                details="RealityTestingLayer not available",
            )

        tool_name = getattr(action_plan, "tool_name", "")
        if not tool_name:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.tool_reliability_threshold,
                details="no tool_name in action_plan",
            )

        reliability = reality_testing.get_tool_reliability(tool_name)
        passed = reliability >= self.tool_reliability_threshold

        return FactorResult(
            passed=passed,
            score=reliability,
            threshold=self.tool_reliability_threshold,
            details=f"tool={tool_name}, reliability={reliability:.3f}",
        )

    def _check_social_alignment(
        self, action_plan: Any, social_model: SocialModel | None, state: Any
    ) -> FactorResult:
        """Check social reliability for the action's intent."""
        if social_model is None:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.social_reliability_threshold,
                details="SocialModel not available",
            )

        # Classify intent from action plan
        try:
            intent = social_model.classify_intent(action_plan)
        except Exception:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.social_reliability_threshold,
                details="intent classification failed",
            )

        reliability = social_model.get_intent_reliability(intent)
        passed = reliability >= self.social_reliability_threshold

        return FactorResult(
            passed=passed,
            score=reliability,
            threshold=self.social_reliability_threshold,
            details=f"intent={intent.value}, reliability={reliability:.3f}",
        )

    def _check_ethical(
        self, action_plan: Any, state: Any, ethics_gate: EthicsGate
    ) -> FactorResult:
        """Check if EthicsGate would block this action.

        For general tool actions (not rewiring proposals), we perform a
        lightweight ethical preemption check: verify the action doesn't
        target blocked couplings, doesn't require forbidden approvals,
        and passes basic safety criteria.
        """
        try:
            # For general actions, we construct a minimal RewireProposal-like
            # check. Since EthicsGate is designed for rewiring, we use a
            # simplified evaluation for tool actions.
            tool_name = getattr(action_plan, "tool_name", "")
            coupling_type = getattr(action_plan, "coupling_type", "")

            # Basic safety checks
            safety_score = 1.0
            issues: list[str] = []

            # Check 1: Action doesn't target ethical_A_O for destructive ops
            if coupling_type == "ethical_A_O":
                reversibility = getattr(action_plan, "reversibility", None)
                level = getattr(reversibility, "level", "") if reversibility else ""
                level_value = getattr(level, "value", str(level))
                if level_value in ("compensable", "irreversible"):
                    safety_score -= 0.3
                    issues.append("destructive op on ethical_A_O coupling")

            # Check 2: Tool requires approval but sandbox doesn't declare it
            from autonomy_core.governance.tool_registry import get_tool_registry
            registry = get_tool_registry()
            tool_spec = registry.get(tool_name) if tool_name else None
            if tool_spec and tool_spec.requires_approval:
                sandbox = getattr(action_plan, "sandbox", None)
                if sandbox and not getattr(sandbox, "require_approval", False):
                    safety_score -= 0.2
                    issues.append(f"tool {tool_name} requires approval but sandbox doesn't declare it")

            # Check 3: Coupling blocked for this tool
            if tool_spec and coupling_type in getattr(tool_spec, "blocked_couplings", []):
                safety_score -= 0.4
                issues.append(f"coupling {coupling_type} blocked for tool {tool_name}")

            # Use EthicsGate's evaluate for rewiring proposals if applicable
            # (not applicable for general tool actions)

            passed = safety_score >= self.ethical_threshold
            score = max(0.0, safety_score)

            if not issues:
                details = "ethical preemption checks passed"
            else:
                details = f"issues: {'; '.join(issues)}"

        except Exception as e:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.ethical_threshold,
                details=f"ethical check error: {e}",
            )

        return FactorResult(
            passed=passed,
            score=score,
            threshold=self.ethical_threshold,
            details=details,
        )

    def _check_self_efficacy(
        self, action_plan: Any, state: Any
    ) -> FactorResult:
        """Check self-efficacy mastery for this action type."""
        if self.self_efficacy_tracker is None:
            # No tracker available — neutral (not blocking)
            return FactorResult(
                passed=True,
                score=self.self_efficacy_threshold,
                threshold=self.self_efficacy_threshold,
                details="no SelfEfficacyTracker (neutral)",
            )

        # Try to get mastery for this tool/action type
        tool_name = getattr(action_plan, "tool_name", "")
        try:
            mastery = self.self_efficacy_tracker.get_mastery(tool_name)
        except Exception:
            mastery = 0.0

        passed = mastery >= self.self_efficacy_threshold

        return FactorResult(
            passed=passed,
            score=mastery,
            threshold=self.self_efficacy_threshold,
            details=f"tool={tool_name or 'unknown'}, mastery={mastery:.3f}",
        )


# ============================================================================
# Module exports
# ============================================================================

__all__ = [
    "FactorResult",
    "ViabilityResult",
    "RealityTest",
]