"""5.6.7 — StandardSettingAnalyzer: Angoff, bookmark, percentiles, Ebel."""

from __future__ import annotations

import numpy as np
import pytest

from autonomy_core.psychometric import StandardSettingAnalyzer


@pytest.fixture
def analyzer() -> StandardSettingAnalyzer:
    return StandardSettingAnalyzer()


class TestAngoff:
    def test_average_of_judgments(self, analyzer):
        judgments = {"PRER-1": 0.5, "PRER-2": 0.6, "PRER-3": 0.7}
        assert analyzer.angoff_method(judgments) == pytest.approx(0.6)

    def test_clipped_to_unit_interval(self, analyzer):
        assert analyzer.angoff_method({"PRER-1": 1.5, "PRER-2": -0.5}) == pytest.approx(0.5)

    def test_empty_raises(self, analyzer):
        with pytest.raises(ValueError, match="No expert judgments"):
            analyzer.angoff_method({})


class TestBookmark:
    def test_difficulty_mapped_to_probability(self, analyzer):
        items = ["PRER-1", "PRER-2", "PRER-3"]
        params = {
            "PRER-1": {"difficulty": -1.0},
            "PRER-2": {"difficulty": 0.0},
            "PRER-3": {"difficulty": 1.0},
        }
        # Bookmark at difficulty 0.0 → p = sigmoid(0) = 0.5
        assert analyzer.bookmark_method(items, 1, params) == pytest.approx(0.5)

    def test_fallback_proportional_position(self, analyzer):
        items = ["PRER-1", "PRER-2"]
        # No parameters given → (index + 0.5) / n
        assert analyzer.bookmark_method(items, 0, {}) == pytest.approx(0.25)
        assert analyzer.bookmark_method(items, 1, {}) == pytest.approx(0.75)

    def test_index_out_of_range_raises(self, analyzer):
        with pytest.raises(ValueError, match="out of range"):
            analyzer.bookmark_method(["PRER-1"], 5, {})
        with pytest.raises(ValueError, match="out of range"):
            analyzer.bookmark_method(["PRER-1"], -1, {})

    def test_empty_items_raises(self, analyzer):
        with pytest.raises(ValueError, match="No items"):
            analyzer.bookmark_method([], 0, {})


class TestPerformanceLevels:
    def test_three_levels_percentile_cuts(self, analyzer):
        rng = np.random.default_rng(0)
        scores = rng.uniform(0, 1, (50, 8))
        levels = analyzer.define_performance_levels(scores, n_levels=3)
        # Internal cut points only: 2 cuts for 3 requested levels
        # (source behavior: percentiles = linspace(0, 100, n+1)[1:-1])
        assert len(levels) == 2
        assert all(0.0 <= v <= 1.0 for v in levels.values())

    def test_levels_monotonic(self, analyzer):
        rng = np.random.default_rng(1)
        scores = rng.uniform(0, 1, (40, 6))
        levels = analyzer.define_performance_levels(scores, n_levels=4)
        values = list(levels.values())
        assert values == sorted(values)

    def test_empty_raises(self, analyzer):
        with pytest.raises(ValueError, match="Empty"):
            analyzer.define_performance_levels(np.zeros((0, 0)))


class TestEbel:
    def test_weighted_cut_score(self, analyzer):
        rng = np.random.default_rng(2)
        scores = rng.uniform(0, 1, (20, 4))
        classifications = {
            "PRER-1": "essential",
            "PRER-2": "essential",
            "PRER-3": "nice_to_know",
            "PRER-4": "difficult",
        }
        result = analyzer.ebel_method(scores, classifications)
        assert 0.0 <= result["cut_score"] <= 1.0
        assert set(result["classification_agreement"]) == {"essential", "nice_to_know", "difficult"}

    def test_no_classifications_defaults_half(self, analyzer):
        scores = np.random.default_rng(3).uniform(0, 1, (10, 3))
        result = analyzer.ebel_method(scores, {})
        assert result["cut_score"] == pytest.approx(0.5)
        assert result["classification_agreement"] == {}

    def test_essential_weighting_pulls_toward_essential_items(self, analyzer):
        # Essential items score high, nice_to_know low → cut above plain mean
        scores = np.array(
            [
                [0.9, 0.9, 0.1, 0.1],
                [0.9, 0.9, 0.1, 0.1],
            ]
        )
        classifications = {"PRER-1": "essential", "PRER-2": "essential",
                           "PRER-3": "nice_to_know", "PRER-4": "nice_to_know"}
        result = analyzer.ebel_method(scores, classifications)
        plain_mean = float(np.mean(scores))
        assert result["cut_score"] > plain_mean
