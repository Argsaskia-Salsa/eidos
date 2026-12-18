"""
ExpectedFreeEnergy — epistemic + pragmatic value (Phase 4.14).

    G = epistemic_value + pragmatic_value

* **Pragmatic value** (risk / goal achievement): expected surprise — how far
  the predicted outcome deviates from the desired (acceptor) state across
  the valence/arousal/clarity channels, optionally precision-weighted.
  Drives exploitation.
* **Epistemic value** (ambiguity / information gain): uncertainty about
  outcomes — high when confidence is low, formation rate is low, or novelty
  is high. Drives exploration.

Lower G = preferred outcome (minimize expected free energy).

Active-inference reading — ``G = H[Q(o|s)] + E[log Q(o|s) - log P(o)]`` —
maps onto the grounding used here: the epistemic term proxies outcome-
distribution entropy ``H[Q(o|s)]`` (the confidence/formation/novelty
ambiguity mixture) and the pragmatic term proxies the expected
log-likelihood ratio against the desired outcome ``P(o)`` (the weighted
prediction error).

Semantics are aligned with the predict-learn service-side
``ExpectedFreeEnergy`` (Phase 4.8,
``services/predict-learn/src/predict_learn/free_energy.py``): same
:class:`FreeEnergyBreakdown` shape, ambiguity floor ``min_ambiguity = 0.1``,
channel weights default uniform (1/3 each after normalization), identical
``rank_candidates`` contract — so 4.11 CounterfactualPatch can rank with
either implementation interchangeably.

Precision weighting (Phase 4.7 ApperceptionLayer): per-channel precision
(inverse variance) modulates the pragmatic term — channel deviations are
scaled by precision (``PrecisionWeighting.weight_errors`` semantics from
predict-learn; storage clamp [0.1, 5.0]). Precision is ingested duck-typed
from apperception output via :meth:`absorb_apperception` (plain mappings,
``ApperceptionResult``-style ``metadata`` with ``precision_weight`` /
``precision.<channel>`` keys, or objects exposing ``get_precision``) — no
cross-service imports (ADR 003).

PredictStep horizon integration (Phase 4.8): :meth:`from_trajectory`
consumes a predict-learn ``Trajectory`` (horizon=5, discount=0.95 defaults)
and :meth:`compute_horizon_G` accepts raw per-step outcomes (mappings or
``TrajectoryStep``-like objects), accumulating discounted per-step G.

Config hook (Phase 4.1 — thresholds.yaml, fail-soft): ``risk_weights``
(valence/arousal/clarity) feeds the channel weights and ``ambiguity``
(min_ambiguity, confidence_weight/formation_weight/novelty_weight) feeds
the ambiguity mixture; values override constructor defaults when present
and valid (repo pattern — 4.5/4.12/4.13), missing/invalid fall back per-key
with a warning in :attr:`config_warnings`.

Affordance-candidate coupling selection (Phase 7.7 — ActivateStep):
:meth:`ExpectedFreeEnergy.select_coupling` minimizes G over an affordance
space (``generative_types.AffordanceSpace`` or any duck-typed equivalent)
and returns a blend vector over coupling targets — the coupling-selection
interface ``ActivateStep`` (7.2.8) consumes. The affordance space is
duck-typed (no runtime import — ADR 003, no import cycle with steps/).
Optional ``neuromodulator`` input modulates channel/ambiguity/risk weights
state-dependently (NE narrows the band toward protection/clarity, 5-HT
widens exploration/novelty, DA sharpens risk commitment); without it the
method uses the static configured weights and existing behavior is
unchanged (diff-based AC: new methods only).
"""

from __future__ import annotations

import copy
import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# Outcome channels (valence / arousal / clarity) — shared with predict-learn.
CHANNELS: tuple[str, ...] = ("valence", "arousal", "clarity")

# Precision storage clamp (matches predict-learn PrecisionWeighting).
PRECISION_CLIP: tuple[float, float] = (0.1, 5.0)

# Default per-channel risk weights (uniform; normalized to sum 1 → 1/3 each).
DEFAULT_CHANNEL_WEIGHTS: dict[str, float] = {
    "valence": 1.0,
    "arousal": 1.0,
    "clarity": 1.0,
}

# Default mixture weights for the ambiguity terms.
DEFAULT_AMBIGUITY_WEIGHTS: dict[str, float] = {
    "confidence": 1.0,
    "formation": 1.0,
    "novelty": 1.0,
}

DEFAULT_RISK_WEIGHT: float = 1.0
DEFAULT_EPISTEMIC_WEIGHT: float = 1.0
DEFAULT_MIN_AMBIGUITY: float = 0.1  # floor preventing over-exploitation (G1 §1)

# PredictStep horizon defaults (Phase 4.8: horizon=5, discount=0.95).
DEFAULT_HORIZON: int = 5
DEFAULT_DISCOUNT: float = 0.95

# Default desired (acceptor) state used by the ranking helpers.
DEFAULT_DESIRED_STATE: dict[str, float] = {
    "valence": 0.5,
    "arousal": 0.3,
    "clarity": 0.7,
}

# Phase 7.7 — neuromodulator weight modulation (select_coupling only).
# Levels are clipped to [0, 1]; the 0.5 baseline yields modulation factor 1.0.
NEUROMODULATOR_BASELINE: float = 0.5
NEUROMODULATOR_CHANNELS: tuple[str, ...] = (
    "serotonin",
    "dopamine",
    "norepinephrine",
)
# NE (arousal) above baseline: protective narrowing — clarity channel weight
# up, novelty ambiguity weight down (the affordance band narrows toward
# protection).
NE_CLARITY_GAIN: float = 1.0
NE_NOVELTY_SQUEEZE: float = 1.0
# 5-HT (flexibility) above baseline: exploration widening — novelty up.
HT_NOVELTY_GAIN: float = 1.0
# DA (motivation) above baseline: risk-weight commitment to outcomes.
DA_RISK_GAIN: float = 1.0

