"""5.6.6 — FairnessAnalyzer: impact ratio (4/5 rule), multi-group fairness."""

from __future__ import annotations

import numpy as np
import pytest

from autonomy_core.psychometric import FairnessAnalyzer


@pytest.fixture
def analyzer() -> FairnessAnalyzer:
    return FairnessAnalyzer()


class TestImpactRatio:
    def test_identical_groups_ratio_one(self, analyzer):
        rng = np.random.default_rng(0)
        g = rng.uniform(0, 1, (15, 5))
        result = analyzer.impact_ratio(g, g.copy(), cutoff=0.5)
        assert result.impact_ratio == pytest.approx(1.0)
        assert not result.adverse_impact

    def test_adverse_impact_below_four_fifths(self, analyzer):
        rng = np.random.default_rng(1)
        ref = rng.uniform(0.6, 1.0, (20, 5))  # reference passes often
        focal = rng.uniform(0.0, 0.4, (20, 5))  # focal almost never passes
        result = analyzer.impact_ratio(ref, focal, cutoff=0.5)
        assert result.impact_ratio < 0.8
        assert result.adverse_impact

    def test_four_fifths_boundary_not_adverse(self, analyzer):
        # Construct exact pass rates: ref 10/10 pass, focal 8/10 pass → 0.8
        ref = np.ones((10, 1)) * 0.9
        focal = np.vstack([np.ones((8, 1)) * 0.9, np.zeros((2, 1)) * 0.1])
        result = analyzer.impact_ratio(ref, focal, cutoff=0.5)
        assert result.impact_ratio == pytest.approx(0.8)
        assert not result.adverse_impact  # strict < comparison

    def test_custom_impact_ratio_min(self, analyzer):
        rng = np.random.default_rng(2)
        ref = rng.uniform(0.6, 1.0, (20, 5))
        focal = rng.uniform(0.3, 0.7, (20, 5))
        result = analyzer.impact_ratio(ref, focal, cutoff=0.5, impact_ratio_min=0.95)
        assert result.adverse_impact  # stricter threshold flips the flag

    def test_pass_rate_keys(self, analyzer):
        rng = np.random.default_rng(3)
        result = analyzer.impact_ratio(rng.uniform(0, 1, (10, 3)), rng.uniform(0, 1, (10, 3)))
        assert "PRER-1_group1" in result.pass_rate_by_group
        assert "PRER-3_group2" in result.pass_rate_by_group
        assert len(result.pass_rate_by_group) == 6

    def test_dif_results_one_per_item(self, analyzer):
        rng = np.random.default_rng(4)
        result = analyzer.impact_ratio(rng.uniform(0, 1, (12, 4)), rng.uniform(0, 1, (12, 4)))
        assert len(result.dif_results) == 4
        assert all(r.item.startswith("PRER-") for r in result.dif_results)

    def test_item_count_mismatch_raises(self, analyzer):
        with pytest.raises(ValueError, match="same number of items"):
            analyzer.impact_ratio(np.zeros((5, 2)), np.zeros((5, 3)))

    def test_cohen_h_effect_size_bounded(self, analyzer):
        rng = np.random.default_rng(5)
        result = analyzer.impact_ratio(rng.uniform(0, 1, (10, 5)), rng.uniform(0, 1, (10, 5)))
        assert all(0.0 <= r.effect_size <= np.pi for r in result.dif_results)


class TestMultiGroupFairness:
    def test_five_voice_groups(self, analyzer):
        rng = np.random.default_rng(6)
        groups = {f"voice_{i}": rng.uniform(0, 1, (8, 5)) for i in range(5)}
        result = analyzer.multi_group_fairness(groups, cutoff=0.5)
        assert len(result.pass_rate_by_group) == 25  # 5 items × 5 voices
        assert len(result.dif_results) == 5
        assert 0.0 <= result.impact_ratio <= 1.0

    def test_empty_groups_raises(self, analyzer):
        with pytest.raises(ValueError, match="No groups"):
            analyzer.multi_group_fairness({})

    def test_item_count_mismatch_raises(self, analyzer):
        with pytest.raises(ValueError, match="different number of items"):
            analyzer.multi_group_fairness({"a": np.zeros((5, 3)), "b": np.zeros((5, 4))})

    def test_disparate_groups_flag_adverse(self, analyzer):
        high = np.full((10, 3), 0.9)
        low = np.full((10, 3), 0.1)
        result = analyzer.multi_group_fairness({"high": high, "low": low}, cutoff=0.5)
        assert result.impact_ratio == pytest.approx(0.0)
        assert result.adverse_impact


class TestAnalyzeFairness:
    def test_group_by_voice(self, analyzer, make_records):
        records = make_records(n_participants=15, n_items=11)
        result = analyzer.analyze_fairness(records, group_key="voice", cutoff=0.5)
        voices = {r.voice for r in records}
        assert len(result.pass_rate_by_group) == 11 * len(voices)

    def test_group_by_session_id(self, analyzer, make_records):
        records = make_records(n_participants=6, n_items=5)
        result = analyzer.analyze_fairness(records, group_key="session_id")
        assert len(result.pass_rate_by_group) == 5 * 6

    def test_cutoff_changes_pass_rates(self, analyzer, make_records):
        records = make_records(n_participants=10, n_items=5)
        low_cut = analyzer.analyze_fairness(records, cutoff=0.1)
        high_cut = analyzer.analyze_fairness(records, cutoff=0.9)
        assert sum(low_cut.pass_rate_by_group.values()) > sum(
            high_cut.pass_rate_by_group.values()
        )

    def test_missing_group_key_falls_back_unknown(self, analyzer, make_records):
        records = make_records(n_participants=4, n_items=3)
        result = analyzer.analyze_fairness(records, group_key="nonexistent_attr")
        # All records land in one "unknown" group
        assert all(k.endswith("_unknown") for k in result.pass_rate_by_group)
