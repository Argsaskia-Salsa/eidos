"""Tests for Phase 6.4: IRT calibration (prers_service.calibration).

Covers subtasks 6.4.1-6.4.9: IRTcalibrator MML-EM (E-step/M-step/quadrature),
2PL vs 3PL response functions, parameter recovery on synthetic data,
convergence diagnostics, Decision 4 persistence, calibrate_from_sessions,
and the CLI entry point.

Synthetic-data convention: responses are drawn from a known (a, b, c) ground
truth with theta ~ N(0, 1); calibration must recover parameters within the
G3 gate tolerance (10% relative OR 0.15 absolute, whichever is wider).
"""

import json
import math
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from prers_service.calibration import (
    CALIBRATION_VERSION,
    CalibrationFileError,
    CalibrationResult,
    IRTcalibrator,
    PopulationNorms,
    calibrate_from_sessions,
    load_calibration,
    save_calibration,
)
from prers_service.items import A_MAX, A_MIN, B_MAX, B_MIN, C_MAX, C_MIN

# =============================================================================
# Synthetic data helpers
# =============================================================================


def _synthetic_responses(
    true_a: np.ndarray,
    true_b: np.ndarray,
    true_c: np.ndarray,
    n_persons: int,
    model: str,
    seed: int = 42,
) -> np.ndarray:
    """Draw a 0/1 response matrix from known IRT parameters."""
    rng = np.random.default_rng(seed)
    thetas = rng.normal(0.0, 1.0, n_persons)
    n_items = len(true_a)
    matrix = np.zeros((n_persons, n_items))
    for j in range(n_items):
        z = np.clip(true_a[j] * (thetas - true_b[j]), -50.0, 50.0)
        p = 1.0 / (1.0 + np.exp(-z))
        if model == "3PL":
            p = true_c[j] + (1.0 - true_c[j]) * p
        matrix[:, j] = (rng.random(n_persons) < p).astype(float)
    return matrix


def _item_ids(n: int, prefix: str = "item") -> list[str]:
    return [f"{prefix}_{i:02d}" for i in range(n)]


# =============================================================================
# 6.4.4 — IRT response function
# =============================================================================


class TestIRTProbability:
    def test_3pl_formula_at_difficulty(self):
        cal = IRTcalibrator(model="3PL")
        # P(theta=b) = c + (1-c) * 0.5
        assert cal._irt_probability(0.5, 1.2, 0.5, 0.2) == pytest.approx(0.6)

    def test_3pl_asymptotes_bound_by_guessing(self):
        cal = IRTcalibrator(model="3PL")
        # logistic(±10) ≈ 1 ± 4.5e-5, so P lands within 1e-4 of the bounds.
        assert cal._irt_probability(10.0, 1.0, 0.0, 0.2) == pytest.approx(1.0, abs=1e-4)
        assert cal._irt_probability(-10.0, 1.0, 0.0, 0.2) == pytest.approx(0.2, abs=1e-4)

    def test_2pl_ignores_guessing(self):
        cal = IRTcalibrator(model="2PL")
        # c must have no effect: P(theta=b) = 0.5 even with c=0.3
        assert cal._irt_probability(0.0, 1.0, 0.0, 0.3) == pytest.approx(0.5)

    def test_2pl_formula_at_difficulty(self):
        cal = IRTcalibrator(model="2PL")
        # P = 1/(1+exp(-a(theta-b))) at theta-b = ln(3)/a → P = 0.75
        a, b = 1.5, -0.4
        theta = b + math.log(3.0) / a
        assert cal._irt_probability(theta, a, b, 0.0) == pytest.approx(0.75)

    def test_constructor_rejects_unsupported_models(self):
        # Decision 4: calibration schema supports 2PL/3PL only.
        with pytest.raises(ValueError, match="2PL"):
            IRTcalibrator(model="1PL")
        with pytest.raises(ValueError):
            IRTcalibrator(model="pluto")


# =============================================================================
# 6.4.2 — Gauss-Hermite-style quadrature
# =============================================================================


class TestQuadrature:
    def test_grid_spans_theta_range(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=41)
        assert len(cal._theta_points) == 41
        assert cal._theta_points[0] == pytest.approx(-4.0)
        assert cal._theta_points[-1] == pytest.approx(4.0)
        # Uniform spacing.
        diffs = np.diff(cal._theta_points)
        assert np.allclose(diffs, diffs[0])

    def test_weights_are_normalized_normal_density(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=41)
        assert cal._theta_weights.sum() == pytest.approx(1.0)
        assert (cal._theta_weights > 0).all()
        # Normal density: weight at theta=0 is the max, symmetric around 0.
        assert cal._theta_weights.argmax() == 20
        assert cal._theta_weights[10] == pytest.approx(cal._theta_weights[30])

    def test_fewer_points_still_valid(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=5)
        assert len(cal._theta_points) == 5
        assert cal._theta_weights.sum() == pytest.approx(1.0)

    def test_quadrature_accuracy_against_normal_integral(self):
        # ∫ N(0,1)·f(theta) dtheta via quadrature vs scipy-free reference:
        # E[theta] under the prior-weighted grid must be ~0 and
        # E[theta^2] ~ 1 for the discrete normal-density weights.
        cal = IRTcalibrator(model="2PL", quadrature_points=41)
        mean = float(np.sum(cal._theta_weights * cal._theta_points))
        second = float(np.sum(cal._theta_weights * cal._theta_points**2))
        assert mean == pytest.approx(0.0, abs=0.05)
        assert second == pytest.approx(1.0, abs=0.05)


