"""
Tests for PRERS Service
"""

import pytest

from prers_service.prers import (
    IRTModel,
    NormativeDatabase,
    PRERDimension,
    PRERSDashboard,
    PRERSTestBattery,
    PRERTestItem,
    PRERTestResponse,
    ReliabilityAnalyzer,
    TestItemType,
)


class TestPRERSTestBattery:
    """Tests for PRERS Test Battery."""

    @pytest.fixture
    def battery(self):
        return PRERSTestBattery()

    def test_generate_all_items(self, battery):
        """Test generating all test items."""
        items = battery.generate_test_battery()
        assert len(items) == 12  # 11 dimensions + some with multiple items
        assert all(isinstance(item, PRERTestItem) for item in items)

    def test_generate_specific_dimension(self, battery):
        """Test generating items for specific dimension."""
        items = battery.generate_test_battery(PRERDimension.PRER_1_OBJECTNESS)
        assert len(items) == 2
        assert all(item.dimension == PRERDimension.PRER_1_OBJECTNESS for item in items)

    def test_invalid_dimension(self, battery):
        """Test invalid dimension returns empty list."""
        # Not possible with enum, but test the enum conversion


class TestIRTModel:
    """Tests for IRT Model."""

    @pytest.fixture
    def irt(self):
        return IRTModel()

    @pytest.fixture
    def sample_responses(self):
        from prers_service.prers import PRERTestResponse
        return [
            PRERTestResponse(
                item_id="item1",
                agent_id="agent1",
                score=0.8,
            ),
            PRERTestResponse(
                item_id="item2",
                agent_id="agent1",
                score=0.6,
            ),
        ]

    @pytest.fixture
    def sample_items(self):
        return [
            PRERTestItem(
                id="item1",
                dimension=PRERDimension.PRER_1_OBJECTNESS,
                item_type=TestItemType.BEHAVIORAL,
                difficulty=0.3,
                discrimination=1.2,
            ),
            PRERTestItem(
                id="item2",
                dimension=PRERDimension.PRER_2_AGENTNESS,
                item_type=TestItemType.BEHAVIORAL,
                difficulty=0.5,
                discrimination=1.0,
            ),
        ]

    def test_estimate_item_parameters(self, irt, sample_responses, sample_items):
        params = irt.estimate_item_parameters(sample_responses, sample_items)
        assert "item1" in params
        assert "item2" in params
        assert "a" in params["item1"]
        assert "b" in params["item1"]
        assert "c" in params["item1"]

    def test_estimate_ability(self, irt, sample_responses, sample_items):
        irt.estimate_item_parameters(sample_responses, sample_items)
        theta, se = irt.estimate_ability("agent1", sample_responses, sample_items)
        assert isinstance(theta, float)
        assert isinstance(se, float)
        assert se > 0


class TestReliabilityAnalyzer:
    """Tests for Reliability Analyzer."""

    def test_cronbach_alpha_perfect(self):
        """Test Cronbach alpha with perfect consistency."""
        scores = [
            [1.0, 1.0, 1.0],
            [0.8, 0.8, 0.8],
            [0.6, 0.6, 0.6],
        ]
        alpha = ReliabilityAnalyzer.cronbach_alpha(scores)
        assert alpha == 1.0

    def test_cronbach_alpha_zero(self):
        """Test Cronbach alpha with no variance."""
        scores = [
            [0.5, 0.5, 0.5],
            [0.5, 0.5, 0.5],
        ]
        alpha = ReliabilityAnalyzer.cronbach_alpha(scores)
        assert alpha == 0.0

    def test_cronbach_alpha_normal(self):
        """Test Cronbach alpha with normal data."""
        scores = [
            [1.0, 0.8, 0.9],
            [0.7, 0.6, 0.8],
            [0.5, 0.6, 0.7],
        ]
        alpha = ReliabilityAnalyzer.cronbach_alpha(scores)
        assert 0.0 <= alpha <= 1.0


class TestNormativeDatabase:
    """Tests for Normative Database."""

    @pytest.fixture
    def norms(self):
        return NormativeDatabase()

    def test_default_norms(self, norms):
        """Test default norms exist for all dimensions."""
        from prers_service.prers import PRERDimension
        for dim in PRERDimension:
            assert dim in norms.norms
            assert "mean" in norms.norms[dim]
            assert "sd" in norms.norms[dim]

    def test_update_norms(self, norms):
        """Test updating norms with sample."""
        from prers_service.prers import PRERDimension
        scores = [0.4, 0.5, 0.6, 0.7, 0.5, 0.6, 0.4, 0.7]
        norms.update_norms(PRERDimension.PRER_1_OBJECTNESS, scores)
        assert norms.sample_sizes[PRERDimension.PRER_1_OBJECTNESS] == 8
        assert norms.norms[PRERDimension.PRER_1_OBJECTNESS]["mean"] == 0.55

    def test_get_percentile(self, norms):
        """Test percentile calculation."""
        from prers_service.prers import PRERDimension
        # With default mean=0.5, sd=0.15
        p = norms.get_percentile(PRERDimension.PRER_1_OBJECTNESS, 0.5)
        assert p == 0.5  # At mean

        p = norms.get_percentile(PRERDimension.PRER_1_OBJECTNESS, 0.65)
        assert p > 0.5  # Above mean


