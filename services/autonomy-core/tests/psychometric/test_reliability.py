"""5.6.2 — CTTReliabilityAnalyzer: alpha, omega, split-half, item-total."""

from __future__ import annotations

import numpy as np
import pytest

from autonomy_core.psychometric import CTTReliabilityAnalyzer


@pytest.fixture
def ctt() -> CTTReliabilityAnalyzer:
    return CTTReliabilityAnalyzer()


def _correlated_matrix(rng: np.random.Generator, n=20, k=8) -> np.ndarray:
    """Items sharing a latent factor → high internal consistency."""
    latent = rng.normal(0, 1, n)
    return np.clip(0.5 + 0.3 * latent[:, None] + rng.normal(0, 0.05, (n, k)), 0, 1)


def _independent_matrix(rng: np.random.Generator, n=30, k=8) -> np.ndarray:
    return rng.uniform(0, 1, (n, k))


class TestCronbachAlpha:
    def test_high_for_correlated_items(self, ctt):
        rng = np.random.default_rng(1)
        alpha = ctt.cronbach_alpha(_correlated_matrix(rng))
        assert alpha > 0.85

    def test_low_for_independent_items(self, ctt):
        rng = np.random.default_rng(2)
        alpha = ctt.cronbach_alpha(_independent_matrix(rng))
        assert alpha < 0.5

    def test_matches_textbook_formula(self, ctt):
        rng = np.random.default_rng(3)
        scores = _correlated_matrix(rng, n=15, k=6)
        # Independent recomputation of the alpha formula
        var_total = np.var(scores.sum(axis=1), ddof=1)
        sum_item_vars = np.sum(np.var(scores, axis=0, ddof=1))
        expected = (6 / 5) * (1 - sum_item_vars / var_total)
        assert ctt.cronbach_alpha(scores) == pytest.approx(float(np.clip(expected, 0, 1)))

    def test_constant_items_constant_total_returns_one(self, ctt):
        scores = np.full((10, 4), 0.5)
        assert ctt.cronbach_alpha(scores) == 1.0

    def test_empty_raises(self, ctt):
        with pytest.raises(ValueError, match="Empty"):
            ctt.cronbach_alpha(np.zeros((0, 0)))

    def test_one_participant_raises(self, ctt):
        with pytest.raises(ValueError, match="at least 2 participants"):
            ctt.cronbach_alpha(np.array([[0.5, 0.6]]))

    def test_one_item_raises(self, ctt):
        with pytest.raises(ValueError, match="at least 2 items"):
            ctt.cronbach_alpha(np.array([[0.5], [0.6], [0.7]]))

    def test_nan_filled_with_half(self, ctt):
        rng = np.random.default_rng(4)
        clean = _correlated_matrix(rng, n=12, k=6)
        ragged = clean.copy()
        ragged[3, 2] = np.nan
        # NaN → 0.5 substitution keeps the estimate finite and in range
        alpha = ctt.cronbach_alpha(ragged)
        assert 0.0 <= alpha <= 1.0

    def test_bounded_zero_one(self, ctt):
        rng = np.random.default_rng(5)
        for scores in (_correlated_matrix(rng), _independent_matrix(rng)):
            assert 0.0 <= ctt.cronbach_alpha(scores) <= 1.0


class TestMcdonaldOmega:
    def test_high_for_correlated_items(self, ctt):
        rng = np.random.default_rng(6)
        assert ctt.mcdonald_omega(_correlated_matrix(rng)) > 0.85

    def test_low_for_independent_items(self, ctt):
        rng = np.random.default_rng(7)
        assert ctt.mcdonald_omega(_independent_matrix(rng)) < 0.6

    def test_needs_three_participants(self, ctt):
        with pytest.raises(ValueError, match="at least 3"):
            ctt.mcdonald_omega(np.array([[0.5, 0.6], [0.4, 0.7]]))

    def test_empty_raises(self, ctt):
        with pytest.raises(ValueError, match="Empty"):
            ctt.mcdonald_omega(np.zeros((0, 0)))

    def test_bounded_zero_one(self, ctt):
        rng = np.random.default_rng(8)
        omega = ctt.mcdonald_omega(_correlated_matrix(rng))
        assert 0.0 <= omega <= 1.0


class TestSplitHalf:
    def test_high_for_correlated_items(self, ctt):
        rng = np.random.default_rng(9)
        assert ctt.split_half_reliability(_correlated_matrix(rng, n=20, k=8)) > 0.8

    def test_needs_four_items(self, ctt):
        with pytest.raises(ValueError, match="at least 4"):
            ctt.split_half_reliability(np.random.default_rng(0).random((10, 3)))

    def test_empty_raises(self, ctt):
        with pytest.raises(ValueError, match="Empty"):
            ctt.split_half_reliability(np.zeros((0, 0)))

    def test_bounded_zero_one(self, ctt):
        rng = np.random.default_rng(10)
        assert 0.0 <= ctt.split_half_reliability(_independent_matrix(rng)) <= 1.0


class TestItemTotalCorrelations:
    def test_default_names_prer_sequence(self, ctt):
        rng = np.random.default_rng(11)
        corr = ctt.item_total_correlations(_correlated_matrix(rng, n=10, k=5))
        assert list(corr) == ["PRER-1", "PRER-2", "PRER-3", "PRER-4", "PRER-5"]

    def test_custom_names(self, ctt):
        rng = np.random.default_rng(12)
        corr = ctt.item_total_correlations(_correlated_matrix(rng, n=10, k=3), ["a", "b", "c"])
        assert list(corr) == ["a", "b", "c"]

    def test_correlated_items_have_positive_item_total(self, ctt):
        rng = np.random.default_rng(13)
        corr = ctt.item_total_correlations(_correlated_matrix(rng, n=25, k=8))
        assert all(v > 0.3 for v in corr.values())

    def test_needs_two_items(self, ctt):
        with pytest.raises(ValueError, match="at least 2"):
            ctt.item_total_correlations(np.array([[0.5], [0.6]]))

    def test_empty_raises(self, ctt):
        with pytest.raises(ValueError, match="Empty"):
            ctt.item_total_correlations(np.zeros((0, 0)))


class TestAnalyzeReliability:
    def test_full_result(self, ctt, make_records):
        records = make_records(n_participants=15, n_items=11)
        result = ctt.analyze_reliability(records)
        assert result.n_participants == 15
        assert result.n_items == 11
        assert result.cronbach_alpha > 0.7
        assert result.mcdonald_omega > 0.7
        assert len(result.item_total_correlations) == 11
        assert result.test_retest is None

    def test_empty_records_raises(self, ctt):
        with pytest.raises(ValueError, match="No records"):
            ctt.analyze_reliability([])

    def test_ragged_records_do_not_crash(self, ctt, make_records):
        records = make_records(n_participants=6, n_items=11)
        for rec in records[:2]:
            rec.responses = rec.responses[:5]  # missing dimensions
        result = ctt.analyze_reliability(records)
        assert result.n_items == 11
        assert result.n_participants == 6

    def test_item_names_are_canonical_dimensions(self, ctt, make_records):
        records = make_records(n_participants=5, n_items=11)
        result = ctt.analyze_reliability(records)
        assert list(result.item_total_correlations) == [
            f"PRER-{i}" for i in range(1, 12)
        ]
