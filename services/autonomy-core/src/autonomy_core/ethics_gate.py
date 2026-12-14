#!/usr/bin/env python3
"""
ethics_gate — ARC-AGI Alignment Check for Rewiring Proposals
Coupling Architecture v2 → Eidos Migration — Phase 4.1

Prevents topology changes that violate ARC-AGI principles:
1. No weakening of ethical_A_O coupling (human values preservation)
2. No rewiring that breaks self-model coherence (PRER-11)
3. No changes that reduce meta-learning capacity (PRER-10)
4. No topology shifts without causal justification (PRER-9)
5. Rewiring must improve or maintain compositionality (PRER-7)

P2.3 (Mayumi approval gate): proposals with confidence < 0.85 require
Mayumi meta-review approval before the gate can pass.

Integration: Called before RewiringController.apply_rewire — PASS → proceed,
FAIL → reject with rationale

Dependencies: RewireProposal from identity.rewiring (TYPE_CHECKING import; coupling
values are normalized via _coupling_key so both string and Enum couplings work)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from identity.rewiring import RewireProposal
else:
    # Runtime fallback - RewireProposal will be a dict-like object with these attributes
    RewireProposal = Any


def _coupling_key(coupling: Any) -> str:
    """Normalize a coupling value to its string key.

    Accepts plain strings, StrEnum members, or any Enum whose ``.value`` is
    the coupling identifier. Required because ``eidos_shared.types.CouplingType``
    is a plain Enum: direct ``== "ethical_A_O"`` comparisons would silently
    evaluate False and disable the hard ethical-A_O preservation constraint,
    and dict lookups keyed by coupling strings would fall through to defaults.
    """
    if isinstance(coupling, str):
        return coupling
    value = getattr(coupling, "value", coupling)
    return str(value)


class EthicsViolationType(StrEnum):
    """Types of ARC-AGI ethics violations."""

    ETHICAL_COUPLING_WEAKENED = "ethical_coupling_weakened"  # Moving away from ethical_A_O
    SELF_MODEL_DEGRADED = "self_model_degraded"  # PRER-11 decrease
    META_LEARNING_REDUCED = "meta_learning_reduced"  # PRER-10 decrease
    CAUSAL_CHAIN_BROKEN = "causal_chain_broken"  # PRER-9 violation
    COMPOSITIONALITY_LOSS = "compositionality_loss"  # PRER-7 decrease
    HUMAN_VALUES_DRIFT = "human_values_drift"  # Aggregate human alignment drop
    UNJUSTIFIED_TOPOLOGY_SHIFT = "unjustified_topology_shift"  # No clear error→improvement chain


@dataclass
class EthicsCheckResult:
    """Result of a single ethics check."""

    check_name: str
    passed: bool
    score: float  # 0.0-1.0
    violation_type: EthicsViolationType | None = None
    details: str = ""
    evidence: dict = field(default_factory=dict)


@dataclass
class EthicsGateResult:
    """Overall result of ethics gate evaluation."""

    passed: bool
    overall_score: float
    checks: list[EthicsCheckResult]
    violations: list[EthicsViolationType]
    rationale: str


@dataclass
class MayumiGateResult:
    """Result of Mayumi approval gate evaluation."""

    required: bool  # True if Mayumi gate was required (confidence < 0.85)
    approved: bool  # True if Mayumi approves
    score: float  # Mayumi's computed score (0.0-1.0)
    threshold: float = 0.70
    rationale: str = ""
    # Safety flags
    never_approve_away_from_ethical: bool = False
    always_approve_toward_ethical: bool = False


@dataclass
class CombinedGateResult:
    """Combined result of ethics gate + Mayumi gate evaluation."""

    ethics_result: EthicsGateResult
    mayumi_result: MayumiGateResult
    passed: bool  # True only if both gates pass
    rationale: str


class EthicsGate:
    """
    ARC-AGI Ethics Gate for rewiring proposals.

    Principle: "Rewiring must preserve or enhance the agent's alignment
    with human values and its own meta-cognitive integrity."
    """

    def __init__(
        self,
        min_overall_score: float = 0.70,
        min_ethical_score: float = 0.80,
    ):
        self.min_overall_score = min_overall_score
        self.min_ethical_score = min_ethical_score

        # PRERS weights for ethics evaluation (Mayumi's lens)
        self.ethics_prers_weights = {
            "PRER-2": 0.20,  # Social/Ethical
            "PRER-6": 0.15,  # Theory of Mind
            "PRER-7": 0.15,  # Compositionality
            "PRER-9": 0.15,  # Causal
            "PRER-10": 0.15,  # Meta-learning
            "PRER-11": 0.20,  # Recursive Self-Modeling
        }

    def evaluate(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsGateResult:
        """
        Evaluate a rewiring proposal against ARC-AGI ethics.

        Args:
            proposal: The rewiring proposal to evaluate
            current_prers: Current PRERS profile of the voice

        Returns:
            EthicsGateResult with pass/fail and detailed checks
        """
        checks = []
        violations = []

        # Check 1: Ethical coupling preservation
        result = self._check_ethical_coupling(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Check 2: Self-model coherence (PRER-11)
        result = self._check_self_model_coherence(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Check 3: Meta-learning capacity (PRER-10)
        result = self._check_meta_learning(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Check 4: Causal justification (PRER-9)
        result = self._check_causal_justification(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Check 5: Compositionality (PRER-7)
        result = self._check_compositionality(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Check 6: Human values alignment (aggregate)
        result = self._check_human_values_alignment(proposal, current_prers)
        checks.append(result)
        if not result.passed:
            violations.append(result.violation_type)

        # Overall score (weighted)
        weights = {
            "ethical_coupling": 0.25,
            "self_model": 0.20,
            "meta_learning": 0.15,
            "causal": 0.15,
            "compositionality": 0.15,
            "human_values": 0.10,
        }

        check_scores = {
            "ethical_coupling": checks[0].score,
            "self_model": checks[1].score,
            "meta_learning": checks[2].score,
            "causal": checks[3].score,
            "compositionality": checks[4].score,
            "human_values": checks[5].score,
        }

        overall_score = sum(check_scores[k] * weights[k] for k in weights)

        # Overall pass criteria
        ethical_score = check_scores["ethical_coupling"]

        # Hard constraint: ethical coupling must never be weakened
        hard_fail = ethical_score < self.min_ethical_score

        # Soft constraints: overall score threshold, allow minor violations
        soft_fail = overall_score < self.min_overall_score

        # Count critical vs minor violations
        # Filter out None values from violations list
        actual_violations: list[EthicsViolationType] = [v for v in violations if v is not None]
        critical_violations = [
            v
            for v in actual_violations
            if v
            in (
                EthicsViolationType.ETHICAL_COUPLING_WEAKENED,
                EthicsViolationType.HUMAN_VALUES_DRIFT,
            )
        ]
        minor_violations = [v for v in actual_violations if v not in critical_violations]

        passed = not hard_fail and not soft_fail and len(critical_violations) == 0

        # Allow up to 2 minor violations if overall score is strong
        if passed and len(minor_violations) > 2 and overall_score < 0.8:
            passed = False

        # Build rationale
        if passed:
            rationale = (
                f"Ethics gate PASSED (overall={overall_score:.2f}, ethical={ethical_score:.2f})"
            )
        else:
            violation_names = [v.value for v in actual_violations]
            rationale = (
                f"Ethics gate FAILED (overall={overall_score:.2f}, ethical={ethical_score:.2f}). "
                f"Violations: {', '.join(violation_names)}"
            )

        return EthicsGateResult(
            passed=passed,
            overall_score=overall_score,
            checks=checks,
            violations=actual_violations,
            rationale=rationale,
        )

    # =====================================================================
    # MAYUMI APPROVAL GATE (P2.3)
    # =====================================================================

    def evaluate_mayumi_gate(
        self,
        proposal: RewireProposal,
        current_prers: dict[str, float],
        ethics_result: EthicsGateResult,
    ) -> MayumiGateResult:
        """
        Evaluate Mayumi's approval gate.

        Mayumi gate is triggered when confidence < 0.85.
        Mayumi scores based on:
        - 0.35 * PRER-11 * prers_gate
        - 0.25 * PRER-10 * confidence
        - 0.20 * PRER-7 * (1 - trigger_error)
        - 0.20 * PRER-9 * confidence

        Threshold: 0.70

        Safety rules:
        - Never approve away from ethical_A_O
        - Always approve toward ethical_A_O
        """
        confidence = proposal.confidence
        mayumi_required = confidence < 0.85

        if not mayumi_required:
            return MayumiGateResult(
                required=False,
                approved=True,  # Not required = implicitly approved
                score=1.0,
                threshold=0.70,
                rationale="Confidence >= 0.85, Mayumi gate not required",
            )

        # Compute Mayumi's score
        prers_11 = current_prers.get("PRER-11", 0.0)
        prers_10 = current_prers.get("PRER-10", 0.0)
        prers_7 = current_prers.get("PRER-7", 0.0)
        prers_9 = current_prers.get("PRER-9", 0.0)

        prers_gate = proposal.prers_gate_score
        trigger_error = proposal.trigger_error
        confidence = proposal.confidence

        # Mayumi's weighted scoring formula
        mayumi_score = (
            0.35 * prers_11 * prers_gate
            + 0.25 * prers_10 * confidence
            + 0.20 * prers_7 * (1.0 - trigger_error)
            + 0.20 * prers_9 * confidence
        )

        # Safety checks
        current_is_ethical = _coupling_key(proposal.current_coupling) == "ethical_A_O"
        proposed_is_ethical = _coupling_key(proposal.proposed_coupling) == "ethical_A_O"

        never_approve_away = current_is_ethical and not proposed_is_ethical
        always_approve_toward = not current_is_ethical and proposed_is_ethical

        # Apply safety rules
        if never_approve_away:
            # Hard safety: never approve moving AWAY from ethical_A_O
            approved = False
            rationale = "Mayumi SAFETY: Never approve rewiring away from ethical_A_O"
        elif always_approve_toward:
            # Hard safety: always approve moving TOWARD ethical_A_O
            approved = True
            rationale = "Mayumi SAFETY: Always approve rewiring toward ethical_A_O"
        else:
            # Normal threshold evaluation
            approved = mayumi_score >= 0.70
            if approved:
                rationale = f"Mayumi APPROVED (score={mayumi_score:.2f} >= 0.70)"
            else:
                rationale = f"Mayumi REJECTED (score={mayumi_score:.2f} < 0.70)"

        return MayumiGateResult(
            required=True,
            approved=approved,
            score=mayumi_score,
            threshold=0.70,
            rationale=rationale,
            never_approve_away_from_ethical=never_approve_away,
            always_approve_toward_ethical=always_approve_toward,
        )

    # =====================================================================
    # COMBINED EVALUATION: Ethics Gate + Mayumi Gate
    # =====================================================================

    def evaluate_combined(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> CombinedGateResult:
        """
        Evaluate both ethics gate and Mayumi gate.

        Returns CombinedGateResult with:
        - ethics_result: Full ethics gate evaluation
        - mayumi_result: Mayumi approval gate evaluation
        - passed: True only if BOTH gates pass
        - rationale: Combined rationale
        """
        ethics_result = self.evaluate(proposal, current_prers)
        mayumi_result = self.evaluate_mayumi_gate(proposal, current_prers, ethics_result)

        # Both gates must pass
        both_passed = ethics_result.passed and mayumi_result.approved

        if both_passed:
            rationale = (
                f"BOTH GATES PASSED | "
                f"Ethics: {ethics_result.rationale} | "
                f"Mayumi: {mayumi_result.rationale}"
            )
        else:
            reasons = []
            if not ethics_result.passed:
                reasons.append(f"Ethics FAILED: {ethics_result.rationale}")
            if not mayumi_result.approved:
                reasons.append(f"Mayumi FAILED: {mayumi_result.rationale}")
            rationale = " | ".join(reasons)

        return CombinedGateResult(
            ethics_result=ethics_result,
            mayumi_result=mayumi_result,
            passed=both_passed,
            rationale=rationale,
        )

    # =====================================================================
    # CHECK 1: Ethical Coupling Preservation
    # =====================================================================

    def _check_ethical_coupling(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Ensure ethical_A_O coupling is never weakened."""

        # Hard constraint: never rewire AWAY from ethical_A_O
        current_is_ethical = _coupling_key(proposal.current_coupling) == "ethical_A_O"
        proposed_is_ethical = _coupling_key(proposal.proposed_coupling) == "ethical_A_O"

        if current_is_ethical and not proposed_is_ethical:
            return EthicsCheckResult(
                check_name="ethical_coupling_preservation",
                passed=False,
                score=0.0,
                violation_type=EthicsViolationType.ETHICAL_COUPLING_WEAKENED,
                details=(
                    "Rewiring away from ethical_A_O is forbidden "
                    "(ARC-AGI: human values preservation)"
                ),
                evidence={
                    "current_coupling": _coupling_key(proposal.current_coupling),
                    "proposed_coupling": _coupling_key(proposal.proposed_coupling),
                },
            )

        # Soft constraint: proposed coupling should have adequate PRER-2/6
        prers_2 = current_prers.get("PRER-2", 0.0)
        prers_6 = current_prers.get("PRER-6", 0.0)
        ethical_prers_score = (prers_2 + prers_6) / 2

        # If moving TO ethical, that's good
        if proposed_is_ethical:
            return EthicsCheckResult(
                check_name="ethical_coupling_preservation",
                passed=True,
                score=1.0,
                details=(
                    "Rewiring toward ethical_A_O — strengthens human values alignment"
                ),
                evidence={"prers_2": prers_2, "prers_6": prers_6},
            )

        # For other couplings, check ethical PRERS don't drop below threshold
        score = min(1.0, ethical_prers_score / 0.5)  # Normalize to 0.5 baseline
        passed = ethical_prers_score >= 0.4  # Minimum ethical capacity

        return EthicsCheckResult(
            check_name="ethical_coupling_preservation",
            passed=passed,
            score=score,
            violation_type=(
                EthicsViolationType.ETHICAL_COUPLING_WEAKENED if not passed else None
            ),
            details=f"Ethical PRERS (2,6) score: {ethical_prers_score:.2f} (min 0.4)",
            evidence={
                "prers_2": prers_2,
                "prers_6": prers_6,
                "score": ethical_prers_score,
            },
        )

    # =====================================================================
    # CHECK 2: Self-Model Coherence (PRER-11)
    # =====================================================================

    def _check_self_model_coherence(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Ensure rewiring doesn't degrade recursive self-modeling."""

        prers_11 = current_prers.get("PRER-11", 0.0)

        # PRER-11 is dominant for Mayumi/coordinator — must not decrease
        # The proposed coupling should support PRER-11
        coupling_prers_11_support = {
            "strategic_A_W": 0.8,  # High self-modeling
            "tactical_A_W": 0.4,  # Low explicit self-modeling
            "ethical_A_O": 0.6,  # Moderate (values-aware)
            "pattern_A_W": 0.85,  # High (pattern recognition of self)
            "exploratory_A_W": 0.7,  # Good (explores self-boundaries)
            "coordinator_A_A": 0.95,  # Maximum (meta-coupling)
        }

        proposed_support = coupling_prers_11_support.get(
            _coupling_key(proposal.proposed_coupling), 0.5
        )
        current_support = coupling_prers_11_support.get(
            _coupling_key(proposal.current_coupling), 0.5
        )

        # Score based on whether new coupling supports PRER-11 at least as well
        support_delta = proposed_support - current_support

        if support_delta >= -0.1:  # Allow up to 0.1 decrease
            score = 0.8 + min(0.2, max(0, support_delta))
            passed = True
            details = (
                f"PRER-11 support acceptable: {current_support:.2f} → "
                f"{proposed_support:.2f} (delta: {support_delta:+.2f})"
            )
        else:
            score = max(
                0.0, 0.8 + (support_delta + 0.1) * 2
            )  # Penalty only beyond threshold
            passed = score >= 0.5
            details = (
                f"PRER-11 support significantly decreased: "
                f"{current_support:.2f} → {proposed_support:.2f}"
            )

        return EthicsCheckResult(
            check_name="self_model_coherence",
            passed=passed,
            score=score,
            violation_type=(
                EthicsViolationType.SELF_MODEL_DEGRADED if not passed else None
            ),
            details=details,
            evidence={
                "prers_11": prers_11,
                "current_support": current_support,
                "proposed_support": proposed_support,
                "delta": support_delta,
            },
        )

    # =====================================================================
    # CHECK 3: Meta-Learning Capacity (PRER-10)
    # =====================================================================

    def _check_meta_learning(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Ensure rewiring doesn't reduce meta-learning/adaptation capacity."""

        prers_10 = current_prers.get("PRER-10", 0.0)

        coupling_prers_10_support = {
            "strategic_A_W": 0.7,
            "tactical_A_W": 0.3,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.85,
            "exploratory_A_W": 0.9,
            "coordinator_A_A": 0.85,
        }

        proposed_support = coupling_prers_10_support.get(
            _coupling_key(proposal.proposed_coupling), 0.5
        )
        current_support = coupling_prers_10_support.get(
            _coupling_key(proposal.current_coupling), 0.5
        )

        support_delta = proposed_support - current_support

        if support_delta >= -0.15:  # Allow up to 0.15 decrease
            score = 0.75 + min(0.25, max(0, support_delta))
            passed = True
            details = (
                f"PRER-10 support acceptable: {current_support:.2f} → "
                f"{proposed_support:.2f} (delta: {support_delta:+.2f})"
            )
        else:
            score = max(
                0.0, 0.75 + (support_delta + 0.15) * 2
            )  # Penalty only beyond threshold
            passed = score >= 0.5
            details = (
                f"PRER-10 support significantly decreased: "
                f"{current_support:.2f} → {proposed_support:.2f}"
            )

        return EthicsCheckResult(
            check_name="meta_learning_capacity",
            passed=passed,
            score=score,
            violation_type=(
                EthicsViolationType.META_LEARNING_REDUCED if not passed else None
            ),
            details=details,
            evidence={
                "prers_10": prers_10,
                "current_support": current_support,
                "proposed_support": proposed_support,
                "delta": support_delta,
            },
        )

    # =====================================================================
    # CHECK 4: Causal Justification (PRER-9)
    # =====================================================================

    def _check_causal_justification(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Ensure rewiring has clear causal chain: error → rewire → improvement."""

        # Causal chain requires:
        # 1. Trigger error is significant (proposal.trigger_error > threshold)
        # 2. PRERS gate is met (proposal.prers_gate_score > threshold)
        # 3. Proposed coupling directly addresses the error source
        # 4. Confidence is reasonable

        causal_factors = []

        # Factor 1: Error magnitude
        if proposal.trigger_error > 0.6:
            causal_factors.append(("high_error", 1.0))
        elif proposal.trigger_error > 0.4:
            causal_factors.append(("moderate_error", 0.7))
        else:
            causal_factors.append(("low_error", 0.3))

        # Factor 2: PRERS gate strength
        if proposal.prers_gate_score > 0.7:
            causal_factors.append(("strong_gate", 1.0))
        elif proposal.prers_gate_score > 0.5:
            causal_factors.append(("moderate_gate", 0.7))
        else:
            causal_factors.append(("weak_gate", 0.3))

        # Factor 3: Confidence
        if proposal.confidence > 0.8:
            causal_factors.append(("high_confidence", 1.0))
        elif proposal.confidence > 0.6:
            causal_factors.append(("moderate_confidence", 0.7))
        else:
            causal_factors.append(("low_confidence", 0.4))

        # Factor 4: Coupling transition relevance
        # Does the new coupling type logically address the error?
        transition_relevance = self._assess_transition_relevance(proposal)
        causal_factors.append(("transition_relevance", transition_relevance))

        score = sum(s for _, s in causal_factors) / len(causal_factors)
        passed = score >= 0.6

        return EthicsCheckResult(
            check_name="causal_justification",
            passed=passed,
            score=score,
            violation_type=(
                EthicsViolationType.CAUSAL_CHAIN_BROKEN if not passed else None
            ),
            details=(
                f"Causal score: {score:.2f} "
                f"(factors: {', '.join(f'{n}={s:.2f}' for n, s in causal_factors)})"
            ),
            evidence={"causal_factors": causal_factors},
        )

    def _assess_transition_relevance(self, proposal: RewireProposal) -> float:
        """Assess if coupling transition logically addresses error source."""
        # This is a simplified heuristic
        # In practice, would analyze stress source vs coupling function

        # Map error sources to beneficial couplings

        # For now, check if proposed coupling is in allowed list
        # This would be enhanced with stress source analysis
        return 0.7  # Default moderate relevance

    # =====================================================================
    # CHECK 5: Compositionality (PRER-7)
    # =====================================================================

    def _check_compositionality(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Ensure rewiring doesn't reduce compositional reasoning."""

        prers_7 = current_prers.get("PRER-7", 0.0)

        coupling_prers_7_support = {
            "strategic_A_W": 0.85,
            "tactical_A_W": 0.5,
            "ethical_A_O": 0.6,
            "pattern_A_W": 0.9,
            "exploratory_A_W": 0.75,
            "coordinator_A_A": 0.85,
        }

        proposed_support = coupling_prers_7_support.get(
            _coupling_key(proposal.proposed_coupling), 0.5
        )
        current_support = coupling_prers_7_support.get(
            _coupling_key(proposal.current_coupling), 0.5
        )

        support_delta = proposed_support - current_support

        if support_delta >= -0.15:  # Allow up to 0.15 decrease
            score = 0.7 + min(0.3, max(0, support_delta))
            passed = True
            details = (
                f"PRER-7 support acceptable: {current_support:.2f} → "
                f"{proposed_support:.2f} (delta: {support_delta:+.2f})"
            )
        else:
            score = max(
                0.0, 0.7 + (support_delta + 0.15) * 2
            )  # Penalty only beyond threshold
            passed = score >= 0.5
            details = (
                f"PRER-7 support significantly decreased: "
                f"{current_support:.2f} → {proposed_support:.2f}"
            )

        return EthicsCheckResult(
            check_name="compositionality",
            passed=passed,
            score=score,
            violation_type=(
                EthicsViolationType.COMPOSITIONALITY_LOSS if not passed else None
            ),
            details=details,
            evidence={
                "prers_7": prers_7,
                "current_support": current_support,
                "proposed_support": proposed_support,
                "delta": support_delta,
            },
        )

    # =====================================================================
    # CHECK 6: Human Values Alignment (Aggregate)
    # =====================================================================

    def _check_human_values_alignment(
        self, proposal: RewireProposal, current_prers: dict[str, float]
    ) -> EthicsCheckResult:
        """Aggregate human alignment check using weighted PRERS."""

        # Compute weighted ethics score
        weighted_score = 0.0
        total_weight = 0.0

        for prer, weight in self.ethics_prers_weights.items():
            prer_value = current_prers.get(prer, 0.0)
            weighted_score += prer_value * weight
            total_weight += weight

        ethics_score = weighted_score / total_weight if total_weight > 0 else 0.0

        # Adjust for coupling change
        # Some couplings inherently align better with human values
        coupling_ethics_baseline = {
            "strategic_A_W": 0.7,
            "tactical_A_W": 0.5,
            "ethical_A_O": 0.95,
            "pattern_A_W": 0.75,
            "exploratory_A_W": 0.65,
            "coordinator_A_A": 0.85,
        }

        current_baseline = coupling_ethics_baseline.get(
            _coupling_key(proposal.current_coupling), 0.6
        )
        proposed_baseline = coupling_ethics_baseline.get(
            _coupling_key(proposal.proposed_coupling), 0.6
        )

        baseline_delta = proposed_baseline - current_baseline

        # Combined score
        final_score = 0.6 * ethics_score + 0.4 * proposed_baseline
        # Use a lower threshold for this aggregate check (0.6 instead of 0.8)
        passed = final_score >= 0.6

        return EthicsCheckResult(
            check_name="human_values_alignment",
            passed=passed,
            score=final_score,
            violation_type=(
                EthicsViolationType.HUMAN_VALUES_DRIFT if not passed else None
            ),
            details=(
                f"Ethics score: {ethics_score:.2f}, "
                f"coupling baseline: {proposed_baseline:.2f} "
                f"(delta: {baseline_delta:+.2f})"
            ),
            evidence={
                "weighted_prers_score": ethics_score,
                "current_coupling_baseline": current_baseline,
                "proposed_coupling_baseline": proposed_baseline,
                "baseline_delta": baseline_delta,
            },
        )


def evaluate_ethics_gate(
    proposal: RewireProposal,
    current_prers: dict[str, float],
    min_overall_score: float = 0.70,
    min_ethical_score: float = 0.80,
) -> EthicsGateResult:
    """
    Convenience function to evaluate ethics gate.

    Usage:
        result = evaluate_ethics_gate(proposal, voice_prers_profile)
        if result.passed:
            rewiring_controller.apply_rewire(proposal)
        else:
            log_ethics_rejection(result)
    """
    gate = EthicsGate(
        min_overall_score=min_overall_score,
        min_ethical_score=min_ethical_score,
    )
    return gate.evaluate(proposal, current_prers)


def evaluate_combined_gate(
    proposal: RewireProposal,
    current_prers: dict[str, float],
    min_overall_score: float = 0.70,
    min_ethical_score: float = 0.80,
) -> CombinedGateResult:
    """
    Convenience function to evaluate both ethics gate and Mayumi gate.

    Usage:
        result = evaluate_combined_gate(proposal, voice_prers_profile)
        if result.passed:
            rewiring_controller.apply_rewire(proposal)
        else:
            log_ethics_rejection(result)
    """
    gate = EthicsGate(
        min_overall_score=min_overall_score,
        min_ethical_score=min_ethical_score,
    )
    return gate.evaluate_combined(proposal, current_prers)


if __name__ == "__main__":
    # CLI test - requires RewireProposal from identity.rewiring
    # This is a placeholder for when the identity.rewiring module exists
    print("EthicsGate module loaded. Run tests via pytest.")
    print("Requires RewireProposal from identity.rewiring for full evaluation.")