class TestPRERSDashboard:
    """Tests for PRERS Dashboard."""

    @pytest.fixture
    def dashboard(self):
        return PRERSDashboard()

    def test_assess_agent(self, dashboard):
        """Test full agent assessment."""
        system_state = {
            "valence": 0.3,
            "arousal": 0.5,
            "clarity": 0.6,
            "stress_level": 0.2,
            "active_couplings": {"tactical_A_W": 0.8, "strategic_A_W": 0.6},
        }
        coupling_state = {}

        profile = dashboard.assess_agent("test_agent", system_state, coupling_state)

        assert profile.agent_id == "test_agent"
        assert 0.0 <= profile.composite_score <= 1.0
        assert 0.0 <= profile.liveness_index <= 1.0
        assert len(profile.dimension_scores) == 11
        assert all(dim in profile.dimension_scores for dim in PRERDimension)

    def test_get_dashboard_data(self, dashboard):
        """Test dashboard data retrieval."""
        dashboard.assess_agent("test_agent", {}, {})
        data = dashboard.get_dashboard_data("test_agent")

        assert data["status"] != "no_assessment"
        assert "composite_score" in data
        assert "liveness_index" in data
        assert "dimensions" in data
        assert len(data["dimensions"]) == 11


class TestIRTModel:
    """Tests for IRT Model."""

    @pytest.fixture
    def irt(self):
        return IRTModel()

    def test_estimate_ability_convergence(self, irt):
        """Test ability estimation converges."""
        from prers_service.prers import PRERDimension, PRERTestItem, PRERTestResponse

        items = [
            PRERTestItem(id="i1", dimension=PRERDimension.PRER_1_OBJECTNESS,
                        difficulty=0.0, discrimination=1.0),
            PRERTestItem(id="i2", dimension=PRERDimension.PRER_2_AGENTNESS,
                        difficulty=0.5, discrimination=1.0),
            PRERTestItem(id="i3", dimension=PRERDimension.PRER_3_GEOMETRY,
                        difficulty=-0.5, discrimination=1.0),
        ]

        responses = [
            PRERTestResponse(item_id="i1", agent_id="a1", score=0.9),
            PRERTestResponse(item_id="i2", agent_id="a1", score=0.7),
            PRERTestResponse(item_id="i3", agent_id="a1", score=0.3),
        ]

        irt.estimate_item_parameters(responses, items)
        theta, se = irt.estimate_ability("test_agent", responses, items)

        assert isinstance(theta, float)
        assert se > 0


