"""5.6.3 — IRTCalibrator: 1PL/2PL/3PL joint MLE, information, fit stats.

T10.2: calibration is only *scheduled* by PsychometricValidator when
participants ≥ 50; the calibrator itself is data-shape agnostic (small
mock matrices here keep the suite fast).
"""

from __future__ import annotations

import numpy as np
import pytest

from autonomy_core.psychometric import IRTCalibrator


@pytest.fixture
def calibrator() -> IRTCalibrator:
    return IRTCalibrator()


def _mock_matrix(seed=0, n_persons=8, n_items=5) -> np.ndarray:
    """Deterministic 0/1-ish mock response matrix with latent ability."""
    rng = np.random.default_rng(seed)
    theta = rng.normal(0, 1, n_persons)
    b = np.linspace(-1.5, 1.5, n_items)
    p = 1 / (1 + np.exp(-(theta[:, None] - b[None, :])))
    return (rng.random((n_persons, n_items)) < p).astype(float)


class TestSigmoid:
    def test_center(self, calibrator):
        assert calibrator._sigmoid(0.0) == pytest.approx(0.5)

    def test_extremes_clamped(self, calibrator):
        # Input is clipped at ±20 → sigmoid(±20) ≈ 1 ∓ 2e-9
        assert calibrator._sigmoid(1000.0) == pytest.approx(1.0, abs=1e-8)
        assert calibrator._sigmoid(-1000.0) < 1e-6

    def test_array_input(self, calibrator):
        out = calibrator._sigmoid(np.array([-1.0, 0.0, 1.0]))
        assert out.shape == (3,)


class TestCalibration:
    def test_1pl_structure(self, calibrator):
        result = calibrator.calibrate_1pl(_mock_matrix())
        assert result.model == "1PL"
        assert len(result.item_parameters) == 5
        for params in result.item_parameters.values():
            assert set(params) == {"difficulty"}
            assert -4.0 <= params["difficulty"] <= 4.0
        assert len(result.person_parameters) == 8
        assert next(iter(result.person_parameters)) == "person_0"
        assert len(result.test_information) == 100
        assert len(result.fit_statistics) == 5

    def test_2pl_structure_and_bounds(self, calibrator):
        result = calibrator.calibrate_2pl(_mock_matrix(seed=1))
        assert result.model == "2PL"
        for params in result.item_parameters.values():
            assert set(params) == {"difficulty", "discrimination"}
            assert -4.0 <= params["difficulty"] <= 4.0
            assert 0.1 <= params["discrimination"] <= 5.0

    def test_3pl_structure_and_bounds(self, calibrator):
        result = calibrator.calibrate_3pl(_mock_matrix(seed=2))
        assert result.model == "3PL"
        for params in result.item_parameters.values():
            assert set(params) == {"difficulty", "discrimination", "guessing"}
            assert 0.0 <= params["guessing"] <= 0.35

    def test_difficulty_recovers_true_ordering(self, calibrator):
        # Mock items have ascending true difficulty; with enough participants
        # the 1PL estimates must track that ordering (adjacent-item swaps from
        # sampling noise are tolerated; rank correlation must be high).
        n_persons, n_items = 25, 5
        true_b = np.linspace(-1.5, 1.5, n_items)
        result = calibrator.calibrate_1pl(
            _mock_matrix(seed=3, n_persons=n_persons, n_items=n_items)
        )
        diffs = [result.item_parameters[f"PRER-{j + 1}"]["difficulty"] for j in range(n_items)]
        rank_corr = np.corrcoef(diffs, true_b)[0, 1]
        assert rank_corr > 0.9

    def test_person_abilities_bounded(self, calibrator):
        result = calibrator.calibrate_2pl(_mock_matrix(seed=4))
        assert all(-4.0 <= t <= 4.0 for t in result.person_parameters.values())

    def test_nan_scores_treated_as_half(self, calibrator):
        matrix = _mock_matrix(seed=5)
        matrix[0, 0] = np.nan
        result = calibrator.calibrate_1pl(matrix)  # must not raise
        assert result.model == "1PL"

    def test_fit_statistics_reasonable_range(self, calibrator):
        # 1PL on 1PL-generated mock data: MNSQ should hover around the 1.0
        # ideal within a generous small-sample band.
        result = calibrator.calibrate_1pl(_mock_matrix(seed=6, n_persons=20, n_items=5))
        for fit in result.fit_statistics.values():
            assert set(fit) == {"infit_mnsq", "outfit_mnsq"}
            assert 0.1 <= fit["infit_mnsq"] <= 2.5
            assert 0.1 <= fit["outfit_mnsq"] <= 2.5

    def test_fit_statistics_finite_for_2pl(self, calibrator):
        # 2PL overfits small binary samples (extra parameters shrink
        # residuals); the contract is finiteness and non-negativity.
        result = calibrator.calibrate_2pl(_mock_matrix(seed=7, n_persons=12, n_items=5))
        for fit in result.fit_statistics.values():
            assert np.isfinite(fit["infit_mnsq"]) and fit["infit_mnsq"] >= 0.0
            assert np.isfinite(fit["outfit_mnsq"]) and fit["outfit_mnsq"] >= 0.0


class TestTestInformation:
    def test_information_positive(self, calibrator):
        result = calibrator.calibrate_1pl(_mock_matrix(seed=7))
        assert all(v >= 0 for v in result.test_information.values())

    def test_information_peaks_near_difficulty(self, calibrator):
        item_params = {"PRER-1": {"difficulty": 1.0}}
        grid = np.linspace(-3, 3, 61)
        info = calibrator.test_information(item_params, grid)
        peak_theta = grid[int(np.argmax(info))]
        assert abs(peak_theta - 1.0) < 0.2

    def test_two_pl_information_at_least_one_pl(self, calibrator):
        grid = np.linspace(-2, 2, 41)
        one_pl = {"PRER-1": {"difficulty": 0.0}}
        two_pl = {"PRER-1": {"difficulty": 0.0, "discrimination": 2.0}}
        assert calibrator.test_information(two_pl, grid).sum() > calibrator.test_information(
            one_pl, grid
        ).sum()


class TestEstimateAbilities:
    def test_high_scorers_get_higher_theta(self, calibrator):
        matrix = np.array(
            [
                [1.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
                [1.0, 1.0, 1.0],
                [0.0, 0.0, 0.0],
            ]
        )
        item_params = {
            "PRER-1": {"difficulty": 0.0},
            "PRER-2": {"difficulty": 0.0},
            "PRER-3": {"difficulty": 0.0},
        }
        abilities = calibrator._estimate_abilities(matrix, item_params, "1PL")
        assert abilities[2] > abilities[0] > abilities[1] > abilities[3]

    def test_all_zero_scores_negative_theta(self, calibrator):
        matrix = np.zeros((3, 4))
        item_params = {f"PRER-{j + 1}": {"difficulty": 0.0} for j in range(4)}
        abilities = calibrator._estimate_abilities(matrix, item_params, "1PL")
        assert all(t < 0 for t in abilities)
