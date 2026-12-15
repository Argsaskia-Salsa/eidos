"""
RuminationDetector — stuck thought-loop detection (Phase 4.12).

Detects repetitive negative cognitive loops (rumination): the ACC-hyperactivity
failure mode where the same thought recurs without disengagement. Ported in
spirit from the coupling-architecture prototype (``RuminationDetector`` in
``coupling_architecture/apperception.py`` — high semantic similarity +
negative valence + high arousal) and re-grounded for the Phase 4 reality
grounding stack per migration_plans/PHASE4_KANBAN.md §12 (4.12.1/4.12.2).

A thought is represented by a **ThoughtVector**-shaped record — the Kantian
synthesis output of the apperception layer (Phase 4.7):

* ``direction``        — embedding direction (sequence or numpy array)
* ``magnitude``        — belief strength
* ``persistence``      — how long the thought resists decay
* ``ground_alignment`` — grounding score against reality/social validation
* ``birth_step``       — tick at which the thought was synthesized
* ``metadata``         — free-form provenance

Records are consumed duck-typed (attribute access OR mapping keys), so this
module never imports the apperception service (ADR 003 — services stay
independently deployable).

Detection model — a **stuck loop** requires repetition plus a disengagement
failure signal:

1. ``repeated_thoughts``    — mean pairwise cosine similarity of directions
   in the window ≥ ``similarity_threshold`` (default 0.7).
2. ``low_ground_alignment`` — mean ``ground_alignment`` ≤ ``ground_threshold``
   (default 0.3): the loop is not validated against reality.
3. ``high_persistence``     — mean ``persistence`` ≥ ``persistence_threshold``
   (default 0.7): the thought refuses to decay.
4. ``negative_affect``      — negative valence and/or high arousal from the
   current SystemState (auxiliary corroboration).

``detected`` is True when signal 1 is active AND at least one of signals
2-4 is active (a well-grounded, decaying, positive recurrent thought is
focused attention, not rumination). ``severity`` is the weighted blend
``0.45*repetition + 0.25*ground + 0.15*persistence + 0.15*affect`` (each
signal score in [0, 1], clamped result). ``pattern`` names the dominant
active signal.

Consumers:

* **CouplingStressDetector** (4.12.5): detected rumination raises the A_A
  (identity) stress channel by ``severity``.
* **StateVector** (G1 §4): :meth:`sync_to_state_vector` writes
  ``rumination_status`` (autonomy-core owns the field; readers get
  read-only copies).
* **G1 §7 Atomic Snapshot**: :meth:`save_state` / :meth:`load_state` persist
  the ``rumination`` section (``history`` list) of the shared
  ``~/.config/eidos/reality_grounding/snapshot_<session_id>.json`` file
  (temp file → ``os.replace``; foreign sections preserved).

Config hook (Phase 4.1 — thresholds.yaml, fail-soft): an optional
``rumination`` section may override ``window``, ``similarity_threshold``,
``ground_threshold``, ``persistence_threshold``, ``affect_threshold``,
``min_history`` and ``severity_weights``; missing/invalid values fall back
per-key with a warning in :attr:`config_warnings`.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

#: Default snapshot directory (G1 §7 Atomic Snapshot Strategy).
DEFAULT_SNAPSHOT_DIR = Path.home() / ".config" / "eidos" / "reality_grounding"

#: Schema version of the ``rumination`` snapshot section.
SNAPSHOT_VERSION = 1

# Detection thresholds (defaults; overridable via thresholds.yaml ``rumination``)
DEFAULT_WINDOW = 10
DEFAULT_MIN_HISTORY = 3
DEFAULT_SIMILARITY_THRESHOLD = 0.7
DEFAULT_GROUND_THRESHOLD = 0.3
DEFAULT_PERSISTENCE_THRESHOLD = 0.7
DEFAULT_AFFECT_THRESHOLD = 0.5

#: Severity blend weights per signal (sum to 1.0 by default).
DEFAULT_SEVERITY_WEIGHTS: dict[str, float] = {
    "repetition": 0.45,
    "ground": 0.25,
    "persistence": 0.15,
    "affect": 0.15,
}

# Pattern names (reported in RuminationResult.pattern / .patterns)
PATTERN_REPEATED_THOUGHTS = "repeated_thoughts"
PATTERN_LOW_GROUND_ALIGNMENT = "low_ground_alignment"
PATTERN_HIGH_PERSISTENCE = "high_persistence"
PATTERN_NEGATIVE_AFFECT = "negative_affect"

#: Canonical pattern order (primary-pattern tie-break).
_PATTERN_ORDER = (
    PATTERN_REPEATED_THOUGHTS,
    PATTERN_LOW_GROUND_ALIGNMENT,
    PATTERN_HIGH_PERSISTENCE,
    PATTERN_NEGATIVE_AFFECT,
)


def _clamp01(value: float) -> float:
    """Clamp ``value`` into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


