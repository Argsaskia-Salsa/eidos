"""Outcome Ledger — deferred comparison: predicted(t) vs measured(t+H).

Anokhin's *acceptor of results*: a prediction is recorded with a horizon H,
the system acts, and at t+H the predicted setpoint is compared against the
measured outcome. Comparing before the horizon is forbidden (M08/T7.5).

Ported from ``coupling-architecture/src/coupling_architecture/outcome_ledger.py``
(Epic 7.6) with deliberate deltas:

1. ``now_fn`` injection (default ``time.time``) — every clock read inside the
   ledger goes through ``self._now()``, so horizon enforcement is fully
   testable with a fake clock (7.6.2 / M08/T7.5).
2. Deferred measurements are actually *stored* (the reference only logged
   them) and are auto-compared when the horizon arrives (7.6.2 AC).
3. Expiry policy: a pending prediction left unvalidated for longer than
   ``expiry_multiplier * horizon`` (default 2x) after its prediction timestamp
   is dropped with a warning, together with any deferred measurement
   (7.6.3 — no memory leak under long horizons).
4. Max pending set size defaults to **10,000** (configurable) with
   oldest-first eviction, plus an optional per-FS sub-cap
   (``max_pending_per_fs``) so one busy FS cannot starve others (7.6.3,
   Honoka's anti-starvation knob).
5. File persistence under ``~/.local/share/autonomy-core/outcome_ledger/``:
   one JSON state file per FS (pending predictions + deferred measurements,
   including base64-encoded binary feature blobs) plus an append-only
   ``comparisons.jsonl``. Atomic writes (tmp + ``os.replace``), fail-soft
   corruption handling — an unreadable file is skipped with a warning, never
   aborts startup or a tick (7.6.4).
6. Hindsight logging via a configurable adapter
   (``OutcomeLedgerConfig.hindsight_adapter_path``, ``"pkg.mod:Attr"`` or
   ``"pkg.mod.Attr"``); the adapter must expose ``retain(content, context,
   tags, occurred_at)``. Missing/broken adapter degrades gracefully
   (7.6.5). Tags: ``prediction``, ``comparison``, ``acceptor_of_results``.
7. ``OutcomeComparison.to_outcome_record()`` bridges to
   :class:`autonomy_core.generative_types.OutcomeRecord` — the acceptor-side
   record consumed by ``GenerativeFS.complete_cycle()``. The record carries
   predicted *and* measured values with first-class error properties, making
   the comparator explicit (Honoka's design note; the 7.1.4 port already
   defines that shape).

Clock semantics (M08/T7.5 edge cases):
  - Forward clock jump (NTP correction / system sleep): overdue predictions
    become due on the next ``process_due_validations()`` call and are
    processed exactly once — comparisons remove the prediction from pending,
    so no skips and no duplicates.
  - Backward clock jump: predictions are simply not yet due; nothing
    validates early.
  - A measurement arriving *exactly at* the horizon (``now == due``)
    validates — the due check is ``now >= validation_timestamp``.
  - Horizon < 0.5h is rejected at record time (``ValueError``); horizon == 0
    is therefore forbidden, not "immediate validation".

Flow:
  1. PredictStep records a prediction with horizon H → due at now + H.
  2. Measurements arriving before the horizon are deferred (stored, latest
     wins) — never compared early (M08).
  3. ``process_due_validations()`` (called each tick) compares predictions
     whose horizon has passed, using stored deferred measurements or an
     optional ``measurement_provider`` callback.
  4. Unvalidated predictions expire at 2x horizon with a warning.
  5. Comparisons feed error stats, horizon accuracy, learning, and the
     Hindsight outbox.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

__all__ = [
    "MeasuredOutcome",
    "OutcomeComparison",
    "OutcomeLedger",
    "OutcomeLedgerConfig",
    "PredictedOutcome",
    "get_outcome_ledger",
    "reset_outcome_ledger",
]

#: Minimum allowed prediction horizon in hours (M08/T7.5).
MIN_HORIZON_HOURS = 0.5

#: Valid measurement sources (OutcomeRecord.source is a narrower Literal).
_VALID_SOURCES = ("external", "user_label", "probe")


# =============================================================================
# 7.6.1 — DATACLASSES FOR DEFERRED COMPARISON
# =============================================================================


@dataclass
class PredictedOutcome:
    """A prediction made at time ``t`` for horizon ``H``."""

    prediction_id: str
    fs_id: str
    goal_id: str
    predicted_valence: float
    predicted_arousal: float
    predicted_clarity: float
    horizon_hours: float
    prediction_timestamp: float
    validation_timestamp: float  # t + H
    confidence: float
    leading_motive: str
    features_blob: bytes | None = None  # Serialized features for debugging
    metadata: dict = field(default_factory=dict)

    # -- horizon queries (explicit ``now`` for fake-clock testability) -------

    def is_due(self, now: float) -> bool:
        """True when the validation horizon has passed (``now >= due``)."""
        return now >= self.validation_timestamp

    def hours_until_validation(self, now: float) -> float:
        """Hours remaining until validation is due (0.0 if already due)."""
        return max(0.0, (self.validation_timestamp - now) / 3600.0)

    def expires_at(self, expiry_multiplier: float = 2.0) -> float:
        """Timestamp after which an unvalidated prediction is dropped (7.6.3)."""
        return self.prediction_timestamp + expiry_multiplier * self.horizon_hours * 3600.0

    # -- serialization --------------------------------------------------------

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "prediction_id": self.prediction_id,
            "fs_id": self.fs_id,
            "goal_id": self.goal_id,
            "predicted_valence": self.predicted_valence,
            "predicted_arousal": self.predicted_arousal,
            "predicted_clarity": self.predicted_clarity,
            "horizon_hours": self.horizon_hours,
            "prediction_timestamp": self.prediction_timestamp,
            "validation_timestamp": self.validation_timestamp,
            "confidence": self.confidence,
            "leading_motive": self.leading_motive,
            "metadata": self.metadata,
        }
        if self.features_blob is not None:
            d["features_blob_b64"] = base64.b64encode(self.features_blob).decode("ascii")
        return d

    @classmethod
    def from_dict(cls, d: dict) -> PredictedOutcome:
        blob_b64 = d.get("features_blob_b64")
        return cls(
            prediction_id=d["prediction_id"],
            fs_id=d["fs_id"],
            goal_id=d["goal_id"],
            predicted_valence=float(d["predicted_valence"]),
            predicted_arousal=float(d["predicted_arousal"]),
            predicted_clarity=float(d["predicted_clarity"]),
            horizon_hours=float(d["horizon_hours"]),
            prediction_timestamp=float(d["prediction_timestamp"]),
            validation_timestamp=float(d["validation_timestamp"]),
            confidence=float(d.get("confidence", 0.5)),
            leading_motive=str(d.get("leading_motive", "")),
            features_blob=base64.b64decode(blob_b64) if blob_b64 else None,
            metadata=dict(d.get("metadata") or {}),
        )


@dataclass
class MeasuredOutcome:
    """A measurement recorded for comparison against a pending prediction."""

    measurement_id: str
    prediction_id: str
    measured_valence: float
    measured_arousal: float
    measured_clarity: float
    measurement_timestamp: float
    measurement_source: str  # "external", "user_label", "probe", "heuristic"
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "measurement_id": self.measurement_id,
            "prediction_id": self.prediction_id,
            "measured_valence": self.measured_valence,
            "measured_arousal": self.measured_arousal,
            "measured_clarity": self.measured_clarity,
            "measurement_timestamp": self.measurement_timestamp,
            "measurement_source": self.measurement_source,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: dict) -> MeasuredOutcome:
        return cls(
            measurement_id=d["measurement_id"],
            prediction_id=d["prediction_id"],
            measured_valence=float(d["measured_valence"]),
            measured_arousal=float(d["measured_arousal"]),
            measured_clarity=float(d["measured_clarity"]),
            measurement_timestamp=float(d["measurement_timestamp"]),
            measurement_source=str(d.get("measurement_source", "external")),
            metadata=dict(d.get("metadata") or {}),
        )


@dataclass
class OutcomeComparison:
    """Result of comparing a predicted vs measured outcome.

    Honoka's bridge: ``to_outcome_record()`` emits the acceptor-side
    :class:`autonomy_core.generative_types.OutcomeRecord`, which carries
    predicted and measured values with first-class error properties.
    """

    comparison_id: str
    prediction_id: str
    valence_error: float
    arousal_error: float
    clarity_error: float
    total_error: float
    prediction: PredictedOutcome
    measurement: MeasuredOutcome
    compared_at: float

    def to_dict(self) -> dict:
        return {
            "comparison_id": self.comparison_id,
            "prediction_id": self.prediction_id,
            "valence_error": self.valence_error,
            "arousal_error": self.arousal_error,
            "clarity_error": self.clarity_error,
            "total_error": self.total_error,
            "compared_at": self.compared_at,
            "prediction": self.prediction.to_dict(),
            "measurement": self.measurement.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> OutcomeComparison:
        return cls(
            comparison_id=d["comparison_id"],
            prediction_id=d["prediction_id"],
            valence_error=float(d["valence_error"]),
            arousal_error=float(d["arousal_error"]),
            clarity_error=float(d["clarity_error"]),
            total_error=float(d["total_error"]),
            prediction=PredictedOutcome.from_dict(d["prediction"]),
            measurement=MeasuredOutcome.from_dict(d["measurement"]),
            compared_at=float(d["compared_at"]),
        )

    def to_outcome_record(
        self,
        *,
        cycle_number: int = 0,
        coherence: float = 1.0,
        timestamp: datetime | None = None,
    ):
        """Bridge to :class:`autonomy_core.generative_types.OutcomeRecord`.

        The OutcomeRecord is the acceptor-of-results record consumed by
        ``GenerativeFS.complete_cycle()``: predicted setpoint + measured
        actuals + comparison error as first-class properties. Unknown
        measurement sources (e.g. ``"heuristic"``) map to ``"probe"`` to
        satisfy the record's ``Literal["external", "user_label", "probe"]``.
        """
        from .generative_types import OutcomeRecord  # lazy: Epic 7.1 type

        source = self.measurement.measurement_source
        if source not in _VALID_SOURCES:
            source = "probe"
        return OutcomeRecord(
            fs_id=self.prediction.fs_id,
            cycle_number=cycle_number,
            timestamp=timestamp
            or datetime.fromtimestamp(self.compared_at, UTC),
            measured_valence=self.measurement.measured_valence,
            measured_arousal=self.measurement.measured_arousal,
            measured_clarity=self.measurement.measured_clarity,
            predicted_valence=self.prediction.predicted_valence,
            predicted_arousal=self.prediction.predicted_arousal,
            predicted_clarity=self.prediction.predicted_clarity,
            confidence=self.prediction.confidence,
            coherence=coherence,
            source=source,
            measurement_source=self.measurement.measurement_source,
        )


# =============================================================================
# 7.6.2 — CONFIG (7.6.5: hindsight adapter path lives here)
# =============================================================================


@dataclass
class OutcomeLedgerConfig:
    """Configuration for :class:`OutcomeLedger`.

    ``hindsight_adapter_path`` accepts ``"pkg.mod:Attr"`` or ``"pkg.mod.Attr"``;
    the resolved attribute must be an instance (or a zero-arg-constructible
    class) exposing ``retain(content, context, tags, occurred_at)``.
    """

    default_horizon_hours: float = 6.0
    min_horizon_hours: float = MIN_HORIZON_HOURS
    max_pending_predictions: int = 10_000
    max_pending_per_fs: int | None = None  # Honoka's anti-starvation knob
    expiry_multiplier: float = 2.0
    max_comparisons_in_memory: int = 50_000
    persistence_enabled: bool = True
    persistence_dir: Path | None = None  # default: ~/.local/share/autonomy-core/outcome_ledger
    hindsight_adapter_path: str | None = None

    @classmethod
    def from_mapping(cls, mapping: dict) -> OutcomeLedgerConfig:
        """Build from a YAML/JSON mapping (wired into AutonomyConfig in 7.11.4)."""
        known = set(cls.__dataclass_fields__)
        kwargs = {k: v for k, v in mapping.items() if k in known}
        if "persistence_dir" in kwargs and kwargs["persistence_dir"] is not None:
            kwargs["persistence_dir"] = Path(kwargs["persistence_dir"])
        return cls(**kwargs)


# =============================================================================
# OUTCOME LEDGER
# =============================================================================


class OutcomeLedger:
    """Deferred comparison ledger for Anokhin's acceptor of results.

    All clock reads go through ``now_fn`` (default :func:`time.time`) so
    horizon enforcement (M08/T7.5) is fake-clock testable. Persistence is
    fail-soft: disk errors are logged and never break the tick loop.
    """

    def __init__(
        self,
        now_fn: Callable[[], float] | None = None,
        config: OutcomeLedgerConfig | None = None,
        hindsight_adapter: Any | None = None,
    ) -> None:
        self._now: Callable[[], float] = now_fn or time.time
        self.config = config or OutcomeLedgerConfig()
        self._persistence_dir = self._resolve_persistence_dir()

        # In-memory state (mirrored to disk per FS)
        self._pending_predictions: dict[str, PredictedOutcome] = {}
        self._deferred_measurements: dict[str, MeasuredOutcome] = {}
        self._comparisons: list[OutcomeComparison] = []

        self._stats: dict[str, int] = {
            "predictions_recorded": 0,
            "comparisons_made": 0,
            "measurements_deferred": 0,
            "predictions_expired": 0,
            "predictions_evicted_oldest": 0,
            "predictions_evicted_per_fs": 0,
            "hindsight_failures": 0,
            "persistence_errors": 0,
        }

        # 7.6.5 — Hindsight adapter: explicit instance wins over config path.
        self._hindsight = hindsight_adapter or self._resolve_hindsight_adapter(
            self.config.hindsight_adapter_path
        )

        # 7.6.4 — load pending predictions on startup (fail-soft).
        self._load_from_disk()

    # -- paths & fs-id sanitization ------------------------------------------

    def _resolve_persistence_dir(self) -> Path:
        if self.config.persistence_dir is not None:
            return Path(self.config.persistence_dir)
        return Path.home() / ".local" / "share" / "autonomy-core" / "outcome_ledger"

    @staticmethod
    def _safe_fs_name(fs_id: str) -> str:
        """Filesystem-safe, collision-resistant name for one FS's state file.

        Sanitization prevents path traversal (``fs_id="../../evil"``); the
        sha1 suffix keeps the mapping injective even after sanitization.
        """
        slug = re.sub(r"[^A-Za-z0-9_-]", "_", fs_id)[:48]
        digest = hashlib.sha1(fs_id.encode("utf-8")).hexdigest()[:10]
        return f"{slug}_{digest}"

    def _fs_path(self, fs_id: str) -> Path:
        return self._persistence_dir / f"{self._safe_fs_name(fs_id)}.json"

    @property
    def comparisons_path(self) -> Path:
        return self._persistence_dir / "comparisons.jsonl"

    # -- 7.6.5 — hindsight adapter resolution & graceful degradation ----------

    @staticmethod
    def _resolve_hindsight_adapter(path: str | None) -> Any | None:
        if not path:
            return None
        try:
            module_path, _, attr = path.partition(":")
            if not attr:
                module_path, _, attr = path.rpartition(".")
            if not module_path or not attr:
                raise ImportError(f"cannot parse adapter path: {path!r}")
            try:
                module = importlib.import_module(module_path)
            except ImportError:
                # "pkg.mod.Attr" fallback — import the longest importable prefix.
                parts = path.split(".")
                for split in range(len(parts) - 1, 0, -1):
                    try:
                        module = importlib.import_module(".".join(parts[:split]))
                        attr = ".".join(parts[split:])
                        break
                    except ImportError:
                        continue
                else:
                    raise
            obj = getattr(module, attr.split(".")[0])
            for part in attr.split(".")[1:]:
                obj = getattr(obj, part)
            if isinstance(obj, type):
                obj = obj()
            if not hasattr(obj, "retain"):
                raise AttributeError(f"adapter {path!r} has no .retain()")
            return obj
        except Exception as exc:  # graceful degradation (7.6.5 AC)
            logger.warning(
                "Hindsight adapter %r unavailable, ledger runs without it: %s", path, exc
            )
            return None

    def _retain_hindsight(self, content: str, context: str, tags: list[str]) -> None:
        if self._hindsight is None:
            return
        try:
            self._hindsight.retain(
                content=content,
                context=context,
                tags=tags,
                occurred_at=datetime.fromtimestamp(self._now(), UTC).isoformat(),
            )
        except Exception as exc:  # never break the ledger for memory logging
            self._stats["hindsight_failures"] += 1
            logger.warning("Hindsight retain failed (%s): %s", context, exc)

    # -- 7.6.4 — persistence (fail-soft, atomic, one file per FS) -------------

    def _save_fs(self, fs_id: str) -> None:
        if not self.config.persistence_enabled:
            return
        pending = [p for p in self._pending_predictions.values() if p.fs_id == fs_id]
        pending_ids = {p.prediction_id for p in pending}
        deferred = {
            pid: m.to_dict()
            for pid, m in self._deferred_measurements.items()
            if pid in pending_ids
        }
        payload = {
            "version": 1,
            "fs_id": fs_id,
            "saved_at": self._now(),
            "pending_predictions": [p.to_dict() for p in pending],
            "deferred_measurements": deferred,
        }
        try:
            self._persistence_dir.mkdir(parents=True, exist_ok=True)
            target = self._fs_path(fs_id)
            tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, target)
        except (OSError, TypeError, ValueError) as exc:
            # Fail-soft: disk *or* serialization errors never break the tick.
            self._stats["persistence_errors"] += 1
            logger.warning("Outcome ledger persistence failed for %s (fail-soft): %s", fs_id, exc)

    def _append_comparisons(self, comparisons: Sequence[OutcomeComparison]) -> None:
        if not self.config.persistence_enabled or not comparisons:
            return
        try:
            self._persistence_dir.mkdir(parents=True, exist_ok=True)
            with self.comparisons_path.open("a", encoding="utf-8") as fh:
                for comparison in comparisons:
                    fh.write(json.dumps(comparison.to_dict()) + "\n")
        except (OSError, TypeError, ValueError) as exc:
            # Fail-soft: disk or serialization errors never break the tick.
            self._stats["persistence_errors"] += 1
            logger.warning("Outcome ledger comparison append failed (fail-soft): %s", exc)

    def _load_from_disk(self) -> None:
        """Load pending predictions, deferred measurements and comparisons.

        Fail-soft: a corrupt/unreadable file is skipped with a warning rather
        than aborting startup (Honoka's design note; 7.6.4 AC).
        """
        if not self.config.persistence_enabled:
            return
        try:
            if not self._persistence_dir.is_dir():
                return
        except OSError:
            return

        loaded_predictions = 0
        loaded_deferred = 0
        try:
            entries = sorted(self._persistence_dir.glob("*.json"))
        except OSError as exc:
            logger.warning("Outcome ledger directory unreadable (fail-soft): %s", exc)
            return

        for path in entries:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning(
                    "Skipping corrupt outcome ledger file %s (fail-soft): %s", path.name, exc
                )
                continue
            if not isinstance(data, dict):
                logger.warning("Skipping malformed outcome ledger file %s (fail-soft)", path.name)
                continue
            for raw in data.get("pending_predictions") or []:
                try:
                    prediction = PredictedOutcome.from_dict(raw)
                except (KeyError, TypeError, ValueError) as exc:
                    logger.warning("Skipping malformed prediction in %s: %s", path.name, exc)
                    continue
                self._pending_predictions[prediction.prediction_id] = prediction
                loaded_predictions += 1
            pending_ids = set(self._pending_predictions)
            for pid, raw in (data.get("deferred_measurements") or {}).items():
                try:
                    measurement = MeasuredOutcome.from_dict(raw)
                except (KeyError, TypeError, ValueError) as exc:
                    logger.warning(
                        "Skipping malformed deferred measurement in %s: %s", path.name, exc
                    )
                    continue
                if pid not in pending_ids:
                    continue  # orphan deferred measurement — drop
                self._deferred_measurements[pid] = measurement
                loaded_deferred += 1

        # Comparisons: load the most recent lines of the append-only log.
        loaded_comparisons: list[OutcomeComparison] = []
        try:
            if self.comparisons_path.is_file():
                with self.comparisons_path.open("r", encoding="utf-8") as fh:
                    lines = fh.readlines()
                for line in lines[-self.config.max_comparisons_in_memory :]:
                    try:
                        loaded_comparisons.append(OutcomeComparison.from_dict(json.loads(line)))
                    except (KeyError, TypeError, ValueError) as exc:
                        logger.debug("Skipping malformed comparison line: %s", exc)
        except OSError as exc:
            logger.warning("Outcome ledger comparisons log unreadable (fail-soft): %s", exc)
        self._comparisons = loaded_comparisons

        if loaded_predictions or loaded_deferred or loaded_comparisons:
            logger.info(
                "Outcome ledger startup load: %d pending predictions, %d deferred measurements, "
                "%d comparisons from %s",
                loaded_predictions,
                loaded_deferred,
                len(loaded_comparisons),
                self._persistence_dir,
            )

    # =========================================================================
    # 7.6.2 — PREDICTION RECORDING (M08/T7.5 horizon enforcement)
    # =========================================================================

    def record_prediction(
        self,
        fs_id: str,
        goal_id: str,
        predicted_valence: float,
        predicted_arousal: float,
        predicted_clarity: float,
        horizon_hours: float | None = None,
        confidence: float = 0.5,
        leading_motive: str = "",
        features: np.ndarray | None = None,
        metadata: dict | None = None,
    ) -> str:
        """Record a prediction for deferred validation.

        Args:
            fs_id: Functional system ID.
            goal_id: Goal this prediction relates to.
            predicted_valence/arousal/clarity: Predicted affect at t+H.
            horizon_hours: Prediction horizon (default: ``config.default_horizon_hours``).
            confidence: Prediction confidence [0, 1].
            leading_motive: Leading motive at prediction time.
            features: Feature vector used for prediction (serialized to bytes).
            metadata: Additional metadata.

        Returns:
            ``prediction_id`` for later matching.

        Raises:
            ValueError: if the horizon is below ``config.min_horizon_hours``
                (M08/T7.5 — comparison before the horizon is forbidden, so a
                sub-30-minute horizon — including 0 — is rejected outright).
        """
        horizon = self.config.default_horizon_hours if horizon_hours is None else horizon_hours
        if horizon < self.config.min_horizon_hours:
            raise ValueError(
                f"Horizon {horizon}h too short (minimum {self.config.min_horizon_hours}h) — "
                "M08/T7.5 forbids validation before the horizon"
            )

        now = self._now()
        features_blob = features.astype(np.float32).tobytes() if features is not None else None

        prediction = PredictedOutcome(
            prediction_id=str(uuid.uuid4()),
            fs_id=fs_id,
            goal_id=goal_id,
            predicted_valence=predicted_valence,
            predicted_arousal=predicted_arousal,
            predicted_clarity=predicted_clarity,
            horizon_hours=horizon,
            prediction_timestamp=now,
            validation_timestamp=now + horizon * 3600.0,
            confidence=confidence,
            leading_motive=leading_motive,
            features_blob=features_blob,
            metadata=dict(metadata or {}),
        )

        self._enforce_caps(fs_id)
        self._pending_predictions[prediction.prediction_id] = prediction
        self._stats["predictions_recorded"] += 1
        self._save_fs(fs_id)

        self._retain_hindsight(
            content=(
                f"Prediction recorded: {fs_id}/{goal_id} "
                f"valence={predicted_valence:.2f} arousal={predicted_arousal:.2f} "
                f"clarity={predicted_clarity:.2f} H={horizon}h"
            ),
            context="outcome_ledger_prediction",
            tags=["prediction", "deferred_validation", fs_id, goal_id],
        )

        logger.debug(
            "Recorded prediction %s for %s/%s: H=%sh, due at %s",
            prediction.prediction_id[:8],
            fs_id,
            goal_id,
            horizon,
            datetime.fromtimestamp(prediction.validation_timestamp, UTC).isoformat(),
        )
        return prediction.prediction_id

    # =========================================================================
    # MEASUREMENT RECORDING (defer-before-horizon, M08/T7.5)
    # =========================================================================

    def record_measurement(
        self,
        prediction_id: str,
        measured_valence: float,
        measured_arousal: float,
        measured_clarity: float,
        measurement_source: str = "external",
        metadata: dict | None = None,
    ) -> str | None:
        """Record a measurement and compare it with the pending prediction.

        Returns:
            ``comparison_id`` if the prediction is due and a comparison was
            made; ``None`` if the prediction is unknown or the measurement
            arrived before the horizon and was **deferred** (stored — latest
            wins — for auto-comparison at the horizon, 7.6.2 AC).
        """
        prediction = self._pending_predictions.get(prediction_id)
        if prediction is None:
            logger.warning("Prediction %s not found for measurement", prediction_id)
            return None

        now = self._now()

        # M08/T7.5: forbid comparison before the horizon — defer instead.
        if not prediction.is_due(now):
            remaining_hours = prediction.hours_until_validation(now)
            self._deferred_measurements[prediction_id] = MeasuredOutcome(
                measurement_id=str(uuid.uuid4()),
                prediction_id=prediction_id,
                measured_valence=measured_valence,
                measured_arousal=measured_arousal,
                measured_clarity=measured_clarity,
                measurement_timestamp=now,
                measurement_source=measurement_source,
                metadata=dict(metadata or {}),
            )
            self._stats["measurements_deferred"] += 1
            self._save_fs(prediction.fs_id)
            logger.info(
                "Measurement for %s received %.1fh before validation horizon — DEFERRED "
                "(stored for auto-comparison)",
                prediction_id[:8],
                remaining_hours,
            )
            return None

        # Due (now >= validation_timestamp — exactly-at-horizon validates).
        measurement = MeasuredOutcome(
            measurement_id=str(uuid.uuid4()),
            prediction_id=prediction_id,
            measured_valence=measured_valence,
            measured_arousal=measured_arousal,
            measured_clarity=measured_clarity,
            measurement_timestamp=now,
            measurement_source=measurement_source,
            metadata=dict(metadata or {}),
        )
        comparison = self._build_comparison(prediction, measurement, compared_at=now)
        self._finalize_comparison(comparison, touched_fs={prediction.fs_id})
        return comparison.comparison_id

    def _build_comparison(
        self,
        prediction: PredictedOutcome,
        measurement: MeasuredOutcome,
        compared_at: float,
    ) -> OutcomeComparison:
        """Pure comparison — no clock reads inside (fake-clock friendly)."""
        valence_error = abs(prediction.predicted_valence - measurement.measured_valence)
        arousal_error = abs(prediction.predicted_arousal - measurement.measured_arousal)
        clarity_error = abs(prediction.predicted_clarity - measurement.measured_clarity)
        total_error = (valence_error + arousal_error + clarity_error) / 3.0
        return OutcomeComparison(
            comparison_id=str(uuid.uuid4()),
            prediction_id=prediction.prediction_id,
            valence_error=valence_error,
            arousal_error=arousal_error,
            clarity_error=clarity_error,
            total_error=total_error,
            prediction=prediction,
            measurement=measurement,
            compared_at=compared_at,
        )

    def _finalize_comparison(
        self, comparison: OutcomeComparison, touched_fs: set[str]
    ) -> None:
        """Register a comparison: stats, memory, persistence, Hindsight."""
        self._comparisons.append(comparison)
        self._stats["comparisons_made"] += 1
        self._pending_predictions.pop(comparison.prediction_id, None)
        self._deferred_measurements.pop(comparison.prediction_id, None)
        self._append_comparisons([comparison])
        for fs_id in touched_fs:
            self._save_fs(fs_id)
        # Keep the in-memory comparison window bounded (7.6.3: no leaks).
        overflow = len(self._comparisons) - self.config.max_comparisons_in_memory
        if overflow > 0:
            del self._comparisons[:overflow]
        self._retain_hindsight(
            content=(
                f"Outcome comparison: {comparison.prediction_id[:8]} "
                f"valence_error={comparison.valence_error:.3f} "
                f"arousal_error={comparison.arousal_error:.3f} "
                f"clarity_error={comparison.clarity_error:.3f} "
                f"total={comparison.total_error:.3f}"
            ),
            context="outcome_ledger_comparison",
            tags=[
                "comparison",
                "acceptor_of_results",
                comparison.prediction.fs_id,
                comparison.prediction.goal_id,
            ],
        )
        logger.info(
            "Compared prediction %s: total_error=%.3f (valence=%.3f, arousal=%.3f, clarity=%.3f)",
            comparison.prediction_id[:8],
            comparison.total_error,
            comparison.valence_error,
            comparison.arousal_error,
            comparison.clarity_error,
        )

    # =========================================================================
    # VALIDATION PROCESSING (tick entrypoint)
    # =========================================================================

    def process_due_validations(
        self,
        measurement_provider: Callable[[str], tuple[float, float, float, str] | None] | None = None,
    ) -> list[OutcomeComparison]:
        """Process predictions whose validation horizon has passed, then expire stale ones.

        Order matters: due comparisons run first (a deferred measurement is
        still better than dropping it), then the expiry sweep removes
        predictions left unvalidated for longer than ``expiry_multiplier *
        horizon`` with a warning (7.6.3).

        Args:
            measurement_provider: optional ``callable(prediction_id) ->
                (valence, arousal, clarity, source) | None`` fetched from
                external systems for due predictions without a deferred
                measurement.

        Returns:
            Comparisons made during this call.
        """
        now = self._now()
        comparisons: list[OutcomeComparison] = []
        touched_fs: set[str] = set()

        # 1) Due predictions — validate once each (no duplicates on re-entry).
        due = [
            p
            for p in self._pending_predictions.values()
            if p.validation_timestamp <= now
        ]
        for prediction in due:
            pid = prediction.prediction_id
            deferred = self._deferred_measurements.pop(pid, None)
            if deferred is not None:
                comparison = self._build_comparison(prediction, deferred, compared_at=now)
            elif measurement_provider is not None:
                fetched = measurement_provider(pid)
                if not fetched or len(fetched) != 4:
                    logger.debug(
                        "Prediction %s due for validation but no measurement available", pid[:8]
                    )
                    continue  # keep pending; expiry sweep decides its fate
                valence, arousal, clarity, source = fetched
                measurement = MeasuredOutcome(
                    measurement_id=str(uuid.uuid4()),
                    prediction_id=pid,
                    measured_valence=valence,
                    measured_arousal=arousal,
                    measured_clarity=clarity,
                    measurement_timestamp=now,
                    measurement_source=source,
                )
                comparison = self._build_comparison(prediction, measurement, compared_at=now)
            else:
                logger.debug(
                    "Prediction %s due for validation but no measurement available", pid[:8]
                )
                continue
            self._comparisons.append(comparison)
            self._stats["comparisons_made"] += 1
            self._pending_predictions.pop(pid, None)
            comparisons.append(comparison)
            touched_fs.add(prediction.fs_id)
            self._retain_hindsight(
                content=(
                    f"Outcome comparison: {pid[:8]} "
                    f"valence_error={comparison.valence_error:.3f} "
                    f"arousal_error={comparison.arousal_error:.3f} "
                    f"clarity_error={comparison.clarity_error:.3f} "
                    f"total={comparison.total_error:.3f}"
                ),
                context="outcome_ledger_comparison",
                tags=["comparison", "acceptor_of_results", prediction.fs_id, prediction.goal_id],
            )

        # Overflow trim (bounded in-memory comparison window).
        overflow = len(self._comparisons) - self.config.max_comparisons_in_memory
        if overflow > 0:
            del self._comparisons[:overflow]

        # 2) Expiry sweep (7.6.3): unvalidated beyond expiry_multiplier * H.
        expired_fs: set[str] = set()
        for prediction in list(self._pending_predictions.values()):
            if now >= prediction.expires_at(self.config.expiry_multiplier):
                del self._pending_predictions[prediction.prediction_id]
                self._deferred_measurements.pop(prediction.prediction_id, None)
                self._stats["predictions_expired"] += 1
                expired_fs.add(prediction.fs_id)
                logger.warning(
                    "Prediction %s expired unvalidated after %.1fx horizon (%.1fh) — dropped",
                    prediction.prediction_id[:8],
                    self.config.expiry_multiplier,
                    prediction.horizon_hours,
                )

        if comparisons:
            self._append_comparisons(comparisons)
        for fs_id in touched_fs | expired_fs:
            self._save_fs(fs_id)

        return comparisons

    # =========================================================================
    # QUERIES
    # =========================================================================

    def get_pending_predictions(self, fs_id: str | None = None) -> list[PredictedOutcome]:
        """All pending predictions, optionally filtered by FS, due-soonest first."""
        predictions = list(self._pending_predictions.values())
        if fs_id:
            predictions = [p for p in predictions if p.fs_id == fs_id]
        return sorted(predictions, key=lambda p: p.validation_timestamp)

    def get_deferred_measurements(self, fs_id: str | None = None) -> dict[str, MeasuredOutcome]:
        """Deferred (pre-horizon) measurements awaiting their horizon."""
        result = {
            pid: m
            for pid, m in self._deferred_measurements.items()
            if pid in self._pending_predictions
        }
        if fs_id:
            result = {
                pid: m
                for pid, m in result.items()
                if self._pending_predictions[pid].fs_id == fs_id
            }
        return result

    def get_comparisons(
        self, limit: int = 100, since: float | None = None
    ) -> list[OutcomeComparison]:
        """Recent comparisons, newest first."""
        comparisons = self._comparisons
        if since is not None:
            comparisons = [c for c in comparisons if c.compared_at >= since]
        return sorted(comparisons, key=lambda c: c.compared_at, reverse=True)[:limit]

    def get_error_stats(self, since_hours: float = 168.0) -> dict:
        """Prediction error statistics over the window (default: last week)."""
        since = self._now() - since_hours * 3600.0
        recent = [c for c in self._comparisons if c.compared_at >= since]
        if not recent:
            return {
                "count": 0,
                "mean_total_error": 0.0,
                "mean_valence_error": 0.0,
                "mean_arousal_error": 0.0,
                "mean_clarity_error": 0.0,
                "median_total_error": 0.0,
                "error_trend": [],
            }
        return {
            "count": len(recent),
            "mean_total_error": float(np.mean([c.total_error for c in recent])),
            "mean_valence_error": float(np.mean([c.valence_error for c in recent])),
            "mean_arousal_error": float(np.mean([c.arousal_error for c in recent])),
            "mean_clarity_error": float(np.mean([c.clarity_error for c in recent])),
            "median_total_error": float(np.median([c.total_error for c in recent])),
            "error_trend": [
                {"timestamp": c.compared_at, "total_error": c.total_error} for c in recent[-50:]
            ],
        }

    def get_horizon_accuracy(self) -> dict[float, dict]:
        """Accuracy broken down by prediction horizon (rounded to 0.1h buckets)."""
        buckets: dict[float, list[OutcomeComparison]] = {}
        for c in self._comparisons:
            buckets.setdefault(round(c.prediction.horizon_hours, 1), []).append(c)
        return {
            horizon: {
                "count": len(comparisons),
                "mean_total_error": float(np.mean([c.total_error for c in comparisons])),
                "mean_valence_error": float(np.mean([c.valence_error for c in comparisons])),
                "mean_arousal_error": float(np.mean([c.arousal_error for c in comparisons])),
                "mean_clarity_error": float(np.mean([c.clarity_error for c in comparisons])),
            }
            for horizon, comparisons in buckets.items()
        }

    def get_stats(self) -> dict[str, int]:
        """Lifecycle counters (recorded / compared / deferred / expired / evicted)."""
        return dict(self._stats)

    def cleanup_old_comparisons(self, older_than_days: int = 30) -> int:
        """Remove comparisons older than the cutoff; returns the removed count."""
        cutoff = self._now() - older_than_days * 86400.0
        original = len(self._comparisons)
        self._comparisons = [c for c in self._comparisons if c.compared_at >= cutoff]
        return original - len(self._comparisons)

    # =========================================================================
    # MAINTENANCE — caps & eviction (7.6.3)
    # =========================================================================

    def _enforce_caps(self, incoming_fs_id: str) -> None:
        """Apply per-FS and global pending caps with oldest-first eviction.

        Decision (Honoka's question): **oldest-first** (by prediction
        timestamp), not lowest-survival-score — the survival score lives on
        ``GenerativeFS`` in the generative core and is not available to the
        ledger at record time; oldest-first is deterministic, and the
        per-FS sub-cap (``max_pending_per_fs``) prevents one busy FS from
        starving others.
        """
        per_fs_cap = self.config.max_pending_per_fs
        if per_fs_cap is not None:
            fs_pending = sorted(
                (p for p in self._pending_predictions.values() if p.fs_id == incoming_fs_id),
                key=lambda p: p.prediction_timestamp,
            )
            excess = len(fs_pending) - per_fs_cap + 1  # +1: room for the incoming one
            if excess > 0:
                for victim in fs_pending[:excess]:
                    del self._pending_predictions[victim.prediction_id]
                    self._deferred_measurements.pop(victim.prediction_id, None)
                    self._stats["predictions_evicted_per_fs"] += 1
                    logger.warning(
                        "Per-FS cap (%d) reached for %s — evicted oldest prediction %s",
                        per_fs_cap,
                        incoming_fs_id,
                        victim.prediction_id[:8],
                    )
                self._save_fs(incoming_fs_id)

        global_cap = self.config.max_pending_predictions
        if len(self._pending_predictions) >= global_cap:
            excess = len(self._pending_predictions) - global_cap + 1
            victims = sorted(
                self._pending_predictions.values(), key=lambda p: p.prediction_timestamp
            )[:excess]
            touched: set[str] = set()
            for victim in victims:
                del self._pending_predictions[victim.prediction_id]
                self._deferred_measurements.pop(victim.prediction_id, None)
                self._stats["predictions_evicted_oldest"] += 1
                touched.add(victim.fs_id)
                logger.warning(
                    "Global pending cap (%d) reached — evicted oldest prediction %s",
                    global_cap,
                    victim.prediction_id[:8],
                )
            for fs_id in touched:
                self._save_fs(fs_id)


# =============================================================================
# FACTORY & CONVENIENCE
# =============================================================================

_outcome_ledger_instance: OutcomeLedger | None = None


def get_outcome_ledger(
    now_fn: Callable[[], float] | None = None,
    config: OutcomeLedgerConfig | None = None,
    hindsight_adapter: Any | None = None,
) -> OutcomeLedger:
    """Get the singleton :class:`OutcomeLedger` instance (created on first call)."""
    global _outcome_ledger_instance
    if _outcome_ledger_instance is None:
        _outcome_ledger_instance = OutcomeLedger(
            now_fn=now_fn, config=config, hindsight_adapter=hindsight_adapter
        )
    return _outcome_ledger_instance


def reset_outcome_ledger() -> None:
    """Reset the singleton (for testing)."""
    global _outcome_ledger_instance
    _outcome_ledger_instance = None
