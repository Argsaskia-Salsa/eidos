"""
SocialModel — A↔O Grounding (Phase 4.3)

Predicts social interaction quality (A↔O coupling) from per-intent-type
running history, classifies action plans into social intents, and gates
:class:`~autonomy_core.reality_test.RealityTest` (Phase 4.5) via
:meth:`SocialModel.get_intent_reliability`.

Ported and extended from the coupling-architecture prototype
(``social_model.py``, 50 lines) per migration_plans/PHASE4_KANBAN.md §4.3
(subtasks 4.3.1-4.3.9) and the G1 decisions:

- **Atomic Snapshot** (G1 §7): ``save_state()`` / ``load_state()`` use a
  single JSON snapshot file shared by all reality-grounding modules
  (temp file → ``os.replace``) plus a structured Hindsight payload
  prepared for ``hindsight_retain`` (same pattern as
  :mod:`autonomy_core.reality_testing`).
- **Exponential smoothing** with alpha=0.1 for running success rates (G2 gate).
- **Confidence-weighted reliability**: with little history the estimate
  stays near the intent prior; with more samples it converges toward the
  observed rate.
- **PRERS modulation** (4.3.7): predictions are modulated by the agent's
  PRER-2 and PRER-6 profile scores. NOTE — label mapping: the task card
  calls these "Social Cognition" and "Communication"; in the canonical
  11-dimension source (``eidos_shared.types.PRERS_DIMENSIONS``, mirrored
  from ``coupling_architecture.types``) PRER-2 = *Agentness* (recognizing
  agents/others — the "O" side of A↔O) and PRER-6 = *Social* (social
  cognition core knowledge). These two dimensions govern A↔O grounding
  quality, so the card's intent maps onto them regardless of label drift.
- **Config integration** (Phase 4.1): an optional ``social_model`` section
  in ``thresholds.yaml`` overrides defaults. The section is not defined
  yet, so built-in defaults apply; the hook is already wired for 4.15+.

Not thread-safe: the tick loop is single-threaded and G1 §4 defines this
state as "local write, RPC read" — readers must treat reports/snapshots as
read-only copies.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS, IntentType

# ============================================================================
# Constants and defaults
# ============================================================================

#: Exponential smoothing factor for running success rates (G2 gate: alpha=0.1).
DEFAULT_ALPHA: float = 0.1

#: Reliability/prior used for intents without a dedicated prior.
DEFAULT_RELIABILITY: float = 0.5

#: Sample count at which history gets 50% weight in reliability estimates.
#: reliability = w * ewma + (1 - w) * prior, with w = n / (n + K).
DEFAULT_CONFIDENCE_SAMPLES: int = 10

#: Per-intent-type quality priors (ported from the coupling-architecture
#: prototype's ``_actual_quality`` table, remapped to the Phase 4.3
#: IntentType taxonomy; all values overridable via constructor/config).
#: Rationale: negotiation is inherently the least predictable social act;
#: informing and bonding have high base rates of positive outcomes.
INTENT_PRIORS: dict[IntentType, float] = {
    IntentType.COORDINATE: 0.80,
    IntentType.REQUEST: 0.75,
    IntentType.INFORM: 0.85,
    IntentType.DELEGATE: 0.70,
    IntentType.NEGOTIATE: 0.65,
    IntentType.SOCIAL_BOND: 0.85,
    IntentType.UNKNOWN: 0.50,
}

#: Context modulation weights for A↔O predictions (penalties only — context
#: describing a harder social situation can only lower the predicted quality).
DEFAULT_CONTEXT_WEIGHTS: dict[str, float] = {
    "ambiguity": 0.15,
    "urgency": 0.10,
    "novelty": 0.10,
}

#: Weight of ``context["partner_reliability"]`` in the A↔O prediction blend.
#: The prediction becomes (1 - W) * own_estimate + W * partner_reliability.
#: Unlike the penalty weights, partner trust may move the prediction both
#: ways — it is grounded in observations of the *other* side of the coupling.
PARTNER_TRUST_WEIGHT: float = 0.3

#: PRERS dimensions modulating A↔O predictions (4.3.7): PRER-2 (Agentness)
#: and PRER-6 (Social). Indices into :data:`eidos_shared.types.PRERS_DIMENSIONS`.
PRERS_MODULATION_DIMS: tuple[str, ...] = ("PRER-2", "PRER-6")

#: Neutral score assumed for a PRERS dimension missing from the profile.
DEFAULT_PRERS_SCORE: float = 0.5

#: Modulation gain: factor = 1 + GAIN * (avg_score - 0.5), so scores in
#: [0, 1] map to factors in [1 - GAIN/2, 1 + GAIN/2] (default [0.75, 1.25]).
DEFAULT_PRERS_MODULATION_GAIN: float = 0.5

#: Keyword rules for :meth:`SocialModel.classify_intent`, in specificity
#: order: on equal keyword-hit counts the earlier intent wins (DELEGATE and
#: NEGOTIATE name specific social acts; INFORM is the most generic).
#: Matching is word-boundary based on text normalized to lowercase with
#: ``_``/``-``/``.`` separators turned into spaces.
INTENT_KEYWORDS: dict[IntentType, tuple[str, ...]] = {
    IntentType.DELEGATE: (
        "delegate", "delegation", "delegates", "assign", "assignment",
        "transfer", "handoff", "hand_off", "dispatch", "subtask",
    ),
    IntentType.NEGOTIATE: (
        "negotiate", "negotiation", "negotiations", "bargain", "compromise",
        "mediate", "mediation", "concession", "counteroffer", "counter_offer",
        "haggle", "agree", "agreement",
    ),
    IntentType.SOCIAL_BOND: (
        "greet", "greeting", "bond", "support", "comfort", "congratulate",
        "thank", "thanks", "apologize", "apology", "empathize", "empathy",
        "socialize", "celebrate", "welcome", "farewell",
    ),
    IntentType.COORDINATE: (
        "coordinate", "coordination", "coordinates", "synchronize", "sync",
        "schedule", "align", "alignment", "arrange", "arrangement",
        "meeting", "organize", "organization",
    ),
    IntentType.REQUEST: (
        "request", "requesting", "ask", "asking", "query", "question",
        "fetch", "retrieve", "obtain", "seek",
    ),
    IntentType.INFORM: (
        "inform", "informing", "report", "reporting", "announce",
        "announcement", "notify", "notification", "share", "sharing",
        "tell", "broadcast", "update", "explain", "publish",
    ),
}

#: Outcome strings accepted by :meth:`SocialModel.observe_outcome`.
_SUCCESS_STRINGS = frozenset({"success", "ok", "true", "yes", "pass", "passed"})
_FAILURE_STRINGS = frozenset({"failure", "fail", "error", "timeout", "denied"})

#: Default snapshot directory (G1 §7 Atomic Snapshot Strategy).
DEFAULT_SNAPSHOT_DIR = Path.home() / ".config" / "eidos" / "reality_grounding"

#: Schema version of the ``social_model`` snapshot section.
SNAPSHOT_VERSION = 1

_TRUE_OUTCOMES = _SUCCESS_STRINGS
_FALSE_OUTCOMES = _FAILURE_STRINGS

#: Separator normalization for intent classification text fields.
_SEPARATOR_RE = re.compile(r"[_\-.]+")


# ============================================================================
# DATA CLASSES
# ============================================================================


@dataclass
class IntentStats:
    """Per-intent-type running success statistics (A↔O grounding).

    Attributes:
        intent_type: The social intent category this stat tracks.
        success_count: Number of observed successful outcomes.
        failure_count: Number of observed failed outcomes.
        total_count: Number of observed outcomes (success or failure).
        ewma_rate: Exponentially smoothed success rate (alpha per model config),
            seeded from the intent prior on first measurement.
        last_outcome: Most recent observed outcome (bool) or None.
        last_prediction: Predicted quality recorded immediately BEFORE the
            most recent update — the basis of the A↔O error metric.
        last_actual: Most recent actual outcome as float (1.0/0.0) or None.
        last_metadata: Caller-supplied metadata from the most recent
            :meth:`SocialModel.observe_outcome` call (copy), or None.
        last_updated: UTC epoch seconds of the most recent update, or None.
    """

    intent_type: IntentType
    success_count: int = 0
    failure_count: int = 0
    total_count: int = 0
    ewma_rate: float = DEFAULT_RELIABILITY
    last_outcome: bool | None = None
    last_prediction: float | None = None
    last_actual: float | None = None
    last_metadata: dict[str, Any] | None = None
    last_updated: float | None = None

    @property
    def raw_rate(self) -> float | None:
        """Unsmoothed success ratio, or None when nothing was observed."""
        if self.total_count == 0:
            return None
        return self.success_count / self.total_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_type": self.intent_type.value,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "total_count": self.total_count,
            "ewma_rate": self.ewma_rate,
            "last_outcome": self.last_outcome,
            "last_prediction": self.last_prediction,
            "last_actual": self.last_actual,
            "last_metadata": self.last_metadata,
            "last_updated": self.last_updated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> IntentStats:
        """Rebuild from a snapshot dict.

        Raises:
            ValueError: If the payload is structurally invalid (unknown or
                missing intent, negative counts, success > total, rates
                outside [0, 1]).
        """
        raw_intent = data.get("intent_type")
        if not isinstance(raw_intent, str) or not raw_intent:
            raise ValueError("intent_type must be a non-empty string")
        try:
            intent_type = IntentType(raw_intent)
        except ValueError as exc:
            raise ValueError(f"unknown intent_type: {raw_intent!r}") from exc
        success_count = data.get("success_count", 0)
        failure_count = data.get("failure_count", 0)
        total_count = data.get("total_count", 0)
        ewma_rate = data.get("ewma_rate", DEFAULT_RELIABILITY)
        if not isinstance(success_count, int) or not isinstance(total_count, int):
            raise ValueError("counts must be integers")
        if not isinstance(failure_count, int):
            raise ValueError("failure_count must be an integer")
        if success_count < 0 or failure_count < 0 or total_count < 0:
            raise ValueError("counts must be non-negative")
        if success_count + failure_count != total_count:
            raise ValueError("success_count + failure_count must equal total_count")
        if not isinstance(ewma_rate, (int, float)) or not 0.0 <= float(ewma_rate) <= 1.0:
            raise ValueError("ewma_rate must be within [0, 1]")
        last_metadata = data.get("last_metadata")
        if last_metadata is not None and not isinstance(last_metadata, Mapping):
            raise ValueError("last_metadata must be a mapping or None")
        return cls(
            intent_type=intent_type,
            success_count=success_count,
            failure_count=failure_count,
            total_count=total_count,
            ewma_rate=float(ewma_rate),
            last_outcome=data.get("last_outcome"),
            last_prediction=data.get("last_prediction"),
            last_actual=data.get("last_actual"),
            last_metadata=dict(last_metadata) if last_metadata is not None else None,
            last_updated=data.get("last_updated"),
        )


# ============================================================================
# SOCIAL MODEL
# ============================================================================


class SocialModel:
    """A↔O Grounding: predicts and measures social coupling quality.

    The model keeps per-intent running statistics
    (:class:`IntentStats` in :attr:`intent_success_rates`), classifies
    action plans into :class:`~eidos_shared.types.IntentType` categories,
    predicts expected interaction quality from history + context + the
    agent's PRERS profile, and gates
    :class:`~autonomy_core.reality_test.RealityTest` (Phase 4.5) via
    :meth:`get_intent_reliability`.

    Estimation model:
        - ``ewma_rate`` — exponential moving average of observed outcomes,
          alpha=0.1 by default, seeded from the intent prior on first
          measurement.
        - ``reliability`` — confidence-weighted blend
          ``w * ewma + (1 - w) * prior`` with ``w = n / (n + K)``
          (K = ``confidence_samples``, default 10). With zero history the
          reliability equals the intent prior.
        - ``prediction`` — reliability, optionally blended with
          ``context["partner_reliability"]`` (weight
          :data:`PARTNER_TRUST_WEIGHT`), lowered by context penalties
          (ambiguity/urgency/novelty), then modulated by the PRER-2/PRER-6
          profile factor and clamped to [0, 1].

    Args:
        alpha: Exponential smoothing factor (default 0.1, G2 gate).
        priors: Optional per-intent quality priors overriding
            :data:`INTENT_PRIORS` entries (keys may be IntentType or str).
        confidence_samples: K of the reliability confidence weighting.
        context_weights: Optional overrides of :data:`DEFAULT_CONTEXT_WEIGHTS`.
        prers_modulation_gain: Gain of the PRER-2/PRER-6 modulation factor
            (default 0.5 → factors in [0.75, 1.25] for scores in [0, 1]).
        prers_profile: Optional mapping of PRERS dimension names to scores
            in [0, 1] (sparse — missing dimensions default to
            :data:`DEFAULT_PRERS_SCORE`). Validated strictly: unknown
            dimension names or out-of-range scores raise ValueError.
        state_dir: Snapshot directory (default ``~/.config/eidos/
            reality_grounding`` per G1 §7).
        session_id: Session identifier used in the snapshot file name
            (``snapshot_<session_id>.json``).
        config: Optional :class:`~autonomy_core.config.AutonomyConfig`; an
            optional ``social_model`` section of ``thresholds.yaml``
            overrides ``alpha``, ``intent_priors``, ``confidence_samples``,
            ``context_weights`` and ``prers_modulation_gain`` (fail-soft:
            missing/invalid → defaults recorded in :attr:`config_warnings`).
    """

    def __init__(
        self,
        alpha: float = DEFAULT_ALPHA,
        priors: Mapping[Any, float] | None = None,
        confidence_samples: int = DEFAULT_CONFIDENCE_SAMPLES,
        context_weights: Mapping[str, float] | None = None,
        prers_modulation_gain: float = DEFAULT_PRERS_MODULATION_GAIN,
        prers_profile: Mapping[str, float] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        session_id: str | None = None,
        config: Any | None = None,
    ) -> None:
        validated_alpha = self._coerce_alpha(alpha)
        if validated_alpha is None:
            raise ValueError(f"alpha must be within (0, 1], got {alpha!r}")
        self.alpha: float = validated_alpha
        self.priors: dict[IntentType, float] = dict(INTENT_PRIORS)
        if priors:
            for key, value in priors.items():
                intent = self._coerce_intent(key)
                if not isinstance(value, (int, float)) or not 0.0 <= float(value) <= 1.0:
                    raise ValueError(f"prior for {intent.value!r} must be within [0, 1]")
                self.priors[intent] = float(value)
        self.confidence_samples: int = confidence_samples
        if not isinstance(confidence_samples, int) or confidence_samples <= 0:
            raise ValueError(
                f"confidence_samples must be a positive int, got {confidence_samples!r}"
            )
        self.context_weights: dict[str, float] = dict(DEFAULT_CONTEXT_WEIGHTS)
        if context_weights:
            for key, value in context_weights.items():
                if key in self.context_weights and isinstance(value, (int, float)):
                    self.context_weights[key] = float(value)
        self.prers_modulation_gain: float = prers_modulation_gain
        if (
            not isinstance(prers_modulation_gain, (int, float))
            or isinstance(prers_modulation_gain, bool)
            or not 0.0 < float(prers_modulation_gain) <= 1.0
        ):
            raise ValueError(
                f"prers_modulation_gain must be within (0, 1], got {prers_modulation_gain!r}"
            )
        self.prers_profile: dict[str, float] = {}
        if prers_profile:
            self.update_prers(prers_profile)
        self.config_warnings: list[str] = []

        self._state_dir = (
            Path(state_dir) if state_dir is not None else _default_snapshot_dir()
        )
        self.session_id = session_id or "default"

        # Per-intent running success rates (updated by observe_outcome).
        # Lazy: an intent appears here after its first observed outcome;
        # unobserved intents fall back to their prior (or 0.5).
        self.intent_success_rates: dict[IntentType, IntentStats] = {}
        # PRERS interaction_prediction producer input (t_42ee6cb3):
        # (predicted, actual) outcome pairs across intents, bounded.
        self._prediction_pairs: deque[tuple[float, float]] = deque(maxlen=100)

        # Hindsight payload stashed by save_state() (Hermes tool system
        # consumes it via hindsight_retain — same pattern as
        # autonomy_core.reality_testing).
        self._hindsight_content: str | None = None
        self._hindsight_tags: list[str] = []
        self._hindsight_context: str | None = None
        self._load_error: str | None = None

        # --- Agent detection (PRER2_02, t_42ee6cb3) ---
        # Track high-confidence predictions that failed — potential external
        # agent interventions. An intervention signal = predicted >= 0.8
        # but actual == 0.0. We compute F1 against heuristic ground truth:
        # "intervention" labels are these high-confidence failures.
        self._intervention_signals: deque[tuple[float, float]] = deque(maxlen=200)
        # (prediction, actual) pairs where prediction >= 0.8

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``social_model`` thresholds section, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            return
        section = (thresholds or {}).get("social_model") or {}
        if not isinstance(section, Mapping):
            self.config_warnings.append("social_model section invalid; using defaults")
            return

        alpha = section.get("alpha")
        if alpha is not None:
            validated = self._coerce_alpha(alpha)
            if validated is not None:
                self.alpha = validated
            else:
                self.config_warnings.append("alpha invalid; using default")

        confidence = section.get("confidence_samples")
        if isinstance(confidence, int) and confidence > 0:
            self.confidence_samples = confidence
        elif confidence is not None:
            self.config_warnings.append("confidence_samples invalid; using default")

        weights = section.get("context_weights")
        if isinstance(weights, Mapping):
            for key, value in weights.items():
                if key in self.context_weights and isinstance(value, (int, float)):
                    self.context_weights[key] = float(value)

        intent_priors = section.get("intent_priors")
        if isinstance(intent_priors, Mapping):
            for intent, value in intent_priors.items():
                try:
                    coerced = self._coerce_intent(intent)
                except ValueError:
                    self.config_warnings.append(f"invalid intent key {intent!r}; ignored")
                    continue
                if isinstance(value, (int, float)) and 0.0 <= float(value) <= 1.0:
                    self.priors[coerced] = float(value)
                else:
                    self.config_warnings.append(f"invalid prior for {coerced.value!r}; ignored")

        gain = section.get("prers_modulation_gain")
        if gain is not None:
            if (
                isinstance(gain, (int, float))
                and not isinstance(gain, bool)
                and 0.0 < float(gain) <= 1.0
            ):
                self.prers_modulation_gain = float(gain)
            else:
                self.config_warnings.append("prers_modulation_gain invalid; using default")

    @staticmethod
    def _coerce_alpha(alpha: Any) -> float | None:
        """Return ``alpha`` as float if within (0, 1], else None."""
        if (
            isinstance(alpha, (int, float))
            and not isinstance(alpha, bool)
            and 0.0 < float(alpha) <= 1.0
        ):
            return float(alpha)
        return None

    @staticmethod
    def _coerce_intent(intent: Any) -> IntentType:
        """Normalize an intent to :class:`IntentType`.

        Args:
            intent: An :class:`IntentType`, or its string value
                (case-insensitive, e.g. ``"social_bond"``).

        Returns:
            The normalized IntentType.

        Raises:
            ValueError: If the value is not a recognized intent. Callers
                that want a fallback should classify first
                (:meth:`classify_intent` returns ``UNKNOWN`` for plans with
                no recognizable pattern); explicit garbage here is a caller
                bug and must stay visible.
        """
        if isinstance(intent, IntentType):
            return intent
        if isinstance(intent, str):
            try:
                return IntentType(intent.strip().lower())
            except ValueError as exc:
                raise ValueError(f"unknown intent: {intent!r}") from exc
        raise ValueError(f"intent must be IntentType or str, got {type(intent).__name__}")

    # ------------------------------------------------------------------
    # Intent classification (deliverable 4.3.2)
    # ------------------------------------------------------------------

    def classify_intent(self, action_plan: Any) -> IntentType:
        """Classify an action plan into a social :class:`IntentType`.

        Classification sources, in precedence order:

        1. ``metadata["intent"]`` — an explicit intent label on the plan
           (valid IntentType values win outright; invalid labels fall
           through to keyword scanning so a typo never masks a pattern).
        2. Keyword scan over ``action_type``, ``tool_name`` and
           ``description`` (separators ``_``/``-``/``.`` are treated as
           spaces, matching is word-boundary based, case-insensitive).
           The intent with the most keyword hits wins; ties are broken by
           :data:`INTENT_KEYWORDS` declaration order (specificity order —
           DELEGATE/NEGOTIATE name specific social acts, INFORM is generic).

        Accepted ``action_plan`` forms: an object with ``action_type`` /
        ``tool_name`` / ``description`` / ``metadata`` attributes (e.g.
        :class:`~autonomy_core.governance.types.ActionPlan`), a Mapping
        with those keys, or None (→ ``UNKNOWN``).

        Args:
            action_plan: The plan to classify.

        Returns:
            The classified :class:`IntentType`; ``UNKNOWN`` when nothing
            recognizable is found.

        Raises:
            TypeError: If ``action_plan`` is neither a plan-like object,
                a Mapping, nor None.
        """
        if action_plan is None:
            return IntentType.UNKNOWN

        if isinstance(action_plan, Mapping):
            def get(key: str, default: Any = None) -> Any:
                return action_plan.get(key, default)
        elif hasattr(action_plan, "action_type"):
            def get(key: str, default: Any = None) -> Any:
                return getattr(action_plan, key, default)
        else:
            raise TypeError(
                "action_plan must be a plan-like object or mapping, got "
                f"{type(action_plan).__name__}"
            )

        # 1. Explicit metadata override.
        metadata = get("metadata")
        if isinstance(metadata, Mapping):
            raw_intent = metadata.get("intent")
            if isinstance(raw_intent, (IntentType, str)):
                try:
                    return self._coerce_intent(raw_intent)
                except ValueError:
                    pass  # invalid label → fall through to keyword scan

        # 2. Keyword scan over the semantic text fields.
        text_fields = (
            get("action_type"),
            get("tool_name"),
            get("description"),
        )
        text = " ".join(
            _SEPARATOR_RE.sub(" ", text_field.lower())
            for text_field in text_fields
            if isinstance(text_field, str) and text_field
        )
        if not text.strip():
            return IntentType.UNKNOWN

        best_intent = IntentType.UNKNOWN
        best_hits = 0
        for intent, keywords in INTENT_KEYWORDS.items():
            hits = sum(1 for keyword in keywords if _keyword_pattern(keyword).search(text))
            if hits > best_hits:
                best_hits = hits
                best_intent = intent
        return best_intent

    # ------------------------------------------------------------------
    # Public API (deliverables 4.3.3-4.3.6)
    # ------------------------------------------------------------------

    def get_intent_stats(self, intent_type: Any) -> IntentStats | None:
        """Return the :class:`IntentStats` for ``intent_type`` or None.

        Raises:
            ValueError: If ``intent_type`` is not a recognized intent.
        """
        return self.intent_success_rates.get(self._coerce_intent(intent_type))

    def predict_coupling_quality(
        self, intent_type: Any, context: Mapping[str, Any] | None = None
    ) -> float:
        """Predict expected quality of a social interaction (A↔O grounding).

        Pipeline (all stages clamped to [0, 1] at the end):

        1. Base estimate — confidence-weighted running rate for the intent
           (zero history → the intent prior).
        2. Partner blend — ``context["partner_reliability"]`` (float in
           [0, 1]) moves the estimate toward the observed reliability of
           the other side: ``(1 - W) * base + W * partner`` with
           ``W = `` :data:`PARTNER_TRUST_WEIGHT`.
        3. Context penalties — ``ambiguity`` / ``urgency`` / ``novelty``
           floats in [0, 1] each subtract ``weight * value`` (penalties
           only; conservative A↔O grounding).
        4. PRERS modulation — the estimate is multiplied by the PRER-2 /
           PRER-6 factor (4.3.7).

        Args:
            intent_type: :class:`IntentType` or its string value.
            context: Optional mapping (see pipeline above).

        Returns:
            Predicted interaction quality in [0, 1].

        Raises:
            ValueError: If ``intent_type`` is not a recognized intent.
            TypeError: If ``context`` is provided but not a Mapping.
        """
        intent = self._coerce_intent(intent_type)
        if context is not None and not isinstance(context, Mapping):
            raise TypeError("context must be a mapping or None")
        base = self._reliability_estimate(intent)
        if context is not None:
            partner = context.get("partner_reliability")
            if partner is not None and not isinstance(partner, bool) and isinstance(
                partner, (int, float)
            ):
                base = (1.0 - PARTNER_TRUST_WEIGHT) * base + PARTNER_TRUST_WEIGHT * _clamp01(
                    float(partner)
                )
            base += self._context_adjustment(context)
        return _clamp01(base * self.get_prers_modulation()["factor"])

    def observe_outcome(
        self,
        intent_type: Any,
        success: bool | Mapping[str, Any] | str | None,
        metadata: Mapping[str, Any] | None = None,
    ) -> IntentStats | None:
        """Observe an actual social outcome and update running statistics.

        The running success rate is updated with exponential smoothing
        (alpha=0.1 by default): ``ewma = alpha * outcome + (1 - alpha) * ewma``, seeded
        from the intent prior on first measurement. The pre-update
        prediction is stored on the stats as ``last_prediction`` so the
        A↔O error (|predicted - actual|) is measurable.

        Args:
            intent_type: :class:`IntentType` or its string value.
            success: The measured outcome. Accepted forms: ``bool``;
                ``dict`` with a ``success`` key (bool/str/int — missing key
                → False, fail-closed); outcome string
                (``success``/``ok``/``error``/... case-insensitive);
                ``None`` → nothing is measured and no state changes.
            metadata: Optional caller context (e.g. interaction id,
                partner voice); stored as a copy on the stats.

        Returns:
            The updated :class:`IntentStats` — or the current stats
            unchanged when ``success`` is None (or None itself when the
            intent has no stats yet).

        Raises:
            ValueError: If ``intent_type`` is unrecognized or the outcome
                form is not recognized.
            TypeError: If ``metadata`` is provided but not a Mapping.
        """
        intent = self._coerce_intent(intent_type)
        outcome = self._normalize_outcome(success)
        if metadata is not None and not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping or None")
        stats = self.intent_success_rates.get(intent)
        if outcome is None:
            # Nothing measured: return current state without side effects.
            return stats
        if stats is None:
            stats = IntentStats(
                intent_type=intent,
                ewma_rate=self.priors.get(intent, DEFAULT_RELIABILITY),
            )

        # Prediction BEFORE the update — basis of the A↔O error metric.
        prediction = self.predict_coupling_quality(intent)

        stats.total_count += 1
        if outcome:
            stats.success_count += 1
        else:
            stats.failure_count += 1
        stats.ewma_rate = self.alpha * float(outcome) + (1.0 - self.alpha) * stats.ewma_rate
        stats.last_outcome = outcome
        stats.last_prediction = prediction
        stats.last_actual = float(outcome)
        # PRERS interaction_prediction input (t_42ee6cb3): record the
        # (predicted, actual) pair for the cross-intent accuracy measure.
        self._prediction_pairs.append((float(prediction), float(outcome)))
        stats.last_metadata = dict(metadata) if metadata is not None else None
        stats.last_updated = time.time()
        self.intent_success_rates[intent] = stats

        # --- Agent detection (PRER2_02): track high-confidence failures ---
        if prediction >= 0.8:
            self._intervention_signals.append((prediction, float(outcome)))

        return stats

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the social model (t_42ee6cb3, P2).

        ``interaction_prediction`` (PRER6_03): accuracy of predicted social
        outcomes — share of observed (prediction, actual) pairs whose
        predicted success (>= 0.5) matched the actual outcome. None below
        three pairs. Stem is ``interaction_accuracy``.

        ``agent_detection`` (PRER2_02): F1 score for external agent intervention
        detection. An intervention = high-confidence prediction (>= 0.8) that
        failed (actual == 0.0). Ground truth: heuristic — we treat all
        high-confidence failures as true interventions (no false positives in
        this heuristic; recall = 1.0 by construction). Precision = TP / (TP + FP)
        where FP = high-confidence successes. F1 = 2 * P * R / (P + R).
        Returns None below 3 high-confidence predictions.
        """
        if len(self._prediction_pairs) < 3:
            return {"interaction_prediction": None, "agent_detection": None}
        matches = sum(
            1
            for predicted, actual in self._prediction_pairs
            if (predicted >= 0.5) == (actual >= 0.5)
        )

        # --- Agent detection (PRER2_02): F1 for intervention detection ---
        high_conf = [(p, a) for p, a in self._prediction_pairs if p >= 0.8]
        if len(high_conf) < 3:
            agent_detection = None
        else:
            # True positives: high-confidence predictions that failed (intervention)
            tp = sum(1 for p, a in high_conf if a == 0.0)
            # False positives: high-confidence predictions that succeeded
            fp = sum(1 for p, a in high_conf if a == 1.0)
            # By heuristic: all high-confidence failures ARE interventions (recall = 1)
            # Precision = TP / (TP + FP)
            precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            recall = 1.0 if tp > 0 else 0.0  # heuristic: we label all failures as interventions
            f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
            agent_detection = {"f1": f1}

        return {
            "interaction_prediction": {
                "interaction_accuracy": matches / len(self._prediction_pairs)
            },
            "agent_detection": agent_detection,
        }

    def get_intent_reliability(self, intent_type: Any) -> float:
        """Confidence-weighted reliability for RealityTest gating (4.5).

        Returns:
            Reliability in [0, 1]. Zero history → intent prior; an intent
            that was never observed and has no dedicated prior →
            :data:`DEFAULT_RELIABILITY` (0.5).

        Raises:
            ValueError: If ``intent_type`` is not a recognized intent.
        """
        return self._reliability_estimate(self._coerce_intent(intent_type))

    def get_social_coupling_report(self) -> dict[str, Any]:
        """Build a monitoring/debugging report of the A↔O grounding state.

        Returns:
            Dict with aggregate metrics (``intent_types_tracked``,
            ``total_observations``, ``total_successes``,
            ``overall_raw_rate``, ``mean_reliability``, ``mean_ao_error``),
            the current ``prers_modulation`` factor breakdown, per-intent
            entries under ``intents``, and the three least reliable
            measured intents under ``least_reliable``.
        """
        intents_report: dict[str, Any] = {}
        total_observations = 0
        total_successes = 0
        ao_errors: list[float] = []
        reliabilities: list[float] = []

        for intent, stats in self.intent_success_rates.items():
            prior = self.priors.get(intent, DEFAULT_RELIABILITY)
            reliability = self._reliability_estimate(intent)
            raw = stats.raw_rate
            ao_error = (
                abs(stats.last_prediction - stats.last_actual)
                if stats.last_prediction is not None and stats.last_actual is not None
                else None
            )
            if ao_error is not None:
                ao_errors.append(ao_error)
            reliabilities.append(reliability)
            total_observations += stats.total_count
            total_successes += stats.success_count
            intents_report[intent.value] = {
                "success_count": stats.success_count,
                "failure_count": stats.failure_count,
                "total_count": stats.total_count,
                "raw_rate": raw,
                "ewma_rate": stats.ewma_rate,
                "reliability": reliability,
                "prior": prior,
                "last_outcome": stats.last_outcome,
                "last_prediction": stats.last_prediction,
                "last_actual": stats.last_actual,
                "ao_error": ao_error,
                "last_metadata": stats.last_metadata,
                "last_updated": _epoch_to_iso(stats.last_updated),
            }

        least_reliable = sorted(
            (
                {"intent": intent.value, "reliability": self._reliability_estimate(intent)}
                for intent, stats in self.intent_success_rates.items()
                if stats.total_count > 0
            ),
            key=lambda entry: entry["reliability"],
        )[:3]

        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "alpha": self.alpha,
            "confidence_samples": self.confidence_samples,
            "intent_types_tracked": len(self.intent_success_rates),
            "total_observations": total_observations,
            "total_successes": total_successes,
            "overall_raw_rate": (
                (total_successes / total_observations) if total_observations else None
            ),
            "mean_reliability": (
                (sum(reliabilities) / len(reliabilities)) if reliabilities else None
            ),
            "mean_ao_error": (sum(ao_errors) / len(ao_errors)) if ao_errors else None,
            "prers_modulation": self.get_prers_modulation(),
            "intents": intents_report,
            "least_reliable": least_reliable,
        }

    # ------------------------------------------------------------------
    # PRERS modulation (deliverable 4.3.7)
    # ------------------------------------------------------------------

    def get_prers_modulation(self) -> dict[str, Any]:
        """Effective PRER-2/PRER-6 modulation state (scores, average, factor).

        Returns:
            Dict with the effective score per modulation dimension
            (missing profile entries → :data:`DEFAULT_PRERS_SCORE`), their
            ``average`` and the multiplicative ``factor`` applied to
            predictions.
        """
        scores = {
            dim: _clamp01(float(self.prers_profile.get(dim, DEFAULT_PRERS_SCORE)))
            for dim in PRERS_MODULATION_DIMS
        }
        average = sum(scores.values()) / len(scores)
        factor = 1.0 + self.prers_modulation_gain * (average - 0.5)
        return {**scores, "average": average, "factor": factor}

    def update_prers(self, profile: Mapping[str, float]) -> None:
        """Merge PRERS dimension scores into the profile (strict validation).

        Args:
            profile: Mapping of dimension names (must be members of
                :data:`eidos_shared.types.PRERS_DIMENSIONS`) to scores in
                [0, 1].

        Raises:
            TypeError: If ``profile`` is not a Mapping.
            ValueError: If a dimension name is unknown or a score is not
                within [0, 1].
        """
        self._validate_prers_profile(profile)
        self.prers_profile.update({dim: float(score) for dim, score in profile.items()})

    @staticmethod
    def _validate_prers_profile(profile: Any) -> None:
        """Validate a PRERS profile without mutating anything.

        Shared by :meth:`update_prers` (mutating merge) and
        :meth:`load_state` (pre-commit validation — the fail-soft contract
        requires the whole snapshot to validate before ANY state changes).

        Raises:
            TypeError: If ``profile`` is not a Mapping.
            ValueError: If a dimension name is unknown or a score is not
                within [0, 1].
        """
        if not isinstance(profile, Mapping):
            raise TypeError("profile must be a mapping")
        for dim, score in profile.items():
            if dim not in PRERS_DIMENSIONS:
                raise ValueError(f"unknown PRERS dimension: {dim!r}")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise ValueError(f"score for {dim!r} must be numeric")
            if not 0.0 <= float(score) <= 1.0:
                raise ValueError(f"score for {dim!r} must be within [0, 1]")

    # ------------------------------------------------------------------
    # Persistence (deliverable 4.3.8 — G1 §7 Atomic Snapshot)
    # ------------------------------------------------------------------

    def save_state(self, path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        """Atomically persist state as the ``social_model`` snapshot section.

        The snapshot follows G1 §7: a single JSON file shared by all
        reality-grounding modules. Existing sections written by other
        modules (``reality_testing``, ``soul_manager``, ...) are preserved —
        this method only replaces the ``social_model`` key. Writes are
        atomic (temp file in the target directory → ``os.replace``).

        A structured Hindsight payload is prepared on the instance
        (``_hindsight_content`` / ``_hindsight_tags`` / ``_hindsight_context``)
        for the Hermes Agent tool system (``hindsight_retain``).

        Args:
            path: Explicit snapshot path; defaults to
                ``<state_dir>/snapshot_<session_id>.json``.

        Returns:
            Dict with ``path``, ``written_at``, ``intent_types_tracked``
            and the prepared ``hindsight`` payload (or None).

        Raises:
            OSError: If the atomic write fails (disk errors must be visible).
        """
        target = self._resolve_save_path(path)
        section = self.to_dict()
        section["version"] = SNAPSHOT_VERSION
        section["saved_at"] = datetime.now(UTC).isoformat()

        snapshot: dict[str, Any] = {}
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    snapshot = loaded
            except (json.JSONDecodeError, OSError):
                # Unreadable/corrupt foreign snapshot: start fresh rather
                # than failing the whole save (our section is authoritative).
                snapshot = {}
        snapshot["session_id"] = self.session_id
        snapshot["timestamp"] = time.time()
        snapshot["social_model"] = section

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".snapshot_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

        hindsight = self._prepare_hindsight(section)
        return {
            "path": str(target),
            "written_at": section["saved_at"],
            "intent_types_tracked": len(self.intent_success_rates),
            "hindsight": hindsight,
        }

    def load_state(self, path: str | os.PathLike[str] | None = None) -> bool:
        """Restore state from a ``social_model`` snapshot section.

        Resolution order: explicit ``path`` → this model's default target →
        the newest ``snapshot_*.json`` in the state directory (G1 §7 "load
        latest snapshot on startup").

        Fail-soft: a missing, unreadable or structurally invalid snapshot
        leaves the current state untouched, records the reason in
        :attr:`load_error` and returns False.

        Args:
            path: Explicit snapshot path (optional).

        Returns:
            True if state was restored, False otherwise.
        """
        target = self._resolve_load_path(path)
        if target is None or not target.exists():
            self._load_error = f"no snapshot found (looked in {self._state_dir})"
            return False
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            self._load_error = f"snapshot unreadable: {exc}"
            return False
        if not isinstance(data, dict):
            self._load_error = "snapshot is not a JSON object"
            return False
        section = data.get("social_model")
        if not isinstance(section, dict):
            self._load_error = "snapshot has no social_model section"
            return False
        # --- Validate everything BEFORE touching any state (fail-soft
        # contract: a rejected snapshot must leave the current state
        # completely untouched). ---
        try:
            restored = {
                IntentType(key): IntentStats.from_dict(stats_data)
                for key, stats_data in section.get("intent_success_rates", {}).items()
            }
        except (ValueError, TypeError, AttributeError) as exc:
            self._load_error = f"social_model section invalid: {exc}"
            return False

        candidate_alpha = self.alpha
        alpha = section.get("alpha")
        if isinstance(alpha, (int, float)) and 0.0 < float(alpha) <= 1.0:
            candidate_alpha = float(alpha)
        candidate_confidence = self.confidence_samples
        confidence = section.get("confidence_samples")
        if isinstance(confidence, int) and confidence > 0:
            candidate_confidence = confidence
        candidate_gain = self.prers_modulation_gain
        gain = section.get("prers_modulation_gain")
        if isinstance(gain, (int, float)) and not isinstance(gain, bool) and (
            0.0 < float(gain) <= 1.0
        ):
            candidate_gain = float(gain)
        profile = section.get("prers_profile")
        if isinstance(profile, Mapping):
            try:
                self._validate_prers_profile(profile)
            except (TypeError, ValueError) as exc:
                self._load_error = f"social_model prers_profile invalid: {exc}"
                return False

        # --- All validation passed: commit atomically. ---
        self.intent_success_rates = restored
        self.alpha = candidate_alpha
        self.confidence_samples = candidate_confidence
        self.prers_modulation_gain = candidate_gain
        if isinstance(profile, Mapping):
            self.update_prers(profile)
        self._load_error = None
        return True

    @property
    def load_error(self) -> str | None:
        """Reason of the most recent failed :meth:`load_state` (or None)."""
        return self._load_error

    def to_dict(self) -> dict[str, Any]:
        """Export the model state (also the snapshot ``social_model`` section)."""
        return {
            "alpha": self.alpha,
            "confidence_samples": self.confidence_samples,
            "prers_modulation_gain": self.prers_modulation_gain,
            "prers_profile": dict(self.prers_profile),
            "intent_success_rates": {
                intent.value: stats.to_dict() for intent, stats in self.intent_success_rates.items()
            },
        }

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], state_dir: str | os.PathLike[str] | None = None, **kwargs: Any
    ) -> SocialModel:
        """Rebuild a model from an exported state dict.

        Restores ``intent_success_rates`` and, when valid, ``alpha`` /
        ``confidence_samples`` / ``prers_modulation_gain`` /
        ``prers_profile``. Invalid rate entries raise ValueError.
        """
        model = cls(state_dir=state_dir, **kwargs)
        rates = data.get("intent_success_rates", {})
        if not isinstance(rates, Mapping):
            raise ValueError("intent_success_rates must be a mapping")
        restored: dict[IntentType, IntentStats] = {}
        for key, stats_data in rates.items():
            if not isinstance(stats_data, Mapping):
                raise ValueError(f"stats entry for {key!r} must be a mapping")
            stats = IntentStats.from_dict(stats_data)
            if stats.intent_type.value != key:
                raise ValueError(f"stats entry key {key!r} does not match intent_type")
            restored[stats.intent_type] = stats
        model.intent_success_rates = restored
        alpha = data.get("alpha")
        if isinstance(alpha, (int, float)) and 0.0 < float(alpha) <= 1.0:
            model.alpha = float(alpha)
        confidence = data.get("confidence_samples")
        if isinstance(confidence, int) and confidence > 0:
            model.confidence_samples = confidence
        gain = data.get("prers_modulation_gain")
        if isinstance(gain, (int, float)) and not isinstance(gain, bool) and (
            0.0 < float(gain) <= 1.0
        ):
            model.prers_modulation_gain = float(gain)
        profile = data.get("prers_profile")
        if isinstance(profile, Mapping):
            model.update_prers(profile)
        return model

    def reset(self) -> None:
        """Drop all running statistics (priors, profile and config are kept)."""
        self.intent_success_rates.clear()

    def __len__(self) -> int:
        return len(self.intent_success_rates)

    def __contains__(self, intent_type: object) -> bool:
        try:
            intent = self._coerce_intent(intent_type)  # type: ignore[arg-type]
        except ValueError:
            return False
        return intent in self.intent_success_rates

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _reliability_estimate(self, intent: IntentType) -> float:
        """Confidence-weighted success estimate for ``intent``.

        ``w * ewma + (1 - w) * prior`` with ``w = n / (n + K)``. Zero
        history → prior; intent without a dedicated prior →
        :data:`DEFAULT_RELIABILITY`.
        """
        stats = self.intent_success_rates.get(intent)
        prior = self.priors.get(intent, DEFAULT_RELIABILITY)
        if stats is None or stats.total_count == 0:
            return prior
        weight = stats.total_count / (stats.total_count + self.confidence_samples)
        return _clamp01(weight * stats.ewma_rate + (1.0 - weight) * prior)

    def _context_adjustment(self, context: Mapping[str, Any] | None) -> float:
        """Penalty (≤ 0) derived from context factors, or 0.0 if absent."""
        if context is None:
            return 0.0
        adjustment = 0.0
        for factor, weight in self.context_weights.items():
            value = context.get(factor)
            if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue  # non-numeric context entries are ignored
            adjustment -= weight * _clamp01(float(value))
        return adjustment

    @staticmethod
    def _normalize_outcome(
        success: bool | Mapping[str, Any] | str | None,
    ) -> bool | None:
        """Normalize an outcome payload to bool / None; raise on garbage.

        Raises:
            ValueError: For unrecognized outcome forms.
        """
        if success is None:
            return None
        if isinstance(success, bool):
            return success
        if isinstance(success, Mapping):
            # Fail-closed: a result dict without an explicit success flag
            # counts as failure (Phase 4 EffectGateway philosophy).
            return SocialModel._normalize_outcome(success.get("success", False))
        if isinstance(success, str):
            lowered = success.strip().lower()
            if lowered in _TRUE_OUTCOMES:
                return True
            if lowered in _FALSE_OUTCOMES:
                return False
            raise ValueError(f"unrecognized outcome string: {success!r}")
        if isinstance(success, (int, float)) and success in (0, 1):
            return bool(success)
        raise ValueError(f"unrecognized outcome type: {type(success).__name__}")

    def _resolve_save_path(self, path: str | os.PathLike[str] | None) -> Path:
        if path is not None:
            return Path(path)
        return self._state_dir / f"snapshot_{self.session_id}.json"

    def _resolve_load_path(self, path: str | os.PathLike[str] | None) -> Path | None:
        if path is not None:
            return Path(path)
        default = self._resolve_save_path(None)
        if default.exists():
            return default
        if not self._state_dir.exists():
            return None
        def _mtime(item: Path) -> float:
            try:
                return item.stat().st_mtime
            except OSError:
                return 0.0  # vanished between glob and stat — sort last
        candidates = sorted(
            self._state_dir.glob("snapshot_*.json"),
            key=_mtime,
            reverse=True,
        )
        return candidates[0] if candidates else None

    def _prepare_hindsight(self, section: dict[str, Any]) -> dict[str, Any] | None:
        """Build the structured Hindsight payload (hindsight_retain format).

        Mirrors :meth:`autonomy_core.reality_testing.RealityTestingLayer
        ._prepare_hindsight`: the payload is stashed on the instance and
        returned; the actual retain call happens via the Hermes Agent tool
        system, not in-process.
        """
        try:
            stats_map: dict[IntentType, IntentStats] = {
                IntentType(key): IntentStats.from_dict(data)
                for key, data in section["intent_success_rates"].items()
            }
            measured = [stats for stats in stats_map.values() if stats.total_count > 0]
            total_obs = sum(stats.total_count for stats in measured)
            total_successes = sum(stats.success_count for stats in measured)
            overall = (total_successes / total_obs) if total_obs else 0.0
            content_parts = [
                f"Social Model Snapshot — {section.get('saved_at', 'unknown')}",
                f"Intent types tracked: {len(stats_map)} (measured: {len(measured)})",
                f"Total observations: {total_obs}, successes: {total_successes}",
                f"Overall raw success rate: {overall:.3f}",
            ]
            for intent, stats in sorted(stats_map.items(), key=lambda item: item[0].value):
                if stats.total_count > 0:
                    content_parts.append(
                        f"Intent {intent.value}: {stats.success_count}/{stats.total_count} "
                        f"(ewma {stats.ewma_rate:.3f}, reliability "
                        f"{self._reliability_estimate(intent):.3f})"
                    )
            self._hindsight_content = "\n".join(content_parts)
            self._hindsight_tags = [
                "social_model",
                "snapshot",
                "cross_session",
                section.get("saved_at", "")[:10],
            ]
            self._hindsight_context = "social_model"
            return {
                "content": self._hindsight_content,
                "tags": self._hindsight_tags,
                "context": self._hindsight_context,
            }
        except Exception:  # Hindsight prep must never break save
            return None


# ============================================================================
# Module helpers
# ============================================================================


def _default_snapshot_dir() -> Path:
    """Resolve the G1 §7 snapshot directory at call time (HOME-aware)."""
    return Path.home() / ".config" / "eidos" / "reality_grounding"


def _clamp01(value: float) -> float:
    """Clamp ``value`` into [0.0, 1.0]."""
    return max(0.0, min(1.0, value))


def _epoch_to_iso(epoch: float | None) -> str | None:
    """Convert UTC epoch seconds to an ISO-8601 string (or None)."""
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


_KEYWORD_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Word-boundary regex for an intent keyword (cached).

    The keyword is normalized the same way as text fields: separators
    (``_``/``-``/``.``) are replaced with spaces, then word-boundary
    regex is built. This ensures ``hand.off`` → ``hand off`` matches
    keyword ``hand_off`` → ``hand off``.
    """
    pattern = _KEYWORD_PATTERN_CACHE.get(keyword)
    if pattern is None:
        normalized = _SEPARATOR_RE.sub(" ", keyword.lower())
        pattern = re.compile(r"\b" + re.escape(normalized) + r"\b")
        _KEYWORD_PATTERN_CACHE[keyword] = pattern
    return pattern