# =============================================================================
# 6.4.2 — E-step: expected sufficient statistics
# =============================================================================


class TestEStep:
    def test_posteriors_are_normalized_distributions(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[1.0, 0.0], [1.0, 1.0], [0.0, 0.0]])
        a = np.array([1.0, 1.0])
        b = np.array([0.0, 0.0])
        c = np.zeros(2)
        post = cal._e_step(matrix, a, b, c)
        assert post.shape == (3, 41)
        assert np.allclose(post.sum(axis=1), 1.0)
        assert (post >= 0).all()

    def test_correct_response_shifts_posterior_up(self):
        cal = IRTcalibrator(model="2PL")
        # Same person, same item: correct vs incorrect responses.
        matrix_correct = np.array([[1.0]])
        matrix_wrong = np.array([[0.0]])
        a, b, c = np.array([1.0]), np.array([0.0]), np.zeros(1)
        post_c = cal._e_step(matrix_correct, a, b, c)[0]
        post_w = cal._e_step(matrix_wrong, a, b, c)[0]
        mean_c = float(np.sum(post_c * cal._theta_points))
        mean_w = float(np.sum(post_w * cal._theta_points))
        assert mean_c > mean_w

    def test_masked_cells_are_ignored(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[1.0, 999.0]])  # second cell must be masked out
        a = np.array([1.0, 1.0])
        b = np.array([0.0, 0.0])
        c = np.zeros(2)
        mask = np.array([[True, False]])
        post_masked = cal._e_step(matrix, a, b, c, mask=mask)[0]
        post_ref = cal._e_step(np.array([[1.0]]), a[:1], b[:1], c[:1])[0]
        assert np.allclose(post_masked, post_ref)

    def test_e_step_on_all_correct_pushes_posterior_high(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.ones((1, 8))  # 8 easy items, all correct
        a = np.ones(8)
        b = np.full(8, -2.0)
        c = np.zeros(8)
        post = cal._e_step(matrix, a, b, c)[0]
        mean_theta = float(np.sum(post * cal._theta_points))
        # Prior mean is 0; eight easy items all correct must shift the
        # posterior clearly upward (mode ≈ 0.5–0.7 under the N(0,1) prior).
        assert mean_theta > 0.5


# =============================================================================
# 6.4.3 — M-step: parameter updates with damping
# =============================================================================


class TestMStep:
    def test_all_correct_lowers_difficulty(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[1.0]])
        a = np.array([1.0])
        b = np.array([0.0])
        c = np.zeros(1)
        post = cal._e_step(matrix, a, b, c)
        new_a, new_b, new_c, norm = cal._m_step(matrix, post, a, b, c)
        assert new_b[0] < b[0]  # everyone passes → item gets easier
        assert norm > 0.0

    def test_all_incorrect_raises_difficulty(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[0.0]])
        a = np.array([1.0])
        b = np.array([0.0])
        c = np.zeros(1)
        post = cal._e_step(matrix, a, b, c)
        new_a, new_b, _new_c, _norm = cal._m_step(matrix, post, a, b, c)
        assert new_b[0] > b[0]  # nobody passes → item gets harder

    def test_m_step_respects_parameter_bounds(self):
        cal = IRTcalibrator(model="2PL")
        # Extreme data: start far outside bounds, one M-step must clamp back.
        matrix = np.array([[1.0]])
        a = np.array([0.01])  # below A_MIN
        b = np.array([0.0])
        c = np.zeros(1)
        post = cal._e_step(matrix, a, b, c)
        new_a, _new_b, _new_c, _norm = cal._m_step(matrix, post, a, b, c)

        assert new_a[0] >= A_MIN

    def test_2pl_m_step_keeps_guessing_zero(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[1.0], [0.0]])
        a = np.array([1.0])
        b = np.array([0.0])
        c = np.zeros(1)
        post = cal._e_step(matrix, a, b, c)
        _new_a, _new_b, new_c, _norm = cal._m_step(matrix, post, a, b, c)
        assert new_c[0] == 0.0

    def test_m_step_change_norm_is_max_abs_change(self):
        cal = IRTcalibrator(model="2PL")
        matrix = np.array([[1.0], [0.0], [1.0]])
        a = np.array([1.0])
        b = np.array([0.0])
        c = np.zeros(1)
        post = cal._e_step(matrix, a, b, c)
        new_a, new_b, new_c, norm = cal._m_step(matrix, post, a, b, c)
        expected = max(
            abs(new_a[0] - a[0]), abs(new_b[0] - b[0]), abs(new_c[0] - c[0])
        )
        assert norm == pytest.approx(expected)


