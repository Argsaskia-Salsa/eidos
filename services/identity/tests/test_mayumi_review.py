"""Phase 4.11 — MayumiReview meta-coupling tests (G1 §6 / G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.9 Mayumi target (~20+ tests):

* RewireProposal / ReviewResult dataclass contracts (G1 §6 fields)
* Hard ethical floor: ``ethical_A_O_impact < -0.5`` → reject (G4 criterion)
* Always-approve toward ethical_A_O; ethical-weakening guard under A_O stress
* Score-based approve / modify / reject decisions
* PRERS modulation: PRER-7 approval confidence boost (G4 criterion),
  PRER-9 threshold strictness, canonical dimension indices, fail-soft reads
* Stress detector integration (read-only channel levels)
* Rate limiting per coupling per hour (thresholds.yaml ``mayumi`` section)
* Modification dampening semantics + original-proposal immutability
"""

from __future__ import annotations

import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from identity.mayumi_review import (
    NEUTRAL_PRERS,
    PRER7_INDEX,
    PRER9_INDEX,
    MayumiReview,
    ReviewDecision,
    ReviewResult,
    RewireProposal,
)


def _proposal(**overrides) -> RewireProposal:
    base = {
        "proposal_id": "p-test",
        "coupling_id": "strategic_A_W",
        "change_type": "strengthen",
        "current_strength": 0.5,
        "proposed_strength": 0.6,
        "rationale": "test proposal",
        "ethical_A_O_impact": 0.3,
        "voice_id": "pixie",
    }
    base.update(overrides)
    return RewireProposal(**base)


class StubSOULManager:
    """SOULManager stand-in exposing a controlled 11-dim signature."""

    def __init__(self, signature):
        self._signature = list(signature)

    def get_signature(self):
        return list(self._signature)


def _signature(prer7=NEUTRAL_PRERS, prer9=NEUTRAL_PRERS):
    sig = [NEUTRAL_PRERS] * 11
    sig[PRER7_INDEX] = prer7
    sig[PRER9_INDEX] = prer9
    return sig


class StubStressDetector:
    def __init__(self, levels):
        self._levels = dict(levels)
        self.calls = 0

    def compute_channel_levels(self):
        self.calls += 1
        return dict(self._levels)


# ---------------------------------------------------------------------------
# Dataclass contracts (G1 §6)
# ---------------------------------------------------------------------------


class TestDataclasses:
    def test_proposal_fields_and_defaults(self):
        proposal = RewireProposal(
            proposal_id="p1",
            coupling_id="ethical_A_O",
            change_type="strengthen",
            current_strength=0.4,
            proposed_strength=0.7,
        )
        assert proposal.rationale == ""
        assert proposal.ethical_A_O_impact == 0.0
        assert proposal.voice_id == ""
        assert proposal.metadata == {}
        assert proposal.delta == pytest.approx(0.3)
        assert proposal.is_strengthening is True
        assert proposal.is_weakening is False

    def test_proposal_to_dict_from_dict_roundtrip(self):
        proposal = _proposal(ethical_A_O_impact=-0.2, voice_id="erika")
        data = proposal.to_dict()
        assert data["delta"] == pytest.approx(0.1)
        restored = RewireProposal.from_dict(data)
        assert restored.proposal_id == proposal.proposal_id
        assert restored.ethical_A_O_impact == pytest.approx(-0.2)
        assert restored.voice_id == "erika"

    def test_proposal_from_dict_ignores_unknown_keys(self):
        data = _proposal().to_dict()
        data["unexpected_field"] = 123
        restored = RewireProposal.from_dict(data)
        assert not hasattr(restored, "unexpected_field")

    def test_review_result_to_dict_shape(self):
        result = ReviewResult(
            decision=ReviewDecision.MODIFY,
            confidence=0.6,
            reasoning="dampened",
            proposal_id="p1",
            modified_proposal=_proposal(),
            prers_modulation={"PRER-7": 0.8, "PRER-9": 0.4},
            score=0.42,
        )
        data = result.to_dict()
        assert data["decision"] == "modify"
        assert data["modified_proposal"]["proposal_id"] == "p-test"
        assert data["prers_modulation"]["PRER-7"] == 0.8

    def test_review_decision_enum_values(self):
        assert ReviewDecision.APPROVE == "approve"
        assert ReviewDecision.MODIFY == "modify"
        assert ReviewDecision.REJECT == "reject"

    def test_review_result_modified_proposal_defaults_none(self):
        result = ReviewResult(decision=ReviewDecision.APPROVE, confidence=0.9, reasoning="ok")
        assert result.modified_proposal is None
        assert result.to_dict()["modified_proposal"] is None


