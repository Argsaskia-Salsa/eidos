"""PREDICT Step — forward model / predictive phase (Epic 7.2.4).

Port of ``autonomous_v2/steps/predict_step.py`` (the largest step,
~1,656 source LOC), ported incrementally per Honoka's design note with a
test per sub-component:

1. **FS-horizon + affordance-based preventive plans** — ``RhythmicState``
   (``autonomy_core.generative_types``, Epic 7.1) drives the variable
   prediction horizon; ``affordance_space_summary`` on SystemState feeds
   affordance-based action candidates and preventive what-if plans.
2. **OutcomeLedger integration** — optional injected ``outcome_ledger``
   (duck-typed ``record_prediction``; the ledger module itself is owned by
   a sibling epic) records the prediction for deferred validation against
   measured outcomes (Anokhin's acceptor of results).
3. **Hindsight recall/retain** — injected ``hindsight_recall_fn`` /
   ``hindsight_retain_fn`` (the eidos pattern: steps prepare payloads, the
   pipeline/tool layer performs the actual retains).

Port notes (eidos adaptation vs. source):
- ``ForwardModelRegistry.get()`` singleton → injected ``forward_model``
  (duck-typed ``predict``/``update``/``is_trained_enough``). When absent or
  untrained, extrapolation falls back to the source's linear drift model —
  never to per-type magic constants.
- ``get_config()`` singleton → injected duck-typed ``config``
  (thresholds.yaml-shaped: ``drift.rates``/``drift.weights``/
  ``drift.formation_rate_counteract``); module defaults mirror
  ``config/thresholds.yaml``.
- ``future_letters_notes.append_letter`` → injected ``future_letters_append_fn``
  (the future-letters service owns the notes); the default collects into an
  in-memory outbox + INFO log instead of writing cross-service files.
- ``CouplingContext`` (no eidos equivalent) → ``SimpleNamespace`` for the
  precision-weighting context.
- ``rhythmic_state.phase`` is a pure METHOD in eidos 7.1 generative types
  (plus a ``phase_value`` property) — feature building uses whichever shape
  the injected state exposes.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import numpy as np
from eidos_shared.types import NeuromodulatorState

from .adapters import stress_couplings, stress_source_name
from .constants import (
    COUPLING_PRECISION,
    DRIFT_FORMATION_RATE_COUNTERACT,
    DRIFT_RATES,
    DRIFT_WEIGHTS,
    FORMATION_WARNING,
    PREDICT_STEP_CONFIG,
)

logger = logging.getLogger(__name__)


# ============================================================================
# T7.6: PlanContext - single source of truth for the horizon
# ============================================================================


@dataclass
class PlanContext:
    """Execution context for a prediction/plan.

    T7.6/M09: horizon defined in ONE place, no mutation during execution;
    all components read from this context.
    """

    horizon_hours: float
    leading_motive: str
    active_goals: list
    stress_level: float
    formation_rate: float
    confidence_threshold: float = 0.6
    vigilance_index: float = 0.5
    motivation_index: float = 0.5
    flexibility_index: float = 0.5

    def __post_init__(self) -> None:
        if self.horizon_hours < 0.5:
            raise ValueError(f"Horizon {self.horizon_hours}h too short (minimum 0.5h)")
        if self.horizon_hours > 48.0:
            raise ValueError(f"Horizon {self.horizon_hours}h too long (maximum 48h)")


class PrecisionWeighting:
    """Precision weighting for prediction errors (Active Inference).

    Precision = inverse variance of prediction errors. Higher precision =
    trust prediction errors more (top-down attention); lower = tolerate
    uncertainty (bottom-up surprise). Applied per coupling type.
    """

    def __init__(self, precision_map: dict[str, float] | None = None) -> None:
        self.precision = dict(precision_map) if precision_map else COUPLING_PRECISION.copy()

    def weight_errors(
        self, errors: dict[str, float], context: Any | None = None
    ) -> dict[str, float]:
        """Weight prediction errors by per-coupling precision.

        Args:
            errors: coupling_type -> raw prediction error.
            context: optional context with ``next_action.coupling_type`` for
                the dynamic boost of the active action coupling.
        """
        weighted: dict[str, float] = {}
        for coupling, error in errors.items():
            precision = self.precision.get(coupling, 1.0)
            if context is not None:
                next_action = getattr(context, "next_action", None)
                action_coupling = getattr(next_action, "coupling_type", None)
                if action_coupling is not None and action_coupling == coupling:
                    precision *= 1.2  # boost precision for the active action coupling
            weighted[coupling] = error * precision
        return weighted

    def get_precision(self, coupling: str) -> float:
        return self.precision.get(coupling, 1.0)

    def set_precision(self, coupling: str, value: float) -> None:
        self.precision[coupling] = max(0.1, min(5.0, float(value)))

    def get_all_precision(self) -> dict[str, float]:
        return self.precision.copy()


@dataclass
class PredictiveContext:
    """Result of the PREDICT phase — forward model output.

    Maps to Anokhin's "acceptor of results" comparison:
    - predicted_state: where the system is heading
    - predicted_needs: what resources/context will be needed
    - predicted_risks: where coherence may break
    - suggested_future_letters: letters to write now for the future self
    - suggested_notes_preload: context to preload in notes
    - goal_boosts: predictive priority adjustments for active goals
    - preventive_plans: what-if scenarios generated before action
    """

    # State trajectory prediction
    predicted_valence: float = 0.0
    predicted_arousal: float = 0.0
    predicted_clarity: float = 0.0
    prediction_horizon_hours: float = 6.0  # default: SLOW DESIRE cycle
    confidence: float = 0.5  # 0-1

    # Anticipated needs
    predicted_needs: list[str] = field(default_factory=list)
    missing_context_keys: list[str] = field(default_factory=list)

    # Risk assessment
    predicted_risks: list[dict[str, Any]] = field(default_factory=list)
    coherence_break_risk: float = 0.0  # 0-1

    # Proactive outputs
    suggested_future_letters: list[dict] = field(default_factory=list)
    suggested_notes_preload: list[dict] = field(default_factory=list)

    # Goal prioritization hints
    goal_boosts: dict[str, float] = field(default_factory=dict)

    # Preventive branching (what-if scenarios before action)
    preventive_plans: list[dict] = field(default_factory=list)

    # Neuromodulator snapshot for Hindsight correlation
    neuromodulator_snapshot: dict | None = None

    # M07/T7.4: the feature vector used for this prediction (50-dim training
    # contract) — LearnStep uses it as x in the supervised update
    # (x, measured@t+H) so acceptor error actually drives weights.
    training_features: Any | None = None

    # Metadata
    generated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    source_tick_stress: float = 0.0
    source_leading_motive: str = ""

    def has_actionable_predictions(self, confidence_threshold: float = 0.6) -> bool:
        """Check if predictions are confident enough to act on."""
        return self.confidence >= confidence_threshold and bool(
            self.suggested_future_letters or self.suggested_notes_preload or self.goal_boosts
        )

    def to_dict(self) -> dict:
        return {
            "predicted_valence": self.predicted_valence,
            "predicted_arousal": self.predicted_arousal,
            "predicted_clarity": self.predicted_clarity,
            "prediction_horizon_hours": self.prediction_horizon_hours,
            "confidence": self.confidence,
            "predicted_needs": self.predicted_needs,
            "missing_context_keys": self.missing_context_keys,
            "predicted_risks": self.predicted_risks,
            "coherence_break_risk": self.coherence_break_risk,
            "suggested_future_letters": self.suggested_future_letters,
            "suggested_notes_preload": self.suggested_notes_preload,
            "goal_boosts": self.goal_boosts,
            "preventive_plans": self.preventive_plans,
            "generated_at": self.generated_at,
            "source_tick_stress": self.source_tick_stress,
            "source_leading_motive": self.source_leading_motive,
        }


def _config_section(config: Any, name: str) -> dict[str, Any]:
    """Read a thresholds section from a duck-typed config (fail-soft)."""
    if config is None:
        return {}
    if isinstance(config, dict):
        section = config.get(name)
    else:
        section = getattr(config, name, None)
    return section if isinstance(section, dict) else {}


class PredictStep:
    """PREDICT phase executor.

    Runs after PERCEIVE (apperception synthesis) and before MOTIVE/GOAL.
    Implements the forward model of a generative functional system:
    1. Extrapolate state vector trends (valence, arousal, clarity)
    2. Query Hindsight for pattern-based predictions
    3. Generate proactive future-letters for anticipated events
    4. Preload notes with predicted missing context
    5. Compute goal priority boosts from predicted valence
    6. Generate affordance-based preventive plans (what-if branching)
    7. Record the prediction in the OutcomeLedger for deferred validation
    """

    def __init__(
        self,
        coupling_monitor: Any | None = None,
        forward_model: Any | None = None,
        hindsight_recall_fn: Any | None = None,
        hindsight_retain_fn: Any | None = None,
        future_letters_append_fn: Any | None = None,
        notes_preload_fn: Any | None = None,
        state_store: Any | None = None,  # T7.3: binary transitions replay
        outcome_ledger: Any | None = None,  # 7.2.4: deferred validation
        config: Any | None = None,  # thresholds.yaml-shaped, duck-typed
        prediction_horizon_hours: float = PREDICT_STEP_CONFIG["prediction_horizon_hours"],
        confidence_threshold: float = PREDICT_STEP_CONFIG["confidence_threshold"],
        valence_drift_weight: float = PREDICT_STEP_CONFIG["valence_drift_weight"],
        arousal_drift_weight: float = PREDICT_STEP_CONFIG["arousal_drift_weight"],
        clarity_drift_weight: float = PREDICT_STEP_CONFIG["clarity_drift_weight"],
    ) -> None:
        """
        Args:
            coupling_monitor: formation-rate provider (``get_formation_rate()``
                → ``rate_per_hour``); optional (default rate 1.0).
            forward_model: duck-typed learned model (``predict``, ``update``,
                ``is_trained_enough``); optional — linear drift fallback.
            hindsight_recall_fn / hindsight_retain_fn: Hindsight seams
                (payload prep only; the pipeline performs retains).
            future_letters_append_fn: future-letters service seam; default
                collects into :attr:`future_letters_outbox` (no cross-service
                file writes from autonomy-core).
            notes_preload_fn: notes preload seam; default routes through
                ``future_letters_append_fn`` as a ``predictive_preload``.
            state_store: T7.3 StateStore for binary transitions replay.
            outcome_ledger: duck-typed ``record_prediction(...)`` ledger
                (sibling-epic module); fail-soft when absent.
            config: duck-typed config exposing threshold sections.
        """
        self.coupling_monitor = coupling_monitor
        self.forward_model = forward_model
        self.hindsight_recall = hindsight_recall_fn
        self.hindsight_retain = hindsight_retain_fn
        self.future_letters_append = future_letters_append_fn or self._default_future_letters_append
        self.notes_preload = notes_preload_fn or self._default_notes_preload
        self.state_store = state_store
        self.outcome_ledger = outcome_ledger
        self.config = config
        self.prediction_horizon_hours = float(prediction_horizon_hours)
        self.confidence_threshold = float(confidence_threshold)
        self.valence_drift_weight = float(valence_drift_weight)
        self.arousal_drift_weight = float(arousal_drift_weight)
        self.clarity_drift_weight = float(clarity_drift_weight)

        # Precision weighting for Active Inference
        self.precision_weighting = PrecisionWeighting()

        # For tracking training progress
        self._forward_model_samples = 0

        # Future-letters outbox (default sink when no service seam injected)
        self.future_letters_outbox: list[dict] = []

        # Previous tick's features for the online SGD update
        # (features_t, target_{t+1} = actual measured state)
        self._prev_features: np.ndarray | None = None
        self._prev_prediction: np.ndarray | None = None
        self._prev_horizon_hours: float = 0.0

    # ------------------------------------------------------------------
    # Forward model training (online SGD + replay)
    # ------------------------------------------------------------------

    def _update_forward_model(self, system_state: Any) -> float:
        """Update the forward model with actual measurements from the last tick.

        Training data: (features_{t-1}, action_{t-1}) -> actual_state_t.
        Called at the start of ``execute()``.
        """
        if self._prev_features is None or self.forward_model is None:
            return 0.0

        if not (
            system_state
            and getattr(system_state, "actual_valence", None) is not None
        ):
            return 0.0

        target = np.array(
            [
                system_state.actual_valence,
                system_state.actual_arousal,
                system_state.actual_clarity,
            ],
            dtype=np.float32,
        )

        # Single SGD step with previous features and current actual state.
        # Fail-soft (Epic 7.12.7 policy): the production seam
        # (PredictLearnClient via the 7.11 wiring) may not expose a
        # synchronous update(), and the RPC may be down — warn and skip
        # this training step, never kill the tick.
        update_fn = getattr(self.forward_model, "update", None)
        if not callable(update_fn):
            logger.warning(
                "forward model lacks a callable update() — prediction "
                "training skipped (fail-soft); tick continues"
            )
            return 0.0
        try:
            loss = float(update_fn(self._prev_features, target))
        except Exception as exc:
            logger.warning(
                "forward model update failed (%s: %s) — prediction training "
                "skipped (fail-soft); tick continues",
                type(exc).__name__,
                exc,
            )
            return 0.0
        self._forward_model_samples += 1

        # T7.3: store the binary transition in StateStore for replay
        if self.state_store:
            try:
                self.state_store.store_binary_transition(
                    features=self._prev_features,
                    target=target,
                    horizon_hours=self._prev_horizon_hours,
                    lease_holder="predict_step",
                )
            except Exception as exc:
                logger.debug("StateStore binary transition store failed: %s", exc)

        # Store the transition in Hindsight for future replay
        if self.hindsight_retain:
            try:
                self.hindsight_retain(
                    content=(
                        f"Forward model training: features->actual "
                        f"(valence={target[0]:.3f}, arousal={target[1]:.3f}, "
                        f"clarity={target[2]:.3f}), loss={loss:.4f}"
                    ),
                    context="forward_model_training",
                    tags=["forward_model", "training", "online_sgd"],
                    occurred_at=datetime.now(UTC).isoformat(),
                )
            except Exception as exc:
                logger.debug("Hindsight retain failed for forward model training: %s", exc)

        logger.debug("Forward model updated: loss=%.4f, samples=%d", loss, self._forward_model_samples)
        return loss

    def _store_features_for_training(
        self,
        current_valence: float,
        current_arousal: float,
        current_clarity: float,
        stress_level: float,
        formation_rate: float,
        hours_ahead: float,
        system_state: Any = None,
        stress: Any = None,
        leading_motive: str = "",
        active_goals: list | None = None,
    ) -> np.ndarray:
        """Build and store features for the next tick's training."""
        features = self._build_forward_features(
            current_valence,
            current_arousal,
            current_clarity,
            stress_level,
            formation_rate,
            hours_ahead,
            system_state,
            stress,
            leading_motive,
            active_goals,
        )
        self._prev_features = features
        self._prev_horizon_hours = hours_ahead
        return features

    def _replay_from_hindsight(self) -> int:
        """Recall training transitions from StateStore/Hindsight, refill replay.

        Returns the number of transitions added.
        """
        transitions: list = []

        # T7.3: primary source — StateStore binary_transitions table
        if self.state_store:
            try:
                since = time.time() - 86400  # last 24 hours
                transitions = self.state_store.get_binary_transitions(limit=500, since=since)
                logger.debug("StateStore replay: %d transitions", len(transitions))
            except Exception as exc:
                logger.debug("StateStore replay failed: %s", exc)

        # Fallback: Hindsight
        if not transitions and self.hindsight_recall:
            try:
                self.hindsight_recall(
                    "forward_model_training training transitions features target"
                )
                logger.debug("Hindsight recall for forward_model_training issued")
            except Exception as exc:
                logger.debug("Hindsight recall failed for replay: %s", exc)
                return 0

        # Add transitions to the replay buffer (MLP-model duck-typing)
        if transitions and self.forward_model is not None:
            if hasattr(self.forward_model, "add_to_replay_buffer"):
                for item in transitions:
                    try:
                        features, target, _horizon = item
                    except (TypeError, ValueError):
                        continue
                    self.forward_model.add_to_replay_buffer(features, target)

                buffer = getattr(self.forward_model, "_replay_buffer", [])
                batch_size = getattr(self.forward_model, "replay_batch_size", 8)
                if hasattr(self.forward_model, "replay_from_hindsight") and len(buffer) >= batch_size:
                    self.forward_model.replay_from_hindsight([])

        return len(transitions)

    def _maybe_replay_from_hindsight(self) -> None:
        """Periodically refill the replay buffer from Hindsight (every 50 ticks)."""
        if self._forward_model_samples > 0 and self._forward_model_samples % 50 == 0:
            added = self._replay_from_hindsight()
            if added > 0:
                logger.info("Refilled replay buffer from Hindsight: +%d transitions", added)

    # ------------------------------------------------------------------
    # Proactive sinks (future letters / notes preload)
    # ------------------------------------------------------------------

    def _default_future_letters_append(self, letter: dict) -> str:
        """Default sink: in-memory outbox + INFO log.

        The source wrote directly via ``future_letters_notes.append_letter``;
        eidos keeps future-letters ownership in the future-letters service,
        so the pipeline injects ``future_letters_append_fn`` (MCP/HTTP). The
        default never writes cross-service files.
        """
        letter_id = f"predictive_{len(self.future_letters_outbox) + 1:04d}"
        self.future_letters_outbox.append(letter)
        logger.info(
            "Predictive future-letter queued to outbox: %s (%s)",
            letter_id,
            letter.get("letter_type", "unknown"),
        )
        return letter_id

    def _default_notes_preload(self, key: str, content: str, ttl_hours: float) -> bool:
        """Default preload: route through future-letters as predictive_preload."""
        letter = {
            "letter_type": "predictive_preload",
            "trigger": f"Predictive preload for {key} (TTL: {ttl_hours}h)",
            "created": datetime.now(UTC).isoformat(),
            "title": f"Predictive Preload: {key}",
            "content": content,
            "action_required": f"Context preloaded for predicted need: {key}",
            "priority": "medium",
            "ttl_hours": ttl_hours,
            "state": "PENDING",
        }
        self.future_letters_append(letter)
        return True

    # ------------------------------------------------------------------
    # State extrapolation
    # ------------------------------------------------------------------

    def _resolve_drift(self) -> tuple[dict[str, float], dict[str, float], float, float]:
        """Resolve (rates, weights, formation-counteract, formation-warning).

        Injected config (thresholds.yaml-shaped) wins; ported defaults from
        ``config/thresholds.yaml`` otherwise.
        """
        rates = dict(DRIFT_RATES)
        weights = dict(DRIFT_WEIGHTS)
        counteract = DRIFT_FORMATION_RATE_COUNTERACT
        warning = FORMATION_WARNING

        drift = _config_section(self.config, "drift")
        if drift:
            rates.update(drift.get("rates") or {})
            weights.update(drift.get("weights") or {})
            if drift.get("formation_rate_counteract") is not None:
                counteract = float(drift["formation_rate_counteract"])

        formation = _config_section(self.config, "formation_thresholds")
        if formation.get("warning") is not None:
            warning = float(formation["warning"])

        return rates, weights, counteract, warning

    def _extrapolate_state_vector(
        self,
        current_valence: float,
        current_arousal: float,
        current_clarity: float,
        stress_level: float,
        formation_rate: float,
        hours_ahead: float,
        system_state: Any = None,
        stress: Any = None,
        leading_motive: str = "",
        active_goals: list | None = None,
    ) -> tuple[float, float, float]:
        """Extrapolate the state vector via the learned forward model when
        trained; otherwise linear drift extrapolation (source behavior).
        """
        model = self.forward_model
        if model is not None and getattr(model, "is_trained_enough", False):
            features = self._build_forward_features(
                current_valence,
                current_arousal,
                current_clarity,
                stress_level,
                formation_rate,
                hours_ahead,
                system_state,
                stress,
                leading_motive,
                active_goals,
            )
            pred = model.predict(features)
            pred_valence, pred_arousal, pred_clarity = pred[0], pred[1], pred[2]
            self._forward_model_samples += 1
            return float(pred_valence), float(pred_arousal), float(pred_clarity)

        # Fallback: linear extrapolation (source behavior)
        rates, weights, counteract, warning = self._resolve_drift()

        valence_drift = rates["valence"] * stress_level * weights["valence"]
        arousal_drift = rates["arousal"] * stress_level * weights["arousal"]
        clarity_drift = rates["clarity"] * abs(current_arousal) * weights["clarity"]

        # Formation rate counteracts drift (learning stabilizes)
        if formation_rate > warning:
            valence_drift *= counteract
            clarity_drift *= counteract

        predicted_valence = max(-1.0, min(1.0, current_valence + valence_drift * hours_ahead))
        predicted_arousal = max(0.0, min(1.0, current_arousal + arousal_drift * hours_ahead))
        predicted_clarity = max(0.0, min(1.0, current_clarity + clarity_drift * hours_ahead))
        return predicted_valence, predicted_arousal, predicted_clarity

    @staticmethod
    def _safe_float(value: Any, default: float = 0.0) -> float:
        """Safely convert to float, tolerating Mock objects and None."""
        try:
            if value is None:
                return default
            from unittest.mock import Mock

            if isinstance(value, Mock):
                return default
            if type(value).__name__ in ("Mock", "MagicMock", "AsyncMock"):
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------
    # 50-dim forward features (training contract M07/T7.4)
    # ------------------------------------------------------------------

    def _build_forward_features(
        self,
        current_valence: float,
        current_arousal: float,
        current_clarity: float,
        stress_level: float,
        formation_rate: float,
        hours_ahead: float,
        system_state: Any = None,
        stress: Any = None,
        leading_motive: str = "",
        active_goals: list | None = None,
    ) -> np.ndarray:
        """Build the 50-dimensional forward-model feature vector.

        Indices 0-33 mirror the source contract; 34-49 are the generative-FS
        features (RhythmicState, AffordanceSpace summary, FS state).
        """
        features = np.zeros(50, dtype=np.float32)

        # Current state (0-2)
        features[0] = current_valence
        features[1] = current_arousal
        features[2] = current_clarity

        # System dynamics (3-5)
        features[3] = stress_level
        features[4] = formation_rate
        features[5] = hours_ahead

        # Valence dynamics (6-9)
        valences = self._valence_list(system_state)
        if valences:
            features[6] = float(np.mean(valences))  # valence_mean
            features[7] = float(np.std(valences))  # valence_std
            features[8] = float(valences[-1] - valences[0]) if len(valences) > 1 else 0.0
            features[9] = float(
                np.mean([(v - features[6]) ** 3 for v in valences]) / (features[7] ** 3 + 1e-8)
            )  # valence_skew

        # Motivation context (10-17)
        if leading_motive:
            features[10] = float(hash(leading_motive) % 1000) / 1000.0
        if active_goals is not None:
            features[11] = float(len(active_goals))
            source_counts: dict[str, int] = {}
            for goal in active_goals:
                src = getattr(goal, "source", "unknown")
                source_counts[src] = source_counts.get(src, 0) + 1
            source_order = [
                "atrophy",
                "error_pressure",
                "valence",
                "prer11",
                "ethical_drive",
                "exploration",
            ]
            for i, src in enumerate(source_order):
                features[12 + i] = float(source_counts.get(src, 0))

        # Stress context (18-19)
        if stress is not None:
            source_val = getattr(stress, "source", None)
            if source_val is not None:
                features[18] = float(hash(str(getattr(source_val, "value", source_val))) % 1000) / 1000.0
            features[19] = float(len(stress_couplings(stress)))

        # Action context (20-21): patched by note_executed_action (M01)
        features[20] = 0.0  # action_type (0=none .. 4=exploration)
        features[21] = 0.0  # action_coupling hash

        # Valence gradient stats (22-26)
        if valences:
            v_arr = np.array(valences, dtype=np.float32)
            features[22] = float(np.mean(v_arr))
            features[23] = float(np.std(v_arr))
            features[24] = float(np.min(v_arr))
            features[25] = float(np.max(v_arr))
            features[26] = float(v_arr[-1] - v_arr[0]) if len(v_arr) > 1 else 0.0

        # Additional system metrics (27-33)
        if system_state is not None:
            features[27] = self._safe_float(getattr(system_state, "prediction_error_rate", 0.0))
            features[28] = self._safe_float(getattr(system_state, "A_W_prediction_error", 0.0))
            features[29] = self._safe_float(getattr(system_state, "A_O_prediction_error", 0.0))
            features[30] = self._safe_float(getattr(system_state, "A_A_signature_drift", 0.0))
            features[31] = self._safe_float(getattr(system_state, "prer11_activation", 1.0))
            features[32] = self._safe_float(getattr(system_state, "ethical_A_O_idle_hours", 0.0))
            features[33] = self._safe_float(getattr(system_state, "strategic_A_W_idle_hours", 0.0))

        # === Generative FS features (34-49) ===
        rhythmic_state = getattr(system_state, "rhythmic_state", None)
        phase = self._rhythmic_phase(rhythmic_state)
        if rhythmic_state is not None and phase is not None:
            features[34] = phase  # phase [0,1)
            features[35] = self._safe_float(getattr(rhythmic_state, "coherence", 0.5), 0.5)
            features[36] = self._safe_float(
                getattr(rhythmic_state, "entrainment_strength", 0.3), 0.3
            )
            features[37] = self._safe_float(getattr(rhythmic_state, "kata_progress", 0.0), 0.0)
            horizon = self._safe_float(
                getattr(rhythmic_state, "effective_horizon_hours", 6.0), 6.0
            )
            features[38] = min(1.0, horizon / 24.0)
        else:
            features[34] = 0.0
            features[35] = 0.5
            features[36] = 0.3
            features[37] = 0.0
            features[38] = 0.25

        # AffordanceSpace features (39-44)
        affordance_summary = getattr(system_state, "affordance_space_summary", None) or {}
        if affordance_summary.get("fs_affordance_counts"):
            dominant = affordance_summary.get("dominant_affordances", {}) or {}
            total_affordances = sum(affordance_summary.get("fs_affordance_counts", {}).values())
            features[39] = min(1.0, total_affordances / 10.0)  # affordance density
            if dominant:
                doms = [d for d in dominant.values() if d]
                net_values = [d.get("net_value", 0) for d in doms]
                valence_potentials = [d.get("valence_potential", 0) for d in doms]
                clarity_costs = [d.get("clarity_cost", 0) for d in doms]
                efforts = [d.get("effort_estimate", 0) for d in doms]
                if net_values:
                    features[40] = float(np.mean(net_values))
                    features[41] = float(np.max(net_values))
                if valence_potentials:
                    features[42] = float(np.mean(valence_potentials))
                if clarity_costs:
                    features[43] = float(np.mean(clarity_costs))
                if efforts:
                    features[44] = float(np.mean(efforts))

        # FS state features (45-49)
        if rhythmic_state is not None:
            fs_id = str(getattr(rhythmic_state, "current_fs_id", "") or "")
            if "inner_circle" in fs_id:
                features[45] = 1.0
            elif "combat" in fs_id:
                features[46] = 1.0
            elif "learning" in fs_id or "exploratory" in fs_id:
                features[47] = 1.0
            elif fs_id:
                features[48] = 1.0  # other/unknown
            features[49] = 1.0 if bool(getattr(rhythmic_state, "is_beat", False)) else 0.0

        return features

    @staticmethod
    def _valence_list(system_state: Any) -> list[float]:
        gradients = getattr(system_state, "valence_gradients", None)
        if not gradients:
            return []
        try:
            return [float(v) for v in gradients.values()]
        except (TypeError, ValueError):
            return []

    @staticmethod
    def _rhythmic_phase(rhythmic_state: Any) -> float | None:
        """Phase from an eidos RhythmicState (pure method / property shapes)."""
        if rhythmic_state is None:
            return None
        phase = getattr(rhythmic_state, "phase", None)
        if callable(phase):
            try:
                return float(phase())
            except Exception:
                return None
        phase_value = getattr(rhythmic_state, "phase_value", None)
        if phase_value is not None:
            try:
                return float(phase_value)
            except (TypeError, ValueError):
                return None
        if isinstance(phase, (int, float)):
            return float(phase)
        return None

    # ------------------------------------------------------------------
    # Hindsight patterns + confidence (T7.6/M10 single formula)
    # ------------------------------------------------------------------

    def _query_hindsight_patterns(
        self, stress: Any, leading_motive: str, active_goals: list | None
    ) -> dict[str, Any]:
        """Query Hindsight for historical patterns matching current state."""
        if not self.hindsight_recall:
            return {"patterns": [], "confidence_boost": 0.0}

        goal_ids = [getattr(g, "id", str(g)) for g in (active_goals or [])[:3]]
        query = " ".join(
            [
                f"stress level {float(getattr(stress, 'level', 0.0)):.2f}",
                f"source {stress_source_name(stress)}",
                f"leading motive {leading_motive}",
                f"active goals {goal_ids}",
            ]
        )
        try:
            result = self.hindsight_recall(query)
            return result if isinstance(result, dict) else {"patterns": [], "confidence_boost": 0.0}
        except Exception as exc:
            logger.debug("Hindsight recall failed in predict: %s", exc)
            return {"patterns": [], "confidence_boost": 0.0}

    def _compute_confidence(
        self,
        hindsight_boost: float,
        formation_rate: float,
        stress_level: float,
        vigilance_index: float,
        forward_model_trained: bool = False,
    ) -> float:
        """Single unified confidence formula (T7.6/M10).

        Base 0.5 + hindsight boost (0-0.3) + formation bonus (+0.1 if >1.0/hr)
        - stress penalty (-0.15 if >0.7) - 0.1*vigilance + forward-model bonus
        (+0.1 if trained), clamped to [0.1, 1.0].
        """
        confidence = 0.5
        confidence += hindsight_boost
        if formation_rate > 1.0:
            confidence += 0.1
        if stress_level > 0.7:
            confidence -= 0.15
        confidence -= 0.1 * vigilance_index
        if forward_model_trained:
            confidence += 0.1
        return max(0.1, min(1.0, confidence))

    # ------------------------------------------------------------------
    # Proactive outputs: future letters + notes preload
    # ------------------------------------------------------------------

    def _generate_future_letters(
        self,
        pred_ctx: PredictiveContext,
        stress: Any,
        leading_motive: str,
        active_goals: list | None,
    ) -> list[dict]:
        """Generate proactive future-letters based on predictions."""
        letters: list[dict] = []
        now = datetime.now(UTC).isoformat()

        # 1. Valence collapse risk letter
        if (
            pred_ctx.predicted_valence < PREDICT_STEP_CONFIG["valence_collapse_threshold"]
            and pred_ctx.confidence > self.confidence_threshold
        ):
            letters.append(
                {
                    "letter_type": "valence_recovery",
                    "trigger": (
                        f"Predicted valence drop to {pred_ctx.predicted_valence:.2f} "
                        f"in {pred_ctx.prediction_horizon_hours}h"
                    ),
                    "created": now,
                    "title": "Predicted Valence Recovery Needed",
                    "content": (
                        f"**Prediction**: Valence trending toward {pred_ctx.predicted_valence:.2f}\n"
                        f"**Horizon**: {pred_ctx.prediction_horizon_hours} hours\n"
                        f"**Current Stress**: {float(getattr(stress, 'level', 0.0)):.2f} "
                        f"({stress_source_name(stress)})\n"
                        f"**Leading Motive**: {leading_motive}\n\n"
                        f"**Action Required**: Targeted perturbation for affected motives. "
                        f"Consider ethical_A_O engagement or strategic_A_W recalibration."
                    ),
                    "action_required": "Inject targeted perturbation, monitor valence recovery",
                    "priority": "high",
                    "state": "PENDING",
                }
            )

        # 2. Atrophy risk letter
        formation_rate = self._formation_rate()
        atrophy_threshold = PREDICT_STEP_CONFIG["atrophy_formation_threshold"]
        if formation_rate < atrophy_threshold and pred_ctx.confidence > self.confidence_threshold:
            letters.append(
                {
                    "letter_type": "strategic_perturbation",
                    "trigger": f"Predicted low formation rate: {formation_rate:.2f}/hr",
                    "created": now,
                    "title": "Predicted Strategic Perturbation Needed",
                    "content": (
                        f"**Prediction**: Coupling formation rate at {formation_rate:.2f}/hr\n"
                        f"**Threshold**: {atrophy_threshold}/hr for atrophy warning\n"
                        f"**Horizon**: {pred_ctx.prediction_horizon_hours} hours\n\n"
                        f"**Action Required**: Inject controlled perturbation, monitor topology recovery."
                    ),
                    "action_required": "Inject synthetic perturbation, verify topology recovery",
                    "priority": "medium",
                    "state": "PENDING",
                }
            )

        # 3. Coherence break risk letter
        if pred_ctx.coherence_break_risk > PREDICT_STEP_CONFIG["coherence_break_risk_threshold"]:
            letters.append(
                {
                    "letter_type": "self_diagnostic",
                    "trigger": (
                        f"Predicted coherence break risk: {pred_ctx.coherence_break_risk:.2f}"
                    ),
                    "created": now,
                    "title": "Predicted Coherence Break Risk",
                    "content": (
                        f"**Prediction**: Coherence break risk at {pred_ctx.coherence_break_risk:.2f}\n"
                        f"**Predicted Clarity**: {pred_ctx.predicted_clarity:.2f}\n"
                        f"**Horizon**: {pred_ctx.prediction_horizon_hours} hours\n\n"
                        f"**Action Required**: Review ethical coupling health, reduce arousal if possible."
                    ),
                    "action_required": "Review ethical coupling health, reduce arousal",
                    "priority": "high",
                    "state": "PENDING",
                }
            )

        # 4. Goal-specific predictive letters
        boost_threshold = PREDICT_STEP_CONFIG["boost_threshold"]
        if active_goals:
            for goal in active_goals:
                boost = pred_ctx.goal_boosts.get(getattr(goal, "id", ""), 0)
                if boost > boost_threshold:
                    letters.append(
                        {
                            "letter_type": "intrinsic_desire",
                            "trigger": f"Predictive boost for goal {goal.id}: +{boost:.2f}",
                            "created": now,
                            "title": f"Predictive Priority Boost: {getattr(goal, 'name', goal.description if hasattr(goal, 'description') else goal.id)}",
                            "content": (
                                f"**Goal**: {getattr(goal, 'name', goal.id)} (id: {goal.id})\n"
                                f"**Predicted Boost**: +{boost:.2f}\n"
                                f"**Reason**: Predicted high valence alignment\n"
                                f"**Horizon**: {pred_ctx.prediction_horizon_hours} hours\n\n"
                                f"**Action Required**: Prioritize this goal in next SLOW DESIRE cycle."
                            ),
                            "action_required": "Elevate goal priority in next planning cycle",
                            "priority": "medium",
                            "goal_id": goal.id,
                            "state": "PENDING",
                        }
                    )

        return letters

    def _preload_notes_context(
        self, pred_ctx: PredictiveContext, stress: Any, leading_motive: str
    ) -> list[dict]:
        """Preload predicted missing context into notes via future-letters."""
        preloads: list[dict] = []
        formation_rate = self._formation_rate()

        for key in pred_ctx.missing_context_keys:
            if key == "coupling_health":
                content = (
                    f"# Coupling Health Snapshot (Predictive)\n\n"
                    f"**Predicted at**: {pred_ctx.generated_at}\n"
                    f"**Stress**: {float(getattr(stress, 'level', 0.0)):.2f} "
                    f"({stress_source_name(stress)})\n"
                    f"**Leading Motive**: {leading_motive}\n"
                    f"**Formation Rate**: {formation_rate}/hr\n"
                    f"**Predicted Valence**: {pred_ctx.predicted_valence:.2f}\n"
                    f"**Predicted Clarity**: {pred_ctx.predicted_clarity:.2f}\n"
                )
            elif key == "goal_status":
                top = (
                    max(pred_ctx.goal_boosts.items(), key=lambda item: item[1])[0]
                    if pred_ctx.goal_boosts
                    else "none"
                )
                content = (
                    f"# Goal Status Snapshot (Predictive)\n\n"
                    f"**Predicted at**: {pred_ctx.generated_at}\n"
                    f"**Active Goals**: {len(pred_ctx.goal_boosts)} with predictive boosts\n"
                    f"**Top Boosted**: {top}\n"
                )
            elif key == "hindsight_patterns":
                content = (
                    f"# Hindsight Patterns (Predictive Query)\n\n"
                    f"**Queried at**: {pred_ctx.generated_at}\n"
                    f"**Context**: stress={float(getattr(stress, 'level', 0.0)):.2f}, "
                    f"motive={leading_motive}\n"
                    f"**Patterns Found**: {len(pred_ctx.predicted_risks)} risk patterns\n"
                )
            else:
                content = (
                    f"# Predictive Preload: {key}\n\n"
                    f"**Generated**: {pred_ctx.generated_at}\n"
                    f"**Context**: {pred_ctx.source_tick_stress} stress, "
                    f"{pred_ctx.source_leading_motive} motive\n"
                )

            self.notes_preload(key, content, pred_ctx.prediction_horizon_hours)
            preloads.append({"key": key, "ttl_hours": pred_ctx.prediction_horizon_hours})

        return preloads

    # ------------------------------------------------------------------
    # Preventive branching (what-if scenarios before action)
    # ------------------------------------------------------------------

    def _generate_preventive_variants(
        self,
        stress: Any,
        leading_motive: str,  # noqa: ARG002 — source API compat
        active_goals: list | None,
        system_state: Any,
        predicted_valence: float,
        predicted_arousal: float,
        predicted_clarity: float,
        flexibility_index: float = 0.5,
    ) -> list[dict]:
        """Generate preventive what-if variants before action.

        Anokhin's generative-functional-system logic: generate alternative
        action variants BEFORE committing, evaluate each against the acceptor
        (desired outcome), and store acceptable variants as preventive plans.

        Args:
            flexibility_index: neuromodulator-derived flexibility (0-1);
                higher = more exploration in preventive branching.
        """
        variants: list[dict] = []
        action_candidates = self._generate_action_candidates(
            stress, active_goals, system_state
        )

        # NOTE: the source carried a dead expression here
        # (``0.5 + 0.5 * flexibility_index``); the flexibility gating below is
        # the only functional use and is kept.
        for candidate in action_candidates:
            # Skip exploration variants when flexibility is low
            if candidate["type"] == "exploration" and flexibility_index < 0.4:
                continue

            predicted_outcome = self._simulate_action_outcome(
                candidate,
                stress,
                predicted_valence,
                predicted_arousal,
                predicted_clarity,
                system_state,
            )

            acceptor_valence = self._get_acceptor_valence(active_goals)
            acceptor_arousal = self._get_acceptor_arousal(stress, active_goals)
            acceptor_clarity = self._get_acceptor_clarity(active_goals)

            valence_error = abs(predicted_outcome["valence"] - acceptor_valence)
            arousal_error = abs(predicted_outcome["arousal"] - acceptor_arousal)
            clarity_error = abs(predicted_outcome["clarity"] - acceptor_clarity)
            total_error = (valence_error + arousal_error + clarity_error) / 3.0

            # Flexibility widens the acceptable error band (0.3 → 0.39)
            error_threshold = PREDICT_STEP_CONFIG["acceptable_prediction_error"] * (
                1.0 + 0.3 * flexibility_index
            )

            if total_error < error_threshold:
                now = datetime.now(UTC).isoformat()
                plan = {
                    "plan_type": "preventive_plan",
                    "trigger": f"Preventive plan for {candidate['description']}",
                    "created": now,
                    "title": f"Preventive Plan: {candidate['description']}",
                    "content": (
                        f"**Candidate Action**: {candidate['description']}\n"
                        f"**Predicted Valence**: {predicted_outcome['valence']:.2f}\n"
                        f"**Predicted Arousal**: {predicted_outcome['arousal']:.2f}\n"
                        f"**Predicted Clarity**: {predicted_outcome['clarity']:.2f}\n"
                        f"**Acceptor Valence**: {acceptor_valence:.2f}\n"
                        f"**Prediction Error**: {total_error:.3f}\n"
                        f"**Flexibility Index**: {flexibility_index:.2f}\n"
                        f"**Horizon**: {self.prediction_horizon_hours} hours\n\n"
                        f"**Action Required**: Execute this plan if conditions match."
                    ),
                    "action_required": f"Execute {candidate['description']} when conditions match",
                    "priority": "medium",
                    "state": "PENDING",
                    "plan_data": {
                        "candidate": candidate,
                        "predicted_outcome": predicted_outcome,
                        "total_error": total_error,
                        "flexibility_index": flexibility_index,
                    },
                }
                variants.append(plan)

        return variants

    def _generate_action_candidates(
        self, stress: Any, active_goals: list | None, system_state: Any
    ) -> list[dict]:
        """Generate candidate actions from current state and goals.

        Affordance-first (generative FS): when ``affordance_space_summary``
        carries viable dominant affordances they become the candidates;
        otherwise the source's hardcoded family applies.
        """
        candidates: list[dict] = []

        affordance_summary = getattr(system_state, "affordance_space_summary", None) or {}
        if affordance_summary.get("fs_affordance_counts"):
            dominant = affordance_summary.get("dominant_affordances", {}) or {}
            for _fs_id, dom in dominant.items():
                if dom and dom.get("is_viable", False):
                    candidates.append(
                        {
                            "type": "affordance_based",
                            "description": (
                                f"Affordance: {dom.get('action_type', 'unknown')} "
                                f"on {dom.get('coupling_target', 'unknown')}"
                            ),
                            "coupling": dom.get("coupling_target", ""),
                            "params": {"intensity": "moderate", "source": "affordance"},
                            "affordance_data": dom,
                        }
                    )

        if not candidates:
            # 1. Valence recovery
            valences = self._valence_list(system_state)
            if valences:
                avg_valence = sum(valences) / len(valences)
                if avg_valence < PREDICT_STEP_CONFIG["valence_recovery_threshold"]:
                    candidates.append(
                        {
                            "type": "valence_recovery",
                            "description": "Engage ethical_A_O coupling for valence recovery",
                            "coupling": "ethical_A_O",
                            "params": {"intensity": "moderate"},
                        }
                    )

            # 2. Atrophy prevention
            formation_rate = self._formation_rate()
            if formation_rate < PREDICT_STEP_CONFIG["atrophy_formation_threshold"]:
                candidates.append(
                    {
                        "type": "atrophy_prevention",
                        "description": "Inject synthetic perturbation to prevent topology collapse",
                        "coupling": "strategic_A_W",
                        "params": {"perturbation_type": "exploratory_A_W"},
                    }
                )

            # 3. Goal-directed actions
            if active_goals:
                for goal in active_goals:
                    coupling_type = getattr(goal, "coupling_type", None)
                    if coupling_type:
                        candidates.append(
                            {
                                "type": "goal_pursuit",
                                "description": (
                                    f"Pursue goal {getattr(goal, 'name', goal.id)} "
                                    f"via {coupling_type}"
                                ),
                                "coupling": str(
                                    getattr(coupling_type, "value", coupling_type)
                                ),
                                "params": {"goal_id": goal.id},
                            }
                        )

            # 4. Exploration (PRER-11)
            if not active_goals or len(active_goals) < 2:
                candidates.append(
                    {
                        "type": "exploration",
                        "description": "Exploratory coupling formation for continual learning",
                        "coupling": "exploratory_A_W",
                        "params": {"intensity": "low"},
                    }
                )

        return candidates

    _ACTION_CODE_BY_TYPE = {
        "valence_recovery": 1,
        "atrophy_prevention": 2,
        "goal_pursuit": 3,
        "exploration": 4,
    }

    def note_executed_action(self, action_code: int) -> None:
        """Record which action was actually executed in the current interval (M01).

        Patches the action slot (index 20) of the stored training features so
        the pair (features_t, actual_state_t+1) teaches the model ACTION
        effects. 0=none, 1=valence_recovery, 2=atrophy_prevention,
        3=goal_pursuit, 4=exploration.
        """
        if self._prev_features is not None:
            self._prev_features[20] = float(action_code)

    def _simulate_action_outcome(
        self,
        candidate: dict,
        stress: Any,
        base_valence: float,
        base_arousal: float,
        base_clarity: float,
        system_state: Any,
    ) -> dict[str, float]:
        """Simulate a candidate action's outcome via the forward model (M01).

        When the model is not trained, fall back HONESTLY to predict-last-value
        (base state) — never per-type magic constants.
        """
        model = self.forward_model
        if model is None or not getattr(model, "is_trained_enough", False):
            logger.debug(
                "simulate_action_outcome: model unavailable/untrained, "
                "predict-last-value for %s",
                candidate.get("type", "unknown"),
            )
            return {
                "valence": base_valence,
                "arousal": base_arousal,
                "clarity": base_clarity,
            }

        formation_rate = (
            float(system_state.coupling_formation_rate)
            if system_state is not None
            and getattr(system_state, "coupling_formation_rate", None) is not None
            else 1.0
        )
        features = self._build_forward_features(
            base_valence,
            base_arousal,
            base_clarity,
            float(getattr(stress, "level", 0.0)) if stress is not None else 0.0,
            formation_rate,
            self.prediction_horizon_hours,
            system_state,
            stress,
            "",
            None,
        )
        features[20] = float(self._ACTION_CODE_BY_TYPE.get(candidate.get("type", ""), 0))
        pred = np.clip(model.predict(features), [-1.0, 0.0, 0.0], [1.0, 1.0, 1.0])
        return {"valence": float(pred[0]), "arousal": float(pred[1]), "clarity": float(pred[2])}

    # ------------------------------------------------------------------
    # Acceptor of results (Anokhin): desired-state extraction from goals
    # ------------------------------------------------------------------

    def _get_acceptor_valence(self, active_goals: list | None) -> float:
        """Desired valence from active goals (acceptor of results, T5.4)."""
        if not active_goals:
            return 0.0  # neutral baseline

        target_valences: list[float] = []
        for goal in active_goals:
            target = self._parse_target_valence(goal)
            if target is not None:
                weight = 1.0 + self._safe_float(getattr(goal, "user_value", 0.0))
                target_valences.append(target * weight)

        if target_valences:
            return sum(target_valences) / len(target_valences)

        valence_goals = [g for g in active_goals if getattr(g, "source", None) == "valence"]
        if valence_goals:
            return 0.5

        intrinsic = [
            g for g in active_goals if getattr(g, "source", None) == "intrinsic_desire"
        ]
        if intrinsic:
            return 0.3

        return 0.0

    def _get_acceptor_arousal(self, stress: Any, active_goals: list | None) -> float:
        """Desired arousal from active goals (T5.4); 0.4 default."""
        del stress  # source signature compatibility
        if not active_goals:
            return 0.4

        target_arousals: list[float] = []
        for goal in active_goals:
            target = self._parse_target_arousal(goal)
            if target is not None:
                weight = 1.0 + self._safe_float(getattr(goal, "user_value", 0.0))
                target_arousals.append(target * weight)

        if target_arousals:
            return sum(target_arousals) / len(target_arousals)
        return 0.4

    def _get_acceptor_clarity(self, active_goals: list | None) -> float:
        """Desired clarity from active goals (T5.4); 0.8 default."""
        if not active_goals:
            return 0.8

        target_clarities: list[float] = []
        for goal in active_goals:
            target = self._parse_target_clarity(goal)
            if target is not None:
                weight = 1.0 + self._safe_float(getattr(goal, "user_value", 0.0))
                target_clarities.append(target * weight)

        if target_clarities:
            return sum(target_clarities) / len(target_clarities)
        return 0.8

    def _parse_target_valence(self, goal: Any) -> float | None:
        """Parse target valence from ``goal.success_criteria``.

        Formats: "valence > 0.5" → 0.7; "valence >= 0.3" → 0.5;
        "achieve valence 0.8" → 0.8; "reach clarity 0.7" → None.
        """
        criteria = str(getattr(goal, "success_criteria", "") or "").lower()
        if not criteria:
            return None

        match = re.search(r"valence\s*([><]=?)\s*([0-9.]+)", criteria)
        if match:
            op, value = match.groups()
            val = float(value)
            if op in (">", ">="):
                return min(1.0, val + 0.2)
            return max(-1.0, val - 0.2)

        match = re.search(r"(?:achieve|reach)\s+valence\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))

        match = re.search(r"valence\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))
        return None

    def _parse_target_arousal(self, goal: Any) -> float | None:
        """Parse target arousal from ``goal.success_criteria`` (mirrors valence)."""
        criteria = str(getattr(goal, "success_criteria", "") or "").lower()
        if not criteria:
            return None

        match = re.search(r"arousal\s*([><]=?)\s*([0-9.]+)", criteria)
        if match:
            op, value = match.groups()
            val = float(value)
            if op in (">", ">="):
                return min(1.0, val + 0.2)
            return max(0.0, val - 0.2)

        match = re.search(r"(?:achieve|reach)\s+arousal\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))

        match = re.search(r"arousal\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))
        return None

    def _parse_target_clarity(self, goal: Any) -> float | None:
        """Parse target clarity from ``goal.success_criteria`` (mirrors valence)."""
        criteria = str(getattr(goal, "success_criteria", "") or "").lower()
        if not criteria:
            return None

        match = re.search(r"clarity\s*([><]=?)\s*([0-9.]+)", criteria)
        if match:
            op, value = match.groups()
            val = float(value)
            if op in (">", ">="):
                return min(1.0, val + 0.2)
            return max(0.0, val - 0.2)

        match = re.search(r"(?:achieve|reach)\s+clarity\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))

        match = re.search(r"clarity\s+([0-9.]+)", criteria)
        if match:
            return float(match.group(1))
        return None

    def _compute_goal_boosts(
        self,
        active_goals: list | None,
        predicted_valence: float,
        predicted_arousal: float,
        leading_motive: str,
        motivation_index: float = 0.5,
    ) -> dict[str, float]:
        """Predictive priority boosts for active goals (source heuristics)."""
        boosts: dict[str, float] = {}
        if not active_goals:
            return boosts

        for goal in active_goals:
            boost = 0.0
            source = getattr(goal, "source", None)
            if source == "intrinsic_desire" and predicted_valence > 0.2:
                boost += 0.3 * motivation_index
            elif source == "valence" and predicted_valence < -0.2:
                boost += 0.4 * motivation_index
            elif source == "error_pressure" and predicted_valence < 0:
                boost += 0.2 * motivation_index
            elif source == "prer11" and predicted_arousal < 0.4:
                boost += 0.3 * motivation_index

            # Motive alignment (source): goals whose coupling matches the
            # leading motive earn a boost.
            coupling_type = getattr(goal, "coupling_type", None)
            if coupling_type is not None and leading_motive and leading_motive in str(
                getattr(coupling_type, "value", coupling_type)
            ):
                boost += 0.2 * motivation_index

            if boost > 0:
                boosts[goal.id] = min(1.0, boost)
        return boosts

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _formation_rate(self) -> float:
        if self.coupling_monitor is None:
            return 1.0
        try:
            stats = self.coupling_monitor.get_formation_rate()
            return float(stats.get("rate_per_hour", 1.0))
        except Exception as exc:
            logger.debug("formation rate lookup failed: %s", exc)
            return 1.0

    def _current_fs_id(self, system_state: Any) -> str:
        rhythmic = getattr(system_state, "rhythmic_state", None)
        fs_id = getattr(rhythmic, "current_fs_id", None) if rhythmic is not None else None
        return str(fs_id) if fs_id else "autonomy_tick"

    def _record_in_outcome_ledger(self, pred_ctx: PredictiveContext, system_state: Any) -> None:
        """OutcomeLedger integration (acceptance 7.2.4): deferred validation.

        Records the prediction so the ledger can compare it against measured
        outcomes when due (Anokhin's acceptor of results). Fail-soft: a
        missing/raised ledger never breaks the tick.
        """
        if self.outcome_ledger is None:
            return
        record = getattr(self.outcome_ledger, "record_prediction", None)
        if not callable(record):
            return
        try:
            goal_id = ""
            if pred_ctx.goal_boosts:
                goal_id = max(pred_ctx.goal_boosts.items(), key=lambda item: item[1])[0]
            record(
                fs_id=self._current_fs_id(system_state),
                goal_id=goal_id,
                predicted_valence=pred_ctx.predicted_valence,
                predicted_arousal=pred_ctx.predicted_arousal,
                predicted_clarity=pred_ctx.predicted_clarity,
                horizon_hours=pred_ctx.prediction_horizon_hours,
                confidence=pred_ctx.confidence,
                leading_motive=pred_ctx.source_leading_motive,
                features=pred_ctx.training_features,
                metadata={"source": "steps.predict_step"},
            )
        except Exception as exc:
            logger.debug("OutcomeLedger record_prediction failed (fail-soft): %s", exc)

    # ------------------------------------------------------------------
    # execute
    # ------------------------------------------------------------------

    def execute(
        self,
        stress: Any,
        apperception_result: Any,
        leading_motive: str,
        active_goals: list | None,
        system_state: Any,
        horizon_hours: float | None = None,  # T7.6: optional horizon override
    ) -> PredictiveContext:
        """Execute the PREDICT phase.

        Args:
            stress: StressSignal from SCAN.
            apperception_result: PerceiveResult/ApperceptionResult from PERCEIVE.
            leading_motive: id of the current leading motive.
            active_goals: list of current active goals.
            system_state: SystemState snapshot.
            horizon_hours: optional prediction horizon override (T7.6).
        """
        # T7.6: provided horizon or instance default
        effective_horizon = horizon_hours or self.prediction_horizon_hours

        # 0. Online SGD update from the previous tick's actual outcome
        if system_state is not None:
            self._update_forward_model(system_state)

        # Periodically replay from Hindsight/StateStore to refill the buffer
        self._maybe_replay_from_hindsight()

        # Neuromodulator state for fine-grained control
        neuromodulator = getattr(system_state, "neuromodulator", None)
        if neuromodulator is not None and isinstance(neuromodulator, NeuromodulatorState):
            flexibility_index = float(neuromodulator.flexibility_index)
            motivation_index = float(neuromodulator.motivation_index)
            vigilance_index = float(neuromodulator.vigilance_index)
        else:
            flexibility_index = 0.5
            motivation_index = 0.5
            vigilance_index = 0.5

        # Current state vector components
        gradients = getattr(system_state, "valence_gradients", None) or {}
        current_valence = float(gradients.get(leading_motive, 0.0)) if gradients else 0.0
        current_arousal = min(1.0, float(getattr(stress, "level", 0.0)) * 1.2)
        current_clarity = (
            float(getattr(apperception_result, "coherence", 0.7))
            if apperception_result is not None
            else 0.7
        )

        formation_rate = self._formation_rate()

        # 1. Generative FS horizon (RhythmicState) or vigilance-adjusted fallback
        rhythmic_state = getattr(system_state, "rhythmic_state", None)
        if rhythmic_state is not None and hasattr(rhythmic_state, "effective_horizon_hours"):
            adjusted_horizon = float(rhythmic_state.effective_horizon_hours)
        else:
            adjusted_horizon = effective_horizon * (1.0 - 0.3 * vigilance_index)

        # Store features for next tick's training (before prediction)
        self._store_features_for_training(
            current_valence,
            current_arousal,
            current_clarity,
            float(getattr(stress, "level", 0.0)),
            formation_rate,
            adjusted_horizon,
            system_state,
            stress,
            leading_motive,
            active_goals,
        )

        # 0.5 Precision weighting (Active Inference)
        stress_level = float(getattr(stress, "level", 0.0))
        affected = stress_couplings(stress)
        raw_errors = dict.fromkeys(affected, stress_level) if affected else {}
        if not raw_errors:
            raw_errors = {leading_motive: stress_level}
        context = SimpleNamespace(next_action=None, user_intent=None, arc_trajectory=None)
        weighted_errors = self.precision_weighting.weight_errors(raw_errors, context)
        primary_weighted_error = weighted_errors.get(leading_motive, stress_level)
        logger.debug(
            "Precision-weighted primary error: %.3f (raw %.3f)",
            primary_weighted_error,
            stress_level,
        )

        # 1. Extrapolate the state vector
        pred_valence, pred_arousal, pred_clarity = self._extrapolate_state_vector(
            current_valence,
            current_arousal,
            current_clarity,
            stress_level,
            formation_rate,
            effective_horizon,
            system_state,
            stress,
            leading_motive,
            active_goals,
        )

        # 2. Hindsight pattern query
        hindsight_result = self._query_hindsight_patterns(
            stress, leading_motive, active_goals
        )

        # 3. Confidence — single formula (T7.6/M10)
        model = self.forward_model
        confidence = self._compute_confidence(
            hindsight_boost=float(hindsight_result.get("confidence_boost", 0.0) or 0.0),
            formation_rate=formation_rate,
            stress_level=stress_level,
            vigilance_index=vigilance_index,
            forward_model_trained=bool(
                getattr(model, "is_trained_enough", False) if model is not None else False
            ),
        )

        # 4. Predicted needs and risks
        predicted_needs: list[str] = []
        missing_context_keys: list[str] = []
        predicted_risks: list[dict[str, Any]] = []
        coherence_break_risk = 0.0

        if pred_valence < PREDICT_STEP_CONFIG["valence_collapse_threshold"]:
            predicted_needs.append("valence_recovery")
            missing_context_keys.append("coupling_health")
            predicted_risks.append(
                {
                    "type": "valence_collapse",
                    "severity": abs(pred_valence),
                    "horizon_hours": self.prediction_horizon_hours,
                }
            )

        if formation_rate < PREDICT_STEP_CONFIG["atrophy_formation_threshold"]:
            predicted_needs.append("strategic_perturbation")
            missing_context_keys.append("coupling_health")
            predicted_risks.append(
                {
                    "type": "atrophy",
                    "severity": 1.0 - formation_rate * 2,
                    "horizon_hours": effective_horizon * 2,
                }
            )

        if pred_clarity < 0.4:
            coherence_break_risk = 1.0 - pred_clarity
            predicted_risks.append(
                {
                    "type": "coherence_break",
                    "severity": coherence_break_risk,
                    "horizon_hours": effective_horizon,
                }
            )
            missing_context_keys.append("hindsight_patterns")

        if pred_arousal > 0.8:
            predicted_needs.append("arousal_regulation")
            predicted_risks.append(
                {
                    "type": "hyperarousal",
                    "severity": pred_arousal - 0.8,
                    "horizon_hours": effective_horizon / 2,
                }
            )

        # 5. Goal boosts
        goal_boosts = self._compute_goal_boosts(
            active_goals, pred_valence, pred_arousal, leading_motive, motivation_index
        )

        # 5.5 Preventive plans (what-if branching before action)
        preventive_plans = self._generate_preventive_variants(
            stress=stress,
            leading_motive=leading_motive,
            active_goals=active_goals,
            system_state=system_state,
            predicted_valence=pred_valence,
            predicted_arousal=pred_arousal,
            predicted_clarity=pred_clarity,
            flexibility_index=flexibility_index,
        )

        # 6. Build the predictive context
        pred_ctx = PredictiveContext(
            predicted_valence=pred_valence,
            predicted_arousal=pred_arousal,
            predicted_clarity=pred_clarity,
            prediction_horizon_hours=effective_horizon,
            confidence=confidence,
            predicted_needs=predicted_needs,
            missing_context_keys=missing_context_keys,
            predicted_risks=predicted_risks,
            coherence_break_risk=coherence_break_risk,
            goal_boosts=goal_boosts,
            preventive_plans=preventive_plans,
            source_tick_stress=stress_level,
            source_leading_motive=leading_motive,
            neuromodulator_snapshot=(
                {
                    "serotonin": float(getattr(neuromodulator, "serotonin", 0.5)),
                    "dopamine": float(getattr(neuromodulator, "dopamine", 0.5)),
                    "norepinephrine": float(getattr(neuromodulator, "norepinephrine", 0.5)),
                    "flexibility_index": flexibility_index,
                    "motivation_index": motivation_index,
                    "vigilance_index": vigilance_index,
                }
                if neuromodulator is not None
                else None
            ),
        )

        # 7. Proactive future-letters
        if pred_ctx.has_actionable_predictions(self.confidence_threshold):
            letters = self._generate_future_letters(
                pred_ctx, stress, leading_motive, active_goals
            )
            pred_ctx.suggested_future_letters = letters
            for letter in letters:
                try:
                    letter_id = self.future_letters_append(letter)
                    logger.info(
                        "Predictive future-letter written: %s (%s)",
                        letter_id,
                        letter.get("letter_type", "unknown"),
                    )
                except Exception as exc:
                    logger.warning("Failed to write predictive future-letter: %s", exc)

        # 8. Notes preload
        if pred_ctx.missing_context_keys:
            pred_ctx.suggested_notes_preload = self._preload_notes_context(
                pred_ctx, stress, leading_motive
            )

        # 9. Hindsight retain for future learning
        if self.hindsight_retain:
            try:
                self.hindsight_retain(
                    content=(
                        f"Prediction at {pred_ctx.generated_at}: "
                        f"valence={pred_valence:.2f}, arousal={pred_arousal:.2f}, "
                        f"clarity={pred_clarity:.2f}, confidence={confidence:.2f}, "
                        f"risks={len(predicted_risks)}"
                    ),
                    context="predictive_tick",
                    tags=["prediction", "forward_model", leading_motive],
                    occurred_at=pred_ctx.generated_at,
                )
            except Exception as exc:
                logger.debug("Hindsight retain failed for prediction: %s", exc)

        # 10. OutcomeLedger integration (deferred validation)
        self._record_in_outcome_ledger(pred_ctx, system_state)

        logger.info(
            "PREDICT phase complete: valence=%.2f->%.2f, clarity=%.2f->%.2f, "
            "confidence=%.2f, letters=%d, preloads=%d",
            current_valence,
            pred_ctx.predicted_valence,
            current_clarity,
            pred_clarity,
            confidence,
            len(pred_ctx.suggested_future_letters),
            len(pred_ctx.suggested_notes_preload),
        )

        # M07/T7.4: carry the x of this prediction into the acceptor loop —
        # measured@t+H will train (x -> measurement) on the shared model.
        pred_ctx.training_features = self._prev_features

        return pred_ctx


__all__ = ["PredictStep", "PredictiveContext", "PlanContext", "PrecisionWeighting"]