# =============================================================================
# 6.4.1 / 6.4.7 — full MML-EM loop, recovery, diagnostics
# =============================================================================


@pytest.fixture(scope="module")
def three_pl_run():
    """Shared 3PL calibration run for the recovery tests (N=3000 ≈ 3 s).

    Returns ``(result, true_a, true_b, true_c, item_ids, ll_true)`` where
    ``ll_true`` is the marginal log-likelihood of the ground-truth
    parameters on the same response matrix — the optimizer-correctness
    reference for ``test_3pl_converges_monotonically_and_beats_true_log_likelihood``.
    """
    true_a = np.linspace(1.0, 1.6, 8)
    true_b = np.linspace(-0.8, 0.8, 8)
    true_c = np.full(8, 0.2)
    matrix = _synthetic_responses(true_a, true_b, true_c, 3000, "3PL", seed=1)
    item_ids = _item_ids(8)
    person_ids = [f"p{i}" for i in range(3000)]
    cal = IRTcalibrator(model="3PL", max_iterations=150)
    result = cal.calibrate(matrix, item_ids, person_ids)
    ll_true = cal._marginal_log_likelihood(matrix, true_a, true_b, true_c)
    return result, true_a, true_b, true_c, item_ids, ll_true


class TestCalibrateLoop:
    """Full calibration runs on synthetic data with known ground truth."""

    def _run_2pl(self, n_persons: int = 300, n_items: int = 12, seed: int = 7,
                 max_iterations: int = 100, convergence_threshold: float = 1e-4,
                 a_range: tuple[float, float] = (0.6, 1.8),
                 b_range: tuple[float, float] = (-1.5, 1.5)):
        true_a = np.linspace(a_range[0], a_range[1], n_items)
        true_b = np.linspace(b_range[0], b_range[1], n_items)
        true_c = np.zeros(n_items)
        matrix = _synthetic_responses(true_a, true_b, true_c, n_persons, "2PL", seed=seed)
        item_ids = _item_ids(n_items)
        person_ids = [f"p_{i:03d}" for i in range(n_persons)]
        cal = IRTcalibrator(
            model="2PL",
            max_iterations=max_iterations,
            convergence_threshold=convergence_threshold,
        )
        result = cal.calibrate(matrix, item_ids, person_ids)
        return result, true_a, true_b, item_ids, person_ids

    def test_converges_and_reports_model(self):
        result, *_ = self._run_2pl()
        assert isinstance(result, CalibrationResult)
        assert result.model == "2PL"
        assert result.converged
        assert result.n_sessions == 300
        assert set(result.item_parameters) == set(_item_ids(12))

    def test_recovers_2pl_parameters_within_10_percent(self):
        # G3 gate: params recover within 10% (relative OR 0.15 absolute).
        # Design validated across seeds 1..7 (7/7 pass): at N=5000 the
        # sampling error (SE ~ 1/sqrt(N)) leaves headroom for the strict
        # gate — N=300 cannot meet 10% even for a correct estimator,
        # because weakly identified items (small a, extreme b) carry the
        # largest sampling variance.
        result, true_a, true_b, item_ids, _ = self._run_2pl(
            n_persons=5000,
            n_items=8,
            seed=7,
            a_range=(0.9, 1.7),
            b_range=(-1.0, 1.0),
        )
        for i, iid in enumerate(item_ids):
            params = result.item_parameters[iid]
            assert params["a"] == pytest.approx(true_a[i], rel=0.10, abs=0.15)
            assert params["b"] == pytest.approx(true_b[i], rel=0.10, abs=0.15)
            assert params["c"] == 0.0  # 2PL never estimates guessing

    def test_log_likelihood_increases_and_trajectory_recorded(self):
        result, *_ = self._run_2pl()
        traj = result.ll_trajectory
        assert len(traj) == result.iterations
        assert traj[-1] > traj[0]
        for prev, nxt in zip(traj, traj[1:], strict=False):
            assert nxt >= prev - 1e-6  # EM monotonicity (numerical slack)
        assert result.log_likelihood == pytest.approx(traj[-1])

    def test_param_change_norms_recorded_per_iteration(self):
        result, *_ = self._run_2pl()
        assert len(result.param_change_norms) == result.iterations
        assert all(n >= 0.0 for n in result.param_change_norms)
        assert result.max_gradient == pytest.approx(result.param_change_norms[-1])

    def test_3pl_converges_monotonically_and_beats_true_log_likelihood(
        self, three_pl_run
    ):
        result, true_a, true_b, true_c, item_ids, ll_true = three_pl_run
        assert result.converged
        traj = result.ll_trajectory
        for prev, nxt in zip(traj, traj[1:], strict=False):
            assert nxt >= prev - 1e-6  # monotone by backtracking-line-search EM
        # Optimizer correctness: the converged point must score at least as
        # high as the ground truth on the SAME marginal likelihood.
        assert result.log_likelihood >= ll_true - 1e-6
        for iid in item_ids:
            p = result.item_parameters[iid]
            assert A_MIN <= p["a"] <= A_MAX
            assert B_MIN <= p["b"] <= B_MAX
            assert C_MIN <= p["c"] <= C_MAX

    def test_3pl_aggregate_recovery_and_difficulty_rank_correlation(
        self, three_pl_run
    ):
        # Per-item 10% recovery is NOT achievable for 3PL at realistic N:
        # (a, b, c) are weakly identified and the marginal-likelihood ridge
        # is flat — verified against scipy multi-start optimisation, whose
        # global optimum coincides with the EM solution (Δll ≈ 1.0) and sits
        # far from the truth while scoring ~10 ll units ABOVE it. The strict
        # gate therefore applies to 2PL; for 3PL we verify what a consistent
        # estimator must guarantee: aggregate recovery + difficulty-rank
        # preservation (validated across seeds 1..7).
        result, true_a, true_b, true_c, item_ids, _ = three_pl_run
        a_hat = np.array([result.item_parameters[iid]["a"] for iid in item_ids])
        b_hat = np.array([result.item_parameters[iid]["b"] for iid in item_ids])
        c_hat = np.array([result.item_parameters[iid]["c"] for iid in item_ids])
        assert abs(a_hat.mean() - true_a.mean()) <= 0.05
        assert abs(b_hat.mean() - true_b.mean()) <= 0.15
        assert abs(c_hat.mean() - true_c.mean()) <= 0.10
        # Difficulty rank preservation — the property PRERS item selection
        # actually depends on. Per-item ``a`` rank is NOT asserted: it is
        # unstable across seeds (corr 0.02..0.90) for weakly identified 3PL.
        assert np.corrcoef(b_hat, true_b)[0, 1] >= 0.80

    def test_standard_errors_present_and_positive(self):
        result, *_ = self._run_2pl()
        for iid in result.item_parameters:
            se = result.standard_errors[iid]
            assert set(se) == {"se_a", "se_b", "se_c"}
            assert se["se_a"] is not None and se["se_a"] > 0.0
            assert se["se_b"] is not None and se["se_b"] > 0.0
            assert se["se_c"] is None  # 2PL has no guessing parameter

    def test_3pl_standard_errors_include_guessing_key(self):
        true_a = np.ones(6)
        true_b = np.zeros(6)
        true_c = np.full(6, 0.1)
        matrix = _synthetic_responses(true_a, true_b, true_c, 200, "3PL", seed=3)
        item_ids = _item_ids(6)
        person_ids = [f"p{i}" for i in range(200)]
        cal = IRTcalibrator(model="3PL")
        result = cal.calibrate(matrix, item_ids, person_ids)
        for iid in result.item_parameters:
            # Null-tolerant (Decision 4 #3): keys always present, values may be None.
            assert set(result.standard_errors[iid]) == {"se_a", "se_b", "se_c"}

    def test_fit_statistics_present(self):
        result, *_ = self._run_2pl()
        for iid in result.item_parameters:
            fit = result.fit_statistics[iid]
            assert set(fit) == {"infit_mnsq", "outfit_mnsq", "p_value"}
            assert fit["infit_mnsq"] is not None and fit["infit_mnsq"] > 0.0
            assert fit["outfit_mnsq"] is not None and math.isfinite(fit["outfit_mnsq"])
            assert fit["p_value"] is not None and 0.0 <= fit["p_value"] <= 1.0

    def test_ability_estimates_cover_all_persons(self):
        result, _, _, _, person_ids = self._run_2pl(n_persons=50)
        assert set(result.ability_estimates) == set(person_ids)
        for theta in result.ability_estimates.values():
            assert math.isfinite(theta)
            assert -4.0 <= theta <= 4.0  # EAP bounded by the quadrature grid

    def test_n_responses_counts_persons(self):
        result, _, _, item_ids, _ = self._run_2pl(n_persons=40)
        for iid in item_ids:
            assert result.n_responses[iid] == 40

    def test_dimension_coverage_counts(self):
        matrix = _synthetic_responses(np.ones(3), np.zeros(3), np.zeros(3), 20, "2PL", seed=5)
        item_ids = ["i1", "i2", "i3"]
        person_ids = [f"p{i}" for i in range(20)]
        cal = IRTcalibrator(model="2PL", max_iterations=3)
        result = cal.calibrate(
            matrix, item_ids, person_ids,
            dimensions=["PRER-1", "PRER-1", "PRER-7"],
        )
        assert result.dimension_coverage == {"PRER-1": 2, "PRER-7": 1}

    def test_dimension_coverage_empty_without_dimensions(self):
        result, *_ = self._run_2pl(n_persons=20)
        assert result.dimension_coverage == {}

    def test_warm_start_converges_no_slower_than_cold(self):
        # Same validated design as the strict-gate recovery test (N=5000):
        # warm-starting from the truth must reach an equal-or-better optimum
        # in no more iterations than the cold start (verified: 20 vs 33).
        true_a = np.linspace(0.9, 1.7, 8)
        true_b = np.linspace(-1.0, 1.0, 8)
        true_c = np.zeros(8)
        matrix = _synthetic_responses(true_a, true_b, true_c, 5000, "2PL", seed=1)
        item_ids = _item_ids(8)
        person_ids = [f"p{i}" for i in range(5000)]
        initial = {
            iid: {"a": float(true_a[i]), "b": float(true_b[i]), "c": 0.0}
            for i, iid in enumerate(item_ids)
        }
        cold = IRTcalibrator(model="2PL").calibrate(matrix, item_ids, person_ids)
        warm = IRTcalibrator(model="2PL").calibrate(
            matrix, item_ids, person_ids, initial_params=initial
        )
        assert warm.converged and cold.converged
        assert warm.iterations <= cold.iterations
        assert warm.log_likelihood >= cold.log_likelihood - 1e-6

    def test_max_iterations_cap_respected(self):
        result, *_ = self._run_2pl(
            n_persons=100, max_iterations=2, convergence_threshold=0.0
        )
        assert result.iterations == 2
        assert not result.converged

    def test_population_norms(self):
        result, _, _, _, _ = self._run_2pl(n_persons=200)
        norms = result.population_norms
        assert isinstance(norms, PopulationNorms)
        thetas = np.array(list(result.ability_estimates.values()))
        assert norms.mean_theta == pytest.approx(float(thetas.mean()), abs=0.1)
        assert norms.sd_theta > 0.0
        assert norms.reliability is None  # filled by the reliability module
        assert set(norms.sem_at_theta) == {"-2.0", "-1.0", "0.0", "1.0", "2.0"}
        assert all(v > 0.0 for v in norms.sem_at_theta.values())

    def test_hessian_condition_is_positive_finite(self):
        result, *_ = self._run_2pl()
        assert 0.0 < result.hessian_condition < 1e9
        assert math.isfinite(result.hessian_condition)

    def test_created_timestamp_set(self):
        result, *_ = self._run_2pl(n_persons=20)
        assert result.created.tzinfo is not None  # UTC-aware