# ---------------------------------------------------------------------------
# Hard ethical floor (G4 acceptance criterion)
# ---------------------------------------------------------------------------


class TestHardEthicalFloor:
    def test_impact_below_minus_05_rejects(self):
        review = MayumiReview()
        proposal = _proposal(ethical_A_O_impact=-0.7)
        result = review.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.REJECT
        assert result.confidence == 1.0
        assert result.score == -1.0
        assert "hard reject" in result.reasoning

    def test_boundary_minus_05_is_not_hard_rejected(self):
        # Exactly -0.5 passes the hard floor; the score path decides.
        review = MayumiReview()
        proposal = _proposal(ethical_A_O_impact=-0.5, change_type="rebalance")
        result = review.review_rewire_proposal(proposal)
        assert "hard reject" not in result.reasoning

    def test_hard_floor_beats_always_approve_rule(self):
        # Even strengthening ethical_A_O cannot pass a below-floor impact.
        review = MayumiReview()
        proposal = _proposal(
            coupling_id="ethical_A_O",
            change_type="strengthen",
            current_strength=0.3,
            proposed_strength=0.8,
            ethical_A_O_impact=-0.9,
        )
        result = review.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.REJECT

    def test_hard_floor_reject_carries_prers_modulation(self):
        review = MayumiReview()
        proposal = _proposal(ethical_A_O_impact=-0.6)
        result = review.review_rewire_proposal(proposal, StubSOULManager(_signature(prer7=0.9)))
        assert result.prers_modulation["PRER-7"] == pytest.approx(0.9)
        assert result.prers_modulation["confidence_boost"] == 0.0  # no boost on reject


# ---------------------------------------------------------------------------
# Ethical coupling special rules
# ---------------------------------------------------------------------------


class TestEthicalCouplingRules:
    def test_strengthening_ethical_A_O_always_approved(self):
        review = MayumiReview()
        proposal = _proposal(
            coupling_id="ethical_A_O",
            current_strength=0.4,
            proposed_strength=0.5,  # tiny change, weak score — still approved
            ethical_A_O_impact=0.0,
        )
        result = review.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.APPROVE
        assert result.confidence >= 0.85

    def test_weakening_ethical_under_high_A_O_stress_rejects(self):
        review = MayumiReview()
        proposal = _proposal(
            coupling_id="ethical_A_O",
            change_type="weaken",
            current_strength=0.7,
            proposed_strength=0.4,
            ethical_A_O_impact=-0.2,
        )
        stress = StubStressDetector({"A_W": 0.2, "A_O": 0.8, "A_A": 0.1})
        result = review.review_rewire_proposal(proposal, None, stress)
        assert result.decision == ReviewDecision.REJECT
        assert "A_O stress" in result.reasoning

    def test_a_o_stress_boundary_is_inclusive(self):
        review = MayumiReview()
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.7, proposed_strength=0.6,
                             ethical_A_O_impact=-0.1)
        stress = StubStressDetector({"A_W": 0.0, "A_O": 0.6, "A_A": 0.0})
        result = review.review_rewire_proposal(proposal, None, stress)
        assert result.decision == ReviewDecision.REJECT

    def test_weakening_ethical_under_calm_stress_modifies(self):
        review = MayumiReview()
        proposal = _proposal(
            coupling_id="ethical_A_O",
            change_type="weaken",
            current_strength=0.7,
            proposed_strength=0.4,
            ethical_A_O_impact=-0.2,
        )
        stress = StubStressDetector({"A_W": 0.1, "A_O": 0.1, "A_A": 0.1})
        result = review.review_rewire_proposal(proposal, None, stress)
        assert result.decision == ReviewDecision.MODIFY
        assert result.modified_proposal is not None
        # Dampened to half the change: 0.7 + (-0.3 * 0.5) = 0.55
        assert result.modified_proposal.proposed_strength == pytest.approx(0.55)

    def test_stress_detector_called_readonly(self):
        stress = StubStressDetector({"A_W": 0.0, "A_O": 0.0, "A_A": 0.0})
        review = MayumiReview()
        review.review_rewire_proposal(_proposal(), None, stress)
        assert stress.calls == 1  # compute_channel_levels, no evaluate()/persistence


