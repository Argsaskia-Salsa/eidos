"""5.6.5 — DIFAnalyzer: Mantel-Haenszel + logistic regression DIF.

T10.2: the validator only schedules these when every group ≥ 10; the
analyzers themselves accept any group sizes (tested here with mock groups).
"""

from __future__ import annotations

import numpy as np
import pytest

from autonomy_core.psychometric import DIFAnalyzer


@pytest.fixture
def analyzer() -> DIFAnalyzer:
    return DIFAnalyzer()


def _groups(seed=0, n=20, k=6, shift_item: int | None = None, shift=0.0):
    rng = np.random.default_rng(seed)
    g1 = rng.uniform(0.2, 0.8, (n, k))
    g2 = g1.copy()
    if shift_item is not None:
        g2[:, shift_item] = np.clip(g2[:, shift_item] + shift, 0, 1)
    return g1, g2


class TestMantelHaenszel:
    def test_identical_groups_no_dif(self, analyzer):
        g1, g2 = _groups(seed=1)
        results = analyzer.mantel_haenszel(g1, g2)
        assert len(results) == 6
        assert all(not r.is_significant for r in results.values())
        assert all(r.dif_type == "none" for r in results.values())

    def test_uniform_dif_detected_on_shifted_item(self, analyzer):
        g1, g2 = _groups(seed=2, n=30, shift_item=0, shift=0.35)
        results = analyzer.mantel_haenszel(g1, g2)
        assert results["PRER-1"].p_value < results["PRER-6"].p_value
        assert results["PRER-1"].effect_size > results["PRER-6"].effect_size

    def test_item_count_mismatch_raises(self, analyzer):
        with pytest.raises(ValueError, match="same number of items"):
            analyzer.mantel_haenszel(np.zeros((5, 3)), np.zeros((5, 4)))

    def test_low_variability_returns_none_type(self, analyzer):
        # All totals identical → fewer than 3 bins → "none"
        g1 = np.full((10, 4), 0.5)
        g2 = np.full((10, 4), 0.5)
        results = analyzer.mantel_haenszel(g1, g2)
        assert all(r.dif_type == "none" for r in results.values())
        assert all(r.p_value == 1.0 for r in results.values())

    def test_result_fields_and_bounds(self, analyzer):
        g1, g2 = _groups(seed=3)
        for r in analyzer.mantel_haenszel(g1, g2).values():
            assert 0.0 <= r.p_value <= 1.0
            assert r.effect_size >= 0.0
            assert r.dif_type in ("uniform", "none")


class TestLogisticRegressionDif:
    def test_identical_groups_no_dif(self, analyzer):
        g1, g2 = _groups(seed=4, n=15)
        results = analyzer.logistic_regression_dif(g1, g2)
        assert len(results) == 6
        assert all(not r.is_significant for r in results.values())

    def test_shifted_item_more_significant(self, analyzer):
        g1, g2 = _groups(seed=5, n=25, shift_item=2, shift=0.3)
        results = analyzer.logistic_regression_dif(g1, g2)
        # The shifted item must not be *less* significant than an untouched one
        assert results["PRER-3"].p_value <= results["PRER-5"].p_value + 1e-9

    def test_item_count_mismatch_raises(self, analyzer):
        with pytest.raises(ValueError, match="same number of items"):
            analyzer.logistic_regression_dif(np.zeros((5, 2)), np.zeros((5, 3)))

    def test_result_fields(self, analyzer):
        g1, g2 = _groups(seed=6, n=12)
        for r in analyzer.logistic_regression_dif(g1, g2).values():
            assert r.dif_type in ("uniform", "non-uniform", "none")
            assert 0.0 <= r.p_value <= 1.0
            assert r.effect_size >= 0.0
