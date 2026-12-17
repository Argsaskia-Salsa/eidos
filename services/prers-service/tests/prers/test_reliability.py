"""Unit tests for ``prers_service.reliability`` — Phase 6 Week 6.5 (6.5.1–6.5.10).

Covers the CTT/IRA reliability suite ported from coupling-architecture and
rebased on the canonical 11-dimension PRERS scheme (Decision 1):

- Cronbach α with bootstrap confidence intervals (6.5.2)
- McDonald ω, hierarchical first-principal-component form (6.5.3)
- Standard Error of Measurement (6.5.4)
- item-total correlations corrected for item/total overlap (6.5.5)
- DIF: Mantel-Haenszel + logistic regression (6.5.6)
- test-retest ICC(2,1), two-way random effects (6.5.7)
- per-dimension α/ω (6.5.8)

Port guards inherited from autonomy-core ``psychometric.py``: zero-variance
and degenerate-input guards, correlation-matrix sanitisation, α clamped to
[0, 1], LinAlgError → 0.0.
"""

from __future__ import annotations

import numpy as np
import pytest

from prers_service.reliability import ReliabilityAnalyzer, ReliabilityResult
from prers_service.scoring import ScoredResponse


def _resp(
    item_id: str,
    agent_id: str,
    score: float,
    dimension: str = "PRER-1",
) -> ScoredResponse:
    """Minimal scored response; ``passed`` is irrelevant for reliability."""
    return ScoredResponse(
        item_id=item_id,
        agent_id=agent_id,
        dimension=dimension,
        raw_response=score,
        score=score,
        passed=score >= 0.6,
    )


def _matrix_responses(
    scores: list[list[float]],
    agents: list[str] | None = None,
    items: list[str] | None = None,
    dimension: str = "PRER-1",
) -> list[ScoredResponse]:
    """Flatten a persons×items score matrix into ScoredResponse objects."""
    n_agents = len(scores)
    n_items = len(scores[0]) if scores else 0
    agents = agents or [f"a{i}" for i in range(n_agents)]
    items = items or [f"i{j}" for j in range(n_items)]
    return [
        _resp(items[j], agents[i], scores[i][j], dimension)
        for i in range(n_agents)
        for j in range(n_items)
    ]


