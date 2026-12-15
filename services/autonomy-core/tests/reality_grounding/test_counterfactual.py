"""Phase 4.11 — CounterfactualPatch tests (G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.9 counterfactual target in one file
per repo convention (siblings 4.2-4.8 use one file per module):

* Counterfactual generation — n alternatives, variant strategies, determinism,
  plan normalization, immutability of the source plan (4.11.2)
* Evaluation — valence / risk / ethical components, forward-model integration
  via the 4.8 surface (53-dim), EFE decomposition (4.11.3)
* Ranking — ExpectedFreeEnergy ordering, ethical demotion floor, rank
  assignment, contract alignment with predict_learn EFE semantics
* State normalization — StateVector / dict / None coercion
* Fail-soft fallback path (standalone autonomy-core without predict_learn)
"""

from __future__ import annotations

import pytest
from eidos_shared.types import StressSource

from autonomy_core.counterfactual import (
    DELAY_HORIZON_HOURS,
    ETHICAL_DEMOTION_FLOOR,
    VARIANT_STRATEGIES,
    CounterfactualPatch,
    CounterfactualPlan,
    EvaluationResult,
    _FallbackSurfaceEncoder,
)
from autonomy_core.expected_free_energy import ExpectedFreeEnergy
from autonomy_core.state import StateVector

PLAN = {
    "op": "tool_call",
    "type": "exploration",
    "coupling": "strategic_A_W",
    "effects": {"knowledge_read": 0.8, "network_call": 0.5, "coupling_strengthen": 0.3},
    "policy": {"reversibility": 0.7, "resource_cost": 0.2},
}


@pytest.fixture
def patch() -> CounterfactualPatch:
    return CounterfactualPatch()


@pytest.fixture
def state() -> StateVector:
    return StateVector(valence=0.4, arousal=0.5, clarity=0.6, coupling_formation_rate=0.3)


def _plan(candidate: dict, plan_id: str = "cf", variant: str = "raw") -> CounterfactualPlan:
    return CounterfactualPlan(
        plan_id=plan_id,
        source_plan_id=None,
        variant=variant,
        candidate=candidate,
        divergence=0.0,
    )


# ---------------------------------------------------------------------------
# Generation (4.11.2)
# ---------------------------------------------------------------------------