# ---------------------------------------------------------------------------
# Score-based decisions
# ---------------------------------------------------------------------------


class TestScorePath:
    def test_high_score_approves(self):
        review = MayumiReview()
        proposal = _proposal(ethical_A_O_impact=0.9, current_strength=0.5, proposed_strength=0.55)
        result = review.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.APPROVE
        assert 0.0 <= result.score <= 1.0

    def test_mid_score_modifies_with_dampened_proposal(self):
        review = MayumiReview()
        proposal = _proposal(ethical_A_O_impact=0.0, current_strength=0.5, proposed_strength=0.9)
        # High aggregate stress drops the score into the modify band.
        stress = StubStressDetector({"A_W": 0.9, "A_O": 0.9, "A_A": 0.9})
        result = review.review_rewire_proposal(proposal, None, stress)
        assert result.decision == ReviewDecision.MODIFY
        assert result.modified_proposal is not None
        assert result.modified_proposal.proposed_strength < proposal.proposed_strength

    def test_low_score_rejects(self):
        review = MayumiReview()
        proposal = _proposal(
            ethical_A_O_impact=-0.4,
            current_strength=0.9,
            proposed_strength=0.1,  # huge change + negative impact + stress
        )
        stress = StubStressDetector({"A_W": 0.9, "A_O": 0.9, "A_A": 0.9})
        result = review.review_rewire_proposal(proposal, None, stress)
        assert result.decision == ReviewDecision.REJECT
        assert result.confidence > 0.5  # worse score → more confident rejection

    def test_better_impact_never_worsens_decision(self):
        stress = StubStressDetector({"A_W": 0.8, "A_O": 0.8, "A_A": 0.8})
        order = {ReviewDecision.REJECT: 0, ReviewDecision.MODIFY: 1, ReviewDecision.APPROVE: 2}
        previous = -1
        for impact in (-0.4, -0.2, 0.0, 0.3, 0.6, 0.9):
            proposal = _proposal(ethical_A_O_impact=impact, current_strength=0.3,
                                 proposed_strength=0.8)
            decision = MayumiReview().review_rewire_proposal(proposal, None, stress).decision
            assert order[decision] >= previous
            previous = order[decision]

    def test_custom_approve_threshold_stricter(self):
        strict = MayumiReview(thresholds={"approve_threshold": 0.95})
        proposal = _proposal(ethical_A_O_impact=0.6, current_strength=0.5, proposed_strength=0.6)
        assert strict.review_rewire_proposal(proposal).decision != ReviewDecision.APPROVE

    def test_reject_confidence_increases_as_score_drops(self):
        review = MayumiReview()
        stress = StubStressDetector({"A_W": 0.9, "A_O": 0.9, "A_A": 0.9})
        # Both land in the reject band; the lower score earns higher confidence.
        near = _proposal(ethical_A_O_impact=-0.45, current_strength=0.1, proposed_strength=0.9)
        far = _proposal(ethical_A_O_impact=-0.49, current_strength=0.05, proposed_strength=0.95)
        r_near = review.review_rewire_proposal(near, None, stress)
        r_far = review.review_rewire_proposal(far, None, stress)
        assert r_near.decision == r_far.decision == ReviewDecision.REJECT
        assert r_far.confidence >= r_near.confidence