# Per-channel precision keys inside apperception metadata
# ("precision.valence" / "precision_arousal" / ...).
_PRECISION_KEY_RE = re.compile(
    r"^precision[._-]?(valence|arousal|clarity)$", re.IGNORECASE
)


@dataclass(frozen=True)
class FreeEnergyBreakdown:
    """Decomposition of expected free energy G (predict-learn compatible).

    Attributes:
        G: total expected free energy (lower is better).
        risk: pragmatic value term (expected surprise, unweighted).
        ambiguity: epistemic value term (outcome uncertainty, unweighted).
        pragmatic_value: risk_weight * risk.
        epistemic_value: ambiguity_weight * ambiguity.
    """

    G: float
    risk: float
    ambiguity: float
    pragmatic_value: float
    epistemic_value: float

    def to_dict(self) -> dict[str, float]:
        return {
            "G": self.G,
            "risk": self.risk,
            "ambiguity": self.ambiguity,
            "pragmatic_value": self.pragmatic_value,
            "epistemic_value": self.epistemic_value,
        }


@dataclass(frozen=True)
class HorizonFreeEnergy:
    """Discounted multi-step expected free energy (PredictStep horizon).

    Attributes:
        steps: per-step :class:`FreeEnergyBreakdown` (evaluated steps only).
        discounted_G: per-step ``discount ** step * G`` values.
        total_G: discounted sum of per-step G (the horizon objective).
        undiscounted_G: plain sum of per-step G.
        mean_G: undiscounted mean over evaluated steps (0.0 when none).
        horizon: number of evaluated steps.
        discount: per-step discount factor applied.
    """

    steps: list[FreeEnergyBreakdown]
    discounted_G: list[float]
    total_G: float
    undiscounted_G: float
    mean_G: float
    horizon: int
    discount: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": [s.to_dict() for s in self.steps],
            "discounted_G": list(self.discounted_G),
            "total_G": self.total_G,
            "undiscounted_G": self.undiscounted_G,
            "mean_G": self.mean_G,
            "horizon": self.horizon,
            "discount": self.discount,
        }


@dataclass(frozen=True)
class CouplingSelection:
    """Result of affordance-candidate G-minimization (Phase 7.7).

    Attributes:
        chosen_coupling: ``coupling_target`` of the lowest-G affordance
            (None when the space yielded no viable candidates).
        chosen_affordance: the affordance-like object itself (None when
            empty).
        blend_vector: coupling target → softmax weight over the candidates
            sharing that target (weights sum to ~1.0; several affordances
            on one coupling aggregate their weights — ready for activation
            mixing in ActivateStep).
        breakdown: :class:`FreeEnergyBreakdown` of the chosen candidate
            (None for an empty selection).
        ranked: per-candidate dicts (ascending G, stable ties), each with
            ``affordance``, ``coupling``, ``G``, ``risk``, ``ambiguity``,
            ``weight``, ``predicted_outcome``.
        n_candidates: number of candidates evaluated (after viability
            filtering).
    """

    chosen_coupling: str | None
    chosen_affordance: Any | None
    blend_vector: dict[str, float]
    breakdown: FreeEnergyBreakdown | None
    ranked: list[dict[str, Any]]
    n_candidates: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "chosen_coupling": self.chosen_coupling,
            "blend_vector": dict(self.blend_vector),
            "breakdown": self.breakdown.to_dict() if self.breakdown else None,
            "ranked": [
                {k: v for k, v in entry.items() if k not in ("affordance", "breakdown")}
                for entry in self.ranked
            ],
            "n_candidates": self.n_candidates,
        }


