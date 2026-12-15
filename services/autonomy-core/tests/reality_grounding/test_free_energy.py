"""Phase 4.14 — FreeEnergyMetric variational free energy tests (G3/G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.7 free energy metric in a single
file per repo convention (card t_7cabb98d test target):

* Variational formula — F = error_weight * ε² * precision - entropy
  (surprise + complexity decomposition, entropy_subtract toggle)
* Coupling-grounded computation (coupling_precision / coupling_entropy
  baselines, unknown-coupling fallbacks)
* Prototype stress port — compute_coupling_free_energies (1.2 scaling, 1.0
  cap, affected-subset semantics)
* evaluate_model aggregates (total/mean/min/max, best/worst, acceptance)
* thresholds.yaml config hook (real YAML + stubs, fail-soft per key)
* Builtin defaults drift-checked against thresholds.yaml
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from autonomy_core.config import AutonomyConfig
from autonomy_core.free_energy import (
    DEFAULT_COUPLING_ENTROPY,
    DEFAULT_COUPLING_PRECISION,
    DEFAULT_ENTROPY,
    DEFAULT_ENTROPY_SUBTRACT,
    DEFAULT_ERROR_WEIGHT,
    DEFAULT_PRECISION,
    STRESS_SCALE,
    FreeEnergyMetric,
    FreeEnergyResult,
    ModelEvaluation,
)

CONFIG_DIR = Path(__file__).parents[2] / "config"


# ======================================================================
# HELPERS / FIXTURES
# ======================================================================


@pytest.fixture
def metric() -> FreeEnergyMetric:
    """Config-free metric (constructor defaults only)."""
    return FreeEnergyMetric()


@pytest.fixture
def config() -> AutonomyConfig:
    """AutonomyConfig with the real thresholds.yaml."""
    return AutonomyConfig(thresholds_path=CONFIG_DIR / "thresholds.yaml")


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


def load_real_thresholds() -> dict:
    with (CONFIG_DIR / "thresholds.yaml").open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ======================================================================
# VARIATIONAL FORMULA
# ======================================================================


class TestVariationalFormula:
    def test_default_formula_exact_value(self, metric):
        # F = 0.5 * 0.4^2 * 1.0 - 0.5 = 0.08 - 0.5 = -0.42
        result = metric.compute(error=0.4, precision=1.0, entropy=0.5)
        assert result.surprise == pytest.approx(0.08)
        assert result.complexity == pytest.approx(0.5)
        assert result.free_energy == pytest.approx(-0.42)

    def test_surprise_scales_quadratically_with_error(self, metric):
        small = metric.compute(error=0.2, precision=1.0, entropy=0.0)
        large = metric.compute(error=0.4, precision=1.0, entropy=0.0)
        assert large.surprise == pytest.approx(4.0 * small.surprise)

    def test_surprise_scales_linearly_with_precision(self, metric):
        base = metric.compute(error=0.5, precision=1.0, entropy=0.0)
        doubled = metric.compute(error=0.5, precision=2.0, entropy=0.0)
        assert doubled.surprise == pytest.approx(2.0 * base.surprise)

    def test_custom_error_weight(self):
        metric = FreeEnergyMetric(error_weight=2.0)
        result = metric.compute(error=0.5, precision=1.0, entropy=0.0)
        assert result.surprise == pytest.approx(2.0 * 0.25)

    def test_entropy_subtract_false_keeps_surprise_only(self):
        metric = FreeEnergyMetric(entropy_subtract=False)
        result = metric.compute(error=0.5, precision=1.0, entropy=0.9)
        assert result.complexity == pytest.approx(0.9)  # still reported
        assert result.free_energy == pytest.approx(result.surprise)
        assert result.free_energy > 0.0

    def test_entropy_subtract_default_true(self, metric):
        assert metric.entropy_subtract is DEFAULT_ENTROPY_SUBTRACT is True
        result = metric.compute(error=0.0, precision=1.0, entropy=0.7)
        assert result.free_energy == pytest.approx(-0.7)

    def test_no_coupling_no_entropy_allowance(self, metric):
        # Generic compute without coupling: complexity defaults to 0.0
        result = metric.compute(error=0.4)
        assert result.complexity == 0.0
        assert result.free_energy == pytest.approx(result.surprise)
        assert result.precision == DEFAULT_PRECISION

    def test_monotonicity_error_precision_entropy(self, metric):
        f_low = metric.compute(error=0.2, coupling="strategic_A_W").free_energy
        f_high = metric.compute(error=0.8, coupling="strategic_A_W").free_energy
        assert f_high > f_low  # more error → more free energy

        f_p1 = metric.compute(error=0.5, precision=1.0, entropy=0.0).free_energy
        f_p2 = metric.compute(error=0.5, precision=2.0, entropy=0.0).free_energy
        assert f_p2 > f_p1  # more precision on error → more free energy

        f_entropy = metric.compute(error=0.5, precision=1.0, entropy=0.8).free_energy
        f_flat = metric.compute(error=0.5, precision=1.0, entropy=0.0).free_energy
        assert f_entropy < f_flat  # bigger allowance → lower F

    def test_defaults_exposed(self, metric):
        assert metric.error_weight == DEFAULT_ERROR_WEIGHT == 0.5
        assert DEFAULT_ENTROPY == 0.5
        assert STRESS_SCALE == 1.2


# ======================================================================
# COUPLING-GROUNDED COMPUTATION
# ======================================================================


class TestCouplingLookup:
    def test_coupling_resolves_precision_and_entropy(self, metric):
        # ethical_A_O: precision 2.0, entropy 0.3
        result = metric.compute(error=0.5, coupling="ethical_A_O")
        assert result.precision == pytest.approx(2.0)
        assert result.complexity == pytest.approx(0.3)
        # F = 0.5 * 0.25 * 2.0 - 0.3 = 0.25 - 0.3 = -0.05
        assert result.free_energy == pytest.approx(-0.05)
        assert result.coupling == "ethical_A_O"

    def test_unknown_coupling_fallbacks(self, metric):
        result = metric.compute(error=0.5, coupling="mystery_coupling")
        assert result.precision == DEFAULT_PRECISION == 1.0
        assert result.complexity == DEFAULT_ENTROPY == 0.5
        assert result.free_energy == pytest.approx(0.5 * 0.25 * 1.0 - 0.5)

    def test_explicit_overrides_coupling_lookup(self, metric):
        result = metric.compute(
            error=0.5, precision=3.0, entropy=0.1, coupling="ethical_A_O"
        )
        assert result.precision == pytest.approx(3.0)
        assert result.complexity == pytest.approx(0.1)
        assert result.free_energy == pytest.approx(0.5 * 0.25 * 3.0 - 0.1)

    def test_coupling_names_sorted(self, metric):
        names = metric.coupling_names
        assert names == tuple(sorted(names))
        assert "ethical_A_O" in names
        assert len(names) == len(DEFAULT_COUPLING_PRECISION)

    def test_custom_coupling_map_overrides_default(self):
        metric = FreeEnergyMetric(
            coupling_entropy={"ethical_A_O": 0.9},
        )
        result = metric.compute(error=0.0, coupling="ethical_A_O")
        assert result.complexity == pytest.approx(0.9)
        # other couplings keep defaults
        assert metric.coupling_entropy["strategic_A_W"] == 0.5


# ======================================================================
# STRESS PORT (compute_coupling_free_energies)
# ======================================================================


class TestStressPort:
    def test_zero_stress_yields_negative_entropy(self, metric):
        energies = metric.compute_coupling_free_energies(stress_level=0.0)
        for name, f in energies.items():
            assert f == pytest.approx(-metric.coupling_entropy[name])

    def test_unit_stress_caps_error_at_one(self, metric):
        # pred_error = min(1.0, 1.0 * 1.2) = 1.0
        energies = metric.compute_coupling_free_energies(stress_level=1.0)
        assert energies["ethical_A_O"] == pytest.approx(0.5 * 1.0 * 2.0 - 0.3)
        assert energies["exploratory_A_W"] == pytest.approx(0.5 * 1.0 * 0.5 - 0.7)

    def test_stress_scaled_by_1_2(self, metric):
        energies = metric.compute_coupling_free_energies(stress_level=0.5)
        pred_error = 0.5 * STRESS_SCALE  # 0.6
        expected = 0.5 * pred_error**2 * 1.0 - 0.5  # strategic_A_W
        assert energies["strategic_A_W"] == pytest.approx(expected)

    def test_stress_cap_and_negative_clamp(self, metric):
        capped = metric.compute_coupling_free_energies(stress_level=5.0)
        unit = metric.compute_coupling_free_energies(stress_level=1.0)
        assert capped == pytest.approx(unit)  # error capped at 1.0

        negative = metric.compute_coupling_free_energies(stress_level=-2.0)
        assert all(v == pytest.approx(-metric.coupling_entropy[k]) for k, v in negative.items())

    def test_affected_subset(self, metric):
        energies = metric.compute_coupling_free_energies(
            stress_level=0.5, couplings_affected=["ethical_A_O", "meta_A_W"]
        )
        assert set(energies) == {"ethical_A_O", "meta_A_W"}

    def test_unknown_affected_name_uses_fallback(self, metric):
        energies = metric.compute_coupling_free_energies(
            stress_level=1.0, couplings_affected=["ghost"]
        )
        assert energies["ghost"] == pytest.approx(0.5 * 1.0 * 1.0 - 0.5)

    def test_empty_affected_uses_all_couplings(self, metric):
        # prototype falsy semantics: empty list → all known couplings
        energies = metric.compute_coupling_free_energies(
            stress_level=0.0, couplings_affected=[]
        )
        assert len(energies) == len(metric.coupling_names)

    def test_all_couplings_scored_by_default(self, metric):
        energies = metric.compute_coupling_free_energies(stress_level=0.3)
        assert set(energies) == set(metric.coupling_names)


# ======================================================================
# MODEL EVALUATION
# ======================================================================


class TestEvaluateModel:
    def test_aggregates_exact(self, metric):
        evaluation = metric.evaluate_model(
            {"ethical_A_O": 0.5, "exploratory_A_W": 0.2}
        )
        # ethical: 0.5*0.25*2.0 - 0.3 = -0.05
        # exploratory: 0.5*0.04*0.5 - 0.7 = -0.69
        assert evaluation.per_coupling["ethical_A_O"].free_energy == pytest.approx(-0.05)
        assert evaluation.per_coupling["exploratory_A_W"].free_energy == pytest.approx(-0.69)
        assert evaluation.total_free_energy == pytest.approx(-0.74)
        assert evaluation.mean_free_energy == pytest.approx(-0.37)
        assert evaluation.worst_coupling == "ethical_A_O"  # higher F = worse
        assert evaluation.best_coupling == "exploratory_A_W"
        assert evaluation.n_couplings == 2

    def test_acceptance_threshold(self, metric):
        errors = {"ethical_A_O": 0.5, "exploratory_A_W": 0.2}
        ok = metric.evaluate_model(errors, acceptance_threshold=-0.3)
        assert ok.acceptable is True  # mean -0.37 <= -0.3
        bad = metric.evaluate_model(errors, acceptance_threshold=-0.4)
        assert bad.acceptable is False

    def test_empty_model(self, metric):
        evaluation = metric.evaluate_model({})
        assert evaluation.n_couplings == 0
        assert evaluation.total_free_energy == 0.0
        assert evaluation.best_coupling is None
        assert evaluation.worst_coupling is None
        assert evaluation.acceptable is None

    def test_acceptable_none_without_threshold(self, metric):
        evaluation = metric.evaluate_model({"ethical_A_O": 0.5})
        assert evaluation.acceptable is None

    def test_tie_breaks_alphabetical(self, metric):
        # identical errors on two couplings with identical baselines
        evaluation = metric.evaluate_model({"b_coupling": 0.5, "a_coupling": 0.5})
        # ties resolve to the first name alphabetically for both ends
        assert evaluation.best_coupling == "a_coupling"
        assert evaluation.worst_coupling == "a_coupling"


# ======================================================================
# THRESHOLDS.YAML CONFIG HOOK
# ======================================================================


class TestConfigHook:
    def test_builtin_defaults_match_thresholds_yaml(self):
        """Drift guard: module defaults must mirror thresholds.yaml."""
        thresholds = load_real_thresholds()
        assert thresholds["coupling_precision"] == DEFAULT_COUPLING_PRECISION
        assert thresholds["coupling_entropy"] == DEFAULT_COUPLING_ENTROPY
        assert thresholds["free_energy"]["error_weight"] == DEFAULT_ERROR_WEIGHT
        assert thresholds["free_energy"]["entropy_subtract"] == DEFAULT_ENTROPY_SUBTRACT

    def test_real_config_applies_free_energy_section(self, config):
        metric = FreeEnergyMetric(config=config)
        assert metric.error_weight == 0.5
        assert metric.entropy_subtract is True
        assert metric.coupling_precision["ethical_A_O"] == 2.0
        assert metric.coupling_entropy["exploratory_A_W"] == 0.7
        assert metric.config_warnings == []

    def test_stub_config_overrides(self):
        stub = StubConfig(
            {
                "free_energy": {"error_weight": 1.0, "entropy_subtract": False},
                "coupling_entropy": {"ethical_A_O": 0.9},
            }
        )
        metric = FreeEnergyMetric(config=stub)
        assert metric.error_weight == 1.0
        assert metric.entropy_subtract is False
        assert metric.coupling_entropy["ethical_A_O"] == 0.9
        # untouched keys keep defaults
        assert metric.coupling_entropy["meta_A_W"] == 0.6

    def test_invalid_error_weight_warns_and_keeps_default(self):
        stub = StubConfig({"free_energy": {"error_weight": -1.0}})
        metric = FreeEnergyMetric(config=stub)
        assert metric.error_weight == DEFAULT_ERROR_WEIGHT
        assert any("error_weight" in w for w in metric.config_warnings)

    def test_invalid_entropy_subtract_warns(self):
        stub = StubConfig({"free_energy": {"entropy_subtract": "yes"}})
        metric = FreeEnergyMetric(config=stub)
        assert metric.entropy_subtract is True
        assert any("entropy_subtract" in w for w in metric.config_warnings)

    def test_invalid_coupling_entry_warns(self):
        stub = StubConfig({"coupling_precision": {"ethical_A_O": -2.0, "meta_A_W": 1.1}})
        metric = FreeEnergyMetric(config=stub)
        assert metric.coupling_precision["ethical_A_O"] == 2.0  # default kept
        assert metric.coupling_precision["meta_A_W"] == 1.1  # valid applied
        assert any("coupling_precision.ethical_A_O" in w for w in metric.config_warnings)

    def test_non_mapping_section_warns(self):
        stub = StubConfig({"free_energy": [1, 2, 3]})
        metric = FreeEnergyMetric(config=stub)
        assert metric.error_weight == DEFAULT_ERROR_WEIGHT
        assert any("free_energy section invalid" in w for w in metric.config_warnings)

    def test_config_load_failure_fail_soft(self):
        metric = FreeEnergyMetric(config=RaisingConfig())
        assert metric.error_weight == DEFAULT_ERROR_WEIGHT
        assert "thresholds load failed; using defaults" in metric.config_warnings

    def test_config_none_uses_defaults(self):
        metric = FreeEnergyMetric(config=None)
        assert metric.error_weight == DEFAULT_ERROR_WEIGHT
        assert metric.config_warnings == []


# ======================================================================
# VALIDATION & SERIALIZATION
# ======================================================================


class TestValidation:
    def test_error_weight_must_be_positive(self):
        with pytest.raises(ValueError):
            FreeEnergyMetric(error_weight=0.0)
        with pytest.raises(ValueError):
            FreeEnergyMetric(error_weight=-0.5)
        with pytest.raises(ValueError):
            FreeEnergyMetric(error_weight="high")

    def test_error_must_be_numeric(self, metric):
        with pytest.raises(ValueError):
            metric.compute(error="0.5")
        with pytest.raises(ValueError):
            metric.compute(error=True)  # bool rejected

    def test_precision_and_entropy_non_negative(self, metric):
        with pytest.raises(ValueError):
            metric.compute(error=0.5, precision=-1.0)
        with pytest.raises(ValueError):
            metric.compute(error=0.5, entropy=-0.1)

    def test_coupling_maps_validated(self):
        with pytest.raises(ValueError):
            FreeEnergyMetric(coupling_precision={"a": -1.0})
        with pytest.raises(ValueError):
            FreeEnergyMetric(coupling_entropy=42)

    def test_stress_level_validated(self, metric):
        with pytest.raises(ValueError):
            metric.compute_coupling_free_energies(stress_level="high")

    def test_couplings_affected_validated(self, metric):
        with pytest.raises(ValueError):
            metric.compute_coupling_free_energies(0.5, couplings_affected=[1, 2])
        with pytest.raises(ValueError):
            metric.compute_coupling_free_energies(0.5, couplings_affected=42)

    def test_evaluate_model_inputs_validated(self, metric):
        with pytest.raises(ValueError):
            metric.evaluate_model("not-a-mapping")
        with pytest.raises(ValueError):
            metric.evaluate_model({"ethical_A_O": "high"})
        with pytest.raises(ValueError):
            metric.evaluate_model({1: 0.5})  # non-string key
        with pytest.raises(ValueError):
            metric.evaluate_model({"ethical_A_O": 0.5}, acceptance_threshold="x")

    def test_result_to_dict_json_safe(self, metric):
        result = metric.compute(error=0.5, coupling="ethical_A_O")
        payload = json.loads(json.dumps(result.to_dict()))
        assert payload["free_energy"] == pytest.approx(result.free_energy)
        assert payload["coupling"] == "ethical_A_O"

    def test_evaluation_to_dict_json_safe(self, metric):
        evaluation = metric.evaluate_model({"ethical_A_O": 0.5})
        payload = json.loads(json.dumps(evaluation.to_dict()))
        assert payload["n_couplings"] == 1
        assert payload["best_coupling"] == "ethical_A_O"

    def test_result_types(self, metric):
        result = metric.compute(error=0.5, coupling="ethical_A_O")
        assert isinstance(result, FreeEnergyResult)
        assert isinstance(metric.evaluate_model({}), ModelEvaluation)
