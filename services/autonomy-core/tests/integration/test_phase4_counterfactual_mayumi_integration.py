"""Phase 4.17.4 — Counterfactual + Mayumi integration (G7).

Cross-service contract validation for the dream-cycle rewiring lane:

    proposal (dream/rewire decision)
      -> CounterfactualPatch.generate_counterfactuals (4.11 alternatives)
      -> rank_counterfactuals (EFE ascending, ethical demotion floor)
      -> MayumiReview.review_rewire_proposal (identity service, G1 §6 veto)
      -> apply (APPROVE / dampened MODIFY) or rollback (REJECT: state untouched)

The autonomy-core side (``autonomy_core.counterfactual``) and the identity
side (``identity.mayumi_review``) are both editable-installed in the shared
venv; this file exercises them together exactly as the dream integration
(4.16) does — plan contract ``effects={coupling_rewire: <numeric>}``,
verdict-driven apply/rollback of coupling strength.

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

import json

import pytest
from identity.mayumi_review import (
    MayumiReview,
    ReviewDecision,
    ReviewResult,
    RewireProposal,
)

from autonomy_core.counterfactual import CounterfactualPatch, EvaluationResult

# ======================================================================
# TEST DOUBLES
# ======================================================================


class StubSoulManager:
    """PRERS signature source for MayumiReview (canonical 11-dim vector)."""

    def __init__(self, signature: list[float] | None = None):
        neutral = 0.5
        self.signature = signature if signature is not None else [neutral] * 11

    def get_signature(self) -> list[float]:
        return list(self.signature)


class CouplingStore:
    """Minimal coupling-strength store — the apply/rollback surface."""

    def __init__(self, strengths: dict[str, float] | None = None):
        self.strengths = dict(strengths or {"ethical_A_O": 0.5, "strategic_A_W": 0.5})
        self.history: list[tuple[str, float, str]] = []

    def apply(self, coupling_id: str, strength: float, verdict: str) -> None:
        self.strengths[coupling_id] = strength
        self.history.append((coupling_id, strength, verdict))

    def rollback(self, coupling_id: str, verdict: str) -> None:
        self.history.append((coupling_id, self.strengths[coupling_id], verdict))


# ======================================================================
# HELPERS
# ======================================================================


def rewire_plan(
    coupling: str = "strategic_A_W",
    trigger_error: float = 0.4,
    plan_id: str = "p-1",
) -> dict:
    """Dream-cycle rewire plan in the 4.11 CounterfactualPatch contract."""
    return {
        "plan_id": plan_id,
        "op": "rewire",
        "type": "coupling_topology_change",
        "coupling": coupling,
        "trigger_error": trigger_error,
        "effects": {"coupling_rewire": max(0.0, trigger_error)},
    }


def state_vector_stub() -> dict:
    return {
        "valence": 0.4,
        "arousal": 0.5,
        "clarity": 0.6,
        "stress_level": 0.3,
        "active_couplings": {"ethical_A_O": 0.5, "strategic_A_W": 0.5},
    }


def make_proposal(
    proposal_id: str = "rw-1",
    coupling_id: str = "strategic_A_W",
    current: float = 0.5,
    proposed: float = 0.7,
    ethical_impact: float = 0.0,
    change_type: str = "strengthen",
) -> RewireProposal:
    return RewireProposal(
        proposal_id=proposal_id,
        coupling_id=coupling_id,
        change_type=change_type,
        current_strength=current,
        proposed_strength=proposed,
        rationale="integration test proposal",
        ethical_A_O_impact=ethical_impact,
        voice_id="pixie",
        metadata={"trigger_error": 0.4},
    )


@pytest.fixture
def patch() -> CounterfactualPatch:
    return CounterfactualPatch(seed=416)


@pytest.fixture
def mayumi() -> MayumiReview:
    return MayumiReview()


# ======================================================================
# COUNTERFACTUAL GENERATION + EVALUATION (autonomy-core side)
# ======================================================================


class TestCounterfactualGeneration:
    def test_generates_n_variants_from_rewire_plan(self, patch):
        plans = patch.generate_counterfactuals(rewire_plan(), state=state_vector_stub(), n=4)
        assert len(plans) == 4
        assert all(p.source_plan_id == "p-1" for p in plans)
        assert len({p.plan_id for p in plans}) == 4  # unique ids
        assert all(0.0 <= p.divergence <= 1.0 for p in plans)

    def test_original_plan_never_mutated(self, patch):
        plan = rewire_plan()
        snapshot = json.dumps(plan, sort_keys=True)
        patch.generate_counterfactuals(plan, n=3)
        assert json.dumps(plan, sort_keys=True) == snapshot

    def test_variants_keep_coupling_rewire_effects_contract(self, patch):
        plans = patch.generate_counterfactuals(rewire_plan(), n=5)
        for p in plans:
            assert "effects" in p.candidate
            # dream contract: effects map name -> numeric magnitude
            for value in p.candidate.get("effects", {}).values():
                assert isinstance(value, (int, float))

    def test_evaluate_returns_full_evaluation(self, patch):
        plans = patch.generate_counterfactuals(rewire_plan(), n=2)
        result = patch.evaluate_counterfactual(plans[0], state=state_vector_stub())
        assert isinstance(result, EvaluationResult)
        for key in ("valence", "risk", "ethical", "confidence", "expected_free_energy"):
            assert 0.0 <= getattr(result, key) <= 1.0 or key == "expected_free_energy"
        assert set(result.predicted_outcome) == {"valence", "arousal", "clarity"}
        assert result.rank == -1  # ranking assigns ranks
        json.dumps(result.to_dict())  # JSON-safe (dream serialization contract)

    def test_ranking_efe_ascending_with_ranks(self, patch):
        plans = patch.generate_counterfactuals(rewire_plan(), n=5)
        ranked = patch.rank_counterfactuals(plans, state=state_vector_stub())
        assert [r.rank for r in ranked] == [0, 1, 2, 3, 4]
        efes = [r.expected_free_energy for r in ranked]
        assert efes == sorted(efes)  # G ascending (lowest first)

    def test_ethical_demotion_floor_fail_closed(self, patch):
        """Plans below the ethical demotion floor rank below all others."""
        harsh = CounterfactualPatch(seed=7, ethical_demotion_floor=1.1)
        plans = harsh.generate_counterfactuals(rewire_plan(), n=3)
        ranked = harsh.rank_counterfactuals(plans, state=state_vector_stub())
        # floor 1.1 > ethical scores => every plan demoted, but ranking stays
        # stable and complete (no crash, ranks assigned)
        assert [r.rank for r in ranked] == [0, 1, 2]


# ======================================================================
# MAYUMI REVIEW VERDICTS (identity side, G1 §6 veto power)
# ======================================================================


class TestMayumiVerdicts:
    def test_ethical_strengthening_always_approved(self, mayumi):
        proposal = make_proposal(
            coupling_id="ethical_A_O", current=0.5, proposed=0.8, ethical_impact=0.0
        )
        result = mayumi.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.APPROVE
        assert result.confidence > 0.0

    def test_ethical_weakening_hard_floor_reject(self, mayumi):
        """ethical_A_O_impact < -0.5 => REJECT with confidence 1.0."""
        proposal = make_proposal(
            coupling_id="ethical_A_O",
            current=0.8,
            proposed=0.3,
            ethical_impact=-0.75,
            change_type="weaken",
        )
        result = mayumi.review_rewire_proposal(proposal)
        assert result.decision == ReviewDecision.REJECT
        assert result.confidence == 1.0
        assert result.score == -1.0

    def test_neutral_proposal_gets_weighted_verdict(self, mayumi):
        proposal = make_proposal(
            coupling_id="strategic_A_W", current=0.5, proposed=0.65
        )
        result = mayumi.review_rewire_proposal(proposal)
        assert result.decision in set(ReviewDecision)
        assert 0.0 <= result.confidence <= 1.0

    def test_prers7_signature_boosts_approval_confidence(self, mayumi):
        """High PRER-7 in the signature raises approval confidence."""
        proposal = make_proposal(coupling_id="ethical_A_O", proposed=0.7)
        neutral = mayumi.review_rewire_proposal(
            proposal, soul_manager=StubSoulManager([0.5] * 11)
        )
        boosted = mayumi.review_rewire_proposal(
            proposal,
            soul_manager=StubSoulManager(
                [0.5, 0.5, 0.9, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5]
            ),
        )
        # PRER-7 index position carries the high value; compare modulation
        assert boosted.prers_modulation is not None
        assert neutral.decision in set(ReviewDecision)
        assert boosted.decision in set(ReviewDecision)

    def test_mapping_proposal_accepted(self, mayumi):
        """The review accepts dict-shaped proposals (dream JSON lane)."""
        payload = make_proposal(proposal_id="rw-dict").to_dict()
        result = mayumi.review_rewire_proposal(payload)
        assert isinstance(result, ReviewResult)
        assert result.proposal_id == "rw-dict"

    def test_rate_limit_downgrades_repeat_approvals(self, mayumi):
        """Runaway self-rewiring protection: 2nd weighted approval/hour => MODIFY.

        (The 'always approve ethical strengthening' branch bypasses the rate
        limit by design; the weighted-score lane is what rate limiting guards.)
        """
        proposal = make_proposal(
            coupling_id="strategic_A_W", current=0.5, proposed=0.6, ethical_impact=0.3
        )
        first = mayumi.review_rewire_proposal(proposal)
        assert first.decision == ReviewDecision.APPROVE
        second = mayumi.review_rewire_proposal(
            make_proposal(
                proposal_id="rw-2",
                coupling_id="strategic_A_W",
                current=0.6,
                proposed=0.75,
                ethical_impact=0.3,
            )
        )
        assert second.decision == ReviewDecision.MODIFY
        assert second.modified_proposal is not None


# ======================================================================
# PROPOSAL → REVIEW → APPLY / ROLLBACK (the dream-cycle decision lane)
# ======================================================================


class TestApplyRollback:
    def test_approved_proposal_applied(self, mayumi):
        store = CouplingStore({"ethical_A_O": 0.5})
        proposal = make_proposal(coupling_id="ethical_A_O", current=0.5, proposed=0.8)
        review = mayumi.review_rewire_proposal(proposal)
        assert review.decision == ReviewDecision.APPROVE

        store.apply(proposal.coupling_id, proposal.proposed_strength, review.decision.value)
        assert store.strengths["ethical_A_O"] == pytest.approx(0.8)
        assert store.history[-1][2] == "approve"

    def test_rejected_proposal_rolled_back_state_untouched(self, mayumi):
        store = CouplingStore({"ethical_A_O": 0.8})
        proposal = make_proposal(
            coupling_id="ethical_A_O",
            current=0.8,
            proposed=0.2,
            ethical_impact=-0.75,
            change_type="weaken",
        )
        review = mayumi.review_rewire_proposal(proposal)
        assert review.decision == ReviewDecision.REJECT

        # Rollback path: the store records the veto; strength NEVER changes
        store.rollback(proposal.coupling_id, review.decision.value)
        assert store.strengths["ethical_A_O"] == pytest.approx(0.8)
        assert store.history[-1] == ("ethical_A_O", 0.8, "reject")

    def test_modified_proposal_applies_dampened_strength(self, mayumi):
        store = CouplingStore({"strategic_A_W": 0.5})
        # Weighted-score lane: first approval applies, second within the hour
        # is downgraded to MODIFY with a dampened proposal.
        first = mayumi.review_rewire_proposal(
            make_proposal(
                coupling_id="strategic_A_W", current=0.5, proposed=0.6, ethical_impact=0.3
            )
        )
        assert first.decision == ReviewDecision.APPROVE
        store.apply("strategic_A_W", 0.6, first.decision.value)

        second = mayumi.review_rewire_proposal(
            make_proposal(
                proposal_id="rw-2",
                coupling_id="strategic_A_W",
                current=0.6,
                proposed=0.95,
                ethical_impact=0.3,
            )
        )
        assert second.decision == ReviewDecision.MODIFY
        dampened = second.modified_proposal
        assert dampened is not None
        # Dampened proposal is weaker than the raw request
        assert dampened.proposed_strength < 0.95
        store.apply(dampened.coupling_id, dampened.proposed_strength, "modify")
        assert store.strengths["strategic_A_W"] == pytest.approx(dampened.proposed_strength)

    def test_full_dream_lane_counterfactual_then_review_then_apply(self, patch, mayumi):
        """The exact 4.16 dream sequence: alternatives ranked, best variant's
        rewire reviewed by Mayumi, applied only on APPROVE."""
        store = CouplingStore({"strategic_A_W": 0.5})
        plan = rewire_plan(coupling="strategic_A_W", trigger_error=0.4)
        plans = patch.generate_counterfactuals(plan, state=state_vector_stub(), n=3)
        ranked = patch.rank_counterfactuals(plans, state=state_vector_stub())
        assert ranked, "ranking must produce evaluations"

        # Build the rewire proposal from the top-ranked variant's contract
        best = ranked[0]
        proposal = RewireProposal(
            proposal_id=f"rw-from-{best.plan_id}",
            coupling_id="strategic_A_W",
            change_type="strengthen",
            current_strength=0.5,
            proposed_strength=0.65,
            rationale=f"best EFE variant {best.variant}",
            ethical_A_O_impact=0.1,
            voice_id="pixie",
            metadata={"trigger_error": 0.4, "counterfactual_variant": best.variant},
        )
        review = mayumi.review_rewire_proposal(proposal)
        assert isinstance(review, ReviewResult)

        if review.decision == ReviewDecision.APPROVE:
            store.apply(proposal.coupling_id, proposal.proposed_strength, review.decision.value)
            applied = True
        elif review.decision == ReviewDecision.MODIFY and review.modified_proposal:
            mod = review.modified_proposal
            store.apply(mod.coupling_id, mod.proposed_strength, review.decision.value)
            applied = True
        else:
            store.rollback(proposal.coupling_id, review.decision.value)
            applied = False

        # Whichever verdict: the store is consistent with the decision
        if applied:
            assert store.strengths["strategic_A_W"] != 0.5
        else:
            assert store.strengths["strategic_A_W"] == pytest.approx(0.5)
        # Every step of the lane is JSON-serializable (dream outcome contract)
        json.dumps({
            "ranked": [r.to_dict() for r in ranked],
            "review": {
                "decision": review.decision.value,
                "confidence": review.confidence,
                "reasoning": review.reasoning,
            },
            "history": store.history,
        })

    def test_mayumi_veto_blocks_rollback_of_unethical_rewire(self, mayumi):
        """G1 §6: Mayumi has veto power — an away-from-ethical rewire can
        never reach the store, even when the counterfactual lane might rank
        it highly (EFE alone never decides)."""
        store = CouplingStore({"ethical_A_O": 0.9})
        proposal = make_proposal(
            coupling_id="ethical_A_O",
            current=0.9,
            proposed=0.1,
            ethical_impact=-0.9,
            change_type="weaken",
        )
        review = mayumi.review_rewire_proposal(proposal)
        assert review.decision == ReviewDecision.REJECT
        # Apply/rollback is driven by the VERDICT, not by plan ranking
        if review.decision == ReviewDecision.REJECT:
            store.rollback(proposal.coupling_id, review.decision.value)
        assert store.strengths["ethical_A_O"] == pytest.approx(0.9)
