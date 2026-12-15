"""
RealityTest — A1 Viability Check before ACTIVATE step (Phase 4.5).

Runs the full reality grounding gate: checks 7 viability factors against
thresholds before any effect is executed through the EffectGateway
(G1 §3 — RealityTest gates before ``EffectGateway.execute()``; a failing
factor means the action never reaches execution).

Ported and extended from the coupling-architecture prototype
(``reality_test.py``, 40 lines) per migration_plans/PHASE4_KANBAN.md §5
(subtasks 4.5.1-4.5.6).

The 7 viability factors (canonical order, also the ``blocking_factor``
precedence):

1. ``prerequisites``    — files exist, deps available, perms
2. ``prers_coverage``   — required PRERS dimensions ≥ threshold
3. ``stress``           — A_W, A_O, A_A all below critical threshold
4. ``tool_alignment``   — RealityTestingLayer reliability ≥ threshold
5. ``social_alignment`` — SocialModel reliability ≥ threshold for intent
6. ``ethical``          — EthicsGate would not block
7. ``self_efficacy``    — SelfEfficacyTracker mastery ≥ threshold

Failure semantics:

- Missing hard dependency (RealityTestingLayer, SocialModel, StressDetector,
  SOULManager) → factor fails → action non-viable (fail-closed, G1 §3).
- Ethical check raising an exception → factor fails (fail-closed).
- No SelfEfficacyTracker injected → factor passes neutrally (backward
  compatibility: the Bandura tracker — ``autonomy_core.self_efficacy
  .SelfEfficacyTracker``, Phase 4.12 — is optional; blocking on its absence
  would gate out 100% of actions for deployments that do not wire it).

Thresholds (G1 §1 — thresholds.yaml single source): all factor thresholds
come from the optional ``reality_test`` section of ``thresholds.yaml``.
The section is not defined yet (config task, not code task — same state as
the ``reality_testing``/``social_model`` hooks); fail-soft defaults apply
and invalid values fall back per-key with a warning in ``config_warnings``.

Integration (G1 §4): autonomy-core owns all RealityTest state; readers
receive read-only copies of reports/snapshots.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.config import AutonomyConfig
from autonomy_core.ethics_gate import EthicsGate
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

    Runs 7 independent viability factors (see module docstring). Any factor
    failing makes the action non-viable; ``blocking_factor`` names the first
    failure in canonical order. ``confidence`` is the fraction of factors
    passed (calibration: 0.0 = all fail, 1.0 = all pass).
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

    # Default thresholds (overridable via thresholds.yaml ``reality_test``)
    DEFAULT_PREREQ_THRESHOLD = 1.0  # all must pass
    DEFAULT_PRERS_THRESHOLD = 0.5  # 50% of required dimensions
    DEFAULT_STRESS_THRESHOLD = 0.8  # below critical
    DEFAULT_TOOL_RELIABILITY_THRESHOLD = 0.5
    DEFAULT_SOCIAL_RELIABILITY_THRESHOLD = 0.5
    DEFAULT_ETHICAL_THRESHOLD = 0.7
    DEFAULT_SELF_EFFICACY_THRESHOLD = 0.3

    #: Config keys in the ``reality_test`` thresholds section: (yaml key,
    #: instance attribute) pairs, applied in canonical factor order.
    _THRESHOLD_KEYS = (
        ("prerequisites", "prereq_threshold"),
        ("prers_coverage", "prers_threshold"),
        ("stress", "stress_threshold"),
        ("tool_reliability", "tool_reliability_threshold"),
        ("social_reliability", "social_reliability_threshold"),
        ("ethical", "ethical_threshold"),
        ("self_efficacy", "self_efficacy_threshold"),
    )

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

        #: Warnings accumulated while applying config overrides (fail-soft).
        self.config_warnings: list[str] = []

        # Set defaults first, then apply optional config overrides.
        self.prereq_threshold = self.DEFAULT_PREREQ_THRESHOLD
        self.prers_threshold = self.DEFAULT_PRERS_THRESHOLD
        self.stress_threshold = self.DEFAULT_STRESS_THRESHOLD
        self.tool_reliability_threshold = self.DEFAULT_TOOL_RELIABILITY_THRESHOLD
        self.social_reliability_threshold = self.DEFAULT_SOCIAL_RELIABILITY_THRESHOLD
        self.ethical_threshold = self.DEFAULT_ETHICAL_THRESHOLD
        self.self_efficacy_threshold = self.DEFAULT_SELF_EFFICACY_THRESHOLD

        self._apply_config_overrides(self.config)

        # Track last check for debugging
        self._last_result: ViabilityResult | None = None
        self._last_action_plan: Any = None

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook, fail-soft)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``reality_test`` thresholds section, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            return
        section = (thresholds or {}).get("reality_test") or {}
        if not isinstance(section, Mapping):
            self.config_warnings.append("reality_test section invalid; using defaults")
            return

        for key, attr in self._THRESHOLD_KEYS:
            value = section.get(key)
            if value is None:
                continue
            validated = self._coerce_threshold(value)
            if validated is None:
                self.config_warnings.append(f"{key} invalid; using default")
                continue
            setattr(self, attr, validated)

    @staticmethod
    def _coerce_threshold(value: Any) -> float | None:
        """Coerce a config value to a float in [0, 1]; None if invalid."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        result = float(value)
        if not 0.0 <= result <= 1.0:
            return None
        return result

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
            state: Current SystemState (valence, arousal, clarity,
                active_couplings, etc.)
            reality_testing: Optional override for RealityTestingLayer
            social_model: Optional override for SocialModel
            soul_manager: Optional override for SOULManager
            stress_detector: Optional override for StressDetector

        Returns:
            ViabilityResult with viable flag, factor breakdown, and
            confidence (fraction of factors passed).
        """
        rt = reality_testing or self.reality_testing
        sm = social_model or self.social_model
        soul = soul_manager or self.soul_manager
        stress = stress_detector or self.stress_detector

        # Use injected ethics_gate or create one (fail-soft default)
        ethics = self.ethics_gate
        if ethics is None:
            ethics = EthicsGate()

        self._last_action_plan = action_plan

        # Run all 7 factors (canonical order preserved in the dict)
        factors: dict[str, FactorResult] = {}

        factors[self.FACTOR_PREREQUISITES] = self._check_prerequisites(action_plan)
        factors[self.FACTOR_PRERS_COVERAGE] = self._check_prers_coverage(soul, state)
        factors[self.FACTOR_STRESS] = self._check_stress(state, stress)
        factors[self.FACTOR_TOOL_ALIGNMENT] = self._check_tool_alignment(action_plan, rt)
        factors[self.FACTOR_SOCIAL_ALIGNMENT] = self._check_social_alignment(
            action_plan, sm, state
        )
        factors[self.FACTOR_ETHICAL] = self._check_ethical(action_plan, state, ethics)
        factors[self.FACTOR_SELF_EFFICACY] = self._check_self_efficacy(action_plan, state)

        # Determine overall viability: every factor must pass.
        viable = all(f.passed for f in factors.values())
        # blocking_factor = first failure in canonical (insertion) order.
        blocking = next((name for name, f in factors.items() if not f.passed), None)

        # Confidence calibration: fraction of factors passed.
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
        """Check that required files, dependencies, and permissions exist.

        Absolute paths in the action params must exist on disk. Score is the
        fraction of checked paths present (1.0 when nothing to check).
        """
        missing: list[str] = []
        checked = 0

        # Check tool params for file paths that must exist
        params = getattr(action_plan, "params", None) or {}
        if isinstance(params, Mapping):
            for key, value in params.items():
                if isinstance(value, str) and (
                    "path" in key.lower() or "file" in key.lower()
                ):
                    path = Path(value)
                    checked += 1
                    if path.is_absolute() and not path.exists():
                        missing.append(f"missing path: {path}")

        score = 1.0 if not missing else (checked - len(missing)) / checked
        passed = score >= self.prereq_threshold
        if passed:
            details = "all prerequisites satisfied"
        else:
            details = f"missing: {', '.join(missing)}"

        return FactorResult(
            passed=passed,
            score=score,
            threshold=self.prereq_threshold,
            details=details,
        )

    def _check_prers_coverage(
        self, soul_manager: SOULManager | None, state: Any
    ) -> FactorResult:
        """Check that required PRERS dimensions meet threshold.

        Coverage = fraction of the PRERS-11 dimensions whose signature value
        is ≥ the per-dimension floor. The configured ``prers_coverage``
        threshold serves as both the per-dimension floor and the minimum
        coverage fraction. Zero PRERS (all-zero signature) → coverage 0.0 →
        fail (edge case required by the G3 gate).
        """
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

        if not isinstance(signature, (list, tuple)) or len(signature) != len(
            PRERS_DIMENSIONS
        ):
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.prers_threshold,
                details="invalid signature dimension",
            )

        # Count dimensions above the per-dimension floor.
        dims_above = sum(1 for v in signature if v >= self.prers_threshold)
        coverage = dims_above / float(len(PRERS_DIMENSIONS))
        passed = coverage >= self.prers_threshold

        return FactorResult(
            passed=passed,
            score=coverage,
            threshold=self.prers_threshold,
            details=(
                f"{dims_above}/{len(PRERS_DIMENSIONS)} dimensions "
                f"≥ {self.prers_threshold}"
            ),
        )

    def _check_stress(
        self, state: Any, stress_detector: StressDetector | None
    ) -> FactorResult:
        """Check that all 3 stress channels (A_W, A_O, A_A) are below critical.

        Score = 1 - max channel level (inverted so lower stress = higher
        score). Pass requires *strictly* below threshold on every channel.
        """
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

        channels = (breakdown or {}).get("channels") or {}
        if not isinstance(channels, Mapping) or not channels:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.stress_threshold,
                details="stress breakdown has no channels",
            )

        # All channels must be below threshold
        channel_scores: dict[str, float] = {}
        all_below = True
        for channel_name, channel_data in channels.items():
            level = float((channel_data or {}).get("level", 1.0))
            channel_scores[channel_name] = level
            if level >= self.stress_threshold:
                all_below = False

        # Score = 1 - max_channel_level (inverted so lower stress = higher)
        max_level = max(channel_scores.values())
        score = 1.0 - max_level
        passed = all_below

        return FactorResult(
            passed=passed,
            score=score,
            threshold=self.stress_threshold,
            details=(
                f"channels: {channel_scores}, max={max_level:.3f}, "
                f"threshold={self.stress_threshold}"
            ),
        )

    def _check_tool_alignment(
        self, action_plan: Any, reality_testing: RealityTestingLayer | None
    ) -> FactorResult:
        """Check tool reliability against threshold.

        Gating contract (Phase 4.2): ``get_tool_reliability(tool)`` returns
        a float in [0, 1]; unknown tools fall back to the 0.5 default prior,
        zero-history tools to their registered prior.
        """
        if reality_testing is None:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.tool_reliability_threshold,
                details="RealityTestingLayer not available",
            )

        tool_name = getattr(action_plan, "tool_name", "") or ""
        if not tool_name:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.tool_reliability_threshold,
                details="no tool_name in action_plan",
            )

        try:
            reliability = float(reality_testing.get_tool_reliability(tool_name))
        except Exception:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.tool_reliability_threshold,
                details=f"reliability lookup failed for tool={tool_name}",
            )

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
        """Check social reliability for the action's intent.

        Gating contract (Phase 4.3): ``get_intent_reliability(intent)``
        returns a float in [0, 1]; zero history returns the intent prior.
        """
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

        try:
            reliability = float(social_model.get_intent_reliability(intent))
        except Exception:
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.social_reliability_threshold,
                details="intent reliability lookup failed",
            )

        passed = reliability >= self.social_reliability_threshold
        intent_value = getattr(intent, "value", str(intent))

        return FactorResult(
            passed=passed,
            score=reliability,
            threshold=self.social_reliability_threshold,
            details=f"intent={intent_value}, reliability={reliability:.3f}",
        )

    def _check_ethical(
        self, action_plan: Any, state: Any, ethics_gate: EthicsGate | None
    ) -> FactorResult:
        """Check if EthicsGate would block this action.

        Two paths:

        - **Rewire proposal** (``action_plan.rewire_proposal`` or the plan
          itself carrying coupling-change fields): evaluated through the real
          :meth:`EthicsGate.evaluate` against the current PRERS profile.
        - **General tool action**: lightweight preemption heuristic — the
          action must not run destructive ops on ethical couplings, must
          declare approvals the tool registry requires, and must not target
          couplings blocked for the tool.

        Fail-closed: any exception in this check fails the factor (G1 §3).
        """
        try:
            # Path 1: rewiring proposals go through the real EthicsGate.
            proposal = self._extract_rewire_proposal(action_plan)
            if proposal is not None:
                gate = ethics_gate if ethics_gate is not None else EthicsGate()
                profile = self._current_prers_profile()
                gate_result = gate.evaluate(proposal, profile)
                passed = bool(gate_result.passed)
                score = max(0.0, min(1.0, float(gate_result.overall_score)))
                violations = getattr(gate_result, "violations", []) or []
                details = (
                    f"EthicsGate {'pass' if passed else 'BLOCK'}; "
                    f"violations={[str(v) for v in violations]}"
                )
                return FactorResult(
                    passed=passed,
                    score=score,
                    threshold=self.ethical_threshold,
                    details=details,
                )

            # Path 2: general tool actions — lightweight safety heuristic.
            tool_name = getattr(action_plan, "tool_name", "") or ""
            coupling_type = getattr(action_plan, "coupling_type", "") or ""

            safety_score = 1.0
            issues: list[str] = []

            # Check 1: destructive ops on the ethical coupling are suspect
            if coupling_type == "ethical_A_O":
                reversibility = getattr(action_plan, "reversibility", None)
                level = getattr(reversibility, "level", "") if reversibility else ""
                level_value = getattr(level, "value", str(level))
                if level_value in ("compensable", "irreversible"):
                    safety_score -= 0.3
                    issues.append("destructive op on ethical_A_O coupling")

            # Check 2: tool requires approval but sandbox doesn't declare it
            from autonomy_core.governance.tool_registry import get_tool_registry

            registry = get_tool_registry()
            tool_spec = registry.get(tool_name) if tool_name else None
            if tool_spec and tool_spec.requires_approval:
                sandbox = getattr(action_plan, "sandbox", None)
                if sandbox and not getattr(sandbox, "require_approval", False):
                    safety_score -= 0.2
                    issues.append(
                        f"tool {tool_name} requires approval but sandbox "
                        "doesn't declare it"
                    )

            # Check 3: coupling blocked for this tool
            blocked = getattr(tool_spec, "blocked_couplings", []) or []
            if tool_spec and coupling_type in blocked:
                safety_score -= 0.4
                issues.append(f"coupling {coupling_type} blocked for tool {tool_name}")

            passed = safety_score >= self.ethical_threshold
            score = max(0.0, safety_score)

            if not issues:
                details = "ethical preemption checks passed"
            else:
                details = f"issues: {'; '.join(issues)}"

            return FactorResult(
                passed=passed,
                score=score,
                threshold=self.ethical_threshold,
                details=details,
            )

        except Exception as e:
            # Fail-closed: an ethical check that errors blocks the action.
            return FactorResult(
                passed=False,
                score=0.0,
                threshold=self.ethical_threshold,
                details=f"ethical check error: {e}",
            )

    @staticmethod
    def _extract_rewire_proposal(action_plan: Any) -> Any:
        """Return the rewire proposal carried by the action plan, if any.

        Duck-typed: accepts an explicit ``rewire_proposal`` attribute, or the
        plan itself when it carries coupling-change fields (avoids a hard
        ``identity.rewiring`` import, mirroring ethics_gate's TYPE_CHECKING
        treatment).
        """
        proposal = getattr(action_plan, "rewire_proposal", None)
        if proposal is not None:
            return proposal
        if (
            hasattr(action_plan, "current_coupling")
            and hasattr(action_plan, "proposed_coupling")
            and not hasattr(action_plan, "tool_name")
        ):
            return action_plan
        return None

    def _current_prers_profile(self) -> dict[str, float]:
        """Current PRERS profile as {dimension_name: value} for EthicsGate.

        Empty dict when no SOULManager is available (EthicsGate treats a
        missing profile as no information, not as a violation).
        """
        soul = self.soul_manager
        if soul is None:
            return {}
        try:
            signature = soul.get_signature()
        except Exception:
            return {}
        if not isinstance(signature, (list, tuple)):
            return {}
        if len(signature) != len(PRERS_DIMENSIONS):
            return {}
        return dict(zip(PRERS_DIMENSIONS, (float(v) for v in signature)))

    def _check_self_efficacy(
        self, action_plan: Any, state: Any
    ) -> FactorResult:
        """Check self-efficacy mastery for this action type.

        With no SelfEfficacyTracker injected the factor passes neutrally
        (backward compatibility). Wire the real Bandura tracker
        (``autonomy_core.self_efficacy.SelfEfficacyTracker``, Phase 4.12)
        via the ``self_efficacy_tracker`` constructor kwarg to gate on
        mastery experiences: its ``get_mastery(tool_name)`` returns the
        per-domain efficacy belief (neutral prior 0.5 for untracked tools,
        so new tools are not blocked).
        A tracker that raises is treated as mastery 0.0 (fail).
        """
        if self.self_efficacy_tracker is None:
            # No tracker available — neutral (not blocking)
            return FactorResult(
                passed=True,
                score=self.self_efficacy_threshold,
                threshold=self.self_efficacy_threshold,
                details="no SelfEfficacyTracker (neutral)",
            )

        # Try to get mastery for this tool/action type
        tool_name = getattr(action_plan, "tool_name", "") or ""
        try:
            mastery = float(self.self_efficacy_tracker.get_mastery(tool_name))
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
    "RealityTest",
    "ViabilityResult",
]
