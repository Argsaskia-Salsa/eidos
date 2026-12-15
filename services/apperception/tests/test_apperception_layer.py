"""Phase 4.7 — Apperception Layer tests (Kantian synthesis + PRERS + MICE).

Covers the full 4.7 deliverable set per PHASE4_KANBAN.md §4.7 and
REALITY_GROUNDING_TESTS_PLAN.md §4.1 (single-file convention per repo
practice, siblings 4.2/4.3/4.4):

- Kantian synthesis producing valid ``ThoughtVector`` (4.7.1, 4.7.2)
- SOUL modulation of apperceptive mass + precision weighting (4.7.3)
- ``SelfAwarenessCheck`` fragmentation detection (4.7.4)
- ``GroundAlignment`` against RealityTestingLayer + SocialModel (4.7.5)
- ``ApperceptionGenerative`` MICE exploration candidates (4.7.6)
- G1 §4 StateVector contract (``get_apperception_vector`` RPC payload)
"""

import json
from unittest.mock import patch

import numpy as np
import pytest

from apperception.config import ApperceptionConfig
from apperception.layer import (
    ApperceptionGenerative,
    ApperceptionLayer,
    GroundAlignment,
    SelfAwarenessCheck,
)
from apperception.types import (
    ApperceptionMode,
    ApperceptionResult,
    ThoughtVector,
)

DIM = 32


def unit(vec) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float64)
    return arr / (np.linalg.norm(arr) + 1e-8)


def basis(index: int, dim: int = DIM) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float64)
    vec[index] = 1.0
    return vec


def make_layer(ground_index: int = 0, **kwargs) -> ApperceptionLayer:
    ground = basis(ground_index)
    return ApperceptionLayer(dim=DIM, ground=ground, **kwargs)


def mk_thought(
    direction,
    magnitude: float = 0.8,
    ground_alignment: float = 0.9,
    birth_step: int = 1,
) -> ThoughtVector:
    return ThoughtVector(
        direction=np.asarray(direction, dtype=np.float64),
        magnitude=magnitude,
        persistence=0.5,
        ground_alignment=ground_alignment,
        birth_step=birth_step,
        metadata={},
    )


# ---------------------------------------------------------------------------
# Fixtures (REALITY_GROUNDING_TESTS_PLAN.md §fixtures)
# ---------------------------------------------------------------------------


@pytest.fixture
def apperception_layer() -> ApperceptionLayer:
    return ApperceptionLayer(dim=DIM, ground=basis(0))


@pytest.fixture
def thought_vector() -> ThoughtVector:
    return mk_thought(basis(0))


# ---------------------------------------------------------------------------
# 4.7.1 / 4.7.2 — Kantian synthesis produces valid ThoughtVector
# ---------------------------------------------------------------------------


