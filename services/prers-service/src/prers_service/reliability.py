"""Classical/IRT reliability suite for PRERS administrations (Phase 6.5).

Ported from coupling-architecture ``prers/reliability.py`` and rebased on
the canonical 11-dimension scheme (Decision 1). Numerical guards are
inherited from autonomy-core ``psychometric.py`` (T10): zero-variance and
degenerate-input guards, correlation-matrix sanitisation, α clamped to
[0, 1], ``LinAlgError`` → 0.0.

Scope of this module revision (TDD slices):

- 6.5.1  ``ReliabilityAnalyzer`` with the CTT core suite
- 6.5.2  Cronbach α (bootstrap CI arrives with the ω slice)
- 6.5.4  Standard Error of Measurement
- 6.5.5  item-total correlations corrected for item/total overlap
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

import numpy as np
from eidos_shared.types import PRERS_DIMENSIONS
from scipy import stats  # type: ignore[import-untyped]
from scipy.optimize import minimize  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from prers_service.scoring import ScoredResponse

__all__ = ["DIFResult", "ReliabilityAnalyzer", "ReliabilityResult"]


def _sigmoid(logits: np.ndarray) -> np.ndarray:
    clipped: np.ndarray = np.clip(logits, -20.0, 20.0)
    probs: np.ndarray = 1.0 / (1.0 + np.exp(-clipped))
    bounded: np.ndarray = np.clip(probs, 1e-10, 1.0 - 1e-10)
    return bounded


def _binary_log_likelihood(responses: np.ndarray, logits: np.ndarray) -> float:
    """Graded-support binomial log-likelihood ``Σ s·log P + (1−s)·log(1−P)``."""
    probs = _sigmoid(logits)
    return float(np.sum(responses * np.log(probs) + (1.0 - responses) * np.log(1.0 - probs)))


def _fit_logistic_dif_item(
    responses: np.ndarray,
    total_std: np.ndarray,
    groups: np.ndarray,
) -> tuple[float, float, float, float]:
    """Full / no-uniform / no-nonuniform logistic fits for ONE item.

    Model (Zieky's logistic DIF): ``logit(P) = β0 + β1·total_std + β2·group
    + β3·total_std·group``. Returns ``(beta2, beta3, lr_uniform,
    lr_nonuniform)`` — likelihood-ratio statistics (df=1) of the full model
    against each reduced model.
    """

    def neg_full(p: np.ndarray) -> float:
        logits = p[0] + p[1] * total_std + p[2] * groups + p[3] * total_std * groups
        return -_binary_log_likelihood(responses, logits)

    def neg_no_uniform(p: np.ndarray) -> float:
        # p = [β0, β1, β3] — the uniform (group) term is removed.
        logits = p[0] + p[1] * total_std + p[2] * total_std * groups
        return -_binary_log_likelihood(responses, logits)

    def neg_no_nonuniform(p: np.ndarray) -> float:
        logits = p[0] + p[1] * total_std + p[2] * groups
        return -_binary_log_likelihood(responses, logits)

    res_full = minimize(neg_full, [0.0, 1.0, 0.0, 0.0], method="BFGS")
    res_uniform = minimize(neg_no_uniform, [0.0, 1.0, 0.0], method="BFGS")
    res_nonuniform = minimize(neg_no_nonuniform, [0.0, 1.0, 0.0], method="BFGS")
    ll_full = -float(res_full.fun)
    lr_uniform = 2.0 * (ll_full + float(res_uniform.fun))
    lr_nonuniform = 2.0 * (ll_full + float(res_nonuniform.fun))
    return float(res_full.x[2]), float(res_full.x[3]), lr_uniform, lr_nonuniform


@dataclass
class ReliabilityResult:
    """Reliability metrics for one PRERS administration (or dimension split).

    Degenerate inputs (fewer than 2 complete agents or 2 items) yield the
    all-zero result rather than raising — reliability is advisory, and the
    G1 §7 rule requires CTT to always produce a value. ``alpha_ci`` stays
    ``None`` when the bootstrap is disabled or the input is degenerate
    (null-tolerant, Decision 4 #3).
    """

    cronbach_alpha: float = 0.0
    alpha_ci: tuple[float, float] | None = None
    mcdonald_omega: float = 0.0
    standard_error_measurement: float = 0.0
    item_total_correlations: dict[str, float] = field(default_factory=dict)
    dimension_alphas: dict[str, float] = field(default_factory=dict)
    dimension_omegas: dict[str, float] = field(default_factory=dict)
    dif_results: dict[str, DIFResult] | None = None


@dataclass
class DIFResult:
    """Per-item differential item functioning verdict (6.5.6).

    ``dif_type`` ∈ {"uniform", "non-uniform", "none"}. Significance rules
    (autonomy-core ports): logistic p < 0.05 with |effect size| > 0.1
    (|β2| uniform, |β3| non-uniform); Mantel-Haenszel p < 0.05 with
    |D-DIF| > 0.43 (ETS classification).
    """

    item_id: str
    dif_type: str
    effect_size: float
    p_value: float
    is_significant: bool


class ReliabilityAnalyzer:
    """Classical test theory reliability suite (6.5.1).

    ``analyze`` drops responses carrying an ``error``, optionally filters to
    one canonical dimension, groups responses by agent (the last response to
    an item wins), and builds a **complete-case** persons×items score matrix:
    agents missing any administered cell are excluded from the statistics.

    ``bootstrap_samples`` controls the α confidence interval (6.5.2);
    ``seed`` makes it reproducible. ``bootstrap_samples <= 0`` disables it.
    """

    def __init__(self, bootstrap_samples: int = 1000, seed: int | None = None) -> None:
        self.bootstrap_samples = int(bootstrap_samples)
        self.seed = seed

    def analyze(
        self,
        responses: Sequence[ScoredResponse],
        dimension: str | None = None,
        groups: Mapping[str, str] | None = None,
    ) -> ReliabilityResult:
        """Reliability for one administration (``dimension`` narrows the split).

        ``groups`` (agent_id → label, exactly two labels) additionally
        produces per-item DIF verdicts in ``dif_results`` (6.5.6).
        """
        matrix, item_ids = self._build_score_matrix(responses, dimension)
        if matrix.shape[0] < 2 or matrix.shape[1] < 2:
            return ReliabilityResult()

        alpha = self._cronbach_alpha(matrix)
        totals = matrix.sum(axis=1)
        sem = float(totals.std(ddof=1) * math.sqrt(max(1.0 - alpha, 0.0)))
        dimension_alphas, dimension_omegas = self._per_dimension(responses)
        dif_results: dict[str, DIFResult] | None = None
        if groups is not None:
            g1, g2, dif_item_ids = self.build_group_matrices(responses, groups, dimension)
            dif_results = self._combined_dif(g1, g2, dif_item_ids)
        return ReliabilityResult(
            cronbach_alpha=alpha,
            alpha_ci=self._bootstrap_alpha_ci(matrix),
            mcdonald_omega=self._mcdonald_omega(matrix),
            standard_error_measurement=sem,
            item_total_correlations=self._item_total_correlations(matrix, item_ids),
            dimension_alphas=dimension_alphas,
            dimension_omegas=dimension_omegas,
            dif_results=dif_results,
        )

    # ------------------------------------------------------------------
    # Matrix construction
    # ------------------------------------------------------------------

    @staticmethod
    def _build_score_matrix(
        responses: Sequence[ScoredResponse],
        dimension: str | None,
    ) -> tuple[np.ndarray, list[str]]:
        """Complete-case persons×items matrix; items keep first-appearance order."""
        agents: dict[str, int] = {}
        items: dict[str, int] = {}
        cells: dict[tuple[int, int], float] = {}
        for r in responses:
            if r.error:
                continue
            if dimension is not None and r.dimension != dimension:
                continue
            row = agents.setdefault(r.agent_id, len(agents))
            col = items.setdefault(r.item_id, len(items))
            cells[(row, col)] = float(r.score)  # last response wins

        matrix = np.full((len(agents), len(items)), np.nan)
        for (row, col), score in cells.items():
            matrix[row, col] = score

        complete_rows = [i for i in range(matrix.shape[0]) if not np.isnan(matrix[i]).any()]
        if not complete_rows:
            return np.zeros((0, len(items))), list(items)
        return matrix[complete_rows], list(items)

    # ------------------------------------------------------------------
    # 6.5.2 — Cronbach α
    # ------------------------------------------------------------------

    @staticmethod
    def _cronbach_alpha(matrix: np.ndarray) -> float:
        """``α = (k/(k−1))·(1 − Σσ²ᵢ/σ²_total)``, clamped to [0, 1].

        autonomy-core port guard: when every item AND the total have zero
        variance the statistic is the degenerate 1.0; a zero-variance total
        with varying items (impossible for valid matrices, guarded anyway)
        returns 0.0.
        """
        k = matrix.shape[1]
        if k < 2 or matrix.shape[0] < 2:
            return 0.0
        sum_item_vars = float(matrix.var(axis=0).sum())
        total_var = float(matrix.sum(axis=1).var())
        if sum_item_vars == 0.0 and total_var == 0.0:
            return 1.0
        if total_var == 0.0:
            return 0.0
        alpha = (k / (k - 1.0)) * (1.0 - sum_item_vars / total_var)
        return float(min(max(alpha, 0.0), 1.0))

    # ------------------------------------------------------------------
    # 6.5.2 — bootstrap confidence interval for α
    # ------------------------------------------------------------------

    def _bootstrap_alpha_ci(self, matrix: np.ndarray) -> tuple[float, float] | None:
        """Percentile bootstrap CI (2.5/97.5) over agent resamples.

        ``None`` when disabled (``bootstrap_samples <= 0``) or when no
        resample yields a statistic. Seeded via ``self.seed`` for
        reproducibility.
        """
        if self.bootstrap_samples <= 0:
            return None
        rng = np.random.default_rng(self.seed)
        n = matrix.shape[0]
        alphas: list[float] = []
        for _ in range(self.bootstrap_samples):
            resample = matrix[rng.integers(0, n, n)]
            if resample.shape[0] < 2 or resample.shape[1] < 2:
                continue
            alphas.append(self._cronbach_alpha(resample))
        if not alphas:
            return None
        low, high = np.percentile(alphas, [2.5, 97.5])
        return float(low), float(high)

    # ------------------------------------------------------------------
    # 6.5.3 — McDonald ω (hierarchical, first principal component)
    # ------------------------------------------------------------------

    @staticmethod
    def _mcdonald_omega(matrix: np.ndarray) -> float:
        """ω from the first principal component of the item correlation matrix.

        autonomy-core T10 form: loadings = first eigenvector × √(eigenvalue),
        ``ω = (Σλ)² / ((Σλ)² + Σ(1−λ²))``. The correlation matrix is
        sanitised (finite fill, symmetrised, unit diagonal) and
        ``LinAlgError`` degrades to 0.0. Requires ≥ 3 persons (guard).
        """
        if matrix.shape[0] < 3 or matrix.shape[1] < 2:
            return 0.0
        with np.errstate(invalid="ignore", divide="ignore"):
            corr = np.corrcoef(matrix, rowvar=False)
        corr = np.nan_to_num(np.asarray(corr, dtype=float), nan=0.0)
        corr = (corr + corr.T) / 2.0
        np.fill_diagonal(corr, 1.0)
        try:
            eigenvalues, eigenvectors = np.linalg.eigh(corr)
        except np.linalg.LinAlgError:  # pragma: no cover — symmetric input
            return 0.0
        top = float(eigenvalues[-1])
        if top <= 0.0:
            return 0.0
        loadings = eigenvectors[:, -1] * math.sqrt(top)
        sum_loadings = float(loadings.sum())
        denominator = sum_loadings**2 + float(np.sum(1.0 - loadings**2))
        if denominator <= 0.0:
            return 0.0
        omega = sum_loadings**2 / denominator
        return float(min(max(omega, 0.0), 1.0))

    # ------------------------------------------------------------------
    # 6.5.8 — per-dimension α/ω
    # ------------------------------------------------------------------

    @staticmethod
    def _per_dimension(
        responses: Sequence[ScoredResponse],
    ) -> tuple[dict[str, float], dict[str, float]]:
        """α/ω per canonical dimension present in ``responses``.

        Keys keep canonical PRER-1..PRER-11 order (Decision 1), not
        first-appearance order. Non-canonical/empty dimension labels are
        skipped; dimensions with < 2 complete agents or < 2 items degrade
        to 0.0. The ``dimension`` filter of :meth:`analyze` narrows only
        the OVERALL metrics — these maps always cover every present
        dimension.
        """
        present = {r.dimension for r in responses if not r.error and r.dimension}
        alphas: dict[str, float] = {}
        omegas: dict[str, float] = {}
        for dim in PRERS_DIMENSIONS:
            if dim not in present:
                continue
            matrix, _ = ReliabilityAnalyzer._build_score_matrix(responses, dim)
            if matrix.shape[0] >= 2 and matrix.shape[1] >= 2:
                alphas[dim] = ReliabilityAnalyzer._cronbach_alpha(matrix)
                omegas[dim] = ReliabilityAnalyzer._mcdonald_omega(matrix)
            else:
                alphas[dim] = 0.0
                omegas[dim] = 0.0
        return alphas, omegas

    # ------------------------------------------------------------------
    # 6.5.6 — DIF: Mantel-Haenszel + logistic regression
    # ------------------------------------------------------------------

    @staticmethod
    def build_group_matrices(
        responses: Sequence[ScoredResponse],
        groups: Mapping[str, str],
        dimension: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray, list[str]]:
        """Reference/focal complete-case score matrices over the union item set.

        ``groups`` maps agent_id → group label; exactly two distinct labels
        are required (``ValueError`` otherwise). Agents without a label are
        ignored. Items keep first-appearance order; each group's matrix
        drops agents missing any administered cell (complete-case), so the
        two matrices share columns but may have different row counts.
        """
        labels: list[str] = []
        for group_label in groups.values():
            if group_label not in labels:
                labels.append(group_label)
            if len(labels) > 2:
                break
        if len(labels) != 2:
            raise ValueError(
                f"DIF requires exactly two groups, got {len(labels)}: {sorted(set(groups.values()))}"
            )

        item_order: dict[str, int] = {}
        per_group: dict[str, dict[str, dict[str, float]]] = {labels[0]: {}, labels[1]: {}}
        for r in responses:
            if r.error:
                continue
            if dimension is not None and r.dimension != dimension:
                continue
            label = groups.get(r.agent_id)
            if label is None:
                continue
            item_order.setdefault(r.item_id, len(item_order))
            per_group[label].setdefault(r.agent_id, {})[r.item_id] = float(r.score)

        item_ids = list(item_order)
        matrices: list[np.ndarray] = []
        for label in labels:
            rows = [
                [item_scores[iid] for iid in item_ids]
                for item_scores in per_group[label].values()
                if len(item_scores) == len(item_ids)
            ]
            matrices.append(
                np.array(rows, dtype=float) if rows else np.zeros((0, len(item_ids)))
            )
        return matrices[0], matrices[1], item_ids

    @staticmethod
    def mantel_haenszel_dif(
        g1: np.ndarray, g2: np.ndarray, item_ids: list[str]
    ) -> dict[str, DIFResult]:
        """Mantel-Haenszel DIF over total-score strata (autonomy-core port).

        11 percentile bins of the pooled total score define the strata
        (open upper edge — the highest-total agents fall out of every
        stratum, faithful to the ported source); per item the MH
        numerator/denominator accumulate over strata where both groups are
        present and item scores are non-degenerate. Effect size is the
        |log odds ratio| (MH D-DIF); significance: p < 0.05 and
        |D-DIF| > 0.43 (ETS classification).
        """
        if g1.shape[1] != g2.shape[1]:
            raise ValueError("Groups must have same number of items")
        results: dict[str, DIFResult] = {}
        total1 = g1.sum(axis=1)
        total2 = g2.sum(axis=1)
        all_totals = np.concatenate([total1, total2])
        bins = np.unique(np.percentile(all_totals, np.linspace(0, 100, 11)))
        for j, item_id in enumerate(item_ids):
            if len(bins) < 3:
                # Not enough total-score variability for MH stratification.
                results[item_id] = DIFResult(
                    item_id=item_id, dif_type="none", effect_size=0.0,
                    p_value=1.0, is_significant=False,
                )
                continue
            numerator = 0.0
            denominator = 0.0
            for k in range(len(bins) - 1):
                mask1 = (total1 >= bins[k]) & (total1 < bins[k + 1])
                mask2 = (total2 >= bins[k]) & (total2 < bins[k + 1])
                n1k = int(mask1.sum())
                n2k = int(mask2.sum())
                if n1k == 0 or n2k == 0:
                    continue
                r1k = float(g1[mask1, j].sum())
                r2k = float(g2[mask2, j].sum())
                nk = n1k + n2k
                rk = r1k + r2k
                if nk == 0 or rk == 0.0 or rk == float(nk):
                    continue
                e1k = n1k * rk / nk
                v1k = (n1k * n2k * rk * (nk - rk)) / (nk * nk * (nk - 1)) if nk > 1 else 0.0
                if v1k > 0:
                    numerator += r1k - e1k
                    denominator += v1k
            if denominator > 0:
                chi2 = numerator**2 / denominator
                p_value = 1.0 - float(stats.chi2.cdf(chi2, df=1))
                effect_size = abs(numerator / denominator)  # |log odds ratio|
            else:
                p_value = 1.0
                effect_size = 0.0
            is_significant = bool(p_value < 0.05 and effect_size > 0.43)
            results[item_id] = DIFResult(
                item_id=item_id,
                dif_type="uniform" if is_significant else "none",
                effect_size=float(effect_size),
                p_value=float(p_value),
                is_significant=is_significant,
            )
        return results

    @staticmethod
    def logistic_dif(
        g1: np.ndarray, g2: np.ndarray, item_ids: list[str]
    ) -> dict[str, DIFResult]:
        """Zieky logistic-regression DIF (uniform + non-uniform), ported.

        Per item: full model vs no-uniform / no-nonuniform reduced models
        with likelihood-ratio tests (df=1). Significant: p < 0.05 and
        |effect size| > 0.1 (|β2| uniform, |β3| non-uniform). When both
        components are significant the item is classified non-uniform
        (the more complex form).
        """
        if g1.shape[1] != g2.shape[1]:
            raise ValueError("Groups must have same number of items")
        all_scores = np.vstack([g1, g2])
        totals = all_scores.sum(axis=1)
        groups = np.hstack([np.zeros(g1.shape[0]), np.ones(g2.shape[0])])
        total_std = (totals - totals.mean()) / (totals.std() + 1e-6)
        results: dict[str, DIFResult] = {}
        for j, item_id in enumerate(item_ids):
            beta2, beta3, lr_uniform, lr_nonuniform = _fit_logistic_dif_item(
                all_scores[:, j], total_std, groups
            )
            p_uniform = 1.0 - float(stats.chi2.cdf(lr_uniform, df=1)) if lr_uniform > 0 else 1.0
            p_nonuniform = (
                1.0 - float(stats.chi2.cdf(lr_nonuniform, df=1)) if lr_nonuniform > 0 else 1.0
            )
            has_uniform = p_uniform < 0.05
            has_nonuniform = p_nonuniform < 0.05
            if has_uniform and has_nonuniform:
                dif_type = "non-uniform"  # both present; non-uniform is more complex
                p_value = min(p_uniform, p_nonuniform)
            elif has_uniform:
                dif_type = "uniform"
                p_value = p_uniform
            elif has_nonuniform:
                dif_type = "non-uniform"
                p_value = p_nonuniform
            else:
                dif_type = "none"
                p_value = min(p_uniform, p_nonuniform)
            if dif_type == "uniform":
                effect_size = abs(beta2)
            elif dif_type == "non-uniform":
                effect_size = abs(beta3)
            else:
                effect_size = 0.0
            results[item_id] = DIFResult(
                item_id=item_id,
                dif_type=dif_type,
                effect_size=float(effect_size),
                p_value=float(p_value),
                is_significant=bool(p_value < 0.05 and effect_size > 0.1),
            )
        return results

    @staticmethod
    def _combined_dif(
        g1: np.ndarray, g2: np.ndarray, item_ids: list[str]
    ) -> dict[str, DIFResult]:
        """Logistic-primary DIF verdicts with MH corroboration (6.5.6).

        The logistic result wins when significant (it distinguishes
        uniform from non-uniform); otherwise a significant MH result wins;
        otherwise the item is "none" with the minimum p across methods.
        """
        mh = ReliabilityAnalyzer.mantel_haenszel_dif(g1, g2, item_ids)
        lg = ReliabilityAnalyzer.logistic_dif(g1, g2, item_ids)
        combined: dict[str, DIFResult] = {}
        for item_id in item_ids:
            mh_item, lg_item = mh[item_id], lg[item_id]
            if lg_item.is_significant:
                combined[item_id] = lg_item
            elif mh_item.is_significant:
                combined[item_id] = mh_item
            else:
                combined[item_id] = DIFResult(
                    item_id=item_id,
                    dif_type="none",
                    effect_size=0.0,
                    p_value=min(mh_item.p_value, lg_item.p_value),
                    is_significant=False,
                )
        return combined

    # ------------------------------------------------------------------
    # 6.5.7 — test-retest reliability, ICC(2,1)
    # ------------------------------------------------------------------

    @staticmethod
    def _agent_totals(
        responses: Sequence[ScoredResponse],
        dimension: str | None,
    ) -> dict[str, float]:
        """Per-agent total score over the (optionally filtered) items.

        The last response to an item wins; agents are keyed by agent_id so
        two administrations can be matched.
        """
        cells: dict[str, dict[str, float]] = {}
        for r in responses:
            if r.error:
                continue
            if dimension is not None and r.dimension != dimension:
                continue
            cells.setdefault(r.agent_id, {})[r.item_id] = float(r.score)
        return {
            agent: float(sum(item_scores.values()))
            for agent, item_scores in cells.items()
        }

    @staticmethod
    def _icc_2_1(matrix: np.ndarray) -> float:
        """ICC(2,1) — two-way random effects, single measurement (6.5.7).

        ``matrix`` is agents × occasions (e.g. total scores at t1/t2).
        McGraw–Wong / Shrout–Fleiss form:
        ``(MSR − MSE) / (MSR + (k−1)·MSE + k·(MSC − MSE)/n)`` with MSR/MSC
        the row (person) and column (occasion) mean squares and MSE the
        residual. Clamped to [0, 1] (negative reliability reports as 0.0,
        consistent with the suite's α/ω clamping); degenerate shapes → 0.0.
        """
        matrix = np.asarray(matrix, dtype=float)
        n, k = matrix.shape
        if n < 2 or k < 2:
            return 0.0
        grand = float(matrix.mean())
        row_means = matrix.mean(axis=1)
        col_means = matrix.mean(axis=0)
        ssr = k * float(((row_means - grand) ** 2).sum())
        ssc = n * float(((col_means - grand) ** 2).sum())
        sse = float(
            ((matrix - row_means[:, None] - col_means[None, :] + grand) ** 2).sum()
        )
        msr = ssr / (n - 1)
        msc = ssc / (k - 1)
        mse = sse / ((n - 1) * (k - 1))
        denominator = msr + (k - 1) * mse + k * (msc - mse) / n
        if denominator <= 0:
            return 0.0
        icc = (msr - mse) / denominator
        return float(min(max(icc, 0.0), 1.0))

    def test_retest_icc(
        self,
        responses_t1: Sequence[ScoredResponse],
        responses_t2: Sequence[ScoredResponse],
        dimension: str | None = None,
    ) -> float:
        """ICC(2,1) between two administrations, matched by agent_id.

        Agents must appear in BOTH administrations (≥ 2 matched); the
        statistic is computed on their per-agent total scores. Fewer than
        2 matched agents → 0.0 (degenerate).
        """
        t1 = self._agent_totals(responses_t1, dimension)
        t2 = self._agent_totals(responses_t2, dimension)
        matched = sorted(set(t1) & set(t2))
        if len(matched) < 2:
            return 0.0
        matrix = np.array([[t1[agent], t2[agent]] for agent in matched])
        return self._icc_2_1(matrix)

    # ------------------------------------------------------------------
    # 6.5.5 — item-total correlations (corrected for overlap)
    # ------------------------------------------------------------------

    @staticmethod
    def _item_total_correlations(
        matrix: np.ndarray, item_ids: list[str]
    ) -> dict[str, float]:
        """``corr(item_j, total − item_j)`` — the item excluded from its total.

        Zero-variance inputs (item or rest-score constant) degrade to 0.0
        instead of propagating NaN.
        """
        totals = matrix.sum(axis=1)
        out: dict[str, float] = {}
        for j, iid in enumerate(item_ids):
            item = matrix[:, j]
            rest = totals - item
            if item.std() == 0.0 or rest.std() == 0.0:
                out[iid] = 0.0
                continue
            out[iid] = float(np.corrcoef(item, rest)[0, 1])
        return out


# =============================================================================
# 6.5.9 — CLI
# =============================================================================


def main(argv: Sequence[str] | None = None) -> int:
    """Reliability CLI (6.5.9).

    ``python -m prers_service.reliability --sessions <paths…>
    [--dimension PRER-n] [--bootstrap N] [--seed S] [--dif-group KEY]``

    Session files are JSONL produced by
    :func:`prers_service.test_battery.save_session` (version-gated).
    ``--dif-group KEY`` derives the two DIF groups from each session's
    ``metadata[KEY]`` label (sessions without the key are excluded from
    DIF but kept in the overall statistics). Prints the full
    :class:`ReliabilityResult` as JSON. Returns 0 on success, 1 on
    data/file errors; argparse handles usage errors with exit code 2.
    """
    # Lazy: test_battery imports this module at load time.
    from prers_service.test_battery import (  # noqa: PLC0415
        compute_reliability_from_sessions,
        load_sessions,
    )

    parser = argparse.ArgumentParser(
        prog="python -m prers_service.reliability",
        description="CTT/IRT reliability analysis from PRERS session JSONL files.",
    )
    parser.add_argument(
        "--sessions", nargs="+", required=True, help="session JSONL file paths"
    )
    parser.add_argument(
        "--dimension", default=None, help="canonical PRER-n id to narrow the analysis"
    )
    parser.add_argument(
        "--bootstrap", type=int, default=1000, help="bootstrap resamples for the α CI (0 disables)"
    )
    parser.add_argument("--seed", type=int, default=None, help="bootstrap RNG seed")
    parser.add_argument(
        "--dif-group",
        default=None,
        help="session metadata key whose values define the two DIF groups",
    )
    args = parser.parse_args(argv)

    try:
        sessions = [s for path in args.sessions for s in load_sessions(path)]
        groups: dict[str, str] | None = None
        if args.dif_group is not None:
            groups = {}
            for s in sessions:
                label = s.metadata.get(args.dif_group)
                if label is not None:
                    groups[s.agent_id] = str(label)
            if not groups:
                raise ValueError(  # noqa: TRY301 — CLI boundary conversion
                    f"no session metadata carries key {args.dif_group!r}"
                )
        result = compute_reliability_from_sessions(
            sessions,
            dimension=args.dimension,
            groups=groups,
            bootstrap_samples=args.bootstrap,
            seed=args.seed,
        )
    except (ValueError, OSError) as exc:
        print(f"reliability: {exc}", file=sys.stderr)  # noqa: T201 — CLI error channel
        return 1

    print(json.dumps(asdict(result), indent=2))  # noqa: T201 — CLI stdout payload
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
