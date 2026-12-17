"""
PRERS Scoring Engine — scores item responses with classical + IRT methods.

Phase 6.3 (ported from coupling-architecture ``prers/scoring.py``, rebuilt on
the canonical 11-dimension schema per Decision 1).

Scoring model
-------------
Each canonical PRER dimension has one registered scoring function
(:class:`ScoringRegistry`, 6.3.6). A scorer maps ``(item, response)`` to a
graded ``score ∈ [0, 1]`` and a boolean ``passed`` (``score >= 0.5``).

Numeric items accept either a dict of metric values (each ``scoring_key``
constraint ``min_<field>`` / ``max_<field>`` / ``<field>_range`` is evaluated
against ``response[field]``; the score is the fraction of satisfied
constraints) or a bare scalar when the key carries exactly one constraint.

Ability estimation (6.3.3) uses a fixed-grid Gauss-Hermite-style quadrature
over a normal prior: EAP (posterior mean) and MAP (posterior mode). Graded
scores enter the likelihood as fractional responses:
``log L = Σ s·log P(θ) + (1−s)·log(1−P(θ))``.
"""

import importlib.util
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from eidos_shared.types import PRERDimension

from prers_service.items import PRERSItem, get_item_by_id

# A scoring function: (item, response) -> (score in [0,1], passed).
ScoringFn = Callable[[PRERSItem, Any], tuple[float, bool]]

PASS_THRESHOLD = 0.5

# Quadrature defaults (overridable; config carries irt_quadrature_points).
DEFAULT_QUADRATURE_POINTS = 41
THETA_RANGE = (-4.0, 4.0)
_LOGIT_EPS = 1e-12


# =============================================================================
# IRT response function (6.3.3)
# =============================================================================


def irt_probability(theta: float, a: float, b: float, c: float = 0.0, model: str = "3PL") -> float:
    """IRT probability of a correct response at ability ``theta``.

    - ``3PL``: P(θ) = c + (1−c) / (1 + exp(−a(θ−b)))
    - ``2PL``: c is ignored
    - ``1PL``: a is forced to 1.0, c ignored (Rasch)
    """
    if model == "1PL":
        a = 1.0
        c = 0.0
    elif model == "2PL":
        c = 0.0
    exponent = -a * (theta - b)
    # Clamp to avoid overflow in exp for large |exponent|.
    exponent = max(-50.0, min(50.0, exponent))
    logistic = 1.0 / (1.0 + math.exp(exponent))
    return c + (1.0 - c) * logistic


# =============================================================================
# Data containers (6.3.1)
# =============================================================================


