"""DREAM Step — dream cycle recording (Epic 7.2.10).

Port of ``autonomous_v2/steps/dream_step.py``.

Acceptance 7.2.10: records the activation outcome; integrates with the
``identity`` dream cycle.

Port notes (eidos adaptation):
- The source wrote a JSON dream log to disk for bicameral-agent offline
  consolidation. eidos keeps that capability (optional ``logs_dir``) AND
  forwards the log to an injected ``dream_handler`` — the identity service
  seam (``DreamCycle.run_dream_cycle`` / phase4-style callable) that owns
  SOUL postmortem integration.
- Fail-soft (phase4_tick contract): a failing dream handler never fails the
  step; recording errors are logged and reported, never raised.
- ``DreamCycleLog`` is defined locally: the source carried it in
  ``coupling_architecture.types``; eidos has no shared equivalent and the
  shape is step-local contract.
"""

from __future__ import annotations

import json
import logging
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .adapters import stress_couplings, stress_source_name

logger = logging.getLogger(__name__)


@dataclass
class DreamCycleLog:
    """Dream cycle log entry (port of source ``types.DreamCycleLog``)."""

    timestamp: datetime
    stress_signal: dict[str, Any]
    context: dict[str, Any]
    trajectory: dict[str, Any] | None = None
    priority_resolved: str = ""
    couplings_activated: list[str] = field(default_factory=list)
    prediction_errors: dict[str, Any] = field(default_factory=dict)
    prers_profile: dict[str, Any] = field(default_factory=dict)
    voice_attribution: dict[str, Any] = field(default_factory=dict)
    thought_vector: list[float] | None = None


@dataclass
class DreamResult:
    """Result of the DREAM step."""

    recorded: bool
    log_path: Path | None = None
    handler_outcome: dict[str, Any] | None = None
    error: str = ""
    #: PRERS novelty_generation (t_42ee6cb3): 1 - max cosine similarity of
    #: this cycle's thought vector against the recent thought history;
    #: None when no comparable history exists yet.
    novelty: float | None = None


