"""Phase 4.14 — ExpectedFreeEnergy epistemic + pragmatic decomposition tests.

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.7 ExpectedFreeEnergy (card
t_7cabb98d test target; the plan's precision-weighting and PredictStep
horizon areas are covered here too, per card):

* Risk (pragmatic value) — weighted channel deviations, predict-learn
  alignment, precision modulation
* Ambiguity (epistemic value) — confidence/formation/novelty mixture,
  min_ambiguity floor, clamping
* G decomposition — G = pragmatic + epistemic, weight scaling, breakdown
  contract identical to predict-learn's FreeEnergyBreakdown
* Precision weighting — set/get/clamp, map merge, duck-typed
  ApperceptionLayer absorption (mappings, metadata, get_precision)
* PredictStep horizon — discounted multi-step G (horizon=5/discount=0.95
  defaults), TrajectoryStep-like + Trajectory-like duck typing,
  per-step confidence, truncation, validation
* Ranking — rank_candidates (G ascending, 4.11-compatible contract) and
  rank_by_epistemic_value (exploration, information gain descending)
* thresholds.yaml config hook (risk_weights / ambiguity, fail-soft)
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.expected_free_energy import (
    CHANNELS,
    DEFAULT_DESIRED_STATE,
    DEFAULT_DISCOUNT,
    DEFAULT_HORIZON,
    DEFAULT_MIN_AMBIGUITY,
    PRECISION_CLIP,
    ExpectedFreeEnergy,
    FreeEnergyBreakdown,
    HorizonFreeEnergy,
)

CONFIG_DIR = Path(__file__).parents[2] / "config"


# ======================================================================
# HELPERS / FIXTURES
# ======================================================================


@pytest.fixture
def efe() -> ExpectedFreeEnergy:
    """Config-free EFE (uniform channel weights, 1/3 each)."""
    return ExpectedFreeEnergy()


class StubConfig:
    """Config stub exposing load_thresholds() for fail-soft tests."""

    def __init__(self, thresholds):
        self._thresholds = thresholds

    def load_thresholds(self):
        return self._thresholds


class RaisingConfig:
    """Config stub whose load_thresholds() always raises."""

    def load_thresholds(self):
        raise RuntimeError("config offline")


def outcome(valence: float, arousal: float, clarity: float) -> dict[str, float]:
    return {"valence": valence, "arousal": arousal, "clarity": clarity}


def trajectory_step(valence: float, arousal: float, clarity: float):
    """TrajectoryStep-like object (predict-learn attribute shape)."""
    return SimpleNamespace(
        step=1,
        predicted_valence=valence,
        predicted_arousal=arousal,
        predicted_clarity=clarity,
        value=valence,
        discounted_value=valence,
    )


def uniform_risk(predicted: dict[str, float], desired: dict[str, float]) -> float:
    """predict-learn-compatible risk at precision 1.0 (uniform weights)."""
    return sum(
        abs(float(predicted.get(ch, 0.0)) - float(desired.get(ch, 0.0)))
        for ch in CHANNELS
    ) / 3.0


# ======================================================================
# RISK (PRAGMATIC VALUE)
# ======================================================================


class TestComputeRisk:
    def test_uniform_weights_exact(self, efe):
        risk = efe.compute_risk(
            outcome(0.6, 0.4, 0.8), outcome(0.5, 0.3, 0.7)
        )
        # (0.1 + 0.1 + 0.1) / 3 = 0.1
        assert risk == pytest.approx(0.1)

    def test_missing_channels_default_zero(self, efe):
        risk = efe.compute_risk({"valence": 0.5}, DEFAULT_DESIRED_STATE)
        # |0| + |0.3| + |0.7| = 1.0 → /3
        assert risk == pytest.approx(1.0 / 3.0)

    def test_channel_weights_normalized(self):
        efe = ExpectedFreeEnergy(channel_weights={"valence": 2.0, "arousal": 1.0, "clarity": 1.0})
        assert efe.channel_weights["valence"] == pytest.approx(0.5)
        assert efe.channel_weights["arousal"] == pytest.approx(0.25)
        assert efe.channel_weights["clarity"] == pytest.approx(0.25)
        risk = efe.compute_risk(outcome(0.7, 0.0, 0.0), outcome(0.5, 0.0, 0.0))
        # 0.5 * 0.2 = 0.1
        assert risk == pytest.approx(0.1)

    def test_precision_modulates_risk(self):
        efe = ExpectedFreeEnergy(precision={"valence": 2.0})
        predicted = outcome(0.7, 0.0, 0.0)
        desired = outcome(0.5, 0.0, 0.0)
        weighted = efe.compute_risk(predicted, desired)
        unweighted = efe.compute_risk(predicted, desired, use_precision=False)
        # valence error 0.2 * weight 1/3 * precision 2.0; others zero
        assert weighted == pytest.approx(0.2 / 3.0 * 2.0)
        assert unweighted == pytest.approx(0.2 / 3.0)
        assert weighted > unweighted

    def test_precision_unset_channel_is_one(self, efe):
        efe.set_precision("arousal", 3.0)
        risk = efe.compute_risk(outcome(0.5, 0.6, 0.7), DEFAULT_DESIRED_STATE)
        # valence/clarity zero-error; arousal 0.3 * 1/3 * 3.0 = 0.3
        assert risk == pytest.approx(0.3)

    def test_risk_validation(self, efe):
        with pytest.raises(ValueError):
            efe.compute_risk("not-a-mapping", DEFAULT_DESIRED_STATE)
        with pytest.raises(ValueError):
            efe.compute_risk({"valence": "high"}, DEFAULT_DESIRED_STATE)
        with pytest.raises(ValueError):
            efe.compute_risk(outcome(0.5, 0.3, 0.7), 42)


# ======================================================================
# AMBIGUITY (EPISTEMIC VALUE)
# ======================================================================


class TestComputeAmbiguity:
    def test_high_confidence_hits_floor(self, efe):
        # base 0 + formation 0 + novelty 0 → clamped to min_ambiguity
        assert efe.compute_ambiguity(1.0, 1.0, 0.0) == pytest.approx(DEFAULT_MIN_AMBIGUITY)

    def test_zero_confidence_maxes_out(self, efe):
        # every ambiguity term at max: (1 + 1 + 1) / 3 = 1.0
        assert efe.compute_ambiguity(0.0, 0.0, 1.0) == pytest.approx(1.0)

    def test_mixture_exact(self, efe):
        # normalized 1/3 weights: ((1-0.5) + (1-0.5) + 1.0) / 3 = 2/3
        assert efe.compute_ambiguity(0.5, 0.5, 1.0) == pytest.approx(2.0 / 3.0)

    def test_confidence_out_of_range_clamped(self, efe):
        # conf -1 → base 1.0; formation/novelty contribute 0 → 1/3
        assert efe.compute_ambiguity(-1.0, 1.0, 0.0) == pytest.approx(1.0 / 3.0)
        # conf 5 → base 0 → floor
        assert efe.compute_ambiguity(5.0, 1.0, 0.0) == pytest.approx(DEFAULT_MIN_AMBIGUITY)

    def test_novelty_clamped(self, efe):
        # novelty > 1 clamps to 1 → (0 + 0 + 1)/3 + ... floor applies
        assert efe.compute_ambiguity(1.0, 1.0, 3.0) == pytest.approx(1.0 / 3.0)

    def test_custom_min_ambiguity_floor(self):
        efe = ExpectedFreeEnergy(min_ambiguity=0.4)
        assert efe.compute_ambiguity(1.0, 1.0, 0.0) == pytest.approx(0.4)

    def test_ambiguity_validation(self, efe):
        with pytest.raises(ValueError):
            efe.compute_ambiguity("high")
        with pytest.raises(ValueError):
            efe.compute_ambiguity(0.5, formation_rate="x")

    def test_min_ambiguity_range_validated(self):
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(min_ambiguity=1.0)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(min_ambiguity=-0.1)


# ======================================================================
# G DECOMPOSITION
# ======================================================================


class TestComputeG:
    def test_decomposition_exact(self, efe):
        breakdown = efe.compute_G(
            predicted_outcome=outcome(0.7, 0.2, 0.9),
            desired_state=outcome(0.5, 0.3, 0.7),
            prediction_confidence=0.6,
            formation_rate=1.0,
            novelty=0.1,
        )
        # risk = (0.2 + 0.1 + 0.2)/3; ambiguity = (0.4 + 0 + 0.1)/3
        assert breakdown.risk == pytest.approx(0.5 / 3.0)
        assert breakdown.ambiguity == pytest.approx(0.5 / 3.0)
        assert breakdown.pragmatic_value == pytest.approx(breakdown.risk)
        assert breakdown.epistemic_value == pytest.approx(breakdown.ambiguity)
        assert breakdown.G == pytest.approx(breakdown.pragmatic_value + breakdown.epistemic_value)

    def test_weight_scaling(self):
        efe = ExpectedFreeEnergy(risk_weight=2.0, ambiguity_weight=0.5)
        breakdown = efe.compute_G(
            outcome(0.5, 0.3, 0.7), DEFAULT_DESIRED_STATE, prediction_confidence=0.5
        )
        assert breakdown.pragmatic_value == pytest.approx(2.0 * breakdown.risk)
        assert breakdown.epistemic_value == pytest.approx(0.5 * breakdown.ambiguity)
        assert breakdown.G == pytest.approx(breakdown.pragmatic_value + breakdown.epistemic_value)

    def test_aligns_predict_learn_semantics(self, efe):
        """Hard-coded predict-learn formula values (Phase 4.8 alignment)."""
        breakdown = efe.compute_G(
            predicted_outcome=outcome(0.7, 0.2, 0.9),
            desired_state=outcome(0.5, 0.3, 0.7),
            prediction_confidence=0.6,
            formation_rate=1.0,
            novelty=0.1,
        )
        expected_risk = (abs(0.7 - 0.5) + abs(0.2 - 0.3) + abs(0.9 - 0.7)) / 3.0
        expected_ambiguity = (
            (1.0 - 0.6) * 1.0 + max(0.0, 1.0 - 1.0) * 1.0 + 0.1 * 1.0
        ) / 3.0
        assert breakdown.risk == pytest.approx(expected_risk)
        assert breakdown.ambiguity == pytest.approx(max(0.1, min(1.0, expected_ambiguity)))
        assert breakdown.G == pytest.approx(expected_risk + max(0.1, expected_ambiguity))

    def test_breakdown_to_dict_json_safe(self, efe):
        breakdown = efe.compute_G(outcome(0.5, 0.3, 0.7), DEFAULT_DESIRED_STATE, 0.5)
        payload = json.loads(json.dumps(breakdown.to_dict()))
        assert payload["G"] == pytest.approx(breakdown.G)
        assert set(payload) == {"G", "risk", "ambiguity", "pragmatic_value", "epistemic_value"}

    def test_constructor_validation(self):
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(risk_weight=-1.0)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(ambiguity_weight="x")
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(horizon=0)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(horizon=True)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(discount=0.0)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(discount=1.5)
        with pytest.raises(ValueError):
            ExpectedFreeEnergy(channel_weights={"valence": 0.0, "arousal": 0.0, "clarity": 0.0})


# ======================================================================
# PRECISION WEIGHTING (APPERCEPTIONLAYER INTEGRATION)
# ======================================================================


class TestPrecisionWeighting:
    def test_set_get_clamp(self, efe):
        efe.set_precision("valence", 10.0)
        assert efe.get_precision("valence") == PRECISION_CLIP[1] == 5.0
        efe.set_precision("arousal", 0.01)
        assert efe.get_precision("arousal") == PRECISION_CLIP[0] == 0.1
        assert efe.get_precision("clarity") == 1.0  # unset default

    def test_set_precision_validation(self, efe):
        with pytest.raises(ValueError):
            efe.set_precision("valence", "high")

    def test_update_from_precision_map(self, efe):
        applied = efe.update_from_precision_map({"valence": 2.0, "bogus": 9.0})
        assert applied == 1
        assert efe.get_precision("valence") == 2.0
        assert "bogus" not in efe.precision

    def test_update_from_precision_map_validation(self, efe):
        with pytest.raises(ValueError):
            efe.update_from_precision_map(42)
        with pytest.raises(ValueError):
            efe.update_from_precision_map({"valence": "x"})

    def test_get_all_precision_is_copy(self, efe):
        efe.set_precision("valence", 2.0)
        snapshot = efe.get_all_precision()
        snapshot["valence"] = 99.0
        assert efe.get_precision("valence") == 2.0

    def test_absorb_mapping(self, efe):
        applied = efe.absorb_apperception({"valence": 1.5, "clarity": 0.7})
        assert applied == 2
        assert efe.get_precision("valence") == pytest.approx(1.5)
        assert efe.get_precision("clarity") == pytest.approx(0.7)

    def test_absorb_metadata_scalar_applies_all_channels(self, efe):
        # ApperceptionLayer.synthesize metadata shape
        source = SimpleNamespace(metadata={"precision_weight": 0.8})
        applied = efe.absorb_apperception(source)
        assert applied == 3
        for channel in CHANNELS:
            assert efe.get_precision(channel) == pytest.approx(0.8)

    def test_absorb_metadata_scalar_clamped(self, efe):
        # precision below PRECISION_CLIP[0] clamps up
        source = SimpleNamespace(metadata={"precision_weight": 0.05})
        efe.absorb_apperception(source)
        assert efe.get_precision("valence") == PRECISION_CLIP[0]

    def test_absorb_metadata_per_channel_keys(self, efe):
        source = SimpleNamespace(
            metadata={"precision.valence": 2.0, "precision_arousal": 0.5, "bogus": 9.0}
        )
        applied = efe.absorb_apperception(source)
        assert applied == 2
        assert efe.get_precision("valence") == 2.0
        assert efe.get_precision("arousal") == 0.5

    def test_absorb_get_precision_protocol(self, efe):
        source = SimpleNamespace(
            get_precision=lambda ch: {"valence": 1.2, "arousal": 0.9, "clarity": 1.1}.get(ch)
        )
        applied = efe.absorb_apperception(source)
        assert applied == 3
        assert efe.get_precision("valence") == pytest.approx(1.2)

    def test_absorb_unsupported_returns_zero(self, efe):
        assert efe.absorb_apperception(42) == 0
        assert efe.absorb_apperception(object()) == 0
        assert efe.absorb_apperception(SimpleNamespace(metadata={"other": 1})) == 0

    def test_precision_modulates_compute_G_end_to_end(self):
        efe = ExpectedFreeEnergy(precision={"valence": 3.0})
        breakdown = efe.compute_G(
            outcome(0.8, 0.3, 0.7), DEFAULT_DESIRED_STATE, prediction_confidence=0.5
        )
        # valence error 0.3 * 1/3 * 3.0 = 0.3; others zero
        assert breakdown.risk == pytest.approx(0.3)
        assert breakdown.G == pytest.approx(0.3 + breakdown.ambiguity)


# ======================================================================
# PREDICTSTEP HORIZON INTEGRATION
# ======================================================================


class TestHorizon:
    def test_discounted_total_exact(self, efe):
        steps = [outcome(0.7, 0.2, 0.9), outcome(0.4, 0.5, 0.6)]
        desired = outcome(0.5, 0.3, 0.7)
        result = efe.compute_horizon_G(
            steps, desired, prediction_confidence=0.5, horizon=2, discount=0.5
        )
        g1 = efe.compute_G(steps[0], desired, 0.5).G
        g2 = efe.compute_G(steps[1], desired, 0.5).G
        # 1-based step discount (predict-learn convention): d^1 * G1 + d^2 * G2
        assert result.total_G == pytest.approx(0.5 * g1 + 0.25 * g2)
        assert result.discounted_G == pytest.approx([0.5 * g1, 0.25 * g2])

    def test_per_step_breakdowns(self, efe):
        steps = [outcome(0.5, 0.3, 0.7), outcome(0.6, 0.4, 0.8)]
        result = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5)
        assert isinstance(result, HorizonFreeEnergy)
        assert len(result.steps) == 2
        assert all(isinstance(b, FreeEnergyBreakdown) for b in result.steps)
        assert result.horizon == 2
        assert result.discount == DEFAULT_DISCOUNT

    def test_default_horizon_is_five(self, efe):
        assert efe.horizon == DEFAULT_HORIZON == 5
        assert efe.discount == 0.95

    def test_mean_and_undiscounted(self, efe):
        steps = [outcome(0.7, 0.2, 0.9), outcome(0.4, 0.5, 0.6)]
        result = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5, discount=1.0)
        assert result.undiscounted_G == pytest.approx(sum(b.G for b in result.steps))
        assert result.mean_G == pytest.approx(result.undiscounted_G / 2)
        assert result.total_G == pytest.approx(result.undiscounted_G)  # discount 1.0

    def test_horizon_truncation(self, efe):
        steps = [outcome(0.5, 0.3, 0.7)] * 3
        result = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5, horizon=2)
        assert result.horizon == 2
        assert len(result.steps) == 2

    def test_horizon_above_step_count_uses_all(self, efe):
        steps = [outcome(0.5, 0.3, 0.7)] * 2
        result = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5, horizon=9)
        assert result.horizon == 2

    def test_invalid_horizon(self, efe):
        with pytest.raises(ValueError):
            efe.compute_horizon_G([outcome(0.5, 0.3, 0.7)], DEFAULT_DESIRED_STATE, 0.5, horizon=0)
        with pytest.raises(ValueError):
            efe.compute_horizon_G([outcome(0.5, 0.3, 0.7)], DEFAULT_DESIRED_STATE, 0.5, horizon="x")

    def test_invalid_discount(self, efe):
        steps = [outcome(0.5, 0.3, 0.7)]
        with pytest.raises(ValueError):
            efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5, discount=0.0)
        with pytest.raises(ValueError):
            efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5, discount=1.5)

    def test_per_step_confidence_sequence(self, efe):
        steps = [outcome(0.5, 0.3, 0.7), outcome(0.5, 0.3, 0.7)]
        per_step = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, [0.9, 0.1])
        scalar = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5)
        assert per_step.total_G != pytest.approx(scalar.total_G)
        assert per_step.steps[0].ambiguity < per_step.steps[1].ambiguity

    def test_confidence_length_mismatch(self, efe):
        with pytest.raises(ValueError):
            efe.compute_horizon_G(
                [outcome(0.5, 0.3, 0.7)] * 2, DEFAULT_DESIRED_STATE, [0.9, 0.5, 0.1]
            )

    def test_trajectory_step_like_objects(self, efe):
        steps = [trajectory_step(0.7, 0.2, 0.9), trajectory_step(0.4, 0.5, 0.6)]
        result = efe.compute_horizon_G(steps, DEFAULT_DESIRED_STATE, 0.5)
        assert len(result.steps) == 2
        # equivalent to dict form
        dict_result = efe.compute_horizon_G(
            [outcome(0.7, 0.2, 0.9), outcome(0.4, 0.5, 0.6)], DEFAULT_DESIRED_STATE, 0.5
        )
        assert result.total_G == pytest.approx(dict_result.total_G)

    def test_bad_step_object_raises(self, efe):
        with pytest.raises(ValueError):
            efe.compute_horizon_G([SimpleNamespace(foo=1)], DEFAULT_DESIRED_STATE, 0.5)

    def test_empty_steps(self, efe):
        result = efe.compute_horizon_G([], DEFAULT_DESIRED_STATE, 0.5)
        assert result.horizon == 0
        assert result.steps == []
        assert result.total_G == 0.0
        assert result.undiscounted_G == 0.0
        assert result.mean_G == 0.0

    def test_horizon_to_dict_json_safe(self, efe):
        result = efe.compute_horizon_G(
            [outcome(0.5, 0.3, 0.7)], DEFAULT_DESIRED_STATE, 0.5
        )
        payload = json.loads(json.dumps(result.to_dict()))
        assert payload["horizon"] == 1
        assert len(payload["steps"]) == 1


class TestFromTrajectory:
    def test_uses_trajectory_horizon_and_discount(self, efe):
        trajectory = SimpleNamespace(
            steps=[trajectory_step(0.7, 0.2, 0.9), trajectory_step(0.4, 0.5, 0.6)],
            horizon=2,
            discount=0.8,
        )
        result = efe.from_trajectory(trajectory, DEFAULT_DESIRED_STATE, 0.5)
        assert result.horizon == 2
        assert result.discount == pytest.approx(0.8)
        g1 = efe.compute_G(outcome(0.7, 0.2, 0.9), DEFAULT_DESIRED_STATE, 0.5).G
        g2 = efe.compute_G(outcome(0.4, 0.5, 0.6), DEFAULT_DESIRED_STATE, 0.5).G
        # 1-based step discount: d^1 * G1 + d^2 * G2
        assert result.total_G == pytest.approx(0.8 * g1 + 0.64 * g2)

    def test_falls_back_to_instance_defaults(self, efe):
        trajectory = SimpleNamespace(steps=[trajectory_step(0.5, 0.3, 0.7)])
        result = efe.from_trajectory(trajectory, DEFAULT_DESIRED_STATE, 0.5)
        assert result.horizon == 1
        assert result.discount == DEFAULT_DISCOUNT

    def test_invalid_trajectory_horizon_ignored(self, efe):
        trajectory = SimpleNamespace(
            steps=[trajectory_step(0.5, 0.3, 0.7)], horizon=0, discount="x"
        )
        result = efe.from_trajectory(trajectory, DEFAULT_DESIRED_STATE, 0.5)
        assert result.horizon == 1  # from step count
        assert result.discount == DEFAULT_DISCOUNT

    def test_missing_steps_raises(self, efe):
        with pytest.raises(ValueError):
            efe.from_trajectory(SimpleNamespace(foo=1), DEFAULT_DESIRED_STATE, 0.5)

    def test_non_iterable_steps_raises(self, efe):
        with pytest.raises(ValueError):
            efe.from_trajectory(SimpleNamespace(steps=42), DEFAULT_DESIRED_STATE, 0.5)

    def test_per_step_confidence_passthrough(self, efe):
        trajectory = SimpleNamespace(
            steps=[trajectory_step(0.5, 0.3, 0.7), trajectory_step(0.5, 0.3, 0.7)],
            horizon=2,
            discount=1.0,
        )
        result = efe.from_trajectory(trajectory, DEFAULT_DESIRED_STATE, [0.9, 0.1])
        assert result.steps[0].ambiguity != result.steps[1].ambiguity


# ======================================================================
# RANKING (4.11 COUNTERFACTUAL / 4.15 EXPLORATION)
# ======================================================================


class TestRanking:
    def test_rank_candidates_ascending_G(self, efe):
        candidates = [
            {
                "id": "risky",
                "predicted_outcome": outcome(0.0, 0.9, 0.1),
                "prediction_confidence": 0.2,
            },
            {
                "id": "safe",
                "predicted_outcome": outcome(0.5, 0.3, 0.7),
                "prediction_confidence": 0.9,
            },
            {
                "id": "mid",
                "predicted_outcome": outcome(0.6, 0.4, 0.8),
                "prediction_confidence": 0.6,
            },
        ]
        ranked = efe.rank_candidates(candidates)
        assert [c["id"] for c in ranked] == ["safe", "mid", "risky"]
        assert all("free_energy" in c for c in ranked)
        gs = [c["free_energy"].G for c in ranked]
        assert gs == sorted(gs)

    def test_rank_candidates_defaults_applied(self, efe):
        candidate = {"predicted_outcome": outcome(0.5, 0.3, 0.7), "prediction_confidence": 0.5}
        ranked = efe.rank_candidates([candidate])
        explicit = efe.compute_G(
            outcome(0.5, 0.3, 0.7), DEFAULT_DESIRED_STATE, 0.5, 1.0, 0.0
        )
        assert ranked[0]["free_energy"].G == pytest.approx(explicit.G)

    def test_rank_candidates_does_not_mutate_input(self, efe):
        candidate = {"predicted_outcome": outcome(0.5, 0.3, 0.7), "prediction_confidence": 0.5}
        efe.rank_candidates([candidate])
        assert "free_energy" not in candidate

    def test_rank_by_epistemic_value_descending(self, efe):
        candidates = [
            {
                "id": "certain",
                "predicted_outcome": outcome(0.5, 0.3, 0.7),
                "prediction_confidence": 0.95,
            },
            {
                "id": "novel",
                "predicted_outcome": outcome(0.5, 0.3, 0.7),
                "prediction_confidence": 0.1,
                "novelty": 1.0,
            },
        ]
        ranked = efe.rank_by_epistemic_value(candidates)
        assert [c["id"] for c in ranked] == ["novel", "certain"]
        assert ranked[0]["free_energy"].epistemic_value > ranked[1]["free_energy"].epistemic_value

    def test_rank_by_epistemic_stable_ties(self, efe):
        candidates = [
            {"id": "a", "predicted_outcome": outcome(0.5, 0.3, 0.7), "prediction_confidence": 0.5},
            {"id": "b", "predicted_outcome": outcome(0.5, 0.3, 0.7), "prediction_confidence": 0.5},
        ]
        ranked = efe.rank_by_epistemic_value(candidates)
        assert [c["id"] for c in ranked] == ["a", "b"]  # stable sort

    def test_rank_empty(self, efe):
        assert efe.rank_candidates([]) == []
        assert efe.rank_by_epistemic_value([]) == []

    def test_rank_non_mapping_raises(self, efe):
        with pytest.raises(ValueError):
            efe.rank_candidates([42])


# ======================================================================
# THRESHOLDS.YAML CONFIG HOOK
# ======================================================================


class TestConfigHook:
    def test_real_config_applies_risk_and_ambiguity(self):
        config = AutonomyConfig(thresholds_path=CONFIG_DIR / "thresholds.yaml")
        efe = ExpectedFreeEnergy(config=config)
        # thresholds.yaml risk_weights: valence 0.5, arousal 0.3, clarity 0.2
        assert efe.channel_weights["valence"] == pytest.approx(0.5)
        assert efe.channel_weights["arousal"] == pytest.approx(0.3)
        assert efe.channel_weights["clarity"] == pytest.approx(0.2)
        assert efe.min_ambiguity == pytest.approx(0.1)
        # yaml weights (1.0/1.0/1.0) normalize to 1/3 each
        assert efe.ambiguity_weights["confidence"] == pytest.approx(1.0 / 3.0)
        assert efe.ambiguity_weights["formation"] == pytest.approx(1.0 / 3.0)
        assert efe.ambiguity_weights["novelty"] == pytest.approx(1.0 / 3.0)
        assert efe.config_warnings == []

    def test_config_weighted_risk(self):
        config = AutonomyConfig(thresholds_path=CONFIG_DIR / "thresholds.yaml")
        efe = ExpectedFreeEnergy(config=config)
        risk = efe.compute_risk(
            outcome(0.7, 0.7, 0.2), outcome(0.5, 0.3, 0.7)
        )
        # 0.5*0.2 + 0.3*0.4 + 0.2*0.5 = 0.1 + 0.12 + 0.1 = 0.32
        assert risk == pytest.approx(0.32)

    def test_stub_config_overrides(self):
        stub = StubConfig(
            {
                "risk_weights": {"valence": 1.0, "arousal": 0.0, "clarity": 0.0},
                "ambiguity": {"min_ambiguity": 0.2, "novelty_weight": 2.0},
            }
        )
        efe = ExpectedFreeEnergy(config=stub)
        assert efe.channel_weights["valence"] == pytest.approx(1.0)
        assert efe.channel_weights["arousal"] == pytest.approx(0.0)
        assert efe.min_ambiguity == pytest.approx(0.2)
        # novelty_weight 2.0 merges over uniform 1/3 defaults:
        # {1/3, 1/3, 2.0} / (8/3) → novelty 0.75, others 0.125
        assert efe.ambiguity_weights["novelty"] == pytest.approx(0.75)
        assert efe.ambiguity_weights["confidence"] == pytest.approx(0.125)

    def test_invalid_config_values_warn_and_keep_defaults(self):
        stub = StubConfig(
            {
                "risk_weights": {"valence": -1.0},
                "ambiguity": {"min_ambiguity": 5.0},
            }
        )
        efe = ExpectedFreeEnergy(config=stub)
        assert efe.channel_weights["valence"] == pytest.approx(1.0 / 3.0)
        assert efe.min_ambiguity == DEFAULT_MIN_AMBIGUITY
        assert any("risk_weights.valence" in w for w in efe.config_warnings)
        assert any("min_ambiguity" in w for w in efe.config_warnings)

    def test_config_load_failure_fail_soft(self):
        efe = ExpectedFreeEnergy(config=RaisingConfig())
        assert efe.min_ambiguity == DEFAULT_MIN_AMBIGUITY
        assert "thresholds load failed; using defaults" in efe.config_warnings

    def test_non_mapping_sections_warn(self):
        stub = StubConfig({"risk_weights": [1, 2], "ambiguity": "nope"})
        efe = ExpectedFreeEnergy(config=stub)
        assert len(efe.config_warnings) == 2