class TestThoughtVectorSynthesis:
    def test_synthesize_produces_valid_thought_vector(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        thought = result.thought_vector
        assert thought is not None
        assert thought.direction.shape == (DIM,)
        assert np.isclose(np.linalg.norm(thought.direction), 1.0, atol=1e-6)
        assert 0.0 <= thought.magnitude <= 1.0
        assert 0.0 <= thought.persistence <= 1.0
        assert 0.0 <= thought.ground_alignment <= 1.0
        assert thought.birth_step >= 1
        assert isinstance(thought.metadata, dict)

    def test_synthesize_direction_is_unit_norm(self, apperception_layer):
        rng = np.random.default_rng(7)
        percepts = [{"embedding": rng.normal(0, 1, DIM)} for _ in range(3)]
        result = apperception_layer.synthesize(percepts)
        assert np.isclose(np.linalg.norm(result.thought_vector.direction), 1.0, atol=1e-6)

    def test_synthesize_percept_only_magnitude_exact(self, apperception_layer):
        # precision=0.75, mass_weight=0.5, percept alone -> 0.75/1.25 = 0.6
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert result.coherence == pytest.approx(0.6, abs=1e-9)

    def test_synthesize_memory_only_magnitude_exact(self, apperception_layer):
        # mass_weight alone -> 0.5/1.25 = 0.4
        result = apperception_layer.synthesize(None, memory={"direction": basis(1)})
        assert result.coherence == pytest.approx(0.4, abs=1e-9)

    def test_synthesize_aligned_sources_full_magnitude(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}], memory={"direction": basis(0)}
        )
        # Both sources aligned: resultant norm = precision + mass_weight -> 1.0
        assert result.coherence == pytest.approx(1.0, abs=1e-6)

    def test_synthesize_opposed_sources_low_magnitude(self, apperception_layer):
        # |precision - mass_weight| / (precision + mass_weight) = 0.25/1.25 = 0.2
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}], memory={"direction": -basis(0)}
        )
        assert result.coherence == pytest.approx(0.2, abs=1e-6)
        assert result.thought_vector.direction == pytest.approx(basis(0), abs=1e-6)

    def test_synthesize_no_evidence_returns_none_vector(self, apperception_layer):
        result = apperception_layer.synthesize([], memory={})
        assert result.thought_vector is None
        assert result.coherence == 0.0
        assert result.stress_level == 1.0
        assert result.synthesized_mass.get("no_evidence") is True
        assert result.self_awareness_score == 0.0
        assert result.ground_alignment_score == 0.0

    def test_synthesize_none_percepts_no_evidence(self, apperception_layer):
        result = apperception_layer.synthesize(None)
        assert result.thought_vector is None
        assert result.synthesized_mass.get("no_evidence") is True

    def test_synthesize_birth_step_increments(self, apperception_layer):
        steps = []
        for _ in range(3):
            result = apperception_layer.synthesize([{"embedding": basis(0)}])
            steps.append(result.thought_vector.birth_step)
        assert steps == [1, 2, 3]

    def test_synthesize_result_contract_fields(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert isinstance(result, ApperceptionResult)
        assert result.mode == ApperceptionMode.IDLE
        assert 0.0 <= result.self_awareness_score <= 1.0
        assert 0.0 <= result.ground_alignment_score <= 1.0
        assert "mass_weight" in result.synthesized_mass
        assert "precision_weight" in result.synthesized_mass

    def test_synthesize_stress_level_complements_coherence(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert result.stress_level == pytest.approx(1.0 - result.coherence, abs=1e-9)

    def test_synthesize_percept_dim_mismatch_raises(self, apperception_layer):
        with pytest.raises(ValueError, match="does not match layer dim"):
            apperception_layer.synthesize([{"embedding": np.zeros(16)}])

    def test_synthesize_memory_dim_mismatch_raises(self, apperception_layer):
        with pytest.raises(ValueError, match="does not match layer dim"):
            apperception_layer.synthesize(None, memory={"direction": np.zeros(16)})

    def test_synthesize_bare_ndarray_percept_accepted(self, apperception_layer):
        result = apperception_layer.synthesize([basis(0), basis(0)])
        assert result.thought_vector is not None
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.5)

    def test_synthesize_metadata_records_weights(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}], memory={"direction": basis(1)}
        )
        metadata = result.thought_vector.metadata
        assert metadata["synthesis"] == "kantian"
        assert metadata["mass_weight"] == pytest.approx(0.5)
        assert metadata["precision_weight"] == pytest.approx(0.75)
        assert metadata["percept_count"] == 1
        assert metadata["memory_used"] is True

    def test_synthesize_prers_profile_passthrough(self, apperception_layer):
        profile = [0.1] * 11
        result = apperception_layer.synthesize(
            None, memory={"direction": basis(0), "prers_profile": profile}
        )
        assert result.thought_vector.metadata["prers_profile"] == pytest.approx(profile)

    def test_synthesize_persistence_within_bounds(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert 0.0 <= result.thought_vector.persistence <= 1.0

    def test_synthesize_zero_weight_percept_contributes_nothing(self, apperception_layer):
        # weight-0 percept collapses to zero direction -> memory-only result
        result = apperception_layer.synthesize(
            [{"embedding": basis(5), "weight": 0.0}], memory={"direction": basis(1)}
        )
        assert result.coherence == pytest.approx(0.4, abs=1e-9)
        assert result.thought_vector.direction == pytest.approx(unit(basis(1)), abs=1e-6)

    def test_synthesize_zero_norm_embedding_skipped(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": np.zeros(DIM)}], memory={"direction": basis(1)}
        )
        assert result.coherence == pytest.approx(0.4, abs=1e-9)

    def test_synthesize_invalid_percept_entries_skipped(self, apperception_layer):
        # dict without embedding, and non-dict/array entries are ignored
        result = apperception_layer.synthesize([{"foo": 1}, "text", 42])
        assert result.thought_vector is None


# ---------------------------------------------------------------------------
# 4.7.3 — SOUL modulation affects apperceptive mass + precision weighting
# ---------------------------------------------------------------------------


class TestSoulModulation:
    def test_no_modulation_uses_base_weights(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.5)
        assert result.synthesized_mass["precision_weight"] == pytest.approx(0.75)

    def test_positive_coherence_mod_raises_mass_weight(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_coherence_mod": 0.1},
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.6)

    def test_negative_coherence_mod_lowers_mass_weight(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_coherence_mod": -0.2},
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.3)

    def test_positive_temperature_mod_raises_precision(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_temperature_mod": 0.1},
        )
        assert result.synthesized_mass["precision_weight"] == pytest.approx(0.85)

    def test_negative_temperature_mod_lowers_precision(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_temperature_mod": -0.3},
        )
        assert result.synthesized_mass["precision_weight"] == pytest.approx(0.45)

    def test_mass_weight_clamped_low(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_coherence_mod": -1.0},
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.05)

    def test_mass_weight_clamped_high(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_coherence_mod": 1.0},
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(0.95)

    def test_precision_clamped_both_ends(self, apperception_layer):
        high = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_temperature_mod": 1.0},
        )
        low = apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={"apperception_temperature_mod": -1.0},
        )
        assert high.synthesized_mass["precision_weight"] == pytest.approx(0.95)
        assert low.synthesized_mass["precision_weight"] == pytest.approx(0.05)

    def test_modulation_shifts_direction_toward_percept(self, apperception_layer):
        percept, mass = basis(0), basis(1)
        # Stability modulation (mass up, precision down) pulls toward mass.
        stable = apperception_layer.synthesize(
            [{"embedding": percept}],
            memory={"direction": mass},
            soul_modulation={
                "apperception_coherence_mod": 0.3,
                "apperception_temperature_mod": -0.3,
            },
        )
        # Evolution modulation (mass down, precision up) pulls toward percept.
        evolving = apperception_layer.synthesize(
            [{"embedding": percept}],
            memory={"direction": mass},
            soul_modulation={
                "apperception_coherence_mod": -0.3,
                "apperception_temperature_mod": 0.3,
            },
        )
        cos_stable = float(np.dot(stable.thought_vector.direction, mass))
        cos_evolving = float(np.dot(evolving.thought_vector.direction, mass))
        assert cos_stable > cos_evolving

    def test_modulation_does_not_mutate_layer_params(self, apperception_layer):
        before = (apperception_layer.coherence_threshold, apperception_layer.noise_temperature)
        apperception_layer.synthesize(
            [{"embedding": basis(0)}],
            soul_modulation={
                "apperception_coherence_mod": -0.05,
                "apperception_temperature_mod": 0.1,
            },
        )
        after = (apperception_layer.coherence_threshold, apperception_layer.noise_temperature)
        assert before == after

    def test_soul_modulation_applied_flag(self, apperception_layer):
        empty = apperception_layer.synthesize([{"embedding": basis(0)}], soul_modulation={})
        filled = apperception_layer.synthesize(
            [{"embedding": basis(0)}], soul_modulation={"prers_focus": [0]}
        )
        assert empty.synthesized_mass["soul_modulation_applied"] is False
        assert filled.synthesized_mass["soul_modulation_applied"] is True

    def test_real_soul_manager_modulation_integration(self):
        from identity.soul_manager import SOULManager

        soul = SOULManager(voice_id="pixie")
        modulation = soul.get_evolution_modulation()
        assert "apperception_coherence_mod" in modulation
        assert "apperception_temperature_mod" in modulation

        layer = make_layer()
        result = layer.synthesize([{"embedding": basis(0)}], soul_modulation=modulation)
        expected_mass = float(
            np.clip(0.5 + modulation["apperception_coherence_mod"], 0.05, 0.95)
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(expected_mass)
        assert result.synthesized_mass["soul_modulation_applied"] is True

    def test_real_soul_manager_evolution_changes_weights(self):
        from identity.soul_manager import SOULManager

        soul = SOULManager(voice_id="pixie")
        soul.apply_prers_deltas({0: 1.0, 8: 0.8})
        modulation = soul.get_evolution_modulation()

        layer = make_layer()
        result = layer.synthesize([{"embedding": basis(0)}], soul_modulation=modulation)
        expected_mass = float(
            np.clip(0.5 + modulation["apperception_coherence_mod"], 0.05, 0.95)
        )
        expected_precision = float(
            np.clip(0.75 + modulation["apperception_temperature_mod"], 0.05, 0.95)
        )
        assert result.synthesized_mass["mass_weight"] == pytest.approx(expected_mass)
        assert result.synthesized_mass["precision_weight"] == pytest.approx(expected_precision)


# ---------------------------------------------------------------------------
# 4.7.4 — SelfAwarenessCheck: coherence + fragmentation detection
# ---------------------------------------------------------------------------


class TestSelfAwarenessCheck:
    def test_empty_window_report(self):
        checker = SelfAwarenessCheck()
        report = checker.evaluate()
        assert report.coherent is True
        assert report.coherence_score == 0.0
        assert report.fragmentation_score == 0.0
        assert report.n_observed == 0
        assert report.flags == ["no_observations"]

    def test_single_observation_cannot_fragment(self):
        checker = SelfAwarenessCheck()
        report = checker.update(mk_thought(basis(0), magnitude=0.8, ground_alignment=0.9))
        assert report.fragmentation_score == 0.0
        assert report.coherence_score == pytest.approx(0.8)
        assert "insufficient_history" in report.flags
        assert report.coherent is True

    def test_single_low_magnitude_flagged(self):
        checker = SelfAwarenessCheck()
        report = checker.update(mk_thought(basis(0), magnitude=0.1, ground_alignment=0.9))
        assert "magnitude_collapse" in report.flags
        assert report.coherent is False

    def test_single_low_ground_flagged(self):
        checker = SelfAwarenessCheck()
        report = checker.update(mk_thought(basis(0), magnitude=0.8, ground_alignment=0.1))
        assert "ground_drift" in report.flags
        assert report.coherent is False

    def test_coherent_stream_passes(self):
        checker = SelfAwarenessCheck()
        rng = np.random.default_rng(3)
        for _ in range(5):
            direction = unit(basis(0) + 0.05 * rng.normal(0, 1, DIM))
            report = checker.update(mk_thought(direction, magnitude=0.8, ground_alignment=0.9))
        assert report.coherent is True
        assert report.fragmentation_score < 0.2
        assert report.coherence_score > 0.6

    def test_fragmented_stream_detected(self):
        checker = SelfAwarenessCheck(fragmentation_threshold=0.4)
        for i in range(4):
            report = checker.update(mk_thought(basis(i), magnitude=0.8, ground_alignment=0.9))
        # 4 orthogonal directions: mean cosine ~0 -> fragmentation 0.5 > 0.4
        assert report.fragmentation_score > 0.4
        assert report.coherent is False
        assert "fragmentation" in report.flags

    def test_anti_correlated_stream_detected(self):
        checker = SelfAwarenessCheck()
        # Two exactly opposite directions: mean cosine -1 -> fragmentation 1.0
        for sign in (1.0, -1.0):
            report = checker.update(
                mk_thought(sign * basis(0), magnitude=0.8, ground_alignment=0.9)
            )
        assert report.fragmentation_score == pytest.approx(1.0, abs=1e-6)
        assert report.coherent is False
        assert "fragmentation" in report.flags

    def test_magnitude_collapse_over_window(self):
        checker = SelfAwarenessCheck()
        for _ in range(3):
            report = checker.update(
                mk_thought(basis(0), magnitude=0.05, ground_alignment=0.9)
            )
        assert "magnitude_collapse" in report.flags
        assert report.coherent is False

    def test_window_eviction(self):
        checker = SelfAwarenessCheck(window=3, fragmentation_threshold=0.4)
        for _ in range(2):
            checker.update(mk_thought(basis(0), magnitude=0.8, ground_alignment=0.9))
        # Now flood with fragmented directions; old coherent ones evicted.
        for i in range(1, 4):
            report = checker.update(mk_thought(basis(i), magnitude=0.8, ground_alignment=0.9))
        assert checker.observations == 3
        assert report.coherent is False

    def test_reset_clears_history(self):
        checker = SelfAwarenessCheck()
        checker.update(mk_thought(basis(0)))
        checker.reset()
        assert checker.observations == 0
        assert checker.evaluate().flags == ["no_observations"]

    def test_evaluate_does_not_record(self):
        checker = SelfAwarenessCheck()
        checker.update(mk_thought(basis(0)))
        before = checker.observations
        checker.evaluate()
        checker.evaluate()
        assert checker.observations == before

    def test_report_field_ranges(self):
        checker = SelfAwarenessCheck()
        report = checker.update(mk_thought(basis(0), magnitude=0.7, ground_alignment=0.8))
        assert 0.0 <= report.coherence_score <= 1.0
        assert 0.0 <= report.fragmentation_score <= 1.0
        assert report.magnitude_stability == pytest.approx(0.7)
        assert report.n_observed == 1

    def test_custom_thresholds_change_verdict(self):
        strict = SelfAwarenessCheck(fragmentation_threshold=0.1)
        loose = SelfAwarenessCheck(fragmentation_threshold=0.9)
        for i in range(3):
            strict_report = strict.update(mk_thought(basis(i), 0.8, 0.9))
            loose_report = loose.update(mk_thought(basis(i), 0.8, 0.9))
        assert strict_report.coherent is False
        assert loose_report.coherent is True

    def test_layer_synthesize_feeds_self_awareness(self, apperception_layer):
        apperception_layer.synthesize([{"embedding": basis(0)}])
        apperception_layer.synthesize([{"embedding": basis(0)}])
        assert apperception_layer.self_awareness.observations == 2

    def test_coherent_syntheses_stay_coherent(self, apperception_layer):
        scores = []
        for _ in range(4):
            result = apperception_layer.synthesize([{"embedding": basis(0)}])
            scores.append(result.self_awareness_score)
            assert result.synthesized_mass["self_awareness"]["coherent"] is True
        assert scores[-1] >= scores[0]

    def test_orthogonal_syntheses_fragment_with_low_threshold(self):
        layer = make_layer()
        layer.self_awareness = SelfAwarenessCheck(fragmentation_threshold=0.4)
        reports = []
        for i in range(4):
            result = layer.synthesize([{"embedding": basis(i)}])
            reports.append(result.synthesized_mass["self_awareness"])
        assert any(r["fragmentation"] > 0.4 for r in reports)


# ---------------------------------------------------------------------------
# 4.7.5 — GroundAlignment: RealityTestingLayer + SocialModel validation
# ---------------------------------------------------------------------------


class _FakeReality:
    def __init__(self, reliability: float):
        self._reliability = reliability
        self.calls: list[str] = []

    def get_tool_reliability(self, tool_name: str) -> float:
        self.calls.append(tool_name)
        return self._reliability


class _FakeSocial:
    def __init__(self, reliability: float, raise_on: str | None = None):
        self._reliability = reliability
        self._raise_on = raise_on

    def get_intent_reliability(self, intent_type) -> float:
        if self._raise_on is not None and str(intent_type) == self._raise_on:
            raise ValueError(f"unknown intent {intent_type}")
        return self._reliability


class TestGroundAlignment:
    def test_geometric_aligned(self):
        ga = GroundAlignment(ground=basis(0))
        report = ga.validate(mk_thought(basis(0)))
        assert report.components["geometric"] == pytest.approx(1.0)
        assert report.score == pytest.approx(1.0)
        assert report.validated is True

    def test_geometric_orthogonal_scores_zero(self):
        ga = GroundAlignment(ground=basis(0))
        report = ga.validate(mk_thought(basis(1)))
        assert report.components["geometric"] == pytest.approx(0.0)
        assert report.score == pytest.approx(0.0)
        assert report.validated is False

    def test_geometric_opposed_clipped_to_zero(self):
        ga = GroundAlignment(ground=basis(0))
        report = ga.validate(mk_thought(-basis(0)))
        assert report.components["geometric"] == pytest.approx(0.0)

    def test_no_ground_vector_flagged(self):
        ga = GroundAlignment(ground=None)
        report = ga.validate(mk_thought(basis(0)))
        assert report.components["geometric"] is None
        assert "no_ground_vector" in report.flags
        assert report.score == 0.0
        assert "no_grounding_data" in report.flags

    def test_reality_component_with_fake(self):
        ga = GroundAlignment(ground=basis(0), reality_testing=_FakeReality(0.8))
        report = ga.validate(mk_thought(basis(0)), context={"tools": ["read_file"]})
        assert report.components["reality"] == pytest.approx(0.8)
        # score = (0.5*1.0 + 0.25*0.8) / 0.75
        assert report.score == pytest.approx((0.5 + 0.2) / 0.75)

    def test_reality_mean_over_multiple_tools(self):
        class MultiFake:
            def get_tool_reliability(self, tool_name):
                return {"a": 1.0, "b": 0.5}[tool_name]

        ga = GroundAlignment(ground=basis(0), reality_testing=MultiFake())
        report = ga.validate(mk_thought(basis(0)), context={"tools": ["a", "b"]})
        assert report.components["reality"] == pytest.approx(0.75)

    def test_reality_collaborator_failure_skipped(self):
        class BrokenReality:
            def get_tool_reliability(self, tool_name):
                raise RuntimeError("collaborator down")

        ga = GroundAlignment(ground=basis(0), reality_testing=BrokenReality())
        report = ga.validate(mk_thought(basis(0)), context={"tools": ["x"]})
        assert report.components["reality"] is None
        assert "no_tool_evidence" in report.flags
        # geometric still carries the score
        assert report.components["geometric"] == pytest.approx(1.0)

    def test_social_component_with_fake(self):
        ga = GroundAlignment(ground=basis(0), social_model=_FakeSocial(0.9))
        report = ga.validate(mk_thought(basis(0)), context={"intent": "coordinate"})
        assert report.components["social"] == pytest.approx(0.9)

    def test_social_unknown_intent_skipped(self):
        ga = GroundAlignment(ground=basis(0), social_model=_FakeSocial(0.9, raise_on="bogus"))
        report = ga.validate(mk_thought(basis(0)), context={"intent": "bogus"})
        assert report.components["social"] is None
        assert "no_intent_evidence" in report.flags

    def test_tools_from_metadata(self):
        ga = GroundAlignment(ground=basis(0), reality_testing=_FakeReality(0.6))
        thought = mk_thought(basis(0))
        thought.metadata["tools"] = ["read_file"]
        report = ga.validate(thought)
        assert report.components["reality"] == pytest.approx(0.6)

    def test_intent_from_metadata(self):
        ga = GroundAlignment(ground=basis(0), social_model=_FakeSocial(0.7))
        thought = mk_thought(basis(0))
        thought.metadata["intent"] = "request"
        report = ga.validate(thought)
        assert report.components["social"] == pytest.approx(0.7)

    def test_score_renormalizes_missing_components(self):
        # No collaborators -> geometric alone carries the full weight.
        ga = GroundAlignment(ground=basis(0), reality_testing=_FakeReality(0.2))
        report = ga.validate(mk_thought(basis(0)))  # no tools in context
        assert report.components["reality"] is None
        assert report.score == pytest.approx(1.0)

    def test_validation_threshold_flips_verdict(self):
        ga = GroundAlignment(ground=basis(0), validation_threshold=0.9)
        thought = mk_thought(unit(basis(0) + basis(1)))  # cos ~0.707
        assert ga.validate(thought).validated is False
        ga_loose = GroundAlignment(ground=basis(0), validation_threshold=0.5)
        assert ga_loose.validate(thought).validated is True

    def test_custom_weights(self):
        ga = GroundAlignment(
            ground=basis(0),
            reality_testing=_FakeReality(0.2),
            weights={"geometric": 1.0, "reality": 0.0, "social": 0.0},
        )
        report = ga.validate(mk_thought(basis(0)), context={"tools": ["x"]})
        assert report.score == pytest.approx(1.0)

    def test_all_components_none(self):
        ga = GroundAlignment(ground=None)
        report = ga.validate(mk_thought(basis(0)))
        assert report.score == 0.0
        assert report.validated is False
        assert "no_grounding_data" in report.flags

    def test_real_reality_testing_layer_unknown_tool_prior(self):
        from autonomy_core.reality_testing import RealityTestingLayer

        rl = RealityTestingLayer()
        ga = GroundAlignment(ground=basis(0), reality_testing=rl)
        report = ga.validate(
            mk_thought(basis(0)), context={"tools": ["nonexistent_tool_xyz"]}
        )
        # Documented contract: unknown tool -> 0.5 prior
        assert report.components["reality"] == pytest.approx(0.5)

    def test_real_reality_testing_layer_failure_history_lowers_reliability(self):
        from autonomy_core.reality_testing import RealityTestingLayer

        rl = RealityTestingLayer()
        prior = rl.get_tool_reliability("read_file")
        for _ in range(30):
            rl.execute_and_measure("read_file", {}, False)
        degraded = rl.get_tool_reliability("read_file")
        assert degraded < prior

        ga = GroundAlignment(ground=basis(0), reality_testing=rl)
        report = ga.validate(mk_thought(basis(0)), context={"tools": ["read_file"]})
        assert report.components["reality"] == pytest.approx(degraded)

    def test_real_social_model_intent_reliability(self):
        from autonomy_core.social_model import SocialModel
        from eidos_shared.types import IntentType

        sm = SocialModel()
        ga = GroundAlignment(ground=basis(0), social_model=sm)
        str_report = ga.validate(mk_thought(basis(0)), context={"intent": "coordinate"})
        enum_report = ga.validate(
            mk_thought(basis(0)), context={"intent": IntentType.COORDINATE}
        )
        assert str_report.components["social"] == pytest.approx(
            enum_report.components["social"]
        )
        assert 0.0 <= str_report.components["social"] <= 1.0

    def test_real_social_model_bogus_intent_skipped(self):
        from autonomy_core.social_model import SocialModel

        sm = SocialModel()
        ga = GroundAlignment(ground=basis(0), social_model=sm)
        report = ga.validate(mk_thought(basis(0)), context={"intent": "bogus_intent"})
        assert report.components["social"] is None

    def test_full_three_source_validation(self):
        from autonomy_core.reality_testing import RealityTestingLayer
        from autonomy_core.social_model import SocialModel

        rl, sm = RealityTestingLayer(), SocialModel()
        ga = GroundAlignment(ground=basis(0), reality_testing=rl, social_model=sm)
        report = ga.validate(
            mk_thought(basis(0)),
            context={"tools": ["read_file"], "intent": "coordinate"},
        )
        assert all(v is not None for v in report.components.values())
        assert len(report.components) == 3
        assert 0.0 <= report.score <= 1.0

    def test_components_json_serializable(self):
        ga = GroundAlignment(ground=basis(0), reality_testing=_FakeReality(0.5))
        report = ga.validate(mk_thought(basis(0)))
        json.dumps(report.components)  # None values serialize


# ---------------------------------------------------------------------------
# 4.7.6 — ApperceptionGenerative: dream-cycle MICE exploration
# ---------------------------------------------------------------------------


class TestApperceptionGenerative:
    def test_explore_returns_n_candidates(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=1)
        candidates = gen.explore()
        assert len(candidates) == 4
        drives = [c.mice_drive for c in candidates]
        assert drives == list(ApperceptionGenerative.MICE_DRIVES)

    def test_candidate_count_clamped_to_one(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=0, seed=1)
        assert len(gen.explore()) == 1

    def test_drive_cycling_beyond_four(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=6, seed=1)
        drives = [c.mice_drive for c in gen.explore()]
        assert drives == [
            "exploration",
            "mass_consistent",
            "prers_focused",
            "ground_challenge",
            "exploration",
            "mass_consistent",
        ]

    def test_candidate_thought_vectors_valid(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=2)
        for candidate in gen.explore():
            thought = candidate.thought
            assert thought.direction.shape == (DIM,)
            assert np.isclose(np.linalg.norm(thought.direction), 1.0, atol=1e-6)
            assert 0.0 <= thought.magnitude <= 1.0
            assert 0.0 <= thought.persistence <= 1.0
            assert 0.0 <= thought.ground_alignment <= 1.0
            assert thought.birth_step >= 1
            assert thought.metadata["phase"] == "REM"
            assert thought.metadata["mice_drive"] == candidate.mice_drive

    def test_determinism_with_seed(self, apperception_layer):
        gen_a = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=42)
        gen_b = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=42)
        for ca, cb in zip(gen_a.explore(), gen_b.explore()):
            assert ca.thought.direction == pytest.approx(cb.thought.direction)
            assert ca.novelty == pytest.approx(cb.novelty)

    def test_different_seeds_differ(self, apperception_layer):
        gen_a = ApperceptionGenerative(apperception_layer, n_candidates=1, seed=1)
        gen_b = ApperceptionGenerative(apperception_layer, n_candidates=1, seed=2)
        dir_a = gen_a.explore()[0].thought.direction
        dir_b = gen_b.explore()[0].thought.direction
        assert not np.allclose(dir_a, dir_b)

    def test_exploration_orthogonal_to_ground(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=1, seed=5)
        candidate = gen.explore()[0]
        assert candidate.mice_drive == "exploration"
        cos = float(np.dot(candidate.thought.direction, basis(0)))
        assert abs(cos) < 1e-6

    def test_exploration_max_novelty(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=1, seed=5)
        assert gen.explore()[0].novelty == pytest.approx(1.0)

    def test_ground_challenge_anti_aligned(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=6)
        candidates = gen.explore()
        challenge = next(c for c in candidates if c.mice_drive == "ground_challenge")
        cos = float(np.dot(challenge.thought.direction, basis(0)))
        assert cos < 0.0
        assert challenge.thought.ground_alignment == pytest.approx(0.0)

    def test_mass_consistent_uses_current_thought(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=2, seed=7)
        current = mk_thought(basis(3))
        candidates = gen.explore(current=current)
        mass_consistent = next(c for c in candidates if c.mice_drive == "mass_consistent")
        cos = float(np.dot(mass_consistent.thought.direction, basis(3)))
        assert cos > 0.9

    def test_mass_consistent_uses_memory_direction(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=2, seed=7)
        candidates = gen.explore(memory={"direction": basis(5)})
        mass_consistent = next(c for c in candidates if c.mice_drive == "mass_consistent")
        cos = float(np.dot(mass_consistent.thought.direction, basis(5)))
        assert cos > 0.9

    def test_mass_consistent_uses_pending_thought(self, apperception_layer):
        apperception_layer.pending_thought = mk_thought(basis(6))
        gen = ApperceptionGenerative(apperception_layer, n_candidates=2, seed=8)
        candidates = gen.explore()
        mass_consistent = next(c for c in candidates if c.mice_drive == "mass_consistent")
        cos = float(np.dot(mass_consistent.thought.direction, basis(6)))
        assert cos > 0.9

    def test_prers_focused_uses_focus_dims(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=3, seed=9)
        candidates = gen.explore(soul_modulation={"prers_focus": [0, 1]})
        focused = next(c for c in candidates if c.mice_drive == "prers_focused")
        direction = focused.thought.direction
        # dim=32, 11 PRER dims: positions (0*32)//11=0 and (1*32)//11=2
        nonzero = set(np.nonzero(np.abs(direction) > 1e-9)[0].tolist())
        assert nonzero == {0, 2}
        assert "PRER-1" in focused.hypothesis
        assert "PRER-2" in focused.hypothesis

    def test_prers_focused_all_dims_without_focus(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=3, seed=9)
        candidates = gen.explore()
        focused = next(c for c in candidates if c.mice_drive == "prers_focused")
        direction = focused.thought.direction
        positions = {(i * DIM) // 11 for i in range(11)}
        nonzero = set(np.nonzero(np.abs(direction) > 1e-9)[0].tolist())
        assert nonzero == positions
        assert "all dimensions" in focused.hypothesis

    def test_prers_focused_ignores_invalid_indices(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=3, seed=9)
        candidates = gen.explore(soul_modulation={"prers_focus": [99, -3, "x"]})
        focused = next(c for c in candidates if c.mice_drive == "prers_focused")
        # All indices invalid -> fallback to first basis direction
        assert focused.thought.direction == pytest.approx(basis(0), abs=1e-6)

    def test_custom_prers_dims_used_in_hypothesis(self, apperception_layer):
        gen = ApperceptionGenerative(
            apperception_layer, n_candidates=3, seed=9, prers_dims=["XA", "XB", "XC"]
        )
        candidates = gen.explore(soul_modulation={"prers_focus": [2]})
        focused = next(c for c in candidates if c.mice_drive == "prers_focused")
        assert "XC" in focused.hypothesis

    def test_hypotheses_are_mice_probes(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=10)
        for candidate in gen.explore():
            assert candidate.hypothesis.startswith("MICE probe:")

    def test_layer_wires_generative_with_seed(self):
        layer = ApperceptionLayer(dim=DIM, generative_seed=123)
        assert isinstance(layer.generative, ApperceptionGenerative)
        assert layer.generative.seed == 123

    def test_candidates_evaluable_by_self_awareness(self, apperception_layer):
        gen = ApperceptionGenerative(apperception_layer, n_candidates=4, seed=11)
        checker = SelfAwarenessCheck()
        for candidate in gen.explore():
            report = checker.update(candidate.thought)
            assert report.n_observed >= 1
            assert 0.0 <= report.coherence_score <= 1.0

    def test_generative_uses_last_synthesized_thought(self, apperception_layer):
        apperception_layer.synthesize([{"embedding": basis(7)}])
        gen = ApperceptionGenerative(apperception_layer, n_candidates=2, seed=12)
        candidates = gen.explore()
        mass_consistent = next(c for c in candidates if c.mice_drive == "mass_consistent")
        cos = float(np.dot(mass_consistent.thought.direction, basis(7)))
        assert cos > 0.9


# ---------------------------------------------------------------------------
# G1 §4 — StateVector contract: get_apperception_vector RPC payload
# ---------------------------------------------------------------------------


class TestApperceptionVectorContract:
    def test_vector_none_before_any_synthesis(self, apperception_layer):
        assert apperception_layer.get_apperception_vector() is None

    def test_vector_payload_schema(self, apperception_layer):
        apperception_layer.synthesize([{"embedding": basis(0)}])
        payload = apperception_layer.get_apperception_vector()
        assert set(payload.keys()) == {
            "direction",
            "magnitude",
            "persistence",
            "ground_alignment",
            "birth_step",
            "metadata",
        }
        assert len(payload["direction"]) == DIM
        assert all(isinstance(x, float) for x in payload["direction"])
        assert isinstance(payload["magnitude"], float)
        assert isinstance(payload["birth_step"], int)
        json.dumps(payload)  # JSON-safe end to end

    def test_vector_matches_last_thought(self, apperception_layer):
        result = apperception_layer.synthesize(
            [{"embedding": basis(0)}], memory={"direction": basis(1)}
        )
        payload = apperception_layer.get_apperception_vector()
        assert payload["direction"] == pytest.approx(result.thought_vector.direction.tolist())
        assert payload["magnitude"] == pytest.approx(result.thought_vector.magnitude)
        assert payload["birth_step"] == result.thought_vector.birth_step

    def test_vector_from_crystallization_path(self):
        config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=300)
        layer = ApperceptionLayer(dim=DIM, ground=basis(0), config=config)
        layer.receive_perception(np.zeros(DIM, dtype=np.float32), {})
        layer.begin_synthesis()
        thought = None
        for _ in range(300):
            thought = layer.synthesis_step()
            if thought is not None:
                break
        assert thought is not None
        payload = layer.get_apperception_vector()
        assert payload is not None
        assert len(payload["direction"]) == DIM
        assert payload["birth_step"] == thought.birth_step

    def test_vector_cleared_on_reset(self, apperception_layer):
        apperception_layer.synthesize([{"embedding": basis(0)}])
        apperception_layer.reset()
        assert apperception_layer.get_apperception_vector() is None
        assert apperception_layer.self_awareness.observations == 0
        assert apperception_layer._synthesis_step == 0

    def test_json_safe_converts_numpy(self, apperception_layer):
        converted = apperception_layer._json_safe(
            {
                "scalar_f": np.float32(1.5),
                "scalar_i": np.int64(3),
                "array": np.array([1, 2, 3]),
                "nested": {"list": [np.float64(0.25)]},
                "plain": "text",
            }
        )
        assert converted == {
            "scalar_f": 1.5,
            "scalar_i": 3,
            "array": [1.0, 2.0, 3.0],
            "nested": {"list": [0.25]},
            "plain": "text",
        }

    def test_status_includes_phase47_keys(self, apperception_layer):
        status = apperception_layer.get_status()
        assert status["synthesis_step"] == 0
        assert status["last_vector"] is False
        assert status["self_awareness_observations"] == 0
        apperception_layer.synthesize([{"embedding": basis(0)}])
        status = apperception_layer.get_status()
        assert status["synthesis_step"] == 1
        assert status["last_vector"] is True
        assert status["self_awareness_observations"] == 1

    def test_metadata_prers_profile_roundtrip(self, apperception_layer):
        profile = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 0.05]
        apperception_layer.synthesize(
            None, memory={"direction": basis(0), "prers_profile": profile}
        )
        payload = apperception_layer.get_apperception_vector()
        assert payload["metadata"]["prers_profile"] == pytest.approx(profile)


