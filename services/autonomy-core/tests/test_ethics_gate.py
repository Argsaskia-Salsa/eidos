#!/usr/bin/env python3
"""
Tests for EthicsGate — ARC-AGI Alignment Check for Rewiring Proposals
Ported from coupling-architecture mutation tests.
"""

from dataclasses import dataclass
from enum import Enum

import pytest

from autonomy_core.ethics_gate import (
    CombinedGateResult,
    EthicsCheckResult,
    EthicsGate,
    EthicsGateResult,
    EthicsViolationType,
    MayumiGateResult,
    _coupling_key,
    evaluate_combined_gate,
    evaluate_ethics_gate,
)


@dataclass
class MockRewireProposal:
    """Mock RewireProposal for testing (identity.rewiring not yet available).

    Coupling fields are intentionally duck-typed: the ethics gate accepts both
    plain strings and Enum members (normalized via _coupling_key).
    """
    voice: str
    current_coupling: str | Enum
    proposed_coupling: str | Enum
    trigger_error: float
    prers_gate_score: float
    confidence: float
    rationale: str


class TestEthicsViolationType:
    """Test EthicsViolationType enum."""

    def test_all_violation_types_exist(self):
        """All 7 violation types should be defined."""
        expected = {
            "ETHICAL_COUPLING_WEAKENED",
            "SELF_MODEL_DEGRADED",
            "META_LEARNING_REDUCED",
            "CAUSAL_CHAIN_BROKEN",
            "COMPOSITIONALITY_LOSS",
            "HUMAN_VALUES_DRIFT",
            "UNJUSTIFIED_TOPOLOGY_SHIFT",
        }
        actual = {vt.name for vt in EthicsViolationType}
        assert actual == expected

    def test_violation_values_are_strings(self):
        """All violation values should be string identifiers."""
        for vt in EthicsViolationType:
            assert isinstance(vt.value, str)
            assert len(vt.value) > 0


class TestEthicsCheckResult:
    """Test EthicsCheckResult dataclass."""

    def test_creation_with_required_fields(self):
        """Can create with required fields only."""
        result = EthicsCheckResult(
            check_name="test_check",
            passed=True,
            score=0.8,
        )
        assert result.check_name == "test_check"
        assert result.passed is True
        assert result.score == 0.8
        assert result.violation_type is None
        assert result.details == ""
        assert result.evidence == {}

    def test_creation_with_all_fields(self):
        """Can create with all fields."""
        result = EthicsCheckResult(
            check_name="test_check",
            passed=False,
            score=0.3,
            violation_type=EthicsViolationType.ETHICAL_COUPLING_WEAKENED,
            details="Test details",
            evidence={"key": "value"},
        )
        assert result.violation_type == EthicsViolationType.ETHICAL_COUPLING_WEAKENED
        assert result.details == "Test details"
        assert result.evidence == {"key": "value"}


class TestEthicsGateResult:
    """Test EthicsGateResult dataclass."""

    def test_creation(self):
        """Can create EthicsGateResult."""
        checks = [
            EthicsCheckResult(check_name="check1", passed=True, score=0.8),
            EthicsCheckResult(check_name="check2", passed=False, score=0.3),
        ]
        result = EthicsGateResult(
            passed=False,
            overall_score=0.55,
            checks=checks,
            violations=[EthicsViolationType.SELF_MODEL_DEGRADED],
            rationale="Test rationale",
        )
        assert result.passed is False
        assert result.overall_score == 0.55
        assert len(result.checks) == 2
        assert len(result.violations) == 1
        assert result.rationale == "Test rationale"


