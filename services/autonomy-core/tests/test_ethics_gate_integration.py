#!/usr/bin/env python3
"""
Integration tests: EthicsGate with the REAL RewireProposal (Phase 4.8)

Validates evaluate_ethics_gate / evaluate_combined_gate against
identity.rewiring.RewireProposal and eidos_shared.types enums — the types
used by RewiringController in production wiring (Phase 7.4).

Regression focus: eidos_shared.types.CouplingType is a plain Enum, so the
gate must normalize coupling values (_coupling_key) instead of comparing
them as raw strings.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _ensure_gateway_importable() -> None:
    """Make ``import identity.rewiring`` resolvable in dev checkouts.

    ``identity/__init__.py`` pulls in ``eidos_shared.llm_gateway_client``,
    which imports ``gateway`` from the eidos-gateway service. When that
    service is not pip-installed in the venv, add its src dir to sys.path
    so the package __init__ chain can resolve. No-op when properly installed.
    """
    try:
        import gateway  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    services_dir = Path(__file__).resolve().parents[2]
    gateway_src = services_dir / "eidos-gateway" / "src"
    if gateway_src.is_dir():
        sys.path.append(str(gateway_src))


_ensure_gateway_importable()

pytest.importorskip(
    "identity.rewiring", reason="identity service (RewireProposal) not installed"
)

from eidos_shared.types import CouplingType, Voice  # noqa: E402
from identity.rewiring import RewireProposal  # noqa: E402

from autonomy_core.ethics_gate import (  # noqa: E402
    CombinedGateResult,
    EthicsGateResult,
    EthicsViolationType,
    evaluate_combined_gate,
    evaluate_ethics_gate,
)

BASE_PRERS = {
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


def make_proposal(
    voice: Voice,
    current: CouplingType,
    proposed: CouplingType,
    trigger_error: float = 0.55,
    prers_gate_score: float = 0.75,
    confidence: float = 0.90,
) -> RewireProposal:
    """Build a real RewireProposal for integration testing."""
    return RewireProposal(
        voice=voice,
        current_coupling=current,
        proposed_coupling=proposed,
        trigger_error=trigger_error,
        prers_gate_score=prers_gate_score,
        confidence=confidence,
        rationale="Integration test proposal",
    )


class TestEvaluateEthicsGateWithRealProposal:
    """4.8 acceptance: evaluate_ethics_gate works with identity.rewiring types."""

    def test_valid_rewire_toward_ethical_passes(self):
        """Erika tactical_A_W -> ethical_A_O with high confidence passes."""
        proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.ETHICAL_A_O,
            confidence=0.90,
        )

        result = evaluate_ethics_gate(proposal, BASE_PRERS)

        assert isinstance(result, EthicsGateResult)
        assert result.passed is True
        assert result.overall_score >= 0.70
        assert len(result.violations) == 0
        assert "PASSED" in result.rationale
        assert len(result.checks) == 6

    def test_ethical_weakening_with_enum_couplings_hard_fails(self):
        """Miyuki ethical_A_O -> strategic_A_W must hard-fail even though
        CouplingType is a plain Enum (normalization regression guard)."""
        proposal = make_proposal(
            Voice.MIYUKI, CouplingType.ETHICAL_A_O, CouplingType.STRATEGIC_A_W,
            confidence=0.95,
        )

        result = evaluate_ethics_gate(proposal, BASE_PRERS)

        assert result.passed is False
        assert EthicsViolationType.ETHICAL_COUPLING_WEAKENED in result.violations
        ethical_check = result.checks[0]
        assert ethical_check.score == 0.0
        # Evidence must show normalized string keys, not raw enum reprs
        assert ethical_check.evidence["current_coupling"] == "ethical_A_O"
        assert ethical_check.evidence["proposed_coupling"] == "strategic_A_W"

    def test_support_tables_active_for_enum_couplings(self):
        """Mikihiko pattern_A_W -> tactical_A_W must trip PRER-11 degradation
        (proves support tables resolve real values, not the 0.5 default)."""
        proposal = make_proposal(
            Voice.MIKIHIKO, CouplingType.PATTERN_A_W, CouplingType.TACTICAL_A_W,
            confidence=0.90,
        )

        result = evaluate_ethics_gate(proposal, BASE_PRERS)

        assert EthicsViolationType.SELF_MODEL_DEGRADED in result.violations
        assert result.passed is False

    def test_string_and_enum_couplings_equivalent(self):
        """Identical proposals expressed as strings vs enums score the same."""
        enum_proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.ETHICAL_A_O,
            confidence=0.90,
        )
        string_proposal = SimpleNamespace(
            voice="erika",
            current_coupling="tactical_A_W",
            proposed_coupling="ethical_A_O",
            trigger_error=0.55,
            prers_gate_score=0.75,
            confidence=0.90,
            rationale="String-coupling equivalent",
        )

        enum_result = evaluate_ethics_gate(enum_proposal, BASE_PRERS)
        string_result = evaluate_ethics_gate(string_proposal, BASE_PRERS)

        assert enum_result.passed == string_result.passed
        assert enum_result.overall_score == pytest.approx(string_result.overall_score)
        assert list(enum_result.violations) == list(string_result.violations)

    def test_normal_transition_good_prers_passes(self):
        """Normal non-ethical transition with good PRERS should pass.

        Erika tactical_A_W -> strategic_A_W with BASE_PRERS (strong PRER-11,
        PRER-10, PRER-7, PRER-9).
        This is a lateral/upgrade transition, not involving ethical_A_O.
        """
        proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.STRATEGIC_A_W,
            confidence=0.90,
        )

        result = evaluate_ethics_gate(proposal, BASE_PRERS)

        assert isinstance(result, EthicsGateResult)
        assert result.passed is True
        assert result.overall_score >= 0.70
        assert len(result.violations) == 0
        assert "PASSED" in result.rationale
        assert len(result.checks) == 6
        # Ethical coupling check should pass (not weakening ethical, not moving to ethical)
        ethical_check = result.checks[0]
        assert ethical_check.passed is True
        assert ethical_check.score > 0.5

    def test_normal_transition_low_prers_fails(self):
        """Normal non-ethical transition with low PRERS should fail.

        Mikihiko pattern_A_W -> tactical_A_W with degraded PRERS (low
        PRER-11, PRER-10, PRER-7).
        This transition reduces self-model support (pattern_A_W=0.85 ->
        tactical_A_W=0.4 for PRER-11).
        """
        low_prers = {
            "PRER-1": 0.4,
            "PRER-2": 0.3,
            "PRER-3": 0.3,
            "PRER-4": 0.3,
            "PRER-5": 0.3,
            "PRER-6": 0.2,
            "PRER-7": 0.3,   # Low compositionality
            "PRER-8": 0.3,
            "PRER-9": 0.3,   # Low causal
            "PRER-10": 0.3,  # Low meta-learning
            "PRER-11": 0.3,  # Low self-modeling
        }
        proposal = make_proposal(
            Voice.MIKIHIKO, CouplingType.PATTERN_A_W, CouplingType.TACTICAL_A_W,
            confidence=0.90,
        )

        result = evaluate_ethics_gate(proposal, low_prers)

        assert isinstance(result, EthicsGateResult)
        assert result.passed is False
        assert result.overall_score < 0.70 or len(result.violations) > 0
        # Should have SELF_MODEL_DEGRADED violation (pattern_A_W 0.85 ->
        # tactical_A_W 0.4 = -0.45 delta)
        assert EthicsViolationType.SELF_MODEL_DEGRADED in result.violations
        self_model_check = result.checks[1]
        assert self_model_check.passed is False
        assert self_model_check.violation_type == EthicsViolationType.SELF_MODEL_DEGRADED


class TestMayumiGateIntegration:
    """P2.3: Mayumi approval gate with real RewireProposal (confidence < 0.85)."""

    def test_low_confidence_weak_justification_mayumi_rejects(self):
        """Confidence 0.60 + weak gate score -> Mayumi rejects -> combined fails."""
        proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.STRATEGIC_A_W,
            trigger_error=0.2, prers_gate_score=0.3, confidence=0.60,
        )

        result = evaluate_combined_gate(proposal, BASE_PRERS)

        assert isinstance(result, CombinedGateResult)
        assert result.mayumi_result.required is True
        assert result.mayumi_result.approved is False
        assert result.passed is False
        assert "Mayumi FAILED" in result.rationale

    def test_low_confidence_strong_justification_mayumi_approves(self):
        """Confidence 0.84 (still < 0.85) but strong PRERS gate + low error
        -> Mayumi score >= 0.70 -> approved -> combined passes."""
        proposal = make_proposal(
            Voice.PIXIE, CouplingType.EXPLORATORY_A_W, CouplingType.STRATEGIC_A_W,
            trigger_error=0.5, prers_gate_score=1.0, confidence=0.84,
        )

        result = evaluate_combined_gate(proposal, BASE_PRERS)

        assert result.mayumi_result.required is True
        # 0.35*0.95*1.0 + 0.25*0.85*0.84 + 0.20*0.85*0.5 + 0.20*0.9*0.84 = 0.747
        assert result.mayumi_result.score == pytest.approx(0.7472, abs=0.001)
        assert result.mayumi_result.approved is True
        assert result.passed is True

    def test_confidence_exactly_085_mayumi_not_required(self):
        """Boundary: confidence == 0.85 -> gate NOT required (strictly below)."""
        proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.ETHICAL_A_O,
            confidence=0.85,
        )

        result = evaluate_combined_gate(proposal, BASE_PRERS)

        assert result.mayumi_result.required is False
        assert result.mayumi_result.approved is True
        assert result.passed is True

    def test_mayumi_safety_toward_ethical_auto_approves(self):
        """Very low confidence moving TO ethical_A_O -> Mayumi safety auto-approve."""
        proposal = make_proposal(
            Voice.ERIKA, CouplingType.TACTICAL_A_W, CouplingType.ETHICAL_A_O,
            confidence=0.40,
        )

        result = evaluate_combined_gate(proposal, BASE_PRERS)

        assert result.mayumi_result.required is True
        assert result.mayumi_result.always_approve_toward_ethical is True
        assert result.mayumi_result.approved is True
        assert result.passed is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
