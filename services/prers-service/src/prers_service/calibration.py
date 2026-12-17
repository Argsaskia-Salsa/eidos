"""
IRT Calibration — MML-EM estimation of item parameters (2PL/3PL).

Phase 6.4 (ported from coupling-architecture ``prers/calibration.py``,
rebuilt on the eidos canonical schema per Decision 1 and persisted per the
Decision 4 ``calibration.json`` schema,
``docs/decisions/phase6/04-calibration-json-schema.md``).

Algorithm
---------
Marginal Maximum Likelihood via EM:

- **E-step** (6.4.2): posterior over a fixed Gauss-Hermite-style theta grid
  (uniform grid on ``[-4, 4]`` with normal-density prior weights) for every
  person, given the current item parameters. Graded (fractional) responses
  enter the likelihood as ``P^s · Q^(1−s)``, consistent with
  :mod:`prers_service.scoring`.
- **M-step** (6.4.3): per-item ``(a, b, c)`` updates via a damped Newton
  step (initial step 0.5, halving backtracking line search on the item
  Q-function) against the full expected information matrix — the
  off-diagonal ``a``/``c`` coupling is what keeps 3PL from crawling along
  the confounding ridge. Updates are clipped to the item bank bounds from
  :mod:`prers_service.items` so calibrated output feeds the bank directly.

Missing cells (items not administered in a session) are handled through a
boolean mask instead of zero-filling, which would bias difficulty estimates.

Model strings are ``"2PL"``/``"3PL"`` only (Decision 4 resolution 1);
``1PL`` is rejected — PRERS uses dichotomous graded responses and the
guessing parameter matters for reflective/categorical items.
"""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from prers_service.items import A_MAX, A_MIN, B_MAX, B_MIN, C_MAX, C_MIN

# Decision 4: calibration.json schema version. Additive changes (new optional
# keys) stay within version 1; removing/renaming keys or changing semantics
# bumps the version and requires an explicit migration function.
CALIBRATION_VERSION = 1

# Decision 4 resolution 1: 2PL/3PL only for the calibration schema.
SUPPORTED_MODELS = ("2PL", "3PL")

# Quadrature defaults (config carries irt_quadrature_points).
THETA_RANGE = (-4.0, 4.0)
DEFAULT_QUADRATURE_POINTS = 41
DEFAULT_MAX_ITERATIONS = 100
DEFAULT_CONVERGENCE_THRESHOLD = 1e-4

_LOGIT_EPS = 1e-12
_M_STEP_DAMPING = 0.5
_MAX_BACKTRACK = 15
_Q_ASCENT_TOL = 1e-12
_INFO_FLOOR = 1e-12
_SEM_THETA_BUCKETS = (-2.0, -1.0, 0.0, 1.0, 2.0)


@dataclass
class PopulationNorms:
    """Theta-distribution norms for ``calibration.json`` (Decision 4 #5).

    ``reliability`` stays ``None`` until the reliability module (6.5)
    supplies it; loaders tolerate null.
    """

    mean_theta: float = 0.0
    sd_theta: float = 0.0
    reliability: float | None = None
    sem_at_theta: dict[str, float] = field(default_factory=dict)


class CalibrationFileError(ValueError):
    """Raised for missing/malformed/version-incompatible calibration files."""


@dataclass
class CalibrationResult:
    """Outcome of one MML-EM calibration run (6.4.5).

    ``standard_errors`` / ``fit_statistics`` values may be ``None``
    (null-tolerant per Decision 4 #3/#4). ``ll_trajectory`` and
    ``param_change_norms`` carry the per-iteration convergence
    diagnostics (6.4.7); ``max_gradient`` is the final parameter-change
    norm and ``hessian_condition`` the condition number of the diagonal
    expected information at convergence. ``item_dimensions`` maps item
    ids to canonical PRER dimension ids (Decision 4 per-item
    ``dimension`` field); ``ability_estimates`` are NOT persisted
    (Decision 4 schema carries item parameters + norms only).
    """

    model: str
    item_parameters: dict[str, dict[str, float]]
    standard_errors: dict[str, dict[str, float | None]]
    fit_statistics: dict[str, dict[str, float | None]]
    n_responses: dict[str, int]
    ability_estimates: dict[str, float]
    dimension_coverage: dict[str, int]
    item_dimensions: dict[str, str]
    population_norms: PopulationNorms
    log_likelihood: float
    iterations: int
    converged: bool
    ll_trajectory: list[float]
    param_change_norms: list[float]
    max_gradient: float
    hessian_condition: float
    n_sessions: int
    created: datetime