class TestCalibrateValidation:
    def _small(self):
        matrix = _synthetic_responses(np.ones(3), np.zeros(3), np.zeros(3), 10, "2PL", seed=1)
        return matrix, ["i1", "i2", "i3"], [f"p{i}" for i in range(10)]

    def test_empty_matrix_raises(self):
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(np.zeros((0, 3)), ["i1", "i2", "i3"], [])

    def test_item_count_mismatch_raises(self):
        matrix, _, person_ids = self._small()
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(matrix, ["i1", "i2"], person_ids)

    def test_person_count_mismatch_raises(self):
        matrix, item_ids, _ = self._small()
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(matrix, item_ids, ["p0"])

    def test_duplicate_item_ids_raise(self):
        matrix, _, person_ids = self._small()
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(matrix, ["i1", "i1", "i2"], person_ids)

    def test_dimensions_length_mismatch_raises(self):
        matrix, item_ids, person_ids = self._small()
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(matrix, item_ids, person_ids, dimensions=["PRER-1"])

    def test_mask_shape_mismatch_raises(self):
        matrix, item_ids, person_ids = self._small()
        cal = IRTcalibrator(model="2PL")
        with pytest.raises(ValueError):
            cal.calibrate(matrix, item_ids, person_ids, mask=np.ones((5, 3), dtype=bool))