class TestApperceptionVectorMcpSurface:
    @pytest.mark.asyncio
    async def test_mcp_tool_returns_payload(self):
        from apperception.mcp_server import get_apperception_vector as vector_tool

        payload = {
            "direction": [0.0] * DIM,
            "magnitude": 0.7,
            "persistence": 0.5,
            "ground_alignment": 1.0,
            "birth_step": 3,
            "metadata": {},
        }
        with patch("apperception.mcp_server._layer") as mock_layer:
            mock_layer.get_apperception_vector.return_value = payload
            response = await vector_tool()
        assert response["status"] == "ok"
        assert response["magnitude"] == 0.7
        assert response["direction"] == [0.0] * DIM

    @pytest.mark.asyncio
    async def test_mcp_tool_unavailable_without_vector(self):
        from apperception.mcp_server import get_apperception_vector as vector_tool

        with patch("apperception.mcp_server._layer") as mock_layer:
            mock_layer.get_apperception_vector.return_value = None
            response = await vector_tool()
        assert response == {"status": "unavailable", "service": "apperception"}

    @pytest.mark.asyncio
    async def test_route_returns_404_without_vector(self):
        from apperception.mcp_server import apperception_vector_route

        with patch("apperception.mcp_server._layer") as mock_layer:
            mock_layer.get_apperception_vector.return_value = None
            response = await apperception_vector_route(None)
        assert response.status_code == 404
        body = json.loads(response.body)
        assert body == {"status": "unavailable"}

    @pytest.mark.asyncio
    async def test_route_returns_payload_with_vector(self):
        from apperception.mcp_server import apperception_vector_route

        payload = {
            "direction": [1.0] + [0.0] * (DIM - 1),
            "magnitude": 0.9,
            "persistence": 0.6,
            "ground_alignment": 1.0,
            "birth_step": 9,
            "metadata": {"synthesis": "kantian"},
        }
        with patch("apperception.mcp_server._layer") as mock_layer:
            mock_layer.get_apperception_vector.return_value = payload
            response = await apperception_vector_route(None)
        assert response.status_code == 200
        assert json.loads(response.body)["birth_step"] == 9

    def test_route_registered_in_create_app(self):
        from apperception.mcp_server import create_app

        app = create_app()
        paths = [getattr(route, "path", None) for route in app.router.routes]
        assert "/api/state/apperception_vector" in paths

    def test_event_type_registered(self):
        from apperception.mcp_server import EVENT_TYPES

        assert "get_apperception_vector" in EVENT_TYPES