@dataclass
class ScoredResponse:
    """Scored response to a single PRERS test item."""

    item_id: str
    agent_id: str
    dimension: str  # canonical PRER-n id; "" when the item is unknown
    raw_response: Any
    score: float  # 0.0 - 1.0 (graded)
    passed: bool
    theta_estimate: float | None = None  # session-level IRT ability
    se_theta: float | None = None  # session-level standard error
    latency_ms: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict."""
        return {
            "item_id": self.item_id,
            "agent_id": self.agent_id,
            "dimension": self.dimension,
            "raw_response": self.raw_response,
            "score": self.score,
            "passed": self.passed,
            "theta_estimate": self.theta_estimate,
            "se_theta": self.se_theta,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp.isoformat(),
            "metadata": self.metadata,
            "error": self.error,
        }


@dataclass
class ItemResponse:
    """One raw response inside a test session (6.3.5 input)."""

    item_id: str
    raw_response: Any = None
    latency_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TestSessionInput:
    """A batch of responses to be scored together (6.3.5 input).

    Phase 6.6 will grow the full ``TestSession``; this input contract is the
    scoring-side view of it.
    """

    agent_id: str
    responses: list[ItemResponse] = field(default_factory=list)
    session_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


# =============================================================================
# Classical constraint evaluation
# =============================================================================


def _fraction_satisfied(metrics: dict[str, Any], scoring_key: dict[str, Any]) -> float:
    """Fraction of ``min_``/``max_``/``*_range`` constraints a metric dict meets."""
    satisfied = 0
    total = 0
    for key, bound in scoring_key.items():
        if key.endswith("_range") and isinstance(bound, (list, tuple)) and len(bound) == 2:
            stem = "value" if key == "target_range" else key[: -len("_range")]
            value = metrics.get(stem)
            total += 1
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if bound[0] <= value <= bound[1]:
                    satisfied += 1
        elif key.startswith("min_"):
            value = metrics.get(key[4:])
            total += 1
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= bound:
                satisfied += 1
        elif key.startswith("max_"):
            value = metrics.get(key[4:])
            total += 1
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value <= bound:
                satisfied += 1
        # Unrecognized constraint keys are ignored (documented leniency).
    if total == 0:
        return 0.0
    return satisfied / total


def _score_ordinal(response: Any, scoring_key: dict[str, Any]) -> float:
    """Ordinal responses: all min_/max_ integer constraints must hold."""
    if not isinstance(response, int) or isinstance(response, bool):
        return 0.0
    for key, bound in scoring_key.items():
        if key.startswith("min_") and response < bound:
            return 0.0
        if key.startswith("max_") and response > bound:
            return 0.0
        if key in ("min", "max"):
            if key == "min" and response < bound:
                return 0.0
            if key == "max" and response > bound:
                return 0.0
    return 1.0


def _score_against_key(item: PRERSItem, response: Any) -> float:
    """Graded classical score for one item response, in [0, 1]."""
    scoring_key = item.scoring_key
    response_type = item.expected_response_type

    if response_type == "boolean":
        if "expected" in scoring_key:
            return 1.0 if bool(response) == bool(scoring_key["expected"]) else 0.0
        return 1.0 if isinstance(response, bool) else 0.0

    if response_type == "categorical":
        if "expected" in scoring_key:
            return 1.0 if response == scoring_key["expected"] else 0.0
        if "valid_options" in scoring_key:
            return 1.0 if response in scoring_key["valid_options"] else 0.0
        return 1.0 if isinstance(response, str) and response else 0.0

    if response_type == "ordinal":
        return _score_ordinal(response, scoring_key)

    # numeric (default)
    if isinstance(response, dict):
        return _fraction_satisfied(response, scoring_key)
    if isinstance(response, (int, float)) and not isinstance(response, bool):
        # Bare coupling-arch style "min"/"max" constraints apply to scalars.
        if "min" in scoring_key and response < scoring_key["min"]:
            return 0.0
        if "max" in scoring_key and response > scoring_key["max"]:
            return 0.0
        prefixed = [
            (k, v) for k, v in scoring_key.items()
            if k.endswith("_range") or k.startswith(("min_", "max_"))
        ]
        if len(prefixed) == 1:
            key, bound = prefixed[0]
            if key.endswith("_range") and isinstance(bound, (list, tuple)) and len(bound) == 2:
                return 1.0 if bound[0] <= response <= bound[1] else 0.0
            if key.startswith("min_"):
                return 1.0 if response >= bound else 0.0
            if key.startswith("max_"):
                return 1.0 if response <= bound else 0.0
        if prefixed:
            # Multiple prefixed constraints need a per-field dict response.
            return 0.0
        return 1.0 if scoring_key else 0.0
    return 0.0


# =============================================================================
# Dimension scorers (6.3.2) — one per canonical dimension
# =============================================================================


def _pass(score: float) -> tuple[float, bool]:
    return score, score >= PASS_THRESHOLD


def score_objectness(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-1 Objectness: stable object metrics (count/stability/continuity)."""
    return _pass(_score_against_key(item, response))