class TestLegacyGuardPaths:
    """6.13.8 — guard paths in the legacy standalone module (Week 6.5).

    The legacy prers.py module stays at ≥90% coverage through these direct
    guard-path tests; every assertion matches observed fail-closed behavior.
    """

    def test_scoring_functions_reject_non_dict_responses(self):
        battery = PRERSTestBattery()
        assert battery.scoring_functions
        for name, fn in battery.scoring_functions.items():
            assert fn("not-a-dict", {}) == 0.0, name
            assert fn(None, {}) == 0.0, name

    def test_object_stability_partial_counts_score_0_3(self):
        battery = PRERSTestBattery()
        fn = battery.scoring_functions["score_object_stability"]
        expected = {"min_objects": 3, "stability_threshold": 0.7}
        assert fn({"objects": [{"stability": 0.9}]}, expected) == 0.3
        full = {"objects": [{"stability": 0.9}] * 3}
        assert fn(full, expected) == pytest.approx(1.0)

    def test_pattern_recurrence_partial_counts_score_0_3(self):
        battery = PRERSTestBattery()
        fn = battery.scoring_functions["score_pattern_recurrence"]
        assert fn({"patterns": [{"recurrence_rate": 0.6}]}, {"min_patterns": 2}) == 0.3
        full = {"patterns": [{"recurrence_rate": 0.6}, {"recurrence_rate": 0.6}]}
        assert fn(full, {"min_patterns": 2}) == pytest.approx(1.0)

    def test_intent_attribution_partial_counts_score_0_3(self):
        battery = PRERSTestBattery()
        fn = battery.scoring_functions["score_intent_attribution"]
        assert fn({"agents": [{"intent_accuracy": 0.7}]}, {"min_agents": 2}) == 0.3
        full = {"agents": [{"intent_accuracy": 0.7}, {"intent_accuracy": 0.7}]}
        assert fn(full, {"min_agents": 2}) == pytest.approx(1.0)

    def test_ability_estimation_skips_missing_responses(self):
        irt = IRTModel()
        items = [PRERTestItem(id="i1"), PRERTestItem(id="i2"), PRERTestItem(id="i3")]
        # Only i1 has a response → missing items are skipped, never fabricated.
        responses = [PRERTestResponse(item_id="i1", score=1.0)]
        theta, se = irt.estimate_ability("agent-1", responses, items)
        assert isinstance(theta, float)
        assert se > 0

    def test_cronbach_alpha_degenerate_inputs(self):
        assert ReliabilityAnalyzer.cronbach_alpha([]) == 0.0
        assert ReliabilityAnalyzer.cronbach_alpha([[1.0, 0.0]]) == 0.0  # one person
        assert ReliabilityAnalyzer.cronbach_alpha([[1.0], [0.0]]) == 0.0  # one item
        # Identical scores → zero variance → legacy convention: 0.0.
        assert ReliabilityAnalyzer.cronbach_alpha([[1.0, 1.0], [1.0, 1.0]]) == 0.0

    def test_mcdonald_omega_empty_returns_zero(self):
        assert ReliabilityAnalyzer.mcdonald_omega([]) == 0.0

    def test_test_retest_guards(self):
        # Length mismatch or fewer than 3 observations → 0.0 (never NaN).
        assert ReliabilityAnalyzer.test_retest_reliability(
            [1.0, 2.0], [1.0, 2.0, 3.0]
        ) == 0.0
        assert ReliabilityAnalyzer.test_retest_reliability([1.0, 2.0], [1.0, 2.0]) == 0.0
        r = ReliabilityAnalyzer.test_retest_reliability(
            [1.0, 2.0, 3.0], [1.1, 2.1, 3.05]
        )
        assert r > 0.9

    def test_dif_analysis_computes_group_mean_gaps(self):
        item_scores = {
            "i1": [0.0, 0.0, 1.0, 1.0],
            "i2": [0.5, 0.5, 0.5, 0.5],
            "i3": [1.0, 0.0],
        }
        groups = {"ref": [0, 1], "focal": [2, 3], "ghost": [9]}
        dif = ReliabilityAnalyzer.dif_analysis(item_scores, groups)
        assert dif["i1"] == pytest.approx(1.0)  # focal mean 1.0 − ref mean 0.0
        assert dif["i2"] == pytest.approx(0.0)
        # The ghost group has no in-range indices anywhere → never two
        # groups → i3 (2 items) is still evaluated; items missing a group
        # entirely are skipped.
        assert "i3" not in dif or dif["i3"] == pytest.approx(0.0)

    def test_legacy_norms_guards(self):
        norms = NormativeDatabase()
        dim = PRERDimension.PRER_1_OBJECTNESS
        # Fewer than two scores → nothing recorded (fail-closed).
        norms.update_norms(dim, [0.5])
        assert norms.sample_sizes[dim] == 0
        # Identical scores → sd 0 → percentile degrades to the prior 0.5.
        norms.update_norms(dim, [0.5, 0.5])
        assert norms.get_percentile(dim, 0.9) == pytest.approx(0.5)
        # No norms recorded for the dimension → prior 0.5 (fail-closed).
        norms.norms.pop(dim)
        assert norms.get_percentile(dim, 0.5) == pytest.approx(0.5)

    def test_legacy_mcp_interface_stubs_are_explicit(self):
        from prers_service.prers import (
            get_prers_dashboard,
            run_prers_assessment,
            run_reliability_analysis,
        )

        r1 = run_prers_assessment("agent-1", {"objects": 8}, {})
        assert r1["status"] == "interface_only"
        assert r1["tool"] == "run_prers_assessment"
        r2 = get_prers_dashboard("agent-1")
        assert r2["status"] == "interface_only"
        r3 = run_reliability_analysis([[1.0, 0.0], [0.0, 1.0]])
        assert r3["status"] == "interface_only"
        assert r3["scores"] == [[1.0, 0.0], [0.0, 1.0]]

    def test_legacy_dashboard_unknown_agent(self):
        dashboard = PRERSDashboard()
        payload = dashboard.get_dashboard_data("nobody")
        assert payload == {"status": "no_assessment", "agent_id": "nobody"}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
