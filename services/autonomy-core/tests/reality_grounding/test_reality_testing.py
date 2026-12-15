"""Phase 4.2 — RealityTestingLayer tests (G2 gate).

Covers the acceptance criteria of task t_0ecd5206:
- Success rate updates correctly with exponential smoothing (alpha=0.1)
- Prediction accuracy improves with history
- Persistence roundtrip works (save → kill → restart → load)
- Edge cases: zero history returns default, tool not found returns 0.5
- Coverage ≥ 85% of autonomy_core.reality_testing

Test layout follows migration_plans/REALITY_GROUNDING_TESTS_PLAN.md §4.2
(the RealityTestingLayer portion; the RealityTest viability-factor files
belong to Phase 4.5).
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from autonomy_core.reality_testing import (
    DEFAULT_ALPHA,
    DEFAULT_CONFIDENCE_SAMPLES,
    DEFAULT_RELIABILITY,
    SNAPSHOT_VERSION,
    TOOL_QUALITY_PRIORS,
    RealityTestingLayer,
    ToolSuccessRate,
    _clamp01,
)

SRC_DIR = Path(__file__).parents[2] / "src"

# The 15 tools registered in config/policies/tools.yaml (Phase 4.1).
EXPECTED_TOOL_NAMES = {
    "terminal",
    "file_read",
    "file_write",
    "file_delete",
    "list_dir",
    "git_commit",
    "git_push",
    "http_request",
    "web_search",
    "llm_reason",
    "llm_synthesize",
    "llm_decide",
    "python_exec",
    "read_file",
    "write_file",
}


@pytest.fixture
def layer(tmp_path: Path) -> RealityTestingLayer:
    return RealityTestingLayer(state_dir=tmp_path / "snapshots")


@pytest.fixture
def measured_layer(tmp_path: Path) -> RealityTestingLayer:
    """Layer with a known history: terminal 3 calls (2✓/1✗), web_search 1✗."""
    inst = RealityTestingLayer(state_dir=tmp_path / "snapshots")
    inst.execute_and_measure("terminal", None, True)
    inst.execute_and_measure("terminal", None, False)
    inst.execute_and_measure("terminal", None, True)
    inst.execute_and_measure("web_search", None, False)
    return inst


# ======================================================================
# 1. ToolSuccessRate dataclass
# ======================================================================


class TestToolSuccessRate:
    def test_defaults(self):
        rate = ToolSuccessRate(tool_name="terminal")
        assert rate.success_count == 0
        assert rate.total_count == 0
        assert rate.ewma_rate == DEFAULT_RELIABILITY
        assert rate.last_outcome is None
        assert rate.last_prediction is None
        assert rate.last_actual is None
        assert rate.last_updated is None

    def test_raw_rate_zero_history_is_none(self):
        assert ToolSuccessRate(tool_name="terminal").raw_rate is None

    def test_raw_rate_computes_ratio(self):
        rate = ToolSuccessRate(tool_name="terminal", success_count=3, total_count=4)
        assert rate.raw_rate == pytest.approx(0.75)

    def test_to_dict_from_dict_roundtrip(self):
        rate = ToolSuccessRate(
            tool_name="git_push",
            success_count=2,
            total_count=5,
            ewma_rate=0.42,
            last_outcome=True,
            last_prediction=0.5,
            last_actual=1.0,
            last_updated=1797362289.0,
        )
        restored = ToolSuccessRate.from_dict(rate.to_dict())
        assert restored == rate

    def test_from_dict_defaults_optional_fields(self):
        restored = ToolSuccessRate.from_dict({"tool_name": "terminal"})
        assert restored.success_count == 0
        assert restored.ewma_rate == DEFAULT_RELIABILITY

    @pytest.mark.parametrize(
        "payload",
        [
            {},  # missing tool_name
            {"tool_name": ""},  # empty tool_name
            {"tool_name": 5},  # non-string tool_name
            {"tool_name": "t", "success_count": -1, "total_count": 0},
            {"tool_name": "t", "success_count": 5, "total_count": 2},  # success > total
            {"tool_name": "t", "success_count": "x", "total_count": 2},
            {"tool_name": "t", "ewma_rate": 1.5},  # out of range
            {"tool_name": "t", "ewma_rate": -0.1},
            {"tool_name": "t", "ewma_rate": "high"},
        ],
    )
    def test_from_dict_rejects_invalid(self, payload):
        with pytest.raises(ValueError):
            ToolSuccessRate.from_dict(payload)


# ======================================================================
# 2. Initialization and config integration (Phase 4.1 hook)
# ======================================================================


class _FakeConfig:
    def __init__(self, thresholds):
        self._thresholds = thresholds

    def load_thresholds(self):
        if isinstance(self._thresholds, Exception):
            raise self._thresholds
        return self._thresholds


class TestInitialization:
    def test_default_alpha_is_0_1(self, layer):
        assert layer.alpha == 0.1 == DEFAULT_ALPHA

    def test_invalid_alpha_raises(self, tmp_path):
        with pytest.raises(ValueError):
            RealityTestingLayer(alpha=1.5, state_dir=tmp_path)
        with pytest.raises(ValueError):
            RealityTestingLayer(alpha=0.0, state_dir=tmp_path)
        with pytest.raises(ValueError):
            RealityTestingLayer(alpha="fast", state_dir=tmp_path)

    def test_custom_alpha(self, tmp_path):
        inst = RealityTestingLayer(alpha=0.5, state_dir=tmp_path)
        assert inst.alpha == 0.5

    def test_priors_cover_all_15_registry_tools(self):
        assert EXPECTED_TOOL_NAMES <= set(TOOL_QUALITY_PRIORS)

    def test_custom_priors_override_and_extend(self, tmp_path):
        inst = RealityTestingLayer(priors={"terminal": 0.5, "mystery": 0.9}, state_dir=tmp_path)
        assert inst.priors["terminal"] == 0.5
        assert inst.priors["mystery"] == 0.9
        assert inst.priors["file_read"] == TOOL_QUALITY_PRIORS["file_read"]

    def test_default_priors_not_mutated(self, layer):
        layer.priors["terminal"] = 0.0
        assert TOOL_QUALITY_PRIORS["terminal"] == 0.85  # module constant intact

    def test_invalid_confidence_samples_raises(self, tmp_path):
        with pytest.raises(ValueError):
            RealityTestingLayer(confidence_samples=0, state_dir=tmp_path)
        with pytest.raises(ValueError):
            RealityTestingLayer(confidence_samples=-3, state_dir=tmp_path)
        with pytest.raises(ValueError):
            RealityTestingLayer(confidence_samples="many", state_dir=tmp_path)

    def test_config_overrides_applied(self, tmp_path):
        config = _FakeConfig(
            {
                "reality_testing": {
                    "alpha": 0.25,
                    "confidence_samples": 5,
                    "tool_priors": {"terminal": 0.99},
                    "context_weights": {"complexity": 0.5},
                }
            }
        )
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.alpha == 0.25
        assert inst.confidence_samples == 5
        assert inst.priors["terminal"] == 0.99
        assert inst.context_weights["complexity"] == 0.5
        assert inst.config_warnings == []

    def test_config_invalid_alpha_falls_back_with_warning(self, tmp_path):
        config = _FakeConfig({"reality_testing": {"alpha": 7}})
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.alpha == DEFAULT_ALPHA
        assert any("alpha" in w for w in inst.config_warnings)

    def test_config_invalid_confidence_falls_back(self, tmp_path):
        config = _FakeConfig({"reality_testing": {"confidence_samples": "many"}})
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.confidence_samples == DEFAULT_CONFIDENCE_SAMPLES
        assert inst.config_warnings

    def test_config_invalid_prior_ignored(self, tmp_path):
        config = _FakeConfig({"reality_testing": {"tool_priors": {"terminal": 5.0}}})
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.priors["terminal"] == 0.85  # unchanged
        assert any("terminal" in w for w in inst.config_warnings)

    def test_config_threshold_load_failure_is_soft(self, tmp_path):
        config = _FakeConfig(FileNotFoundError("no thresholds.yaml"))
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.alpha == DEFAULT_ALPHA
        assert inst.config_warnings

    def test_config_section_non_mapping_is_soft(self, tmp_path):
        config = _FakeConfig({"reality_testing": ["not", "a", "mapping"]})
        inst = RealityTestingLayer(state_dir=tmp_path, config=config)
        assert inst.alpha == DEFAULT_ALPHA
        assert inst.config_warnings

    def test_config_without_section_uses_defaults(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path, config=_FakeConfig({"formation": {}}))
        assert inst.alpha == DEFAULT_ALPHA
        assert inst.confidence_samples == DEFAULT_CONFIDENCE_SAMPLES
        assert inst.config_warnings == []


# ======================================================================
# 3. execute_and_measure — EWMA updates (G2: alpha=0.1 exact arithmetic)
# ======================================================================


class TestExecuteAndMeasure:
    def test_ewma_sequence_exact_alpha_0_1(self, layer):
        # terminal prior = 0.85; ewma = alpha·outcome + (1-alpha)·ewma
        expected = 0.85
        for outcome in (True, False, True, False, True):
            expected = 0.1 * float(outcome) + 0.9 * expected
            rate = layer.execute_and_measure("terminal", None, outcome)
            assert rate.ewma_rate == pytest.approx(expected, abs=1e-12)

    def test_counts_and_fields(self, layer):
        rate = layer.execute_and_measure("terminal", None, True)
        assert rate.success_count == 1
        assert rate.total_count == 1
        assert rate.last_outcome is True
        assert rate.last_actual == 1.0
        assert rate.last_updated is not None
        layer.execute_and_measure("terminal", None, False)
        assert rate.success_count == 1
        assert rate.total_count == 2

    def test_unknown_tool_seeded_with_default_prior(self, layer):
        rate = layer.execute_and_measure("mystery_tool", None, True)
        # prior 0.5 → ewma = 0.1 + 0.9·0.5 = 0.55
        assert rate.ewma_rate == pytest.approx(0.55)

    def test_entry_created_lazily(self, layer):
        assert "terminal" not in layer
        layer.execute_and_measure("terminal", None, True)
        assert "terminal" in layer
        assert len(layer) == 1

    def test_none_outcome_is_noop_on_empty_layer(self, layer):
        rate = layer.execute_and_measure("terminal", None, None)
        assert rate.total_count == 0
        assert rate.ewma_rate == pytest.approx(0.85)  # prior
        assert "terminal" not in layer  # nothing recorded

    def test_none_outcome_is_noop_on_existing_entry(self, layer):
        layer.execute_and_measure("terminal", None, True)
        before = layer.get_tool_rate("terminal").to_dict()
        returned = layer.execute_and_measure("terminal", None, None)
        after = layer.get_tool_rate("terminal").to_dict()
        assert before == after
        assert returned is layer.get_tool_rate("terminal")

    def test_last_prediction_recorded_before_update(self, layer):
        rate = layer.execute_and_measure("terminal", None, True)
        # First measurement: no history → prediction = prior 0.85
        assert rate.last_prediction == pytest.approx(0.85)

    @pytest.mark.parametrize(
        "outcome,expected",
        [
            (True, True),
            (False, False),
            ({"success": True}, True),
            ({"success": False}, False),
            ({"duration_s": 0.5, "success": True}, True),
            ({"success": "ok"}, True),
            ({"success": "error"}, False),
            ({"success": 1}, True),
            ({"success": 0}, False),
            ("SUCCESS", True),
            ("  ok  ", True),
            ("error", False),
            ("timeout", False),
            ("denied", False),
            (1, True),
            (0, False),
        ],
    )
    def test_outcome_normalization(self, layer, outcome, expected):
        rate = layer.execute_and_measure("terminal", None, outcome)
        assert rate.last_outcome is expected

    def test_dict_without_success_key_is_fail_closed(self, layer):
        rate = layer.execute_and_measure("terminal", None, {"duration_s": 1.2})
        assert rate.last_outcome is False
        assert rate.success_count == 0

    @pytest.mark.parametrize(
        "outcome",
        [
            "banana",
            {"success": "banana"},
            {"success": [1]},
            2,
            0.5,
            [True],
            object(),
        ],
    )
    def test_invalid_outcomes_raise(self, layer, outcome):
        with pytest.raises(ValueError):
            layer.execute_and_measure("terminal", None, outcome)

    def test_args_parameter_accepted(self, layer):
        rate = layer.execute_and_measure("terminal", {"cmd": "ls"}, True)
        assert rate.total_count == 1

    def test_reset_clears_state(self, layer):
        layer.execute_and_measure("terminal", None, True)
        layer.reset()
        assert len(layer) == 0
        assert layer.get_tool_rate("terminal") is None

    def test_len_and_contains(self, layer):
        layer.execute_and_measure("terminal", None, True)
        layer.execute_and_measure("web_search", None, False)
        assert len(layer) == 2
        assert "terminal" in layer
        assert "git_push" not in layer


# ======================================================================
# 4. predict_coupling_quality — A↔W prediction + context
# ======================================================================


class TestPredictCouplingQuality:
    def test_zero_history_returns_prior(self, layer):
        assert layer.predict_coupling_quality("terminal") == pytest.approx(0.85)

    def test_unknown_tool_returns_default_0_5(self, layer):
        assert layer.predict_coupling_quality("no_such_tool") == pytest.approx(0.5)

    def test_matches_reliability_without_context(self, layer):
        layer.execute_and_measure("terminal", None, True)
        assert layer.predict_coupling_quality("terminal") == pytest.approx(
            layer.get_tool_reliability("terminal")
        )

    def test_complexity_penalty(self, layer):
        base = layer.predict_coupling_quality("terminal")
        penalized = layer.predict_coupling_quality("terminal", {"complexity": 1.0})
        assert penalized == pytest.approx(base - 0.20)

    def test_risk_and_novelty_penalties(self, layer):
        base = layer.predict_coupling_quality("terminal")
        assert layer.predict_coupling_quality("terminal", {"risk": 1.0}) == pytest.approx(
            base - 0.15
        )
        assert layer.predict_coupling_quality("terminal", {"novelty": 1.0}) == pytest.approx(
            base - 0.10
        )

    def test_all_context_factors_stack(self, layer):
        base = layer.predict_coupling_quality("terminal")
        penalized = layer.predict_coupling_quality(
            "terminal", {"complexity": 1.0, "risk": 1.0, "novelty": 1.0}
        )
        assert penalized == pytest.approx(base - 0.45)

    def test_partial_context_factors(self, layer):
        base = layer.predict_coupling_quality("terminal")
        penalized = layer.predict_coupling_quality("terminal", {"complexity": 0.5, "risk": 0.5})
        assert penalized == pytest.approx(base - 0.175)

    def test_out_of_range_context_clamped(self, layer):
        base = layer.predict_coupling_quality("terminal")
        assert layer.predict_coupling_quality("terminal", {"complexity": 5.0}) == pytest.approx(
            base - 0.20
        )
        assert layer.predict_coupling_quality("terminal", {"complexity": -3.0}) == pytest.approx(
            base
        )

    def test_non_numeric_context_ignored(self, layer):
        base = layer.predict_coupling_quality("terminal")
        assert layer.predict_coupling_quality("terminal", {"complexity": "high"}) == base
        assert layer.predict_coupling_quality("terminal", {"complexity": None}) == base
        assert layer.predict_coupling_quality("terminal", {"risk": True}) == base

    def test_empty_and_none_context_no_adjustment(self, layer):
        base = layer.predict_coupling_quality("terminal")
        assert layer.predict_coupling_quality("terminal", {}) == base
        assert layer.predict_coupling_quality("terminal", None) == base

    def test_unknown_context_keys_ignored(self, layer):
        base = layer.predict_coupling_quality("terminal")
        assert layer.predict_coupling_quality("terminal", {"vibes": 1.0}) == base

    def test_prediction_clamped_at_zero(self, tmp_path):
        inst = RealityTestingLayer(priors={"weak_tool": 0.1}, state_dir=tmp_path)
        penalized = inst.predict_coupling_quality(
            "weak_tool", {"complexity": 1.0, "risk": 1.0, "novelty": 1.0}
        )
        assert penalized == pytest.approx(0.0)

    def test_prediction_always_in_unit_interval(self, layer):
        layer.execute_and_measure("terminal", None, False)
        value = layer.predict_coupling_quality(
            "terminal", {"complexity": 1.0, "risk": 1.0, "novelty": 1.0}
        )
        assert 0.0 <= value <= 1.0

    def test_non_mapping_context_raises(self, layer):
        with pytest.raises(TypeError):
            layer.predict_coupling_quality("terminal", "complex context")

    def test_prediction_accuracy_improves_with_history(self, tmp_path):
        """G2: predictions converge toward the observed success rate."""
        rng = random.Random(42)
        inst = RealityTestingLayer(state_dir=tmp_path)
        # Truth: http_request succeeds with p=0.9; prior is 0.60 (wrong).
        early_errors: list[float] = []
        late_errors: list[float] = []
        for i in range(40):
            prediction = inst.predict_coupling_quality("http_request")
            outcome = rng.random() < 0.9
            inst.execute_and_measure("http_request", None, outcome)
            error = abs(prediction - float(outcome))
            if i < 5:
                early_errors.append(error)
            if i >= 30:
                late_errors.append(error)
        mean_early = sum(early_errors) / len(early_errors)
        mean_late = sum(late_errors) / len(late_errors)
        assert mean_late < mean_early
        # Estimate moved toward the truth (0.9 > prior 0.60).
        rate = inst.get_tool_rate("http_request")
        assert rate is not None
        assert rate.ewma_rate > TOOL_QUALITY_PRIORS["http_request"]

    def test_prediction_converges_to_observed_rate(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        for _ in range(60):
            inst.execute_and_measure("terminal", None, True)
        rate = inst.get_tool_rate("terminal")
        assert rate is not None
        # alpha=0.1 over 60 samples: ewma ≈ 1 - 0.9^60 ≈ 0.998
        assert rate.ewma_rate > 0.99


# ======================================================================
# 5. get_tool_reliability — gating value (G2 edge cases)
# ======================================================================


class TestGetToolReliability:
    def test_unknown_tool_returns_0_5(self, layer):
        assert layer.get_tool_reliability("no_such_tool") == pytest.approx(0.5)

    def test_zero_history_returns_prior(self, layer):
        assert layer.get_tool_reliability("terminal") == pytest.approx(0.85)
        assert layer.get_tool_reliability("web_search") == pytest.approx(0.70)

    def test_confidence_weighting_first_sample(self, layer):
        layer.execute_and_measure("terminal", None, True)
        # w = 1/11; ewma = 0.865; prior = 0.85
        expected = (1 / 11) * 0.865 + (10 / 11) * 0.85
        assert layer.get_tool_reliability("terminal") == pytest.approx(expected, abs=1e-12)

    def test_reliability_increases_monotonically_with_successes(self, layer):
        previous = layer.get_tool_reliability("web_search")
        for _ in range(10):
            layer.execute_and_measure("web_search", None, True)
            current = layer.get_tool_reliability("web_search")
            assert current > previous
            previous = current
        assert previous > TOOL_QUALITY_PRIORS["web_search"]

    def test_reliability_decreases_with_failures(self, layer):
        for _ in range(10):
            layer.execute_and_measure("git_push", None, False)
        # 10 failures from prior 0.70: ewma ≈ 0.244, w = 0.5 → ≈ 0.47
        reliability = layer.get_tool_reliability("git_push")
        assert reliability < 0.5
        assert reliability < TOOL_QUALITY_PRIORS["git_push"]

    def test_all_successes_converge_toward_one(self, layer):
        for _ in range(100):
            layer.execute_and_measure("file_read", None, True)
        assert layer.get_tool_reliability("file_read") > 0.95

    @pytest.mark.parametrize(
        "tool_name",
        ["terminal", "unknown_tool", "web_search"],
    )
    def test_reliability_in_unit_interval(self, layer, tool_name):
        layer.execute_and_measure(tool_name, None, False)
        value = layer.get_tool_reliability(tool_name)
        assert 0.0 <= value <= 1.0

    def test_custom_confidence_samples_change_weighting(self, tmp_path):
        inst = RealityTestingLayer(confidence_samples=2, state_dir=tmp_path)
        inst.execute_and_measure("web_search", None, False)
        # w = 1/3 → reliability pulled strongly toward the failed ewma
        rate = inst.get_tool_rate("web_search")
        assert rate is not None
        expected = (1 / 3) * rate.ewma_rate + (2 / 3) * TOOL_QUALITY_PRIORS["web_search"]
        assert inst.get_tool_reliability("web_search") == pytest.approx(expected, abs=1e-12)


# ======================================================================
# 6. get_coupling_quality_report — monitoring/debugging
# ======================================================================


class TestCouplingQualityReport:
    def test_empty_report(self, layer):
        report = layer.get_coupling_quality_report()
        assert report["tools_tracked"] == 0
        assert report["total_calls"] == 0
        assert report["total_successes"] == 0
        assert report["overall_raw_rate"] is None
        assert report["mean_aw_error"] is None
        assert report["mean_reliability"] is None
        assert report["tools"] == {}
        assert report["least_reliable"] == []
        assert report["alpha"] == DEFAULT_ALPHA
        assert report["confidence_samples"] == DEFAULT_CONFIDENCE_SAMPLES
        assert report["generated_at"]

    def test_report_aggregates(self, measured_layer):
        report = measured_layer.get_coupling_quality_report()
        assert report["tools_tracked"] == 2
        assert report["total_calls"] == 4
        assert report["total_successes"] == 2
        assert report["overall_raw_rate"] == pytest.approx(0.5)
        assert set(report["tools"]) == {"terminal", "web_search"}

    def test_per_tool_entry_fields(self, measured_layer):
        entry = measured_layer.get_coupling_quality_report()["tools"]["terminal"]
        assert entry["success_count"] == 2
        assert entry["total_count"] == 3
        assert entry["raw_rate"] == pytest.approx(2 / 3)
        assert 0.0 <= entry["ewma_rate"] <= 1.0
        assert 0.0 <= entry["reliability"] <= 1.0
        assert entry["prior"] == 0.85
        assert entry["last_outcome"] is True
        assert entry["aw_error"] is not None
        assert 0.0 <= entry["aw_error"] <= 1.0
        assert entry["last_updated"]  # ISO string

    def test_aw_error_is_prediction_gap(self, layer):
        # First measurement on terminal: prediction = prior 0.85, actual = 1.0
        layer.execute_and_measure("terminal", None, True)
        report = layer.get_coupling_quality_report()
        assert report["tools"]["terminal"]["aw_error"] == pytest.approx(0.15)
        assert report["mean_aw_error"] == pytest.approx(0.15)

    def test_least_reliable_sorted_and_capped(self, layer):
        # file_read/terminal: healthy (5✓ each); web_search: 5✗; git_push: 10✗ (worst)
        for _ in range(5):
            layer.execute_and_measure("file_read", None, True)
            layer.execute_and_measure("terminal", None, True)
        for _ in range(5):
            layer.execute_and_measure("web_search", None, False)
        for _ in range(10):
            layer.execute_and_measure("git_push", None, False)
        least = layer.get_coupling_quality_report()["least_reliable"]
        assert len(least) == 3  # capped at 3 of 4 measured tools
        reliabilities = [entry["reliability"] for entry in least]
        assert reliabilities == sorted(reliabilities)
        assert least[0]["tool"] == "git_push"  # strictly worst (10 failures)
        assert "file_read" not in [entry["tool"] for entry in least]  # best excluded

    def test_report_does_not_mutate_state(self, measured_layer):
        before = {name: rate.to_dict() for name, rate in measured_layer.tool_success_rates.items()}
        measured_layer.get_coupling_quality_report()
        after = {name: rate.to_dict() for name, rate in measured_layer.tool_success_rates.items()}
        assert before == after


# ======================================================================
# 7. Persistence — save_state / load_state (G1 §7 Atomic Snapshot)
# ======================================================================


class TestPersistence:
    def test_save_creates_session_snapshot_file(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path, session_id="abc123")
        inst.execute_and_measure("terminal", None, True)
        result = inst.save_state()
        target = tmp_path / "snapshot_abc123.json"
        assert target.exists()
        assert result["path"] == str(target)
        assert result["tools_tracked"] == 1
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["session_id"] == "abc123"
        assert "reality_testing" in data
        assert data["reality_testing"]["version"] == SNAPSHOT_VERSION

    def test_default_session_id(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.save_state()
        assert (tmp_path / "snapshot_default.json").exists()

    def test_roundtrip_new_instance(self, tmp_path):
        layer_a = RealityTestingLayer(state_dir=tmp_path, session_id="s1")
        layer_a.execute_and_measure("terminal", None, True)
        layer_a.execute_and_measure("terminal", None, False)
        layer_a.execute_and_measure("web_search", None, True)
        layer_a.save_state()

        layer_b = RealityTestingLayer(state_dir=tmp_path, session_id="s1")
        assert layer_b.load_state() is True
        assert layer_b.load_error is None
        assert set(layer_b.tool_success_rates) == {"terminal", "web_search"}
        rate_a = layer_a.get_tool_rate("terminal")
        rate_b = layer_b.get_tool_rate("terminal")
        assert rate_b is not None and rate_a is not None
        assert rate_b.success_count == rate_a.success_count
        assert rate_b.total_count == rate_a.total_count
        assert rate_b.ewma_rate == pytest.approx(rate_a.ewma_rate)
        assert rate_b.last_outcome == rate_a.last_outcome
        assert rate_b.last_prediction == pytest.approx(rate_a.last_prediction)
        assert rate_b.last_updated == rate_a.last_updated
        # Predictions identical after restore.
        assert layer_b.predict_coupling_quality("terminal") == pytest.approx(
            layer_a.predict_coupling_quality("terminal")
        )

    def test_load_explicit_path(self, tmp_path):
        layer_a = RealityTestingLayer(state_dir=tmp_path / "a", session_id="x")
        layer_a.execute_and_measure("git_push", None, False)
        custom = tmp_path / "custom_snapshot.json"
        layer_a.save_state(path=custom)

        layer_b = RealityTestingLayer(state_dir=tmp_path / "b")
        assert layer_b.load_state(path=custom) is True
        assert layer_b.get_tool_rate("git_push") is not None

    def test_save_merges_preserving_foreign_sections(self, tmp_path):
        target = tmp_path / "snapshot_shared.json"
        target.write_text(
            json.dumps(
                {
                    "session_id": "shared",
                    "social_model": {"intent_success_rates": {"REQUEST": {"total": 3}}},
                    "reality_testing": {"stale": True},
                }
            ),
            encoding="utf-8",
        )
        inst = RealityTestingLayer(state_dir=tmp_path, session_id="shared")
        inst.execute_and_measure("terminal", None, True)
        inst.save_state(path=target)

        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["social_model"] == {"intent_success_rates": {"REQUEST": {"total": 3}}}
        assert "stale" not in data["reality_testing"]
        assert "tool_success_rates" in data["reality_testing"]

    def test_save_over_corrupt_existing_file_starts_fresh(self, tmp_path):
        target = tmp_path / "snapshot_default.json"
        target.write_text("{corrupt!!", encoding="utf-8")
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)
        result = inst.save_state()
        assert result["tools_tracked"] == 1
        data = json.loads(target.read_text(encoding="utf-8"))
        assert "reality_testing" in data

    def test_no_temp_files_left_after_save(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)
        inst.save_state()
        leftovers = [p for p in tmp_path.iterdir() if p.name != "snapshot_default.json"]
        assert leftovers == []

    def test_atomic_write_failure_cleans_tmp_and_raises(self, tmp_path, monkeypatch):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)

        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            inst.save_state()
        leftovers = [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"]
        assert leftovers == []

    def test_load_missing_file_returns_false(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path / "nowhere")
        assert inst.load_state() is False
        assert "no snapshot" in (inst.load_error or "")

    def test_load_missing_explicit_path_returns_false(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        assert inst.load_state(path=tmp_path / "ghost.json") is False

    def test_load_corrupt_json_returns_false_and_keeps_state(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)
        (tmp_path / "snapshot_default.json").write_text("{not json", encoding="utf-8")
        assert inst.load_state() is False
        assert "unreadable" in (inst.load_error or "")
        # Existing state untouched.
        assert inst.get_tool_rate("terminal") is not None

    def test_load_non_object_json_returns_false(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        (tmp_path / "snapshot_default.json").write_text("[1, 2, 3]", encoding="utf-8")
        assert inst.load_state() is False
        assert "not a JSON object" in (inst.load_error or "")

    def test_load_missing_section_returns_false(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        (tmp_path / "snapshot_default.json").write_text(
            json.dumps({"social_model": {}}), encoding="utf-8"
        )
        assert inst.load_state() is False
        assert "no reality_testing section" in (inst.load_error or "")

    @pytest.mark.parametrize(
        "rate_payload",
        [
            {"tool_name": "terminal", "success_count": 5, "total_count": 2},
            {"tool_name": "terminal", "success_count": -1, "total_count": 0},
            {"tool_name": "terminal", "ewma_rate": 2.0},
        ],
    )
    def test_load_invalid_rate_entries_returns_false(self, tmp_path, rate_payload):
        inst = RealityTestingLayer(state_dir=tmp_path)
        (tmp_path / "snapshot_default.json").write_text(
            json.dumps({"reality_testing": {"tool_success_rates": {"terminal": rate_payload}}}),
            encoding="utf-8",
        )
        assert inst.load_state() is False
        assert inst.load_error

    def test_load_empty_rates_section_succeeds(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        (tmp_path / "snapshot_default.json").write_text(
            json.dumps({"reality_testing": {"tool_success_rates": {}}}), encoding="utf-8"
        )
        assert inst.load_state() is True
        assert len(inst) == 0

    def test_load_picks_latest_snapshot_glob(self, tmp_path):
        old = tmp_path / "snapshot_old.json"
        new = tmp_path / "snapshot_new.json"
        old_payload = {
            "reality_testing": {
                "tool_success_rates": {
                    "git_push": {
                        "tool_name": "git_push",
                        "success_count": 1,
                        "total_count": 1,
                        "ewma_rate": 0.1,
                    }
                }
            }
        }
        new_payload = {
            "reality_testing": {
                "tool_success_rates": {
                    "terminal": {
                        "tool_name": "terminal",
                        "success_count": 1,
                        "total_count": 1,
                        "ewma_rate": 0.9,
                    }
                }
            }
        }
        old.write_text(json.dumps(old_payload), encoding="utf-8")
        new.write_text(json.dumps(new_payload), encoding="utf-8")
        os.utime(old, (1000000, 1000000))
        os.utime(new, (2000000, 2000000))
        inst = RealityTestingLayer(state_dir=tmp_path, session_id="other")
        assert inst.load_state() is True
        assert "terminal" in inst  # the NEWEST snapshot won

    def test_save_creates_missing_directory(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path / "deep" / "nested")
        inst.execute_and_measure("terminal", None, True)
        inst.save_state()
        assert (tmp_path / "deep" / "nested" / "snapshot_default.json").exists()

    def test_default_snapshot_dir_is_home_aware(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        inst = RealityTestingLayer()  # no explicit state_dir
        inst.execute_and_measure("terminal", None, True)
        inst.save_state()
        expected = tmp_path / ".config" / "eidos" / "reality_grounding" / "snapshot_default.json"
        assert expected.exists()

    def test_to_dict_from_dict_roundtrip(self, tmp_path):
        layer_a = RealityTestingLayer(state_dir=tmp_path)
        layer_a.execute_and_measure("terminal", None, True)
        layer_a.execute_and_measure("web_search", None, False)
        exported = layer_a.to_dict()

        layer_b = RealityTestingLayer.from_dict(exported, state_dir=tmp_path)
        assert set(layer_b.tool_success_rates) == {"terminal", "web_search"}
        assert layer_b.get_tool_rate("terminal").ewma_rate == pytest.approx(
            layer_a.get_tool_rate("terminal").ewma_rate
        )
        assert layer_b.alpha == layer_a.alpha

    def test_from_dict_invalid_raises(self, tmp_path):
        with pytest.raises(ValueError):
            RealityTestingLayer.from_dict({"tool_success_rates": "not-a-mapping"})
        with pytest.raises(ValueError):
            RealityTestingLayer.from_dict({"tool_success_rates": {"terminal": "not-a-mapping"}})
        with pytest.raises(ValueError):
            RealityTestingLayer.from_dict(
                {"tool_success_rates": {"terminal": {"tool_name": "terminal", "total_count": -5}}}
            )

    def test_load_empty_state_dir_returns_false(self, tmp_path):
        empty = tmp_path / "empty_dir"
        empty.mkdir()
        inst = RealityTestingLayer(state_dir=empty)
        assert inst.load_state() is False
        assert "no snapshot" in (inst.load_error or "")

    def test_hindsight_payload_prepared_on_save(self, tmp_path):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)
        inst.execute_and_measure("web_search", None, False)
        result = inst.save_state()
        payload = result["hindsight"]
        assert payload is not None
        assert "Reality Testing Snapshot" in payload["content"]
        assert "terminal" in payload["content"]
        assert "reality_testing" in payload["tags"]
        assert "cross_session" in payload["tags"]
        assert payload["context"] == "reality_testing"
        # Stashed on the instance for the Hermes tool system.
        assert inst._hindsight_content == payload["content"]
        assert inst._hindsight_tags == payload["tags"]

    def test_hindsight_prep_failure_is_soft(self, tmp_path, monkeypatch):
        inst = RealityTestingLayer(state_dir=tmp_path)
        inst.execute_and_measure("terminal", None, True)

        def boom_estimate(self, name):
            raise RuntimeError("boom")

        monkeypatch.setattr(RealityTestingLayer, "_reliability_estimate", boom_estimate)
        result = inst.save_state()
        assert result["hindsight"] is None
        assert (tmp_path / "snapshot_default.json").exists()  # file write still succeeded


# ======================================================================
# 8. Process restart — the real "save → kill → restart → load" (G2)
# ======================================================================


class TestProcessRestart:
    def test_state_survives_process_kill_and_restart(self, tmp_path):
        snapshot_dir = tmp_path / "snap"
        script_write = textwrap.dedent(f"""
            from autonomy_core.reality_testing import RealityTestingLayer
            layer = RealityTestingLayer(state_dir={str(snapshot_dir)!r}, session_id="killtest")
            layer.execute_and_measure("terminal", None, True)
            layer.execute_and_measure("terminal", None, False)
            layer.execute_and_measure("web_search", None, True)
            result = layer.save_state()
            print(result["path"])
        """)
        script_read = textwrap.dedent(f"""
            import json
            from autonomy_core.reality_testing import RealityTestingLayer
            layer = RealityTestingLayer(state_dir={str(snapshot_dir)!r}, session_id="killtest")
            assert layer.load_state() is True, layer.load_error
            rate = layer.get_tool_rate("terminal")
            print(json.dumps({{
                "terminal": rate.to_dict(),
                "prediction": layer.predict_coupling_quality("terminal"),
                "reliability": layer.get_tool_reliability("web_search"),
            }}))
        """)
        env = {**os.environ, "PYTHONPATH": str(SRC_DIR)}
        # Process 1: measure + save, then "killed" (exits).
        first = subprocess.run(
            [sys.executable, "-c", script_write],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        assert first.stdout.strip().endswith("snapshot_killtest.json")
        # Process 2: fresh interpreter, restart, load.
        second = subprocess.run(
            [sys.executable, "-c", script_read],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        restored = json.loads(second.stdout)
        assert restored["terminal"]["total_count"] == 2
        assert restored["terminal"]["success_count"] == 1
        # EWMA after True then False from prior 0.85: 0.865 → 0.7785
        assert restored["terminal"]["ewma_rate"] == pytest.approx(0.7785, abs=1e-9)
        # web_search: 1 success from prior 0.70 → ewma 0.73, w=1/11
        expected_ws = (1 / 11) * 0.73 + (10 / 11) * 0.70
        assert restored["reliability"] == pytest.approx(expected_ws, abs=1e-9)


# ======================================================================
# 9. Tool alignment gating (RealityTest interface, Phase 4.5 consumer)
# ======================================================================


class TestToolAlignmentGating:
    THRESHOLD = 0.6  # typical RealityTest tool-alignment gate

    def test_all_registry_tools_have_priors(self):
        for tool in EXPECTED_TOOL_NAMES:
            assert tool in TOOL_QUALITY_PRIORS

    def test_healthy_tool_passes_gate(self, layer):
        for _ in range(5):
            layer.execute_and_measure("terminal", None, True)
        assert layer.get_tool_reliability("terminal") >= self.THRESHOLD

    def test_failing_tool_blocked_by_gate(self, layer):
        for _ in range(10):
            layer.execute_and_measure("git_push", None, False)
        assert layer.get_tool_reliability("git_push") < self.THRESHOLD

    def test_unmeasured_tool_uses_prior_for_gate(self, layer):
        # file_write prior 0.95 → passes; web_search prior 0.70 → passes;
        # unknown tool 0.5 → blocked at 0.6 threshold.
        assert layer.get_tool_reliability("file_write") >= self.THRESHOLD
        assert layer.get_tool_reliability("web_search") >= self.THRESHOLD
        assert layer.get_tool_reliability("phantom_tool") < self.THRESHOLD

    def test_gate_consistent_across_save_load(self, tmp_path):
        layer_a = RealityTestingLayer(state_dir=tmp_path)
        for _ in range(8):
            layer_a.execute_and_measure("python_exec", None, True)
        layer_a.save_state()
        layer_b = RealityTestingLayer(state_dir=tmp_path)
        layer_b.load_state()
        assert layer_b.get_tool_reliability("python_exec") >= self.THRESHOLD
        assert layer_b.get_tool_reliability("python_exec") == pytest.approx(
            layer_a.get_tool_reliability("python_exec")
        )


# ======================================================================
# 10. Module helpers
# ======================================================================


class TestHelpers:
    @pytest.mark.parametrize(
        "value,expected",
        [(-1.0, 0.0), (0.0, 0.0), (0.5, 0.5), (1.0, 1.0), (2.0, 1.0), (-100.0, 0.0)],
    )
    def test_clamp01(self, value, expected):
        assert _clamp01(value) == expected