# ---------------------------------------------------------------------------
# Integration — synthesis + self-awareness + ground alignment end-to-end
# ---------------------------------------------------------------------------


class TestSynthesizeIntegration:
    def test_aligned_synthesis_validated(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert result.synthesized_mass["validated"] is True
        assert result.synthesized_mass["self_awareness"]["coherent"] is True
        assert result.synthesized_mass["ground_validation"]["validated"] is True
        assert len(apperception_layer.crystallization_events) == 1

    def test_orthogonal_synthesis_not_validated(self, apperception_layer):
        # Thought orthogonal to ground: geometric 0 -> not validated;
        # ground_alignment 0 < floor -> self-awareness flags ground drift.
        result = apperception_layer.synthesize([{"embedding": basis(1)}])
        assert result.synthesized_mass["validated"] is False
        assert len(apperception_layer.crystallization_events) == 0
        flags = result.synthesized_mass["self_awareness"]["flags"]
        assert "ground_drift" in flags

    def test_repeated_syntheses_accumulate_self_awareness(self, apperception_layer):
        for _ in range(3):
            result = apperception_layer.synthesize([{"embedding": basis(0)}])
        assert apperception_layer.self_awareness.observations == 3
        assert result.synthesized_mass["validated"] is True
        assert len(apperception_layer.crystallization_events) == 3

    def test_rumination_detector_updated_by_synthesize(self, apperception_layer):
        apperception_layer.synthesize(
            [{"embedding": basis(0), "valence": 0.2, "arousal": 0.4}]
        )
        assert len(apperception_layer.rumination_detector.thought_history) == 1

    def test_synthesize_with_real_collaborators(self):
        from autonomy_core.reality_testing import RealityTestingLayer
        from autonomy_core.social_model import SocialModel

        layer = make_layer(
            reality_testing=RealityTestingLayer(), social_model=SocialModel()
        )
        result = layer.synthesize(
            [
                {
                    "embedding": basis(0),
                    "tool": "read_file",
                    "intent": "coordinate",
                }
            ]
        )
        components = result.synthesized_mass["ground_validation"]["components"]
        assert all(value is not None for value in components.values())
        assert 0.0 <= result.ground_alignment_score <= 1.0

    def test_synthesize_ground_validation_components_serializable(self, apperception_layer):
        result = apperception_layer.synthesize([{"embedding": basis(0)}])
        json.dumps(result.synthesized_mass["ground_validation"])

    def test_legacy_apperceive_pipeline_unaffected(self):
        config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=50)
        layer = ApperceptionLayer(dim=DIM, ground=basis(0), config=config)
        result = layer.apperceive(
            {"stress": {"level": 0.3}}, basis(0), {"valence": 0.1}
        )
        assert isinstance(result, ApperceptionResult)
        assert result.mode in (ApperceptionMode.IDLE, ApperceptionMode.CRYSTALLIZING)
        assert 0.0 <= result.coherence <= 1.0
        # Legacy path leaves the 4.7 fields at their defaults.
        assert result.thought_vector is None
        assert result.self_awareness_score == 0.0

    def test_result_dataclass_backward_compatible(self):
        result = ApperceptionResult(
            ApperceptionMode.IDLE, 0.5, {"x": 1}, 0.5
        )
        assert result.thought_vector is None
        assert result.self_awareness_score == 0.0
        assert result.ground_alignment_score == 0.0

    def test_exports_available(self):
        import apperception

        for name in (
            "SelfAwarenessCheck",
            "GroundAlignment",
            "ApperceptionGenerative",
            "SelfAwarenessReport",
            "GroundAlignmentReport",
            "GenerativeCandidate",
        ):
            assert hasattr(apperception, name), name
            assert name in apperception.__all__

    def test_reset_preserves_generative_rng_stream(self):
        layer = make_layer(generative_seed=77)
        gen = layer.generative
        first = [c.thought.direction for c in gen.explore()]
        layer.reset()
        # Generator survives reset and its RNG stream continues (no reseed):
        # dream-cycle exploration stays reproducible for a given seed.
        assert layer.generative is gen
        second = [c.thought.direction for c in gen.explore()]
        assert not np.allclose(first[0], second[0])
        # A fresh layer with the same seed reproduces the first batch.
        fresh = make_layer(generative_seed=77)
        third = [c.thought.direction for c in fresh.generative.explore()]
        assert first[0] == pytest.approx(third[0])