# =============================================================================
# 6.4.6 — Decision 4 persistence: save_calibration / load_calibration
# =============================================================================


def _make_result() -> CalibrationResult:
    """Hand-built result exercising null-tolerant SEs and fit stats."""
    return CalibrationResult(
        model="2PL",
        item_parameters={
            "i1": {"a": 1.2, "b": -0.3, "c": 0.0},
            "i2": {"a": 0.8, "b": 0.5, "c": 0.0},
        },
        standard_errors={
            "i1": {"se_a": 0.05, "se_b": 0.04, "se_c": None},
            "i2": {"se_a": None, "se_b": None, "se_c": None},
        },
        fit_statistics={
            "i1": {"infit_mnsq": 0.98, "outfit_mnsq": 1.02, "p_value": 0.45},
            "i2": {"infit_mnsq": None, "outfit_mnsq": None, "p_value": None},
        },
        n_responses={"i1": 100, "i2": 99},
        ability_estimates={"s1": 0.5, "s2": -0.2},
        dimension_coverage={"PRER-1": 1, "PRER-7": 1},
        item_dimensions={"i1": "PRER-1", "i2": "PRER-7"},
        population_norms=PopulationNorms(
            mean_theta=0.1,
            sd_theta=1.2,
            reliability=None,
            sem_at_theta={
                "-2.0": 0.5, "-1.0": 0.4, "0.0": 0.3, "1.0": 0.4, "2.0": 0.5,
            },
        ),
        log_likelihood=-1234.5,
        iterations=47,
        converged=True,
        ll_trajectory=[-1300.0, -1250.0, -1234.5],
        param_change_norms=[0.5, 0.1, 0.001],
        max_gradient=0.001,
        hessian_condition=12.3,
        n_sessions=2,
        created=datetime(2026, 12, 17, 10, 30, tzinfo=UTC),
    )