# Hand-computed reference matrix (binary, 4 persons × 3 items):
#   a1: 1 1 1   a2: 1 1 0   a3: 0 1 0   a4: 0 0 0
# item means 0.5/0.75/0.25 → Σσ²ᵢ = 0.625; totals [3,2,1,0] → σ²_total = 1.25
# α = (3/2)(1 − 0.625/1.25) = 0.75 exactly; SEM = sd(t, ddof=1)·√(1−α)
#   = √(5/3)·0.5 ≈ 0.6455.
REFERENCE_SCORES = [[1.0, 1.0, 1.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]
REFERENCE_ALPHA = 0.75


# =============================================================================
# 6.5.1 / 6.5.2 — Cronbach α on known data + degenerate guards
# =============================================================================


class TestCronbachAlpha:
    def test_alpha_on_hand_computed_matrix(self):
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses(REFERENCE_SCORES, items=["i1", "i2", "i3"])
        )
        assert isinstance(result, ReliabilityResult)
        assert result.cronbach_alpha == pytest.approx(REFERENCE_ALPHA, abs=1e-9)

    def test_alpha_is_one_for_identical_items(self):
        # Perfectly redundant items: Σσ²ᵢ = kσ², σ²_total = k²σ² → α = 1.
        scores = [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.cronbach_alpha == pytest.approx(1.0, abs=1e-9)

    def test_alpha_clamped_at_zero_for_negatively_correlated_items(self):
        # Alternating items are perfectly negatively related → α = −3 before
        # the autonomy-core clamp to [0, 1].
        scores = [[1.0, 0.0, 1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 1.0], [0.0, 1.0, 0.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.cronbach_alpha == 0.0

    def test_empty_input_returns_zero_result(self):
        result = ReliabilityAnalyzer().analyze([])
        assert result.cronbach_alpha == 0.0
        assert result.standard_error_measurement == 0.0
        assert result.item_total_correlations == {}

    def test_single_person_is_degenerate(self):
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses([[1.0, 0.0, 1.0]], agents=["a0"])
        )
        assert result.cronbach_alpha == 0.0

    def test_single_item_is_degenerate(self):
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses([[1.0], [0.0], [1.0]], items=["i0"])
        )
        assert result.cronbach_alpha == 0.0

    def test_all_constant_scores_return_one(self):
        # autonomy-core port guard: zero item AND zero total variance → α=1.0.
        scores = [[1.0, 1.0], [1.0, 1.0], [1.0, 1.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.cronbach_alpha == pytest.approx(1.0)

    def test_error_responses_are_excluded(self):
        responses = _matrix_responses(REFERENCE_SCORES, items=["i1", "i2", "i3"])
        for r in responses[:3]:
            r.error = "scoring failed"
        result = ReliabilityAnalyzer().analyze(responses)
        # a1's three responses all errored → agent dropped (complete-case);
        # remaining matrix [[1,1,0],[0,1,0],[0,0,0]] has α = 1.5·(1 − (4/9)/(2/3))
        # = 0.5 exactly.
        assert result.cronbach_alpha == pytest.approx(0.5, abs=1e-9)


# =============================================================================
# 6.5.4 — Standard Error of Measurement
# =============================================================================


class TestStandardErrorMeasurement:
    def test_sem_matches_total_score_sd_formula(self):
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses(REFERENCE_SCORES, items=["i1", "i2", "i3"])
        )
        totals = np.array([3.0, 2.0, 1.0, 0.0])
        expected = float(totals.std(ddof=1) * np.sqrt(1.0 - REFERENCE_ALPHA))
        assert result.standard_error_measurement == pytest.approx(expected, abs=1e-9)

    def test_sem_is_zero_when_alpha_is_one(self):
        scores = [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.standard_error_measurement == pytest.approx(0.0, abs=1e-9)

    def test_sem_degenerate_zero(self):
        result = ReliabilityAnalyzer().analyze([])
        assert result.standard_error_measurement == 0.0


# =============================================================================
# 6.5.5 — item-total correlations (corrected for overlap)
# =============================================================================


class TestItemTotalCorrelations:
    def test_item_total_correlations_on_reference_matrix(self):
        items = ["i1", "i2", "i3"]
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses(REFERENCE_SCORES, items=items)
        )
        scores = np.array(REFERENCE_SCORES)
        totals = scores.sum(axis=1)
        expected = {}
        for j, iid in enumerate(items):
            item = scores[:, j]
            rest = totals - item  # corrected: exclude the item from the total
            expected[iid] = float(np.corrcoef(item, rest)[0, 1])
        assert result.item_total_correlations == pytest.approx(expected, abs=1e-9)

    def test_item_total_correlations_keyed_by_item_id(self):
        items = ["prer1_obj_001", "prer1_obj_002", "prer1_obj_003"]
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses(REFERENCE_SCORES, items=items)
        )
        assert set(result.item_total_correlations) == set(items)

    def test_item_total_correlations_empty_when_degenerate(self):
        result = ReliabilityAnalyzer().analyze([])
        assert result.item_total_correlations == {}


# =============================================================================
# 6.5.2 — bootstrap confidence interval for α
# =============================================================================


# 20 agents × 5 items with a deterministic latent split (even agents high,
# odd low) plus one cycling item flip per agent — a non-degenerate matrix
# whose bootstrap α distribution concentrates around the point estimate.
def _noisy_scores() -> list[list[float]]:
    base_hi = [1.0, 1.0, 1.0, 1.0, 0.0]
    base_lo = [0.0, 0.0, 0.0, 0.0, 1.0]
    scores: list[list[float]] = []
    for i in range(20):
        row = list(base_hi if i % 2 == 0 else base_lo)
        row[(i * 2) % 5] = 1.0 - row[(i * 2) % 5]
        scores.append(row)
    return scores


class TestBootstrapAlphaCI:
    def test_ci_brackets_the_point_estimate(self):
        analyzer = ReliabilityAnalyzer(bootstrap_samples=200, seed=42)
        result = analyzer.analyze(_matrix_responses(_noisy_scores()))
        assert result.alpha_ci is not None
        low, high = result.alpha_ci
        assert low <= result.cronbach_alpha <= high
        assert low <= high

    def test_ci_is_reproducible_under_the_same_seed(self):
        responses = _matrix_responses(_noisy_scores())
        ci_a = ReliabilityAnalyzer(bootstrap_samples=100, seed=7).analyze(responses).alpha_ci
        ci_b = ReliabilityAnalyzer(bootstrap_samples=100, seed=7).analyze(responses).alpha_ci
        assert ci_a == ci_b

    def test_ci_none_when_bootstrap_disabled(self):
        result = ReliabilityAnalyzer(bootstrap_samples=0).analyze(
            _matrix_responses(REFERENCE_SCORES)
        )
        assert result.alpha_ci is None

    def test_ci_none_when_degenerate(self):
        result = ReliabilityAnalyzer(bootstrap_samples=50, seed=1).analyze([])
        assert result.alpha_ci is None


# =============================================================================
# 6.5.3 — McDonald ω (hierarchical, first principal component)
# =============================================================================


class TestMcdonaldOmega:
    def test_omega_is_one_for_identical_items(self):
        # Two perfectly correlated items: loadings (1, 1), ω = 4/4 = 1.
        scores = [[1.0, 1.0], [0.0, 0.0], [1.0, 1.0], [1.0, 1.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.mcdonald_omega == pytest.approx(1.0, abs=1e-9)

    def test_omega_matches_independent_eigendecomposition(self):
        items = ["i1", "i2", "i3"]
        result = ReliabilityAnalyzer().analyze(
            _matrix_responses(REFERENCE_SCORES, items=items)
        )
        matrix = np.array(REFERENCE_SCORES)
        corr = np.corrcoef(matrix, rowvar=False)
        corr = (corr + corr.T) / 2.0
        np.fill_diagonal(corr, 1.0)
        eigenvalues, eigenvectors = np.linalg.eigh(corr)
        loadings = eigenvectors[:, -1] * np.sqrt(eigenvalues[-1])
        expected = float(loadings.sum() ** 2 / (loadings.sum() ** 2 + np.sum(1.0 - loadings**2)))
        assert result.mcdonald_omega == pytest.approx(expected, abs=1e-9)

    def test_omega_is_at_least_alpha(self):
        # Mathematical property: ω ≥ α for any matrix (first-PC form).
        result = ReliabilityAnalyzer().analyze(_matrix_responses(_noisy_scores()))
        assert result.mcdonald_omega >= result.cronbach_alpha - 1e-9

    def test_omega_degenerate_for_two_persons(self):
        # autonomy-core guard: ω requires ≥ 3 participants.
        scores = [[1.0, 0.0], [0.0, 1.0]]
        result = ReliabilityAnalyzer().analyze(_matrix_responses(scores))
        assert result.mcdonald_omega == 0.0

    def test_omega_zero_for_empty_input(self):
        result = ReliabilityAnalyzer().analyze([])
        assert result.mcdonald_omega == 0.0


# =============================================================================
# 6.5.8 — per-dimension α/ω
# =============================================================================


class TestPerDimensionReliability:
    def test_dimension_alphas_split_by_canonical_dimension(self):
        # PRER-1 carries the reference matrix (α = 0.75); PRER-2 carries
        # identical items (α = 1.0).
        responses = _matrix_responses(
            REFERENCE_SCORES, items=["p1r1", "p1r2", "p1r3"], dimension="PRER-1"
        ) + _matrix_responses(
            [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]],
            items=["p2r1", "p2r2", "p2r3"],
            dimension="PRER-2",
        )
        result = ReliabilityAnalyzer().analyze(responses)
        assert result.dimension_alphas["PRER-1"] == pytest.approx(REFERENCE_ALPHA, abs=1e-9)
        assert result.dimension_alphas["PRER-2"] == pytest.approx(1.0, abs=1e-9)

    def test_dimension_omegas_keys_match_alphas(self):
        responses = _matrix_responses(
            REFERENCE_SCORES, items=["p1r1", "p1r2", "p1r3"], dimension="PRER-1"
        ) + _matrix_responses(
            [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]],
            items=["p2r1", "p2r2", "p2r3"],
            dimension="PRER-2",
        )
        result = ReliabilityAnalyzer().analyze(responses)
        assert set(result.dimension_omegas) == set(result.dimension_alphas)
        assert result.dimension_omegas["PRER-2"] == pytest.approx(1.0, abs=1e-9)

    def test_dimension_filter_affects_overall_only(self):
        responses = _matrix_responses(
            REFERENCE_SCORES, items=["p1r1", "p1r2", "p1r3"], dimension="PRER-1"
        ) + _matrix_responses(
            [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]],
            items=["p2r1", "p2r2", "p2r3"],
            dimension="PRER-2",
        )
        result = ReliabilityAnalyzer().analyze(responses, dimension="PRER-1")
        # Overall metrics restricted to PRER-1 …
        assert result.cronbach_alpha == pytest.approx(REFERENCE_ALPHA, abs=1e-9)
        # … while per-dimension maps still cover every present dimension.
        assert set(result.dimension_alphas) == {"PRER-1", "PRER-2"}

    def test_dimension_with_single_item_is_zero(self):
        responses = _matrix_responses(
            REFERENCE_SCORES, items=["p1r1", "p1r2", "p1r3"], dimension="PRER-1"
        ) + _matrix_responses([[1.0], [0.0], [1.0]], items=["p2r1"], dimension="PRER-2")
        result = ReliabilityAnalyzer().analyze(responses)
        assert result.dimension_alphas["PRER-2"] == 0.0
        assert result.dimension_omegas["PRER-2"] == 0.0

    def test_dimensions_in_canonical_order(self):
        responses = _matrix_responses(
            REFERENCE_SCORES, items=["p2r1", "p2r2", "p2r3"], dimension="PRER-2"
        ) + _matrix_responses(
            REFERENCE_SCORES, items=["p1r1", "p1r2", "p1r3"], dimension="PRER-1"
        )
        result = ReliabilityAnalyzer().analyze(responses)
        # Canonical PRER-1..PRER-11 order (Decision 1), not first-appearance.
        assert list(result.dimension_alphas) == ["PRER-1", "PRER-2"]

    def test_per_dimension_maps_empty_for_empty_input(self):
        result = ReliabilityAnalyzer().analyze([])
        assert result.dimension_alphas == {}
        assert result.dimension_omegas == {}