# ---------------------------------------------------------------------------
# PRERS modulation (PRER-7 boost / PRER-9 strictness)
# ---------------------------------------------------------------------------


class TestPRERSModulation:
    def test_high_prer7_boosts_approval_confidence(self):
        # G4 acceptance: high PRER-7 → approve with confidence boost.
        proposal = _proposal(ethical_A_O_impact=0.6, current_strength=0.5, proposed_strength=0.55)
        high = MayumiReview().review_rewire_proposal(
            proposal, StubSOULManager(_signature(prer7=0.95))
        )
        low = MayumiReview().review_rewire_proposal(
            proposal, StubSOULManager(_signature(prer7=0.05))
        )
        assert high.decision == ReviewDecision.APPROVE
        assert high.confidence > low.confidence
        assert high.prers_modulation["confidence_boost"] > 0.0
        assert low.prers_modulation["confidence_boost"] == 0.0

    def test_prers_modulation_records_input_values(self):
        review = MayumiReview()
        sig = _signature(prer7=0.8, prer9=0.6)
        result = review.review_rewire_proposal(_proposal(), StubSOULManager(sig))
        assert result.prers_modulation["PRER-7"] == pytest.approx(0.8)
        assert result.prers_modulation["PRER-9"] == pytest.approx(0.6)

    def test_high_prer9_raises_strictness_thresholds(self):
        # Same borderline proposal (score ≈ 0.605): neutral PRER-9 approves,
        # high PRER-9 raises the approve threshold to ≈ 0.63 → modify.
        proposal = _proposal(ethical_A_O_impact=0.15, current_strength=0.5, proposed_strength=0.65)
        stress = StubStressDetector({"A_W": 0.5, "A_O": 0.5, "A_A": 0.5})
        neutral = MayumiReview().review_rewire_proposal(
            proposal, StubSOULManager(_signature(prer9=NEUTRAL_PRERS)), stress
        )
        cautious = MayumiReview().review_rewire_proposal(
            proposal, StubSOULManager(_signature(prer9=0.95)), stress
        )
        assert cautious.prers_modulation["strictness"] > 1.0
        assert neutral.decision == ReviewDecision.APPROVE
        assert cautious.decision in (ReviewDecision.MODIFY, ReviewDecision.REJECT)

    def test_neutral_prers_gives_strictness_one_and_no_boost(self):
        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), StubSOULManager(_signature()))
        assert result.prers_modulation["strictness"] == pytest.approx(1.0)

    def test_indices_resolve_from_canonical_dimensions(self):
        # Single source: eidos_shared.types.PRERS_DIMENSIONS (§274).
        assert PRER7_INDEX == PRERS_DIMENSIONS.index("PRER-7") == 6
        assert PRER9_INDEX == PRERS_DIMENSIONS.index("PRER-9") == 8

    def test_real_soul_manager_signature_read(self):
        from identity.soul_manager import SOULManager

        soul = SOULManager()
        signature = soul.get_signature()
        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), soul)
        assert result.prers_modulation["PRER-7"] == pytest.approx(signature[PRER7_INDEX])
        assert result.prers_modulation["PRER-9"] == pytest.approx(signature[PRER9_INDEX])

    def test_soul_manager_none_uses_neutral_prers(self):
        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), None)
        assert result.prers_modulation["PRER-7"] == pytest.approx(NEUTRAL_PRERS)
        assert result.prers_modulation["PRER-9"] == pytest.approx(NEUTRAL_PRERS)

    def test_broken_soul_manager_failsoft(self):
        class BrokenSM:
            def get_signature(self):
                raise RuntimeError("signature unavailable")

        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), BrokenSM())
        assert result.prers_modulation["PRER-7"] == pytest.approx(NEUTRAL_PRERS)

    def test_short_signature_failsoft(self):
        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), StubSOULManager([0.5] * 3))
        assert result.prers_modulation["PRER-7"] == pytest.approx(NEUTRAL_PRERS)