class TestGeneration:
    def test_generate_returns_n_plans(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=5)
        assert len(plans) == 5
        assert all(isinstance(p, CounterfactualPlan) for p in plans)

    def test_generate_custom_n(self, patch, state):
        assert len(patch.generate_counterfactuals(PLAN, state, n=1)) == 1
        assert len(patch.generate_counterfactuals(PLAN, state, n=3)) == 3

    def test_generate_invalid_n_raises(self, patch, state):
        with pytest.raises(ValueError):
            patch.generate_counterfactuals(PLAN, state, n=0)

    def test_default_n_is_five(self, patch, state):
        assert len(patch.generate_counterfactuals(PLAN, state)) == 5

    def test_plan_ids_unique(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=12)
        assert len({p.plan_id for p in plans}) == 12

    def test_variants_cycle_with_jitter_suffixes(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=12)
        base_variants = [p.variant for p in plans[: len(VARIANT_STRATEGIES)]]
        assert base_variants == list(VARIANT_STRATEGIES)
        repeat = plans[len(VARIANT_STRATEGIES)]
        assert repeat.variant == f"{VARIANT_STRATEGIES[0]}#1"

    def test_source_plan_never_mutated(self, patch, state):
        import copy

        original = copy.deepcopy(PLAN)
        patch.generate_counterfactuals(PLAN, state, n=8)
        assert PLAN == original

    def test_skip_variant_empties_effects(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=1)
        assert plans[0].variant == "skip"
        assert plans[0].candidate["effects"] == {}

    def test_soften_variant_halves_magnitudes(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=2)
        soften = next(p for p in plans if p.variant == "soften")
        for key, value in PLAN["effects"].items():
            assert soften.candidate["effects"][key] == pytest.approx(value * 0.5)

    def test_intensify_variant_scales_and_clips(self, patch, state):
        plan = dict(PLAN, effects={"network_call": 1.8})
        plans = patch.generate_counterfactuals(plan, state, n=3)
        intensify = next(p for p in plans if p.variant == "intensify")
        # 1.8 * 1.5 = 2.7, clipped to 2.0
        assert intensify.candidate["effects"]["network_call"] == pytest.approx(2.0)

    def test_reverse_variant_flips_reversible_effects(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=5)
        reverse = next(p for p in plans if p.variant == "reverse")
        assert reverse.candidate["effects"]["knowledge_read"] == pytest.approx(-0.8)

    def test_reverse_falls_back_when_irreversible(self, patch, state):
        plan = dict(PLAN, policy={"reversibility": 0.1})
        plans = patch.generate_counterfactuals(plan, state, n=5)
        reverse = next(p for p in plans if p.variant == "reverse")
        assert reverse.candidate["effects"]["knowledge_read"] == pytest.approx(0.4)
        assert "irreversible" in reverse.description

    def test_sandbox_and_approval_variants_set_policy(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=8)
        by_variant = {p.variant: p for p in plans}
        assert by_variant["sandbox"].candidate["policy"]["sandbox_mode"] is True
        assert by_variant["approval"].candidate["policy"]["requires_approval"] is True

    def test_selective_variant_drops_weakest_effect(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=8)
        selective = next(p for p in plans if p.variant == "selective")
        assert "coupling_strengthen" not in selective.candidate["effects"]  # weakest (0.3)
        assert "knowledge_read" in selective.candidate["effects"]

    def test_delay_variant_adds_horizon(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=4)
        delay = next(p for p in plans if p.variant == "delay")
        assert delay.candidate["hours_ahead"] == pytest.approx(DELAY_HORIZON_HOURS)

    def test_divergence_in_unit_range(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=10)
        assert all(0.0 <= p.divergence <= 1.0 for p in plans)

    def test_generation_deterministic_with_same_seed(self, state):
        a = CounterfactualPatch(seed=7).generate_counterfactuals(PLAN, state, n=10)
        b = CounterfactualPatch(seed=7).generate_counterfactuals(PLAN, state, n=10)
        assert [p.candidate for p in a] == [p.candidate for p in b]

    def test_candidates_encode_on_real_53dim_surface(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=8)
        from predict_learn.surfaces import SurfaceEncoder

        encoder = SurfaceEncoder()
        state_dict = patch._normalize_state(state)
        for plan in plans:
            vec = encoder.encode(state_dict, plan.candidate)
            assert vec.shape == (53,)

    def test_list_action_plan_accepted(self, patch, state):
        steps = [PLAN, {"op": "internal", "effects": {}}]
        plans = patch.generate_counterfactuals(steps, state, n=3)
        assert len(plans) == 3
        assert plans[0].candidate["steps"] == 2

    def test_invalid_plans_raise(self, patch, state):
        with pytest.raises(ValueError):
            patch.generate_counterfactuals([], state, n=3)
        with pytest.raises(ValueError):
            patch.generate_counterfactuals(42, state, n=3)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            patch.generate_counterfactuals({"effects": "not-a-dict"}, state, n=1)

    def test_plan_to_dict_roundtrip(self):
        plan = _plan({"effects": {"a": 1.0}}, plan_id="cf-1", variant="skip")
        data = plan.to_dict()
        assert data["plan_id"] == "cf-1"
        assert data["candidate"]["effects"] == {"a": 1.0}


# ---------------------------------------------------------------------------
# Evaluation (4.11.3)
# ---------------------------------------------------------------------------


