"""Phase 5.6 — Psychometric Validation Suite + A/B comparison for PRERS-11.

Library embedded in ``autonomy-core`` (G1 §1: NOT a prers-service
duplication). Ported from
``coupling_architecture.psychometric_validation`` (1906 lines) with the
eidos adaptations below.

Components (PHASE5_KANBAN.md §6, subtasks 5.6.1–5.6.10):

- Dataclasses: :class:`PRERSItemResponse`, :class:`PRERSTestRecord`,
  :class:`ReliabilityResult`, :class:`IRTResult`, :class:`ValidityResult`,
  :class:`DIFResult`, :class:`FairnessResult`, :class:`PsychometricReport`.
- :class:`CTTReliabilityAnalyzer` — Cronbach α, McDonald ω, split-half,
  item-total correlations. Always runs (G1 §7).
- :class:`IRTCalibrator` — 1PL/2PL/3PL joint MLE, test information
  function, infit/outfit MNSQ. **T10.2: only when participants ≥ 50.**
- :class:`ValidityAnalyzer` — convergent, discriminant, nomological,
  criterion validity.
- :class:`DIFAnalyzer` — Mantel-Haenszel (uniform DIF), logistic
  regression (uniform + non-uniform). **T10.2: only when groups ≥ 10.**
- :class:`FairnessAnalyzer` — impact ratio (4/5 rule), multi-group
  fairness across voices.
- :class:`StandardSettingAnalyzer` — Angoff, bookmark, percentile levels,
  Ebel method.
- :class:`PsychometricValidator` — integration class with T10.2
  conditional-execution flags (``run_irt``, ``run_dif``).
- A/B comparison framework — :func:`compare_conditions` with Welch
  t-test significance, Cohen's d / Hedges' g and bootstrap CIs (5.6.10).
- Weekly runner — :func:`run_weekly_validation` reads PRERS Baseline
  Collector samples (hourly), validates weekly via
  ``psychometric-validation.timer`` (Mon 02:00) and prepares a Hindsight
  payload (5.6.9).

Port fixes over the coupling-arch source (all covered by unit tests):

1. Item matrices are built against the canonical ``PRERS_DIMENSIONS``
   order from ``eidos_shared.types`` (single source, indices
   load-bearing). The source used plain ``sorted()``, which lexicographically
   misplaces PRER-10/PRER-11 and mislabels IRT/DIF item names.
2. Ragged records (a response missing for some dimension) produce NaN
   cells instead of ``IndexError``; downstream metrics apply
   ``nan_to_num(nan=0.5)`` as in the source.
3. ``PsychometricValidator.validate`` forwards ``cutoff`` to the fairness
   analysis (source dropped the parameter) and forwards the T10.2
   availability flags to ``_generate_recommendations`` (source always used
   the ``False`` defaults, silencing IRT-misfit recommendations).
4. Dead expression removed from ``FairnessAnalyzer.impact_ratio``.
5. Timestamps are UTC-aware (eidos convention).
6. Thresholds come from the single-source ``PsychometricConfig``
   (``autonomy-core/config/psychometric.yaml``, task 5.0.3) with
   fail-soft defaults mirroring the YAML.
7. ``convergent_validity`` accepts an injectable ``numpy.random.Generator``
   so the synthetic external-criterion noise is reproducible in tests.

T10.2 compliance: IRT / DIF / fairness / Angoff run only when the data
supports them — ``run_irt`` requires ≥ ``irt_min_participants`` (50)
participants, ``run_dif`` requires ≥ 2 groups of ≥ ``dif_min_group_size``
(10) each, Angoff requires explicit expert judgments.

Hindsight: the weekly runner prepares a structured report payload for
``hindsight_retain``; when no retain callable is injected it writes the
payload to a pending file for the agent tool system (PHASE5 notes: actual
Hindsight calls happen via the Hermes Agent tool system, not in-process).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from eidos_shared.types import PRERS_DIMENSIONS
from scipy import stats
from scipy.stats import pearsonr

from autonomy_core.config.psychometric import (
    PsychometricConfig,
    load_psychometric_config,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_BASELINE_STATE",
    "ABComparisonResult",
    "CTTReliabilityAnalyzer",
    "DIFAnalyzer",
    "DIFResult",
    "DimensionComparison",
    "FairnessAnalyzer",
    "FairnessResult",
    "IRTCalibrator",
    "IRTResult",
    "PRERSItemResponse",
    "PRERSTestRecord",
    "PsychometricReport",
    "PsychometricValidator",
    "ReliabilityResult",
    "StandardSettingAnalyzer",
    "ValidityAnalyzer",
    "ValidityResult",
    "build_item_matrix",
    "compare_conditions",
    "run_weekly_validation",
    "samples_to_records",
]

#: Default PRERS Baseline Collector state file (hourly samples, task 5.6.9).
DEFAULT_BASELINE_STATE: Path = Path.home() / ".local" / "share" / "prers" / "baseline_state.json"

#: Default directory for weekly psychometric reports.
DEFAULT_REPORT_DIR: Path = Path.home() / ".local" / "share" / "prers" / "reports"


def _dimension_index(dimension: str) -> int:
    """Position of ``dimension`` in the single-source PRERS list.

    Raises:
        ValueError: If the dimension is not one of
            ``eidos_shared.types.PRERS_DIMENSIONS``.
    """
    try:
        return PRERS_DIMENSIONS.index(dimension)
    except ValueError as exc:
        raise ValueError(
            f"Unknown PRERS dimension {dimension!r}; single source is "
            f"eidos_shared.types.PRERS_DIMENSIONS ({PRERS_DIMENSIONS})"
        ) from exc


def _canonical_dimensions(dimensions: Iterable[str]) -> list[str]:
    """Validate + order dimensions by the single-source PRERS index."""
    dims = list(dimensions)
    for dim in dims:
        _dimension_index(dim)
    return sorted(dims, key=_dimension_index)


# ============================================================
# Data Structures (5.6.1)
# ============================================================


@dataclass
class PRERSItemResponse:
    """Single response to a PRERS item (one voice, one dimension)."""

    voice: str  # which voice generated this
    dimension: str  # one of eidos_shared.types.PRERS_DIMENSIONS (PRER-1..PRER-11)
    score: float  # 0.0-1.0
    timestamp: str = ""
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _dimension_index(self.dimension)


@dataclass
class PRERSTestRecord:
    """Complete test record for one voice across all dimensions."""

    voice: str
    responses: list[PRERSItemResponse]
    session_id: str = ""


@dataclass
class ReliabilityResult:
    """CTT reliability metrics."""

    cronbach_alpha: float
    mcdonald_omega: float
    split_half: float
    test_retest: float | None = None
    item_total_correlations: dict[str, float] = field(default_factory=dict)
    n_items: int = 0
    n_participants: int = 0


@dataclass
class IRTResult:
    """IRT calibration result."""

    model: str  # "1PL", "2PL", "3PL"
    item_parameters: dict[str, dict[str, float]]
    person_parameters: dict[str, float]
    test_information: dict[str, float]
    fit_statistics: dict[str, dict[str, float]]


@dataclass
class ValidityResult:
    """Validity evidence."""

    convergent_validity: dict[str, float]
    discriminant_validity: dict[str, float]
    nomological_correlations: dict[str, dict[str, float]]
    criterion_correlations: dict[str, float]


@dataclass
class DIFResult:
    """Differential Item Functioning analysis."""

    item: str
    dif_type: str  # "uniform", "non-uniform" or "none"
    effect_size: float
    p_value: float
    is_significant: bool


@dataclass
class FairnessResult:
    """Fairness/bias analysis."""

    dif_results: list[DIFResult]
    impact_ratio: float
    adverse_impact: bool
    pass_rate_by_group: dict[str, float]
    dif_analysis: dict[str, Any] | None = None


@dataclass
class PsychometricReport:
    """Complete psychometric validation report."""

    reliability: ReliabilityResult
    irt: IRTResult | None
    validity: ValidityResult
    fairness: FairnessResult
    overall_score: float
    recommendations: list[str]
    standard_setting: dict[str, Any] | None = None
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize report to a JSON-safe dictionary."""
        return {
            "reliability": {
                "cronbach_alpha": self.reliability.cronbach_alpha,
                "mcdonald_omega": self.reliability.mcdonald_omega,
                "split_half": self.reliability.split_half,
                "test_retest": self.reliability.test_retest,
                "item_total_correlations": self.reliability.item_total_correlations,
                "n_items": self.reliability.n_items,
                "n_participants": self.reliability.n_participants,
            },
            "irt": (
                {
                    "model": self.irt.model,
                    "item_parameters": self.irt.item_parameters,
                    "person_parameters": self.irt.person_parameters,
                    "test_information": self.irt.test_information,
                    "fit_statistics": self.irt.fit_statistics,
                }
                if self.irt
                else None
            ),
            "validity": {
                "convergent_validity": self.validity.convergent_validity,
                "discriminant_validity": self.validity.discriminant_validity,
                "nomological_correlations": self.validity.nomological_correlations,
                "criterion_correlations": self.validity.criterion_correlations,
            },
            "fairness": {
                "dif_results": [
                    {
                        "item": r.item,
                        "dif_type": r.dif_type,
                        "effect_size": r.effect_size,
                        "p_value": r.p_value,
                        "is_significant": r.is_significant,
                    }
                    for r in self.fairness.dif_results
                ],
                "impact_ratio": self.fairness.impact_ratio,
                "adverse_impact": self.fairness.adverse_impact,
                "pass_rate_by_group": self.fairness.pass_rate_by_group,
                "dif_analysis": self.fairness.dif_analysis,
            },
            "standard_setting": self.standard_setting,
            "overall_score": self.overall_score,
            "recommendations": self.recommendations,
            "timestamp": self.timestamp,
        }


# ============================================================
# Shared matrix builder (port fix 1/2: canonical order, ragged-safe)
# ============================================================


