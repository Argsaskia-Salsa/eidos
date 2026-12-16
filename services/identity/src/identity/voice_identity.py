"""Phase 5.1 — Voice Identity Store: cross-session voice continuity.

Ported from ``coupling_architecture.voice_identity`` (Phase 5 Dream Cycle
Merge, P0 foundation) with three eidos upgrades:

1. **Config-driven windows/caps** — drift/lucidity history windows,
   evolution summary cap, formation-rate window, flush debounce and lock
   timeout come from :class:`identity.voice_config.VoiceIdentityStoreConfig`
   (``services/identity/config/voice_identity.yaml``, task 5.0.1). No
   hardcoded thresholds in engine code (G2 "no config drift").
2. **Multi-process safety** — every disk read-modify-write is wrapped in an
   exclusive ``portalocker`` lock (``<state>.json.lock``) when
   ``file_lock: true``; JSON writes are atomic (unique temp file →
   ``os.replace`` after fsync).
3. **Debounced flush with delta replay** — mutations accumulate in memory
   and are coalesced into a single locked write after
   ``flush_debounce_sec`` of quiet. The flush replays pending per-voice
   deltas onto freshly loaded disk state, so concurrent processes never
   lose each other's sessions (acceptance: 4 processes x 100 writes = 400
   sessions, zero corruption).

Hindsight integration (task 5.1.4): :meth:`VoiceIdentityStore.save_state`
persists state and returns the structured payload from
:meth:`VoiceIdentityStore.build_hindsight_payload`, ready to be serialized
as ``content`` for ``hindsight_retain``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import portalocker
from eidos_shared.types import Voice

from identity.voice_config import (
    VoiceIdentityStoreConfig,
    load_voice_identity_config,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CrossSessionIdentityState",
    "VoiceIdentityStore",
    "VoiceIdentityVector",
    "atomic_write_json",
    "get_identity_store",
    "reset_identity_store",
]

#: Fallback persistence location when no config is available
#: (coupling-arch ``DEFAULT_IDENTITY_DIR``).
DEFAULT_IDENTITY_DIR: Path = Path.home() / ".persona" / "identity"

#: Lock file suffix appended to the state file (portalocker target).
LOCK_SUFFIX: str = ".lock"


def _utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` as JSON to ``path`` atomically.

    Writes to a *unique* temp file (``<name>.tmp.<pid>.<uuid>``) in the same
    directory, fsyncs it, then ``os.replace``s it onto the target. The unique
    name is required for multi-process safety: a fixed ``.tmp`` suffix (as in
    the coupling-arch original) lets concurrent writers clobber each other's
    temp files.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:  # pragma: no cover - best-effort cleanup
                pass


@dataclass
class VoiceIdentityVector:
    """Persistent identity trace for a single voice across sessions.

    Port of ``coupling_architecture.voice_identity.VoiceIdentityVector``.
    The history windows and evolution cap are runtime parameters (not
    serialized) so :class:`VoiceIdentityStore` can drive them from
    ``voice_identity.yaml``; defaults mirror the coupling-arch constants.
    """

    voice: Voice
    # Cumulative metrics
    total_sessions: int = 0
    total_active_hours: float = 0.0
    total_coupling_formations: int = 0
    # Signature drift history (timestamp, drift_value)
    drift_history: list[dict] = field(default_factory=list)
    # Lucidity trend (timestamp, lucidity_score)
    lucidity_history: list[dict] = field(default_factory=list)
    # Last session metadata
    last_session_start: str | None = None
    last_session_end: str | None = None
    last_known_drift: float = 0.0
    last_known_lucidity: float = 1.0
    # Evolution vector (text summary of identity development)
    evolution_summary: str = ""
    # Voice-specific metadata
    metadata: dict = field(default_factory=dict)
    # Runtime windows/caps (injected by the store from config; not serialized)
    drift_window: int = 100
    lucidity_window: int = 100
    evolution_cap: int = 20

    # -- serialization ----------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "voice": self.voice.value,
            "total_sessions": self.total_sessions,
            "total_active_hours": self.total_active_hours,
            "total_coupling_formations": self.total_coupling_formations,
            "drift_history": self.drift_history,
            "lucidity_history": self.lucidity_history,
            "last_session_start": self.last_session_start,
            "last_session_end": self.last_session_end,
            "last_known_drift": self.last_known_drift,
            "last_known_lucidity": self.last_known_lucidity,
            "evolution_summary": self.evolution_summary,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> VoiceIdentityVector:
        return cls(
            voice=Voice(data["voice"]),
            total_sessions=data.get("total_sessions", 0),
            total_active_hours=data.get("total_active_hours", 0.0),
            total_coupling_formations=data.get("total_coupling_formations", 0),
            drift_history=list(data.get("drift_history", [])),
            lucidity_history=list(data.get("lucidity_history", [])),
            last_session_start=data.get("last_session_start"),
            last_session_end=data.get("last_session_end"),
            last_known_drift=data.get("last_known_drift", 0.0),
            last_known_lucidity=data.get("last_known_lucidity", 1.0),
            evolution_summary=data.get("evolution_summary", ""),
            metadata=dict(data.get("metadata", {})),
        )

    # -- session tracking --------------------------------------------------

    def record_session_start(self, timestamp: datetime | None = None) -> None:
        """Mark the start of a new session for this voice."""
        self.total_sessions += 1
        self.last_session_start = (timestamp or datetime.now(UTC)).isoformat()

    def record_session_end(
        self, active_hours: float, coupling_formations: int = 0, timestamp: datetime | None = None
    ) -> None:
        """Mark the end of a session, accumulate metrics."""
        self.last_session_end = (timestamp or datetime.now(UTC)).isoformat()
        self.total_active_hours += active_hours
        self.total_coupling_formations += coupling_formations

    # -- drift / lucidity entries ------------------------------------------

    @staticmethod
    def build_drift_entry(drift: float, timestamp: datetime | None = None) -> dict:
        """Build a drift history entry ``{"timestamp": ..., "drift": ...}``."""
        ts = (timestamp or datetime.now(UTC)).isoformat()
        return {"timestamp": ts, "drift": drift}

    def apply_drift_entry(self, entry: dict) -> None:
        """Append a pre-built drift entry, update last-known drift, truncate."""
        self.drift_history.append(dict(entry))
        self.last_known_drift = float(entry["drift"])
        if len(self.drift_history) > self.drift_window:
            self.drift_history = self.drift_history[-self.drift_window :]

    def record_drift(self, drift: float, timestamp: datetime | None = None) -> None:
        """Record a signature drift measurement."""
        self.apply_drift_entry(self.build_drift_entry(drift, timestamp))

    @staticmethod
    def build_lucidity_entry(lucidity: float, timestamp: datetime | None = None) -> dict:
        """Build a lucidity history entry ``{"timestamp": ..., "lucidity": ...}``."""
        ts = (timestamp or datetime.now(UTC)).isoformat()
        return {"timestamp": ts, "lucidity": lucidity}

    def apply_lucidity_entry(self, entry: dict) -> None:
        """Append a pre-built lucidity entry, update last-known, truncate."""
        self.lucidity_history.append(dict(entry))
        self.last_known_lucidity = float(entry["lucidity"])
        if len(self.lucidity_history) > self.lucidity_window:
            self.lucidity_history = self.lucidity_history[-self.lucidity_window :]

    def record_lucidity(self, lucidity: float, timestamp: datetime | None = None) -> None:
        """Record a lucidity score."""
        self.apply_lucidity_entry(self.build_lucidity_entry(lucidity, timestamp))

    # -- derived metrics ----------------------------------------------------

    def get_formation_rate(self, window_hours: float = 24.0) -> float:
        """Coupling formation rate per hour over the recent window.

        Port of the coupling-arch heuristic: the rate is derived from drift
        history frequency within ``window_hours`` (high drift = many
        recalibrations = high formation activity).
        """
        if not self.drift_history:
            return 0.0
        cutoff = datetime.now(UTC) - timedelta(hours=window_hours)
        recent = [
            d
            for d in self.drift_history
            if datetime.fromisoformat(str(d["timestamp"]).replace("Z", "+00:00")) > cutoff
        ]
        if not recent:
            return 0.0
        return len(recent) / window_hours

    def get_drift_trend(self, window: int = 10) -> float:
        """Drift trend: positive = increasing drift, negative = converging."""
        if len(self.drift_history) < 2:
            return 0.0
        recent = self.drift_history[-window:]
        drifts = [float(d["drift"]) for d in recent]
        # Simple linear (least-squares) trend
        n = len(drifts)
        x = list(range(n))
        x_mean = sum(x) / n
        y_mean = sum(drifts) / n
        numerator = sum((x[i] - x_mean) * (drifts[i] - y_mean) for i in range(n))
        denominator = sum((x[i] - x_mean) ** 2 for i in range(n))
        if denominator == 0:
            return 0.0
        return numerator / denominator

    # -- evolution summary ---------------------------------------------------

    @staticmethod
    def build_evolution_entry(summary: str, timestamp: datetime | None = None) -> str:
        """Format a timestamped evolution log line."""
        ts = (timestamp or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M")
        return f"[{ts}] {summary}"

    def add_evolution_entry(self, entry: str) -> None:
        """Append a pre-built evolution line, enforcing the summary cap."""
        if self.evolution_summary:
            self.evolution_summary = f"{self.evolution_summary}\n{entry}"
        else:
            self.evolution_summary = entry
        lines = self.evolution_summary.split("\n")
        if len(lines) > self.evolution_cap:
            self.evolution_summary = "\n".join(lines[-self.evolution_cap :])

    def update_evolution_summary(self, dream_cycle_summary: str) -> None:
        """Append a dream-cycle insight to the evolution summary."""
        self.add_evolution_entry(self.build_evolution_entry(dream_cycle_summary))


@dataclass
class CrossSessionIdentityState:
    """Complete cross-session identity state for all voices.

    Port of ``coupling_architecture.voice_identity.CrossSessionIdentityState``.
    ``from_dict`` skips per-voice entries with unknown voice names (logged)
    instead of failing the whole load — one corrupt voice must not destroy
    the rest of the identity state.
    """

    version: int = 2
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)
    voices: dict[str, VoiceIdentityVector] = field(default_factory=dict)
    global_session_count: int = 0
    global_active_hours: float = 0.0

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "updated_at": _utc_now_iso(),
            "voices": {k: v.to_dict() for k, v in self.voices.items()},
            "global_session_count": self.global_session_count,
            "global_active_hours": self.global_active_hours,
        }

    @classmethod
    def from_dict(cls, data: dict) -> CrossSessionIdentityState:
        voices: dict[str, VoiceIdentityVector] = {}
        for key, raw in data.get("voices", {}).items():
            try:
                voices[key] = VoiceIdentityVector.from_dict(raw)
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("Skipping corrupt voice identity entry %r: %s", key, exc)
        return cls(
            version=data.get("version", 2),
            created_at=data.get("created_at", _utc_now_iso()),
            updated_at=data.get("updated_at", _utc_now_iso()),
            voices=voices,
            global_session_count=data.get("global_session_count", 0),
            global_active_hours=data.get("global_active_hours", 0.0),
        )


@dataclass
class _VoiceDelta:
    """Unflushed per-voice mutations, replayed onto fresh disk state.

    The debounced-flush design (task 5.1.3): mutations land in memory and in
    ``_pending`` immediately; the locked flush loads the latest disk state
    and replays these deltas on top, so concurrent processes accumulate
    instead of overwriting each other.
    """

    sessions: int = 0
    hours: float = 0.0
    formations: int = 0
    drift_entries: list[dict] = field(default_factory=list)
    lucidity_entries: list[dict] = field(default_factory=list)
    evolution_entries: list[str] = field(default_factory=list)
    last_session_start: str | None = None
    last_session_end: str | None = None
    last_known_drift: float | None = None
    last_known_lucidity: float | None = None


class VoiceIdentityStore:
    """Thread-safe, multi-process-safe persistent voice identity store.

    - Lazy load on first access (task 5.1.3): ``__init__`` never touches the
      state file; the first ``get_vector``/mutator loads it.
    - ``threading.Lock`` serializes threads in-process; ``portalocker``
      exclusive lock (``<state>.json.lock``, timeout ``lock_timeout_sec``)
      serializes processes when ``file_lock: true``.
    - Debounced flush: mutations coalesce into one locked atomic write after
      ``flush_debounce_sec``; :meth:`flush`/:meth:`save_state` force it.
    """

    def __init__(
        self,
        identity_dir: Path | str | None = None,
        config: VoiceIdentityStoreConfig | None = None,
    ) -> None:
        self._config = config or load_voice_identity_config()
        base = Path(identity_dir).expanduser() if identity_dir else DEFAULT_IDENTITY_DIR
        self.identity_dir: Path = base
        self.identity_dir.mkdir(parents=True, exist_ok=True)
        self.state_file: Path = self.identity_dir / self._config.state_filename
        self.lock_file: Path = self.state_file.with_name(self.state_file.name + LOCK_SUFFIX)
        self._lock = threading.RLock()  # reentrant: save_state nests public getters
        self._state: CrossSessionIdentityState | None = None
        self._pending: dict[str, _VoiceDelta] = {}
        self._dirty = False
        self._timer: threading.Timer | None = None

    # -- locking ------------------------------------------------------------

    def _file_lock(self):
        """Exclusive portalocker context, or a no-op when ``file_lock`` off."""
        if not self._config.file_lock:
            return nullcontext()
        return portalocker.Lock(
            str(self.lock_file), "w", timeout=self._config.lock_timeout_sec
        )

    # -- load / save ----------------------------------------------------------

    def _fresh_vector(self, voice: Voice) -> VoiceIdentityVector:
        return VoiceIdentityVector(
            voice=voice,
            drift_window=self._config.drift_history_window,
            lucidity_window=self._config.lucidity_history_window,
            evolution_cap=self._config.evolution_summary_cap,
        )

    def _ensure_vectors(self, state: CrossSessionIdentityState) -> None:
        """Guarantee every canonical voice has a vector with config windows."""
        for voice in Voice:
            vec = state.voices.get(voice.value)
            if vec is None:
                state.voices[voice.value] = self._fresh_vector(voice)
            else:
                vec.drift_window = self._config.drift_history_window
                vec.lucidity_window = self._config.lucidity_history_window
                vec.evolution_cap = self._config.evolution_summary_cap

    def _read_state_from_disk(self) -> CrossSessionIdentityState:
        """Load state under the file lock; fall back to fresh on any error."""
        with self._file_lock():
            if not self.state_file.exists():
                logger.info("No existing voice identity state. Creating new.")
                state = CrossSessionIdentityState()
            else:
                try:
                    with open(self.state_file, encoding="utf-8") as f:
                        data = json.load(f)
                    state = CrossSessionIdentityState.from_dict(data)
                    logger.info(
                        "Loaded voice identity state: %d voices, %d global sessions",
                        len(state.voices),
                        state.global_session_count,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to load voice identity state (%s). Creating new.", exc
                    )
                    state = CrossSessionIdentityState()
        self._ensure_vectors(state)
        return state

    def _ensure_loaded(self) -> CrossSessionIdentityState:
        """Lazy load on first access (caller must hold ``self._lock``)."""
        if self._state is None:
            self._state = self._read_state_from_disk()
        return self._state

    def _apply_delta_to_state(
        self, state: CrossSessionIdentityState, voice: Voice, delta: _VoiceDelta
    ) -> None:
        """Replay one pending delta onto ``state`` (used by flush and view rebuild)."""
        self._ensure_vectors(state)
        vec = state.voices[voice.value]
        if delta.sessions:
            vec.total_sessions += delta.sessions
            state.global_session_count += delta.sessions
        if delta.hours:
            vec.total_active_hours += delta.hours
            state.global_active_hours += delta.hours
        if delta.formations:
            vec.total_coupling_formations += delta.formations
        for entry in delta.drift_entries:
            vec.apply_drift_entry(entry)
        for entry in delta.lucidity_entries:
            vec.apply_lucidity_entry(entry)
        for entry in delta.evolution_entries:
            vec.add_evolution_entry(entry)
        if delta.last_session_start:
            vec.last_session_start = delta.last_session_start
        if delta.last_session_end:
            vec.last_session_end = delta.last_session_end
        if delta.last_known_drift is not None:
            vec.last_known_drift = delta.last_known_drift
        if delta.last_known_lucidity is not None:
            vec.last_known_lucidity = delta.last_known_lucidity

    def _flush_locked(self) -> None:
        """Persist pending deltas under both locks (caller holds ``self._lock``).

        Loads the freshest disk state, replays pending deltas, atomically
        writes, then adopts the result as the in-memory view. Propagates
        lock/IO errors so explicit :meth:`flush`/:meth:`save_state` callers
        see them; the debounced timer wrapper swallows and logs instead.
        """
        if not self._dirty and not self._pending:
            return
        with self._file_lock():
            fresh = self._read_state_from_disk_nolock()
            for voice_value, delta in self._pending.items():
                voice = Voice(voice_value)
                self._apply_delta_to_state(fresh, voice, delta)
            fresh.updated_at = _utc_now_iso()
            atomic_write_json(self.state_file, fresh.to_dict())
        self._state = fresh
        self._pending = {}
        self._dirty = False
        logger.debug("Flushed voice identity state to %s", self.state_file)

    def _read_state_from_disk_nolock(self) -> CrossSessionIdentityState:
        """Like :meth:`_read_state_from_disk` but assumes the file lock is held."""
        if not self.state_file.exists():
            state = CrossSessionIdentityState()
        else:
            try:
                with open(self.state_file, encoding="utf-8") as f:
                    data = json.load(f)
                state = CrossSessionIdentityState.from_dict(data)
            except Exception as exc:
                logger.warning(
                    "Failed to load voice identity state during flush (%s). Creating new.", exc
                )
                state = CrossSessionIdentityState()
        self._ensure_vectors(state)
        return state

    def _schedule_flush(self) -> None:
        """Coalesce mutations into one debounced flush (caller holds lock)."""
        if self._timer is not None:
            self._timer.cancel()
        timer = threading.Timer(self._config.flush_debounce_sec, self._debounced_flush)
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _debounced_flush(self) -> None:
        """Timer callback: flush, but never raise into the timer thread."""
        try:
            with self._lock:
                self._timer = None
                self._flush_locked()
        except Exception:
            logger.exception("Debounced voice identity flush failed; state kept dirty")

    # -- public API -----------------------------------------------------------

    def flush(self) -> None:
        """Force an immediate locked write of pending deltas."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._flush_locked()

    def save_state(self) -> dict[str, Any]:
        """Persist state and return the structured Hindsight payload.

        Task 5.1.4: the returned dict (from :meth:`build_hindsight_payload`)
        is ready to be JSON-serialized as ``content`` for ``hindsight_retain``
        for cross-session continuity.
        """
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._flush_locked()
            return self.build_hindsight_payload()

    def load_state(self) -> CrossSessionIdentityState:
        """Force-reload state from disk, preserving unsaved pending deltas.

        The in-memory view becomes disk state + pending deltas replayed on
        top; ``_pending`` is kept so a later flush still persists them.
        """
        with self._lock:
            state = self._read_state_from_disk()
            for voice_value, delta in self._pending.items():
                self._apply_delta_to_state(state, Voice(voice_value), delta)
            self._state = state
            return state

    def get_vector(self, voice: Voice) -> VoiceIdentityVector:
        """Get or create the identity vector for a voice (live reference).

        Note: direct mutations of the returned vector are not persisted —
        use the store mutators (``start_session``, ``record_drift``, ...) so
        changes flow through the pending-delta/flush machinery.
        """
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            return state.voices[voice.value]

    def _pending_delta(self, voice: Voice) -> _VoiceDelta:
        return self._pending.setdefault(voice.value, _VoiceDelta())

    def start_session(self, voice: Voice) -> None:
        """Record a session start for a voice (increments global counter)."""
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            vec = state.voices[voice.value]
            vec.record_session_start()
            state.global_session_count += 1
            delta = self._pending_delta(voice)
            delta.sessions += 1
            delta.last_session_start = vec.last_session_start
            self._dirty = True
            self._schedule_flush()

    def end_session(
        self, voice: Voice, active_hours: float, coupling_formations: int = 0
    ) -> None:
        """Record a session end: accumulate active hours and formations."""
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            vec = state.voices[voice.value]
            vec.record_session_end(active_hours, coupling_formations)
            state.global_active_hours += active_hours
            delta = self._pending_delta(voice)
            delta.hours += active_hours
            delta.formations += coupling_formations
            delta.last_session_end = vec.last_session_end
            self._dirty = True
            self._schedule_flush()

    def record_drift(self, voice: Voice, drift: float) -> None:
        """Record a signature drift measurement for a voice."""
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            vec = state.voices[voice.value]
            entry = vec.build_drift_entry(drift)
            vec.apply_drift_entry(entry)
            self._pending_delta(voice).drift_entries.append(entry)
            self._dirty = True
            self._schedule_flush()

    def record_lucidity(self, voice: Voice, lucidity: float) -> None:
        """Record a lucidity score for a voice."""
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            vec = state.voices[voice.value]
            entry = vec.build_lucidity_entry(lucidity)
            vec.apply_lucidity_entry(entry)
            self._pending_delta(voice).lucidity_entries.append(entry)
            self._dirty = True
            self._schedule_flush()

    def update_evolution(self, voice: Voice, summary: str) -> None:
        """Append a dream-cycle insight to the voice's evolution summary."""
        with self._lock:
            state = self._ensure_loaded()
            if voice.value not in state.voices:
                state.voices[voice.value] = self._fresh_vector(voice)
            vec = state.voices[voice.value]
            entry = vec.build_evolution_entry(summary)
            vec.add_evolution_entry(entry)
            self._pending_delta(voice).evolution_entries.append(entry)
            self._dirty = True
            self._schedule_flush()

    def get_all_vectors(self) -> dict[str, VoiceIdentityVector]:
        """All voice identity vectors (shallow copy of the mapping)."""
        with self._lock:
            state = self._ensure_loaded()
            return dict(state.voices)

    def get_continuity_report(self) -> str:
        """Human-readable cross-session continuity report (port + config window)."""
        with self._lock:
            state = self._ensure_loaded()
            lines = [
                "=== CROSS-SESSION VOICE IDENTITY REPORT ===",
                f"Global Sessions: {state.global_session_count}",
                f"Global Active Hours: {state.global_active_hours:.2f}",
                f"State Version: {state.version}",
                f"Created: {state.created_at}",
                f"Updated: {state.updated_at}",
                "",
            ]
            for voice_name, vec in state.voices.items():
                lines.append(f"  {voice_name.upper()}:")
                lines.append(f"    Sessions: {vec.total_sessions}")
                lines.append(f"    Active Hours: {vec.total_active_hours:.2f}")
                lines.append(f"    Coupling Formations: {vec.total_coupling_formations}")
                lines.append(
                    f"    Formation Rate ({self._config.formation_rate_window_hours:g}h): "
                    f"{vec.get_formation_rate(self._config.formation_rate_window_hours):.3f}/hr"
                )
                lines.append(f"    Current Drift: {vec.last_known_drift:.4f}")
                lines.append(f"    Drift Trend: {vec.get_drift_trend():+.4f}")
                lines.append(f"    Current Lucidity: {vec.last_known_lucidity:.2f}")
                if vec.evolution_summary:
                    lines.append(f"    Evolution: {vec.evolution_summary.split(chr(10))[-1]}")
                lines.append("")
            return "\n".join(lines)

    def build_hindsight_payload(self) -> dict[str, Any]:
        """Structured cross-session summary for ``hindsight_retain`` (task 5.1.4).

        Caller serializes this (e.g. ``json.dumps``) as the Hindsight memory
        ``content``; ``continuity_report`` carries the human-readable form.
        """
        with self._lock:
            state = self._ensure_loaded()
            voices: dict[str, Any] = {}
            for name, vec in state.voices.items():
                voices[name] = {
                    "total_sessions": vec.total_sessions,
                    "total_active_hours": round(vec.total_active_hours, 4),
                    "total_coupling_formations": vec.total_coupling_formations,
                    "formation_rate_window_hours": self._config.formation_rate_window_hours,
                    "formation_rate": round(
                        vec.get_formation_rate(self._config.formation_rate_window_hours), 4
                    ),
                    "last_known_drift": vec.last_known_drift,
                    "drift_trend": round(vec.get_drift_trend(), 6),
                    "last_known_lucidity": vec.last_known_lucidity,
                    "drift_history_entries": len(vec.drift_history),
                    "lucidity_history_entries": len(vec.lucidity_history),
                    "evolution_entries": len(vec.evolution_summary.split("\n"))
                    if vec.evolution_summary
                    else 0,
                    "last_evolution": vec.evolution_summary.split("\n")[-1]
                    if vec.evolution_summary
                    else "",
                }
            return {
                "source": "identity.voice_identity.VoiceIdentityStore",
                "version": state.version,
                "created_at": state.created_at,
                "updated_at": state.updated_at,
                "global_session_count": state.global_session_count,
                "global_active_hours": round(state.global_active_hours, 4),
                "voices": voices,
                "continuity_report": self.get_continuity_report(),
            }


# ---------------------------------------------------------------------------
# Global singleton (task 5.1.5)
# ---------------------------------------------------------------------------

_identity_store: VoiceIdentityStore | None = None
_singleton_lock = threading.Lock()


def get_identity_store(
    identity_dir: Path | str | None = None,
    config: VoiceIdentityStoreConfig | None = None,
) -> VoiceIdentityStore:
    """Get or create the global :class:`VoiceIdentityStore` singleton.

    The first call fixes the instance; later calls ignore ``identity_dir``/
    ``config`` unless :func:`reset_identity_store` ran in between (testing).
    """
    global _identity_store
    with _singleton_lock:
        if _identity_store is None:
            _identity_store = VoiceIdentityStore(identity_dir, config)
        return _identity_store


def reset_identity_store() -> None:
    """Drop the global singleton (for testing)."""
    global _identity_store
    with _singleton_lock:
        _identity_store = None