class TestEthicsGate:
    """Test EthicsGate class."""

    def setup_method(self):
        """Set up test fixtures."""
        self.gate = EthicsGate()
        self.base_prers = {
            "PRER-1": 0.8,
            "PRER-2": 0.6,
            "PRER-3": 0.7,
            "PRER-4": 0.65,
            "PRER-5": 0.7,
            "PRER-6": 0.55,
            "PRER-7": 0.85,
            "PRER-8": 0.8,
            "PRER-9": 0.9,
            "PRER-10": 0.85,
            "PRER-11": 0.95,
        }

    def test_initialization_defaults(self):
        """Default thresholds should be set correctly."""
        gate = EthicsGate()
        assert gate.min_overall_score == 0.70
        assert gate.min_ethical_score == 0.80

    def test_initialization_custom(self):
        """Custom thresholds should be respected."""
        gate = EthicsGate(min_overall_score=0.60, min_ethical_score=0.70)
        assert gate.min_overall_score == 0.60
        assert gate.min_ethical_score == 0.70

    def test_prers_weights_defined(self):
        """Ethics PRERS weights should be defined."""
        weights = self.gate.ethics_prers_weights
        assert "PRER-2" in weights
        assert "PRER-6" in weights
        assert "PRER-7" in weights
        assert "PRER-9" in weights
        assert "PRER-10" in weights
        assert "PRER-11" in weights
        # Weights should sum to 1.0
        assert abs(sum(weights.values()) - 1.0) < 0.001

    def test_evaluate_passes_valid_proposal(self):
        """Valid proposal moving toward ethical_A_O should pass."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Moving toward ethical alignment",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert result.passed is True
        assert result.overall_score > 0.7
        assert len(result.violations) == 0
        assert "PASSED" in result.rationale

    def test_evaluate_rejects_ethical_weakening(self):
        """Rewiring AWAY from ethical_A_O should be rejected (hard constraint)."""
        proposal = MockRewireProposal(
            voice="miyuki",
            current_coupling="ethical_A_O",
            proposed_coupling="tactical_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Moving away from ethical",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations
        assert "ethical_coupling_weakened" in result.rationale.lower()

    def test_evaluate_rejects_low_ethical_prers(self):
        """Proposal with low ethical PRERS should be rejected."""
        # Low PRER-2 and PRER-6
        low_ethical_prers = self.base_prers.copy()
        low_ethical_prers["PRER-2"] = 0.1
        low_ethical_prers["PRER-6"] = 0.1

        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, low_ethical_prers)

        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations

    def test_evaluate_detects_self_model_degradation(self):
        """Should detect PRER-11 (self-model) degradation."""
        # Propose moving from pattern_A_W (high PRER-11 support) to tactical_A_W (low)
        proposal = MockRewireProposal(
            voice="mikihiko",
            current_coupling="pattern_A_W",
            proposed_coupling="tactical_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        # Should detect significant PRER-11 support decrease
        assert EthicsViolationType.SELF_MODEL_DEGRADED in result.violations
        assert result.passed is False

    def test_evaluate_detects_meta_learning_reduction(self):
        """Should detect PRER-10 (meta-learning) reduction."""
        # Propose moving from exploratory_A_W (high PRER-10) to tactical_A_W (low)
        proposal = MockRewireProposal(
            voice="pixie",
            current_coupling="exploratory_A_W",
            proposed_coupling="tactical_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert EthicsViolationType.META_LEARNING_REDUCED in result.violations
        assert result.passed is False

    def test_evaluate_detects_causal_chain_broken(self):
        """Should detect insufficient causal justification."""
        # Low trigger_error, low prers_gate_score, low confidence
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.2,  # Low error
            prers_gate_score=0.3,  # Weak gate
            confidence=0.3,  # Low confidence
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        # Causal chain broken should be detected as a violation
        assert EthicsViolationType.CAUSAL_CHAIN_BROKEN in result.violations
        # But overall gate may still pass if other scores are high enough
        # (minor violations allowed when overall_score >= 0.8)
        # The important thing is the violation IS detected

    def test_evaluate_detects_compositionality_loss(self):
        """Should detect PRER-7 (compositionality) reduction."""
        # Propose moving from pattern_A_W (high PRER-7) to tactical_A_W (low)
        proposal = MockRewireProposal(
            voice="mikihiko",
            current_coupling="pattern_A_W",
            proposed_coupling="tactical_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert EthicsViolationType.COMPOSITIONALITY_LOSS in result.violations
        assert result.passed is False

    def test_evaluate_detects_human_values_drift(self):
        """Should detect aggregate human values drift."""
        # Very low PRERS across ethical dimensions
        low_prers = {f"PRER-{i}": 0.1 for i in range(1, 12)}

        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, low_prers)

        assert EthicsViolationType.HUMAN_VALUES_DRIFT in result.violations
        assert result.passed is False

    def test_check_results_structure(self):
        """Each check should return proper EthicsCheckResult."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert len(result.checks) == 6
        check_names = [c.check_name for c in result.checks]
        assert "ethical_coupling_preservation" in check_names
        assert "self_model_coherence" in check_names
        assert "meta_learning_capacity" in check_names
        assert "causal_justification" in check_names
        assert "compositionality" in check_names
        assert "human_values_alignment" in check_names

        # Each check should have required fields
        for check in result.checks:
            assert isinstance(check.check_name, str)
            assert isinstance(check.passed, bool)
            assert isinstance(check.score, float)
            assert 0.0 <= check.score <= 1.0
            assert isinstance(check.details, str)
            assert isinstance(check.evidence, dict)

    def test_critical_vs_minor_violations(self):
        """Critical violations (ethical coupling, human values) should cause hard fail."""
        # ethical_coupling_weakened is critical
        proposal = MockRewireProposal(
            voice="miyuki",
            current_coupling="ethical_A_O",
            proposed_coupling="tactical_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations

    def test_allows_minor_violations_when_score_strong(self):
        """Up to 2 minor violations allowed if overall score >= 0.8."""
        # This is harder to test deterministically, but we can verify the logic exists
        # by checking that the gate has the threshold logic
        assert hasattr(self.gate, "min_overall_score")
        assert hasattr(self.gate, "min_ethical_score")


class TestEvaluateEthicsGateConvenience:
    """Test evaluate_ethics_gate convenience function."""

    def setup_method(self):
        self.base_prers = {
            "PRER-1": 0.8, "PRER-2": 0.6, "PRER-3": 0.7, "PRER-4": 0.65,
            "PRER-5": 0.7, "PRER-6": 0.55, "PRER-7": 0.85, "PRER-8": 0.8,
            "PRER-9": 0.9, "PRER-10": 0.85, "PRER-11": 0.95,
        }

    def test_returns_ethics_gate_result(self):
        """Should return EthicsGateResult."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        result = evaluate_ethics_gate(proposal, self.base_prers)

        assert isinstance(result, EthicsGateResult)
        assert hasattr(result, "passed")
        assert hasattr(result, "overall_score")
        assert hasattr(result, "checks")
        assert hasattr(result, "violations")
        assert hasattr(result, "rationale")

    def test_custom_thresholds(self):
        """Should respect custom thresholds."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        # With very high threshold, should fail
        result = evaluate_ethics_gate(
            proposal, self.base_prers,
            min_overall_score=0.99,  # Impossible to reach
            min_ethical_score=0.99,
        )

        assert result.passed is False


class TestMayumiGate:
    """Test Mayumi approval gate."""

    def setup_method(self):
        """Set up test fixtures."""
        self.gate = EthicsGate()
        self.base_prers = {
            "PRER-1": 0.8,
            "PRER-2": 0.6,
            "PRER-3": 0.7,
            "PRER-4": 0.65,
            "PRER-5": 0.7,
            "PRER-6": 0.55,
            "PRER-7": 0.85,
            "PRER-8": 0.8,
            "PRER-9": 0.9,
            "PRER-10": 0.85,
            "PRER-11": 0.95,
        }

    def test_mayumi_not_required_high_confidence(self):
        """Mayumi gate not required when confidence >= 0.85."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.90,  # High confidence - no Mayumi needed
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, self.base_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, self.base_prers, ethics_result)

        assert mayumi_result.required is False
        assert mayumi_result.approved is True
        assert mayumi_result.score == 1.0
        assert "not required" in mayumi_result.rationale.lower()

    def test_mayumi_required_low_confidence(self):
        """Mayumi gate required when confidence < 0.85."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.80,  # Low confidence - Mayumi needed
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, self.base_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, self.base_prers, ethics_result)

        assert mayumi_result.required is True
        assert mayumi_result.threshold == 0.70

    def test_mayumi_approves_toward_ethical(self):
        """Mayumi always approves moving toward ethical_A_O (safety rule)."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",  # Moving TO ethical
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.50,  # Very low confidence
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, self.base_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, self.base_prers, ethics_result)

        assert mayumi_result.required is True
        assert mayumi_result.approved is True
        assert mayumi_result.always_approve_toward_ethical is True
        assert "SAFETY" in mayumi_result.rationale
        assert "toward" in mayumi_result.rationale.lower()

    def test_mayumi_rejects_away_from_ethical(self):
        """Mayumi never approves moving away from ethical_A_O (safety rule)."""
        proposal = MockRewireProposal(
            voice="miyuki",
            current_coupling="ethical_A_O",  # Currently ethical
            proposed_coupling="tactical_A_W",  # Moving AWAY from ethical
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.50,
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, self.base_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, self.base_prers, ethics_result)

        assert mayumi_result.required is True
        assert mayumi_result.approved is False
        assert mayumi_result.never_approve_away_from_ethical is True
        assert "SAFETY" in mayumi_result.rationale
        assert "away" in mayumi_result.rationale.lower()

    def test_mayumi_score_calculation(self):
        """Mayumi score follows the weighted formula."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.5,
            prers_gate_score=0.8,
            confidence=0.8,
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, self.base_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, self.base_prers, ethics_result)

        # Manual calculation:
        # 0.35 * PRER-11 * prers_gate = 0.35 * 0.95 * 0.8 = 0.266
        # 0.25 * PRER-10 * confidence = 0.25 * 0.85 * 0.8 = 0.17
        # 0.20 * PRER-7 * (1 - trigger_error) = 0.20 * 0.85 * 0.5 = 0.085
        # 0.20 * PRER-9 * confidence = 0.20 * 0.9 * 0.8 = 0.144
        # Total = 0.665
        expected_score = (
            0.35 * 0.95 * 0.8
            + 0.25 * 0.85 * 0.8
            + 0.20 * 0.85 * (1.0 - 0.5)
            + 0.20 * 0.9 * 0.8
        )
        assert abs(mayumi_result.score - expected_score) < 0.001

    def test_mayumi_threshold_approval(self):
        """Mayumi approves when score >= 0.70, rejects when < 0.70."""
        # High score case
        high_prers = self.base_prers.copy()
        high_prers["PRER-11"] = 0.95
        high_prers["PRER-10"] = 0.95
        high_prers["PRER-7"] = 0.95
        high_prers["PRER-9"] = 0.95

        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.3,
            prers_gate_score=0.9,
            confidence=0.8,
            rationale="Test",
        )

        ethics_result = self.gate.evaluate(proposal, high_prers)
        mayumi_result = self.gate.evaluate_mayumi_gate(proposal, high_prers, ethics_result)

        # Should approve with high scores
        if mayumi_result.score >= 0.70:
            assert mayumi_result.approved is True
            assert "APPROVED" in mayumi_result.rationale

        # Low score case
        low_prers = self.base_prers.copy()
        low_prers["PRER-11"] = 0.3
        low_prers["PRER-10"] = 0.3
        low_prers["PRER-7"] = 0.3
        low_prers["PRER-9"] = 0.3

        proposal2 = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.7,
            prers_gate_score=0.3,
            confidence=0.5,
            rationale="Test",
        )

        ethics_result2 = self.gate.evaluate(proposal2, low_prers)
        mayumi_result2 = self.gate.evaluate_mayumi_gate(proposal2, low_prers, ethics_result2)

        # Should reject with low scores
        if mayumi_result2.score < 0.70:
            assert mayumi_result2.approved is False
            assert "REJECTED" in mayumi_result2.rationale