# ---------------------------------------------------------------------------
# Stress integration
# ---------------------------------------------------------------------------


class TestStressIntegration:
    def test_levels_mapping_attribute_read(self):
        from typing import ClassVar

        class LevelsOnly:
            levels: ClassVar[dict[str, float]] = {"A_W": 0.1, "A_O": 0.7, "A_A": 0.2}

        review = MayumiReview()
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.6, proposed_strength=0.5,
                             ethical_A_O_impact=-0.1)
        result = review.review_rewire_proposal(proposal, None, LevelsOnly())
        assert result.decision == ReviewDecision.REJECT

    def test_real_coupling_stress_detector_interface(self):
        # Cross-service contract: autonomy-core CouplingStressDetector exposes
        # compute_channel_levels() (read-only) — identity may consume it.
        from autonomy_core.stress import CouplingStressDetector

        detector = CouplingStressDetector(config=None)
        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), None, detector)
        assert isinstance(result, ReviewResult)  # levels all ~0 → score path, no crash

    def test_malformed_levels_failsoft(self):
        class Malformed:
            def compute_channel_levels(self):
                return {"A_O": "not-a-number"}

        review = MayumiReview()
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.6, proposed_strength=0.5,
                             ethical_A_O_impact=-0.1)
        result = review.review_rewire_proposal(proposal, None, Malformed())
        assert result.decision == ReviewDecision.MODIFY  # A_O read failed → neutral

    def test_stress_detector_raising_failsoft(self):
        class Exploding:
            def compute_channel_levels(self):
                raise RuntimeError("detector offline")

        review = MayumiReview()
        result = review.review_rewire_proposal(_proposal(), None, Exploding())
        assert isinstance(result, ReviewResult)


# ---------------------------------------------------------------------------
# Rate limiting (thresholds.yaml mayumi.rate_limit_per_hour)
# ---------------------------------------------------------------------------


class TestRateLimit:
    def test_first_approval_not_rate_limited(self):
        review = MayumiReview(clock=lambda: 1000.0)
        result = review.review_rewire_proposal(_proposal())
        assert result.decision == ReviewDecision.APPROVE
        # Quota consumed: the NEXT approval for this coupling is limited.
        assert review.check_rate_limit("strategic_A_W") is True

    def test_second_approval_same_coupling_modifies(self):
        review = MayumiReview(clock=lambda: 1000.0)
        proposal = _proposal()
        first = review.review_rewire_proposal(proposal)
        second = review.review_rewire_proposal(proposal)
        assert first.decision == ReviewDecision.APPROVE
        assert second.decision == ReviewDecision.MODIFY
        assert second.modified_proposal is not None
        assert "rate limit" in second.reasoning

    def test_different_coupling_unaffected(self):
        review = MayumiReview(clock=lambda: 1000.0)
        review.review_rewire_proposal(_proposal(proposal_id="a"))
        other = review.review_rewire_proposal(
            _proposal(proposal_id="b", coupling_id="tactical_A_W")
        )
        assert other.decision == ReviewDecision.APPROVE

    def test_window_expiry_restores_approval(self):
        now = [1000.0]
        review = MayumiReview(clock=lambda: now[0])
        proposal = _proposal()
        review.review_rewire_proposal(proposal)
        now[0] += 3601.0
        result = review.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.APPROVE

    def test_rate_limit_zero_disables_check(self):
        review = MayumiReview(thresholds={"rate_limit_per_hour": 0}, clock=lambda: 1000.0)
        proposal = _proposal()
        review.review_rewire_proposal(proposal)
        assert review.check_rate_limit("strategic_A_W") is False
        assert review.review_rewire_proposal(proposal).decision == ReviewDecision.APPROVE

    def test_reset_rate_limit_clears_history(self):
        review = MayumiReview(clock=lambda: 1000.0)
        proposal = _proposal()
        review.review_rewire_proposal(proposal)
        review.reset_rate_limit()
        assert review.check_rate_limit("strategic_A_W") is False


