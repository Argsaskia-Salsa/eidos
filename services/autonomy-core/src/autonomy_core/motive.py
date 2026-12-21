#!/usr/bin/env python3
"""
motive — Teleological Layer P0: motive hierarchy and leading motive selection.

Ported from coupling-architecture ``motive_hierarchy.py`` to eidos
``autonomy-core`` (Phase 1, subtasks 3.1–3.8).

Motives are coupling signatures carrying activation, valence, and ethical
weight. The leading motive is the dominant coupling driving executor
initiative.

Scoring formula (3.2)::

    score = base × ethical_urgency × (1 + error_pressure) × atrophy_factor
            × executor_bias × valence_momentum

    base              = activation × max(valence, 0.01)   # clamp negatives
    error_pressure    = prediction_error_rate × 2.0
    valence_momentum  = 1.0 + (valence_trend × 0.5)

Hard overrides (3.3) — architectural invariants from the dream cycle:

- ``ethical_A_O`` idle > 12h with ethical_weight > 0.7 → ethical_A_O leads
  (Miyuki: a shield that doesn't fire forgets how to hold).
- ``coupling_formation_rate`` < 0.1/hr → strategic_A_W leads
  (Tatsuya: topology dying).

Executor cognitive-stack bias (3.4):

- Erika (Se-Ti, tactical): adaptive_A_A + immediate action → ×1.3
- Tatsuya (strategic architect): strategic_A_W + long horizon → ×1.2
- Ethical deliberation slows immediate action: ethical_A_O + immediate → ×0.9

SOULManager and CouplingMonitor are consumed duck-typed (no cross-service
import): SOULManager exposes ``get_evolution_vector()`` and optional
``evolution_history``; CouplingMonitor exposes ``get_formation_rate()``
returning ``rate_per_hour`` / ``idle_hours``. Both may be None — the
hierarchy then loads with neutral baseline profiles.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, ClassVar

# ============================================================================
# DATA CLASSES (3.1)
# ============================================================================


@dataclass
class CouplingSignature:
    """Coupling signature with teleological attributes."""

    id: str  # e.g., "strategic_A_W"
    activation: float  # 0.0-1.0 from CouplingMonitor
    valence: float  # -1.0 to +1.0 (+growth / -stagnation)
    ethical_weight: float  # 0.0-1.0 (A_O component strength)
    prers_profile: dict[str, float]  # 11-dim PRERS coverage [0, 1]
    stress_triggers: dict[str, str]  # trigger -> action mapping
    last_fired_hours_ago: float  # hours since last activation
    valence_trend: float = 0.0  # improving (+) or worsening (-) per hour


@dataclass
class Context:
    """Context for motive selection."""

    prediction_error_rate: float = 0.0  # from stress_detector
    coupling_formation_rate: float = 1.0  # formations/hour from CouplingMonitor
    requires_immediate_action: bool = False  # tactical urgency (Erika bias)
    requires_long_horizon: bool = False  # strategic horizon (Tatsuya bias)
    previous_leading: CouplingSignature | None = None


@dataclass
class MotiveShift:
    """Record of a leading motive change."""

    from_motive: str
    to_motive: str
    reason: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class LeadingMotiveResult:
    """Result of leading motive selection."""

    leading: CouplingSignature
    all_scores: dict[str, float]
    shift_event: MotiveShift | None = None
    rationale: str = ""


# ============================================================================
# SCORING (3.2)
# ============================================================================


def compute_leading_score(sig: CouplingSignature, context: Context) -> float:
    """Compute the leading motive score for one coupling signature.

    score = base × ethical_urgency × (1 + error_pressure) × atrophy_factor
            × executor_bias × valence_momentum

    Note: error pressure enters as ``(1 + error_pressure)`` so that a zero
    prediction error rate leaves the score untouched (a raw multiplication
    would zero out every score whenever no prediction error is observed).
    """
    # Base score: activation × valence (negative valence clamped to 0.01)
    base = sig.activation * max(sig.valence, 0.01)

    # 1. Ethical urgency (Miyuki: shield that doesn't fire forgets how to hold)
    ethical_urgency = 1.0
    if sig.ethical_weight > 0.7 and sig.last_fired_hours_ago > 12:
        ethical_urgency = 2.0
    elif sig.ethical_weight > 0.5 and sig.last_fired_hours_ago > 6:
        ethical_urgency = 1.5

    # 2. Prediction error pressure (Tatsuya: system must generate own stress)
    error_pressure = context.prediction_error_rate * 2.0

    # 3. Atrophy factor from coupling formation rate
    atrophy_factor = 1.0
    if context.coupling_formation_rate < 0.1:
        atrophy_factor = 3.0  # critical — topology dying
    elif context.coupling_formation_rate < 0.5:
        atrophy_factor = 1.5  # warning — topology atrophying

    # 4. Executor cognitive stack bias (Erika = Se-Ti: tactical, direct, NOW)
    executor_bias = 1.0
    sig_key = sig.id.lower()
    if sig_key == "adaptive_a_a" and context.requires_immediate_action:
        executor_bias = 1.3  # Erika prefers "what works now"
    elif sig_key == "strategic_a_w" and context.requires_long_horizon:
        executor_bias = 1.2  # Respects Tatsuya for architecture
    elif sig_key == "ethical_a_o" and context.requires_immediate_action:
        executor_bias = 0.9  # Ethical deliberation slows immediate action

    # 5. Valence momentum (trend bonus/penalty)
    valence_momentum = 1.0 + (sig.valence_trend * 0.5)

    return (
        base
        * ethical_urgency
        * (1 + error_pressure)
        * atrophy_factor
        * executor_bias
        * valence_momentum
    )


def check_hard_overrides(
    signatures: list[CouplingSignature], context: Context
) -> CouplingSignature | None:
    """Check for hard architectural overrides (invariants from dream cycle).

    Returns the overridden leading motive if any invariant fires, else None.
    Priority order matters: the ethical override is checked first.

    Invariants:
    - ethical_A_O idle > 12h AND ethical_weight > 0.7 → ethical_A_O leads
      (Miyuki: silence = dereliction).
    - coupling_formation_rate < 0.1/hr → strategic_A_W leads
      (Tatsuya: topology dying).
    """
    # Ethical override: shield that doesn't fire forgets how to hold
    for sig in signatures:
        if (
            sig.id.lower() == "ethical_a_o"
            and sig.ethical_weight > 0.7
            and sig.last_fired_hours_ago > 12
        ):
            return sig

    # Critical atrophy override: topology dying
    if context.coupling_formation_rate < 0.1:
        for sig in signatures:
            if sig.id.lower() == "strategic_a_w":
                return sig

    return None


# ============================================================================
# RATIONALE / SHIFT HELPERS
# ============================================================================


def generate_rationale(
    leading: CouplingSignature,
    scored: list[tuple[float, CouplingSignature]],
    context: Context,
) -> str:
    """Generate a human-readable rationale for the selection."""
    parts: list[str] = []

    # Primary driver
    if leading.ethical_weight > 0.7 and leading.last_fired_hours_ago > 12:
        parts.append(
            f"Ethical urgency: {leading.id} idle {leading.last_fired_hours_ago:.1f}h "
            f"(multiplier 2.0)"
        )
    elif context.coupling_formation_rate < 0.5:
        factor = 1.5 if context.coupling_formation_rate >= 0.1 else 3.0
        parts.append(
            f"Atrophy warning: formation rate {context.coupling_formation_rate:.2f}/hr "
            f"(factor {factor})"
        )
    elif context.prediction_error_rate > 0.2:
        parts.append(f"Prediction error pressure: {context.prediction_error_rate:.0%}")

    # Valence note
    if leading.valence > 0:
        parts.append(f"positive valence ({leading.valence:.2f})")
    elif leading.valence < -0.3:
        parts.append(
            f"negative valence ({leading.valence:.2f}) but overridden by urgency"
        )

    # Score comparison
    if len(scored) > 1:
        gap = scored[0][0] - scored[1][0]
        parts.append(f"margin over {scored[1][1].id}: {gap:.4f}")

    return "; ".join(parts)


def compute_shift_reason(
    scored: list[tuple[float, CouplingSignature]], context: Context
) -> str:
    """Compute the human-readable reason for a motive shift."""
    leading = scored[0][1]
    reasons: list[str] = []

    if context.coupling_formation_rate < 0.5:
        reasons.append("formation rate below atrophy threshold")
    if context.prediction_error_rate > 0.2:
        reasons.append("high prediction error pressure")
    if leading.ethical_weight > 0.7 and leading.last_fired_hours_ago > 12:
        reasons.append("ethical urgency threshold exceeded")
    if leading.valence_trend > 0.05:
        reasons.append("improving valence momentum")

    return ", ".join(reasons) if reasons else "contextual rebalancing"


# ============================================================================
# MAIN SELECTION FUNCTION
# ============================================================================


def select_leading_motive(
    signatures: list[CouplingSignature], context: Context
) -> LeadingMotiveResult:
    """Select the leading motive from signatures via scored evaluation.

    Checks hard architectural overrides first, then scores all signatures,
    detects shifts against ``context.previous_leading`` and generates a
    rationale. Raises ValueError on an empty signature list.
    """
    if not signatures:
        raise ValueError("No signatures provided for motive selection")

    if len(signatures) == 1:
        return LeadingMotiveResult(
            leading=signatures[0],
            all_scores={signatures[0].id: compute_leading_score(signatures[0], context)},
            rationale="Only available motive",
        )

    # Check hard architectural overrides first
    override = check_hard_overrides(signatures, context)
    if override is not None:
        # Still compute scores for transparency
        scored = sorted(
            ((compute_leading_score(sig, context), sig) for sig in signatures),
            key=lambda pair: pair[0],
            reverse=True,
        )

        shift_event = None
        if context.previous_leading and context.previous_leading.id != override.id:
            shift_event = MotiveShift(
                from_motive=context.previous_leading.id,
                to_motive=override.id,
                reason=f"Hard override: {override.id} (architectural invariant)",
            )

        return LeadingMotiveResult(
            leading=override,
            all_scores={sig.id: score for score, sig in scored},
            shift_event=shift_event,
            rationale=f"HARD OVERRIDE: {override.id} — architectural invariant triggered",
        )

    # Normal scoring
    scored = sorted(
        ((compute_leading_score(sig, context), sig) for sig in signatures),
        key=lambda pair: pair[0],
        reverse=True,
    )
    leading = scored[0][1]

    # Detect motive shift
    shift_event = None
    if context.previous_leading and context.previous_leading.id != leading.id:
        shift_event = MotiveShift(
            from_motive=context.previous_leading.id,
            to_motive=leading.id,
            reason=compute_shift_reason(scored, context),
        )

    return LeadingMotiveResult(
        leading=leading,
        all_scores={sig.id: score for score, sig in scored},
        shift_event=shift_event,
        rationale=generate_rationale(leading, scored, context),
    )


# ============================================================================
# MOTIVE HIERARCHY CLASS (3.5, 3.6)
# ============================================================================


class MotiveHierarchy:
    """Manages the motive hierarchy and leading motive selection.

    Loads coupling signatures from SOULManager + CouplingMonitor (duck-typed,
    both optional), refreshes them with current monitor data, and selects the
    leading motive via :func:`select_leading_motive`.

    Valence-trend adjustments applied by :meth:`reconfigure_on_error` are
    persisted in ``_trend_adjustments`` and re-applied on every refresh, so a
    reconfiguration keeps influencing subsequent selections (the upstream
    coupling-architecture loader rebuilt signatures from scratch and lost
    adjustments on the next refresh).
    """

    # The 5 canonical coupling signature IDs
    CANONICAL_SIGNATURES: ClassVar[list[str]] = [
        "strategic_A_W",
        "ethical_A_O",
        "adaptive_A_A",
        "pattern_A_W",
        "exploratory_A_W",
    ]

    # 11-dim PRERS (matches coupling_architecture.types.PRERS_DIMENSIONS)
    PRERS_DIMENSIONS: ClassVar[list[str]] = [
        "PRER-1",  # Objectness
        "PRER-2",  # Agentness
        "PRER-3",  # Geometry
        "PRER-4",  # Topology
        "PRER-5",  # Numbers
        "PRER-6",  # Social
        "PRER-7",  # Compositionality
        "PRER-8",  # Abstraction
        "PRER-9",  # Causal
        "PRER-10",  # Meta-learning
        "PRER-11",  # Recursive self-modeling
    ]

    # Signature -> relevant PRERS dimension indices (into PRERS_DIMENSIONS)
    DIM_MAP: ClassVar[dict[str, list[int]]] = {
        "strategic_A_W": [0, 2, 3, 6],  # PRER-1, 3, 4, 7
        "ethical_A_O": [1, 5],  # PRER-2, 6
        "adaptive_A_A": [7, 8, 9, 10],  # PRER-8, 9, 10, 11
        "pattern_A_W": [7],  # PRER-8
        "exploratory_A_W": [8, 9],  # PRER-9, 10
    }

    # Ethical weight (A_O component strength) per canonical signature
    ETHICAL_WEIGHTS: ClassVar[dict[str, float]] = {
        "strategic_A_W": 0.3,
        "ethical_A_O": 0.9,
        "adaptive_A_A": 0.2,
        "pattern_A_W": 0.2,
        "exploratory_A_W": 0.1,
    }

    # Signature-specific PRERS bias added on top of evolution vector values
    PRERS_BIASES: ClassVar[dict[str, dict[str, float]]] = {
        "strategic_A_W": {"PRER-1": 0.3, "PRER-3": 0.3, "PRER-4": 0.2, "PRER-7": 0.2},
        "ethical_A_O": {"PRER-2": 0.4, "PRER-6": 0.4},
        "adaptive_A_A": {"PRER-8": 0.3, "PRER-9": 0.3, "PRER-10": 0.2},
        "pattern_A_W": {"PRER-8": 0.5},
        "exploratory_A_W": {"PRER-9": 0.3, "PRER-10": 0.3},
    }

    # Neutral fallback (activation, valence) when the evolution vector carries
    # no signal for a signature's dimensions (no SOULManager data available)
    BASELINE_PROFILES: ClassVar[dict[str, tuple[float, float]]] = {
        "strategic_A_W": (0.5, 0.0),
        "ethical_A_O": (0.5, 0.1),
        "adaptive_A_A": (0.45, 0.2),
        "pattern_A_W": (0.3, 0.1),
        "exploratory_A_W": (0.2, 0.15),
    }

    # Stress trigger -> action maps per canonical signature
    STRESS_TRIGGERS: ClassVar[dict[str, dict[str, str]]] = {
        "strategic_A_W": {
            "topology_atrophy": "initiate_restructuring",
            "drift_exceeds_threshold": "request_bicameral_review",
            "formation_rate_critical": "force_strategic_coupling",
        },
        "ethical_A_O": {
            "silence_prolonged": "force_ethical_coupling",
            "value_conflict": "escalate_to_governance",
            "dereliction_risk": "activate_miyuki_voice",
        },
        "adaptive_A_A": {
            "prediction_error_spike": "switch_to_tactical",
            "context_shift": "reconfigure_approach",
            "mastery_signal": "consolidate_learning",
        },
        "pattern_A_W": {
            "pattern_break": "search_new_patterns",
            "abstraction_failure": "lower_abstraction_level",
            "overfitting_detected": "increase_exploration",
        },
        "exploratory_A_W": {
            "uncertainty_high": "increase_sampling",
            "novelty_exhausted": "switch_to_exploitation",
            "causal_confusion": "request_counterfactual",
        },
    }

    # reconfigure_on_error: source -> (adjusted signature ids, trend factor)
    # Per Phase 3.6 requirements:
    # - A_W source: adjust all A_W signatures (strategic, pattern, exploratory) by -0.1 * magnitude
    # - A_O source: adjust ethical_A_O by -0.15 * magnitude
    # - A_A source: adjust ALL signatures by -0.05 * magnitude (adaptive errors cascade)
    ERROR_SOURCE_MAP: ClassVar[dict[str, tuple[tuple[str, ...], float]]] = {
        "A_W": (("strategic_A_W", "pattern_A_W", "exploratory_A_W"), 0.1),
        "A_O": (("ethical_A_O",), 0.15),
        "A_A": (
            ("strategic_A_W", "ethical_A_O", "adaptive_A_A", "pattern_A_W", "exploratory_A_W"),
            0.05,
        ),
    }

    MAX_RECONFIGURATION_LOG: ClassVar[int] = 100
    TREND_CLAMP: ClassVar[float] = 0.5

    def __init__(
        self,
        soul_manager: Any | None = None,
        coupling_monitor: Any | None = None,
        auto_load: bool = True,
    ) -> None:
        """Initialize the motive hierarchy.

        Args:
            soul_manager: SOULManager-like object with ``get_evolution_vector()``
                and optional ``evolution_history`` (list of entries with
                ``delta_vector``). May be None — neutral baselines are used.
            coupling_monitor: CouplingMonitor-like object with
                ``get_formation_rate()`` returning ``rate_per_hour`` and
                ``idle_hours``. May be None.
            auto_load: If True, load signatures immediately.
        """
        self.soul_manager = soul_manager
        self.coupling_monitor = coupling_monitor
        self.signatures: dict[str, CouplingSignature] = {}
        self.previous_leading: CouplingSignature | None = None
        self.last_reconfiguration: dict | None = None
        self._reconfiguration_log: list[dict] = []
        # Persistent per-signature valence-trend deltas (survive refresh)
        self._trend_adjustments: dict[str, float] = {}
        # PRERS transition_prediction producer state (t_42ee6cb3): the
        # ranking that preceded each leading-motive shift, scored for
        # top-3 accuracy (bounded).
        self._last_ranking: list[str] = []
        self._shift_predictions: deque[bool] = deque(maxlen=100)

        if auto_load:
            self._load_signatures()

    # ------------------------------------------------------------------ load

    def _load_signatures(self) -> None:
        """Build the 5 canonical signatures from SOULManager + CouplingMonitor."""
        evolution_vector: dict[str, float] = {}
        if self.soul_manager is not None:
            try:
                evolution_vector = self.soul_manager.get_evolution_vector()
            except (AttributeError, TypeError):
                evolution_vector = {}

        formation_data: dict = {"rate_per_hour": 1.0, "idle_hours": 0.0}
        if self.coupling_monitor is not None:
            try:
                formation_data = self.coupling_monitor.get_formation_rate()
            except (AttributeError, TypeError):
                formation_data = {"rate_per_hour": 1.0, "idle_hours": 0.0}

        # Stress detector last-fired timestamps (if the monitor exposes one)
        idle_hours_per_coupling: dict[str, Any] = {}
        stress_detector = getattr(self.coupling_monitor, "stress_detector", None)
        if stress_detector is not None:
            last_fired = getattr(stress_detector, "_last_fired", None)
            if isinstance(last_fired, dict):
                idle_hours_per_coupling = last_fired

        self.signatures.clear()
        for sig_id in self.CANONICAL_SIGNATURES:
            has_signal = self._has_signal(sig_id, evolution_vector)

            if has_signal:
                activation = self._compute_activation(sig_id, evolution_vector)
                valence = self._compute_valence(sig_id, evolution_vector)
            else:
                activation, valence = self.BASELINE_PROFILES.get(sig_id, (0.5, 0.0))

            base_trend = self._compute_valence_trend(sig_id)
            persisted = self._trend_adjustments.get(sig_id, 0.0)
            valence_trend = self._clamp_trend(base_trend + persisted)

            self.signatures[sig_id] = CouplingSignature(
                id=sig_id,
                activation=activation,
                valence=valence,
                ethical_weight=self.ETHICAL_WEIGHTS.get(sig_id, 0.3),
                prers_profile=self._compute_prers_profile(sig_id, evolution_vector),
                stress_triggers=dict(self.STRESS_TRIGGERS.get(sig_id, {})),
                last_fired_hours_ago=self._compute_last_fired(
                    sig_id, idle_hours_per_coupling, formation_data
                ),
                valence_trend=valence_trend,
            )

    def _has_signal(self, sig_id: str, evolution_vector: dict[str, float]) -> bool:
        """Whether the evolution vector carries any of a signature's dimensions."""
        return any(
            self.PRERS_DIMENSIONS[i] in evolution_vector
            for i in self.DIM_MAP.get(sig_id, [])
        )

    def _compute_activation(
        self, sig_id: str, evolution_vector: dict[str, float]
    ) -> float:
        """Activation from mean magnitude of the signature's PRERS dimensions."""
        indices = self.DIM_MAP.get(sig_id, [])
        if not indices:
            return 0.5

        values = [
            abs(evolution_vector.get(self.PRERS_DIMENSIONS[i], 0.0))
            for i in indices
            if i < len(self.PRERS_DIMENSIONS)
        ]
        if not values:
            return 0.5

        avg = sum(values) / len(values)
        # Normalize to 0.1-1.0 (evolution vector values are typically small)
        return float(min(1.0, max(0.1, avg * 2.0)))

    def _compute_valence(self, sig_id: str, evolution_vector: dict[str, float]) -> float:
        """Valence (+growth / -stagnation) from the signature's PRERS dimensions."""
        indices = self.DIM_MAP.get(sig_id, [])
        if not indices:
            return 0.0

        values = [
            evolution_vector.get(self.PRERS_DIMENSIONS[i], 0.0)
            for i in indices
            if i < len(self.PRERS_DIMENSIONS)
        ]
        if not values:
            return 0.0

        avg = sum(values) / len(values)
        return float(max(-1.0, min(1.0, avg)))

    def _compute_prers_profile(
        self, sig_id: str, evolution_vector: dict[str, float]
    ) -> dict[str, float]:
        """11-dim PRERS profile: evolution vector value + signature-specific bias."""
        biases = self.PRERS_BIASES.get(sig_id, {})
        profile: dict[str, float] = {}
        for dim in self.PRERS_DIMENSIONS:
            base = evolution_vector.get(dim, 0.0)
            profile[dim] = float(max(0.0, min(1.0, base + biases.get(dim, 0.0))))
        return profile

    def _compute_last_fired(
        self,
        sig_id: str,
        idle_hours_per_coupling: dict[str, Any],
        formation_data: dict,
    ) -> float:
        """Hours since the signature last fired (stress detector, else monitor idle)."""
        last_ts = idle_hours_per_coupling.get(sig_id)
        if isinstance(last_ts, (int, float)):
            return (time.time() - float(last_ts)) / 3600.0
        return float(formation_data.get("idle_hours", 0.0))

    def _compute_valence_trend(self, sig_id: str) -> float:
        """Valence trend from recent SOULManager evolution history deltas."""
        history = getattr(self.soul_manager, "evolution_history", None)
        if not history:
            return 0.0

        indices = self.DIM_MAP.get(sig_id, [])
        if not indices:
            return 0.0

        recent = history[-10:]
        total_delta = 0.0
        count = 0
        for entry in recent:
            if not isinstance(entry, dict):
                continue
            delta_vec = entry.get("delta_vector", [])
            for i in indices:
                if i < len(delta_vec):
                    total_delta += float(delta_vec[i])
                    count += 1

        if count == 0:
            return 0.0
        return float(total_delta / count / len(recent))

    def _clamp_trend(self, trend: float) -> float:
        """Clamp a valence trend to +/- TREND_CLAMP."""
        return max(-self.TREND_CLAMP, min(self.TREND_CLAMP, trend))

    # -------------------------------------------------------------- refresh

    def refresh_signatures(self) -> None:
        """Reload signatures with current monitor data."""
        self._load_signatures()

    # ------------------------------------------------------------ selection

    def select_leading(self, context: Context) -> LeadingMotiveResult:
        """Select the leading motive given context.

        Refreshes signatures, injects the internally tracked previous leading
        motive (for shift detection) when the caller did not set one, and
        delegates scoring/overrides/rationale to :func:`select_leading_motive`.
        """
        self.refresh_signatures()

        if context.previous_leading is None and self.previous_leading is not None:
            context = replace(context, previous_leading=self.previous_leading)

        result = select_leading_motive(list(self.signatures.values()), context)
        # PRERS transition_prediction (t_42ee6cb3): score the previous
        # ranking's top-3 against the motive this selection shifted to.
        if result.shift_event is not None and self._last_ranking:
            self._shift_predictions.append(result.leading in self._last_ranking[:3])
        self._last_ranking = [
            name
            for name, _score in sorted(
                result.all_scores.items(), key=lambda kv: kv[1], reverse=True
            )
        ]
        self.previous_leading = result.leading
        return result

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the motive hierarchy (t_42ee6cb3, P1).

        ``transition_prediction`` (PRER4_03): top-3 accuracy of
        leading-motive shift prediction — when a shift occurred, was the new
        leading motive inside the top-3 of the ranking that preceded the
        shift? None until at least one shift has been scored.
        """
        total = len(self._shift_predictions)
        if total == 0:
            return {"transition_prediction": None}
        hits = sum(1 for hit in self._shift_predictions if hit)
        return {"transition_prediction": {"top3_accuracy": hits / total}}

    # ------------------------------------------------------ reconfiguration

    def reconfigure_on_error(self, prediction_error: Any) -> None:
        """Reconfigure the hierarchy in response to a prediction error (3.6).

        Adjusts valence trends for the couplings affected by the error source
        and persists the adjustment so it survives ``refresh_signatures()``.

        Args:
            prediction_error: Either a dict with ``source`` (A_W / A_O / A_A),
                ``magnitude`` and optional ``coupling_type``, or any object
                exposing the same attributes.
        """
        if isinstance(prediction_error, dict):
            source = prediction_error.get("source", "unknown")
            magnitude = float(prediction_error.get("magnitude", 0.0))
            coupling_type = prediction_error.get("coupling_type", "")
        else:
            source = getattr(prediction_error, "source", "unknown")
            magnitude = float(getattr(prediction_error, "magnitude", 0.0))
            coupling_type = getattr(prediction_error, "coupling_type", "")

        source_entry = self.ERROR_SOURCE_MAP.get(source)
        if source_entry is not None:
            affected_ids, factor = source_entry
            delta = -factor * magnitude
            for sig_id in affected_ids:
                sig = self.signatures.get(sig_id)
                if sig is None:
                    continue
                sig.valence_trend = self._clamp_trend(sig.valence_trend + delta)
                persisted = self._trend_adjustments.get(sig_id, 0.0) + delta
                self._trend_adjustments[sig_id] = self._clamp_trend(persisted)

        entry: dict = {
            "timestamp": datetime.now(UTC),
            "error_source": source,
            "error_magnitude": magnitude,
            "coupling_type": coupling_type,
            "valence_adjustments": {
                sig_id: sig.valence_trend for sig_id, sig in self.signatures.items()
            },
        }
        self.last_reconfiguration = entry
        self._reconfiguration_log.append(entry)
        if len(self._reconfiguration_log) > self.MAX_RECONFIGURATION_LOG:
            self._reconfiguration_log = self._reconfiguration_log[
                -self.MAX_RECONFIGURATION_LOG :
            ]

    # -------------------------------------------------------------- export

    def get_hierarchy_state(self) -> dict:
        """Export current hierarchy state for logging/debugging."""
        return {
            "signatures": {
                sig_id: {
                    "id": sig.id,
                    "activation": sig.activation,
                    "valence": sig.valence,
                    "ethical_weight": sig.ethical_weight,
                    "prers_profile": sig.prers_profile,
                    "stress_triggers": sig.stress_triggers,
                    "last_fired_hours_ago": sig.last_fired_hours_ago,
                    "valence_trend": sig.valence_trend,
                }
                for sig_id, sig in self.signatures.items()
            },
            "previous_leading": (
                self.previous_leading.id if self.previous_leading else None
            ),
            "last_reconfiguration": self.last_reconfiguration,
            "reconfiguration_log": self._reconfiguration_log[-10:],
            "canonical_signatures": list(self.CANONICAL_SIGNATURES),
        }


# ============================================================================
# INTEGRATION HELPER
# ============================================================================


def create_motive_hierarchy(
    soul_manager: Any | None = None,
    coupling_monitor: Any | None = None,
) -> MotiveHierarchy:
    """Factory function for dependency injection."""
    return MotiveHierarchy(
        soul_manager=soul_manager,
        coupling_monitor=coupling_monitor,
    )