class TestPersistence:
    def test_save_load_roundtrip_preserves_all_persisted_fields(self, tmp_path):
        result = _make_result()
        path = tmp_path / "calibration.json"
        save_calibration(result, path)
        loaded = load_calibration(path)
        # Item parameters roundtrip exactly (JSON float64 repr is exact).
        assert loaded.model == result.model
        assert loaded.item_parameters == result.item_parameters
        assert loaded.standard_errors == result.standard_errors
        assert loaded.fit_statistics == result.fit_statistics
        assert loaded.n_responses == result.n_responses
        assert loaded.dimension_coverage == result.dimension_coverage
        assert loaded.item_dimensions == result.item_dimensions
        assert loaded.population_norms == result.population_norms
        assert loaded.log_likelihood == result.log_likelihood
        assert loaded.iterations == result.iterations
        assert loaded.converged == result.converged
        assert loaded.ll_trajectory == result.ll_trajectory
        assert loaded.param_change_norms == result.param_change_norms
        assert loaded.max_gradient == result.max_gradient
        assert loaded.hessian_condition == result.hessian_condition
        assert loaded.n_sessions == result.n_sessions
        assert loaded.created == result.created
        # ability_estimates are NOT persisted (Decision 4 schema).
        assert loaded.ability_estimates == {}

    def test_schema_shape_matches_decision4(self, tmp_path):
        path = tmp_path / "calibration.json"
        save_calibration(_make_result(), path)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["version"] == CALIBRATION_VERSION == 1
        assert data["model"] == "2PL"
        assert data["n_sessions"] == 2
        assert isinstance(data["created"], str)
        conv = data["convergence"]
        assert {
            "log_likelihood", "iterations", "converged",
            "max_gradient", "hessian_condition",
        } <= set(conv)
        items = data["items"]
        assert set(items) == {"i1", "i2"}
        entry = items["i1"]
        assert {
            "dimension", "a", "b", "c", "se_a", "se_b", "se_c",
            "n_responses", "fit_statistics",
        } <= set(entry)
        assert entry["dimension"] == "PRER-1"
        assert entry["n_responses"] == 100
        assert {"infit_mnsq", "outfit_mnsq", "p_value"} <= set(entry["fit_statistics"])
        assert set(data["dimension_coverage"]) == {"PRER-1", "PRER-7"}
        norms = data["population_norms"]
        assert {"mean_theta", "sd_theta", "reliability", "sem_at_theta"} <= set(norms)
        assert norms["reliability"] is None
        assert set(norms["sem_at_theta"]) == {"-2.0", "-1.0", "0.0", "1.0", "2.0"}

    def test_null_standard_errors_and_fit_stats_survive_roundtrip(self, tmp_path):
        path = tmp_path / "calibration.json"
        save_calibration(_make_result(), path)
        loaded = load_calibration(path)
        assert loaded.standard_errors["i2"]["se_a"] is None
        assert loaded.fit_statistics["i2"]["infit_mnsq"] is None
        assert loaded.standard_errors["i1"]["se_c"] is None

    def test_load_rejects_incompatible_version(self, tmp_path):
        path = tmp_path / "calibration.json"
        path.write_text(json.dumps({"version": 2, "model": "2PL", "items": {}}), encoding="utf-8")
        with pytest.raises(CalibrationFileError, match="version"):
            load_calibration(path)

    def test_load_rejects_missing_version(self, tmp_path):
        path = tmp_path / "calibration.json"
        path.write_text(json.dumps({"model": "2PL"}), encoding="utf-8")
        with pytest.raises(CalibrationFileError, match="version"):
            load_calibration(path)

    def test_load_rejects_malformed_json(self, tmp_path):
        path = tmp_path / "calibration.json"
        path.write_text("{not valid json", encoding="utf-8")
        with pytest.raises(CalibrationFileError):
            load_calibration(path)

    def test_load_rejects_item_without_parameters(self, tmp_path):
        path = tmp_path / "calibration.json"
        path.write_text(json.dumps({
            "version": 1,
            "model": "2PL",
            "items": {"i1": {"dimension": "PRER-1"}},  # no a/b/c
        }), encoding="utf-8")
        with pytest.raises(CalibrationFileError):
            load_calibration(path)

    def test_load_tolerates_missing_optional_keys(self, tmp_path):
        # v1 additive keys (trajectories) may be absent → empty lists.
        path = tmp_path / "calibration.json"
        path.write_text(json.dumps({
            "version": 1,
            "model": "3PL",
            "n_sessions": 5,
            "convergence": {"log_likelihood": -10.0, "iterations": 3,
                            "converged": True, "max_gradient": 0.1,
                            "hessian_condition": 2.0},
            "items": {"i1": {"a": 1.0, "b": 0.0, "c": 0.1}},
        }), encoding="utf-8")
        loaded = load_calibration(path)
        assert loaded.ll_trajectory == []
        assert loaded.param_change_norms == []
        assert loaded.item_parameters == {"i1": {"a": 1.0, "b": 0.0, "c": 0.1}}
        assert loaded.n_sessions == 5

    def test_save_is_atomic_and_leaves_no_temp_files(self, tmp_path):
        path = tmp_path / "calibration.json"
        save_calibration(_make_result(), path)
        save_calibration(_make_result(), path)  # overwrite
        assert sorted(p.name for p in tmp_path.iterdir()) == ["calibration.json"]

    def test_save_creates_parent_directories(self, tmp_path):
        path = tmp_path / "nested" / "dirs" / "calibration.json"
        save_calibration(_make_result(), path)
        assert path.is_file()

    def test_saved_calibration_loads_into_real_run_result_shape(self, tmp_path):
        # A result produced by an actual (tiny) calibration run also
        # roundtrips — guards against hand-built-vs-real field drift.
        rng = np.random.default_rng(5)
        matrix = (rng.random((30, 4)) < 0.6).astype(float)
        ids = ["i1", "i2", "i3", "i4"]
        pids = [f"p{k}" for k in range(30)]
        result = IRTcalibrator(model="2PL", max_iterations=5).calibrate(
            matrix, ids, pids, dimensions=["PRER-1"] * 4
        )
        path = tmp_path / "calibration.json"
        save_calibration(result, path)
        loaded = load_calibration(path)
        assert loaded.item_parameters.keys() == result.item_parameters.keys()
        for iid in ids:
            assert loaded.item_parameters[iid]["a"] == pytest.approx(
                result.item_parameters[iid]["a"]
            )
        assert loaded.dimension_coverage == {"PRER-1": 4}
        assert loaded.item_dimensions["i3"] == "PRER-1"