class IRTcalibrator:
    """IRT parameter calibration using the MML-EM algorithm (6.4.1).

    Estimates discrimination (``a``), difficulty (``b``) and guessing
    (``c``) parameters from a person × item response matrix. Response
    values are graded scores in ``[0, 1]``; 0/1 matrices are the special
    case. Parameter updates are clipped to the item-bank bounds
    (``prers_service.items``) so results can be persisted back into the
    bank without violating its invariants.
    """

    def __init__(
        self,
        model: str = "3PL",
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
        convergence_threshold: float = DEFAULT_CONVERGENCE_THRESHOLD,
        quadrature_points: int = DEFAULT_QUADRATURE_POINTS,
    ) -> None:
        if model not in SUPPORTED_MODELS:
            msg = (
                f"calibration supports {SUPPORTED_MODELS} only "
                f"(Decision 4), got {model!r}"
            )
            raise ValueError(msg)
        if max_iterations < 1:
            msg = f"max_iterations must be >= 1, got {max_iterations}"
            raise ValueError(msg)
        if quadrature_points < 3:
            msg = f"quadrature_points must be >= 3, got {quadrature_points}"
            raise ValueError(msg)
        self.model = model
        self.max_iterations = max_iterations
        self.convergence_threshold = convergence_threshold
        self.quadrature_points = quadrature_points
        # Gauss-Hermite-style quadrature for theta integration (6.4.2).
        self._theta_points, self._theta_weights = self._generate_quadrature()

    # ------------------------------------------------------------------
    # Quadrature (6.4.2)
    # ------------------------------------------------------------------

    def _generate_quadrature(self) -> tuple[np.ndarray, np.ndarray]:
        """Uniform theta grid with normalized normal-prior density weights."""
        points = np.linspace(THETA_RANGE[0], THETA_RANGE[1], self.quadrature_points)
        weights = np.exp(-0.5 * points**2) / math.sqrt(2.0 * math.pi)
        total = weights.sum()
        if total <= 0.0 or not np.isfinite(total):
            weights = np.full(self.quadrature_points, 1.0 / self.quadrature_points)
        else:
            weights = weights / total
        return points, weights

    # ------------------------------------------------------------------
    # Response function (6.4.4)
    # ------------------------------------------------------------------

    def _irt_probability(self, theta: float, a: float, b: float, c: float) -> float:
        """3PL response function; ``c`` is ignored under the 2PL model."""
        if self.model == "2PL":
            c = 0.0
        z = float(np.clip(a * (theta - b), -50.0, 50.0))
        logistic = 1.0 / (1.0 + math.exp(-z))
        return c + (1.0 - c) * logistic

    def _probability_grid(self, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
        """``P[j, t]`` = response probability of item ``j`` at quadrature node ``t``."""
        logistic = self._logistic_grid(a, b)
        if self.model == "3PL":
            c_col = c[:, None]
            p = c_col + (1.0 - c_col) * logistic
        else:
            p = logistic
        return np.asarray(np.clip(p, _LOGIT_EPS, 1.0 - _LOGIT_EPS), dtype=float)

    def _logistic_grid(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Base logistic ``L[j, t]`` without the guessing parameter."""
        z = np.clip(
            a[:, None] * (self._theta_points[None, :] - b[:, None]), -50.0, 50.0
        )
        return np.asarray(1.0 / (1.0 + np.exp(-z)), dtype=float)

    def _item_local(
        self, aj: float, bj: float, cj: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
        """Item-local probabilities/derivatives on the quadrature grid — ``(T,)``.

        Returns ``(p, pq, dp_da, dp_db, dp_dc)``; ``dp_dc`` is ``None`` under
        the 2PL model. Single source of truth for the 3PL chain rule shared
        by the M-step Newton/Hessian construction, the marginal-SE
        computation and the Q backtracking target.
        """
        three_pl = self.model == "3PL"
        c_eff = cj if three_pl else 0.0
        theta = self._theta_points
        z = np.clip(aj * (theta - bj), -50.0, 50.0)
        logistic = 1.0 / (1.0 + np.exp(-z))
        p = c_eff + (1.0 - c_eff) * logistic if three_pl else logistic
        p = np.clip(p, _LOGIT_EPS, 1.0 - _LOGIT_EPS)
        pq = p * (1.0 - p)
        l_q = logistic * (1.0 - logistic)
        dp_da = (1.0 - c_eff) * l_q * (theta - bj)
        dp_db = -(1.0 - c_eff) * aj * l_q
        dp_dc = (1.0 - logistic) if three_pl else None
        return p, pq, dp_da, dp_db, dp_dc

    # ------------------------------------------------------------------
    # E-step (6.4.2)
    # ------------------------------------------------------------------

    def _e_step(
        self,
        matrix: np.ndarray,
        a: np.ndarray,
        b: np.ndarray,
        c: np.ndarray,
        mask: np.ndarray | None = None,
    ) -> np.ndarray:
        """Posterior over theta for every person: shape ``(n_persons, n_theta)``.

        ``mask`` marks administered cells (``True``); masked cells contribute
        nothing to the likelihood. Rows sum to 1 (prior × likelihood,
        normalized on the grid).
        """
        matrix = np.asarray(matrix, dtype=float)
        if matrix.ndim != 2:
            msg = f"response matrix must be 2-D, got shape {matrix.shape}"
            raise ValueError(msg)
        n_persons = matrix.shape[0]
        if n_persons == 0:
            return np.zeros((0, self.quadrature_points))

        p_grid = self._probability_grid(a, b, c)  # (J, T)
        log_p = np.log(p_grid)
        log_q = np.log(1.0 - p_grid)
        m = np.ones_like(matrix) if mask is None else np.asarray(mask, dtype=float)

        # log L[p, t] = Σ_j m·(s·logP + (1−s)·logQ)
        #             = Σ_j m·logQ + Σ_j (m·s)·(logP − logQ)
        log_lik = m @ log_q + (m * matrix) @ (log_p - log_q)
        log_post = log_lik + np.log(self._theta_weights)[None, :]
        log_post -= log_post.max(axis=1, keepdims=True)
        post = np.exp(log_post)
        post /= post.sum(axis=1, keepdims=True)
        return np.asarray(post, dtype=float)

    # ------------------------------------------------------------------
    # M-step (6.4.3)
    # ------------------------------------------------------------------

    def _marginal_standard_errors(
        self,
        matrix: np.ndarray,
        posteriors: np.ndarray,
        a: np.ndarray,
        b: np.ndarray,
        c: np.ndarray,
        item_ids: list[str],
        mask: np.ndarray | None = None,
    ) -> tuple[dict[str, dict[str, float | None]], float]:
        """Marginal standard errors + worst per-item information condition.

        ``SE(x_j) = sqrt([H_j^{-1}]_xx)`` where ``H_j`` is the FULL expected
        information matrix of item ``j`` at the converged parameters under
        the E-step posteriors. Inverting the full 2×2/3×3 block (instead of
        the diagonal ``1/sqrt(I_xx)``) matters under 3PL: ``a``, ``b`` and
        ``c`` are confounded, and diagonal-only SEs understate the
        uncertainty along the ridge by up to an order of magnitude. Items
        with (near-)zero information or a singular block get ``None``
        (null-tolerant per Decision 4 #3).

        Returns ``(standard_errors, worst_condition)`` — the condition
        number feeds ``CalibrationResult.hessian_condition``.
        """
        matrix = np.asarray(matrix, dtype=float)
        posteriors = np.asarray(posteriors, dtype=float)
        m = np.ones_like(matrix) if mask is None else np.asarray(mask, dtype=float)
        three_pl = self.model == "3PL"

        se: dict[str, dict[str, float | None]] = {}
        worst_condition = 0.0
        for j, iid in enumerate(item_ids):
            aj, bj = float(a[j]), float(b[j])
            cj = float(c[j]) if three_pl else 0.0
            p, pq, dp_da, dp_db, dp_dc = self._item_local(aj, bj, cj)

            # Posterior-weighted expected information cells: (n_persons, T)
            w = posteriors * m[:, j][:, None]
            info = w / pq[None, :]

            h_aa = float(np.sum(info * dp_da[None, :] ** 2))
            h_bb = float(np.sum(info * dp_db[None, :] ** 2))
            h_ab = float(np.sum(info * dp_da[None, :] * dp_db[None, :]))
            h_cc = 0.0
            if three_pl and dp_dc is not None:
                h_cc = float(np.sum(info * dp_dc[None, :] ** 2))
                h_ac = float(np.sum(info * dp_da[None, :] * dp_dc[None, :]))
                h_bc = float(np.sum(info * dp_db[None, :] * dp_dc[None, :]))
                hessian = np.array(
                    [[h_aa, h_ab, h_ac], [h_ab, h_bb, h_bc], [h_ac, h_bc, h_cc]]
                )
            else:
                hessian = np.array([[h_aa, h_ab], [h_ab, h_bb]])

            total_info = h_aa + h_bb + h_cc
            if total_info <= _INFO_FLOOR:
                se[iid] = {"se_a": None, "se_b": None, "se_c": None}
                continue
            try:
                inverse = np.linalg.inv(hessian)
            except np.linalg.LinAlgError:  # pragma: no cover — floor guards it
                se[iid] = {"se_a": None, "se_b": None, "se_c": None}
                continue
            if not np.all(np.isfinite(inverse)):  # pragma: no cover
                se[iid] = {"se_a": None, "se_b": None, "se_c": None}
                continue

            condition = float(np.linalg.cond(hessian))
            if math.isfinite(condition):
                worst_condition = max(worst_condition, condition)

            def _sqrt_diag(k: int, inverse: np.ndarray) -> float | None:
                var = float(inverse[k, k])
                return math.sqrt(var) if var > 0.0 else None

            se[iid] = {
                "se_a": _sqrt_diag(0, inverse),
                "se_b": _sqrt_diag(1, inverse),
                "se_c": _sqrt_diag(2, inverse) if three_pl else None,
            }
        return se, worst_condition

    def _item_q(
        self,
        w: np.ndarray,
        s: np.ndarray,
        aj: float,
        bj: float,
        cj: float,
    ) -> float:
        """Q-function of one item at candidate parameters under fixed posteriors.

        ``Q = Σ_p Σ_t w[p, t] · [s_p·log P_t + (1−s_p)·log(1−P_t)]`` — the
        objective the M-step Newton direction maximizes (backtracking target).
        """
        p = self._item_local(aj, bj, cj)[0]
        log_lik = s[:, None] * np.log(p)[None, :] + (1.0 - s[:, None]) * np.log(1.0 - p)[None, :]
        return float(np.sum(w * log_lik))

    def _m_step(
        self,
        matrix: np.ndarray,
        posteriors: np.ndarray,
        a: np.ndarray,
        b: np.ndarray,
        c: np.ndarray,
        mask: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
        """One damped Newton update of all item parameters (6.4.3).

        Per item the Q-function is maximized with a Newton step against the
        FULL 2×2/3×3 expected information matrix plus a backtracking line
        search (see :meth:`_newton_item_step`) — this preserves the EM
        ascent property even when the Hessian is ill-conditioned or a
        component is clipped at its bound.

        Returns ``(new_a, new_b, new_c, change_norm)`` where ``change_norm``
        is the max absolute parameter change (convergence diagnostic, 6.4.7).
        """
        matrix = np.asarray(matrix, dtype=float)
        posteriors = np.asarray(posteriors, dtype=float)
        m = np.ones_like(matrix) if mask is None else np.asarray(mask, dtype=float)
        three_pl = self.model == "3PL"

        new_a = a.copy()
        new_b = b.copy()
        new_c = c.copy()
        for j in range(len(a)):
            cj = float(c[j]) if three_pl else 0.0
            w = posteriors * m[:, j][:, None]
            proposed_a, proposed_b, proposed_c = self._newton_item_step(
                w, matrix[:, j], float(a[j]), float(b[j]), cj
            )
            new_a[j] = proposed_a
            new_b[j] = proposed_b
            if three_pl:
                new_c[j] = proposed_c

        change = max(
            float(np.max(np.abs(new_a - a))) if len(a) else 0.0,
            float(np.max(np.abs(new_b - b))) if len(b) else 0.0,
            float(np.max(np.abs(new_c - c))) if (three_pl and len(c)) else 0.0,
        )
        return new_a, new_b, new_c, change

    def _newton_item_step(
        self,
        w: np.ndarray,
        s: np.ndarray,
        aj: float,
        bj: float,
        cj: float,
    ) -> tuple[float, float, float]:
        """Backtracked damped-Newton update of ONE item's ``(a, b, c)``.

        Builds the full expected-information Hessian from the item-local
        derivatives (the off-diagonal ``a``/``c`` coupling is what keeps 3PL
        from crawling along the confounding ridge), solves ``H·Δ = g``
        (ridge-regularised, so zero-information items keep their place),
        then halves the step from 0.5 until the item Q-function stops
        decreasing. ``w`` holds this item's posterior weights,
        ``(n_persons, T)``; ``s`` the score column, ``(n_persons,)``.
        """
        three_pl = self.model == "3PL"
        p, pq, dp_da, dp_db, dp_dc = self._item_local(aj, bj, cj)

        # Posterior-weighted gradient and Hessian cells: (n_persons, T)
        score = w * (s[:, None] - p[None, :]) / pq[None, :]
        info = w / pq[None, :]
        h_aa = float(np.sum(info * dp_da[None, :] ** 2))
        h_bb = float(np.sum(info * dp_db[None, :] ** 2))
        h_ab = float(np.sum(info * dp_da[None, :] * dp_db[None, :]))

        if three_pl and dp_dc is not None:
            h_cc = float(np.sum(info * dp_dc[None, :] ** 2))
            h_ac = float(np.sum(info * dp_da[None, :] * dp_dc[None, :]))
            h_bc = float(np.sum(info * dp_db[None, :] * dp_dc[None, :]))
            hessian = np.array(
                [[h_aa, h_ab, h_ac], [h_ab, h_bb, h_bc], [h_ac, h_bc, h_cc]]
            )
            grad = np.array([
                float(np.sum(score * dp_da[None, :])),
                float(np.sum(score * dp_db[None, :])),
                float(np.sum(score * dp_dc[None, :])),
            ])
            current = np.array([aj, bj, cj])
            lower = np.array([A_MIN, B_MIN, C_MIN])
            upper = np.array([A_MAX, B_MAX, C_MAX])
        else:
            hessian = np.array([[h_aa, h_ab], [h_ab, h_bb]])
            grad = np.array([
                float(np.sum(score * dp_da[None, :])),
                float(np.sum(score * dp_db[None, :])),
            ])
            current = np.array([aj, bj])
            lower = np.array([A_MIN, B_MIN])
            upper = np.array([A_MAX, B_MAX])

        # Singularity-safe Newton solve (zero-information items keep place).
        ridge = np.eye(len(grad)) * 1e-10
        try:
            step = np.linalg.solve(hessian + ridge, grad)
        except np.linalg.LinAlgError:  # pragma: no cover — ridge keeps it PD
            step = np.zeros_like(grad)

        # Backtracking line search on Q: halve until Q does not decrease.
        q_current = self._item_q(w, s, aj, bj, cj)
        t = _M_STEP_DAMPING
        proposed = current  # fallback: hold position when no ascent found
        for _ in range(_MAX_BACKTRACK):
            candidate = np.clip(current + t * step, lower, upper)
            q_candidate = self._item_q(
                w, s, float(candidate[0]), float(candidate[1]),
                float(candidate[2]) if three_pl else cj,
            )
            if q_candidate >= q_current - _Q_ASCENT_TOL:
                proposed = candidate
                break
            t *= 0.5

        new_c = float(proposed[2]) if three_pl else cj
        return float(proposed[0]), float(proposed[1]), new_c

    # ------------------------------------------------------------------
    # Marginal log-likelihood (convergence monitoring, 6.4.7)
    # ------------------------------------------------------------------

    def _marginal_log_likelihood(
        self,
        matrix: np.ndarray,
        a: np.ndarray,
        b: np.ndarray,
        c: np.ndarray,
        mask: np.ndarray | None = None,
    ) -> float:
        """Marginal log-likelihood ``Σ_p log Σ_t w_t · Π_j P^s Q^(1−s)``."""
        matrix = np.asarray(matrix, dtype=float)
        if matrix.shape[0] == 0:
            return 0.0
        m = np.ones_like(matrix) if mask is None else np.asarray(mask, dtype=float)
        p_grid = self._probability_grid(a, b, c)
        log_p = np.log(p_grid)
        log_q = np.log(1.0 - p_grid)
        log_lik = m @ log_q + (m * matrix) @ (log_p - log_q)
        # log Σ_t w_t exp(ll[p, t]) — stable via logsumexp over the grid.
        per_person = log_lik + np.log(self._theta_weights)[None, :]
        max_per_person = per_person.max(axis=1)
        shifted = per_person - max_per_person[:, None]
        marginal = max_per_person + np.log(np.exp(shifted).sum(axis=1))
        return float(marginal.sum())

    def _as_params(self, initial: dict[str, dict[str, float]] | None,
                   item_ids: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Coerce ``initial_params`` (or defaults) into (a, b, c) arrays."""
        n = len(item_ids)
        if initial:
            a = np.array([initial.get(iid, {}).get("a", 1.0) for iid in item_ids], dtype=float)
            b = np.array([initial.get(iid, {}).get("b", 0.0) for iid in item_ids], dtype=float)
            c_default = 0.15 if self.model == "3PL" else 0.0
            c = np.array([initial.get(iid, {}).get("c", c_default) for iid in item_ids], dtype=float)
        else:
            a = np.ones(n)
            b = np.zeros(n)
            c = np.full(n, 0.15 if self.model == "3PL" else 0.0)
        a = np.clip(np.asarray(a, dtype=float), A_MIN, A_MAX)
        b = np.clip(np.asarray(b, dtype=float), B_MIN, B_MAX)
        c = np.clip(np.asarray(c, dtype=float), C_MIN, C_MAX)
        return a, b, c

    # ------------------------------------------------------------------
    # Fit statistics (6.4.7)
    # ------------------------------------------------------------------

    def _fit_statistics(
        self,
        matrix: np.ndarray,
        a: np.ndarray,
        b: np.ndarray,
        c: np.ndarray,
        thetas: np.ndarray,
        item_ids: list[str],
        mask: np.ndarray | None = None,
    ) -> dict[str, dict[str, float | None]]:
        """Infit/outfit MNSQ + p-value per item (ported from autonomy-core
        ``psychometric.py`` fit statistics, extended with a p-value).

        The outfit p-value uses the normal approximation of the outfit
        chi-square with ``df = n_responses``: ``z = (MNSQ·n − n)/√(2n)``.
        Items without any administered response get null statistics.
        """
        matrix = np.asarray(matrix, dtype=float)
        m = np.ones_like(matrix) if mask is None else np.asarray(mask, dtype=float)
        stats: dict[str, dict[str, float | None]] = {}
        for j, iid in enumerate(item_ids):
            z = np.clip(a[j] * (thetas - b[j]), -50.0, 50.0)
            logistic = 1.0 / (1.0 + np.exp(-z))
            p = c[j] + (1.0 - c[j]) * logistic if self.model == "3PL" else logistic
            p = np.clip(p, _LOGIT_EPS, 1.0 - _LOGIT_EPS)
            q = 1.0 - p
            cells = m[:, j]
            n_resp = float(cells.sum())
            if n_resp == 0.0:
                stats[iid] = {"infit_mnsq": None, "outfit_mnsq": None, "p_value": None}
                continue
            residual = matrix[:, j] - p
            w_info = (a[j] ** 2) * p * q  # 2PL information weighting
            infit_num = float(np.sum(cells * w_info * residual**2))
            infit_den = float(np.sum(cells * w_info))
            outfit_num = float(np.sum(cells * residual**2 / (p * q)))
            outfit_mnsq = outfit_num / n_resp
            infit_mnsq = infit_num / infit_den if infit_den > 0.0 else None
            zscore = (outfit_mnsq * n_resp - n_resp) / math.sqrt(2.0 * n_resp)
            p_value = math.erfc(abs(zscore) / math.sqrt(2.0))
            stats[iid] = {
                "infit_mnsq": infit_mnsq,
                "outfit_mnsq": outfit_mnsq,
                "p_value": min(1.0, max(0.0, p_value)),
            }
        return stats

    def _sem_at_theta(self, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> dict[str, float]:
        """Bucketed SEM(θ) = 1/√Σ a²PQ — the 2PL approximation used by
        :func:`prers_service.scoring.estimate_theta_map`."""
        out: dict[str, float] = {}
        for theta in _SEM_THETA_BUCKETS:
            info = 0.0
            for j in range(len(a)):
                p = self._irt_probability(theta, float(a[j]), float(b[j]), float(c[j]))
                info += a[j] ** 2 * p * (1.0 - p)
            out[f"{theta:.1f}"] = 1.0 / math.sqrt(max(info, 1e-9))
        return out

    # ------------------------------------------------------------------
    # Calibration driver (6.4.1)
    # ------------------------------------------------------------------

    def calibrate(
        self,
        response_matrix: np.ndarray,
        item_ids: list[str],
        person_ids: list[str],
        dimensions: list[str | None] | None = None,
        initial_params: dict[str, dict[str, float]] | None = None,
        mask: np.ndarray | None = None,
    ) -> CalibrationResult:
        """Run MML-EM and return the full :class:`CalibrationResult`.

        ``response_matrix`` is persons × items with graded scores in
        ``[0, 1]``. ``mask`` (optional, bool) marks administered cells;
        masked cells contribute nothing (no zero-fill bias). ``dimensions``
        is parallel to ``item_ids`` and feeds ``dimension_coverage``.
        """
        matrix = np.asarray(response_matrix, dtype=float)
        item_ids = list(item_ids)
        person_ids = list(person_ids)
        if matrix.ndim != 2:
            msg = f"response matrix must be 2-D, got shape {matrix.shape}"
            raise ValueError(msg)
        n_persons, n_items = matrix.shape
        if n_persons == 0:
            msg = "calibration needs at least one person"
            raise ValueError(msg)
        if n_items != len(item_ids):
            msg = (
                f"response matrix has {n_items} columns but "
                f"{len(item_ids)} item ids given"
            )
            raise ValueError(msg)
        if n_persons != len(person_ids):
            msg = (
                f"response matrix has {n_persons} rows but "
                f"{len(person_ids)} person ids given"
            )
            raise ValueError(msg)
        if len(set(item_ids)) != len(item_ids):
            msg = "duplicate item ids in calibration input"
            raise ValueError(msg)
        if dimensions is not None and len(dimensions) != n_items:
            msg = f"dimensions has {len(dimensions)} entries, expected {n_items}"
            raise ValueError(msg)
        if mask is not None:
            mask = np.asarray(mask, dtype=bool)
            if mask.shape != matrix.shape:
                msg = f"mask shape {mask.shape} != matrix shape {matrix.shape}"
                raise ValueError(msg)

        a, b, c = self._as_params(initial_params, item_ids)
        ll_prev = -math.inf
        ll_trajectory: list[float] = []
        change_norms: list[float] = []
        converged = False
        iterations = 0
        for it in range(self.max_iterations):
            posteriors = self._e_step(matrix, a, b, c, mask=mask)
            a, b, c, norm = self._m_step(matrix, posteriors, a, b, c, mask=mask)
            ll = self._marginal_log_likelihood(matrix, a, b, c, mask=mask)
            iterations = it + 1
            ll_trajectory.append(ll)
            change_norms.append(norm)
            if abs(ll - ll_prev) < self.convergence_threshold:
                converged = True
                break
            ll_prev = ll

        # Final EAP abilities at the converged parameters.
        posteriors = self._e_step(matrix, a, b, c, mask=mask)
        thetas = posteriors @ self._theta_points
        ability_estimates = {
            pid: float(theta) for pid, theta in zip(person_ids, thetas, strict=True)
        }

        # Marginal standard errors from the FULL per-item information
        # inverse + worst per-item information condition number (6.4.7).
        standard_errors, hessian_condition = self._marginal_standard_errors(
            matrix, posteriors, a, b, c, item_ids, mask=mask
        )

        fit_statistics = self._fit_statistics(matrix, a, b, c, thetas, item_ids, mask=mask)
        response_counts = (
            np.full(n_items, n_persons, dtype=int)
            if mask is None
            else mask.sum(axis=0)
        )
        n_responses = {iid: int(response_counts[j]) for j, iid in enumerate(item_ids)}

        dimension_coverage: dict[str, int] = {}
        item_dimensions: dict[str, str] = {}
        if dimensions is not None:
            for iid, dim in zip(item_ids, dimensions, strict=True):
                if not dim:
                    continue  # unknown dimension → omitted, null-tolerant
                item_dimensions[iid] = str(dim)
                dimension_coverage[str(dim)] = (
                    dimension_coverage.get(str(dim), 0) + 1
                )

        theta_arr = np.asarray(thetas, dtype=float)
        population_norms = PopulationNorms(
            mean_theta=float(theta_arr.mean()) if theta_arr.size else 0.0,
            sd_theta=float(theta_arr.std(ddof=1)) if theta_arr.size > 1 else 0.0,
            reliability=None,  # supplied by prers_service.reliability (6.5)
            sem_at_theta=self._sem_at_theta(a, b, c),
        )

        return CalibrationResult(
            model=self.model,
            item_parameters={
                iid: {"a": float(a[j]), "b": float(b[j]), "c": float(c[j])}
                for j, iid in enumerate(item_ids)
            },
            standard_errors=standard_errors,
            fit_statistics=fit_statistics,
            n_responses=n_responses,
            ability_estimates=ability_estimates,
            dimension_coverage=dimension_coverage,
            item_dimensions=item_dimensions,
            population_norms=population_norms,
            log_likelihood=ll_trajectory[-1] if ll_trajectory else 0.0,
            iterations=iterations,
            converged=converged,
            ll_trajectory=ll_trajectory,
            param_change_norms=change_norms,
            max_gradient=change_norms[-1] if change_norms else 0.0,
            hessian_condition=hessian_condition,
            n_sessions=n_persons,
            created=datetime.now(UTC),
        )


# Re-exported for downstream modules (calibration persistence, 6.4.6).
__all__ = [
    "CALIBRATION_VERSION",
    "CalibrationFileError",
    "CalibrationResult",
    "IRTcalibrator",
    "PopulationNorms",
    "SUPPORTED_MODELS",
    "THETA_RANGE",
    "DEFAULT_CONVERGENCE_THRESHOLD",
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_QUADRATURE_POINTS",
    "calibrate_from_sessions",
    "load_calibration",
    "save_calibration",
]


# =============================================================================
# 6.4.6 — Decision 4 persistence (atomic write, version-gated load)
# =============================================================================


def save_calibration(result: CalibrationResult, path: "str | Path") -> None:
    """Write ``result`` as Decision-4 ``calibration.json`` (version 1).

    Atomic: the payload lands in ``<path>.tmp`` and is then renamed over
    the target, so readers never observe a half-written file. ``created``
    is serialised as ISO-8601; null SEs / fit stats are written as JSON
    ``null`` (Decision 4 #3/#4). ``ability_estimates`` are intentionally
    NOT persisted — the schema carries item parameters and population
    norms only (per-person theta is recomputed on demand).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    items: dict[str, dict[str, object]] = {}
    for iid, params in result.item_parameters.items():
        se = result.standard_errors.get(iid, {})
        fit = result.fit_statistics.get(iid, {})
        items[iid] = {
            "dimension": result.item_dimensions.get(iid),
            "a": params["a"],
            "b": params["b"],
            "c": params["c"],
            "se_a": se.get("se_a"),
            "se_b": se.get("se_b"),
            "se_c": se.get("se_c"),
            "n_responses": result.n_responses.get(iid, 0),
            "fit_statistics": {
                "infit_mnsq": fit.get("infit_mnsq"),
                "outfit_mnsq": fit.get("outfit_mnsq"),
                "p_value": fit.get("p_value"),
            },
        }

    norms = result.population_norms
    data = {
        "version": CALIBRATION_VERSION,
        "created": result.created.isoformat(),
        "model": result.model,
        "n_sessions": result.n_sessions,
        "convergence": {
            "log_likelihood": result.log_likelihood,
            "iterations": result.iterations,
            "converged": result.converged,
            "max_gradient": result.max_gradient,
            "hessian_condition": result.hessian_condition,
            # Additive v1 keys (trajectory diagnostics, 6.4.7):
            "ll_trajectory": list(result.ll_trajectory),
            "param_change_norms": list(result.param_change_norms),
        },
        "items": items,
        "dimension_coverage": dict(result.dimension_coverage),
        "population_norms": {
            "mean_theta": norms.mean_theta,
            "sd_theta": norms.sd_theta,
            "reliability": norms.reliability,
            "sem_at_theta": dict(norms.sem_at_theta),
        },
    }

    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_calibration(path: "str | Path") -> CalibrationResult:
    """Load a Decision-4 ``calibration.json`` file (version 1 only).

    Raises :class:`CalibrationFileError` for unreadable files, malformed
    JSON, missing/incompatible ``version``, or item entries without
    ``a``/``b``/``c`` parameters. Optional keys (SEs, fit statistics,
    trajectories, population norms) degrade to ``None`` / ``{}`` /
    ``[]`` defaults — additive v1 files stay loadable. Per Decision 4,
    a future v2 must be served by an explicit migration function, never
    by loosening this loader.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CalibrationFileError(f"cannot read calibration file {path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise CalibrationFileError(f"{path}: calibration payload must be a JSON object")

    version = raw.get("version")
    if version != CALIBRATION_VERSION:
        raise CalibrationFileError(
            f"{path}: incompatible calibration version {version!r} "
            f"(expected {CALIBRATION_VERSION}); see "
            "docs/decisions/phase6/04-calibration-json-schema.md for the "
            "migration rule (additive keys stay v1; semantic changes bump "
            "the version with an explicit migration function)"
        )

    model = raw.get("model")
    if model not in SUPPORTED_MODELS:
        raise CalibrationFileError(f"{path}: unsupported model {model!r}")

    items_raw = raw.get("items")
    if not isinstance(items_raw, dict):
        raise CalibrationFileError(f"{path}: 'items' block missing or malformed")

    item_parameters: dict[str, dict[str, float]] = {}
    standard_errors: dict[str, dict[str, float | None]] = {}
    fit_statistics: dict[str, dict[str, float | None]] = {}
    n_responses: dict[str, int] = {}
    item_dimensions: dict[str, str] = {}
    for iid, entry in items_raw.items():
        if not isinstance(entry, dict) or not {"a", "b", "c"} <= set(entry):
            raise CalibrationFileError(
                f"{path}: item {iid!r} lacks required parameters (a/b/c)"
            )
        item_parameters[iid] = {
            "a": float(entry["a"]),
            "b": float(entry["b"]),
            "c": float(entry.get("c", 0.0) or 0.0),
        }
        standard_errors[iid] = {
            "se_a": entry.get("se_a"),
            "se_b": entry.get("se_b"),
            "se_c": entry.get("se_c"),
        }
        fit_raw = entry.get("fit_statistics") or {}
        fit_statistics[iid] = {
            "infit_mnsq": fit_raw.get("infit_mnsq"),
            "outfit_mnsq": fit_raw.get("outfit_mnsq"),
            "p_value": fit_raw.get("p_value"),
        }
        n_responses[iid] = int(entry.get("n_responses", 0) or 0)
        dimension = entry.get("dimension")
        if dimension is not None:
            item_dimensions[iid] = str(dimension)

    conv_raw = raw.get("convergence") or {}
    norms_raw = raw.get("population_norms") or {}
    norms = PopulationNorms(
        mean_theta=float(norms_raw.get("mean_theta", 0.0) or 0.0),
        sd_theta=float(norms_raw.get("sd_theta", 0.0) or 0.0),
        reliability=norms_raw.get("reliability"),
        sem_at_theta={
            str(k): float(v)
            for k, v in (norms_raw.get("sem_at_theta") or {}).items()
        },
    )

    created_raw = raw.get("created")
    if created_raw:
        try:
            created = datetime.fromisoformat(str(created_raw))
        except ValueError as exc:
            raise CalibrationFileError(f"{path}: bad 'created' timestamp") from exc
    else:
        created = datetime.now(UTC)

    return CalibrationResult(
        model=str(model),
        item_parameters=item_parameters,
        standard_errors=standard_errors,
        fit_statistics=fit_statistics,
        n_responses=n_responses,
        ability_estimates={},  # not persisted (Decision 4)
        dimension_coverage={
            str(k): int(v) for k, v in (raw.get("dimension_coverage") or {}).items()
        },
        item_dimensions=item_dimensions,
        population_norms=norms,
        log_likelihood=float(conv_raw.get("log_likelihood", 0.0) or 0.0),
        iterations=int(conv_raw.get("iterations", 0) or 0),
        converged=bool(conv_raw.get("converged", False)),
        ll_trajectory=[float(x) for x in (conv_raw.get("ll_trajectory") or [])],
        param_change_norms=[
            float(x) for x in (conv_raw.get("param_change_norms") or [])
        ],
        max_gradient=float(conv_raw.get("max_gradient", 0.0) or 0.0),
        hessian_condition=float(conv_raw.get("hessian_condition", 0.0) or 0.0),
        n_sessions=int(raw.get("n_sessions", 0) or 0),
        created=created,
    )


def calibrate_from_sessions(
    sessions: Sequence[Any],
    model: str = "3PL",
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    convergence_threshold: float = DEFAULT_CONVERGENCE_THRESHOLD,
    quadrature_points: int = DEFAULT_QUADRATURE_POINTS,
    initial_params: dict[str, dict[str, float]] | None = None,
) -> CalibrationResult:
    """Build the response matrix from ``TestSession`` objects and calibrate (6.4.5).

    Sessions are **duck-typed** on purpose: each only needs ``session_id``
    and ``responses`` (an iterable of mappings carrying ``item_id``,
    ``score`` and optionally ``dimension``). Importing the battery module
    here would create a cycle (the battery calls this function), so the
    contract is structural, not nominal.

    Rules:

    - Item columns are the union of item ids in first-seen order; repeated
      ids across sessions share a column.
    - ``score=None`` (or a missing cell) marks the cell absent — it is
      masked out of the M-step, never zero-filled.
    - Per-item dimensions come from the responses' ``dimension`` field when
      present; unknown dimensions are omitted (null-tolerant, Decision 4).
    - ``n_sessions`` counts every session, including response-less ones
      (their rows stay fully masked and only contribute the prior).

    Raises ``ValueError`` for an empty session list or sessions without any
    usable response.
    """
    if not sessions:
        raise ValueError("calibrate_from_sessions requires at least one session")

    def _field(resp: Any, name: str) -> Any:
        if isinstance(resp, dict):
            return resp.get(name)
        return getattr(resp, name, None)

    # Union of item ids in first-seen order + per-item dimensions.
    item_index: dict[str, int] = {}
    item_dimensions: dict[str, str] = {}
    for session in sessions:
        for resp in getattr(session, "responses", None) or []:
            iid = _field(resp, "item_id")
            if iid is None:
                continue
            iid = str(iid)
            if iid not in item_index:
                item_index[iid] = len(item_index)
            dim = _field(resp, "dimension")
            if dim and iid not in item_dimensions:
                item_dimensions[iid] = str(dim)

    if not item_index:
        raise ValueError(
            "calibrate_from_sessions requires at least one response with an item_id"
        )

    n_items = len(item_index)
    n_sessions = len(sessions)
    matrix = np.zeros((n_sessions, n_items), dtype=float)
    mask = np.zeros((n_sessions, n_items), dtype=bool)
    for p, session in enumerate(sessions):
        for resp in getattr(session, "responses", None) or []:
            iid = _field(resp, "item_id")
            if iid is None:
                continue
            j = item_index.get(str(iid))
            if j is None:
                continue
            score = _field(resp, "score")
            if score is None:
                continue  # null score = missing cell
            matrix[p, j] = float(score)
            mask[p, j] = True

    # Person ids: session ids, de-duplicated with an index suffix on clash.
    person_ids: list[str] = []
    seen: set[str] = set()
    for p, session in enumerate(sessions):
        sid = str(getattr(session, "session_id", None) or f"session_{p}")
        if sid in seen:
            sid = f"{sid}#{p}"
        seen.add(sid)
        person_ids.append(sid)

    item_ids = list(item_index)
    dimensions: list[str | None] = [item_dimensions.get(iid) for iid in item_ids]

    calibrator = IRTcalibrator(
        model=model,
        max_iterations=max_iterations,
        convergence_threshold=convergence_threshold,
        quadrature_points=quadrature_points,
    )
    return calibrator.calibrate(
        matrix,
        item_ids,
        person_ids,
        initial_params=initial_params,
        dimensions=dimensions,
        mask=mask,
    )


# =============================================================================
# 6.4.8 — CLI
# =============================================================================


def main(argv: Sequence[str] | None = None) -> int:
    """Calibration CLI (6.4.8).

    ``python -m prers_service.calibration --sessions <paths…> --output
    <path> [--model 2PL|3PL] [--max-iter N] [--tolerance X]``

    Session files are JSONL produced by
    :func:`prers_service.test_battery.save_session` (version-gated).
    Prints a JSON summary on success. Returns 0 on success, 1 on
    data/file errors; argparse handles usage errors with exit code 2.
    """
    # Lazy: test_battery imports this module at load time.
    from prers_service.test_battery import load_sessions  # noqa: PLC0415

    parser = argparse.ArgumentParser(
        prog="python -m prers_service.calibration",
        description="MML-EM IRT calibration from PRERS session JSONL files.",
    )
    parser.add_argument(
        "--sessions", nargs="+", required=True, help="session JSONL file paths"
    )
    parser.add_argument("--output", required=True, help="calibration.json output path")
    parser.add_argument("--model", choices=("2PL", "3PL"), default="3PL")
    parser.add_argument("--max-iter", type=int, default=DEFAULT_MAX_ITERATIONS)
    parser.add_argument(
        "--tolerance", type=float, default=DEFAULT_CONVERGENCE_THRESHOLD
    )
    args = parser.parse_args(argv)

    try:
        sessions = [s for path in args.sessions for s in load_sessions(path)]
        result = calibrate_from_sessions(
            sessions,
            model=args.model,
            max_iterations=args.max_iter,
            convergence_threshold=args.tolerance,
        )
        save_calibration(result, args.output)
    except (ValueError, OSError) as exc:
        print(f"calibration: {exc}", file=sys.stderr)  # noqa: T201 — CLI error channel
        return 1

    print(  # noqa: T201 — CLI stdout summary
        json.dumps(
            {
                "output": str(args.output),
                "model": result.model,
                "n_sessions": result.n_sessions,
                "n_items": len(result.item_parameters),
                "iterations": result.iterations,
                "converged": result.converged,
                "log_likelihood": result.log_likelihood,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