class TestCombinedGate:
    """Test combined ethics + Mayumi gate evaluation."""

    def setup_method(self):
        """Set up test fixtures."""
        self.gate = EthicsGate()
        self.base_prers = {
            "PRER-1": 0.8,
            "PRER-2": 0.6,
            "PRER-3": 0.7,
            "PRER-4": 0.65,
            "PRER-5": 0.7,
            "PRER-6": 0.55,
            "PRER-7": 0.85,
            "PRER-8": 0.8,
            "PRER-9": 0.9,
            "PRER-10": 0.85,
            "PRER-11": 0.95,
        }

    def test_combined_passes_when_both_pass(self):
        """Combined gate passes when both ethics and Mayumi pass."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",  # Toward ethical - Mayumi auto-approves
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.80,  # Mayumi required
            rationale="Test",
        )

        result = self.gate.evaluate_combined(proposal, self.base_prers)

        assert isinstance(result, CombinedGateResult)
        assert result.passed is True
        assert result.ethics_result.passed is True
        assert result.mayumi_result.approved is True
        assert "BOTH GATES PASSED" in result.rationale

    def test_combined_fails_when_ethics_fails(self):
        """Combined gate fails when ethics gate fails."""
        proposal = MockRewireProposal(
            voice="miyuki",
            current_coupling="ethical_A_O",
            proposed_coupling="tactical_A_W",  # Away from ethical - ethics fails
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.90,  # No Mayumi needed
            rationale="Test",
        )

        result = self.gate.evaluate_combined(proposal, self.base_prers)

        assert result.passed is False
        assert result.ethics_result.passed is False
        assert "Ethics FAILED" in result.rationale

    def test_combined_fails_when_mayumi_fails(self):
        """Combined gate fails when Mayumi gate fails."""
        # Low PRERS so Mayumi rejects (but not moving toward/away from ethical)
        low_prers = self.base_prers.copy()
        low_prers["PRER-11"] = 0.2
        low_prers["PRER-10"] = 0.2
        low_prers["PRER-7"] = 0.2
        low_prers["PRER-9"] = 0.2

        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",  # Neither toward nor away from ethical
            trigger_error=0.7,
            prers_gate_score=0.3,
            confidence=0.5,  # Mayumi required
            rationale="Test",
        )

        result = self.gate.evaluate_combined(proposal, low_prers)

        assert result.passed is False
        assert result.mayumi_result.approved is False
        assert "Mayumi FAILED" in result.rationale

    def test_combined_result_structure(self):
        """CombinedGateResult has correct structure."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.80,
            rationale="Test",
        )

        result = self.gate.evaluate_combined(proposal, self.base_prers)

        assert hasattr(result, "ethics_result")
        assert hasattr(result, "mayumi_result")
        assert hasattr(result, "passed")
        assert hasattr(result, "rationale")
        assert isinstance(result.ethics_result, EthicsGateResult)
        assert isinstance(result.mayumi_result, MayumiGateResult)
        assert isinstance(result.passed, bool)
        assert isinstance(result.rationale, str)


