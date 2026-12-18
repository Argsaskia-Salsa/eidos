"""LEARN Step — episode finalization and meaning integration (Epic 7.2.9).

Port of ``autonomous_v2/steps/learn_step.py``.

Acceptance 7.2.9: Acceptor Comparator, MasteryDetector, SOUL update.

Port notes (eidos adaptation):
- **Acceptor Comparator** (Anokhin): predicted vs actual valence/arousal/
  clarity per finalized goal, learning-rate scaled by the DA-derived
  ``motivation_index`` (eidos ``eidos_shared.types.NeuromodulatorState``).
  Measured values come from ``SystemState.actual_*`` when present, else from
  the generative FS ``OutcomeRecord`` measured values (T7.4), else zero.
- **MasteryDetector**: :mod:`.mastery_detector` attribution + application to
  ``system_state.self_efficacy`` (Optional-guarded); mastery events are
  retained to Hindsight via the injected seam. Epic 7.9 (MasteryAdapter) may
  rewire application onto ``SelfEfficacyTracker``.
- **SOUL update**: the source reached SOUL through
  ``stress_detector.update_soul`` (→ ``soul.update_signature``). eidos keeps
  SOUL ownership in the identity service, so this step exposes TWO seams:
  an injected ``update_soul_fn(payload)`` (preferred; the pipeline wires it
  to ``SOULManager.update_signature``/evolution recording) and an injected
  ``soul_manager`` fallback that calls ``update_signature`` directly when it
  exposes that method. Both are fail-soft.
- ``OutcomeLedger`` is duck-typed optional injection (the ledger module is
  owned by a sibling epic); measurements are recorded fail-soft.
- The supervised forward-model update uses the injected ``forward_model``
  (source used the ``ForwardModelRegistry`` singleton; eidos owns the model
  in the predict-learn service and the pipeline injects the handle).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from eidos_shared.types import NeuromodulatorState

from .mastery_detector import MasteryDetector

logger = logging.getLogger(__name__)


@dataclass
class LearnResult:
    """Result of the LEARN step."""

    completed_goals: list[str] = field(default_factory=list)
    extracted_meanings: list[Any] = field(default_factory=list)
    prediction_errors: dict[str, Any] = field(default_factory=dict)
    soul_updated: bool = False
    """True when a SOUL seam (update_soul_fn / soul_manager) was invoked."""


@dataclass
class AcceptorComparison:
    """Comparison of predicted vs actual (Anokhin's acceptor of results)."""

    goal_id: str
    predicted_valence: float
    actual_valence: float
    predicted_arousal: float
    actual_arousal: float
    predicted_clarity: float
    actual_clarity: float
    valence_error: float
    arousal_error: float
    clarity_error: float
    timestamp: str

    def to_dict(self) -> dict:
        return {
            "goal_id": self.goal_id,
            "predicted_valence": self.predicted_valence,
            "actual_valence": self.actual_valence,
            "predicted_arousal": self.predicted_arousal,
            "actual_arousal": self.actual_arousal,
            "predicted_clarity": self.predicted_clarity,
            "actual_clarity": self.actual_clarity,
            "valence_error": self.valence_error,
            "arousal_error": self.arousal_error,
            "clarity_error": self.clarity_error,
            "timestamp": self.timestamp,
        }


class LearnStep:
    """LEARN: finalize completed/abandoned/modified episodes, extract meanings.

    Responsibilities:
    - Process goal-monitor decisions
    - Finalize episodes and extract meanings via the MeaningEngine
    - Compare predicted vs actual (Acceptor Comparator)
    - Detect mastery experiences (Bandura) and update self-efficacy
    - Record outcome measurements in the OutcomeLedger (deferred validation)
    - Push a learning summary to SOUL (identity service seam)
    """

    def __init__(
        self,
        meaning_engine: Any | None = None,
        goal_episodes: dict | None = None,
        active_goals: list | None = None,
        integrate_meaning_fn: Any | None = None,
        hindsight_retain_fn: Any | None = None,
        mastery_detector: MasteryDetector | None = None,
        outcome_ledger: Any | None = None,
        forward_model: Any | None = None,
        update_soul_fn: Any | None = None,
        soul_manager: Any | None = None,
    ) -> None:
        """
        Args:
            meaning_engine: ``MeaningGenerationEngine`` (eidos meaning.py).
            goal_episodes: goal_id → episode dict registry (GoalStep tracks).
            active_goals: current goals (attribution reference).
            integrate_meaning_fn: ``(meaning_engine, meaning) -> Any`` hook
                (source contract; e.g. motive-hierarchy integration).
            hindsight_retain_fn: Hindsight retain seam (payload prep only).
            mastery_detector: MasteryDetector (default: fresh instance).
            outcome_ledger: duck-typed ``record_measurement`` ledger.
            forward_model: duck-typed model for the supervised acceptor update.
            update_soul_fn: ``payload -> Any`` SOUL update seam (identity).
            soul_manager: fallback SOUL seam with ``update_signature``.
        """
        self.meaning_engine = meaning_engine
        self.goal_episodes = goal_episodes if goal_episodes is not None else {}
        self.active_goals_ref = active_goals if active_goals is not None else []
        self.integrate_meaning_fn = integrate_meaning_fn
        self.hindsight_retain_fn = hindsight_retain_fn
        self.mastery_detector = mastery_detector or MasteryDetector()
        self.outcome_ledger = outcome_ledger
        self.forward_model = forward_model
        self.update_soul_fn = update_soul_fn
        self.soul_manager = soul_manager

    def execute(
        self,
        evaluations: list,
        decisions: dict,
        goal_episodes: dict | None = None,
        predictive_context: Any = None,
        system_state: Any = None,
    ) -> LearnResult:
        """Run the LEARN step.

        Args:
            evaluations: GoalEvaluation list from the GOAL step (informational).
            decisions: {"continue": [...], "modify": [...], "abandon": [...]}
                buckets of GoalEvaluation objects (or goal-id strings).
            goal_episodes: episode registry override for this call (the
                source carried a dead parameter; here it actually wins).
            predictive_context: PredictiveContext from PREDICT.
            system_state: SystemState snapshot (actual measurements,
                neuromodulator, self-efficacy).
        """
        episodes = goal_episodes if goal_episodes is not None else self.goal_episodes
        completed_goals: list[str] = []
        extracted_meanings: list[Any] = []
        prediction_errors: dict[str, Any] = {}

        # Acceptor Comparison: predicted vs actual (Anokhin)
        if predictive_context is not None and system_state is not None:
            prediction_errors = self._compare_predicted_vs_actual(
                predictive_context, decisions, system_state
            )

        # Mastery detection: update self-efficacy from goal outcomes
        if system_state is not None and getattr(system_state, "self_efficacy", None) is not None:
            mastery_events = self.mastery_detector.detect_from_acceptor_comparison(
                system_state, prediction_errors, self.active_goals_ref
            )
            self.mastery_detector.apply_mastery_events(system_state, mastery_events)
            self._retain_mastery_events(mastery_events)

        # Finalize decided episodes (source categorization order)
        for evaluation in decisions.get("continue", []):
            status_value = self._status_value(evaluation)
            if status_value == "completed":
                goal_id = self._goal_id(evaluation)
                meaning = self._finalize_episode(goal_id, "completed", episodes)
                if meaning is not None:
                    extracted_meanings.append(meaning)
                self._record_outcome_measurement(goal_id, "completed", system_state)
                completed_goals.append(goal_id)

        for evaluation in decisions.get("abandon", []):
            goal_id = self._goal_id(evaluation)
            meaning = self._finalize_episode(goal_id, "abandoned", episodes)
            if meaning is not None:
                extracted_meanings.append(meaning)
            self._record_outcome_measurement(goal_id, "abandoned", system_state)
            completed_goals.append(goal_id)

        for evaluation in decisions.get("modify", []):
            goal_id = self._goal_id(evaluation)
            meaning = self._finalize_episode(goal_id, "modified", episodes)
            if meaning is not None:
                extracted_meanings.append(meaning)
            self._record_outcome_measurement(goal_id, "modified", system_state)
            completed_goals.append(goal_id)

        # SOUL update seam (identity service owns SOUL; fail-soft)
        soul_updated = self._update_soul(
            completed_goals, extracted_meanings, prediction_errors, system_state
        )

        return LearnResult(
            completed_goals=completed_goals,
            extracted_meanings=extracted_meanings,
            prediction_errors=prediction_errors,
            soul_updated=soul_updated,
        )

    # ------------------------------------------------------------------
    # Acceptor Comparator
    # ------------------------------------------------------------------

    def _compare_predicted_vs_actual(
        self, predictive_context: Any, decisions: dict, system_state: Any
    ) -> dict[str, Any]:
        """Anokhin's Acceptor Comparator: predicted state vs actual outcome.

        Learning rate is scaled by the DA-derived ``motivation_index``
        (high phasic DA = prediction errors weighed more for learning).
        Returns per-goal error dicts for downstream learning.
        """
        errors: dict[str, Any] = {}

        # Actual measurements (real values when present)
        has_actuals = getattr(system_state, "actual_valence", None) is not None
        actual_valence = getattr(system_state, "actual_valence", None) if has_actuals else None
        actual_arousal = getattr(system_state, "actual_arousal", 0.0)
        actual_clarity = getattr(system_state, "actual_clarity", 0.0)

        # Motivation index → learning-rate scale (0.5 + motivation, 0.5-1.5)
        motivation_index = 0.5
        neuromodulator = getattr(system_state, "neuromodulator", None)
        if neuromodulator is not None and isinstance(neuromodulator, NeuromodulatorState):
            motivation_index = float(neuromodulator.motivation_index)
        learning_rate_scale = 0.5 + motivation_index

        # Gather evaluations (string goal_ids or evaluation objects)
        all_evaluations: list[Any] = []
        for category in ("continue", "modify", "abandon"):
            for item in decisions.get(category, []):
                if isinstance(item, str):
                    all_evaluations.append(SimpleEval(item))
                else:
                    all_evaluations.append(item)

        pred_valence = float(getattr(predictive_context, "predicted_valence", 0.0))
        pred_arousal = float(getattr(predictive_context, "predicted_arousal", 0.0))
        pred_clarity = float(getattr(predictive_context, "predicted_clarity", 0.0))

        for evaluation in all_evaluations:
            goal_id = self._goal_id(evaluation)
            goal = next(
                (g for g in self.active_goals_ref if getattr(g, "id", None) == goal_id), None
            )
            if goal is None:
                continue

            # Measured values: system actuals → FS OutcomeRecord → zero (T7.4)
            if actual_valence is not None:
                measured_valence = float(system_state.actual_valence)
                measured_arousal = float(actual_arousal)
                measured_clarity = float(actual_clarity)
            else:
                outcome = self._find_outcome_record(predictive_context, goal_id)
                if outcome is not None:
                    measured_valence = float(getattr(outcome, "measured_valence", 0.0))
                    measured_arousal = float(getattr(outcome, "measured_arousal", 0.0))
                    measured_clarity = float(getattr(outcome, "measured_clarity", 0.0))
                else:
                    measured_valence = measured_arousal = measured_clarity = 0.0

            valence_error = abs(pred_valence - measured_valence)
            arousal_error = abs(pred_arousal - measured_arousal)
            clarity_error = abs(pred_clarity - measured_clarity)

            scaled_valence_error = valence_error * learning_rate_scale
            scaled_arousal_error = arousal_error * learning_rate_scale
            scaled_clarity_error = clarity_error * learning_rate_scale

            errors[goal_id] = {
                "valence_error": valence_error,
                "arousal_error": arousal_error,
                "clarity_error": clarity_error,
                "total_error": (valence_error + arousal_error + clarity_error) / 3.0,
                "scaled_valence_error": scaled_valence_error,
                "scaled_arousal_error": scaled_arousal_error,
                "scaled_clarity_error": scaled_clarity_error,
                "scaled_total_error": (
                    scaled_valence_error + scaled_arousal_error + scaled_clarity_error
                )
                / 3.0,
                "motivation_index": motivation_index,
                "learning_rate_scale": learning_rate_scale,
            }

            # T7.4/M07: supervised forward-model update — the acceptor
            # comparison drives (features → measured@t+H) with motivation-scaled
            # lr, so 'error → update' exists as code, not just as a report.
            training_features = getattr(predictive_context, "training_features", None)
            if training_features is not None and self.forward_model is not None:
                try:
                    target = np.array(
                        [measured_valence, measured_arousal, measured_clarity],
                        dtype=np.float32,
                    )
                    if hasattr(self.forward_model, "update_from_transition"):
                        fm_loss = float(
                            self.forward_model.update_from_transition(
                                state=np.asarray(training_features, dtype=np.float32),
                                action=np.zeros(1, dtype=np.float32),
                                next_state=target,
                                lr_scale=learning_rate_scale,
                            )
                        )
                    else:
                        fm_loss = float(
                            self.forward_model.update(
                                np.asarray(training_features, dtype=np.float32),
                                target,
                                lr=0.01 * learning_rate_scale,
                            )
                        )
                    errors[goal_id]["forward_model_loss"] = fm_loss
                except Exception as exc:
                    logger.debug("Forward model supervised update failed: %s", exc)

            # Store the comparison in Hindsight for future learning
            comparison = AcceptorComparison(
                goal_id=goal_id,
                predicted_valence=pred_valence,
                actual_valence=measured_valence,
                predicted_arousal=pred_arousal,
                actual_arousal=measured_arousal,
                predicted_clarity=pred_clarity,
                actual_clarity=measured_clarity,
                valence_error=valence_error,
                arousal_error=arousal_error,
                clarity_error=clarity_error,
                timestamp=datetime.now(UTC).isoformat(),
            )
            self._retain(
                content=(
                    f"Acceptor Comparison for {goal_id}: predicted "
                    f"valence={pred_valence:.2f} actual={measured_valence:.2f} "
                    f"(error={valence_error:.2f}), arousal={pred_arousal:.2f}->"
                    f"{measured_arousal:.2f} (error={arousal_error:.2f}), clarity="
                    f"{pred_clarity:.2f}->{measured_clarity:.2f} "
                    f"(error={clarity_error:.2f})"
                ),
                context="acceptor_comparison",
                tags=["acceptor_comparison", "prediction_error", goal_id],
                occurred_at=comparison.timestamp,
            )

        return errors

    @staticmethod
    def _find_outcome_record(predictive_context: Any, goal_id: str) -> Any:
        """Locate the FS OutcomeRecord matching a goal (T7.4 measured values)."""
        fs = getattr(predictive_context, "fs", None)
        if fs is None:
            return None
        records = getattr(fs, "outcome_records", None) or []
        return next(
            (o for o in records if getattr(o, "fs_id", None) == goal_id), None
        )

    # ------------------------------------------------------------------
    # Episode finalization + meaning extraction
    # ------------------------------------------------------------------

    def _finalize_episode(self, goal_id: str, outcome: str, episodes: dict) -> Any:
        """Finalize a goal episode and extract meaning. Returns the Meaning|None."""
        if goal_id not in episodes:
            return None

        episode = episodes[goal_id]
        episode["outcome"] = outcome

        meaning = self._process_episode(episode, goal_id, outcome)
        if meaning is not None and self.integrate_meaning_fn is not None:
            try:
                self.integrate_meaning_fn(self.meaning_engine, meaning)
            except Exception as exc:
                logger.warning("Meaning integration failed (fail-soft): %s", exc)

        # Clean up (source contract)
        del episodes[goal_id]
        return meaning

    def _process_episode(self, episode: dict, goal_id: str, outcome: str) -> Any:
        """Adapt the episode registry entry to the eidos ``Episode`` contract."""
        if self.meaning_engine is None:
            return None
        process = getattr(self.meaning_engine, "process_episode", None)
        if not callable(process):
            return None

        goal = episode.get("goal")
        now = datetime.now(UTC)
        try:
            from autonomy_core.meaning import Episode as MeaningEpisode

            start_time = episode.get("start_time") or now
            if isinstance(start_time, str):
                start_time = now
            episode_obj = MeaningEpisode(
                goal_id=goal_id,
                goal_source=str(getattr(goal, "source", "unknown") if goal else "unknown"),
                motive=str(getattr(goal, "motive", "") if goal else ""),
                start_time=start_time,
                end_time=now,
                coupling_states=list(episode.get("coupling_states") or []),
                outcome=outcome,
                final_progress=1.0 if outcome == "completed" else 0.0,
                success_criteria_met=outcome == "completed",
            )
            return process(episode_obj)
        except Exception as exc:
            logger.debug("Episode meaning extraction skipped for %s: %s", goal_id, exc)
            return None

    # ------------------------------------------------------------------
    # OutcomeLedger + Hindsight + SOUL seams
    # ------------------------------------------------------------------

    def _record_outcome_measurement(
        self, goal_id: str, outcome: str, system_state: Any
    ) -> None:
        """Record the actual outcome measurement in the OutcomeLedger.

        Deferred validation: the ledger compares against the prediction
        recorded by PREDICT (goal_id used as prediction_id, source contract).
        """
        if self.outcome_ledger is None:
            return
        record = getattr(self.outcome_ledger, "record_measurement", None)
        if not callable(record):
            return

        if system_state is not None and getattr(system_state, "actual_valence", None) is not None:
            measured_valence = float(system_state.actual_valence)
            measured_arousal = float(system_state.actual_arousal)
            measured_clarity = float(system_state.actual_clarity)
        else:
            measured_valence = measured_arousal = measured_clarity = 0.0

        try:
            record(
                prediction_id=goal_id,
                measured_valence=measured_valence,
                measured_arousal=measured_arousal,
                measured_clarity=measured_clarity,
                measurement_source="heuristic",
                metadata={"outcome": outcome, "goal_id": goal_id},
            )
        except Exception as exc:
            logger.debug("Failed to record outcome measurement for %s: %s", goal_id, exc)

    def _retain_mastery_events(self, mastery_events: list) -> None:
        """Store mastery events in Hindsight for tracking (fail-soft)."""
        if self.hindsight_retain_fn is None:
            return
        for event in mastery_events:
            self._retain(
                content=(
                    f"Mastery event: axis={event.axis}, signal={event.signal:.3f}, "
                    f"source={event.source}, goal_id={event.goal_id}"
                ),
                context="mastery_experience",
                tags=["mastery", "self_efficacy", event.axis, event.source],
                occurred_at=event.timestamp,
            )

    def _retain(self, content: str, context: str, tags: list, occurred_at: str) -> None:
        if self.hindsight_retain_fn is None:
            return
        try:
            self.hindsight_retain_fn(
                content=content, context=context, tags=tags, occurred_at=occurred_at
            )
        except Exception:
            pass  # Non-blocking (source contract)

    def _update_soul(
        self,
        completed_goals: list[str],
        extracted_meanings: list,
        prediction_errors: dict,
        system_state: Any,
    ) -> bool:
        """SOUL update seam (acceptance 7.2.9). Identity service owns SOUL.

        Preferred: injected ``update_soul_fn(payload)``. Fallback: injected
        ``soul_manager.update_signature(...)`` (source ``update_soul`` parity:
        coupling_type + result + prers_profile). Fail-soft either way.
        """
        payload = {
            "completed_goals": list(completed_goals),
            "meanings": list(extracted_meanings),
            "prediction_errors": {
                goal_id: {
                    "total_error": data.get("total_error"),
                    "learning_rate_scale": data.get("learning_rate_scale"),
                }
                for goal_id, data in prediction_errors.items()
            },
            "timestamp": datetime.now(UTC).isoformat(),
        }

        invoked = False
        if callable(self.update_soul_fn):
            try:
                self.update_soul_fn(payload)
                invoked = True
            except Exception as exc:
                logger.warning("update_soul_fn failed (fail-soft): %s", exc)

        if not invoked and self.soul_manager is not None:
            update_signature = getattr(self.soul_manager, "update_signature", None)
            if callable(update_signature):
                try:
                    prers_profile = None
                    if system_state is not None:
                        metadata = getattr(system_state, "metadata", None)
                        if isinstance(metadata, dict):
                            prers_profile = metadata.get("prers_profile")
                    update_signature(
                        coupling_type="adaptive_A_A",
                        result={"learn_step": payload},
                        prers_profile=prers_profile,
                    )
                    invoked = True
                except Exception as exc:
                    logger.warning("soul_manager.update_signature failed (fail-soft): %s", exc)

        return invoked

    # ------------------------------------------------------------------
    # Evaluation helpers (source compatibility: strings or evaluation objects)
    # ------------------------------------------------------------------

    @staticmethod
    def _goal_id(evaluation: Any) -> str:
        if isinstance(evaluation, str):
            return evaluation
        return str(getattr(evaluation, "goal_id", evaluation))

    @staticmethod
    def _status_value(evaluation: Any) -> str:
        status = getattr(evaluation, "status", None)
        if status is None:
            return ""
        value = getattr(status, "value", status)
        return str(value).lower()


class SimpleEval:
    """Minimal evaluation stand-in for string goal ids (source MockEval parity)."""

    def __init__(self, goal_id: str) -> None:
        self.goal_id = goal_id
        self.status = _CompletedStatus()
        self.progress = 1.0


class _CompletedStatus:
    value = "completed"


__all__ = ["LearnStep", "LearnResult", "AcceptorComparison"]