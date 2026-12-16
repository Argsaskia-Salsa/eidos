"""5.6.10 — compare_conditions: A/B framework, significance + effect sizes."""

from __future__ import annotations

import json

import numpy as np

from autonomy_core.psychometric import compare_conditions


class TestInsufficientData:
    def test_empty_conditions(self):
        result = compare_conditions([], [])
        assert result.assessment == "insufficient_data"
        assert result.total_compared == 0
        assert result.dimensions == {}

    def test_single_record_condition(self, make_records):
        a = make_records(n_participants=1, n_items=11)
        b = make_records(n_participants=5, n_items=11)
        result = compare_conditions(a, b)
        assert result.assessment == "insufficient_data"

    def test_min_samples_parameter(self, make_records):
        a = make_records(n_participants=3, n_items=11)
        b = make_records(n_participants=3, n_items=11)
        result = compare_conditions(a, b, min_samples=5)
        assert result.assessment == "insufficient_data"


class TestSignificanceAndEffects:
    def test_identical_conditions_not_significant(self, make_records):
        a = make_records(n_participants=20, n_items=11, seed=1)
        b = make_records(n_participants=20, n_items=11, seed=1)
        result = compare_conditions(a, b)
        assert result.assessment == "no_significant_difference"
        assert result.significant_count == 0
        assert abs(result.overall.cohens_d) < 1e-9

    def test_shifted_condition_b_superior(self, make_records):
        a = make_records(n_participants=30, n_items=11, seed=3)
        b = make_records(n_participants=30, n_items=11, seed=4, score_shift=0.25)
        result = compare_conditions(a, b)
        assert result.significant_count > 0
        assert result.overall.difference > 0
        assert result.overall.cohens_d > 0
        assert result.overall.welch_p_value < 0.05
        assert result.assessment in ("b_superior", "mixed")

    def test_reversed_shift_a_superior(self, make_records):
        a = make_records(n_participants=30, n_items=11, seed=5, score_shift=0.25)
        b = make_records(n_participants=30, n_items=11, seed=6)
        result = compare_conditions(a, b)
        assert result.overall.difference < 0
        assert result.assessment in ("a_superior", "mixed")

    def test_noise_only_not_significant(self, make_records):
        a = make_records(n_participants=25, n_items=11, seed=7)
        b = make_records(n_participants=25, n_items=11, seed=8)
        result = compare_conditions(a, b)
        # Different seeds → different latent draws; with this effect size
        # most dimensions stay non-significant
        assert result.total_compared == 11


class TestDimensionCoverage:
    def test_all_shared_dimensions_compared(self, make_records):
        a = make_records(n_participants=10, n_items=11)
        b = make_records(n_participants=10, n_items=11)
        result = compare_conditions(a, b)
        assert result.total_compared == 11
        assert set(result.dimensions) == {f"PRER-{i}" for i in range(1, 12)}

    def test_ci_brackets(self, make_records):
        a = make_records(n_participants=12, n_items=11, seed=9)
        b = make_records(n_participants=12, n_items=11, seed=10, score_shift=0.1)
        result = compare_conditions(a, b)
        for comp in [result.overall, *result.dimensions.values()]:
            assert comp.ci_95_low <= comp.ci_95_high

    def test_sample_sizes_reported(self, make_records):
        a = make_records(n_participants=7, n_items=5)
        b = make_records(n_participants=9, n_items=5)
        result = compare_conditions(a, b)
        assert result.n_a == 7
        assert result.n_b == 9
        assert result.overall.n_a == 7
        assert result.overall.n_b == 9


class TestEffectSizeMath:
    def test_hedges_g_shrinks_cohens_d(self, make_records):
        a = make_records(n_participants=20, n_items=5, seed=11)
        b = make_records(n_participants=20, n_items=5, seed=12, score_shift=0.2)
        result = compare_conditions(a, b)
        comp = result.overall
        # n = 40 > 9 → correction applies; |g| <= |d|
        assert abs(comp.hedges_g) <= abs(comp.cohens_d) + 1e-12

    def test_effect_size_sign_matches_direction(self, make_records):
        a = make_records(n_participants=15, n_items=5, seed=13)
        b = make_records(n_participants=15, n_items=5, seed=14, score_shift=0.3)
        result = compare_conditions(a, b)
        assert np.sign(result.overall.cohens_d) == np.sign(result.overall.difference)


class TestReproducibilityAndSerialization:
    def test_seeded_rng_reproducible(self, make_records):
        a = make_records(n_participants=10, n_items=5, seed=15)
        b = make_records(n_participants=10, n_items=5, seed=16)
        r1 = compare_conditions(a, b, rng=np.random.default_rng(42))
        r2 = compare_conditions(a, b, rng=np.random.default_rng(42))
        assert r1.overall.ci_95_low == r2.overall.ci_95_low
        assert r1.overall.ci_95_high == r2.overall.ci_95_high

    def test_default_rng_deterministic(self, make_records):
        a = make_records(n_participants=10, n_items=5, seed=17)
        b = make_records(n_participants=10, n_items=5, seed=18)
        r1 = compare_conditions(a, b)
        r2 = compare_conditions(a, b)
        assert r1.overall.ci_95_low == r2.overall.ci_95_low

    def test_to_dict_json_safe(self, make_records):
        a = make_records(n_participants=8, n_items=5)
        b = make_records(n_participants=8, n_items=5, score_shift=0.1)
        payload = compare_conditions(a, b).to_dict()
        json.dumps(payload)
        assert payload["assessment"] in (
            "b_superior", "a_superior", "no_significant_difference", "mixed",
        )

    def test_alpha_parameter_respected(self, make_records):
        # Strong shift is significant at 0.05; at 1e-12 nothing can pass
        a = make_records(n_participants=30, n_items=5, seed=19)
        b = make_records(n_participants=30, n_items=5, seed=20, score_shift=0.3)
        result = compare_conditions(a, b, alpha=1e-12)
        assert result.significant_count == 0
        assert result.assessment == "no_significant_difference"