# =============================================================================
# 6.5.6 — DIF: Mantel-Haenszel + logistic regression
# =============================================================================


def _dif_responses(
    advantage: float = 1.5,
    n_per_group: int = 80,
    n_items: int = 4,
    seed: int = 42,
) -> list[ScoredResponse]:
    """Two groups × n items from a 2PL-ish simulation.

    ``advantage > 0`` makes item 1 easier for the focal group (classic
    UNIFORM DIF): its probability uses ``theta − b + advantage`` instead of
    ``theta − b``. All other items are pure noise with no group difference.

    Defaults are a STRONG simulated DIF (1.5 logits) with n=80/group and
    seed=42 — chosen by a power probe because (a) matching on the total
    score attenuates MH when the DIF item contributes to that total (only
    4 items here), and (b) small-n logistic fits can hit separation and
    produce runaway |β|. The null variant (advantage=0, seed=3) was
    probe-verified to flag nothing in either method.
    """
    rng = np.random.default_rng(seed)
    responses: list[ScoredResponse] = []
    for group, boost in (("ref", 0.0), ("focal", advantage)):
        for i in range(n_per_group):
            theta = float(rng.normal(0.0, 1.0))
            for j in range(n_items):
                b = -0.5 + 0.5 * j
                shift = boost if (group == "focal" and j == 0) else 0.0
                p = 1.0 / (1.0 + np.exp(-(theta - b + shift)))
                score = 1.0 if rng.random() < p else 0.0
                responses.append(
                    _resp(f"i{j + 1}", f"{group}_{i}", score, dimension="PRER-1")
                )
    return responses