def score_agentness(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-2 Agentness: voice attribution, agent detection, prediction rank."""
    return _pass(_score_against_key(item, response))


def score_geometry(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-3 Geometry: hierarchy depth/branching, clustering, nesting."""
    return _pass(_score_against_key(item, response))


def score_topology(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-4 Topology: path length, cycles, transition prediction."""
    return _pass(_score_against_key(item, response))


def score_numbers(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-5 Numbers: quantitative dimension (rejects free text)."""
    if isinstance(response, str):
        return 0.0, False
    return _pass(_score_against_key(item, response))


def score_social(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-6 Social: ethical activation, attribution consistency, interaction."""
    return _pass(_score_against_key(item, response))


def score_compositionality(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-7 Compositionality: primitive composition, tool chains, novelty."""
    return _pass(_score_against_key(item, response))


def score_abstraction(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-8 Abstraction: pattern coherence, meaning richness, generalization."""
    return _pass(_score_against_key(item, response))


def score_causal(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-9 Causal: causal trace completeness, counterfactuals, Granger."""
    return _pass(_score_against_key(item, response))


def score_meta_learning(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-10 Meta-learning: hypothesis validation, SOUL delta, adaptation."""
    return _pass(_score_against_key(item, response))


def score_reflexivity(item: PRERSItem, response: Any) -> tuple[float, bool]:
    """PRER-11 Reflexivity: self-report coherence, calibration, stability."""
    return _pass(_score_against_key(item, response))


_DIMENSION_SCORERS: dict[str, ScoringFn] = {
    "PRER-1": score_objectness,
    "PRER-2": score_agentness,
    "PRER-3": score_geometry,
    "PRER-4": score_topology,
    "PRER-5": score_numbers,
    "PRER-6": score_social,
    "PRER-7": score_compositionality,
    "PRER-8": score_abstraction,
    "PRER-9": score_causal,
    "PRER-10": score_meta_learning,
    "PRER-11": score_reflexivity,
}


# =============================================================================
# Scoring registry (6.3.6)
# =============================================================================


class ScoringRegistry:
    """Registry mapping canonical dimension ids to scoring functions."""

    def __init__(self) -> None:
        self._scorers: dict[str, ScoringFn] = {}

    def register(self, dimension: str, fn: ScoringFn) -> None:
        """Register (or replace) the scorer for one dimension."""
        PRERDimension(dimension)  # reject non-canonical ids
        self._scorers[dimension] = fn

    def get(self, dimension: str) -> ScoringFn | None:
        """Return the scorer for a dimension, or ``None``."""
        return self._scorers.get(dimension)

    def unregister(self, dimension: str) -> None:
        """Remove a dimension's scorer (no-op when absent)."""
        self._scorers.pop(dimension, None)

    def dimensions(self) -> list[str]:
        """All dimensions with a registered scorer."""
        return list(self._scorers)


def _import_module(source: str | Path):
    """Import a module from a filesystem path."""
    path = Path(source)
    spec = importlib.util.spec_from_file_location(f"prers_custom_scorers_{path.stem}", path)
    if spec is None or spec.loader is None:
        msg = f"cannot load scoring module from {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_scorers(source: "ScoringRegistry | str | Path", registry: "ScoringRegistry | None" = None) -> ScoringRegistry:
    """Load scoring functions into a registry (dynamic loading, 6.3.6).

    ``source`` is either:

    - a :class:`ScoringRegistry` — its scorers are copied into ``registry``;
    - a module object or ``.py`` path — the module must define
      ``register(registry)`` which populates the target registry.
    """
    target = registry if registry is not None else DEFAULT_REGISTRY
    if isinstance(source, ScoringRegistry):
        for dimension in source.dimensions():
            fn = source.get(dimension)
            if fn is not None:
                target.register(dimension, fn)
        return target
    module = source if not isinstance(source, (str, Path)) else _import_module(source)
    module.register(target)
    return target


def register_scorer(dimension: str, fn: ScoringFn, registry: ScoringRegistry | None = None) -> None:
    """Register one dimension scorer (default registry when none given)."""
    target = registry if registry is not None else DEFAULT_REGISTRY
    target.register(dimension, fn)


DEFAULT_REGISTRY = ScoringRegistry()
for _dim, _fn in _DIMENSION_SCORERS.items():
    DEFAULT_REGISTRY.register(_dim, _fn)


# =============================================================================
# IRT theta estimation (6.3.3)
# =============================================================================


def _quadrature_grid(n_points: int, theta_range: tuple[float, float] = THETA_RANGE) -> np.ndarray:
    """Uniform theta grid for posterior quadrature."""
    lo, hi = theta_range
    if n_points < 3:
        msg = f"quadrature needs >= 3 points, got {n_points}"
        raise ValueError(msg)
    return np.linspace(lo, hi, n_points)


def _log_likelihood_grid(
    items: list[PRERSItem],
    scores: list[float],
    thetas: np.ndarray,
    model: str,
) -> np.ndarray:
    """Log-likelihood of the score vector at every quadrature node."""
    log_lik = np.zeros(len(thetas))
    for item, raw_score in zip(items, scores, strict=True):
        score = min(1.0, max(0.0, float(raw_score)))
        probs = np.array([
            irt_probability(float(theta), item.a, item.b, item.c, model=model)
            for theta in thetas
        ])
        probs = np.clip(probs, _LOGIT_EPS, 1.0 - _LOGIT_EPS)
        log_lik += score * np.log(probs) + (1.0 - score) * np.log(1.0 - probs)
    return log_lik


def _posterior_weights(
    items: list[PRERSItem],
    scores: list[float],
    thetas: np.ndarray,
    prior_mean: float,
    prior_sd: float,
    model: str,
) -> np.ndarray:
    """Normalized posterior weights on the quadrature grid."""
    log_prior = -0.5 * ((thetas - prior_mean) / prior_sd) ** 2
    log_post = log_prior + _log_likelihood_grid(items, scores, thetas, model)
    log_post -= log_post.max()
    weights = np.exp(log_post)
    total = weights.sum()
    if total <= 0.0 or not np.isfinite(total):
        return np.full(len(thetas), 1.0 / len(thetas))
    return weights / total


def estimate_theta_eap(
    items: list[PRERSItem],
    scores: list[float],
    prior_mean: float = 0.0,
    prior_sd: float = 1.0,
    n_points: int = DEFAULT_QUADRATURE_POINTS,
    model: str = "3PL",
) -> tuple[float, float]:
    """Expected A Posteriori ability estimate: ``(theta, se_theta)``.

    Empty input returns the prior ``(prior_mean, prior_sd)``. Graded scores
    are treated as fractional responses (see module docstring).
    """
    if not items or not scores:
        return prior_mean, prior_sd
    thetas = _quadrature_grid(n_points)
    weights = _posterior_weights(items, scores, thetas, prior_mean, prior_sd, model)
    theta = float(np.sum(weights * thetas))
    variance = float(np.sum(weights * (thetas - theta) ** 2))
    se = math.sqrt(max(variance, 0.0))
    return theta, se


def estimate_theta_map(
    items: list[PRERSItem],
    scores: list[float],
    prior_mean: float = 0.0,
    prior_sd: float = 1.0,
    n_points: int = DEFAULT_QUADRATURE_POINTS,
    model: str = "3PL",
) -> tuple[float, float]:
    """Maximum A Posteriori ability estimate: ``(theta, se_theta)``.

    The mode is taken on the same quadrature grid; the standard error comes
    from Fisher information at the mode (2PL approximation ``a²·P·Q``).
    """
    if not items or not scores:
        return prior_mean, prior_sd
    thetas = _quadrature_grid(n_points)
    weights = _posterior_weights(items, scores, thetas, prior_mean, prior_sd, model)
    theta = float(thetas[int(np.argmax(weights))])
    info = 0.0
    for item in items:
        p = irt_probability(theta, item.a, item.b, item.c, model=model)
        info += item.a ** 2 * p * (1.0 - p)
    se = 1.0 / math.sqrt(max(info, 1e-9))
    return theta, se


# =============================================================================
# Scoring pipelines (6.3.4 / 6.3.5)
# =============================================================================


class PRERSScorer:
    """Automated PRERS scoring pipeline.

    ``score_response`` scores one item; ``score_test_session`` scores a whole
    session and attaches the session-level EAP ability estimate (and its
    standard error) to every scored response.
    """

    def __init__(self, registry: ScoringRegistry | None = None) -> None:
        self.registry = registry if registry is not None else DEFAULT_REGISTRY

    def score_response(
        self,
        item: PRERSItem,
        response: Any,
        agent_id: str = "",
        latency_ms: float = 0.0,
        metadata: dict[str, Any] | None = None,
    ) -> ScoredResponse:
        """Score a single item response (6.3.4).

        Never raises on malformed input: shape errors score 0.0 and are
        reported through ``ScoredResponse.error`` when the dimension has no
        registered scorer.
        """
        dimension = str(item.dimension)
        scorer = self.registry.get(dimension)
        if scorer is None:
            return ScoredResponse(
                item_id=item.id,
                agent_id=agent_id,
                dimension=dimension,
                raw_response=response,
                score=0.0,
                passed=False,
                latency_ms=latency_ms,
                metadata=metadata or {},
                error=f"no scorer registered for dimension {dimension}",
            )
        try:
            score, passed = scorer(item, response)
        except Exception as exc:  # noqa: BLE001 — malformed responses must not raise
            return ScoredResponse(
                item_id=item.id,
                agent_id=agent_id,
                dimension=dimension,
                raw_response=response,
                score=0.0,
                passed=False,
                latency_ms=latency_ms,
                metadata=metadata or {},
                error=f"scorer raised: {exc}",
            )
        return ScoredResponse(
            item_id=item.id,
            agent_id=agent_id,
            dimension=dimension,
            raw_response=response,
            score=float(score),
            passed=passed,
            latency_ms=latency_ms,
            metadata=metadata or {},
        )

    def score_test_session(
        self,
        session: TestSessionInput | dict[str, Any],
    ) -> list[ScoredResponse]:
        """Score a whole test session (6.3.5).

        Accepts a :class:`TestSessionInput` or the equivalent dict form
        (``{"agent_id": ..., "responses": [{"item_id", "response",
        "latency_ms"}]}``). Responses whose item id is unknown to the bank
        come back as error rows; the session EAP theta is attached to every
        successfully scored response.
        """
        agent_id, raw_responses = self._normalize_session(session)
        if not raw_responses:
            return []

        results: list[ScoredResponse] = []
        scored_items: list[PRERSItem] = []
        scored_values: list[float] = []
        for entry in raw_responses:
            item_id = entry.get("item_id", "")
            item = get_item_by_id(item_id)
            if item is None:
                results.append(ScoredResponse(
                    item_id=item_id,
                    agent_id=agent_id,
                    dimension="",
                    raw_response=entry.get("response"),
                    score=0.0,
                    passed=False,
                    latency_ms=float(entry.get("latency_ms", 0.0)),
                    error=f"unknown item id {item_id!r}",
                ))
                continue
            scored = self.score_response(
                item,
                entry.get("response"),
                agent_id=agent_id,
                latency_ms=float(entry.get("latency_ms", 0.0)),
                metadata=entry.get("metadata") or {},
            )
            results.append(scored)
            scored_items.append(item)
            scored_values.append(scored.score)

        if scored_items:
            theta, se = estimate_theta_eap(scored_items, scored_values)
            for scored in results:
                if scored.error is None:
                    scored.theta_estimate = theta
                    scored.se_theta = se
        return results

    @staticmethod
    def _normalize_session(
        session: TestSessionInput | dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
        """Coerce dict/object session forms into (agent_id, response dicts)."""
        if isinstance(session, dict):
            agent_id = str(session.get("agent_id", ""))
            entries: list[dict[str, Any]] = []
            for entry in session.get("responses", []):
                if isinstance(entry, dict):
                    entries.append(entry)
                else:  # ItemResponse inside a dict session
                    entries.append({
                        "item_id": entry.item_id,
                        "response": entry.raw_response,
                        "latency_ms": entry.latency_ms,
                        "metadata": entry.metadata,
                    })
            return agent_id, entries
        entries = [
            {
                "item_id": entry.item_id,
                "response": entry.raw_response,
                "latency_ms": entry.latency_ms,
                "metadata": entry.metadata,
            }
            for entry in session.responses
        ]
        return session.agent_id, entries
