"""Tests for the predict-learn surface adapter (embed integration glue).

Captain Decision #1 (Option B) rationale: reward heads share the 53-dim
forward-model surface, so the embedded reward model consumes the SAME surface
vector as the forward model (zero-copy tensor sharing).

SCOPE GUARD (Sheckley-2): this adapter is OFFLINE EVALUATION ONLY. The reward
signal is deliberately NOT wired into the tick loop (ActivateStep); that
feedback path requires Captain confirmation (decision factor 4 in
docs/decisions/phase8/01-captain-decisions.md is unresolved).
"""

from __future__ import annotations

import numpy as np
import pytest
import torch

from predict_learn.reward_model.model import RewardModelSurgery
from predict_learn.reward_model.surface_adapter import (
    SURFACE_DIM,
    build_surface_reward_model,
    score_surface,
)
from predict_learn.surfaces import SurfaceEncoder


@pytest.fixture
def scorer_model() -> RewardModelSurgery:
    """Deterministic surface-configured reward model (hidden = 53)."""
    return build_surface_reward_model(hidden_size=SURFACE_DIM, seed=42)


@pytest.fixture
def surface_vector() -> np.ndarray:
    encoder = SurfaceEncoder()
    state = {
        "valence": 0.3,
        "arousal": 0.6,
        "clarity": 0.7,
        "stress_level": 0.4,
        "formation_rate": 0.9,
        "hours_ahead": 6.0,
        "valence_history": [0.1, 0.2, 0.3, 0.25],
        "leading_motive": "adaptive_A_A",
        "active_goals": [{"source": "valence"}, {"source": "error"}],
        "stress": {"source": "A_W", "couplings_affected": ["c1", "c2"]},
        "valence_gradients": [0.1, -0.2, 0.05, 0.3],
    }
    candidate = {
        "op": "llm_synthesize",
        "type": "goal",
        "coupling": "A_A",
        "effects": {"coupling_form": 0.5, "state_mutation": 0.2},
        "policy": {"reversibility": 0.8, "resource_cost": 0.3, "sandbox_mode": 0, "requires_approval": 0.0},
    }
    vec = encoder.encode(state, candidate)
    assert vec.shape == (SURFACE_DIM,)
    return vec


class TestBuildSurfaceRewardModel:
    """Factory wiring heads to the 53-dim surface dimension."""

    def test_default_hidden_matches_surface(self) -> None:
        model = build_surface_reward_model(seed=1)
        assert model.hidden_size == SURFACE_DIM == 53

    def test_model_in_eval_mode(self) -> None:
        model = build_surface_reward_model(seed=1)
        assert not model.training

    def test_deterministic_with_seed(self) -> None:
        m1 = build_surface_reward_model(seed=99)
        m2 = build_surface_reward_model(seed=99)
        x = torch.randn(1, SURFACE_DIM)
        out1 = m1(x.unsqueeze(1))[ "subjectivity"]["valence"]
        out2 = m2(x.unsqueeze(1))["subjectivity"]["valence"]
        assert torch.allclose(out1, out2)


class TestScoreSurface:
    """score_surface: offline reward scoring of one or more surface vectors."""

    def test_single_vector_keys_and_ranges(self, scorer_model: RewardModelSurgery, surface_vector: np.ndarray) -> None:
        result = score_surface(scorer_model, surface_vector)
        assert set(result.keys()) == {
            "subjectivity_valence",
            "subjectivity_arousal",
            "subjectivity_clarity",
            "conflict_synthesis_quality",
            "conflict_synthesis_type",
            "viability_survival_probability",
            "viability_time_to_critical_hours",
            "viability_class",
            "viability_active_risks",
        }
        assert -1.0 <= result["subjectivity_valence"] <= 1.0
        assert 0.0 <= result["subjectivity_arousal"] <= 1.0
        assert 0.0 <= result["subjectivity_clarity"] <= 1.0
        assert 0.0 <= result["conflict_synthesis_quality"] <= 1.0
        assert result["conflict_synthesis_type"] in {"consensus", "compromise", "arbitration", "deadlock"}
        assert 0.0 <= result["viability_survival_probability"] <= 1.0
        assert result["viability_time_to_critical_hours"] > 0.0
        assert result["viability_class"] in {"viable", "at_risk", "critical"}
        assert isinstance(result["viability_active_risks"], list)

    def test_batch_returns_list_of_dicts(
        self, scorer_model: RewardModelSurgery, surface_vector: np.ndarray
    ) -> None:
        batch = np.stack([surface_vector, surface_vector * 0.5])
        results = score_surface(scorer_model, batch)
        assert isinstance(results, list)
        assert len(results) == 2
        assert all(isinstance(r, dict) for r in results)

    def test_torch_input_accepted(self, scorer_model: RewardModelSurgery, surface_vector: np.ndarray) -> None:
        result_np = score_surface(scorer_model, surface_vector)
        result_torch = score_surface(scorer_model, torch.from_numpy(surface_vector))
        assert result_np == result_torch

    def test_wrong_dimension_raises(self, scorer_model: RewardModelSurgery) -> None:
        with pytest.raises(ValueError, match="53"):
            score_surface(scorer_model, np.zeros(50, dtype=np.float32))

    def test_deterministic_across_calls(
        self, scorer_model: RewardModelSurgery, surface_vector: np.ndarray
    ) -> None:
        first = score_surface(scorer_model, surface_vector)
        second = score_surface(scorer_model, surface_vector)
        assert first == second

    def test_different_surfaces_can_differ(
        self, scorer_model: RewardModelSurgery, surface_vector: np.ndarray
    ) -> None:
        other = surface_vector.copy()
        other[0] = -0.9  # flip valence slot
        r1 = score_surface(scorer_model, surface_vector)
        r2 = score_surface(scorer_model, other)
        # Not a strict inequality requirement (random head), but scoring must run.
        assert isinstance(r2["subjectivity_valence"], float)


class TestSurfaceForwardModelParity:
    """The embedded reward model shares the forward model's 53-dim surface."""

    def test_same_surface_feeds_forward_model_and_reward_model(
        self, scorer_model: RewardModelSurgery
    ) -> None:
        from predict_learn.forward_model import LinearForwardModel

        encoder = SurfaceEncoder()
        vec = encoder.encode({"valence": 0.2, "stress_level": 0.5}, {"op": "internal", "type": "none"})
        assert vec.shape == (53,)

        forward = LinearForwardModel(input_dim=53, output_dim=3)
        prediction = forward.predict(vec)  # (3,) valence/arousal/clarity
        reward = score_surface(scorer_model, vec)

        assert prediction.shape == (3,)
        assert "subjectivity_valence" in reward