def _group_map(responses: list[ScoredResponse]) -> dict[str, str]:
    """agent_id → group label derived from the simulation naming."""
    return {r.agent_id: ("ref" if r.agent_id.startswith("ref") else "focal") for r in responses}


class TestMantelHaenszelDIF:
    def test_mh_detects_the_advantaged_item(self):
        responses = _dif_responses()
        g1, g2, item_ids = _group_matrices(responses)
        dif = ReliabilityAnalyzer().mantel_haenszel_dif(g1, g2, item_ids)
        assert dif["i1"].is_significant
        assert dif["i1"].p_value < 0.05
        assert dif["i1"].effect_size > 0.43  # ETS classification threshold

    def test_mh_flags_nothing_when_groups_are_equal(self):
        responses = _dif_responses(advantage=0.0, seed=3)
        g1, g2, item_ids = _group_matrices(responses)
        dif = ReliabilityAnalyzer().mantel_haenszel_dif(g1, g2, item_ids)
        assert all(not r.is_significant for r in dif.values())
        assert all(r.dif_type == "none" for r in dif.values())

    def test_mh_requires_matching_item_counts(self):
        with pytest.raises(ValueError, match="same number of items"):
            ReliabilityAnalyzer().mantel_haenszel_dif(
                np.zeros((5, 3)), np.zeros((5, 2)), ["a", "b", "c"]
            )