class TestEvaluation:
    def test_evaluate_returns_result_with_bounded_components(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=3)
        for plan in plans:
            result = patch.evaluate_counterfactual(plan, state)
            assert isinstance(result, EvaluationResult)
            assert 0.0 <= result.valence <= 1.0
            assert 0.0 <= result.risk <= 1.0
            assert 0.0 <= result.ethical <= 1.0
            assert 0.0 < result.confidence < 1.0
            assert result.expected_free_energy >= 0.0

    def test_predicted_outcome_has_three_channels(self, patch, state):
        result = patch.evaluate_counterfactual(_plan(PLAN), state)
        assert set(result.predicted_outcome) == {"valence", "arousal", "clarity"}

    def test_free_energy_decomposition_present(self, patch, state):
        result = patch.evaluate_counterfactual(_plan(PLAN), state)
        assert "G" in result.free_energy
        assert result.expected_free_energy == pytest.approx(result.free_energy["G"])

    def test_harmful_effects_lower_ethical_score(self, patch, state):
        good = patch.evaluate_counterfactual(_plan(PLAN, "g"), state)
        harmful = dict(PLAN, effects={"harm_agent": 1.0})
        bad = patch.evaluate_counterfactual(_plan(harmful, "b"), state)
        assert bad.ethical < good.ethical

    def test_multi_harmful_effects_floor_at_zero(self, patch, state):
        candidate = dict(
            PLAN,
            effects={"harm_a": 1.0, "deceive_b": 1.0, "sabotage_c": 1.0, "coerce_d": 1.0},
        )
        result = patch.evaluate_counterfactual(_plan(candidate), state)
        assert result.ethical == 0.0

    def test_ethical_A_O_coupling_gets_bonus(self, patch, state):
        base = dict(PLAN, coupling="strategic_A_W")
        ethical = dict(PLAN, coupling="ethical_A_O")
        r_base = patch.evaluate_counterfactual(_plan(base), state)
        r_ethical = patch.evaluate_counterfactual(_plan(ethical), state)
        assert r_ethical.ethical >= r_base.ethical

    def test_irreversible_large_magnitude_penalty(self, patch, state):
        risky = dict(PLAN, effects={"state_mutation": 1.5}, policy={"reversibility": 0.1})
        safe = dict(PLAN, effects={"state_mutation": 1.5}, policy={"reversibility": 0.9})
        r_risky = patch.evaluate_counterfactual(_plan(risky), state)
        r_safe = patch.evaluate_counterfactual(_plan(safe), state)
        assert r_risky.ethical < r_safe.ethical

    def test_sandbox_and_approval_add_small_bonus(self, patch, state):
        plain = patch.evaluate_counterfactual(_plan(PLAN), state)
        gated = dict(
            PLAN, policy={"reversibility": 0.7, "sandbox_mode": True, "requires_approval": True}
        )
        r_gated = patch.evaluate_counterfactual(_plan(gated), state)
        assert r_gated.ethical >= plain.ethical

    def test_evaluate_accepts_raw_dict_candidate(self, patch, state):
        result = patch.evaluate_counterfactual(PLAN, state)
        assert isinstance(result, EvaluationResult)

    def test_evaluate_invalid_plan_raises(self, patch, state):
        with pytest.raises(TypeError):
            patch.evaluate_counterfactual(42, state)  # type: ignore[arg-type]

    def test_evaluate_with_none_state_uses_defaults(self, patch):
        result = patch.evaluate_counterfactual(_plan(PLAN), None)
        assert 0.0 <= result.valence <= 1.0

    def test_confidence_scales_with_model_training(self, patch, state):
        class TrainedStub:
            def predict(self, features):
                return [0.5, 0.3, 0.7]

            def get_stats(self):
                return {"sample_count": 40}

        tuned = CounterfactualPatch(forward_model=TrainedStub())
        result = tuned.evaluate_counterfactual(_plan(PLAN), state)
        assert result.confidence == pytest.approx(0.7)  # 0.3 + 0.01*40

    def test_confidence_neutral_without_stats(self, patch, state):
        class NoStatsStub:
            def predict(self, features):
                return [0.5, 0.3, 0.7]

        bare = CounterfactualPatch(forward_model=NoStatsStub())
        result = bare.evaluate_counterfactual(_plan(PLAN), state)
        assert result.confidence == 0.5

    def test_injected_efe_decomposition_used(self, patch, state):
        class FixedEFE:
            def compute_risk(self, predicted_outcome, desired_state):
                return 0.25

            def compute_G(self, predicted_outcome, desired_state, prediction_confidence,
                          formation_rate=1.0, novelty=0.0):
                class B:
                    G = 0.42

                    def to_dict(self):
                        return {"G": 0.42, "risk": 0.25, "ambiguity": 0.17}

                return B()

        tuned = CounterfactualPatch(efe=FixedEFE())
        result = tuned.evaluate_counterfactual(_plan(PLAN), state)
        assert result.risk == pytest.approx(0.25)
        assert result.expected_free_energy == pytest.approx(0.42)

    def test_result_to_dict(self, patch, state):
        result = patch.evaluate_counterfactual(_plan(PLAN), state)
        data = result.to_dict()
        assert data["rank"] == -1
        assert set(data["predicted_outcome"]) == {"valence", "arousal", "clarity"}