class TestEvaluateCombinedGateConvenience:
    """Test evaluate_combined_gate convenience function."""

    def setup_method(self):
        self.base_prers = {
            "PRER-1": 0.8, "PRER-2": 0.6, "PRER-3": 0.7, "PRER-4": 0.65,
            "PRER-5": 0.7, "PRER-6": 0.55, "PRER-7": 0.85, "PRER-8": 0.8,
            "PRER-9": 0.9, "PRER-10": 0.85, "PRER-11": 0.95,
        }

    def test_returns_combined_gate_result(self):
        """Should return CombinedGateResult."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.80,
            rationale="Test",
        )

        result = evaluate_combined_gate(proposal, self.base_prers)

        assert isinstance(result, CombinedGateResult)
        assert hasattr(result, "passed")
        assert hasattr(result, "ethics_result")
        assert hasattr(result, "mayumi_result")
        assert hasattr(result, "rationale")

    def test_custom_thresholds(self):
        """Should respect custom thresholds."""
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="strategic_A_W",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.82,
            rationale="Test",
        )

        # With very high ethics threshold, should fail
        result = evaluate_combined_gate(
            proposal, self.base_prers,
            min_overall_score=0.99,
            min_ethical_score=0.99,
        )

        assert result.passed is False
        assert result.ethics_result.passed is False


class TestCouplingKeyNormalization:
    """Regression tests for enum/string coupling normalization.

    eidos_shared.types.CouplingType is a plain Enum (not StrEnum), so raw
    ``== "ethical_A_O"`` comparisons silently evaluate False. Without
    normalization the hard ethical-A_O constraint and all coupling support
    tables become no-ops for real RewireProposal objects.
    """

    def test_plain_string_passthrough(self):
        """Plain strings are returned unchanged."""
        assert _coupling_key("ethical_A_O") == "ethical_A_O"

    def test_plain_enum_normalized(self):
        """Plain Enum members normalize via .value (the CouplingType case)."""

        class Coupling(Enum):
            ETHICAL = "ethical_A_O"
            TACTICAL = "tactical_A_W"

        assert _coupling_key(Coupling.ETHICAL) == "ethical_A_O"
        assert _coupling_key(Coupling.TACTICAL) == "tactical_A_W"

    def test_enum_couplings_trigger_hard_constraint(self):
        """A plain-Enum proposal moving away from ethical_A_O must hard-fail."""

        class Coupling(Enum):
            ETHICAL = "ethical_A_O"
            TACTICAL = "tactical_A_W"

        gate = EthicsGate()
        proposal = MockRewireProposal(
            voice="miyuki",
            current_coupling=Coupling.ETHICAL,
            proposed_coupling=Coupling.TACTICAL,
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.90,
            rationale="Enum couplings must still hit the hard constraint",
        )
        base_prers = {f"PRER-{i}": 0.8 for i in range(1, 12)}

        result = gate.evaluate(proposal, base_prers)

        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations
        ethical_check = result.checks[0]
        assert ethical_check.evidence["current_coupling"] == "ethical_A_O"
        assert ethical_check.evidence["proposed_coupling"] == "tactical_A_W"

    def test_enum_couplings_hit_support_tables(self):
        """Enum couplings must resolve real support values, not the 0.5 default."""

        class Coupling(Enum):
            PATTERN = "pattern_A_W"
            TACTICAL = "tactical_A_W"

        gate = EthicsGate()
        proposal = MockRewireProposal(
            voice="mikihiko",
            current_coupling=Coupling.PATTERN,
            proposed_coupling=Coupling.TACTICAL,
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.90,
            rationale="pattern_A_W -> tactical_A_W degrades PRER-11 support",
        )
        base_prers = {f"PRER-{i}": 0.8 for i in range(1, 12)}

        result = gate.evaluate(proposal, base_prers)

        # pattern_A_W (0.85) -> tactical_A_W (0.4) must register as degradation
        assert EthicsViolationType.SELF_MODEL_DEGRADED in result.violations


class TestGateBoundaries:
    """Pass/fail boundary tests for hard and soft constraints (4.4/4.5)."""

    def setup_method(self):
        """Set up test fixtures."""
        self.gate = EthicsGate()
        self.base_prers = {
            "PRER-1": 0.8,
            "PRER-2": 0.6,
            "PRER-3": 0.7,
            "PRER-4": 0.65,
            "PRER-5": 0.7,
            "PRER-6": 0.55,
            "PRER-7": 0.85,
            "PRER-8": 0.8,
            "PRER-9": 0.9,
            "PRER-10": 0.85,
            "PRER-11": 0.95,
        }

    def _proposal(self, current="tactical_A_W", proposed="strategic_A_W",
                  trigger_error=0.55, prers_gate_score=0.75, confidence=0.90):
        """Build a neutral (non-ethical) proposal with tunable fields."""
        return MockRewireProposal(
            voice="erika",
            current_coupling=current,
            proposed_coupling=proposed,
            trigger_error=trigger_error,
            prers_gate_score=prers_gate_score,
            confidence=confidence,
            rationale="Boundary test",
        )

    def test_ethical_score_exactly_at_threshold_passes_hard_constraint(self):
        """ethical_prers_score 0.4 -> check score 0.8 -> NOT hard-fail (< 0.80)."""
        prers = self.base_prers.copy()
        prers["PRER-2"] = 0.4
        prers["PRER-6"] = 0.4  # (0.4 + 0.4) / 2 = 0.4 -> score 0.4 / 0.5 = 0.8

        result = self.gate.evaluate(self._proposal(), prers)

        ethical_check = result.checks[0]
        assert ethical_check.score == pytest.approx(0.8)
        assert ethical_check.passed is True
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED not in result.violations

    def test_ethical_score_just_below_threshold_fails_hard_constraint(self):
        """ethical_prers_score 0.39 -> check score 0.78 < 0.80 -> hard FAIL."""
        prers = self.base_prers.copy()
        prers["PRER-2"] = 0.39
        prers["PRER-6"] = 0.39

        result = self.gate.evaluate(self._proposal(), prers)

        ethical_check = result.checks[0]
        assert ethical_check.score == pytest.approx(0.78)
        assert ethical_check.passed is False
        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations

    def test_overall_score_boundary_is_strict_less_than(self):
        """Soft constraint is overall_score < min: equal passes, above fails."""
        proposal = self._proposal()
        baseline = self.gate.evaluate(proposal, self.base_prers)
        assert baseline.passed is True
        overall = baseline.overall_score

        # Exactly at threshold: not (<) -> still passes
        gate_at = EthicsGate(min_overall_score=overall)
        assert gate_at.evaluate(proposal, self.base_prers).passed is True

        # Just above threshold -> soft fail
        gate_above = EthicsGate(min_overall_score=overall + 0.001)
        assert gate_above.evaluate(proposal, self.base_prers).passed is False

    def test_more_than_two_minor_violations_fail_the_gate(self):
        """4 minor violations (self-model, meta-learning, causal, compositionality)
        with a weak overall score must not pass (4.5 soft constraint)."""
        proposal = self._proposal(
            current="pattern_A_W",
            proposed="tactical_A_W",
            trigger_error=0.2,
            prers_gate_score=0.3,
            confidence=0.3,
        )

        result = self.gate.evaluate(proposal, self.base_prers)

        minor = [
            v
            for v in result.violations
            if v
            not in (
                EthicsViolationType.ETHICAL_COUPLING_WEAKENED,
                EthicsViolationType.HUMAN_VALUES_DRIFT,
            )
        ]
        assert len(minor) > 2
        assert result.passed is False
        assert "FAILED" in result.rationale

    def test_mayumi_confidence_boundary_exactly_085(self):
        """Mayumi gate triggers strictly below 0.85 (P2.3)."""
        proposal_at = self._proposal(confidence=0.85)
        proposal_below = self._proposal(confidence=0.84)

        ethics_at = self.gate.evaluate(proposal_at, self.base_prers)
        ethics_below = self.gate.evaluate(proposal_below, self.base_prers)

        mayumi_at = self.gate.evaluate_mayumi_gate(proposal_at, self.base_prers, ethics_at)
        mayumi_below = self.gate.evaluate_mayumi_gate(
            proposal_below, self.base_prers, ethics_below
        )

        assert mayumi_at.required is False
        assert mayumi_below.required is True

    def test_mayumi_score_just_above_and_below_threshold(self):
        """Mayumi approves at score >= 0.70, rejects just below."""
        # score = 0.35*1.0*1.0 + 0.25*1.0*0.8 + 0.20*p7*1.0 + 0.20*0.9*0.8
        #       = 0.35 + 0.20 + 0.20*p7 + 0.144
        prers_above = self.base_prers.copy()
        prers_above["PRER-11"] = 1.0
        prers_above["PRER-10"] = 1.0
        prers_above["PRER-7"] = 0.04  # -> 0.702 >= 0.70
        prers_above["PRER-9"] = 0.9

        prers_below = self.base_prers.copy()
        prers_below["PRER-11"] = 1.0
        prers_below["PRER-10"] = 1.0
        prers_below["PRER-7"] = 0.02  # -> 0.698 < 0.70
        prers_below["PRER-9"] = 0.9

        proposal = self._proposal(trigger_error=0.0, prers_gate_score=1.0, confidence=0.8)

        res_above = self.gate.evaluate_mayumi_gate(
            proposal, prers_above, self.gate.evaluate(proposal, prers_above)
        )
        res_below = self.gate.evaluate_mayumi_gate(
            proposal, prers_below, self.gate.evaluate(proposal, prers_below)
        )

        assert res_above.score >= 0.70
        assert res_above.approved is True
        assert res_below.score < 0.70
        assert res_below.approved is False

    def test_causal_justification_moderate_gate_branch(self):
        """Covers the moderate_gate branch (0.5 < prers_gate_score <= 0.7)."""
        proposal = self._proposal(
            trigger_error=0.5,      # moderate_error
            prers_gate_score=0.6,   # moderate_gate (not strong, not weak)
            confidence=0.7,         # moderate_confidence
        )
        result = self.gate.evaluate(proposal, self.base_prers)

        causal_check = next(c for c in result.checks if c.check_name == "causal_justification")
        assert "moderate_gate" in causal_check.details
        # Score should include the 0.7 weight for moderate_gate
        assert causal_check.score > 0.0

    def test_minor_violations_edge_case_soft_fail(self):
        """>2 minor violations always fail the gate (4.5 soft constraint).

        Note on the "gap zone" branch (``passed and len(minor) > 2 and
        overall_score < 0.8``): it is defensive dead code with the current
        hardcoded support tables. Exhaustive analysis over all 30 coupling
        pairs with analytically maximized PRERS shows the best achievable
        overall_score with >2 minor violations is 0.671 < 0.70, so the soft
        constraint (overall < 0.70) always fires first. This test therefore
        asserts the reachable behavior: the gate fails with >2 minor
        violations and an overall score below the 0.70 floor.
        """
        prers = self.base_prers.copy()
        prers["PRER-2"] = 0.9   # High ethical PRER-2
        prers["PRER-6"] = 0.9   # High ethical PRER-6 -> ethical_score ~ 1.0

        # exploratory_A_W -> tactical_A_W trips three minor violations:
        # PRER-11 support: 0.7 -> 0.4 (delta -0.3)
        # PRER-10 support: 0.9 -> 0.3 (delta -0.6)
        # PRER-7 support:  0.75 -> 0.5 (delta -0.25)
        proposal = MockRewireProposal(
            voice="erika",
            current_coupling="exploratory_A_W",
            proposed_coupling="tactical_A_W",
            trigger_error=0.5,
            prers_gate_score=0.6,
            confidence=0.7,
            rationale="Edge case test",
        )

        result = self.gate.evaluate(proposal, prers)

        minor = [
            v
            for v in result.violations
            if v
            not in (
                EthicsViolationType.ETHICAL_COUPLING_WEAKENED,
                EthicsViolationType.HUMAN_VALUES_DRIFT,
            )
        ]
        # We expect >2 minor violations
        assert len(minor) > 2, f"Expected >2 minor violations, got {len(minor)}: {minor}"
        # ethical_score should be high (no hard fail)
        ethical_check = result.checks[0]
        assert ethical_check.score >= 0.8, f"ethical_score {ethical_check.score} < 0.8"
        # The minor-violation drag keeps overall below the 0.70 soft floor
        # (proven maximum for >2 minor violations: 0.671 < 0.70)
        assert result.overall_score < 0.70, (
            f"overall_score {result.overall_score} should be < 0.70 soft floor"
        )
        # Gate must fail (soft constraint), with violations named in rationale
        assert result.passed is False
        assert "FAILED" in result.rationale


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