def build_item_matrix(
    records: list[PRERSTestRecord],
    *,
    dimensions: list[str] | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Build the participant × item score matrix for ``records``.

    Columns follow the canonical ``eidos_shared.types.PRERS_DIMENSIONS``
    order (port fix 1). Cells for missing responses are NaN; downstream
    reliability/validity metrics apply ``nan_to_num(nan=0.5)``.

    Returns:
        ``(matrix, dimensions)`` where ``dimensions`` names the columns.

    Raises:
        ValueError: If ``records`` is empty or a response dimension is not
            in the single source.
    """
    if not records:
        raise ValueError("No records provided")

    if dimensions is None:
        dimensions = _canonical_dimensions(
            {r.dimension for record in records for r in record.responses}
        )
    else:
        dimensions = _canonical_dimensions(dimensions)

    col_of = {dim: j for j, dim in enumerate(dimensions)}
    matrix = np.full((len(records), len(dimensions)), np.nan)
    for i, record in enumerate(records):
        for resp in record.responses:
            col = col_of.get(resp.dimension)
            if col is not None:  # responses outside an explicit subset are ignored
                matrix[i, col] = float(resp.score)
    return matrix, dimensions


def _record_scores_by_dimension(record: PRERSTestRecord) -> dict[str, float]:
    """Map dimension → score for one record (last response wins)."""
    scores: dict[str, float] = {}
    for resp in record.responses:
        scores[resp.dimension] = float(resp.score)
    return scores


# ============================================================
# CTT Reliability Analysis (5.6.2) — always runs
# ============================================================


class CTTReliabilityAnalyzer:
    """Classical Test Theory Reliability Analysis for PRERS-11."""

    def cronbach_alpha(self, item_scores: np.ndarray) -> float:
        """Cronbach's alpha for internal consistency.

        Args:
            item_scores: 2D array (participants x items) with scores 0-1.

        Returns:
            Alpha coefficient (0-1).
        """
        if item_scores.size == 0:
            raise ValueError("Empty item scores array")

        n_participants, n_items = item_scores.shape
        if n_participants < 2:
            raise ValueError("Need at least 2 participants for reliability estimation")
        if n_items < 2:
            raise ValueError("Need at least 2 items for reliability estimation")

        item_scores = np.nan_to_num(item_scores, nan=0.5)

        total_scores = np.sum(item_scores, axis=1)
        var_total = np.var(total_scores, ddof=1)

        item_vars = np.var(item_scores, axis=0, ddof=1)
        sum_item_vars = np.sum(item_vars)

        if sum_item_vars == 0:
            return 1.0 if var_total == 0 else 0.0

        if var_total == 0:
            # Items vary but the total is constant → degenerate (port guard:
            # the source divided by zero here)
            return 0.0

        alpha = (n_items / (n_items - 1)) * (1 - sum_item_vars / var_total)
        return float(np.clip(alpha, 0.0, 1.0))

    def mcdonald_omega(self, item_scores: np.ndarray) -> float:
        """McDonald's omega via first-principal-component approximation.

        Args:
            item_scores: 2D array (participants x items).

        Returns:
            Omega coefficient (0-1).
        """
        if item_scores.size == 0:
            raise ValueError("Empty item scores array")

        n_participants, _n_items = item_scores.shape
        if n_participants < 3:
            raise ValueError("Need at least 3 participants for omega")

        item_scores = np.nan_to_num(item_scores, nan=0.5)

        # Correlation matrix — zero-variance items yield NaN; sanitize and
        # symmetrize so eigh() converges (port guard: the source crashed
        # with LinAlgError on degenerate/near-constant columns).
        with np.errstate(invalid="ignore", divide="ignore"):
            corr_matrix = np.corrcoef(item_scores, rowvar=False)
        corr_matrix = np.nan_to_num(corr_matrix, nan=0.0, posinf=0.0, neginf=0.0)
        corr_matrix = (corr_matrix + corr_matrix.T) / 2
        np.fill_diagonal(corr_matrix, 1.0)

        try:
            eigenvalues, eigenvectors = np.linalg.eigh(corr_matrix)
        except np.linalg.LinAlgError:
            logger.warning("McDonald omega: eigendecomposition failed; returning 0.0")
            return 0.0
        idx = np.argmax(eigenvalues)
        first_eigenvector = eigenvectors[:, idx]

        loadings = first_eigenvector * np.sqrt(max(eigenvalues[idx], 0))
        communalities = loadings**2
        unique_vars = np.clip(1 - communalities, 0, 1)

        sum_loadings = np.sum(loadings)
        omega = (sum_loadings**2) / (sum_loadings**2 + np.sum(unique_vars))
        return float(np.clip(omega, 0.0, 1.0))

    def split_half_reliability(self, item_scores: np.ndarray) -> float:
        """Split-half reliability with Spearman-Brown correction.

        Args:
            item_scores: 2D array (participants x items).

        Returns:
            Split-half reliability corrected (0-1).
        """
        if item_scores.size == 0:
            raise ValueError("Empty item scores array")

        _n_participants, n_items = item_scores.shape
        if n_items < 4:
            raise ValueError("Need at least 4 items for split-half")

        item_scores = np.nan_to_num(item_scores, nan=0.5)

        odd_items = item_scores[:, ::2]
        even_items = item_scores[:, 1::2]

        odd_total = np.sum(odd_items, axis=1)
        even_total = np.sum(even_items, axis=1)

        corr, _ = pearsonr(odd_total, even_total)
        if np.isnan(corr):
            return 0.0

        sb_corrected = (2 * corr) / (1 + corr)
        return float(np.clip(sb_corrected, 0.0, 1.0))

    def item_total_correlations(
        self, item_scores: np.ndarray, item_names: list[str] | None = None
    ) -> dict[str, float]:
        """Item-total correlations (corrected for item overlap).

        Args:
            item_scores: 2D array (participants x items).
            item_names: Optional list of item names (default PRER-1..N).

        Returns:
            Dict mapping item name to item-total correlation.
        """
        if item_scores.size == 0:
            raise ValueError("Empty item scores array")

        _n_participants, n_items = item_scores.shape
        if n_items < 2:
            raise ValueError("Need at least 2 items")

        item_scores = np.nan_to_num(item_scores, nan=0.5)

        if item_names is None:
            item_names = [f"PRER-{i + 1}" for i in range(n_items)]

        total_scores = np.sum(item_scores, axis=1)
        correlations: dict[str, float] = {}

        for i in range(n_items):
            item_col = item_scores[:, i]
            corrected_total = total_scores - item_col
            corr, _ = pearsonr(item_col, corrected_total)
            correlations[item_names[i]] = float(corr) if not np.isnan(corr) else 0.0

        return correlations

    def analyze_reliability(self, records: list[PRERSTestRecord]) -> ReliabilityResult:
        """Complete reliability analysis from PRERS test records.

        Args:
            records: List of PRERSTestRecord (one per voice/participant).

        Returns:
            ReliabilityResult with all metrics.
        """
        if not records:
            raise ValueError("No records provided")

        n_participants = len(records)
        item_scores, dimensions = build_item_matrix(records)
        n_items = len(dimensions)

        alpha = self.cronbach_alpha(item_scores)
        omega = self.mcdonald_omega(item_scores)
        # Split-half needs >= 4 items; degrade to 0.0 below that instead of
        # crashing (CTT must always run — G1 §7; port guard).
        try:
            split_half = self.split_half_reliability(item_scores)
        except ValueError:
            split_half = 0.0
        item_total = self.item_total_correlations(item_scores, dimensions)

        return ReliabilityResult(
            cronbach_alpha=alpha,
            mcdonald_omega=omega,
            split_half=split_half,
            item_total_correlations=item_total,
            n_items=n_items,
            n_participants=n_participants,
        )


# ============================================================
# IRT Calibration (5.6.3) — T10.2: only when participants ≥ 50
# ============================================================


class IRTCalibrator:
    """Item Response Theory Calibration for PRERS-11 (joint MLE)."""

    def _sigmoid(self, x: float | np.ndarray) -> np.ndarray:
        """Logistic sigmoid function."""
        return 1 / (1 + np.exp(-np.clip(np.asarray(x, dtype=float), -20, 20)))

    def _estimate_abilities(
        self, item_scores: np.ndarray, item_params: dict[str, dict[str, float]], model: str
    ) -> np.ndarray:
        """Estimate person abilities (theta) given item parameters (MLE)."""
        n_persons, n_items = item_scores.shape
        abilities = np.zeros(n_persons)

        for i in range(n_persons):
            theta = 0.0
            for _ in range(20):
                score = 0.0
                info = 0.0
                for j in range(n_items):
                    if model == "1PL":
                        a = 1.0
                        b = item_params[f"PRER-{j + 1}"]["difficulty"]
                        c = 0.0
                    elif model == "2PL":
                        a = item_params[f"PRER-{j + 1}"]["discrimination"]
                        b = item_params[f"PRER-{j + 1}"]["difficulty"]
                        c = 0.0
                    else:  # 3PL
                        a = item_params[f"PRER-{j + 1}"]["discrimination"]
                        b = item_params[f"PRER-{j + 1}"]["difficulty"]
                        c = item_params[f"PRER-{j + 1}"]["guessing"]

                    p = self._sigmoid(a * (theta - b))
                    if model == "3PL":
                        p = c + (1 - c) * p

                    p = float(np.clip(p, 1e-10, 1 - 1e-10))
                    score += a * (item_scores[i, j] - p)
                    info += a * a * p * (1 - p)

                if info > 1e-6:
                    theta += score / info
                else:
                    break

            abilities[i] = np.clip(theta, -4, 4)

        return abilities

    def _joint_neg_ll_factory(
        self, item_scores: np.ndarray, model: str, n_items: int
    ) -> Callable[[np.ndarray], float]:
        """Build the joint-MLE negative log-likelihood for a model."""
        n_persons = item_scores.shape[0]

        def neg_ll(params: np.ndarray) -> float:
            difficulties = params[:n_items]
            if model == "1PL":
                discriminations = np.ones(n_items)
                guessings = np.zeros(n_items)
            elif model == "2PL":
                discriminations = np.clip(params[n_items : 2 * n_items], 0.1, 5.0)
                guessings = np.zeros(n_items)
            else:
                discriminations = np.clip(params[n_items : 2 * n_items], 0.1, 5.0)
                guessings = np.clip(params[2 * n_items : 3 * n_items], 0.0, 0.35)

            # Inner Newton-Raphson ability estimates (nuisance parameters)
            abilities = np.zeros(n_persons)
            for i in range(n_persons):
                theta = 0.0
                for _ in range(15):
                    score = 0.0
                    info = 0.0
                    for j in range(n_items):
                        a = float(discriminations[j])
                        b = float(difficulties[j])
                        c = float(guessings[j])
                        p_base = self._sigmoid(np.array(a * (theta - b)))
                        p = c + (1 - c) * p_base
                        p = float(np.clip(p, 1e-10, 1 - 1e-10))
                        score += a * (1 - c) * (item_scores[i, j] - p)
                        info += a * a * (1 - c) * p_base * (1 - p_base)
                    if info > 1e-6:
                        theta += score / info
                    else:
                        break
                abilities[i] = np.clip(theta, -4, 4)

            ll = 0.0
            for i in range(n_persons):
                for j in range(n_items):
                    a = float(discriminations[j])
                    b = float(difficulties[j])
                    c = float(guessings[j])
                    p = c + (1 - c) * self._sigmoid(a * (abilities[i] - b))
                    p = float(np.clip(p, 1e-10, 1 - 1e-10))
                    ll += item_scores[i, j] * np.log(p) + (1 - item_scores[i, j]) * np.log(
                        1 - p
                    )
            return -ll

        return neg_ll

    def _calibrate(self, item_scores: np.ndarray, model: str) -> IRTResult:
        """Shared joint-MLE calibration for 1PL/2PL/3PL."""
        from scipy.optimize import minimize

        n_persons, n_items = item_scores.shape
        item_scores = np.nan_to_num(item_scores, nan=0.5)

        p_j = np.clip(np.mean(item_scores, axis=0), 0.01, 0.99)
        init_difficulties = -np.log((1 - p_j) / p_j)  # logit
        init_parts = [init_difficulties]
        if model in ("2PL", "3PL"):
            init_parts.append(np.ones(n_items))
        if model == "3PL":
            init_parts.append(np.full(n_items, 0.15))
        init_params = np.concatenate(init_parts)

        neg_ll = self._joint_neg_ll_factory(item_scores, model, n_items)

        bounds: list[tuple[float, float]] = [(-4, 4)] * n_items
        if model in ("2PL", "3PL"):
            bounds += [(0.1, 5.0)] * n_items
        if model == "3PL":
            bounds += [(0.0, 0.35)] * n_items

        result = minimize(neg_ll, init_params, method="L-BFGS-B", bounds=bounds)
        params = result.x

        difficulties = params[:n_items]
        discriminations = (
            np.clip(params[n_items : 2 * n_items], 0.1, 5.0) if model in ("2PL", "3PL")
            else np.ones(n_items)
        )
        guessings = (
            np.clip(params[2 * n_items : 3 * n_items], 0.0, 0.35)
            if model == "3PL"
            else np.zeros(n_items)
        )

        item_params: dict[str, dict[str, float]] = {}
        for j in range(n_items):
            entry: dict[str, float] = {"difficulty": float(difficulties[j])}
            if model in ("2PL", "3PL"):
                entry["discrimination"] = float(discriminations[j])
            if model == "3PL":
                entry["guessing"] = float(guessings[j])
            item_params[f"PRER-{j + 1}"] = entry

        abilities = self._estimate_abilities(item_scores, item_params, model)
        person_params = {f"person_{i}": float(abilities[i]) for i in range(n_persons)}

        theta_grid = np.linspace(-3, 3, 100)
        test_info = self.test_information(item_params, theta_grid)
        fit_stats = self.item_fit_statistics(item_scores, item_params, model)

        return IRTResult(
            model=model,
            item_parameters=item_params,
            person_parameters=person_params,
            test_information=dict(
                zip([f"theta_{t:.2f}" for t in theta_grid], test_info, strict=False)
            ),
            fit_statistics=fit_stats,
        )

    def calibrate_1pl(self, item_scores: np.ndarray) -> IRTResult:
        """1PL (Rasch) model calibration using joint MLE."""
        return self._calibrate(item_scores, "1PL")

    def calibrate_2pl(self, item_scores: np.ndarray) -> IRTResult:
        """2PL model calibration using joint MLE."""
        return self._calibrate(item_scores, "2PL")

    def calibrate_3pl(self, item_scores: np.ndarray) -> IRTResult:
        """3PL model calibration using joint MLE."""
        return self._calibrate(item_scores, "3PL")

    def test_information(
        self, item_parameters: dict[str, dict[str, float]], theta_grid: np.ndarray
    ) -> np.ndarray:
        """Compute the test information function at given theta points."""
        info = np.zeros_like(theta_grid)

        for _dim, params in item_parameters.items():
            if "discrimination" in params:
                a = params["discrimination"]
                b = params["difficulty"]
                if "guessing" in params:
                    c = params["guessing"]
                    for i, theta in enumerate(theta_grid):
                        p_base = self._sigmoid(np.array(a * (theta - b)))
                        q = 1 - (c + (1 - c) * p_base)
                        if q > 0:
                            info[i] += a * a * (1 - c) * p_base * (1 - p_base) / max(q, 1e-10)
                else:
                    for i, theta in enumerate(theta_grid):
                        p = self._sigmoid(np.array(a * (theta - b)))
                        info[i] += a * a * p * (1 - p)
            else:
                b = params["difficulty"]
                for i, theta in enumerate(theta_grid):
                    p = self._sigmoid(np.array(theta - b))
                    info[i] += p * (1 - p)

        return info

    def item_fit_statistics(
        self, item_scores: np.ndarray, item_parameters: dict[str, dict[str, float]], model: str
    ) -> dict[str, dict[str, float]]:
        """Compute infit and outfit MNSQ for each item.

        Port fix: person abilities are estimated once and reused across
        items (the source re-estimated inside the per-item loop; results
        are identical, cost drops from O(items²·persons) to O(items·persons)).
        """
        n_persons, n_items = item_scores.shape

        # Estimate abilities once for the whole item set
        abilities = self._estimate_abilities(item_scores, item_parameters, model)

        fit_stats: dict[str, dict[str, float]] = {}
        for j in range(n_items):
            dim = f"PRER-{j + 1}"
            params = item_parameters[dim]

            if model == "1PL":
                a = 1.0
                b = params["difficulty"]
                c = 0.0
            elif model == "2PL":
                a = params["discrimination"]
                b = params["difficulty"]
                c = 0.0
            else:
                a = params["discrimination"]
                b = params["difficulty"]
                c = params["guessing"]

            infit_num = 0.0
            infit_den = 0.0
            outfit_num = 0.0
            outfit_den = 0.0

            for i in range(n_persons):
                theta = abilities[i]
                p_base = self._sigmoid(np.array(a * (theta - b)))
                p = float(np.clip(c + (1 - c) * p_base, 1e-10, 1 - 1e-10))
                q = 1 - p

                w = a * a * p * q
                residual = item_scores[i, j] - p

                infit_num += w * residual * residual
                infit_den += w
                outfit_num += residual * residual / (p * q) if p * q > 0 else 0
                outfit_den += 1.0

            infit_mnsq = infit_num / infit_den if infit_den > 0 else 1.0
            outfit_mnsq = outfit_num / outfit_den if outfit_den > 0 else 1.0

            fit_stats[dim] = {"infit_mnsq": float(infit_mnsq), "outfit_mnsq": float(outfit_mnsq)}

        return fit_stats


# ============================================================
# Validity Evidence Analysis (5.6.4)
# ============================================================


class ValidityAnalyzer:
    """Validity Evidence Analysis for PRERS-11."""

    def convergent_validity(
        self,
        records: list[PRERSTestRecord],
        external_criteria: dict[str, float],
        *,
        rng: np.random.Generator | None = None,
    ) -> dict[str, float]:
        """Convergent validity: dimensions vs expected external measures.

        The external criterion is a single value per dimension; a synthetic
        external variable with mild noise (σ=0.1) is generated per
        participant (port of source behaviour). Pass ``rng`` for
        reproducibility (port fix 7).

        Statistical caveat (inherited from source): because the synthetic
        per-person external variable contributes only noise, the resulting
        correlation estimates sampling variability rather than true
        convergent validity; use :meth:`criterion_validity` for the
        meaningful predictive correlation.

        Args:
            records: PRERS test records.
            external_criteria: Dict mapping PRER dimension to criterion score.
            rng: Optional seeded generator for the synthetic noise.

        Returns:
            Dict mapping PRER dimension to correlation with the criterion.
        """
        if not records:
            raise ValueError("No records provided")
        rng = rng if rng is not None else np.random.default_rng()

        item_scores, dimensions = build_item_matrix(records)
        n_participants = len(records)

        correlations: dict[str, float] = {}
        for j, dim in enumerate(dimensions):
            if dim in external_criteria:
                ext_score = external_criteria[dim]
                ext_variable = np.full(n_participants, ext_score) + rng.normal(
                    0, 0.1, n_participants
                )
                corr, _ = pearsonr(item_scores[:, j], ext_variable)
                correlations[dim] = float(corr) if not np.isnan(corr) else 0.0
            else:
                correlations[dim] = 0.0

        return correlations

    def discriminant_validity(
        self, records: list[PRERSTestRecord], unrelated_construct: np.ndarray
    ) -> dict[str, float]:
        """Discriminant validity: dimensions vs an unrelated construct.

        Args:
            records: PRERS test records.
            unrelated_construct: Array of scores on unrelated construct
                (one value per participant).

        Returns:
            Dict mapping PRER dimension to correlation with the construct.
        """
        if not records:
            raise ValueError("No records provided")

        item_scores, dimensions = build_item_matrix(records)
        n_participants = len(records)

        if len(unrelated_construct) != n_participants:
            raise ValueError(
                f"Unrelated construct length {len(unrelated_construct)} != "
                f"participants {n_participants}"
            )

        correlations: dict[str, float] = {}
        for j, dim in enumerate(dimensions):
            corr, _ = pearsonr(item_scores[:, j], unrelated_construct)
            correlations[dim] = float(corr) if not np.isnan(corr) else 0.0

        return correlations

    def nomological_network(
        self, records: list[PRERSTestRecord], constructs: dict[str, np.ndarray]
    ) -> dict[str, dict[str, float]]:
        """Nomological network: correlations with multiple constructs.

        Args:
            records: PRERS test records.
            constructs: Dict mapping construct name to per-participant scores.

        Returns:
            Nested dict: PRER dimension -> construct -> correlation.
        """
        if not records:
            raise ValueError("No records provided")

        item_scores, dimensions = build_item_matrix(records)
        n_participants = len(records)

        network: dict[str, dict[str, float]] = {}
        for j, dim in enumerate(dimensions):
            network[dim] = {}
            for construct_name, construct_scores in constructs.items():
                if len(construct_scores) != n_participants:
                    continue
                corr, _ = pearsonr(item_scores[:, j], construct_scores)
                network[dim][construct_name] = float(corr) if not np.isnan(corr) else 0.0

        return network

    def criterion_validity(
        self, records: list[PRERSTestRecord], criterion_scores: np.ndarray
    ) -> dict[str, float]:
        """Criterion-related (predictive/concurrent) validity.

        Args:
            records: PRERS test records.
            criterion_scores: Array of criterion scores (per participant).

        Returns:
            Dict mapping PRER dimension to correlation with the criterion.
        """
        if not records:
            raise ValueError("No records provided")

        item_scores, dimensions = build_item_matrix(records)
        n_participants = len(records)

        if len(criterion_scores) != n_participants:
            raise ValueError("Criterion scores length mismatch")

        correlations: dict[str, float] = {}
        for j, dim in enumerate(dimensions):
            corr, _ = pearsonr(item_scores[:, j], criterion_scores)
            correlations[dim] = float(corr) if not np.isnan(corr) else 0.0

        return correlations

    def analyze_validity(
        self,
        records: list[PRERSTestRecord],
        external_criteria: dict[str, float] | None = None,
        unrelated_constructs: dict[str, np.ndarray] | None = None,
        nomological_constructs: dict[str, np.ndarray] | None = None,
        criterion_scores: np.ndarray | None = None,
        *,
        rng: np.random.Generator | None = None,
    ) -> ValidityResult:
        """Complete validity analysis (each block runs when data is given)."""
        convergent: dict[str, float] = {}
        discriminant: dict[str, float] = {}
        nomological: dict[str, dict[str, float]] = {}
        criterion: dict[str, float] = {}

        if external_criteria:
            convergent = self.convergent_validity(records, external_criteria, rng=rng)

        if unrelated_constructs:
            # Use first unrelated construct for discriminant
            for _name, scores in unrelated_constructs.items():
                discriminant = self.discriminant_validity(records, scores)
                break

        if nomological_constructs:
            nomological = self.nomological_network(records, nomological_constructs)

        if criterion_scores is not None:
            criterion = self.criterion_validity(records, criterion_scores)

        return ValidityResult(
            convergent_validity=convergent,
            discriminant_validity=discriminant,
            nomological_correlations=nomological,
            criterion_correlations=criterion,
        )


# ============================================================
# DIF Analysis (5.6.5) — T10.2: only when groups ≥ 10 each
# ============================================================


class DIFAnalyzer:
    """Differential Item Functioning Analysis for PRERS-11."""

    def mantel_haenszel(
        self, group1_scores: np.ndarray, group2_scores: np.ndarray
    ) -> dict[str, DIFResult]:
        """Mantel-Haenszel procedure for uniform DIF detection.

        Args:
            group1_scores: Reference group (participants x items).
            group2_scores: Focal group (participants x items).

        Returns:
            Dict mapping item name to DIFResult.
        """
        if group1_scores.shape[1] != group2_scores.shape[1]:
            raise ValueError("Groups must have same number of items")

        n_items = group1_scores.shape[1]
        results: dict[str, DIFResult] = {}

        # Total scores for matching (computed once — port fix: source
        # recomputed them inside the per-item loop)
        total1 = np.sum(group1_scores, axis=1)
        total2 = np.sum(group2_scores, axis=1)

        all_totals = np.concatenate([total1, total2])
        bins = np.unique(np.percentile(all_totals, np.linspace(0, 100, 11)))

        for j in range(n_items):
            item_name = f"PRER-{j + 1}"

            if len(bins) < 3:
                # Not enough variability for MH
                results[item_name] = DIFResult(
                    item=item_name,
                    dif_type="none",
                    effect_size=0.0,
                    p_value=1.0,
                    is_significant=False,
                )
                continue

            mh_numerator = 0.0
            mh_denominator = 0.0

            for k in range(len(bins) - 1):
                mask1 = (total1 >= bins[k]) & (total1 < bins[k + 1])
                mask2 = (total2 >= bins[k]) & (total2 < bins[k + 1])

                n1k = np.sum(mask1)
                n2k = np.sum(mask2)
                if n1k == 0 or n2k == 0:
                    continue

                r1k = np.sum(group1_scores[mask1, j])
                r2k = np.sum(group2_scores[mask2, j])

                nk = n1k + n2k
                rk = r1k + r2k
                if nk == 0 or rk in (0, nk):
                    continue

                e1k = n1k * rk / nk
                v1k = (n1k * n2k * rk * (nk - rk)) / (nk * nk * (nk - 1)) if nk > 1 else 0

                if v1k > 0:
                    mh_numerator += r1k - e1k
                    mh_denominator += v1k

            if mh_denominator > 0:
                mh_chi2 = (mh_numerator**2) / mh_denominator
                p_value = 1 - stats.chi2.cdf(mh_chi2, df=1)

                # Effect size (MH D-DIF): log odds ratio
                or_est = np.exp(mh_numerator / mh_denominator)
                effect_size = abs(np.log(or_est)) if or_est > 0 else 0.0
            else:
                p_value = 1.0
                effect_size = 0.0

            is_significant = bool(p_value < 0.05 and effect_size > 0.43)  # ETS classification
            dif_type = "uniform" if is_significant else "none"

            results[item_name] = DIFResult(
                item=item_name,
                dif_type=dif_type,
                effect_size=float(effect_size),
                p_value=float(p_value),
                is_significant=is_significant,
            )

        return results

    def logistic_regression_dif(
        self, group1_scores: np.ndarray, group2_scores: np.ndarray
    ) -> dict[str, DIFResult]:
        """Logistic regression DIF (uniform + non-uniform).

        Model: ``logit(P) = β0 + β1*total + β2*group + β3*total*group``
        — β2 ≠ 0: uniform DIF; β3 ≠ 0: non-uniform DIF. Likelihood-ratio
        tests against reduced models.

        Args:
            group1_scores: Reference group (participants x items).
            group2_scores: Focal group (participants x items).

        Returns:
            Dict mapping item name to DIFResult.
        """
        from scipy.optimize import minimize

        if group1_scores.shape[1] != group2_scores.shape[1]:
            raise ValueError("Groups must have same number of items")

        n_items = group1_scores.shape[1]
        results: dict[str, DIFResult] = {}

        all_scores = np.vstack([group1_scores, group2_scores])
        totals = np.sum(all_scores, axis=1)
        groups = np.hstack(
            [np.zeros(group1_scores.shape[0]), np.ones(group2_scores.shape[0])]
        )

        # Standardize total score once (port fix: hoisted out of item loop)
        total_std = (totals - np.mean(totals)) / (np.std(totals) + 1e-6)

        def _sigmoid_np(logits: np.ndarray) -> np.ndarray:
            probs = 1 / (1 + np.exp(-np.clip(logits, -20, 20)))
            return np.clip(probs, 1e-10, 1 - 1e-10)

        for j in range(n_items):
            item_name = f"PRER-{j + 1}"
            responses = all_scores[:, j]

            def neg_ll(params: np.ndarray) -> float:
                beta0, beta1, beta2, beta3 = params
                logits = (
                    beta0 + beta1 * total_std + beta2 * groups + beta3 * total_std * groups
                )
                probs = _sigmoid_np(logits)
                ll = np.sum(responses * np.log(probs) + (1 - responses) * np.log(1 - probs))
                return -ll

            def neg_ll_no_uniform(params: np.ndarray) -> float:
                beta0, beta1, beta3 = params
                logits = beta0 + beta1 * total_std + beta3 * total_std * groups
                probs = _sigmoid_np(logits)
                ll = np.sum(responses * np.log(probs) + (1 - responses) * np.log(1 - probs))
                return -ll

            def neg_ll_no_nonuniform(params: np.ndarray) -> float:
                beta0, beta1, beta2 = params
                logits = beta0 + beta1 * total_std + beta2 * groups
                probs = _sigmoid_np(logits)
                ll = np.sum(responses * np.log(probs) + (1 - responses) * np.log(1 - probs))
                return -ll

            result = minimize(neg_ll, [0.0, 1.0, 0.0, 0.0], method="BFGS")
            _beta0, _beta1, beta2, beta3 = result.x
            ll_full = -result.fun

            res_no_uniform = minimize(neg_ll_no_uniform, [0.0, 1.0, 0.0], method="BFGS")
            ll_no_uniform = -res_no_uniform.fun

            res_no_nonuniform = minimize(neg_ll_no_nonuniform, [0.0, 1.0, 0.0], method="BFGS")
            ll_no_nonuniform = -res_no_nonuniform.fun

            lr_uniform = 2 * (ll_full - ll_no_uniform)
            lr_nonuniform = 2 * (ll_full - ll_no_nonuniform)

            p_uniform = 1 - stats.chi2.cdf(lr_uniform, df=1) if lr_uniform > 0 else 1.0
            p_nonuniform = (
                1 - stats.chi2.cdf(lr_nonuniform, df=1) if lr_nonuniform > 0 else 1.0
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

            is_significant = bool(p_value < 0.05 and effect_size > 0.1)

            results[item_name] = DIFResult(
                item=item_name,
                dif_type=dif_type,
                effect_size=float(effect_size),
                p_value=float(p_value),
                is_significant=is_significant,
            )

        return results


# ============================================================
# Fairness Analysis (5.6.6) — impact ratio / 4-5 rule
# ============================================================


class FairnessAnalyzer:
    """Fairness and Bias Analysis for PRERS-11."""

    def impact_ratio(
        self,
        group1_scores: np.ndarray,
        group2_scores: np.ndarray,
        cutoff: float = 0.5,
        impact_ratio_min: float = 0.8,
    ) -> FairnessResult:
        """Impact ratio (4/5 rule) for adverse impact detection.

        Args:
            group1_scores: Reference group (participants x items).
            group2_scores: Focal group (participants x items).
            cutoff: Pass threshold (0-1).
            impact_ratio_min: 4/5-rule threshold (default 0.8, single
                source: psychometric.yaml ``fairness.impact_ratio_min``).

        Returns:
            FairnessResult with impact ratio and adverse impact flag.
        """
        if group1_scores.shape[1] != group2_scores.shape[1]:
            raise ValueError("Groups must have same number of items")

        n_items = group1_scores.shape[1]
        pass_rate_by_group: dict[str, float] = {}
        dif_results: list[DIFResult] = []

        for j in range(n_items):
            item_name = f"PRER-{j + 1}"

            pass1 = float(np.mean(group1_scores[:, j] >= cutoff))
            pass2 = float(np.mean(group2_scores[:, j] >= cutoff))

            pass_rate_by_group[f"{item_name}_group1"] = pass1
            pass_rate_by_group[f"{item_name}_group2"] = pass2

            # Chi-square test for pass-rate difference
            table = np.array(
                [
                    [
                        int(np.sum(group1_scores[:, j] >= cutoff)),
                        int(np.sum(group1_scores[:, j] < cutoff)),
                    ],
                    [
                        int(np.sum(group2_scores[:, j] >= cutoff)),
                        int(np.sum(group2_scores[:, j] < cutoff)),
                    ],
                ]
            )
            if np.all(table > 0):
                _chi2, p, _, _ = stats.chi2_contingency(table)
            else:
                p = 1.0

            # Effect size (Cohen's h for proportions)
            effect_size = 2 * (np.arcsin(np.sqrt(pass2)) - np.arcsin(np.sqrt(pass1)))

            dif_results.append(
                DIFResult(
                    item=item_name,
                    dif_type="uniform" if p < 0.05 else "none",
                    effect_size=float(abs(effect_size)),
                    p_value=float(p),
                    is_significant=bool(p < 0.05 and abs(effect_size) > 0.2),
                )
            )

        # Overall impact ratio (average across items)
        overall_impact = float(
            np.mean(
                [
                    pass_rate_by_group[f"PRER-{j + 1}_group2"]
                    / max(pass_rate_by_group[f"PRER-{j + 1}_group1"], 1e-6)
                    for j in range(n_items)
                ]
            )
        )

        adverse_impact = bool(overall_impact < impact_ratio_min)  # 4/5 rule

        return FairnessResult(
            dif_results=dif_results,
            impact_ratio=overall_impact,
            adverse_impact=adverse_impact,
            pass_rate_by_group=pass_rate_by_group,
        )

    def multi_group_fairness(
        self,
        group_scores: dict[str, np.ndarray],
        cutoff: float = 0.5,
        impact_ratio_min: float = 0.8,
    ) -> FairnessResult:
        """Fairness analysis across multiple groups (e.g. 5 voices).

        Args:
            group_scores: Dict mapping group name to (participants x items).
            cutoff: Pass threshold.
            impact_ratio_min: 4/5-rule threshold.

        Returns:
            FairnessResult with multi-group comparison.
        """
        if not group_scores:
            raise ValueError("No groups provided")

        groups = list(group_scores.keys())
        n_items = group_scores[groups[0]].shape[1]

        for g, scores in group_scores.items():
            if scores.shape[1] != n_items:
                raise ValueError(f"Group {g} has different number of items")

        dif_results: list[DIFResult] = []
        pass_rate_by_group: dict[str, float] = {}

        for j in range(n_items):
            item_name = f"PRER-{j + 1}"

            for g in groups:
                pass_rate = float(np.mean(group_scores[g][:, j] >= cutoff))
                pass_rate_by_group[f"{item_name}_{g}"] = pass_rate

            table = np.array(
                [
                    [
                        int(np.sum(group_scores[g][:, j] >= cutoff)),
                        int(np.sum(group_scores[g][:, j] < cutoff)),
                    ]
                    for g in groups
                ]
            )
            if np.all(table > 0) and table.shape[0] >= 2:
                _chi2, p, _, _ = stats.chi2_contingency(table)
            else:
                _chi2, p = 0.0, 1.0

            # Effect size (Cramer's V)
            n = int(np.sum(table))
            min_dim = min(table.shape) - 1
            effect_size = float(np.sqrt(_chi2 / (n * min_dim))) if n > 0 and min_dim > 0 else 0.0

            dif_results.append(
                DIFResult(
                    item=item_name,
                    dif_type="uniform" if p < 0.05 else "none",
                    effect_size=effect_size,
                    p_value=float(p),
                    is_significant=bool(p < 0.05 and effect_size > 0.1),
                )
            )

        # Overall impact ratio (min pass rate / max pass rate across groups)
        all_pass_rates = [
            pass_rate_by_group[f"PRER-{j + 1}_{g}"] for j in range(n_items) for g in groups
        ]
        min_pass = min(all_pass_rates) if all_pass_rates else 0
        max_pass = max(all_pass_rates) if all_pass_rates else 1
        overall_impact = min_pass / max_pass if max_pass > 0 else 1.0

        adverse_impact = bool(overall_impact < impact_ratio_min)

        return FairnessResult(
            dif_results=dif_results,
            impact_ratio=float(overall_impact),
            adverse_impact=adverse_impact,
            pass_rate_by_group=pass_rate_by_group,
        )

    def analyze_fairness(
        self,
        records: list[PRERSTestRecord],
        group_key: str = "voice",
        cutoff: float = 0.5,
        impact_ratio_min: float = 0.8,
    ) -> FairnessResult:
        """Analyze fairness across groups defined by a record attribute.

        Args:
            records: PRERS test records.
            group_key: Attribute to group by (``"voice"`` or ``"session_id"``).
            cutoff: Pass threshold.
            impact_ratio_min: 4/5-rule threshold.

        Returns:
            FairnessResult.
        """
        groups: dict[str, list[PRERSTestRecord]] = {}
        for record in records:
            key = str(getattr(record, group_key, "unknown"))
            groups.setdefault(key, []).append(record)

        group_arrays: dict[str, np.ndarray] = {}
        dimensions = _canonical_dimensions(
            {r.dimension for record in records for r in record.responses}
        )

        for group_name, group_records in groups.items():
            scores, _ = build_item_matrix(group_records, dimensions=dimensions)
            group_arrays[group_name] = scores

        return self.multi_group_fairness(
            group_arrays, cutoff=cutoff, impact_ratio_min=impact_ratio_min
        )


# ============================================================
# Standard Setting Analysis (5.6.7)
# ============================================================


class StandardSettingAnalyzer:
    """Standard Setting / Cut Score Analysis for PRERS-11."""

    def angoff_method(self, expert_judgments: dict[str, float]) -> float:
        """Angoff standard setting method.

        Args:
            expert_judgments: Dict mapping item name to the probability
                that a minimally competent person answers it correctly.

        Returns:
            Cut score (average of expert judgments, 0-1).
        """
        if not expert_judgments:
            raise ValueError("No expert judgments provided")

        judgments = list(expert_judgments.values())
        cut_score = np.mean(judgments)
        return float(np.clip(cut_score, 0.0, 1.0))

    def bookmark_method(
        self,
        ordered_items: list[str],
        bookmark_index: int,
        item_parameters: dict[str, dict[str, float]],
    ) -> float:
        """Bookmark standard setting method.

        Args:
            ordered_items: Items ordered by difficulty (easiest first).
            bookmark_index: Index where the expert places the bookmark (0-based).
            item_parameters: IRT item parameters with difficulty.

        Returns:
            Cut score (probability at the bookmark location, 0-1).
        """
        if not ordered_items:
            raise ValueError("No items provided")

        if bookmark_index < 0 or bookmark_index >= len(ordered_items):
            raise ValueError("Bookmark index out of range")

        bookmarked_item = ordered_items[bookmark_index]
        if bookmarked_item in item_parameters and "difficulty" in item_parameters[bookmarked_item]:
            difficulty = item_parameters[bookmarked_item]["difficulty"]
            # Map difficulty to probability scale: p = 1 / (1 + exp(-theta))
            cut_score = 1 / (1 + np.exp(-difficulty))
        else:
            # Fallback: proportional position
            cut_score = (bookmark_index + 0.5) / len(ordered_items)

        return float(np.clip(cut_score, 0.0, 1.0))

    def define_performance_levels(
        self, item_scores: np.ndarray, n_levels: int = 3
    ) -> dict[str, float]:
        """Define performance levels using the percentile-based method.

        Args:
            item_scores: Participant x item score matrix.
            n_levels: Number of performance levels (e.g. 3).

        Returns:
            Dict mapping level name to cut score.
        """
        if item_scores.size == 0:
            raise ValueError("Empty item scores")

        total_scores = np.sum(item_scores, axis=1)
        max_score = item_scores.shape[1]
        normalized_scores = total_scores / max_score

        percentiles = np.linspace(0, 100, n_levels + 1)[1:-1]  # exclude 0 and 100
        cut_points = np.percentile(normalized_scores, percentiles)

        level_names = ["Basic", "Proficient", "Advanced", "Expert"][:n_levels]
        levels: dict[str, float] = {}
        for name, cp in zip(level_names, cut_points, strict=False):
            levels[name] = float(np.clip(cp, 0.0, 1.0))

        return levels

    def ebel_method(
        self, item_scores: np.ndarray, item_classifications: dict[str, str]
    ) -> dict[str, Any]:
        """Ebel standard setting method (content × difficulty classification).

        Args:
            item_scores: Participant x item score matrix.
            item_classifications: Dict mapping item to classification
                (e.g. ``"easy/essential"`` keys like ``essential``/``easy``).

        Returns:
            Dict with ``cut_score`` and ``classification_agreement``.
        """
        _n_p, n_items = item_scores.shape
        dimensions = [f"PRER-{j + 1}" for j in range(n_items)]

        class_props: dict[str, list[float]] = {}
        for j, dim in enumerate(dimensions):
            if dim in item_classifications:
                cls = item_classifications[dim]
                class_props.setdefault(cls, []).append(float(np.mean(item_scores[:, j])))

        weights = {
            "essential": 0.5,
            "important": 0.3,
            "nice_to_know": 0.2,
            "easy": 0.4,
            "moderate": 0.4,
            "difficult": 0.2,
        }

        weighted_sum = 0.0
        total_weight = 0.0
        for cls, props in class_props.items():
            w = weights.get(cls, 0.25)
            weighted_sum += float(np.mean(props)) * w
            total_weight += w

        cut_score = weighted_sum / total_weight if total_weight > 0 else 0.5

        return {
            "cut_score": float(np.clip(cut_score, 0.0, 1.0)),
            "classification_agreement": class_props,
        }


# ============================================================
# A/B Comparison Framework (5.6.10)
# ============================================================


@dataclass(frozen=True)
class DimensionComparison:
    """Statistical comparison of one PRERS dimension between conditions."""

    dimension: str
    mean_a: float
    mean_b: float
    difference: float  # mean_b - mean_a
    cohens_d: float
    hedges_g: float
    welch_p_value: float
    significant: bool
    ci_95_low: float
    ci_95_high: float
    n_a: int
    n_b: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-safe dictionary."""
        return {
            "dimension": self.dimension,
            "mean_a": self.mean_a,
            "mean_b": self.mean_b,
            "difference": self.difference,
            "cohens_d": self.cohens_d,
            "hedges_g": self.hedges_g,
            "welch_p_value": self.welch_p_value,
            "significant": self.significant,
            "ci_95_low": self.ci_95_low,
            "ci_95_high": self.ci_95_high,
            "n_a": self.n_a,
            "n_b": self.n_b,
        }


@dataclass(frozen=True)
class ABComparisonResult:
    """Full A/B comparison result across conditions and dimensions."""

    timestamp: str
    overall: DimensionComparison
    dimensions: dict[str, DimensionComparison]
    significant_count: int
    total_compared: int
    assessment: str  # b_superior | a_superior | no_diff | mixed | insufficient_data
    n_a: int
    n_b: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-safe dictionary."""
        return {
            "timestamp": self.timestamp,
            "overall": self.overall.to_dict(),
            "dimensions": {k: v.to_dict() for k, v in self.dimensions.items()},
            "significant_count": self.significant_count,
            "total_compared": self.total_compared,
            "assessment": self.assessment,
            "n_a": self.n_a,
            "n_b": self.n_b,
        }


def _effect_size_interpretation(d: float) -> str:
    """Interpret Cohen's d magnitude (Cohen/Cook conventions)."""
    abs_d = abs(d)
    if abs_d < 0.2:
        return "negligible"
    if abs_d < 0.5:
        return "small"
    if abs_d < 0.8:
        return "medium"
    return "large"


def _cohens_d(values_a: np.ndarray, values_b: np.ndarray) -> float:
    """Cohen's d (pooled SD) for two independent samples."""
    n_a, n_b = len(values_a), len(values_b)
    if n_a < 2 or n_b < 2:
        return 0.0
    var_a = np.var(values_a, ddof=1)
    var_b = np.var(values_b, ddof=1)
    pooled_var = ((n_a - 1) * var_a + (n_b - 1) * var_b) / (n_a + n_b - 2)
    pooled_sd = float(np.sqrt(pooled_var))
    if pooled_sd == 0:
        return 0.0
    return float((np.mean(values_b) - np.mean(values_a)) / pooled_sd)


def _hedges_g(values_a: np.ndarray, values_b: np.ndarray) -> float:
    """Hedges' g (small-sample correction of Cohen's d)."""
    d = _cohens_d(values_a, values_b)
    n = len(values_a) + len(values_b)
    if n <= 9:
        return float(d)
    j_correction = 1 - 3 / (4 * n - 9)
    return float(d * j_correction)


def _compare_dimension_values(
    values_a: np.ndarray,
    values_b: np.ndarray,
    dimension: str,
    alpha: float,
    rng: np.random.Generator,
) -> DimensionComparison:
    """Run Welch t-test + bootstrap CI + effect sizes for one dimension."""
    mean_a = float(np.mean(values_a))
    mean_b = float(np.mean(values_b))
    difference = mean_b - mean_a

    if len(values_a) >= 2 and len(values_b) >= 2 and np.std(values_a) + np.std(values_b) > 0:
        welch = stats.ttest_ind(values_a, values_b, equal_var=False)
        p_value = float(welch.pvalue) if not np.isnan(welch.pvalue) else 1.0
    else:
        p_value = 1.0

    # Bootstrap 95% CI of the mean difference
    diffs = values_b - values_a if len(values_a) == len(values_b) else None
    if diffs is not None and len(diffs) >= 2:
        bootstrap_means = np.array(
            [
                float(np.mean(rng.choice(diffs, size=len(diffs), replace=True)))
                for _ in range(2000)
            ]
        )
        ci_low, ci_high = np.percentile(bootstrap_means, [2.5, 97.5])
        ci_low, ci_high = float(ci_low), float(ci_high)
    else:
        ci_low = ci_high = difference

    return DimensionComparison(
        dimension=dimension,
        mean_a=mean_a,
        mean_b=mean_b,
        difference=difference,
        cohens_d=_cohens_d(values_a, values_b),
        hedges_g=_hedges_g(values_a, values_b),
        welch_p_value=p_value,
        significant=bool(p_value < alpha),
        ci_95_low=ci_low,
        ci_95_high=ci_high,
        n_a=len(values_a),
        n_b=len(values_b),
    )


def compare_conditions(
    condition_a_records: list[PRERSTestRecord],
    condition_b_records: list[PRERSTestRecord],
    *,
    alpha: float = 0.05,
    rng: np.random.Generator | None = None,
    min_samples: int = 2,
) -> ABComparisonResult:
    """A/B comparison framework (task 5.6.10).

    Compares two conditions (e.g. baseline vs treatment voice configuration)
    on every PRERS dimension present in both groups, plus the overall total
    score. Per dimension: Welch t-test significance, Cohen's d / Hedges' g
    effect sizes, and a bootstrap 95% CI of the mean difference.

    Args:
        condition_a_records: Records for condition A (control/baseline).
        condition_b_records: Records for condition B (treatment).
        alpha: Significance level.
        rng: Optional seeded generator for bootstrap reproducibility
            (default: ``numpy.random.default_rng(0)`` — deterministic).
        min_samples: Minimum records per condition for a meaningful test.

    Returns:
        ABComparisonResult; ``assessment == "insufficient_data"`` when a
        condition has fewer than ``min_samples`` records.
    """
    rng = rng if rng is not None else np.random.default_rng(0)
    timestamp = datetime.now(UTC).isoformat()

    n_a, n_b = len(condition_a_records), len(condition_b_records)

    if n_a < min_samples or n_b < min_samples:
        empty = DimensionComparison(
            dimension="overall",
            mean_a=0.0,
            mean_b=0.0,
            difference=0.0,
            cohens_d=0.0,
            hedges_g=0.0,
            welch_p_value=1.0,
            significant=False,
            ci_95_low=0.0,
            ci_95_high=0.0,
            n_a=n_a,
            n_b=n_b,
        )
        return ABComparisonResult(
            timestamp=timestamp,
            overall=empty,
            dimensions={},
            significant_count=0,
            total_compared=0,
            assessment="insufficient_data",
            n_a=n_a,
            n_b=n_b,
        )

    # Per-dimension score vectors (NaN-safe: only records with the response)
    dims_a: dict[str, list[float]] = {}
    dims_b: dict[str, list[float]] = {}
    for record in condition_a_records:
        for dim, score in _record_scores_by_dimension(record).items():
            dims_a.setdefault(dim, []).append(score)
    for record in condition_b_records:
        for dim, score in _record_scores_by_dimension(record).items():
            dims_b.setdefault(dim, []).append(score)

    shared_dims = _canonical_dimensions(set(dims_a) & set(dims_b))

    comparisons: dict[str, DimensionComparison] = {}
    for dim in shared_dims:
        values_a = np.array(dims_a[dim], dtype=float)
        values_b = np.array(dims_b[dim], dtype=float)
        comparisons[dim] = _compare_dimension_values(values_a, values_b, dim, alpha, rng)

    # Overall comparison on per-record total scores
    total_a = np.array(
        [sum(_record_scores_by_dimension(r).values()) for r in condition_a_records], dtype=float
    )
    total_b = np.array(
        [sum(_record_scores_by_dimension(r).values()) for r in condition_b_records], dtype=float
    )
    overall = _compare_dimension_values(total_a, total_b, "overall", alpha, rng)

    significant_count = sum(1 for c in comparisons.values() if c.significant)
    sig_improved = sum(1 for c in comparisons.values() if c.significant and c.difference > 0)
    sig_degraded = sum(1 for c in comparisons.values() if c.significant and c.difference < 0)

    if significant_count == 0:
        assessment = "no_significant_difference"
    elif sig_improved > len(comparisons) / 2:
        assessment = "b_superior"
    elif sig_degraded > len(comparisons) / 2:
        assessment = "a_superior"
    else:
        assessment = "mixed"

    return ABComparisonResult(
        timestamp=timestamp,
        overall=overall,
        dimensions=comparisons,
        significant_count=significant_count,
        total_compared=len(comparisons),
        assessment=assessment,
        n_a=n_a,
        n_b=n_b,
    )


# ============================================================
# Psychometric Validator (5.6.8) — integration, T10.2 gates
# ============================================================


def _load_config_fail_soft() -> PsychometricConfig:
    """Load the single-source psychometric.yaml; fall back to defaults."""
    try:
        return load_psychometric_config()
    except Exception as exc:  # fail-soft: library must import without config IO
        logger.warning("psychometric.yaml unavailable (%s); using frozen defaults", exc)
        return PsychometricConfig()


class PsychometricValidator:
    """Complete Psychometric Validation Suite for PRERS-11.

    Library class inside autonomy-core (NOT a service). T10.2: IRT/DIF/
    fairness/Angoff run only when the data supports them, gated by
    ``run_irt`` / ``run_dif`` flags and the single-source
    :class:`~autonomy_core.config.psychometric.PsychometricConfig`
    thresholds (IRT ≥ 50 participants, DIF groups ≥ 10, 4/5 rule).
    """

    def __init__(self, config: PsychometricConfig | None = None) -> None:
        self.config = config if config is not None else _load_config_fail_soft()
        self.ctt_analyzer = CTTReliabilityAnalyzer()
        self.irt_calibrator = IRTCalibrator()
        self.validity_analyzer = ValidityAnalyzer()
        self.dif_analyzer = DIFAnalyzer()
        self.fairness_analyzer = FairnessAnalyzer()
        self.standard_setting = StandardSettingAnalyzer()

    def validate(
        self,
        responses: list[PRERSTestRecord],
        item_scores: np.ndarray,
        external_criteria: dict[str, float] | None = None,
        group_key: str = "voice",
        cutoff: float | None = None,
        # T10.2: flags to enable advanced analyses only when data supports them
        run_irt: bool = False,
        run_dif: bool = False,
        min_participants_for_irt: int | None = None,
        expert_judgments: dict[str, float] | None = None,
        *,
        rng: np.random.Generator | None = None,
    ) -> PsychometricReport:
        """Run the psychometric validation pipeline.

        T10.2 conditional execution:
        - IRT: requires ``run_irt`` and ≥ ``min_participants_for_irt``
          (default: config ``irt_min_participants`` = 50) participants,
          ≥ 4 items, and a non-empty score matrix.
        - DIF/fairness: requires ``run_dif`` and ≥ 2 groups each with
          ≥ ``dif_min_group_size`` (default 10) participants.
        - Angoff: requires explicit ``expert_judgments``.

        Args:
            responses: PRERS test records (one per participant).
            item_scores: Participant x item score matrix (canonical order).
            external_criteria: Optional dimension → criterion mapping.
            group_key: Record attribute defining fairness groups.
            cutoff: Fairness pass threshold (default: config
                ``fairness_pass_cutoff``).
            run_irt: Enable IRT calibration (still data-gated).
            run_dif: Enable fairness/DIF analysis (still data-gated).
            min_participants_for_irt: Override config IRT minimum.
            expert_judgments: Optional Angoff expert judgments.
            rng: Optional seeded generator for validity analysis.

        Returns:
            PsychometricReport (CTT reliability always present).
        """
        if cutoff is None:
            cutoff = self.config.fairness_pass_cutoff
        if min_participants_for_irt is None:
            min_participants_for_irt = self.config.irt_min_participants

        n_participants = len(responses)
        n_items = item_scores.shape[1] if item_scores.size > 0 else 0

        # 1. Reliability (CTT) — always runs (G1 §7)
        reliability = self.ctt_analyzer.analyze_reliability(responses)

        # 2. IRT calibration — T10.2: only with sufficient data
        irt: IRTResult | None = None
        if run_irt and n_participants >= min_participants_for_irt and n_items >= 4:
            try:
                irt = self.irt_calibrator.calibrate_2pl(item_scores)
            except Exception as exc:  # fail-soft: never crash the weekly run
                logger.warning("IRT calibration failed: %s", exc)
                irt = None
        else:
            logger.info(
                "IRT skipped: participants=%s, items=%s, run_irt=%s, min=%s",
                n_participants,
                n_items,
                run_irt,
                min_participants_for_irt,
            )

        # 3. Validity evidence
        validity = self.validity_analyzer.analyze_validity(
            responses, external_criteria=external_criteria, rng=rng
        )

        # 4. Fairness/DIF — T10.2: only with sufficient group sizes
        fairness: FairnessResult | None = None
        if run_dif:
            groups: dict[str, int] = {}
            for record in responses:
                key = str(getattr(record, group_key, "unknown"))
                groups[key] = groups.get(key, 0) + 1
            if len(groups) >= 2 and all(
                n >= self.config.dif_min_group_size for n in groups.values()
            ):
                try:
                    fairness = self.fairness_analyzer.analyze_fairness(
                        responses, group_key=group_key, cutoff=cutoff
                    )
                    fairness.dif_analysis = self._run_dif_analyzer(responses, group_key, cutoff)
                except Exception as exc:  # fail-soft
                    logger.warning("Fairness/DIF analysis failed: %s", exc)
                    fairness = None
            else:
                logger.info(
                    "DIF skipped: groups=%s, sizes=%s", len(groups), list(groups.values())
                )
        if fairness is None:
            fairness = FairnessResult(
                dif_results=[], impact_ratio=1.0, adverse_impact=False, pass_rate_by_group={}
            )

        # 5. Standard setting — T10.2: Angoff only with expert judgments
        standard_setting: dict[str, Any] | None = None
        if expert_judgments:
            standard_setting = {"angoff_cut_score": self.standard_setting.angoff_method(
                expert_judgments
            )}
            if item_scores.size > 0:
                standard_setting["performance_levels"] = (
                    self.standard_setting.define_performance_levels(item_scores)
                )

        # 6. Weighted composite overall score — T10.2 weight redistribution
        has_irt = irt is not None
        has_fairness = fairness is not None and len(fairness.dif_results) > 0

        base_weights = {
            "reliability": 0.30,
            "irt_quality": 0.25,
            "validity": 0.25,
            "fairness": 0.20,
        }
        if not has_irt:
            base_weights["reliability"] += 0.15
            base_weights["validity"] += 0.10
        if not has_fairness:
            base_weights["reliability"] += 0.10
            base_weights["validity"] += 0.10
        total = sum(base_weights.values())
        weights = {k: v / total for k, v in base_weights.items()}

        overall_score = self._compute_overall_score(
            reliability, irt, validity, fairness, weights, has_irt, has_fairness
        )

        recommendations = self._generate_recommendations(
            reliability, irt, validity, fairness, has_irt=has_irt, has_fairness=has_fairness
        )

        return PsychometricReport(
            reliability=reliability,
            irt=irt,
            validity=validity,
            fairness=fairness,
            overall_score=overall_score,
            recommendations=recommendations,
            standard_setting=standard_setting,
            timestamp=datetime.now(UTC).isoformat(),
        )

    def _run_dif_analyzer(
        self, responses: list[PRERSTestRecord], group_key: str, cutoff: float
    ) -> dict[str, Any] | None:
        """Run MH + logistic DIF between the two largest groups (T10.2-gated).

        Returns:
            Serialized DIF analysis, or None when the comparison cannot run.
        """
        groups: dict[str, list[PRERSTestRecord]] = {}
        for record in responses:
            key = str(getattr(record, group_key, "unknown"))
            groups.setdefault(key, []).append(record)
        if len(groups) < 2:
            return None

        ordered = sorted(groups.values(), key=len, reverse=True)
        ref_records, focal_records = ordered[0], ordered[1]
        dimensions = _canonical_dimensions(
            {r.dimension for r in responses for r in r.responses}
        )
        ref_matrix, _ = build_item_matrix(ref_records, dimensions=dimensions)
        focal_matrix, _ = build_item_matrix(focal_records, dimensions=dimensions)

        mh = self.dif_analyzer.mantel_haenszel(ref_matrix, focal_matrix)
        lr = self.dif_analyzer.logistic_regression_dif(ref_matrix, focal_matrix)

        def _ser(results: dict[str, DIFResult]) -> dict[str, dict[str, Any]]:
            return {
                name: {
                    "dif_type": r.dif_type,
                    "effect_size": r.effect_size,
                    "p_value": r.p_value,
                    "is_significant": r.is_significant,
                }
                for name, r in results.items()
            }

        return {
            "reference_group_size": len(ref_records),
            "focal_group_size": len(focal_records),
            "cutoff": cutoff,
            "mantel_haenszel": _ser(mh),
            "logistic_regression": _ser(lr),
        }

    def _compute_overall_score(
        self,
        reliability: ReliabilityResult,
        irt: IRTResult | None,
        validity: ValidityResult,
        fairness: FairnessResult,
        weights: dict[str, float],
        has_irt: bool,
        has_fairness: bool,
    ) -> float:
        """Compute the weighted overall psychometric quality score."""
        rel_score = (
            reliability.cronbach_alpha + reliability.mcdonald_omega + reliability.split_half
        ) / 3

        # IRT quality (fit statistics) — T10.2: neutral default when absent
        irt_score = 0.5
        if has_irt and irt is not None:
            infit_values = [v["infit_mnsq"] for v in irt.fit_statistics.values()]
            outfit_values = [v["outfit_mnsq"] for v in irt.fit_statistics.values()]
            infit_score = 1.0 - np.mean([abs(i - 1.0) for i in infit_values])
            outfit_score = 1.0 - np.mean([abs(o - 1.0) for o in outfit_values])
            irt_score = float(np.clip((infit_score + outfit_score) / 2, 0.0, 1.0))

        # Validity component: high convergent, low discriminant
        conv_vals = list(validity.convergent_validity.values())
        disc_vals = list(validity.discriminant_validity.values())
        conv_score = float(np.mean([max(0, v) for v in conv_vals])) if conv_vals else 0.5
        disc_score = 1.0 - float(np.mean([abs(v) for v in disc_vals])) if disc_vals else 0.5
        validity_score = float(np.clip((conv_score + disc_score) / 2, 0.0, 1.0))

        # Fairness component — T10.2: neutral default when absent
        fairness_score = 0.5
        if has_fairness:
            fairness_score = 1.0 if not fairness.adverse_impact else 0.5
            fairness_score *= fairness.impact_ratio

        overall = (
            weights["reliability"] * rel_score
            + weights["irt_quality"] * irt_score
            + weights["validity"] * validity_score
            + weights["fairness"] * fairness_score
        )
        return float(np.clip(overall, 0.0, 1.0))

    def _generate_recommendations(
        self,
        reliability: ReliabilityResult,
        irt: IRTResult | None,
        validity: ValidityResult,
        fairness: FairnessResult,
        has_irt: bool = False,
        has_fairness: bool = False,
    ) -> list[str]:
        """Generate actionable recommendations (thresholds from config)."""
        recs: list[str] = []

        if reliability.cronbach_alpha < self.config.cronbach_alpha_min:
            recs.append(
                f"Low internal consistency (alpha={reliability.cronbach_alpha:.3f} < "
                f"{self.config.cronbach_alpha_min}): consider adding items or "
                f"reviewing item quality"
            )
        if reliability.mcdonald_omega < self.config.mcdonald_omega_min:
            recs.append(
                f"Low omega ({reliability.mcdonald_omega:.3f} < "
                f"{self.config.mcdonald_omega_min}): general factor may not explain "
                f"sufficient variance"
            )

        # IRT fit recommendations — T10.2: only if IRT available
        if has_irt and irt is not None:
            misfit_items = [
                item
                for item, fit in irt.fit_statistics.items()
                if fit["infit_mnsq"] > 1.3 or fit["outfit_mnsq"] > 1.3
            ]
            if misfit_items:
                recs.append(
                    f"Misfitting items (infit/outfit > 1.3): {', '.join(misfit_items)} — "
                    f"review or revise"
                )

        # Validity recommendations
        low_conv = [item for item, corr in validity.convergent_validity.items() if corr < 0.3]
        if low_conv:
            recs.append(
                f"Low convergent validity: {', '.join(low_conv)} — strengthen external "
                f"criterion alignment"
            )

        high_disc = [
            item for item, corr in validity.discriminant_validity.items() if abs(corr) > 0.5
        ]
        if high_disc:
            recs.append(
                f"High discriminant validity concern: {', '.join(high_disc)} — may correlate "
                f"with unrelated constructs"
            )

        # Fairness recommendations — T10.2: only if fairness data available
        if has_fairness:
            if fairness.adverse_impact:
                recs.append(
                    f"Adverse impact detected (impact ratio={fairness.impact_ratio:.3f}): "
                    f"review items for bias"
                )
            dif_items = [r.item for r in fairness.dif_results if r.is_significant]
            if dif_items:
                recs.append(
                    f"Significant DIF items: {', '.join(dif_items)} — consider item revision "
                    f"or separate calibration"
                )

        if not recs:
            recs.append("All psychometric indicators within acceptable ranges")

        return recs


# ============================================================
# Weekly runner — PRERS Baseline Collector integration (5.6.9)
# ============================================================


def samples_to_records(samples: Iterable[dict[str, Any]]) -> list[PRERSTestRecord]:
    """Convert PRERS Baseline Collector samples into test records.

    Samples are the hourly ``PRERSSample`` dicts persisted by
    ``autonomy_core.prers_baseline_collector`` (``prers_scores`` maps PRERS
    dimension → score). Records are grouped by ``session_id`` so one record
    aggregates all hourly samples of a session. Samples with an unknown
    dimension are skipped with a warning (single-source guard).

    Args:
        samples: Iterable of collector sample dicts.

    Returns:
        List of PRERSTestRecord, one per session_id.
    """
    by_session: dict[str, dict[str, float]] = {}
    voices: dict[str, str] = {}

    for sample in samples:
        if not isinstance(sample, dict):
            continue
        session_id = str(sample.get("session_id", "") or "unknown")
        context = sample.get("context") or {}
        voice = str(
            context.get("voice")
            or sample.get("voice")
            or sample.get("source")
            or "unknown"
        )
        session_scores = by_session.setdefault(session_id, {})
        voices[session_id] = voice

        for dim, score in (sample.get("prers_scores") or {}).items():
            if dim not in PRERS_DIMENSIONS:
                logger.warning("Skipping unknown PRERS dimension %r from baseline samples", dim)
                continue
            try:
                session_scores[dim] = float(score)
            except (TypeError, ValueError):
                logger.warning("Skipping non-numeric score for %r in session %s", dim, session_id)

    records: list[PRERSTestRecord] = []
    for session_id, scores in by_session.items():
        if not scores:
            continue
        responses = [
            PRERSItemResponse(
                voice=voices[session_id],
                dimension=dim,
                score=float(score),
                timestamp="",
                context={"source": "prers_baseline_collector"},
            )
            for dim, score in scores.items()
        ]
        records.append(
            PRERSTestRecord(voice=voices[session_id], responses=responses, session_id=session_id)
        )
    return records


def run_weekly_validation(
    state_file: Path = DEFAULT_BASELINE_STATE,
    output_dir: Path | None = None,
    config: PsychometricConfig | None = None,
    hindsight_retain: Callable[[dict[str, Any]], Any] | None = None,
    min_records: int = 2,
) -> dict[str, Any]:
    """Run the weekly psychometric validation (task 5.6.9).

    Pipeline: PRERS Baseline Collector samples (hourly, JSON state file) →
    :func:`samples_to_records` → :class:`PsychometricValidator` with
    T10.2 flags computed from the data → report JSON on disk + Hindsight
    payload (retained via ``hindsight_retain`` when injected, otherwise
    written to a pending file for the Hermes Agent tool system).

    Args:
        state_file: Baseline Collector state JSON (``samples`` list).
        output_dir: Report directory (default ``DEFAULT_REPORT_DIR``).
        config: Single-source config (default: load psychometric.yaml
            fail-soft).
        hindsight_retain: Optional ``hindsight_retain``-compatible callable.
        min_records: Minimum test records required to run (else the call
            returns ``status="insufficient_data"`` without side effects).

    Returns:
        Summary dict: ``status`` ("ok" | "insufficient_data" | "no_state_file"),
        ``report_path``, ``overall_score``, ``hindsight_retained``, plus
        T10.2 flag echoes.
    """
    cfg = config if config is not None else _load_config_fail_soft()
    output = Path(output_dir) if output_dir is not None else DEFAULT_REPORT_DIR

    if not Path(state_file).exists():
        logger.info("No baseline state file at %s — nothing to validate", state_file)
        return {
            "status": "no_state_file",
            "state_file": str(state_file),
            "report_path": None,
            "overall_score": None,
            "hindsight_retained": False,
        }

    try:
        state = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Baseline state unreadable (%s): %s", state_file, exc)
        return {
            "status": "no_state_file",
            "state_file": str(state_file),
            "error": str(exc),
            "report_path": None,
            "overall_score": None,
            "hindsight_retained": False,
        }

    samples = state.get("samples") if isinstance(state, dict) else None
    records = samples_to_records(samples or [])

    if len(records) < min_records:
        return {
            "status": "insufficient_data",
            "state_file": str(state_file),
            "n_samples": len(samples or []),
            "n_records": len(records),
            "min_records": min_records,
            "report_path": None,
            "overall_score": None,
            "hindsight_retained": False,
        }

    item_scores, dimensions = build_item_matrix(records)

    # T10.2 flags computed from the data (config thresholds as single source)
    group_sizes: dict[str, int] = {}
    for record in records:
        group_sizes[record.voice] = group_sizes.get(record.voice, 0) + 1
    run_irt = len(records) >= cfg.irt_min_participants
    run_dif = len(group_sizes) >= 2 and all(
        n >= cfg.dif_min_group_size for n in group_sizes.values()
    )

    validator = PsychometricValidator(config=cfg)
    report = validator.validate(
        records,
        item_scores,
        run_irt=run_irt,
        run_dif=run_dif,
        cutoff=cfg.fairness_pass_cutoff,
    )

    report_dict = report.to_dict()
    timestamp = datetime.now(UTC)
    report_path = output / f"psychometric_report_{timestamp.strftime('%Y%m%dT%H%M%SZ')}.json"
    output.mkdir(parents=True, exist_ok=True)

    hindsight_payload = {
        "kind": "psychometric_validation_report",
        "generated_at": timestamp.isoformat(),
        "source": cfg.samples_source,
        "schedule": {"cadence": cfg.schedule_cadence, "cron": cfg.schedule_cron,
                     "timer": cfg.systemd_timer},
        "n_records": len(records),
        "n_samples": len(samples or []),
        "t10_2_flags": {"run_irt": run_irt, "run_dif": run_dif},
        "report": report_dict,
    }

    report_path.write_text(
        json.dumps({"hindsight_payload": hindsight_payload, "summary": {
            "status": "ok",
            "overall_score": report.overall_score,
            "recommendations": report.recommendations,
        }}, indent=2),
        encoding="utf-8",
    )

    hindsight_retained = False
    if hindsight_retain is not None:
        try:
            hindsight_retain(hindsight_payload)
            hindsight_retained = True
        except Exception as exc:  # fail-soft: report on disk is the fallback
            logger.warning("hindsight_retain failed (%s); pending file written", exc)
    if not hindsight_retained:
        pending_name = f"psychometric_hindsight_pending_{timestamp.strftime('%Y%m%dT%H%M%SZ')}.json"
        pending = output / pending_name
        pending.write_text(json.dumps(hindsight_payload, indent=2), encoding="utf-8")

    return {
        "status": "ok",
        "state_file": str(state_file),
        "report_path": str(report_path),
        "overall_score": report.overall_score,
        "recommendations": report.recommendations,
        "n_records": len(records),
        "n_items": len(dimensions),
        "t10_2_flags": {"run_irt": run_irt, "run_dif": run_dif},
        "hindsight_retained": hindsight_retained,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``python -m autonomy_core.psychometric weekly-run``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="autonomy_core.psychometric",
        description="PRERS-11 psychometric validation (weekly runner, task 5.6.9)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    weekly = sub.add_parser("weekly-run", help="Run the weekly validation pipeline")
    weekly.add_argument("--state-file", type=Path, default=DEFAULT_BASELINE_STATE)
    weekly.add_argument("--output-dir", type=Path, default=DEFAULT_REPORT_DIR)
    weekly.add_argument("--min-records", type=int, default=2)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    result = run_weekly_validation(
        state_file=args.state_file,
        output_dir=args.output_dir,
        min_records=args.min_records,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("status") in ("ok", "insufficient_data", "no_state_file") else 1


if __name__ == "__main__":
    raise SystemExit(main())