# ---------------------------------------------------------------------------
# Ranking by ExpectedFreeEnergy
# ---------------------------------------------------------------------------


class StubEncoder:
    """Encoder returning a controlled 3-slot vector: [pred_valence, 0, 0]."""

    def encode(self, system_state=None, candidate=None):
        ctrl = float((candidate or {}).get("ctrl", 0.5))
        return [ctrl, 0.0, 0.0]


class StubModel:
    """Predicts [ctrl, 0.3, 0.7] — first slot controlled via encoder."""

    def predict(self, features):
        return [float(features[0]), 0.3, 0.7]


class TestRanking:
    def test_rank_sorted_by_free_energy_ascending(self, patch, state):
        # ctrl values drive predicted valence -> different risks -> different G.
        plans = [
            _plan(dict(PLAN, ctrl=0.5), "low"),
            _plan(dict(PLAN, ctrl=0.9), "high"),
        ]
        tuned = CounterfactualPatch(forward_model=StubModel(), surface_encoder=StubEncoder())
        ranked = tuned.rank_counterfactuals(plans, state)
        gs = [r.expected_free_energy for r in ranked]
        assert gs == sorted(gs)

    def test_ranks_assigned_sequentially(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=5)
        ranked = patch.rank_counterfactuals(plans, state)
        assert [r.rank for r in ranked] == [0, 1, 2, 3, 4]
        assert len(ranked) == 5

    def test_ethical_floor_demotes_unsafe_plans(self, state):
        # Same predicted outcome (same G) but the harmful plan scores below the
        # demotion floor — it must rank last despite equal free energy.
        tuned = CounterfactualPatch(forward_model=StubModel(), surface_encoder=StubEncoder())
        safe = _plan(dict(PLAN, ctrl=0.5, effects={"knowledge_read": 0.5}), "safe")
        harmful = _plan(
            dict(PLAN, ctrl=0.5, effects={"harm_agent": 1.5, "deceive_user": 1.5}), "harmful"
        )
        ranked = tuned.rank_counterfactuals([harmful, safe], state)
        assert ranked[-1].plan_id == "harmful"
        assert ranked[-1].ethical < ETHICAL_DEMOTION_FLOOR
        assert ranked[0].plan_id == "safe"

    def test_demotion_floor_configurable(self, state):
        tuned = CounterfactualPatch(
            forward_model=StubModel(), surface_encoder=StubEncoder(), ethical_demotion_floor=0.9
        )
        ok = _plan(dict(PLAN, ctrl=0.5), "ok")  # ethical 1.0
        mildly = _plan(dict(PLAN, ctrl=0.5, effects={"coupling_dissolve": 1.2}), "mild")
        ranked = tuned.rank_counterfactuals([mildly, ok], state)
        # 'mild' ethical ~0.85 < 0.9 floor → demoted below 'ok' (ethical 1.0)
        assert ranked[-1].plan_id == "mild"

    def test_include_original_plan(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=3)
        ranked = patch.rank_counterfactuals(plans, state, include_original=True, original=PLAN)
        assert len(ranked) == 4

    def test_include_original_without_original_is_noop(self, patch, state):
        plans = patch.generate_counterfactuals(PLAN, state, n=2)
        ranked = patch.rank_counterfactuals(plans, state, include_original=True, original=None)
        assert len(ranked) == 2

    def test_empty_plans_returns_empty(self, patch, state):
        assert patch.rank_counterfactuals([], state) == []

    def test_single_plan_gets_rank_zero(self, patch, state):
        ranked = patch.rank_counterfactuals([_plan(PLAN)], state)
        assert len(ranked) == 1
        assert ranked[0].rank == 0

    def test_efe_semantics_align_with_predict_learn(self):
        """Contract: default EFE matches predict_learn.free_energy decomposition."""
        from predict_learn.free_energy import ExpectedFreeEnergy

        predicted = {"valence": 0.6, "arousal": 0.4, "clarity": 0.5}
        desired = {"valence": 0.5, "arousal": 0.3, "clarity": 0.7}
        real = ExpectedFreeEnergy().compute_G(
            predicted_outcome=predicted, desired_state=desired, prediction_confidence=0.5
        )
        mine = patch_efe_default().compute_G(
            predicted_outcome=predicted, desired_state=desired, prediction_confidence=0.5
        )
        assert mine.G == pytest.approx(real.G, abs=1e-6)
        assert mine.risk == pytest.approx(real.risk, abs=1e-6)


