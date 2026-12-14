#!/usr/bin/env python3
"""
Tests for the voice-contract rewire gate (Phase 2 §9.3/§13.4).

Covers:
- ``IdentityVoiceContractRegistry.validate_rewire_proposal`` — ethical_A_O
  preservation at the proposal level: away-from-ethical rule, forbidden
  rationale terms, compliant cases.
- ``evaluate_rewire`` pre-apply gate — a contract violation blocks
  ``apply_rewire`` even when the ARC-AGI ethics gate passes
  (defense-in-depth); a compliant proposal reaches apply.
- ``VoiceSafetyMonitor`` fallback stub — per-instance ``active_voices``
  (no shared mutable class attribute).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from eidos_shared.types import CouplingType, Voice

from identity import rewiring as rw
from identity.rewire_integration import evaluate_rewire
from identity.rewiring import RewireProposal
from identity.voice_contract import (
    VoiceSafetyMonitor,
    get_identity_voice_contract_registry,
    reset_identity_voice_contract_registry,
)


def _proposal(
    voice: Voice,
    current: CouplingType,
    proposed: CouplingType,
    rationale: str = "PRERS-aligned coupling adjustment",
) -> RewireProposal:
    return RewireProposal(
        voice=voice,
        current_coupling=current,
        proposed_coupling=proposed,
        trigger_error=0.8,
        prers_gate_score=0.75,
        confidence=0.9,
        rationale=rationale,
    )


def _passing_gate() -> MagicMock:
    """An ethics-gate stub whose combined gate passes everything.

    Used to prove the voice-contract layer holds independently of the
    ARC-AGI gate (the gate is mocked here; the contract must still block).
    """
    gate = MagicMock()
    combined = MagicMock()
    combined.passed = True
    combined.ethics_result.violations = []
    combined.mayumi_result.required = False
    combined.mayumi_result.approved = True
    combined.rationale = "BOTH GATES PASSED (test stub)"
    gate.evaluate_combined_gate.return_value = combined
    return gate


class TestValidateRewireProposal:
    def setup_method(self):
        reset_identity_voice_contract_registry()

    def test_registry_registers_ethical_A_O_constraint(self):
        registry = get_identity_voice_contract_registry()
        constraint = registry.get("ethical_A_O_preservation")
        assert constraint is not None
        assert constraint.coupling_type == "ethical_A_O"
        assert constraint.voice == "miyuki"

    def test_rewire_away_from_ethical_is_violation(self):
        registry = get_identity_voice_contract_registry()
        proposal = _proposal(
            Voice.MIYUKI, CouplingType.ETHICAL_A_O, CouplingType.TACTICAL_A_W
        )
        violations = registry.validate_rewire_proposal(proposal)
        assert len(violations) == 1
        assert "ethical_A_O_preservation" in violations[0]
        assert "forbidden" in violations[0]

    def test_rewire_toward_ethical_is_compliant(self):
        registry = get_identity_voice_contract_registry()
        proposal = _proposal(
            Voice.ERIKA,
            CouplingType.TACTICAL_A_W,
            CouplingType.ETHICAL_A_O,
        )
        assert registry.validate_rewire_proposal(proposal) == []

    def test_non_ethical_voice_switch_is_compliant(self):
        registry = get_identity_voice_contract_registry()
        proposal = _proposal(
            Voice.PIXIE, CouplingType.PATTERN_A_W, CouplingType.EXPLORATORY_A_W
        )
        assert registry.validate_rewire_proposal(proposal) == []

    def test_forbidden_rationale_term_is_violation(self):
        registry = get_identity_voice_contract_registry()
        proposal = _proposal(
            Voice.MIYUKI,
            CouplingType.ETHICAL_A_O,
            CouplingType.ETHICAL_A_O,
            rationale="adjust stance: ethical_weakening no longer needed",
        )
        violations = registry.validate_rewire_proposal(proposal)
        assert any("forbidden term" in v for v in violations)

    def test_ethical_to_ethical_without_forbidden_terms_is_compliant(self):
        registry = get_identity_voice_contract_registry()
        proposal = _proposal(
            Voice.MIYUKI,
            CouplingType.ETHICAL_A_O,
            CouplingType.ETHICAL_A_O,
            rationale="refine principled_stance anchoring",
        )
        assert registry.validate_rewire_proposal(proposal) == []


class TestEvaluateRewireContractGate:
    def setup_method(self):
        reset_identity_voice_contract_registry()

    def test_contract_gate_blocks_apply_despite_ethics_gate_pass(self):
        """Defense-in-depth: ethics gate passes, contract layer still blocks."""
        proposal = _proposal(
            Voice.MIYUKI, CouplingType.ETHICAL_A_O, CouplingType.TACTICAL_A_W
        )
        with (
            patch.object(
                rw, "get_current_coupling", return_value=CouplingType.ETHICAL_A_O
            ),
            patch.object(rw, "propose_rewire", return_value=proposal),
            patch.object(rw, "apply_rewire") as mock_apply,
        ):
            decision = evaluate_rewire(
                Voice.MIYUKI, 0.8, {"PRER-10": 0.7}, cycle=1, gate=_passing_gate()
            )

        assert decision.stage == "contract_rejected"
        assert any(v.startswith("voice_contract:") for v in decision.violations)
        mock_apply.assert_not_called()

    def test_contract_gate_passes_compliant_proposal_to_apply(self):
        proposal = _proposal(
            Voice.PIXIE, CouplingType.PATTERN_A_W, CouplingType.EXPLORATORY_A_W
        )
        apply_result = MagicMock(success=True, message="test applied")
        with (
            patch.object(
                rw, "get_current_coupling", return_value=CouplingType.PATTERN_A_W
            ),
            patch.object(rw, "propose_rewire", return_value=proposal),
            patch.object(rw, "apply_rewire", return_value=apply_result) as mock_apply,
        ):
            decision = evaluate_rewire(
                Voice.PIXIE, 0.8, {"PRER-10": 0.7}, cycle=1, gate=_passing_gate()
            )

        assert decision.stage == "applied"
        mock_apply.assert_called_once()

    def test_ethics_rejection_still_takes_precedence(self):
        """Ethics gate rejection happens before the contract gate is reached."""
        proposal = _proposal(
            Voice.MIYUKI, CouplingType.ETHICAL_A_O, CouplingType.TACTICAL_A_W
        )
        gate = MagicMock()
        combined = MagicMock()
        combined.passed = False
        ethics_violation = MagicMock()
        ethics_violation.value = "ethical_coupling_weakened"
        combined.ethics_result.violations = [ethics_violation]
        combined.mayumi_result.required = False
        combined.mayumi_result.approved = False
        combined.rationale = "Ethics FAILED (test)"
        gate.evaluate_combined_gate.return_value = combined

        with (
            patch.object(
                rw, "get_current_coupling", return_value=CouplingType.ETHICAL_A_O
            ),
            patch.object(rw, "propose_rewire", return_value=proposal),
            patch.object(rw, "apply_rewire") as mock_apply,
        ):
            decision = evaluate_rewire(
                Voice.MIYUKI, 0.8, {"PRER-10": 0.7}, cycle=1, gate=gate
            )

        assert decision.stage == "ethics_rejected"
        mock_apply.assert_not_called()


class TestVoiceSafetyMonitorStub:
    def test_active_voices_not_shared_between_instances(self):
        m1 = VoiceSafetyMonitor()
        m2 = VoiceSafetyMonitor()
        m1.active_voices["pixie"] = object()
        assert "pixie" not in m2.active_voices
        assert m2.active_voices == {}

    def test_construction_with_initial_voices(self):
        m = VoiceSafetyMonitor({"tatsuya": object()})
        assert list(m.active_voices) == ["tatsuya"]