# =============================================================================
# 6.4.5 — calibrate_from_sessions (duck-typed sessions; no battery import)
# =============================================================================


def _fake_session(session_id: str, responses: list[dict]) -> SimpleNamespace:
    """Duck-typed stand-in for a TestSession (only `.responses` matters)."""
    return SimpleNamespace(session_id=session_id, responses=responses)


class TestCalibrateFromSessions:
    def test_builds_matrix_from_sessions_and_calibrates(self):
        rng = np.random.default_rng(3)
        # Two sessions over the same 5-item battery; scores 0/1.
        s1 = _fake_session("sess-1", [
            {"item_id": f"item_{j:02d}", "score": float(rng.integers(0, 2))}
            for j in range(5)
        ])
        s2 = _fake_session("sess-2", [
            {"item_id": f"item_{j:02d}", "score": float(rng.integers(0, 2))}
            for j in range(5)
        ])
        result = calibrate_from_sessions([s1, s2], model="2PL", max_iterations=5)
        assert isinstance(result, CalibrationResult)
        assert result.n_sessions == 2
        assert set(result.item_parameters) == {f"item_{j:02d}" for j in range(5)}
        assert set(result.ability_estimates) == {"sess-1", "sess-2"}

    def test_missing_cells_are_masked_not_zero_filled(self):
        # sess-2 skips item_02 entirely → its cell must not enter the M-step
        # as a zero response (would bias b upward).
        s1 = _fake_session("sess-1", [
            {"item_id": "item_01", "score": 1.0},
            {"item_id": "item_02", "score": 0.0},
        ])
        s2 = _fake_session("sess-2", [
            {"item_id": "item_01", "score": 0.0},
            # item_02 absent
        ])
        result = calibrate_from_sessions([s1, s2], model="2PL", max_iterations=3)
        assert result.n_responses == {"item_01": 2, "item_02": 1}

    def test_null_score_counts_as_missing(self):
        s1 = _fake_session("sess-1", [
            {"item_id": "item_01", "score": 1.0},
            {"item_id": "item_02", "score": None},
        ])
        result = calibrate_from_sessions([s1], model="2PL", max_iterations=3)
        assert result.n_responses["item_02"] == 0

    def test_dimensions_from_responses_fill_coverage(self):
        s1 = _fake_session("sess-1", [
            {"item_id": "item_01", "score": 1.0, "dimension": "PRER-1"},
            {"item_id": "item_02", "score": 0.0, "dimension": "PRER-7"},
        ])
        result = calibrate_from_sessions([s1], model="2PL", max_iterations=3)
        assert result.dimension_coverage == {"PRER-1": 1, "PRER-7": 1}
        assert result.item_dimensions == {"item_01": "PRER-1", "item_02": "PRER-7"}

    def test_3pl_model_propagates_to_result(self):
        s1 = _fake_session("sess-1", [
            {"item_id": "item_01", "score": 1.0},
            {"item_id": "item_02", "score": 0.0},
        ])
        result = calibrate_from_sessions([s1], model="3PL", max_iterations=3)
        assert result.model == "3PL"

    def test_empty_session_list_raises(self):
        with pytest.raises(ValueError, match="session"):
            calibrate_from_sessions([], model="2PL")

    def test_sessions_without_any_responses_raise(self):
        with pytest.raises(ValueError, match="response"):
            calibrate_from_sessions(
                [_fake_session("sess-1", []), _fake_session("sess-2", [])],
                model="2PL",
            )

    def test_duplicate_item_ids_across_sessions_share_a_column(self):
        s1 = _fake_session("sess-1", [{"item_id": "item_01", "score": 1.0}])
        s2 = _fake_session("sess-2", [{"item_id": "item_01", "score": 0.0}])
        result = calibrate_from_sessions([s1, s2], model="2PL", max_iterations=3)
        assert list(result.item_parameters) == ["item_01"]
        assert result.n_responses["item_01"] == 2