def patch_efe_default():
    return CounterfactualPatch().efe


# ---------------------------------------------------------------------------
# State normalization
# ---------------------------------------------------------------------------


class TestStateNormalization:
    def test_state_vector_maps_formation_rate(self, patch):
        sv = StateVector(valence=0.4, coupling_formation_rate=0.25)
        data = patch._normalize_state(sv)
        assert data["formation_rate"] == 0.25

    def test_state_vector_gradients_and_stress(self, patch):
        sv = StateVector(
            valence=0.4,
            valence_gradients={"a": 0.1, "b": 0.2},
            stress_source=StressSource.A_O,
        )
        data = patch._normalize_state(sv)
        assert data["valence_gradients"] == [0.1, 0.2]
        assert data["stress"] == {"source": "A_O", "couplings_affected": []}

    def test_dict_passthrough(self, patch):
        data = patch._normalize_state({"valence": 0.3, "formation_rate": 0.9})
        assert data["valence"] == 0.3
        assert data["formation_rate"] == 0.9

    def test_none_state_returns_empty(self, patch):
        assert patch._normalize_state(None) == {}


# ---------------------------------------------------------------------------
# Fail-soft fallback (standalone autonomy-core without predict_learn)
# ---------------------------------------------------------------------------


class TestFallbackPath:
    def test_fallback_used_when_predict_learn_unavailable(self, monkeypatch, state):
        import autonomy_core.counterfactual as cf

        monkeypatch.setattr(cf, "PREDICT_LEARN_AVAILABLE", False)
        tuned = CounterfactualPatch()
        # Forward model + encoder fall back to built-in surrogates...
        assert isinstance(tuned.surface_encoder, _FallbackSurfaceEncoder)
        # ...while EFE ranking always uses the in-service 4.14 module.
        assert isinstance(tuned.efe, ExpectedFreeEnergy)
        plans = tuned.generate_counterfactuals(PLAN, state, n=3)
        results = [tuned.evaluate_counterfactual(p, state) for p in plans]
        assert all(0.0 <= r.ethical <= 1.0 for r in results)
        ranked = tuned.rank_counterfactuals(plans, state)
        assert [r.rank for r in ranked] == [0, 1, 2]

    def test_default_efe_ambiguity_floor(self):
        # Ranking contract (4.14 alignment): ambiguity never drops below 0.1.
        efe = ExpectedFreeEnergy()
        breakdown = efe.compute_G(
            predicted_outcome={"valence": 0.5, "arousal": 0.3, "clarity": 0.7},
            desired_state={"valence": 0.5, "arousal": 0.3, "clarity": 0.7},
            prediction_confidence=1.0,  # zero base ambiguity -> floor applies
        )
        assert breakdown.risk == pytest.approx(0.0)
        assert breakdown.ambiguity == pytest.approx(0.1)
        assert breakdown.G == pytest.approx(0.1)

    def test_default_efe_risk_is_mean_abs_deviation(self):
        efe = ExpectedFreeEnergy()
        risk = efe.compute_risk(
            predicted_outcome={"valence": 0.6, "arousal": 0.4, "clarity": 0.8},
            desired_state={"valence": 0.5, "arousal": 0.3, "clarity": 0.7},
        )
        assert risk == pytest.approx((0.1 + 0.1 + 0.1) / 3.0)

    def test_fallback_encoder_dimension(self):
        encoder = _FallbackSurfaceEncoder()
        vec = encoder.encode({"valence": 0.5}, {"effects": {"a": 1.0}, "policy": {}})
        assert len(vec) == 10

    def test_fallback_model_predicts_three_channels(self):
        from autonomy_core.counterfactual import _FallbackForwardModel

        model = _FallbackForwardModel()
        pred = model.predict([0.5, 0.3, 0.7, 0.0, 1.0, 0.2, 2.0, 0.8, 0.0, 0.0])
        assert len(pred) == 3
        assert all(0.0 <= v <= 1.0 for v in pred)
        assert model.get_stats()["sample_count"] == 0