class ExpectedFreeEnergy:
    """Expected Free Energy (G) for active-inference action/goal evaluation.

    Args:
        risk_weight: weight on the pragmatic (risk) term.
        ambiguity_weight: weight on the epistemic (ambiguity) term.
        channel_weights: per-channel risk weights (valence/arousal/clarity);
            normalized to sum to 1 so risk stays in [0, ~max_error] at
            precision 1. None → uniform 1/3 (or thresholds.yaml
            ``risk_weights`` when a config is supplied).
        ambiguity_weights: mixture weights for the confidence/formation/
            novelty ambiguity terms; normalized to sum to 1. None → uniform
            (or thresholds.yaml ``ambiguity`` weights when supplied).
        min_ambiguity: floor preventing over-exploitation (ambiguity never
            below this). None → 0.1 (or thresholds.yaml ``ambiguity.
            min_ambiguity`` when supplied).
        horizon: default PredictStep horizon for multi-step evaluation
            (default 5).
        discount: default per-step discount in (0, 1] (default 0.95).
        precision: optional per-channel precision map (valence/arousal/
            clarity), clamped to [0.1, 5.0]; unknown keys ignored.
        config: duck-typed config exposing ``load_thresholds()``; the
            ``risk_weights`` / ``ambiguity`` sections override the
            constructor values when present (fail-soft, per-key warnings in
            :attr:`config_warnings`).

    Raises:
        ValueError: on non-numeric weights, invalid horizons/discounts, or
            out-of-range min_ambiguity.
    """

    def __init__(
        self,
        risk_weight: float = DEFAULT_RISK_WEIGHT,
        ambiguity_weight: float = DEFAULT_EPISTEMIC_WEIGHT,
        channel_weights: Mapping[str, float] | None = None,
        ambiguity_weights: Mapping[str, float] | None = None,
        min_ambiguity: float | None = None,
        horizon: int = DEFAULT_HORIZON,
        discount: float = DEFAULT_DISCOUNT,
        precision: Mapping[str, float] | None = None,
        config: Any | None = None,
    ) -> None:
        self.risk_weight: float = self._validated_non_negative("risk_weight", risk_weight)
        self.ambiguity_weight: float = self._validated_non_negative(
            "ambiguity_weight", ambiguity_weight
        )

        self.channel_weights: dict[str, float] = self._normalized_weights(
            "channel_weights", channel_weights, DEFAULT_CHANNEL_WEIGHTS
        )
        self.ambiguity_weights: dict[str, float] = self._normalized_weights(
            "ambiguity_weights", ambiguity_weights, DEFAULT_AMBIGUITY_WEIGHTS
        )

        if min_ambiguity is None:
            self.min_ambiguity: float = DEFAULT_MIN_AMBIGUITY
        else:
            self.min_ambiguity = self._validated_min_ambiguity(min_ambiguity)

        if not isinstance(horizon, int) or isinstance(horizon, bool) or horizon < 1:
            raise ValueError(f"horizon must be an int >= 1, got {horizon!r}")
        self.horizon: int = int(horizon)

        if not isinstance(discount, (int, float)) or isinstance(discount, bool):
            raise ValueError(f"discount must be numeric, got {discount!r}")
        if not (0.0 < float(discount) <= 1.0):
            raise ValueError(f"discount must be in (0, 1], got {discount!r}")
        self.discount: float = float(discount)

        #: Warnings accumulated while applying config overrides (fail-soft).
        self.config_warnings: list[str] = []
        self._load_error: str | None = None

        self.precision: dict[str, float] = {}
        if precision is not None:
            self.update_from_precision_map(precision)

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Pragmatic value (risk)
    # ------------------------------------------------------------------

    def compute_risk(
        self,
        predicted_outcome: Mapping[str, float],
        desired_state: Mapping[str, float],
        use_precision: bool = True,
    ) -> float:
        """Risk (pragmatic value): expected prediction error under the outcome.

        Weighted mean absolute deviation between predicted valence/arousal/
        clarity and the desired (acceptor) state. With ``use_precision``
        (default), each channel deviation is additionally scaled by the
        channel precision (ApperceptionLayer weighting; unset channels
        default to 1.0) — high-precision channels dominate the risk term.

        Args:
            predicted_outcome: predicted per-channel values (missing channels
                default to 0.0).
            desired_state: desired (acceptor) per-channel values (missing
                channels default to 0.0).
            use_precision: apply per-channel precision scaling (False →
                predict-learn-compatible unweighted risk).

        Returns:
            Risk >= 0.

        Raises:
            ValueError: on non-mapping inputs or non-numeric channel values.
        """
        predicted = self._validated_outcome("predicted_outcome", predicted_outcome)
        desired = self._validated_outcome("desired_state", desired_state)

        risk = 0.0
        for channel, weight in self.channel_weights.items():
            error = abs(predicted.get(channel, 0.0) - desired.get(channel, 0.0))
            precision = self.get_precision(channel) if use_precision else 1.0
            risk += weight * error * precision
        return float(risk)

    # ------------------------------------------------------------------
    # Epistemic value (ambiguity)
    # ------------------------------------------------------------------

    def compute_ambiguity(
        self,
        prediction_confidence: float,
        formation_rate: float = 1.0,
        novelty: float = 0.0,
    ) -> float:
        """Ambiguity (epistemic value): uncertainty about outcomes.

        High when confidence is low, formation rate is low, or novelty is
        high. Promotes exploration to reduce uncertainty (information gain
        proxy for ``H[Q(o|s)]``). Clamped to ``[min_ambiguity, 1.0]``.

        Args:
            prediction_confidence: forward-model confidence in [0, 1]
                (values outside are clamped).
            formation_rate: coupling formation rate (>= 0; shortfall below
                1.0 raises ambiguity).
            novelty: outcome novelty in [0, 1] (values outside are clamped).

        Returns:
            Ambiguity in ``[min_ambiguity, 1.0]``.

        Raises:
            ValueError: on non-numeric inputs.
        """
        confidence = self._validated_number("prediction_confidence", prediction_confidence)
        formation = self._validated_number("formation_rate", formation_rate)
        novelty_value = self._validated_number("novelty", novelty)

        base_ambiguity = 1.0 - max(0.0, min(1.0, confidence))
        formation_factor = max(0.0, 1.0 - formation)
        novelty_factor = max(0.0, min(1.0, novelty_value))

        w = self.ambiguity_weights
        ambiguity = (
            w["confidence"] * base_ambiguity
            + w["formation"] * formation_factor
            + w["novelty"] * novelty_factor
        )
        return float(max(self.min_ambiguity, min(1.0, ambiguity)))

    # ------------------------------------------------------------------
    # Total G
    # ------------------------------------------------------------------

    def compute_G(
        self,
        predicted_outcome: Mapping[str, float],
        desired_state: Mapping[str, float],
        prediction_confidence: float,
        formation_rate: float = 1.0,
        novelty: float = 0.0,
        use_precision: bool = True,
    ) -> FreeEnergyBreakdown:
        """Compute G = risk_weight * risk + ambiguity_weight * ambiguity.

        Args:
            predicted_outcome: predicted per-channel values.
            desired_state: desired (acceptor) per-channel values.
            prediction_confidence: forward-model confidence.
            formation_rate: coupling formation rate.
            novelty: outcome novelty.
            use_precision: apply per-channel precision scaling to risk.

        Returns:
            :class:`FreeEnergyBreakdown` with the full decomposition
            (G = pragmatic_value + epistemic_value).
        """
        risk = self.compute_risk(
            predicted_outcome, desired_state, use_precision=use_precision
        )
        ambiguity = self.compute_ambiguity(
            prediction_confidence, formation_rate, novelty
        )

        pragmatic = self.risk_weight * risk
        epistemic = self.ambiguity_weight * ambiguity
        return FreeEnergyBreakdown(
            G=float(pragmatic + epistemic),
            risk=float(risk),
            ambiguity=float(ambiguity),
            pragmatic_value=float(pragmatic),
            epistemic_value=float(epistemic),
        )

    # ------------------------------------------------------------------
    # Precision weighting (Phase 4.7 ApperceptionLayer integration)
    # ------------------------------------------------------------------

    def get_precision(self, channel: str) -> float:
        """Precision for a channel (unset channels → 1.0)."""
        return self.precision.get(channel, 1.0)

    def set_precision(self, channel: str, value: float) -> None:
        """Set per-channel precision, clamped to [0.1, 5.0].

        Raises:
            ValueError: on a non-numeric value.
        """
        number = self._validated_number("precision", value)
        lo, hi = PRECISION_CLIP
        self.precision[channel] = max(lo, min(hi, number))

    def get_all_precision(self) -> dict[str, float]:
        """Copy of all stored precision weights."""
        return dict(self.precision)

    def update_from_precision_map(self, precision_map: Mapping[str, float]) -> int:
        """Merge precision values from ApperceptionLayer (returns count applied).

        Accepts any mapping; only :data:`CHANNELS` keys are applied via
        :meth:`set_precision` (clamped). Unknown keys are ignored.

        Raises:
            ValueError: on a non-mapping input or non-numeric values.
        """
        if not isinstance(precision_map, Mapping):
            raise ValueError(
                "precision_map must be a mapping, got "
                f"{type(precision_map).__name__}"
            )
        applied = 0
        for channel, value in precision_map.items():
            if channel in CHANNELS:
                self.set_precision(channel, value)
                applied += 1
        return applied

    def absorb_apperception(self, source: Any) -> int:
        """Ingest precision weighting from an apperception output (duck-typed).

        Accepted shapes (checked in order):

        1. a :class:`~collections.abc.Mapping` channel → precision
           (delegates to :meth:`update_from_precision_map`);
        2. an object with a ``metadata`` mapping — per-channel keys
           ``precision.<channel>`` / ``precision_<channel>`` are applied,
           and a scalar ``precision_weight`` (ApperceptionLayer synthesis
           metadata) is applied to all three channels;
        3. an object exposing ``get_precision(channel)`` — each channel is
           queried and applied.

        Anything else yields 0 (fail-soft; no cross-service import, ADR 003).

        Returns:
            Number of precision channels applied.
        """
        if isinstance(source, Mapping):
            return self.update_from_precision_map(source)

        metadata = getattr(source, "metadata", None)
        if isinstance(metadata, Mapping):
            applied = 0
            scalar = metadata.get("precision_weight")
            if self._is_number(scalar):
                for channel in CHANNELS:
                    self.set_precision(channel, float(scalar))
                    applied += 1
            for key, value in metadata.items():
                match = _PRECISION_KEY_RE.match(str(key))
                if match and self._is_number(value):
                    self.set_precision(match.group(1).lower(), float(value))
                    applied += 1
            if applied:
                return applied

        getter = getattr(source, "get_precision", None)
        if callable(getter):
            applied = 0
            for channel in CHANNELS:
                try:
                    value = getter(channel)
                except Exception:  # fail-soft per channel
                    continue
                if self._is_number(value):
                    self.set_precision(channel, float(value))
                    applied += 1
            return applied

        return 0

    # ------------------------------------------------------------------
    # PredictStep horizon integration (Phase 4.8)
    # ------------------------------------------------------------------

    def compute_horizon_G(
        self,
        step_outcomes: Sequence[Mapping[str, float] | Any],
        desired_state: Mapping[str, float],
        prediction_confidence: float | Sequence[float],
        formation_rate: float = 1.0,
        novelty: float = 0.0,
        horizon: int | None = None,
        discount: float | None = None,
        use_precision: bool = True,
    ) -> HorizonFreeEnergy:
        """Discounted multi-step expected free energy over a rollout.

        Per-step G is computed with :meth:`compute_G` and discounted by
        ``discount ** step`` (PredictStep semantics: horizon=5,
        discount=0.95). ``total_G`` is the discounted sum — the horizon
        objective a plan is ranked by.

        Args:
            step_outcomes: per-step predicted outcomes — mappings with
                valence/arousal/clarity keys, or ``TrajectoryStep``-like
                objects exposing ``predicted_valence``/``predicted_arousal``/
                ``predicted_clarity`` (e.g. predict-learn rollouts).
            desired_state: desired (acceptor) per-channel values.
            prediction_confidence: scalar confidence, or one value per step
                (length must match ``step_outcomes``).
            formation_rate: coupling formation rate (scalar or per-step).
            novelty: outcome novelty (scalar or per-step).
            horizon: number of steps to evaluate; None → all given steps.
                Values above the step count are truncated to it.
            discount: per-step discount in (0, 1]; None → instance default.
            use_precision: apply per-channel precision scaling to risk.

        Returns:
            :class:`HorizonFreeEnergy` with per-step breakdowns and the
            discounted total. An empty ``step_outcomes`` yields zero totals
            and ``horizon = 0``.

        Raises:
            ValueError: on invalid step shapes, confidence-length mismatch,
                horizon < 1, or discount outside (0, 1].
        """
        if horizon is not None:
            if not isinstance(horizon, int) or isinstance(horizon, bool) or horizon < 1:
                raise ValueError(f"horizon must be an int >= 1, got {horizon!r}")

        if discount is None:
            discount_value = self.discount
        else:
            if not isinstance(discount, (int, float)) or isinstance(discount, bool):
                raise ValueError(f"discount must be numeric, got {discount!r}")
            discount_value = float(discount)
        if not (0.0 < discount_value <= 1.0):
            raise ValueError(f"discount must be in (0, 1], got {discount!r}")

        steps = [self._normalize_step(item) for item in step_outcomes]
        if not steps:
            return HorizonFreeEnergy(
                steps=[],
                discounted_G=[],
                total_G=0.0,
                undiscounted_G=0.0,
                mean_G=0.0,
                horizon=0,
                discount=float(discount_value),
            )

        effective_horizon = min(int(horizon), len(steps)) if horizon is not None else len(steps)

        confidences = self._expand_per_step(
            "prediction_confidence", prediction_confidence, len(steps)
        )
        formations = self._expand_per_step("formation_rate", formation_rate, len(steps))
        novelties = self._expand_per_step("novelty", novelty, len(steps))

        breakdowns: list[FreeEnergyBreakdown] = []
        discounted: list[float] = []
        for index in range(effective_horizon):
            step = index + 1  # 1-based, PredictStep convention
            breakdown = self.compute_G(
                predicted_outcome=steps[index],
                desired_state=desired_state,
                prediction_confidence=confidences[index],
                formation_rate=formations[index],
                novelty=novelties[index],
                use_precision=use_precision,
            )
            breakdowns.append(breakdown)
            discounted.append((discount_value**step) * breakdown.G)

        undiscounted = sum(b.G for b in breakdowns)
        return HorizonFreeEnergy(
            steps=breakdowns,
            discounted_G=discounted,
            total_G=float(sum(discounted)),
            undiscounted_G=float(undiscounted),
            mean_G=float(undiscounted / len(breakdowns)),
            horizon=int(effective_horizon),
            discount=float(discount_value),
        )

    def from_trajectory(
        self,
        trajectory: Any,
        desired_state: Mapping[str, float],
        prediction_confidence: float | Sequence[float],
        formation_rate: float = 1.0,
        novelty: float = 0.0,
        use_precision: bool = True,
    ) -> HorizonFreeEnergy:
        """Evaluate a predict-learn ``Trajectory`` (duck-typed).

        Accepts any object exposing ``steps`` (each a mapping or a
        ``TrajectoryStep``-like object with ``predicted_valence`` /
        ``predicted_arousal`` / ``predicted_clarity``). The trajectory's own
        ``horizon`` and ``discount`` attributes are used as defaults when
        valid (predict-learn: 5 and 0.95); otherwise the instance defaults
        apply.

        Raises:
            ValueError: when ``trajectory`` exposes no usable ``steps``.
        """
        steps = getattr(trajectory, "steps", None)
        if steps is None:
            raise ValueError("trajectory must expose a .steps sequence")
        try:
            step_list = list(steps)
        except TypeError as exc:
            raise ValueError(
                f"trajectory.steps must be iterable, got {steps!r}"
            ) from exc

        trajectory_horizon = getattr(trajectory, "horizon", None)
        horizon = (
            int(trajectory_horizon)
            if isinstance(trajectory_horizon, int)
            and not isinstance(trajectory_horizon, bool)
            and trajectory_horizon >= 1
            else None
        )
        trajectory_discount = getattr(trajectory, "discount", None)
        discount = (
            float(trajectory_discount)
            if isinstance(trajectory_discount, (int, float))
            and not isinstance(trajectory_discount, bool)
            and 0.0 < float(trajectory_discount) <= 1.0
            else None
        )

        return self.compute_horizon_G(
            step_outcomes=step_list,
            desired_state=desired_state,
            prediction_confidence=prediction_confidence,
            formation_rate=formation_rate,
            novelty=novelty,
            horizon=horizon,
            discount=discount,
            use_precision=use_precision,
        )

    # ------------------------------------------------------------------
    # Ranking (4.11 CounterfactualPatch / 4.15 exploration)
    # ------------------------------------------------------------------

    def rank_candidates(self, candidates: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Rank action/goal candidates by expected free energy (lowest G first).

        Each candidate mapping must carry ``predicted_outcome`` and
        ``prediction_confidence``; optionally ``desired_state`` (default
        :data:`DEFAULT_DESIRED_STATE`), ``formation_rate`` (default 1.0) and
        ``novelty`` (default 0.0). Predict-learn-compatible contract — 4.11
        CounterfactualPatch can rank with either implementation.

        Returns:
            New list of dicts, each with an added ``free_energy`` key
            (:class:`FreeEnergyBreakdown`), sorted ascending by G.

        Raises:
            ValueError: on a non-mapping candidate or missing/invalid fields.
        """
        ranked: list[dict[str, Any]] = []
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                raise ValueError(
                    f"candidates must be mappings, got {type(candidate).__name__}"
                )
            breakdown = self.compute_G(
                predicted_outcome=candidate.get("predicted_outcome", {}),
                desired_state=candidate.get("desired_state", DEFAULT_DESIRED_STATE),
                prediction_confidence=self._validated_number(
                    "prediction_confidence", candidate.get("prediction_confidence", 0.5)
                ),
                formation_rate=self._validated_number(
                    "formation_rate", candidate.get("formation_rate", 1.0)
                ),
                novelty=self._validated_number("novelty", candidate.get("novelty", 0.0)),
            )
            enriched = dict(candidate)
            enriched["free_energy"] = breakdown
            ranked.append(enriched)
        ranked.sort(key=lambda c: c["free_energy"].G)
        return ranked

    def rank_by_epistemic_value(
        self, candidates: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Rank candidates by epistemic value (information gain), highest first.

        Exploration mode for the PredictStep: the most informative (highest
        ambiguity-weighted) candidates lead. Ties keep input order (stable
        sort). Same candidate contract and ``free_energy`` enrichment as
        :meth:`rank_candidates`.
        """
        ranked = self.rank_candidates(candidates)
        ranked.sort(key=lambda c: -c["free_energy"].epistemic_value)
        return ranked

    # ------------------------------------------------------------------
    # Affordance-candidate coupling selection (Phase 7.7 — ActivateStep)
    # ------------------------------------------------------------------

    def select_coupling(
        self,
        affordance_space: Any,
        fs_id: str | None = None,
        desired_state: Mapping[str, float] | None = None,
        neuromodulator: Any | None = None,
        prediction_confidence: float = 0.7,
        formation_rate: float = 1.0,
        novelty: float = 0.0,
        temperature: float = 1.0,
        viable_only: bool = True,
    ) -> CouplingSelection:
        """G-minimization over affordance candidates → blend vector.

        Phase 7.7 extension for ``ActivateStep`` (7.2.8). Each affordance
        candidate (``generative_types.AffordanceVector`` or any duck-typed
        equivalent exposing ``coupling_target`` / ``valence_potential`` /
        ``clarity_cost`` / ``effort_estimate``) is mapped to a predicted
        outcome channel vector::

            valence = clip01((valence_potential + 1) / 2)  # [-1, 1] → [0, 1]
            arousal = clip01(effort_estimate)              # effort = engagement
            clarity = clip01(1 - clarity_cost)             # cost erodes clarity

        and scored with the existing :meth:`compute_G` contract (risk vs
        desired/acceptor state + ambiguity from confidence/formation/
        novelty). The lowest-G candidate is chosen; blend weights are a
        softmax over ``-(G - G_min) / temperature`` aggregated per coupling
        target, so the blend vector is ready for activation mixing.

        Affordance spaces are duck-typed (ADR 003 — no runtime import of
        ``generative_types``, no import cycle with ``steps/``). Accepted
        shapes: a mapping ``fs_id -> [affordance, ...]`` (``fs_id``
        required); an object exposing ``get_affordances(fs_id)`` (``fs_id``
        explicit or resolved from a non-empty ``dominant_fs_id``
        attribute); or a plain sequence of affordance-like objects.

        Neuromodulator modulation (optional, state-driven weights): when
        ``neuromodulator`` is a mapping or object with ``serotonin`` /
        ``dopamine`` / ``norepinephrine`` levels in [0, 1], weights are
        modulated around :data:`NEUROMODULATOR_BASELINE` — NE narrows the
        band toward protection (clarity weight up, novelty squeeze), 5-HT
        widens exploration (novelty gain), DA sharpens risk commitment.
        Modulation runs on a transient :func:`copy.copy` of this instance:
        instance state is never mutated, and without a neuromodulator the
        static configured weights apply unchanged.

        Args:
            affordance_space: duck-typed affordance space (see above).
            fs_id: functional-system key; None → ``dominant_fs_id`` when
                available, required otherwise.
            desired_state: desired (acceptor) channel values; None →
                :data:`DEFAULT_DESIRED_STATE`.
            neuromodulator: optional ``NeuromodulatorState``-like levels
                (mapping or attributes), duck-typed.
            prediction_confidence: forward-model confidence (default 0.7,
                the ActivateStep reference value); per-candidate override
                via ``metadata["prediction_confidence"]`` when numeric.
            formation_rate: coupling formation rate (default 1.0).
            novelty: outcome novelty (default 0.0).
            temperature: softmax temperature > 0 (lower → sharper
                selection; default 1.0).
            viable_only: filter candidates via ``is_viable()`` when the
                affordance exposes it (default True).

        Returns:
            :class:`CouplingSelection`. An empty candidate set yields
            ``chosen_coupling=None`` and empty ``blend_vector`` /
            ``ranked`` (fail-soft; no exception).

        Raises:
            ValueError: on unusable affordance spaces, missing/invalid
                candidate fields, non-numeric scalar arguments, or a
                temperature <= 0.
        """
        confidence = self._validated_number("prediction_confidence", prediction_confidence)
        formation = self._validated_number("formation_rate", formation_rate)
        novelty_value = self._validated_number("novelty", novelty)
        if not self._is_number(temperature) or float(temperature) <= 0.0:
            raise ValueError(f"temperature must be a number > 0, got {temperature!r}")
        temperature_value = float(temperature)

        desired = (
            DEFAULT_DESIRED_STATE
            if desired_state is None
            else self._validated_outcome("desired_state", desired_state)
        )

        candidates = self._collect_affordance_candidates(
            affordance_space, self._normalize_fs_id(fs_id), viable_only=bool(viable_only)
        )
        if not candidates:
            return CouplingSelection(
                chosen_coupling=None,
                chosen_affordance=None,
                blend_vector={},
                breakdown=None,
                ranked=[],
                n_candidates=0,
            )

        channel_weights, ambiguity_weights, risk_weight = self._neuromodulator_params(
            neuromodulator
        )
        params = (channel_weights, ambiguity_weights, risk_weight)

        ranked: list[dict[str, Any]] = []
        for affordance in candidates:
            coupling, predicted, metadata = self._affordance_fields(affordance)
            candidate_confidence = confidence
            override = metadata.get("prediction_confidence")
            if self._is_number(override):
                candidate_confidence = self._validated_number(
                    "metadata.prediction_confidence", override
                )
            breakdown = self._evaluate_candidate_G(
                params,
                predicted_outcome=predicted,
                desired_state=desired,
                prediction_confidence=candidate_confidence,
                formation_rate=formation,
                novelty=novelty_value,
            )
            ranked.append(
                {
                    "affordance": affordance,
                    "coupling": coupling,
                    "G": breakdown.G,
                    "risk": breakdown.risk,
                    "ambiguity": breakdown.ambiguity,
                    "weight": 0.0,
                    "breakdown": breakdown,
                    "predicted_outcome": predicted,
                }
            )

        ranked.sort(key=lambda entry: entry["G"])  # stable; ties keep input order
        weights = self._softmax_weights([entry["G"] for entry in ranked], temperature_value)
        for entry, weight in zip(ranked, weights):
            entry["weight"] = weight

        blend_vector: dict[str, float] = {}
        for entry in ranked:
            blend_vector[entry["coupling"]] = (
                blend_vector.get(entry["coupling"], 0.0) + entry["weight"]
            )

        return CouplingSelection(
            chosen_coupling=ranked[0]["coupling"],
            chosen_affordance=ranked[0]["affordance"],
            blend_vector=blend_vector,
            breakdown=ranked[0]["breakdown"],
            ranked=ranked,
            n_candidates=len(ranked),
        )

    @staticmethod
    def _normalize_fs_id(fs_id: Any) -> str | None:
        """Coerce an fs_id to a usable key (empty/whitespace → None)."""
        if isinstance(fs_id, str) and not fs_id.strip():
            return None
        return fs_id

    def _collect_affordance_candidates(
        self, affordance_space: Any, fs_id: str | None, viable_only: bool
    ) -> list[Any]:
        """Resolve and collect affordance candidates from a duck-typed space."""
        if isinstance(affordance_space, Mapping):
            if fs_id is None:
                raise ValueError(
                    "fs_id is required when affordance_space is a mapping "
                    "(fs_id -> affordances)"
                )
            raw = affordance_space.get(fs_id)
            if raw is None:
                raise ValueError(f"affordance_space has no entry for fs_id {fs_id!r}")
            try:
                items = list(raw)
            except TypeError as exc:
                raise ValueError(
                    f"affordance_space[{fs_id!r}] must be iterable, got {raw!r}"
                ) from exc
        else:
            getter = getattr(affordance_space, "get_affordances", None)
            if callable(getter):
                resolved = fs_id
                if resolved is None:
                    dominant = getattr(affordance_space, "dominant_fs_id", None)
                    if isinstance(dominant, str) and dominant:
                        resolved = dominant
                if resolved is None:
                    raise ValueError(
                        "fs_id is required (affordance_space exposes no "
                        "non-empty dominant_fs_id)"
                    )
                try:
                    items = list(getter(resolved))
                except TypeError as exc:
                    raise ValueError(
                        f"get_affordances({resolved!r}) must return an iterable"
                    ) from exc
            else:
                try:
                    items = list(affordance_space)
                except TypeError as exc:
                    raise ValueError(
                        "affordance_space must be a mapping, an object with "
                        "get_affordances(fs_id), or a sequence, got "
                        f"{type(affordance_space).__name__}"
                    ) from exc

        if viable_only:
            items = [
                item
                for item in items
                if not callable(getattr(item, "is_viable", None))
                or bool(item.is_viable())
            ]
        return items

    @staticmethod
    def _affordance_fields(
        affordance: Any,
    ) -> tuple[str, dict[str, float], Mapping[str, Any]]:
        """Validate one affordance-like candidate → (coupling, outcome, metadata)."""
        coupling = getattr(affordance, "coupling_target", None)
        if not isinstance(coupling, str) or not coupling:
            raise ValueError(
                "affordance candidates must expose a non-empty string "
                f"coupling_target, got {coupling!r}"
            )
        values: dict[str, float] = {}
        for field_name in ("valence_potential", "clarity_cost", "effort_estimate"):
            value = getattr(affordance, field_name, None)
            if not ExpectedFreeEnergy._is_number(value):
                raise ValueError(
                    f"affordance.{field_name} must be numeric, got {value!r} "
                    f"(coupling {coupling!r})"
                )
            values[field_name] = ExpectedFreeEnergy._validated_number(
                f"affordance.{field_name}", value
            )
        metadata = getattr(affordance, "metadata", None)
        if not isinstance(metadata, Mapping):
            metadata = {}
        predicted = {
            "valence": max(0.0, min(1.0, (values["valence_potential"] + 1.0) / 2.0)),
            "arousal": max(0.0, min(1.0, values["effort_estimate"])),
            "clarity": max(0.0, min(1.0, 1.0 - values["clarity_cost"])),
        }
        return coupling, predicted, metadata

    def _neuromodulator_params(
        self, neuromodulator: Any | None
    ) -> tuple[dict[str, float], dict[str, float], float]:
        """Resolve (channel_weights, ambiguity_weights, risk_weight).

        ``None`` → the static configured values (copied). Otherwise
        neuromodulator levels (duck-typed mapping or attributes; missing
        keys fall back to :data:`NEUROMODULATOR_BASELINE`, present values
        clipped to [0, 1]) modulate weights around the baseline:

        * NE up → clarity channel weight up (protective precision),
          novelty ambiguity weight down (band narrowing);
        * 5-HT up → novelty ambiguity weight up (exploration widening);
        * DA up → risk_weight up (outcome commitment).

        Modulated weights are not renormalized — the gains are deliberate
        rescalings, not redistributions.
        """
        channel_weights = dict(self.channel_weights)
        ambiguity_weights = dict(self.ambiguity_weights)
        risk_weight = self.risk_weight
        if neuromodulator is None:
            return channel_weights, ambiguity_weights, risk_weight

        levels: dict[str, float] = {}
        for key in NEUROMODULATOR_CHANNELS:
            if isinstance(neuromodulator, Mapping):
                present = key in neuromodulator
                raw = neuromodulator.get(key) if present else None
            else:
                present = hasattr(neuromodulator, key)
                raw = getattr(neuromodulator, key, None) if present else None
            if present:
                value = self._validated_number(f"neuromodulator.{key}", raw)
                levels[key] = max(0.0, min(1.0, value))

        deviations = {
            key: levels.get(key, NEUROMODULATOR_BASELINE) - NEUROMODULATOR_BASELINE
            for key in NEUROMODULATOR_CHANNELS
        }
        ne = deviations["norepinephrine"]
        serotonin = deviations["serotonin"]
        dopamine = deviations["dopamine"]

        channel_weights["clarity"] = self.channel_weights["clarity"] * max(
            0.0, 1.0 + NE_CLARITY_GAIN * ne
        )
        ambiguity_weights["novelty"] = (
            self.ambiguity_weights["novelty"]
            * max(0.0, 1.0 - NE_NOVELTY_SQUEEZE * ne)
            * max(0.0, 1.0 + HT_NOVELTY_GAIN * serotonin)
        )
        risk_weight = self.risk_weight * max(0.0, 1.0 + DA_RISK_GAIN * dopamine)
        return channel_weights, ambiguity_weights, risk_weight

    def _evaluate_candidate_G(
        self,
        params: tuple[dict[str, float], dict[str, float], float],
        predicted_outcome: Mapping[str, float],
        desired_state: Mapping[str, float],
        prediction_confidence: float,
        formation_rate: float,
        novelty: float,
    ) -> FreeEnergyBreakdown:
        """``compute_G`` under (possibly modulated) weights — instance untouched."""
        channel_weights, ambiguity_weights, risk_weight = params
        evaluator = copy.copy(self)
        evaluator.channel_weights = channel_weights
        evaluator.ambiguity_weights = ambiguity_weights
        evaluator.risk_weight = risk_weight
        return evaluator.compute_G(
            predicted_outcome=predicted_outcome,
            desired_state=desired_state,
            prediction_confidence=prediction_confidence,
            formation_rate=formation_rate,
            novelty=novelty,
        )

    @staticmethod
    def _softmax_weights(values: Sequence[float], temperature: float) -> list[float]:
        """Softmax over ``-(G - min(G)) / temperature`` (numerically stable)."""
        if not values:
            return []
        if len(values) == 1:
            return [1.0]
        floor = min(values)
        exponentials = [math.exp(-(value - floor) / temperature) for value in values]
        total = sum(exponentials)
        return [value / total for value in exponentials]

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook, fail-soft)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``risk_weights`` / ``ambiguity`` sections, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            self._load_error = "thresholds load failed"
            return

        risk_section = (thresholds or {}).get("risk_weights")
        if risk_section is not None:
            if not isinstance(risk_section, Mapping):
                self.config_warnings.append(
                    "risk_weights section invalid; using defaults"
                )
            else:
                # Partial sections merge over the current weights (fail-soft).
                candidate: dict[str, float] = dict(self.channel_weights)
                for channel in CHANNELS:
                    value = risk_section.get(channel)
                    if value is None:
                        continue
                    if self._is_non_negative_number(value):
                        candidate[channel] = float(value)
                    else:
                        self.config_warnings.append(
                            f"risk_weights.{channel} invalid; using default"
                        )
                if sum(candidate.values()) > 0.0:
                    total = sum(candidate.values())
                    self.channel_weights = {
                        k: v / total for k, v in candidate.items()
                    }

        ambiguity_section = (thresholds or {}).get("ambiguity")
        if ambiguity_section is not None:
            if not isinstance(ambiguity_section, Mapping):
                self.config_warnings.append("ambiguity section invalid; using defaults")
            else:
                min_ambiguity = ambiguity_section.get("min_ambiguity")
                if min_ambiguity is not None:
                    if self._is_min_ambiguity_value(min_ambiguity):
                        self.min_ambiguity = float(min_ambiguity)
                    else:
                        self.config_warnings.append(
                            "ambiguity.min_ambiguity invalid; using default"
                        )
                weights_candidate: dict[str, float] = dict(self.ambiguity_weights)
                for term, key in (
                    ("confidence", "confidence_weight"),
                    ("formation", "formation_weight"),
                    ("novelty", "novelty_weight"),
                ):
                    value = ambiguity_section.get(key)
                    if value is None:
                        continue
                    if self._is_non_negative_number(value):
                        weights_candidate[term] = float(value)
                    else:
                        self.config_warnings.append(
                            f"ambiguity.{key} invalid; using default"
                        )
                if weights_candidate and sum(weights_candidate.values()) > 0.0:
                    total = sum(weights_candidate.values())
                    self.ambiguity_weights = {
                        k: v / total for k, v in weights_candidate.items()
                    }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _normalize_step(self, item: Any) -> dict[str, float]:
        """Coerce one rollout step to a channel mapping."""
        if isinstance(item, Mapping):
            return {
                channel: self._validated_number(
                    f"step.{channel}", item.get(channel, 0.0)
                )
                for channel in CHANNELS
            }
        values: dict[str, float] = {}
        for channel in CHANNELS:
            attr = f"predicted_{channel}"
            if not hasattr(item, attr):
                raise ValueError(
                    "step outcomes must be mappings or TrajectoryStep-like "
                    f"objects exposing predicted_valence/predicted_arousal/"
                    f"predicted_clarity (missing {attr!r})"
                )
            values[channel] = self._validated_number(f"step.{attr}", getattr(item, attr))
        return values

    @staticmethod
    def _expand_per_step(
        name: str, value: float | Sequence[float], n_steps: int
    ) -> list[float]:
        """Expand a scalar or per-step sequence to a list of length n_steps."""
        if isinstance(value, (int, float)):
            if isinstance(value, bool):
                raise ValueError(
                    f"{name} must be a scalar or a sequence, got {value!r}"
                )
            return [float(value)] * n_steps
        try:
            items = list(value)
        except TypeError:
            raise ValueError(
                f"{name} must be a scalar or a sequence, got {value!r}"
            ) from None
        if len(items) != n_steps:
            raise ValueError(
                f"{name} sequence length {len(items)} != step count {n_steps}"
            )
        return [
            ExpectedFreeEnergy._validated_number(f"{name}[{i}]", v)
            for i, v in enumerate(items)
        ]

    @staticmethod
    def _validated_outcome(name: str, outcome: Any) -> dict[str, float]:
        if not isinstance(outcome, Mapping):
            raise ValueError(
                f"{name} must be a mapping, got {type(outcome).__name__}"
            )
        converted: dict[str, float] = {}
        for key, value in outcome.items():
            if not isinstance(key, str):
                raise ValueError(f"{name} keys must be strings, got {key!r}")
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(f"{name}[{key!r}] must be numeric, got {value!r}")
            converted[key] = float(value)
        return converted

    @staticmethod
    def _is_number(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    @staticmethod
    def _is_non_negative_number(value: Any) -> bool:
        return ExpectedFreeEnergy._is_number(value) and float(value) >= 0.0

    @classmethod
    def _validated_number(cls, name: str, value: Any) -> float:
        if not cls._is_number(value):
            raise ValueError(f"{name} must be numeric, got {value!r}")
        return float(value)

    @classmethod
    def _validated_non_negative(cls, name: str, value: Any) -> float:
        number = cls._validated_number(name, value)
        if number < 0.0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
        return number

    @classmethod
    def _is_min_ambiguity_value(cls, value: Any) -> bool:
        return (
            cls._is_number(value)
            and 0.0 <= float(value) < 1.0
        )

    @classmethod
    def _validated_min_ambiguity(cls, value: Any) -> float:
        if not cls._is_min_ambiguity_value(value):
            raise ValueError(
                f"min_ambiguity must be a number in [0, 1), got {value!r}"
            )
        return float(value)

    @classmethod
    def _normalized_weights(
        cls,
        name: str,
        override: Mapping[str, float] | None,
        defaults: Mapping[str, float],
    ) -> dict[str, float]:
        merged = dict(defaults)
        if override is None:
            total = sum(merged.values()) or 1.0
            return {k: v / total for k, v in merged.items()}
        if not isinstance(override, Mapping):
            raise ValueError(f"{name} must be a mapping, got {type(override).__name__}")
        for key, value in override.items():
            if not cls._is_non_negative_number(value):
                raise ValueError(f"{name}.{key} must be a number >= 0, got {value!r}")
            merged[str(key)] = float(value)
        total = sum(merged.values())
        if total <= 0.0:
            raise ValueError(f"{name} must not sum to zero")
        return {k: v / total for k, v in merged.items()}