class TestLogisticDIF:
    def test_logistic_detects_the_advantaged_item(self):
        responses = _dif_responses()
        g1, g2, item_ids = _group_matrices(responses)
        dif = ReliabilityAnalyzer().logistic_dif(g1, g2, item_ids)
        assert dif["i1"].is_significant
        assert dif["i1"].dif_type in ("uniform", "non-uniform")

    def test_logistic_flags_nothing_when_groups_are_equal(self):
        responses = _dif_responses(advantage=0.0, seed=3)
        g1, g2, item_ids = _group_matrices(responses)
        dif = ReliabilityAnalyzer().logistic_dif(g1, g2, item_ids)
        assert all(not r.is_significant for r in dif.values())


class TestDIFIntegration:
    def test_analyze_populates_dif_results_when_groups_given(self):
        responses = _dif_responses()
        result = ReliabilityAnalyzer().analyze(responses, groups=_group_map(responses))
        assert result.dif_results is not None
        assert set(result.dif_results) == {"i1", "i2", "i3", "i4"}
        assert result.dif_results["i1"].is_significant

    def test_analyze_dif_results_none_without_groups(self):
        result = ReliabilityAnalyzer().analyze(_dif_responses())
        assert result.dif_results is None

    def test_dif_requires_exactly_two_groups(self):
        responses = _dif_responses()
        groups = _group_map(responses)
        groups["ref_0"] = "third"
        with pytest.raises(ValueError, match="exactly two groups"):
            ReliabilityAnalyzer().analyze(responses, groups=groups)

    def test_dif_result_fields_are_typed(self):
        responses = _dif_responses()
        result = ReliabilityAnalyzer().analyze(responses, groups=_group_map(responses))
        assert result.dif_results is not None
        dif = result.dif_results["i1"]
        assert isinstance(dif.item_id, str)
        assert dif.dif_type in ("uniform", "non-uniform", "none")
        assert isinstance(dif.effect_size, float)
        assert isinstance(dif.p_value, float)
        assert isinstance(dif.is_significant, bool)