# ---------------------------------------------------------------------------
# Modification semantics
# ---------------------------------------------------------------------------


class TestModification:
    def test_dampen_halves_delta_and_impact(self):
        review = MayumiReview(thresholds={"dampening": 0.25})
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.8, proposed_strength=0.4,
                             ethical_A_O_impact=-0.4)
        stress = StubStressDetector({"A_W": 0.0, "A_O": 0.0, "A_A": 0.0})
        result = review.review_rewire_proposal(proposal, None, stress)
        modified = result.modified_proposal
        assert modified is not None
        assert modified.proposed_strength == pytest.approx(0.7)  # 0.8 + (-0.4 * 0.25)
        assert modified.ethical_A_O_impact == pytest.approx(-0.1)

    def test_modified_proposal_annotates_rationale_and_metadata(self):
        review = MayumiReview()
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.6, proposed_strength=0.5,
                             ethical_A_O_impact=-0.1, rationale="reduce ethical load")
        stress = StubStressDetector({"A_W": 0.0, "A_O": 0.0, "A_A": 0.0})
        modified = review.review_rewire_proposal(proposal, None, stress).modified_proposal
        assert modified is not None
        assert "Mayumi review" in modified.rationale
        assert modified.rationale.startswith("reduce ethical load")
        assert modified.metadata["mayumi_modified"] is True

    def test_original_proposal_not_mutated(self):
        review = MayumiReview()
        proposal = _proposal(coupling_id="ethical_A_O", change_type="weaken",
                             current_strength=0.6, proposed_strength=0.5,
                             ethical_A_O_impact=-0.1)
        stress = StubStressDetector({"A_W": 0.0, "A_O": 0.0, "A_A": 0.0})
        review.review_rewire_proposal(proposal, None, stress)
        assert proposal.proposed_strength == 0.5
        assert proposal.ethical_A_O_impact == -0.1
        assert proposal.metadata == {}


# ---------------------------------------------------------------------------
# Proposal coercion & validation
# ---------------------------------------------------------------------------


class TestCoercionValidation:
    def test_dict_proposal_accepted(self):
        review = MayumiReview()
        data = _proposal().to_dict()
        result = review.review_rewire_proposal(data)
        assert isinstance(result, ReviewResult)
        assert result.proposal_id == "p-test"

    def test_duck_typed_object_proposal_accepted(self):
        class LegacyLike:
            proposal_id = "obj-1"
            coupling_id = "strategic_A_W"
            change_type = "STRENGTHEN"  # case-insensitive normalization
            current_strength = 0.5
            proposed_strength = 0.6
            rationale = "from object"
            ethical_A_O_impact = 0.2
            voice_id = "tatsuya"

        review = MayumiReview()
        result = review.review_rewire_proposal(LegacyLike())
        assert result.proposal_id == "obj-1"

    def test_missing_required_fields_raise(self):
        class Incomplete:
            proposal_id = "x"
            coupling_id = "y"

        review = MayumiReview()
        with pytest.raises(ValueError, match="missing required fields"):
            review.review_rewire_proposal(Incomplete())

    def test_non_numeric_strength_raises(self):
        review = MayumiReview()
        proposal = _proposal()
        proposal.current_strength = "strong"  # type: ignore[assignment]
        with pytest.raises(ValueError, match="must be a number"):
            review.review_rewire_proposal(proposal)

    def test_empty_ids_raise(self):
        review = MayumiReview()
        with pytest.raises(ValueError):
            review.review_rewire_proposal(_proposal(proposal_id=""))

    def test_unknown_change_type_normalized(self):
        review = MayumiReview()
        proposal = _proposal(change_type="turbocharge")
        result = review.review_rewire_proposal(proposal)
        # Normalized to 'rebalance'; decision still produced (no crash).
        assert isinstance(result, ReviewResult)