def _default_snapshot_dir() -> Path:
    """Resolve the G1 §7 snapshot directory at call time (HOME-aware)."""
    return Path.home() / ".config" / "eidos" / "reality_grounding"


# ============================================================================
# RESULT
# ============================================================================


@dataclass(frozen=True)
class RuminationResult:
    """Outcome of a rumination detection pass (4.12.2).

    Attributes:
        detected: True when a stuck loop was identified (repetition + at
            least one disengagement-failure signal).
        severity: Loop severity in [0, 1] (weighted signal blend).
        pattern: Dominant active pattern name, or ``""`` when not detected.
        signals: Per-signal scores in [0, 1] (repetition/ground/persistence/
            affect) — always populated for observability.
        patterns: All active pattern names in canonical order.
        window_size: Number of thought records analyzed.
        mean_similarity: Mean pairwise cosine similarity of directions
            (None when no valid pair existed).
        mean_ground_alignment: Mean ground_alignment over records that
            carried one (None when none did).
        mean_persistence: Mean persistence over records that carried one
            (None when none did).
        observed_at: UTC epoch seconds of the detection pass.
    """

    detected: bool
    severity: float
    pattern: str
    signals: dict[str, float] = field(default_factory=dict)
    patterns: tuple[str, ...] = ()
    window_size: int = 0
    mean_similarity: float | None = None
    mean_ground_alignment: float | None = None
    mean_persistence: float | None = None
    observed_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable copy."""
        return {
            "detected": self.detected,
            "severity": self.severity,
            "pattern": self.pattern,
            "signals": dict(self.signals),
            "patterns": list(self.patterns),
            "window_size": self.window_size,
            "mean_similarity": self.mean_similarity,
            "mean_ground_alignment": self.mean_ground_alignment,
            "mean_persistence": self.mean_persistence,
            "observed_at": self.observed_at,
        }


# ============================================================================
# RUMINATION DETECTOR
# ============================================================================


class RuminationDetector:
    """Detects stuck thought loops in an apperception history (4.12.1).

    Args:
        window: Number of recent thought records analyzed (default 10).
        similarity_threshold: Mean cosine similarity above which the
            repetition signal activates (default 0.7).
        ground_threshold: Mean ground_alignment below which the
            low-ground-alignment signal activates (default 0.3).
        persistence_threshold: Mean persistence above which the
            high-persistence signal activates (default 0.7).
        affect_threshold: Affect score at/above which the negative-affect
            signal activates (default 0.5).
        min_history: Minimum records for a *detection* (below it, signals
            and severity are still reported but ``detected`` stays False;
            default 3).
        severity_weights: Optional overrides for
            :data:`DEFAULT_SEVERITY_WEIGHTS`.
        state_dir: Snapshot directory (default ``~/.config/eidos/
            reality_grounding`` per G1 §7).
        session_id: Session identifier used in the snapshot file name.
        config: Optional :class:`~autonomy_core.config.AutonomyConfig`; an
            optional ``rumination`` section of ``thresholds.yaml`` overrides
            the parameters above (fail-soft: missing/invalid → defaults +
            ``config_warnings``).
    """

    def __init__(
        self,
        window: int = DEFAULT_WINDOW,
        similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
        ground_threshold: float = DEFAULT_GROUND_THRESHOLD,
        persistence_threshold: float = DEFAULT_PERSISTENCE_THRESHOLD,
        affect_threshold: float = DEFAULT_AFFECT_THRESHOLD,
        min_history: int = DEFAULT_MIN_HISTORY,
        severity_weights: Mapping[str, float] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        session_id: str | None = None,
        config: Any | None = None,
    ) -> None:
        if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
            raise ValueError(f"window must be a positive int, got {window!r}")
        self.window: int = window

        if not isinstance(min_history, int) or isinstance(min_history, bool) or min_history <= 0:
            raise ValueError(f"min_history must be a positive int, got {min_history!r}")
        if min_history > window:
            raise ValueError(
                f"min_history ({min_history}) cannot exceed window ({window})"
            )
        self.min_history: int = min_history

        self.similarity_threshold = self._validated_threshold(
            "similarity_threshold", similarity_threshold
        )
        self.ground_threshold = self._validated_threshold(
            "ground_threshold", ground_threshold
        )
        self.persistence_threshold = self._validated_threshold(
            "persistence_threshold", persistence_threshold
        )
        self.affect_threshold = self._validated_threshold(
            "affect_threshold", affect_threshold
        )

        self.severity_weights: dict[str, float] = dict(DEFAULT_SEVERITY_WEIGHTS)
        if severity_weights:
            if not isinstance(severity_weights, Mapping):
                raise ValueError("severity_weights must be a mapping")
            for key, value in severity_weights.items():
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f"severity weight {key!r} must be numeric, got {value!r}")
                if not 0.0 <= float(value) <= 1.0:
                    raise ValueError(
                        f"severity weight {key!r} out of range [0, 1]: {value!r}"
                    )
            self.severity_weights.update({k: float(v) for k, v in severity_weights.items()})
        if sum(self.severity_weights.values()) <= 0.0:
            raise ValueError("severity_weights must sum to a positive value")

        self._state_dir = (
            Path(state_dir) if state_dir is not None else _default_snapshot_dir()
        )
        self.session_id = session_id or "default"

        #: Rolling window of normalized thought records (oldest → newest).
        self._window: deque[dict[str, Any]] = deque(maxlen=window)

        #: Warnings accumulated while applying config overrides (fail-soft).
        self.config_warnings: list[str] = []
        self._load_error: str | None = None
        self._last_result = RuminationResult(
            detected=False, severity=0.0, pattern=""
        )

        # Hindsight payload stashed by save_state() (Hermes tool system
        # consumes it via hindsight_retain — same pattern as 4.2/4.3).
        self._hindsight_content: str | None = None
        self._hindsight_tags: list[str] = []
        self._hindsight_context: str | None = None

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook, fail-soft)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``rumination`` thresholds section, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            return
        section = (thresholds or {}).get("rumination") or {}
        if not isinstance(section, Mapping):
            self.config_warnings.append("rumination section invalid; using defaults")
            return

        for key, attr in (
            ("similarity_threshold", "similarity_threshold"),
            ("ground_threshold", "ground_threshold"),
            ("persistence_threshold", "persistence_threshold"),
            ("affect_threshold", "affect_threshold"),
        ):
            value = section.get(key)
            if value is None:
                continue
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and 0.0 <= float(value) <= 1.0
            ):
                setattr(self, attr, float(value))
            else:
                self.config_warnings.append(f"rumination.{key} invalid; using default")

        for key in ("window", "min_history"):
            value = section.get(key)
            if value is None:
                continue
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                setattr(self, key, value)
            else:
                self.config_warnings.append(f"rumination.{key} invalid; using default")
        if self.min_history > self.window:
            self.min_history = self.window
            self.config_warnings.append("rumination.min_history clamped to window")

        weights = section.get("severity_weights")
        if weights is not None:
            if isinstance(weights, Mapping) and weights:
                try:
                    candidate = dict(self.severity_weights)
                    for key, value in weights.items():
                        if (
                            not isinstance(value, (int, float))
                            or isinstance(value, bool)
                            or not 0.0 <= float(value) <= 1.0
                        ):
                            raise ValueError(f"invalid weight {key!r}: {value!r}")
                        candidate[str(key)] = float(value)
                    if sum(candidate.values()) <= 0.0:
                        raise ValueError("weights sum to zero")
                    self.severity_weights = candidate
                except (TypeError, ValueError) as exc:
                    self.config_warnings.append(
                        f"rumination.severity_weights invalid; using defaults ({exc})"
                    )
            else:
                self.config_warnings.append(
                    "rumination.severity_weights invalid; using defaults"
                )

    @staticmethod
    def _validated_threshold(name: str, value: Any) -> float:
        """Validate a threshold in [0, 1]; raise ValueError otherwise."""
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{name} must be numeric, got {value!r}")
        if not 0.0 <= float(value) <= 1.0:
            raise ValueError(f"{name} out of range [0, 1]: {value!r}")
        return float(value)

    # ------------------------------------------------------------------
    # Thought normalization (duck-typed: attribute or mapping access)
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_thought(thought: Any) -> dict[str, Any]:
        """Normalize a ThoughtVector-shaped record to a plain dict.

        Accepts objects with attributes OR mappings with keys (the
        apperception layer's ThoughtVector, generative candidates, or
        JSON-loaded dicts). Missing/invalid fields become None; an invalid
        direction becomes None (the record still contributes to the
        ground/persistence signals).

        Raises:
            TypeError: If ``thought`` is neither an object nor a mapping.
        """
        if isinstance(thought, Mapping):
            getter: Any = lambda key: thought.get(key)  # noqa: E731
        elif hasattr(thought, "__dict__") or hasattr(thought, "__slots__"):
            getter = lambda key: getattr(thought, key, None)  # noqa: E731
        else:
            raise TypeError(
                f"thought must be an object or mapping, got {type(thought).__name__}"
            )

        direction_raw = getter("direction")
        direction: list[float] | None = None
        if direction_raw is not None:
            try:
                if isinstance(direction_raw, np.ndarray):
                    direction = [float(v) for v in direction_raw.tolist()]
                else:
                    direction = [float(v) for v in direction_raw]
            except (TypeError, ValueError):
                direction = None

        def _num(key: str) -> float | None:
            value = getter(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return _clamp01(float(value))

        magnitude = _num("magnitude")
        persistence = _num("persistence")
        ground_alignment = _num("ground_alignment")

        birth_step_raw = getter("birth_step")
        birth_step = (
            birth_step_raw
            if isinstance(birth_step_raw, int) and not isinstance(birth_step_raw, bool)
            else None
        )

        metadata_raw = getter("metadata")
        metadata = dict(metadata_raw) if isinstance(metadata_raw, Mapping) else {}

        return {
            "direction": direction,
            "magnitude": magnitude,
            "persistence": persistence,
            "ground_alignment": ground_alignment,
            "birth_step": birth_step,
            "metadata": metadata,
        }

    # ------------------------------------------------------------------
    # Public API (4.12.2)
    # ------------------------------------------------------------------

    def observe(self, thought: Any, state: Any | None = None) -> RuminationResult:
        """Record one thought and evaluate the current window.

        Args:
            thought: ThoughtVector-shaped record (object or mapping).
            state: Optional SystemState-like object (or mapping) with
                ``valence`` / ``arousal`` for the affect signal.

        Returns:
            The :class:`RuminationResult` for the updated window.
        """
        self._window.append(self._normalize_thought(thought))
        return self.detect(state)

    def detect(
        self, state: Any | None = None, apperception_history: Any | None = None
    ) -> RuminationResult:
        """Detect stuck thought loops (4.12.2).

        Args:
            state: Optional SystemState-like object (or mapping) with
                ``valence`` / ``arousal`` for the negative-affect signal.
            apperception_history: Optional explicit history of
                ThoughtVector-shaped records (objects or mappings). When
                None, the detector's internal rolling window is used.

        Returns:
            :class:`RuminationResult` — ``detected``, ``severity`` [0, 1],
            ``pattern`` (dominant active signal or ""), plus observability
            fields (per-signal scores, active patterns, means).
        """
        if apperception_history is None:
            records = [dict(record) for record in self._window]
        else:
            records = [self._normalize_thought(record) for record in apperception_history]
            if len(records) > self.window:
                records = records[-self.window :]

        similarity = self._mean_pairwise_similarity(records)
        ground_mean = self._mean_field(records, "ground_alignment")
        persistence_mean = self._mean_field(records, "persistence")
        affect = self._affect_score(state)

        repetition_score = self._ramp_above(
            similarity, self.similarity_threshold
        ) if similarity is not None else 0.0
        ground_score = self._ramp_below(ground_mean, self.ground_threshold)
        persistence_score = self._ramp_above(
            persistence_mean, self.persistence_threshold
        )

        signals = {
            "repetition": repetition_score,
            "ground": ground_score,
            "persistence": persistence_score,
            "affect": affect,
        }

        severity = _clamp01(
            sum(
                self.severity_weights.get(name, 0.0) * score
                for name, score in signals.items()
            )
        )

        active_patterns = [
            PATTERN_REPEATED_THOUGHTS if repetition_score > 0.0 else None,
            PATTERN_LOW_GROUND_ALIGNMENT if ground_score > 0.0 else None,
            PATTERN_HIGH_PERSISTENCE if persistence_score > 0.0 else None,
            PATTERN_NEGATIVE_AFFECT if affect >= self.affect_threshold else None,
        ]
        active_patterns = [p for p in active_patterns if p is not None]

        enough_history = len(records) >= self.min_history
        detected = (
            enough_history
            and repetition_score > 0.0
            and any(pattern != PATTERN_REPEATED_THOUGHTS for pattern in active_patterns)
        )

        pattern = ""
        if detected:
            scored = [
                (name, signals[_signal_key_for_pattern(name)])
                for name in active_patterns
            ]
            pattern = max(scored, key=lambda item: (item[1], -_PATTERN_ORDER.index(item[0])))[0]

        result = RuminationResult(
            detected=detected,
            severity=severity,
            pattern=pattern,
            signals=signals,
            patterns=tuple(active_patterns),
            window_size=len(records),
            mean_similarity=similarity,
            mean_ground_alignment=ground_mean,
            mean_persistence=persistence_mean,
            observed_at=time.time(),
        )
        self._last_result = result
        return result

    def get_rumination_score(self) -> float:
        """Current severity score without adding a new thought.

        Mirrors the prototype's read-only accessor; returns the severity of
        the most recent :meth:`detect`/:meth:`observe` result.
        """
        return self._last_result.severity

    def get_last_result(self) -> RuminationResult:
        """The most recent detection result (initial: not detected, 0.0)."""
        return self._last_result

    @property
    def history_size(self) -> int:
        """Number of thought records currently in the rolling window."""
        return len(self._window)

    # ------------------------------------------------------------------
    # Signal computations
    # ------------------------------------------------------------------

    @staticmethod
    def _mean_pairwise_similarity(records: list[dict[str, Any]]) -> float | None:
        """Mean pairwise cosine similarity over valid direction pairs.

        Pairs are skipped when either direction is missing, has zero norm,
        or has a mismatched dimension. Returns None when no valid pair
        exists.
        """
        directions = []
        for record in records:
            direction = record.get("direction")
            if direction is None:
                continue
            try:
                vector = np.asarray(direction, dtype=float)
            except (TypeError, ValueError):
                continue
            if vector.size == 0:
                continue
            directions.append(vector)

        if len(directions) < 2:
            return None

        similarities: list[float] = []
        for i in range(len(directions)):
            for j in range(i + 1, len(directions)):
                a, b = directions[i], directions[j]
                if a.size != b.size:
                    continue
                norm_a = float(np.linalg.norm(a))
                norm_b = float(np.linalg.norm(b))
                if norm_a <= 0.0 or norm_b <= 0.0:
                    continue
                cosine = float(np.dot(a, b) / (norm_a * norm_b))
                similarities.append(max(-1.0, min(1.0, cosine)))
        if not similarities:
            return None
        return float(np.mean(similarities))

    @staticmethod
    def _mean_field(records: list[dict[str, Any]], key: str) -> float | None:
        """Mean of ``key`` over records that carry a numeric value."""
        values = [
            record[key]
            for record in records
            if isinstance(record.get(key), (int, float))
        ]
        if not values:
            return None
        return float(np.mean(values))

    @staticmethod
    def _affect_score(state: Any | None) -> float:
        """Negative-affect score from a SystemState-like object/mapping.

        Components: negative valence (``clip01(-valence)``) and elevated
        arousal (``clip01((arousal - 0.5) / 0.5)``), averaged over the
        components available. Returns 0.0 when no usable state is given.
        """
        if state is None:
            return 0.0
        if isinstance(state, Mapping):
            getter: Any = lambda key: state.get(key)  # noqa: E731
        elif hasattr(state, "__dict__") or hasattr(state, "__slots__"):
            getter = lambda key: getattr(state, key, None)  # noqa: E731
        else:
            return 0.0

        parts: list[float] = []
        valence = getter("valence")
        if isinstance(valence, (int, float)) and not isinstance(valence, bool):
            parts.append(_clamp01(-float(valence)))
        arousal = getter("arousal")
        if isinstance(arousal, (int, float)) and not isinstance(arousal, bool):
            parts.append(_clamp01((float(arousal) - 0.5) / 0.5))
        if not parts:
            return 0.0
        return _clamp01(sum(parts) / len(parts))

    @staticmethod
    def _ramp_above(value: float | None, threshold: float) -> float:
        """Ramp score: 0 at/below ``threshold``, 1 at 1.0 (clamped)."""
        if value is None:
            return 0.0
        span = 1.0 - threshold
        if span <= 0.0:
            return 1.0 if value >= threshold else 0.0
        return _clamp01((float(value) - threshold) / span)

    @staticmethod
    def _ramp_below(value: float | None, threshold: float) -> float:
        """Ramp score: 0 at/above ``threshold``, 1 at 0.0 (clamped)."""
        if value is None:
            return 0.0
        if threshold <= 0.0:
            return 0.0
        return _clamp01((threshold - float(value)) / threshold)

    # ------------------------------------------------------------------
    # StateVector contract (G1 §4)
    # ------------------------------------------------------------------

    def sync_to_state_vector(self, state_vector: Any) -> dict[str, Any]:
        """Write ``rumination_status`` into the StateVector (G1 §4).

        Runs a detection pass over the internal window and stores the full
        result (plus the window size) for read-only consumers. Returns the
        written mapping.
        """
        result = self.detect()
        status = {
            "detected": result.detected,
            "severity": result.severity,
            "pattern": result.pattern,
            "patterns": list(result.patterns),
            "signals": dict(result.signals),
            "window_size": result.window_size,
            "mean_similarity": result.mean_similarity,
            "mean_ground_alignment": result.mean_ground_alignment,
            "mean_persistence": result.mean_persistence,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        state_vector.rumination_status = status
        return status

    # ------------------------------------------------------------------
    # Persistence (G1 §7 Atomic Snapshot)
    # ------------------------------------------------------------------

    def save_state(self, path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        """Atomically persist state as the ``rumination`` snapshot section.

        The snapshot follows G1 §7: a single JSON file shared by all
        reality-grounding modules. Existing sections written by other
        modules (``reality_testing``, ``social_model``, ...) are preserved —
        this method only replaces the ``rumination`` key. Writes are atomic
        (temp file in the target directory → ``os.replace``).

        A structured Hindsight payload is prepared on the instance
        (``_hindsight_content`` / ``_hindsight_tags`` / ``_hindsight_context``)
        for the Hermes Agent tool system (``hindsight_retain``).

        Args:
            path: Explicit snapshot path; defaults to
                ``<state_dir>/snapshot_<session_id>.json``.

        Returns:
            Dict with ``path``, ``written_at``, ``history_size`` and the
            prepared ``hindsight`` payload (or None).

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
        snapshot["rumination"] = section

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
            "history_size": len(self._window),
            "hindsight": hindsight,
        }

    def load_state(self, path: str | os.PathLike[str] | None = None) -> bool:
        """Restore state from a ``rumination`` snapshot section.

        Resolution order: explicit ``path`` → this detector's default target →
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
        section = data.get("rumination")
        if not isinstance(section, dict):
            self._load_error = "snapshot has no rumination section"
            return False

        history = section.get("history")
        if history is not None and not isinstance(history, list):
            self._load_error = "rumination.history must be a list"
            return False

        self._window.clear()
        for record in history or []:
            if isinstance(record, Mapping):
                self._window.append(self._normalize_thought(record))

        self._load_error = None
        return True

    @property
    def load_error(self) -> str | None:
        """Reason of the most recent failed :meth:`load_state` (or None)."""
        return self._load_error

    def to_dict(self) -> dict[str, Any]:
        """Export the detector state (also the snapshot ``rumination`` body).

        The ``history`` list follows the G1 §7 snapshot schema
        (``"rumination": { "history": [...] }``).
        """
        return {
            "window": self.window,
            "min_history": self.min_history,
            "similarity_threshold": self.similarity_threshold,
            "ground_threshold": self.ground_threshold,
            "persistence_threshold": self.persistence_threshold,
            "affect_threshold": self.affect_threshold,
            "severity_weights": dict(self.severity_weights),
            "history": [dict(record) for record in self._window],
        }

    def reset(self) -> None:
        """Drop the rolling window (params and config are kept)."""
        self._window.clear()
        self._last_result = RuminationResult(detected=False, severity=0.0, pattern="")
        self._load_error = None

    def __len__(self) -> int:
        return len(self._window)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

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
        candidates = sorted(
            self._state_dir.glob("snapshot_*.json"),
            key=lambda item: item.stat().st_mtime,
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
            result = self._last_result
            history = section.get("history", [])
            content_parts = [
                f"Rumination Snapshot — {section.get('saved_at', 'unknown')}",
                f"History size: {len(history)}",
                f"Detected: {result.detected} (severity {result.severity:.3f}, "
                f"pattern '{result.pattern or 'none'}')",
            ]
            if result.mean_similarity is not None:
                content_parts.append(f"Mean similarity: {result.mean_similarity:.3f}")
            if result.mean_ground_alignment is not None:
                content_parts.append(
                    f"Mean ground alignment: {result.mean_ground_alignment:.3f}"
                )
            self._hindsight_content = "\n".join(content_parts)
            self._hindsight_tags = [
                "rumination",
                "stuck_loop",
                "snapshot",
                "cross_session",
                section.get("saved_at", "")[:10],
            ]
            self._hindsight_context = "rumination"
            return {
                "content": self._hindsight_content,
                "tags": self._hindsight_tags,
                "context": self._hindsight_context,
            }
        except Exception:  # Hindsight prep must never break save
            return None


def _signal_key_for_pattern(pattern: str) -> str:
    """Map a pattern name to its severity-signal key."""
    return {
        PATTERN_REPEATED_THOUGHTS: "repetition",
        PATTERN_LOW_GROUND_ALIGNMENT: "ground",
        PATTERN_HIGH_PERSISTENCE: "persistence",
        PATTERN_NEGATIVE_AFFECT: "affect",
    }.get(pattern, "repetition")


# ============================================================================
# Module exports
# ============================================================================

__all__ = [
    "DEFAULT_AFFECT_THRESHOLD",
    "DEFAULT_GROUND_THRESHOLD",
    "DEFAULT_MIN_HISTORY",
    "DEFAULT_PERSISTENCE_THRESHOLD",
    "DEFAULT_SEVERITY_WEIGHTS",
    "DEFAULT_SIMILARITY_THRESHOLD",
    "DEFAULT_SNAPSHOT_DIR",
    "DEFAULT_WINDOW",
    "PATTERN_HIGH_PERSISTENCE",
    "PATTERN_LOW_GROUND_ALIGNMENT",
    "PATTERN_NEGATIVE_AFFECT",
    "PATTERN_REPEATED_THOUGHTS",
    "RuminationDetector",
    "RuminationResult",
]