def _group_matrices(
    responses: list[ScoredResponse],
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Split responses into reference/focal complete-case matrices (test helper)."""
    groups = _group_map(responses)
    g1, g2, item_ids = ReliabilityAnalyzer.build_group_matrices(responses, groups, None)
    return g1, g2, item_ids


# =============================================================================
# 6.5.7 — test-retest reliability, ICC(2,1) two-way random effects
# =============================================================================


def _retest_pair(
    seed: int = 5,
    n_agents: int = 20,
    n_items: int = 8,
    independent: bool = False,
) -> tuple[list[ScoredResponse], list[ScoredResponse]]:
    """Two administrations drawn from a stable (or independent) latent trait.

    ``independent=False`` reuses the SAME thetas across administrations
    (test-retest of a stable trait: item-level resampling noise only);
    ``independent=True`` draws fresh thetas (no stability to detect).
    """
    rng = np.random.default_rng(seed)
    thetas = rng.normal(0.0, 1.0, n_agents)
    thetas2 = rng.normal(0.0, 1.0, n_agents) if independent else thetas
    items = [f"i{j + 1}" for j in range(n_items)]
    bs = np.linspace(-1.0, 1.0, n_items)
    t1: list[ScoredResponse] = []
    t2: list[ScoredResponse] = []
    for i in range(n_agents):
        for j in range(n_items):
            p1 = 1.0 / (1.0 + np.exp(-(thetas[i] - bs[j])))
            p2 = 1.0 / (1.0 + np.exp(-(thetas2[i] - bs[j])))
            s1 = 1.0 if rng.random() < p1 else 0.0
            s2 = 1.0 if rng.random() < p2 else 0.0
            t1.append(_resp(items[j], f"a{i}", s1))
            t2.append(_resp(items[j], f"a{i}", s2))
    return t1, t2


class TestRetestICC:
    def test_perfect_retest_is_one(self):
        t1, _ = _retest_pair()
        icc = ReliabilityAnalyzer().test_retest_icc(t1, t1)
        assert icc == pytest.approx(1.0, abs=1e-9)

    def test_stable_trait_gives_high_icc(self):
        # 16 items: probe-verified stable-trait ICC ≈ 0.81 on the seed=5
        # stream (shorter binaries carry too much resampling noise:
        # k=8 → 0.44, k=12 → 0.66).
        t1, t2 = _retest_pair(independent=False, n_items=16)
        assert ReliabilityAnalyzer().test_retest_icc(t1, t2) > 0.7

    def test_independent_administrations_give_low_icc(self):
        t1, t2 = _retest_pair(independent=True)
        assert ReliabilityAnalyzer().test_retest_icc(t1, t2) < 0.3

    def test_agents_matched_by_id_only(self):
        t1, t2 = _retest_pair(n_agents=10)
        t2_partial = [r for r in t2 if r.agent_id not in ("a5", "a6")]
        icc = ReliabilityAnalyzer().test_retest_icc(t1, t2_partial)
        assert 0.0 <= icc <= 1.0

    def test_no_overlap_is_degenerate(self):
        t1, _ = _retest_pair(n_agents=5)
        t2 = [_resp(r.item_id, f"other_{r.agent_id}", r.score) for r in t1]
        assert ReliabilityAnalyzer().test_retest_icc(t1, t2) == 0.0

    def test_dimension_filter_applies_to_totals(self):
        t1, t2 = _retest_pair(n_items=16)
        # PRER-2 has no data in these responses → degenerate 0.0 …
        assert ReliabilityAnalyzer().test_retest_icc(t1, t2, dimension="PRER-2") == 0.0
        # … PRER-1 carries everything.
        assert ReliabilityAnalyzer().test_retest_icc(t1, t2, dimension="PRER-1") > 0.7


# =============================================================================
# 6.13.8 — direct guard & matrix-builder paths (Week 6.5 extension)
# =============================================================================


class TestReliabilityGuardPaths:
    def test_alpha_degenerate_shapes_return_zero_directly(self):
        # k < 2 or n < 2 → 0.0 at the statistic level (the analyze()
        # pre-guard would never reach these calls).
        assert ReliabilityAnalyzer._cronbach_alpha(np.zeros((5, 1))) == 0.0
        assert ReliabilityAnalyzer._cronbach_alpha(np.zeros((1, 5))) == 0.0

    def test_bootstrap_ci_none_when_every_resample_degenerate(self):
        analyzer = ReliabilityAnalyzer(bootstrap_samples=5, seed=7)
        # n = 1: every resample is a single row → no statistic ever forms.
        assert analyzer._bootstrap_alpha_ci(np.zeros((1, 4))) is None

    def test_omega_degenerate_shapes_return_zero_directly(self):
        assert ReliabilityAnalyzer._mcdonald_omega(np.zeros((2, 4))) == 0.0
        assert ReliabilityAnalyzer._mcdonald_omega(np.zeros((4, 1))) == 0.0

    def test_group_matrices_skip_error_responses(self):
        responses = [
            _resp("i1", "a1", 1.0),
            _resp("i2", "a1", 0.0),
            ScoredResponse(
                item_id="i1",
                agent_id="a2",
                dimension="PRER-1",
                raw_response=None,
                score=0.0,
                passed=False,
                error="boom",
            ),
            _resp("i2", "a2", 1.0),
        ]
        groups = {"a1": "ref", "a2": "focal"}
        g1, g2, item_ids = ReliabilityAnalyzer.build_group_matrices(
            responses, groups
        )
        assert item_ids == ["i1", "i2"]
        # a2's errored i1 cell drops it from the complete-case focal matrix.
        assert g1.shape == (1, 2)
        assert g2.shape == (0, 2)

    def test_group_matrices_dimension_filter(self):
        responses = [
            _resp("i1", "a1", 1.0, dimension="PRER-1"),
            _resp("i1", "a1", 1.0, dimension="PRER-2"),
            _resp("i1", "a2", 0.0, dimension="PRER-1"),
            _resp("i1", "a2", 0.0, dimension="PRER-2"),
        ]
        groups = {"a1": "ref", "a2": "focal"}
        g1, g2, item_ids = ReliabilityAnalyzer.build_group_matrices(
            responses, groups, dimension="PRER-2"
        )
        # Only the PRER-2 administrations contribute → single column.
        assert item_ids == ["i1"]
        assert g1.shape == (1, 1)
        assert g2.shape == (1, 1)

    def test_mantel_haenszel_rejects_mismatched_item_counts(self):
        g1 = np.zeros((3, 2))
        g2 = np.zeros((3, 3))
        with pytest.raises(ValueError, match="same number of items"):
            ReliabilityAnalyzer.mantel_haenszel_dif(g1, g2, ["i1", "i2"])

    def test_logistic_dif_rejects_mismatched_item_counts(self):
        g1 = np.zeros((3, 2))
        g2 = np.zeros((3, 3))
        with pytest.raises(ValueError, match="same number of items"):
            ReliabilityAnalyzer.logistic_dif(g1, g2, ["i1", "i2"])

    def test_mantel_haenszel_constant_totals_yield_none_verdicts(self):
        # Identical total scores → fewer than 3 percentile strata → every
        # item degrades to an explicit "none" verdict, never fabricated.
        g1 = np.tile(np.array([1.0, 0.0, 1.0]), (4, 1))
        g2 = np.tile(np.array([1.0, 0.0, 1.0]), (4, 1))
        results = ReliabilityAnalyzer.mantel_haenszel_dif(
            g1, g2, ["i1", "i2", "i3"]
        )
        assert len(results) == 3
        for verdict in results.values():
            assert verdict.dif_type == "none"
            assert verdict.effect_size == 0.0
            assert verdict.p_value == 1.0
            assert not verdict.is_significant

    def test_agent_totals_skip_error_responses(self):
        responses = [
            _resp("i1", "a1", 1.0),
            _resp("i2", "a1", 1.0),
            ScoredResponse(
                item_id="i3",
                agent_id="a1",
                dimension="PRER-1",
                raw_response=None,
                score=9.9,
                passed=True,
                error="boom",
            ),
        ]
        totals = ReliabilityAnalyzer._agent_totals(responses, None)
        assert totals == {"a1": 2.0}  # the errored 9.9 is excluded

    def test_icc_degenerate_shapes_return_zero(self):
        assert ReliabilityAnalyzer._icc_2_1(np.zeros((1, 5))) == 0.0
        assert ReliabilityAnalyzer._icc_2_1(np.zeros((5, 1))) == 0.0