# =============================================================================
# 6.13.8 — guard & error paths (Week 6.5 extension)
# =============================================================================


class TestCalibratorGuards:
    def test_rejects_unsupported_model(self):
        with pytest.raises(ValueError, match="supports"):
            IRTcalibrator(model="1PL")

    def test_rejects_zero_max_iterations(self):
        with pytest.raises(ValueError, match="max_iterations"):
            IRTcalibrator(max_iterations=0)

    def test_rejects_too_few_quadrature_points(self):
        with pytest.raises(ValueError, match="quadrature_points"):
            IRTcalibrator(quadrature_points=2)

    def test_e_step_rejects_non_2d_matrix(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=5)
        with pytest.raises(ValueError, match="2-D"):
            cal._e_step(np.zeros(5), np.ones(3), np.zeros(3), np.zeros(3))

    def test_e_step_empty_matrix_returns_empty_posteriors(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=5)
        posteriors = cal._e_step(
            np.zeros((0, 3)), np.ones(3), np.zeros(3), np.zeros(3)
        )
        assert posteriors.shape == (0, 5)

    def test_marginal_log_likelihood_empty_matrix_is_zero(self):
        cal = IRTcalibrator(model="2PL", quadrature_points=5)
        ll = cal._marginal_log_likelihood(
            np.zeros((0, 3)), np.ones(3), np.zeros(3), np.zeros(3)
        )
        assert ll == 0.0

    def test_calibrate_rejects_non_2d_matrix(self):
        cal = IRTcalibrator(model="2PL", max_iterations=2, quadrature_points=5)
        with pytest.raises(ValueError, match="2-D"):
            cal.calibrate(
                np.zeros(4), ["i1", "i2", "i3", "i4"], ["p1"]
            )

    def test_calibrate_rejects_zero_persons(self):
        cal = IRTcalibrator(model="2PL", max_iterations=2, quadrature_points=5)
        with pytest.raises(ValueError, match="at least one person"):
            cal.calibrate(np.zeros((0, 3)), ["i1", "i2", "i3"], [])


class TestLoadCalibrationErrors:
    def _write(self, tmp_path, payload: str):
        path = tmp_path / "calibration.json"
        path.write_text(payload, encoding="utf-8")
        return path

    def test_non_object_payload_rejected(self, tmp_path):
        path = self._write(tmp_path, "[1, 2, 3]")
        with pytest.raises(CalibrationFileError, match="JSON object"):
            load_calibration(path)

    def test_unsupported_model_rejected(self, tmp_path):
        path = self._write(
            tmp_path,
            json.dumps(
                {"version": CALIBRATION_VERSION, "model": "1PL", "items": {}}
            ),
        )
        with pytest.raises(CalibrationFileError, match="unsupported model"):
            load_calibration(path)

    def test_malformed_items_block_rejected(self, tmp_path):
        path = self._write(
            tmp_path,
            json.dumps(
                {
                    "version": CALIBRATION_VERSION,
                    "model": "3PL",
                    "items": "not-a-dict",
                }
            ),
        )
        with pytest.raises(CalibrationFileError, match="items"):
            load_calibration(path)

    def test_bad_created_timestamp_rejected(self, tmp_path):
        path = self._write(
            tmp_path,
            json.dumps(
                {
                    "version": CALIBRATION_VERSION,
                    "model": "3PL",
                    "items": {"i1": {"a": 1.0, "b": 0.0, "c": 0.0}},
                    "created": "not-a-timestamp",
                }
            ),
        )
        with pytest.raises(CalibrationFileError, match="created"):
            load_calibration(path)


class TestCalibrateFromSessionsEdges:
    def test_responses_without_item_id_are_skipped(self):
        s1 = _fake_session(
            "s1", [{"item_id": "i1", "score": 1.0}, {"score": 0.5}]
        )  # second response names no item → skipped, never zero-filled
        s2 = _fake_session("s2", [{"item_id": "i1", "score": 0.0}])
        result = calibrate_from_sessions([s1, s2], model="2PL", max_iterations=3)
        assert list(result.item_parameters) == ["i1"]
        assert result.n_responses["i1"] == 2
        assert result.n_sessions == 2

    def test_duplicate_session_ids_are_counted_once_per_session(self):
        s1 = _fake_session("same-id", [{"item_id": "i1", "score": 1.0}])
        s2 = _fake_session("same-id", [{"item_id": "i1", "score": 0.0}])
        result = calibrate_from_sessions([s1, s2], model="2PL", max_iterations=3)
        # Both sessions stay in the corpus; the person-id clash is resolved
        # internally (index suffix) without dropping a row.
        assert result.n_sessions == 2
        assert result.n_responses["i1"] == 2