class DreamStep:
    """DREAM: record the activation outcome for consolidation.

    Responsibilities:
    - Build the dream cycle log entry (stress, context, result, thought)
    - Optionally write it to disk for offline consolidation
    - Forward it to the identity dream-cycle handler (fail-soft)
    """

    def __init__(
        self,
        logs_dir: Path | str | None = None,
        dream_handler: Any | None = None,
    ) -> None:
        """
        Args:
            logs_dir: optional directory for JSON dream logs (created on
                demand; ``None`` skips disk recording).
            dream_handler: identity-service seam — ``callable(payload)``
                (sync or async); receives the serialized log dict.
        """
        self.logs_dir = Path(logs_dir) if logs_dir is not None else None
        self.dream_handler = dream_handler
        self.logger = logging.getLogger(__name__)
        # PRERS novelty_generation producer state (t_42ee6cb3): recent
        # thought vectors for the novelty comparison (bounded).
        self._thought_history: deque[list[float]] = deque(maxlen=50)
        self.last_novelty: float | None = None

    def execute(
        self,
        coupling_type: str,
        activation_result: dict,
        stress: Any,
        context: Any,
        thought_vector: Any,
    ) -> DreamResult:
        """Run the DREAM step.

        Args:
            coupling_type: coupling resolved/activated this tick.
            activation_result: ACTIVATE step result dict (``success`` flag
                drives ``couplings_activated``).
            stress: StressSignal from SCAN.
            context: step context (active couplings/goals summary).
            thought_vector: thought object from PERCEIVE (``direction``
                attribute or sequence).
        """
        try:
            activation_success = self._activation_success(activation_result)
            dream_log = DreamCycleLog(
                timestamp=datetime.now(UTC),
                stress_signal={
                    "level": float(getattr(stress, "level", 0.0)),
                    "source": stress_source_name(stress),
                    "couplings_affected": stress_couplings(stress),
                },
                context=self._context_summary(context, stress),
                trajectory=None,
                priority_resolved=coupling_type,
                couplings_activated=[coupling_type] if activation_success else [],
                prediction_errors={},
                prers_profile={},
                voice_attribution={},
            )

            # Thought vector when available (direction attribute or sequence)
            direction = getattr(thought_vector, "direction", thought_vector)
            if direction is not None:
                if hasattr(direction, "tolist"):
                    dream_log.thought_vector = [float(x) for x in direction.tolist()]
                else:
                    try:
                        dream_log.thought_vector = [float(x) for x in direction]
                    except (TypeError, ValueError):
                        dream_log.thought_vector = None

            # PRERS novelty_generation (t_42ee6cb3): novelty of this
            # cycle's thought vector against the recent thought history.
            novelty = self._compute_novelty(dream_log.thought_vector)
            if dream_log.thought_vector:
                self._thought_history.append(list(dream_log.thought_vector))
            self.last_novelty = novelty

            log_path = self._write_log(dream_log) if self.logs_dir is not None else None
            handler_outcome = self._invoke_handler(dream_log)

            recorded = log_path is not None or handler_outcome is not None
            if recorded:
                self.logger.info(
                    "Dream cycle recorded: %s (handler=%s)",
                    log_path or "handler-only",
                    handler_outcome is not None,
                )
            return DreamResult(
                recorded=recorded,
                log_path=log_path,
                handler_outcome=handler_outcome,
                novelty=novelty,
            )

        except Exception as exc:
            self.logger.warning("Dream recording failed: %s", exc)
            return DreamResult(recorded=False, log_path=None, error=str(exc))

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _compute_novelty(self, vector: list[float] | None) -> float | None:
        """1 - max cosine similarity of *vector* against recent thought vectors.

        None when the vector is missing/zero or no comparable history exists
        — novelty against nothing is not measured (PRER7_03 fail-closed).
        """
        if not vector:
            return None
        if not self._thought_history:
            return None  # novelty against nothing is not measured
        norm = math.sqrt(sum(x * x for x in vector))
        if norm <= 0.0:
            return None
        best_similarity = 0.0
        for past in self._thought_history:
            if not past:
                continue
            past_norm = math.sqrt(sum(x * x for x in past))
            if past_norm <= 0.0:
                continue
            similarity = sum(a * b for a, b in zip(vector, past)) / (norm * past_norm)
            if similarity > best_similarity:
                best_similarity = similarity
        return max(0.0, min(1.0, 1.0 - best_similarity))

    # ---------------------------------------------------------- PRERS metrics
    # Card t_42ee6cb3 (P1): pattern_coherence for PRER8_01

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the dream step thought history.

        ``pattern_coherence`` (PRER8_01): mean cosine similarity between
        consecutive thought vectors in the recent history. High coherence =
        stable/repeating patterns; low = exploratory/noisy. None when fewer
        than two thought vectors exist in history. Stem is ``pattern_coherence``.
        """
        history = list(self._thought_history)
        if len(history) < 2:
            return {"pattern_coherence": None}

        similarities: list[float] = []
        for i in range(len(history) - 1):
            a = history[i]
            b = history[i + 1]
            if not a or not b:
                continue
            norm_a = math.sqrt(sum(x * x for x in a))
            norm_b = math.sqrt(sum(x * x for x in b))
            if norm_a <= 0.0 or norm_b <= 0.0:
                continue
            sim = sum(x * y for x, y in zip(a, b)) / (norm_a * norm_b)
            similarities.append(sim)

        if not similarities:
            return {"pattern_coherence": None}

        coherence = sum(similarities) / len(similarities)
        return {"pattern_coherence": {"pattern_coherence": max(0.0, min(1.0, coherence))}}

    @staticmethod
    def _activation_success(activation_result: Any) -> bool:
        if isinstance(activation_result, dict):
            return bool(activation_result.get("success"))
        return bool(getattr(activation_result, "success", False))

    @staticmethod
    def _context_summary(context: Any, stress: Any) -> dict[str, Any]:
        """Summarize the step context; tolerate arbitrary context shapes."""
        if isinstance(context, dict):
            return {
                "active_couplings": list(context.get("active_couplings", []) or []),
                "active_goals": int(context.get("active_goals", 0) or 0),
                "stress_level": float(getattr(stress, "level", 0.0)),
            }
        return {
            "active_couplings": [],
            "active_goals": 0,
            "stress_level": float(getattr(stress, "level", 0.0)),
        }

    def _write_log(self, dream_log: DreamCycleLog) -> Path | None:
        logs_dir = self.logs_dir
        if logs_dir is None:
            return None
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_file = logs_dir / f"dream_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S_%f')}.json"
            log_file.write_text(
                json.dumps(self._serialize_log(dream_log), default=str, indent=2)
            )
            return log_file
        except Exception as exc:
            self.logger.warning("Dream log write failed: %s", exc)
            return None

    def _invoke_handler(self, dream_log: DreamCycleLog) -> dict[str, Any] | None:
        """Forward the log to the identity dream handler (fail-soft)."""
        if self.dream_handler is None:
            return None
        payload = self._serialize_log(dream_log)
        try:
            outcome = self.dream_handler(payload)
            if hasattr(outcome, "__await__"):
                # Async handler: run to completion if a loop is available;
                # the step itself stays sync (source contract). Pipelines
                # that wire async handlers should await DreamStep.async_execute.
                raise RuntimeError(
                    "dream_handler is async — use async_execute() in async pipelines"
                )
            if isinstance(outcome, dict):
                return outcome
            return {"result": str(outcome)} if outcome is not None else {"result": "ok"}
        except RuntimeError:
            raise
        except Exception as exc:
            self.logger.warning("Dream handler failed (fail-soft): %s", exc)
            return None

    async def async_execute(
        self,
        coupling_type: str,
        activation_result: dict,
        stress: Any,
        context: Any,
        thought_vector: Any,
    ) -> DreamResult:
        """Async variant supporting coroutine dream handlers (identity DreamCycle)."""
        if not callable(self.dream_handler):
            return self.execute(coupling_type, activation_result, stress, context, thought_vector)

        try:
            dream_log = DreamCycleLog(
                timestamp=datetime.now(UTC),
                stress_signal={
                    "level": float(getattr(stress, "level", 0.0)),
                    "source": stress_source_name(stress),
                    "couplings_affected": stress_couplings(stress),
                },
                context=self._context_summary(context, stress),
                priority_resolved=coupling_type,
                couplings_activated=(
                    [coupling_type]
                    if (isinstance(activation_result, dict) and activation_result.get("success"))
                    else []
                ),
            )
            log_path = self._write_log(dream_log) if self.logs_dir is not None else None
            outcome = await self.dream_handler(self._serialize_log(dream_log))
            return DreamResult(
                recorded=True,
                log_path=log_path,
                handler_outcome=outcome if isinstance(outcome, dict) else {"result": str(outcome)},
            )
        except Exception as exc:
            self.logger.warning("Dream recording failed (async): %s", exc)
            return DreamResult(recorded=False, log_path=None, error=str(exc))

    @staticmethod
    def _serialize_log(log: DreamCycleLog) -> dict[str, Any]:
        """Convert a DreamCycleLog to a JSON-serializable dict."""
        return {
            "timestamp": log.timestamp.isoformat() if log.timestamp else None,
            "stress_signal": log.stress_signal,
            "context": log.context,
            "trajectory": log.trajectory,
            "priority_resolved": log.priority_resolved,
            "couplings_activated": log.couplings_activated,
            "prediction_errors": log.prediction_errors,
            "prers_profile": log.prers_profile,
            "voice_attribution": log.voice_attribution,
            "thought_vector": log.thought_vector,
        }


__all__ = ["DreamStep", "DreamResult", "DreamCycleLog"]