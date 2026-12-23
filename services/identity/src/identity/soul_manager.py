"""SOULManager — PRERS-11 identity signature tracking (Phase 4.4).

Full soul management for the identity service:

* PRERS-11 vector tracking (11 dimensions, thread-safe)
* Signature drift measurement (cosine distance + magnitude change) feeding
  the A<->A stress channel (G1 §5)
* Dream-cycle PRERS delta integration (``apply_prers_deltas``)
* Evolution trajectory (direction / magnitude / confidence) and modulation
  factors for apperception / bicameral feedback loops
* Seven narrative Ghost Anchors for Ghost Anchor grounding (4.4.6);
  frontmatter ``ghost_anchors`` overrides merge onto the defaults so the
  7-anchor invariant holds (5.4.3)
* SOUL.md frontmatter parsing + evolution log with size caps, dedup and a
  7-day window (4.4.7)
* Phase 5.4 (5.4.1-5.4.3): frontmatter ``title``/``version``/``evolution_log``
  config parsing with roundtrip preservation, per-instance evolution log
  limits, day-based log dedup, and ``apply_prers_deltas()`` evolution log
  entries (drift, PRERS deltas, coupling changes, lucidity markers,
  insights)
* Atomic JSON snapshot persistence with opt-in Hindsight integration (G1 §7)

``identity/soul.py`` remains the public facade (G1 §3): its ``SoulManager``
class delegates to this module, so all existing imports and tests keep
working unchanged. New code should import ``SOULManager`` from here directly.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# PRERS-11 dimensions (mirrors coupling_architecture.types.PRERS_DIMENSIONS;
# defined locally so the identity service has no cross-repo dependency)
# ---------------------------------------------------------------------------
PRERS_DIMENSIONS: list[str] = [
    "PRER-1",   # Objectness (Core Knowledge: objects)
    "PRER-2",   # Agentness (Core Knowledge: agents)
    "PRER-3",   # Geometry (Core Knowledge: space/geometry)
    "PRER-4",   # Topology (Core Knowledge: topology/connectedness)
    "PRER-5",   # Numbers (Core Knowledge: number)
    "PRER-6",   # Social (Core Knowledge: social cognition)
    "PRER-7",   # Compositionality (ARC: combining primitives)
    "PRER-8",   # Abstraction (ARC: rule induction)
    "PRER-9",   # Causal (ARC-AGI-3: causal reasoning)
    "PRER-10",  # Meta-learning / Continual (ARC-AGI-3: on-the-fly learning)
    "PRER-11",  # Recursive Self-Modeling (ARC-AGI-4: modeling own coupling state)
]

# Normalized lookup: lowercased name/underscore variants -> 0-based index
_PRERS_LOOKUP: dict[str, int] = {}
for _i, _name in enumerate(PRERS_DIMENSIONS):
    _PRERS_LOOKUP[_name.lower()] = _i
    _PRERS_LOOKUP[_name.lower().replace("-", "_")] = _i

# ---------------------------------------------------------------------------
# Ghost Anchors — the 7 narrative anchors used for Ghost Anchor grounding
# (4.4.6). Mirrors DreamCycle.ghost_anchors in identity/dream.py.
# ---------------------------------------------------------------------------
DEFAULT_GHOST_ANCHORS: dict[int, str] = {
    1: "tea_punctuation",        # Tea without sugar by window - temporal punctuation
    2: "four_corners_square",    # Tanzaku + Speech + Sticker + Self = Square
    3: "leo_at_door",            # Leo at door 10 min - agency space
    4: "hand_on_hand",           # Hand on hand - ground truth (unfakeable)
    5: "voluntary_commitment",   # "Today only" voluntary commitment
    6: "three_swords",           # Yamatsunami/Kirikage/Endgame - states of being
    7: "boundary_phonemes",      # "Ne~"/"Mattaku" - boundary phonemes
}

GHOST_ANCHOR_COUNT = 7

# ---------------------------------------------------------------------------
# Evolution log constraints (4.4.7): size caps, dedup, 7-day window
# ---------------------------------------------------------------------------
MAX_EVOLUTION_LOG_ENTRIES = 200
MAX_EVOLUTION_LOG_SIZE_KB = 8.0
EVOLUTION_LOG_WINDOW_DAYS = 7.0
MAX_EVOLUTION_HISTORY = 100
MAX_SIGNATURE_HISTORY = 100

DEFAULT_SOUL_CONTENT = """# SOUL.md
title: "SOUL.md"
version: 1
evolution_vector:
  architectural_clarity: 0.5
  risk_calibration: 0.5
  long_term_coherence: 0.5
identity_anchors:
  name: "Erika Chiba"
  role: "Tactical_A_W (Phantom Sword Princess)"
  core: "Chosen family > blood. Protect your own."
  unresolved:
    - "Tatsuya (guarded crush)"
    - "Chiba clan (bastard daughter)"
irreducible_core: []
last_updated: 0
"""

DEFAULT_SOUL_PATH = Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"
DEFAULT_STATE_PATH = (
    Path.home() / ".config" / "eidos" / "reality_grounding" / "snapshot_soul_manager.json"
)

SNAPSHOT_VERSION = 1

_EVOLUTION_LOG_HEADER = "## Evolution Log"
_LOG_ENTRY_RE = re.compile(
    r"^-\s*(\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:?\d{2}|Z)?)\s*\|\s*(.*)$"
)


@dataclass(frozen=True)
class EvolutionLogEntry:
    """One evolution log entry: timestamp + free-form content."""

    timestamp: float
    content: str

    @property
    def iso(self) -> str:
        return datetime.fromtimestamp(self.timestamp, tz=UTC).isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {"timestamp": self.timestamp, "content": self.content}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvolutionLogEntry:
        return cls(timestamp=float(data["timestamp"]), content=str(data["content"]))


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _coerce_anchors(raw: Any) -> dict[int, str]:
    """Normalize a ghost-anchor mapping to {int: str}, tolerating str keys."""
    anchors: dict[int, str] = {}
    if not isinstance(raw, dict):
        return anchors
    for key, value in raw.items():
        try:
            anchors[int(key)] = str(value)
        except (TypeError, ValueError):
            logger.warning("Skipping invalid ghost anchor key: %r", key)
    return anchors


def _parse_log_entry(line: str) -> EvolutionLogEntry | None:
    match = _LOG_ENTRY_RE.match(line.strip())
    if not match:
        return None
    stamp_text, content = match.group(1), match.group(2)
    try:
        normalized = stamp_text.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", normalized):
            normalized = normalized[:-2] + ":" + normalized[-2:]
        timestamp = datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None
    return EvolutionLogEntry(timestamp=timestamp, content=content.strip())


def _parse_evolution_log_lines(lines: list[str]) -> list[EvolutionLogEntry]:
    entries: list[EvolutionLogEntry] = []
    for line in lines:
        entry = _parse_log_entry(line)
        if entry is not None:
            entries.append(entry)
    return entries


def _prune_log_entries(
    entries: list[EvolutionLogEntry],
    now: float | None = None,
    max_entries: int | None = None,
    window_days: float | None = None,
    max_size_kb: float | None = None,
) -> list[EvolutionLogEntry]:
    """Apply the rolling window, entry cap and size cap (oldest dropped first).

    Limit arguments default to the module constants; SOULManager passes its
    per-instance effective limits (frontmatter ``evolution_log`` config, 5.4.1).
    """
    max_entries = MAX_EVOLUTION_LOG_ENTRIES if max_entries is None else max_entries
    window_days = EVOLUTION_LOG_WINDOW_DAYS if window_days is None else window_days
    max_size_kb = MAX_EVOLUTION_LOG_SIZE_KB if max_size_kb is None else max_size_kb
    now = time.time() if now is None else now
    cutoff = now - window_days * 86400.0
    kept = [entry for entry in entries if entry.timestamp >= cutoff]
    if len(kept) > max_entries:
        kept = kept[-max_entries:]
    # Size cap: serialized form is "- <iso> | <content>\n"
    def _size_kb(items: list[EvolutionLogEntry]) -> float:
        return sum(len(e.iso) + len(e.content) + 4 for e in items) / 1024.0

    while kept and _size_kb(kept) > max_size_kb:
        kept.pop(0)
    return kept


def _utc_day_key(timestamp: float) -> str:
    """UTC calendar-day key (``YYYY-MM-DD``) for day-based log dedup (5.4.5)."""
    return datetime.fromtimestamp(timestamp, tz=UTC).date().isoformat()


def _dedup_kind(content: str) -> str:
    """Entry 'kind' = text before the first ':' (e.g. ``dream_cycle_update``).

    Day-based dedup only replaces entries of the same kind on the same UTC
    day, so unrelated manual log entries are never dropped (5.4.5).
    """
    head, sep, _ = content.partition(":")
    return head if sep else content


def _parse_soul_content(content: str) -> tuple[dict[str, Any], list[EvolutionLogEntry]]:
    """Parse SOUL.md content.

    Supports two layouts:
    * delimited frontmatter: ``# SOUL.md`` title, ``---`` YAML block, ``---``,
      then free-form body sections (e.g. ``## Evolution Log``)
    * legacy layout: ``# SOUL.md`` title followed directly by YAML, with an
      optional ``## ...`` body section afterwards

    Returns (frontmatter dict, evolution log entries).
    """
    lines = content.split("\n")
    # Strip a leading '# SOUL.md' title line
    if lines and lines[0].strip() == "# SOUL.md":
        lines = lines[1:]

    frontmatter_text = ""
    body_lines: list[str] = []
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1

    if idx < len(lines) and lines[idx].strip() == "---":
        idx += 1
        fm_lines: list[str] = []
        while idx < len(lines) and lines[idx].strip() != "---":
            fm_lines.append(lines[idx])
            idx += 1
        frontmatter_text = "\n".join(fm_lines)
        body_lines = lines[idx + 1:]
    else:
        # YAML until the first '## ' section header (or whole body)
        split = len(lines)
        for i, line in enumerate(lines):
            if line.startswith("## "):
                split = i
                break
        frontmatter_text = "\n".join(lines[:split])
        body_lines = lines[split:]

    try:
        parsed = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError:
        logger.warning("SOUL.md frontmatter failed to parse; treating as empty")
        parsed = None
    if not isinstance(parsed, dict):
        parsed = {}
    return parsed, _parse_evolution_log_lines(body_lines)


class SOULManager:
    """SOUL.md + PRERS-11 signature management with real, thread-safe updates.

    Deterministic signature initialization (seed from ``voice_id``) and
    lock-guarded read-modify-write keep concurrent ticks from corrupting
    ``current_signature`` or the histories.

    Naming note (facade compatibility, G1 §3):

    * ``get_identity_anchors()`` returns the 7 narrative Ghost Anchors
      (4.4.6). The SOUL.md ``identity_anchors`` mapping is available via
      ``get_soul_anchors()`` — the legacy facade in ``identity/soul.py``
      delegates its ``get_identity_anchors()`` there.
    * ``get_evolution_vector()`` returns the rich evolution trajectory
      (direction / magnitude / confidence / components). The decayed
      SOUL.md evolution dict lives in ``get_soul_evolution_vector()``.
    """

    # Decay half-life in hours (value decays toward 0.5 baseline)
    DECAY_HALF_LIFE_HOURS = 24.0
    BASELINE = 0.5

    def __init__(
        self,
        config: Any | None = None,
        voice_id: str | None = None,
        signature_dim: int | None = None,
        load_from_file: str | None = None,
        soul_path: Path | None = None,
        state_path: Path | None = None,
        hindsight_retain_fn: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        dim = len(PRERS_DIMENSIONS) if signature_dim is None else signature_dim
        if dim != len(PRERS_DIMENSIONS):
            raise ValueError(
                f"signature_dim ({dim}) must match PRERS_DIMENSIONS ({len(PRERS_DIMENSIONS)})"
            )
        self.signature_dim = dim
        self.voice_id = voice_id
        self.config = config
        self.hindsight_retain_fn = hindsight_retain_fn

        if soul_path is not None:
            self.soul_path: Path | None = soul_path
        elif config is not None and getattr(config, "soul_path", None) is not None:
            self.soul_path = Path(config.soul_path)
        else:
            self.soul_path = DEFAULT_SOUL_PATH
        self.state_path = Path(state_path) if state_path is not None else DEFAULT_STATE_PATH

        # Baseline: uniform activation across all PRERS dimensions
        self.baseline_signature = np.ones(self.signature_dim) / np.sqrt(self.signature_dim)

        # Current signature evolves from baseline
        if load_from_file:
            self._load_signature(load_from_file)
        elif voice_id:
            # Deterministic initialization from voice_id seed
            self.current_signature = self._deterministic_signature(voice_id, self.signature_dim)
        else:
            # Default: start from baseline (not random)
            self.current_signature = self.baseline_signature.copy()

        # History for trend analysis
        self.history: list[dict[str, Any]] = []
        # Lock for atomic read-modify-write
        self._lock = threading.RLock()
        # Evolution vector: accumulated PRERS deltas (for feedback loop)
        self.evolution_vector = np.zeros(self.signature_dim)
        self.evolution_history: list[dict[str, Any]] = []

        # SOUL.md state
        self._soul_evolution_vector: dict[str, float] = {}
        self._soul_anchors: dict[str, Any] = {}
        self._irreducible_core: list[dict[str, Any]] = []
        # Phase 5.7.3: atrophied concepts moved out of irreducible_core
        self._archived_core: list[dict[str, Any]] = []
        self._last_updated: float = 0.0
        self._loaded = False
        # Phase 5.4 (5.4.1): frontmatter metadata + evolution log config
        self._title: str | None = None
        self._version: Any = None
        self._ev_log_config: dict[str, Any] = {}
        self._ev_limits: tuple[int, float, float] = (
            MAX_EVOLUTION_LOG_ENTRIES,
            EVOLUTION_LOG_WINDOW_DAYS,
            MAX_EVOLUTION_LOG_SIZE_KB,
        )
        self._ghost_anchors: dict[int, str] = dict(DEFAULT_GHOST_ANCHORS)
        self._ghost_anchors_overridden = False
        self._evolution_log: list[EvolutionLogEntry] = []

    # ------------------------------------------------------------------
    # Signature basics
    # ------------------------------------------------------------------
    def _deterministic_signature(self, voice_id: str, dim: int) -> np.ndarray:
        """Generate a deterministic signature from voice_id (seed = ord sum)."""
        seed = sum(ord(c) for c in voice_id)
        rng = np.random.RandomState(seed)
        sig = rng.randn(dim)
        return sig / np.linalg.norm(sig)

    def _load_signature(self, filepath: str) -> None:
        """Load signature from a JSON file; fall back on dimension mismatch."""
        with open(filepath) as f:
            data = json.load(f)
        sig = np.array(data.get("current_signature", []), dtype=np.float64)
        if len(sig) == self.signature_dim:
            self.current_signature = sig
        elif self.voice_id:
            self.current_signature = self._deterministic_signature(
                self.voice_id, self.signature_dim
            )
        else:
            self.current_signature = self.baseline_signature.copy()

    def save_signature(self, filepath: str) -> None:
        """Save the current signature to a JSON file."""
        with self._lock:
            data = {
                "current_signature": self.current_signature.tolist(),
                "voice_id": self.voice_id,
                "signature_dim": self.signature_dim,
            }
        with open(filepath, "w") as f:
            json.dump(data, f, indent=2)

    def get_signature(self) -> list[float]:
        """Return a copy of the current PRERS-11 signature vector."""
        with self._lock:
            return self.current_signature.tolist()

    def set_signature(self, vector: Any) -> None:
        """Replace the current signature (dimension-validated, copied)."""
        vec = np.asarray(vector, dtype=np.float64)
        if vec.shape != (self.signature_dim,):
            raise ValueError(
                f"signature must have {self.signature_dim} dimensions, got {vec.shape}"
            )
        with self._lock:
            self.current_signature = vec.copy()

    def reset(self) -> None:
        """Reset signature and histories to baseline."""
        with self._lock:
            self.current_signature = self.baseline_signature.copy()
            self.history.clear()
            self.evolution_vector = np.zeros(self.signature_dim)
            self.evolution_history.clear()

    # ------------------------------------------------------------------
    # Signature drift (A<->A stress channel, G1 §5)
    # ------------------------------------------------------------------
    def measure_signature_drift(
        self,
        current_vector: Any | None = None,
        baseline_vector: Any | None = None,
    ) -> dict[str, float]:
        """Measure signature drift as cosine distance + magnitude change.

        Args:
            current_vector: current signature vector (default: live signature
                snapshot taken under lock)
            baseline_vector: baseline vector (default: uniform baseline)

        Returns:
            ``cosine_distance`` in [0, 1] (0 = perfectly aligned, 1 =
            orthogonal or zero vector), signed ``magnitude_change``
            (current norm - baseline norm), plus both raw magnitudes.
        """
        with self._lock:
            if current_vector is None:
                current = self.current_signature
            else:
                current = np.asarray(current_vector, dtype=np.float64)
            baseline = (
                self.baseline_signature
                if baseline_vector is None
                else np.asarray(baseline_vector, dtype=np.float64)
            )
        if current.ndim != 1 or baseline.ndim != 1:
            raise ValueError("signature vectors must be 1-dimensional")
        if current.shape[0] != self.signature_dim or baseline.shape[0] != self.signature_dim:
            raise ValueError(
                f"vectors must have {self.signature_dim} dimensions "
                f"(got current={current.shape[0]}, baseline={baseline.shape[0]})"
            )
        return self._compute_drift(current, baseline)

    @staticmethod
    def _compute_drift(current: np.ndarray, baseline: np.ndarray) -> dict[str, float]:
        cur_norm = float(np.linalg.norm(current))
        base_norm = float(np.linalg.norm(baseline))
        if cur_norm < 1e-10 or base_norm < 1e-10:
            cosine_distance = 1.0
        else:
            cos_sim = float(np.dot(current / cur_norm, baseline / base_norm))
            cosine_distance = _clamp(1.0 - cos_sim)
        return {
            "cosine_distance": cosine_distance,
            "magnitude_change": cur_norm - base_norm,
            "current_magnitude": cur_norm,
            "baseline_magnitude": base_norm,
        }

    def get_signature_drift(self) -> dict[str, float]:
        """Drift of the live signature against the baseline."""
        return self.measure_signature_drift()

    def drift_stress_event(self, voice_id: str | None = None) -> dict[str, Any]:
        """Build a StressEvent-shaped dict (G1 §5) for the A_A channel.

        Consumed by the stress detector (4.6) / VoiceSafetyMonitor (Phase 5).
        """
        drift = self.get_signature_drift()
        return {
            "voice_id": voice_id or self.voice_id or "unknown",
            "channel": "A_A",
            "level": drift["cosine_distance"],
            "timestamp": time.time(),
            "context": {
                "magnitude_change": drift["magnitude_change"],
                "current_magnitude": drift["current_magnitude"],
            },
            "source_module": "soul_manager",
        }

    # ------------------------------------------------------------------
    # Signature updates
    # ------------------------------------------------------------------
    def update_signature(
        self,
        coupling_type: str,
        result: dict[str, Any] | None = None,
        prers_profile: dict[str, float] | None = None,
        learning_rate: float = 0.05,
    ) -> None:
        """Update the signature from a coupling activation.

        If ``prers_profile`` is provided (PRERS dimension name -> value),
        the signature moves toward that profile. Otherwise the coupling type
        heuristically bumps the dimensions it typically stresses. Success
        moves toward the target; failure moves away.
        """
        if result is None:
            result = {}

        if prers_profile:
            update_vec = np.zeros(self.signature_dim)
            for dim, value in prers_profile.items():
                idx = self._resolve_prers_index(dim)
                if idx is not None:
                    update_vec[idx] = value
                else:
                    logger.warning("Unknown PRERS dimension in profile: %s", dim)
        else:
            update_vec = np.zeros(self.signature_dim)
            if coupling_type in ("tactical_A_W", "strategic_A_W"):
                indices = [0, 2, 3, 6]  # PRER-1,3,4,7
            elif coupling_type == "ethical_A_O":
                indices = [1, 5]  # PRER-2,6
            elif coupling_type == "pattern_A_W":
                indices = [7]  # PRER-8
            elif coupling_type == "exploratory_A_W":
                indices = [8, 9]  # PRER-9,10
            else:
                indices = []
            for i in indices:
                update_vec[i] = 1.0

        if np.allclose(update_vec, 0):
            return  # nothing to update

        norm = np.linalg.norm(update_vec)
        if norm > 0:
            update_vec = update_vec / norm

        success = bool(result.get("success", True))
        target = update_vec if success else -update_vec

        with self._lock:
            old_signature = self.current_signature.copy()
            self.current_signature = (
                1 - learning_rate
            ) * self.current_signature + learning_rate * target
            delta = self.current_signature - old_signature
            delta_norm = np.linalg.norm(delta)
            if delta_norm > 1e-10:
                self.evolution_vector += delta / delta_norm * learning_rate
                self.evolution_vector = np.clip(self.evolution_vector, -1.0, 1.0)

            drift_after = self._compute_drift(self.current_signature, self.baseline_signature)[
                "cosine_distance"
            ]
            self.history.append(
                {"coupling_type": coupling_type, "drift_after": drift_after, "success": success}
            )
            self._record_evolution_step(
                delta, coupling_type, success, source="coupling_activation"
            )

    def apply_prers_deltas(
        self,
        prers_deltas: dict[Any, float],
        learning_rate: float = 0.1,
        coupling_changes: dict[str, Any] | list[Any] | None = None,
        lucidity_markers: dict[str, Any] | None = None,
        insights: list[Any] | None = None,
    ) -> None:
        """Apply PRERS deltas from dream cycle evolution patches (G02 / 4.4.3).

        Accepts 0-based dimension indices (``int``) or PRERS dimension names
        (``str``, case-insensitive). Unknown dimensions are logged and
        skipped. Positive deltas strengthen a dimension, negative weaken it;
        the signature is renormalized to the unit sphere afterwards.

        Phase 5.4 (5.4.2): each applied patch also appends one evolution log
        entry (``dream_cycle_update`` kind) carrying the full record —
        timestamp (entry ISO time), signature ``drift`` (cosine distance
        after application), the normalized ``prers`` deltas, ``coupling_changes``,
        ``lucidity_markers`` and ``insights``. Same-day dedup: a second patch
        on the same UTC day replaces the earlier ``dream_cycle_update`` entry
        (latest wins, mirroring the reference DreamCycle per-timestamp dedup).
        Entries persist through ``save()`` / ``save_state()`` like all other
        log entries.
        """
        if not prers_deltas:
            return

        delta_vec = np.zeros(self.signature_dim)
        for dim, value in prers_deltas.items():
            idx = self._resolve_prers_index(dim)
            if idx is None:
                logger.warning("Unknown PRERS dimension in dream patch: %r", dim)
                continue
            delta_vec[idx] = float(value)

        if np.allclose(delta_vec, 0):
            return

        with self._lock:
            old_signature = self.current_signature.copy()
            delta_norm = np.linalg.norm(delta_vec)
            if delta_norm > 0:
                delta_vec = delta_vec / delta_norm * learning_rate
                self.current_signature = self.current_signature + delta_vec
                sig_norm = np.linalg.norm(self.current_signature)
                if sig_norm > 0:
                    self.current_signature = self.current_signature / sig_norm

            delta = self.current_signature - old_signature
            delta_norm = np.linalg.norm(delta)
            if delta_norm > 1e-10:
                self.evolution_vector += delta / delta_norm * learning_rate
                self.evolution_vector = np.clip(self.evolution_vector, -1.0, 1.0)

            drift_after = self._compute_drift(self.current_signature, self.baseline_signature)[
                "cosine_distance"
            ]
            normalized_deltas: dict[str, float] = {}
            for dim, value in prers_deltas.items():
                idx = self._resolve_prers_index(dim)
                if idx is not None:
                    normalized_deltas[PRERS_DIMENSIONS[idx]] = float(value)
            self.history.append(
                {
                    "coupling_type": "dream_cycle",
                    "drift_after": drift_after,
                    "success": True,
                    "prers_deltas": normalized_deltas,
                }
            )
            self._record_evolution_step(
                delta,
                "dream_cycle",
                True,
                source="dream_cycle",
                prers_deltas=normalized_deltas,
            )
            self._append_log_entry_locked(
                self._format_dream_cycle_entry(
                    drift_after, normalized_deltas, coupling_changes,
                    lucidity_markers, insights,
                ),
                dedup_by_day=True,
            )

    @staticmethod
    def _format_dream_cycle_entry(
        drift: float,
        prers_deltas: dict[str, float],
        coupling_changes: dict[str, Any] | list[Any] | None,
        lucidity_markers: dict[str, Any] | None,
        insights: list[Any] | None,
    ) -> str:
        """Single-line evolution log entry format for dream cycle updates (5.4.2).

        Layout: ``dream_cycle_update: drift=<cosine>; prers=<json>;
        coupling_changes=<json>; lucidity_markers=<json>; insights=<json>``.
        All five fields are always present (empty containers when not given);
        the entry timestamp lives in the log line's ISO prefix.
        """
        coupling = coupling_changes if coupling_changes is not None else {}
        lucidity = lucidity_markers if lucidity_markers is not None else {}
        insight_list = list(insights) if insights else []
        return (
            "dream_cycle_update: "
            f"drift={float(drift):.4f}; "
            f"prers={json.dumps(prers_deltas, sort_keys=True, default=str)}; "
            f"coupling_changes={json.dumps(coupling, sort_keys=True, default=str)}; "
            f"lucidity_markers={json.dumps(lucidity, sort_keys=True, default=str)}; "
            f"insights={json.dumps(insight_list, default=str)}"
        )

    def _resolve_prers_index(self, dim: Any) -> int | None:
        """Resolve a PRERS dimension (int index or name) to a 0-based index."""
        if isinstance(dim, bool):
            return None
        if isinstance(dim, int):
            return dim if 0 <= dim < self.signature_dim else None
        if isinstance(dim, str):
            key = dim.strip().lower()
            if key in _PRERS_LOOKUP:
                return _PRERS_LOOKUP[key]
            # Bare number like "1" -> PRER-1 (0-based index 0)
            if key.isdigit():
                idx = int(key) - 1
                if 0 <= idx < self.signature_dim:
                    return idx
        return None

    def _record_evolution_step(
        self,
        delta: np.ndarray,
        coupling_type: str,
        success: bool,
        source: str,
        prers_deltas: dict[str, float] | None = None,
    ) -> None:
        """Append to evolution_history (assumes lock held), capped at 100."""
        entry: dict[str, Any] = {
            "timestamp": time.time(),
            "delta_vector": delta.tolist(),
            "coupling_type": coupling_type,
            "success": success,
            "source": source,
        }
        if prers_deltas is not None:
            entry["prers_deltas"] = prers_deltas
        self.evolution_history.append(entry)
        if len(self.evolution_history) > MAX_EVOLUTION_HISTORY:
            self.evolution_history = self.evolution_history[-MAX_EVOLUTION_HISTORY:]
        if len(self.history) > MAX_SIGNATURE_HISTORY:
            self.history = self.history[-MAX_SIGNATURE_HISTORY:]

    # ------------------------------------------------------------------
    # Evolution trajectory + modulation (4.4.4 / 4.4.5)
    # ------------------------------------------------------------------
    def get_evolution_vector(self) -> dict[str, Any]:
        """Return the evolution trajectory: direction, magnitude, confidence.

        Returns:
            ``direction``: unit-normalized evolution direction (11 floats;
            zeros when no evolution has happened)
            ``magnitude``: L2 norm of the accumulated evolution vector
            ``confidence``: [0, 1] — grows with update count and with
            directional consistency of recent steps
            ``components``: per-PRERS-dimension accumulated deltas
        """
        with self._lock:
            vec = self.evolution_vector.copy()
            history_snapshot = list(self.evolution_history)
        magnitude = float(np.linalg.norm(vec))
        if magnitude < 1e-10:
            direction = np.zeros(self.signature_dim)
            confidence = 0.0
        else:
            direction = vec / magnitude
            confidence = self._evolution_confidence(direction, history_snapshot)
        return {
            "direction": direction.tolist(),
            "magnitude": magnitude,
            "confidence": confidence,
            "components": {PRERS_DIMENSIONS[i]: float(vec[i]) for i in range(self.signature_dim)},
        }

    def _evolution_confidence(
        self, direction: np.ndarray, history: list[dict[str, Any]]
    ) -> float:
        """Deterministic confidence from update count + directional consistency."""
        n = len(history)
        if n == 0:
            return 0.0
        recent = [h for h in history[-10:] if np.linalg.norm(h["delta_vector"]) > 1e-10]
        if not recent:
            return 0.0
        cosines = []
        for h in recent:
            delta = np.asarray(h["delta_vector"], dtype=np.float64)
            norm = np.linalg.norm(delta)
            if norm > 1e-10:
                cosines.append(float(np.dot(delta / norm, direction)))
        consistency = _clamp(float(np.mean(cosines)) if cosines else 0.0)
        return _clamp(0.3 + 0.4 * min(1.0, n / 10.0) + 0.3 * consistency)

    def get_evolution_modulation(self) -> dict[str, Any]:
        """Compute modulation factors from the evolution vector (4.4.5).

        Returns:
            ``stress_threshold_mod``: per-channel threshold multipliers
            (A_W, A_O, A_A) in [0.8, 1.0] — more evolution in a channel makes
            that channel more sensitive
            ``apperception_coherence_mod``: coherence threshold adjustment
            ``apperception_temperature_mod``: temperature adjustment
            ``prers_focus``: indices of dominant PRERS dimensions
            (|evolution| > 0.3)

        Based on Stepin's "ring causality": the consequence (evolution)
        modulates the antecedent (detectors / thresholds).
        """
        with self._lock:
            evo_vec = self.evolution_vector.copy()

        modulation: dict[str, Any] = {
            "stress_threshold_mod": {"A_W": 1.0, "A_O": 1.0, "A_A": 1.0},
            "apperception_coherence_mod": 0.0,
            "apperception_temperature_mod": 0.0,
            "prers_focus": [],
        }

        if np.allclose(evo_vec, 0):
            return modulation

        dominant_dims = np.where(np.abs(evo_vec) > 0.3)[0]
        modulation["prers_focus"] = dominant_dims.tolist()

        # PRER-1,3,4,5,7 -> A_W | PRER-2,6 -> A_O | PRER-8,9,10,11 -> A_A
        a_w_dims = [0, 2, 3, 4, 6]
        a_o_dims = [1, 5]
        a_a_dims = [7, 8, 9, 10]

        a_w_magnitude = float(np.sum(np.abs(evo_vec[a_w_dims])))
        a_o_magnitude = float(np.sum(np.abs(evo_vec[a_o_dims])))
        a_a_magnitude = float(np.sum(np.abs(evo_vec[a_a_dims])))

        total_magnitude = a_w_magnitude + a_o_magnitude + a_a_magnitude
        if total_magnitude > 0:
            # More evolution in a channel -> lower threshold (more sensitive)
            mods = modulation["stress_threshold_mod"]
            mods["A_W"] = 1.0 - 0.2 * (a_w_magnitude / total_magnitude)
            mods["A_O"] = 1.0 - 0.2 * (a_o_magnitude / total_magnitude)
            mods["A_A"] = 1.0 - 0.2 * (a_a_magnitude / total_magnitude)

        app_mod = self._compute_apperception_modulation(evo_vec)
        modulation.update(app_mod)
        return modulation

    def _compute_apperception_modulation(self, evo_vec: np.ndarray) -> dict[str, float]:
        """Apperception modulation from overall evolution magnitude."""
        modulation = {"apperception_coherence_mod": 0.0, "apperception_temperature_mod": 0.0}
        evo_magnitude = float(np.linalg.norm(evo_vec))
        if evo_magnitude > 0.5:
            # High evolution -> lower coherence threshold (easier to crystallize)
            # and higher temperature (more exploration)
            modulation["apperception_coherence_mod"] = float(-0.05 * min(evo_magnitude, 2.0))
            modulation["apperception_temperature_mod"] = float(0.05 * min(evo_magnitude, 2.0))
        elif evo_magnitude < 0.1:
            # Low evolution -> raise threshold (stabilize), lower temperature
            modulation["apperception_coherence_mod"] = 0.02
            modulation["apperception_temperature_mod"] = -0.02
        return modulation

    # ------------------------------------------------------------------
    # Identity anchors (4.4.6)
    # ------------------------------------------------------------------
    def get_identity_anchors(self) -> dict[int, str]:
        """Return the 7 narrative Ghost Anchors for Ghost Anchor grounding.

        Keys are anchor ids 1..7; values are anchor keys (e.g.
        ``hand_on_hand``). SOUL.md frontmatter ``ghost_anchors`` entries and
        ``set_ghost_anchors()`` overrides merge onto the defaults, so the
        mapping always contains all 7 anchor ids (5.4.3).
        """
        with self._lock:
            return dict(self._ghost_anchors)

    def set_ghost_anchors(self, anchors: dict[Any, str]) -> None:
        """Override the given anchor ids on top of the default 7 (keys coerced).

        The specified ids are replaced; ids not mentioned keep their default
        values, preserving the 7-anchor invariant (5.4.3).
        """
        coerced = _coerce_anchors(anchors)
        if not coerced:
            raise ValueError("ghost anchors mapping is empty or invalid")
        merged = dict(DEFAULT_GHOST_ANCHORS)
        merged.update(coerced)
        with self._lock:
            self._ghost_anchors = merged
            self._ghost_anchors_overridden = True

    def reset_ghost_anchors(self) -> None:
        """Restore the default 7 ghost anchors."""
        with self._lock:
            self._ghost_anchors = dict(DEFAULT_GHOST_ANCHORS)
            self._ghost_anchors_overridden = False

    def get_soul_anchors(self) -> dict[str, Any]:
        """Return the SOUL.md ``identity_anchors`` mapping (legacy facade data)."""
        self._ensure_loaded()
        with self._lock:
            return dict(self._soul_anchors)

    # ------------------------------------------------------------------
    # SOUL.md persistence (legacy-compatible semantics)
    # ------------------------------------------------------------------
    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load()

    def load(self) -> dict[str, Any]:
        """Load and parse SOUL.md (frontmatter + evolution log).

        Creates the default SOUL.md if the file is missing. Returns the
        parsed state (superset of the legacy facade's keys).

        Frontmatter keys consumed (5.4.1): ``title``, ``version``,
        ``evolution_vector``, ``identity_anchors``, ``irreducible_core``,
        ``last_updated``, ``ghost_anchors`` (merged onto the default 7) and
        ``evolution_log`` (per-instance log limits: ``max_entries``,
        ``window_days``, ``max_size_kb``).
        """
        if self.soul_path is None:
            raise RuntimeError("SOULManager has no soul_path configured")
        with self._lock:
            if not self.soul_path.exists():
                self._ensure_parent_dir()
                self._write_default()
            content = self.soul_path.read_text(encoding="utf-8")
            parsed, entries = _parse_soul_content(content)

            self._soul_evolution_vector = dict(parsed.get("evolution_vector") or {})
            # Initialize internal evolution_vector from SOUL.md evolution vector
            # Map SOUL keys to PRERS dimensions (approximate mapping for bootstrap)
            soul_vec = self._soul_evolution_vector
            if soul_vec:
                mapped = np.zeros(self.signature_dim)
                # architectural_clarity -> PRER-7 (Compositionality)
                if "architectural_clarity" in soul_vec:
                    mapped[_PRERS_LOOKUP.get("prer-7", 6)] = float(soul_vec["architectural_clarity"])
                # risk_calibration -> PRER-5 (Numbers/Uncertainty)
                if "risk_calibration" in soul_vec:
                    mapped[_PRERS_LOOKUP.get("prer-5", 4)] = float(soul_vec["risk_calibration"])
                # long_term_coherence -> PRER-11 (Recursive Self-Modeling)
                if "long_term_coherence" in soul_vec:
                    mapped[_PRERS_LOOKUP.get("prer-11", 10)] = float(soul_vec["long_term_coherence"])
                self.evolution_vector = np.clip(mapped, -1.0, 1.0)
            self._soul_anchors = dict(parsed.get("identity_anchors") or {})
            self._irreducible_core = list(parsed.get("irreducible_core") or [])
            # Phase 5.7.3: atrophied concepts (additive key; v1 snapshots
            # without it load with an empty archive).
            self._archived_core = list(parsed.get("archived_core") or [])
            self._last_updated = float(parsed.get("last_updated") or 0.0)
            raw_title = parsed.get("title")
            self._title = str(raw_title) if raw_title is not None else None
            self._version = parsed.get("version")
            raw_config = parsed.get("evolution_log")
            self._ev_log_config = dict(raw_config) if isinstance(raw_config, dict) else {}
            self._recompute_ev_limits()
            raw_anchors = parsed.get("ghost_anchors")
            if raw_anchors:
                coerced = _coerce_anchors(raw_anchors)
                if coerced:
                    merged = dict(DEFAULT_GHOST_ANCHORS)
                    merged.update(coerced)
                    self._ghost_anchors = merged
                    self._ghost_anchors_overridden = True
            self._evolution_log = self._prune_log(entries)
            # Initialize evolution_history from parsed evolution log entries
            # so that prers_metrics() can compute self_model_coherence from file history
            self._init_evolution_history_from_log()
            self._loaded = True

            return self._state_snapshot_locked()

    def _init_evolution_history_from_log(self) -> None:
        """Initialize evolution_history from _evolution_log entries.
        
        Parses the free-form content strings to extract delta_vector, drift,
        trigger, and coupling_changes for PRERS self_model_coherence computation.
        """
        import re
        import json
        
        for entry in self._evolution_log:
            content = entry.content
            # Expected format: "trigger: delta_vector=[...] drift_before=X drift_after=Y coupling_changes={...}"
            delta_match = re.search(r'delta_vector=\[([^\]]+)\]', content)
            drift_before_match = re.search(r'drift_before=([\d.]+)', content)
            drift_after_match = re.search(r'drift_after=([\d.]+)', content)
            trigger_match = re.search(r'^(\w+):', content)
            coupling_match = re.search(r'coupling_changes=(\{.*\})', content)
            
            if not delta_match:
                continue
                
            try:
                delta_str = delta_match.group(1)
                delta_vector = [float(x.strip()) for x in delta_str.split(',')]
                if len(delta_vector) != 11:
                    continue
                    
                drift_before = float(drift_before_match.group(1)) if drift_before_match else 0.0
                drift_after = float(drift_after_match.group(1)) if drift_after_match else 0.0
                trigger = trigger_match.group(1) if trigger_match else "unknown"
                coupling_changes = {}
                if coupling_match:
                    coupling_changes = json.loads(coupling_match.group(1))
                
                hist_entry = {
                    "timestamp": entry.timestamp,
                    "delta_vector": delta_vector,
                    "coupling_type": trigger,
                    "success": True,
                    "source": "file_history",
                    "drift_before": drift_before,
                    "drift_after": drift_after,
                    "coupling_changes": coupling_changes,
                }
                self.evolution_history.append(hist_entry)
            except (ValueError, json.JSONDecodeError):
                continue
        
        # Cap at max history
        if len(self.evolution_history) > MAX_EVOLUTION_HISTORY:
            self.evolution_history = self.evolution_history[-MAX_EVOLUTION_HISTORY:]

    # ------------------------------------------------------------------
    # Phase 5.4 (5.4.1): frontmatter metadata + evolution log limits
    # ------------------------------------------------------------------
    def get_title(self) -> str | None:
        """Return the SOUL.md frontmatter ``title`` (None when unset)."""
        self._ensure_loaded()
        with self._lock:
            return self._title

    def get_version(self) -> Any:
        """Return the SOUL.md frontmatter ``version`` (None when unset)."""
        self._ensure_loaded()
        with self._lock:
            return self._version

    def get_evolution_log_config(self) -> dict[str, Any]:
        """Return the frontmatter ``evolution_log`` config (empty when unset)."""
        self._ensure_loaded()
        with self._lock:
            return dict(self._ev_log_config)

    def _recompute_ev_limits(self) -> None:
        """Resolve effective log limits from ``_ev_log_config`` (assumes lock).

        Invalid values fall back to the module constants with a warning.
        """
        cfg = self._ev_log_config or {}

        def _pos_int(key: str, default: int) -> int:
            raw = cfg.get(key, default)
            try:
                value = int(raw)
            except (TypeError, ValueError):
                logger.warning(
                    "Invalid evolution_log.%s in frontmatter (%r); using default %s",
                    key, raw, default,
                )
                return default
            if value < 1:
                logger.warning(
                    "evolution_log.%s must be >= 1 (got %r); using default %s",
                    key, raw, default,
                )
                return default
            return value

        def _pos_float(key: str, default: float) -> float:
            raw = cfg.get(key, default)
            try:
                value = float(raw)
            except (TypeError, ValueError):
                logger.warning(
                    "Invalid evolution_log.%s in frontmatter (%r); using default %s",
                    key, raw, default,
                )
                return default
            if value <= 0.0:
                logger.warning(
                    "evolution_log.%s must be > 0 (got %r); using default %s",
                    key, raw, default,
                )
                return default
            return value

        self._ev_limits = (
            _pos_int("max_entries", MAX_EVOLUTION_LOG_ENTRIES),
            _pos_float("window_days", EVOLUTION_LOG_WINDOW_DAYS),
            _pos_float("max_size_kb", MAX_EVOLUTION_LOG_SIZE_KB),
        )

    def _prune_log(self, entries: list[EvolutionLogEntry]) -> list[EvolutionLogEntry]:
        """Prune with the instance's effective limits (assumes lock held)."""
        max_entries, window_days, max_size_kb = self._ev_limits
        return _prune_log_entries(
            entries,
            max_entries=max_entries,
            window_days=window_days,
            max_size_kb=max_size_kb,
        )

    def save(
        self,
        evolution_updates: dict[str, float],
        crystallized_concepts: list[dict] | None = None,
    ) -> None:
        """Update the SOUL.md evolution vector and atomically write the file.

        Values are clamped to [0, 1]. Crystallized concepts are appended to
        ``irreducible_core`` (deduped by ``concept_id``). Each save appends
        one evolution log entry (deduped, capped, 7-day window).
        """
        with self._lock:
            self._ensure_loaded()
            for key, value in evolution_updates.items():
                self._soul_evolution_vector[key] = max(0.0, min(1.0, float(value)))

            if crystallized_concepts:
                existing_ids = {c.get("concept_id") for c in self._irreducible_core}
                for concept in crystallized_concepts:
                    if concept.get("concept_id") not in existing_ids:
                        concept["crystallized_at"] = time.time()
                        self._irreducible_core.append(concept)
                        existing_ids.add(concept.get("concept_id"))
                        # Phase 5.7.3 revival: a previously archived concept
                        # that re-crystallizes leaves the archive.
                        self._archived_core = [
                            c
                            for c in self._archived_core
                            if c.get("concept_id") != concept.get("concept_id")
                        ]

            self._last_updated = time.time()
            if evolution_updates:
                self._append_log_entry_locked(
                    self._format_update_entry(evolution_updates)
                )
            self._write_soul_file_locked()

    @staticmethod
    def _format_update_entry(updates: dict[str, float]) -> str:
        parts = ", ".join(f"{k}={updates[k]}" for k in sorted(updates))
        return f"evolution_update: {parts}"

    def log_evolution(
        self,
        content: str,
        timestamp: float | None = None,
        dedup_by_day: bool = False,
    ) -> bool:
        """Append an entry to the evolution log. Returns False if deduped.

        ``dedup_by_day=True`` (5.4.5): an earlier entry of the same kind
        (content prefix before ``:``) on the same UTC day is replaced —
        latest wins. Entries without a ``:`` kind-key dedup by their full
        content within the day.
        """
        with self._lock:
            return self._append_log_entry_locked(content, timestamp, dedup_by_day)

    def _append_log_entry_locked(
        self,
        content: str,
        timestamp: float | None = None,
        dedup_by_day: bool = False,
    ) -> bool:
        content = content.strip()
        if not content:
            return False
        # Dedup: identical content already logged
        if any(entry.content == content for entry in self._evolution_log):
            return False
        if dedup_by_day:
            # Dedup by day (5.4.5): replace the same-kind entry of the same
            # UTC day instead of accumulating duplicates within one day.
            day = _utc_day_key(timestamp if timestamp is not None else time.time())
            kind = _dedup_kind(content)
            self._evolution_log = [
                entry
                for entry in self._evolution_log
                if not (
                    _utc_day_key(entry.timestamp) == day
                    and _dedup_kind(entry.content) == kind
                )
            ]
        self._evolution_log.append(
            EvolutionLogEntry(timestamp if timestamp is not None else time.time(), content)
        )
        self._evolution_log = self._prune_log(self._evolution_log)
        return True

    def get_evolution_log(self) -> list[dict[str, Any]]:
        """Return the evolution log (windowed, capped) as dicts."""
        self._ensure_loaded()
        with self._lock:
            return [entry.to_dict() for entry in self._evolution_log]

    def get_soul_evolution_vector(self) -> dict[str, float]:
        """Return the SOUL.md evolution vector with time decay applied."""
        self._ensure_loaded()
        with self._lock:
            return self._apply_decay(dict(self._soul_evolution_vector))

    def get_soul_evolution_vector_raw(self) -> dict[str, float]:
        """Return the raw SOUL.md evolution vector without decay."""
        self._ensure_loaded()
        with self._lock:
            return dict(self._soul_evolution_vector)

    def get_last_updated(self) -> float:
        """Return the last SOUL.md update timestamp."""
        self._ensure_loaded()
        with self._lock:
            return self._last_updated

    def get_irreducible_core(self) -> list[dict]:
        """Return crystallized concepts (irreducible core)."""
        self._ensure_loaded()
        with self._lock:
            return [dict(c) for c in self._irreducible_core]

    def get_archived_core(self) -> list[dict]:
        """Return archived (atrophied) crystallized concepts (Phase 5.7.3)."""
        self._ensure_loaded()
        with self._lock:
            return [dict(c) for c in self._archived_core]

    def reinforce_irreducible_concept(
        self, concept_id: str, updates: dict[str, Any]
    ) -> bool:
        """Merge reinforcement updates into an existing core concept (5.7.4).

        Updates the named concept in ``irreducible_core`` in place (keys such
        as ``last_reinforced``, ``reinforcement_count``, ``persistence_score``
        are written as given; ``concept_id`` is never overwritten) and writes
        SOUL.md. Returns ``False`` when no concept carries ``concept_id``.
        """
        with self._lock:
            self._ensure_loaded()
            for concept in self._irreducible_core:
                if concept.get("concept_id") == concept_id:
                    for key, value in updates.items():
                        if key != "concept_id":
                            concept[key] = value
                    self._last_updated = time.time()
                    self._write_soul_file_locked()
                    return True
            return False

    def archive_irreducible_concept(self, concept_id: str) -> bool:
        """Move a core concept to ``archived_core`` (atrophy, Phase 5.7.3).

        The concept is removed from ``irreducible_core``, stamped with
        ``archived_at`` + ``status="archived"`` and appended to
        ``archived_core``; SOUL.md is written. Returns ``False`` when no
        concept carries ``concept_id``.
        """
        with self._lock:
            self._ensure_loaded()
            for index, concept in enumerate(self._irreducible_core):
                if concept.get("concept_id") == concept_id:
                    removed = self._irreducible_core.pop(index)
                    removed["archived_at"] = time.time()
                    removed["status"] = "archived"
                    self._archived_core.append(removed)
                    self._last_updated = time.time()
                    self._write_soul_file_locked()
                    return True
            return False

    def _apply_decay(self, vector: dict[str, float]) -> dict[str, float]:
        """Exponential decay toward baseline (0.5), half-life 24h."""
        if self._last_updated == 0:
            return vector
        elapsed_hours = (time.time() - self._last_updated) / 3600.0
        if elapsed_hours < 1.0:
            return vector
        decay_factor = 0.5 ** (elapsed_hours / self.DECAY_HALF_LIFE_HOURS)
        baseline = self.BASELINE
        return {
            key: baseline + (value - baseline) * decay_factor
            for key, value in vector.items()
        }

    def _state_snapshot_locked(self) -> dict[str, Any]:
        return {
            "evolution_vector": dict(self._soul_evolution_vector),
            "identity_anchors": dict(self._soul_anchors),
            "irreducible_core": [dict(c) for c in self._irreducible_core],
            # Phase 5.7.3: atrophied concepts roundtrip with the snapshot
            "archived_core": [dict(c) for c in self._archived_core],
            "last_updated": self._last_updated,
            "ghost_anchors": dict(self._ghost_anchors),
            "evolution_log": [entry.to_dict() for entry in self._evolution_log],
            # Phase 5.4 (5.4.1): frontmatter metadata + log config roundtrip
            "title": self._title,
            "version": self._version,
            "evolution_log_config": dict(self._ev_log_config),
        }

    def _ensure_parent_dir(self) -> None:
        assert self.soul_path is not None
        self.soul_path.parent.mkdir(parents=True, exist_ok=True)

    def _write_default(self) -> None:
        assert self.soul_path is not None
        self.soul_path.write_text(DEFAULT_SOUL_CONTENT, encoding="utf-8")

    def _write_soul_file_locked(self) -> None:
        """Atomically write SOUL.md: frontmatter YAML + evolution log section."""
        assert self.soul_path is not None
        frontmatter: dict[str, Any] = {}
        if self._title is not None:
            frontmatter["title"] = self._title
        if self._version is not None:
            frontmatter["version"] = self._version
        frontmatter["evolution_vector"] = dict(self._soul_evolution_vector)
        frontmatter["identity_anchors"] = dict(self._soul_anchors)
        frontmatter["last_updated"] = self._last_updated
        frontmatter["irreducible_core"] = [dict(c) for c in self._irreducible_core]
        # Phase 5.7.3: additive key — only written when the archive is non-empty
        if self._archived_core:
            frontmatter["archived_core"] = [dict(c) for c in self._archived_core]
        if self._ghost_anchors_overridden:
            frontmatter["ghost_anchors"] = dict(self._ghost_anchors)
        if self._ev_log_config:
            frontmatter["evolution_log"] = dict(self._ev_log_config)
        content = yaml.dump(
            frontmatter, default_flow_style=False, sort_keys=False, allow_unicode=True
        )
        log_lines = [f"- {entry.iso} | {entry.content}" for entry in self._evolution_log]
        parts = ["# SOUL.md", "---", content.rstrip("\n"), "---", "", _EVOLUTION_LOG_HEADER]
        if log_lines:
            parts.append("")
            parts.extend(log_lines)
        full_content = "\n".join(parts) + "\n"

        self._ensure_parent_dir()
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.soul_path.parent, delete=False, suffix=".tmp"
        ) as tmp:
            tmp.write(full_content)
            tmp_path = tmp.name
        os.replace(tmp_path, self.soul_path)

    # ------------------------------------------------------------------
    # Persistence: atomic JSON snapshot + Hindsight (G1 §7, 4.4.9)
    # ------------------------------------------------------------------
    def save_state(
        self, path: Path | str | None = None, retain_hindsight: bool | None = None
    ) -> Path:
        """Write a single atomic JSON snapshot of the full manager state.

        Args:
            path: snapshot path (default: ``state_path`` / G1 §7 location)
            retain_hindsight: None -> retain only when an injected
                ``hindsight_retain_fn`` exists; True -> retain via the
                injected fn or HTTP POST to ``config.hindsight_url``
                (best-effort, errors never fail the save); False -> skip.
        """
        target = Path(path) if path is not None else self.state_path
        with self._lock:
            snapshot = {
                "version": SNAPSHOT_VERSION,
                "timestamp": time.time(),
                "voice_id": self.voice_id,
                "signature_dim": self.signature_dim,
                "current_signature": self.current_signature.tolist(),
                "baseline_signature": self.baseline_signature.tolist(),
                "evolution_vector": self.evolution_vector.tolist(),
                "evolution_history": list(self.evolution_history),
                "history": list(self.history),
                "soul": self._state_snapshot_locked(),
            }
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete=False, suffix=".tmp"
        ) as tmp:
            json.dump(snapshot, tmp)
            tmp_path = tmp.name
        os.replace(tmp_path, target)

        if retain_hindsight is None:
            retain_hindsight = self.hindsight_retain_fn is not None
        if retain_hindsight:
            self._retain_to_hindsight(snapshot)
        return target

    def load_state(self, path: Path | str | None = None) -> bool:
        """Restore state from a JSON snapshot. Returns False on any failure.

        Failure keeps the current state untouched (parse-then-swap).
        """
        target = Path(path) if path is not None else self.state_path
        if not target.exists():
            logger.warning("SOULManager state file missing: %s", target)
            return False
        try:
            with open(target) as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            logger.warning("SOULManager state file unreadable: %s", target)
            return False
        try:
            return self._restore_from_snapshot_locked(data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("SOULManager snapshot invalid (%s): %s", target, exc)
            return False

    def _restore_from_snapshot_locked(self, data: dict[str, Any]) -> bool:
        if int(data.get("version", 0)) != SNAPSHOT_VERSION:
            raise ValueError(f"unsupported snapshot version: {data.get('version')}")
        dim = int(data["signature_dim"])
        if dim != self.signature_dim:
            raise ValueError(f"snapshot dim {dim} != manager dim {self.signature_dim}")

        current = np.asarray(data["current_signature"], dtype=np.float64)
        baseline = np.asarray(data["baseline_signature"], dtype=np.float64)
        evo = np.asarray(data["evolution_vector"], dtype=np.float64)
        if current.shape != (self.signature_dim,) or baseline.shape != (self.signature_dim,) \
                or evo.shape != (self.signature_dim,):
            raise ValueError("snapshot vector shape mismatch")

        self.current_signature = current
        self.baseline_signature = baseline
        self.evolution_vector = np.clip(evo, -1.0, 1.0)
        self.voice_id = data.get("voice_id", self.voice_id)
        self.history = list(data.get("history") or [])
        self.evolution_history = list(data.get("evolution_history") or [])

        soul = data.get("soul") or {}
        self._soul_evolution_vector = dict(soul.get("evolution_vector") or {})
        self._soul_anchors = dict(soul.get("identity_anchors") or {})
        self._irreducible_core = [dict(c) for c in (soul.get("irreducible_core") or [])]
        self._last_updated = float(soul.get("last_updated") or 0.0)
        # Phase 5.4 (5.4.1): title/version/log config (absent in v1 snapshots)
        raw_title = soul.get("title")
        self._title = str(raw_title) if raw_title is not None else None
        self._version = soul.get("version")
        raw_config = soul.get("evolution_log_config")
        self._ev_log_config = dict(raw_config) if isinstance(raw_config, dict) else {}
        self._recompute_ev_limits()
        raw_anchors = soul.get("ghost_anchors")
        if raw_anchors:
            coerced = _coerce_anchors(raw_anchors)
            if coerced:
                merged = dict(DEFAULT_GHOST_ANCHORS)
                merged.update(coerced)
                self._ghost_anchors = merged
                self._ghost_anchors_overridden = True
        entries = []
        for raw in soul.get("evolution_log") or []:
            try:
                entries.append(EvolutionLogEntry.from_dict(raw))
            except (KeyError, TypeError, ValueError):
                continue
        self._evolution_log = self._prune_log(entries)
        self._loaded = True
        return True

    def _retain_to_hindsight(self, snapshot: dict[str, Any]) -> None:
        """Best-effort Hindsight retain (G1 §7). Never raises."""
        try:
            if self.hindsight_retain_fn is not None:
                self.hindsight_retain_fn(self._hindsight_payload(snapshot))
                return
            url = getattr(self.config, "hindsight_url", None) if self.config else None
            if not url:
                logger.debug("No Hindsight URL configured; skipping retain")
                return
            import httpx

            response = httpx.post(
                f"{url}/v1/default/banks/hermes/memories/retain",
                json=self._hindsight_payload(snapshot),
                timeout=2.0,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("Hindsight retain failed (non-fatal): %s", exc)

    @staticmethod
    def _hindsight_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
        return {
            "content": json.dumps(
                {
                    "module": "soul_manager",
                    "timestamp": snapshot["timestamp"],
                    "voice_id": snapshot.get("voice_id"),
                    "signature_dim": snapshot.get("signature_dim"),
                    "evolution_magnitude": float(
                        np.linalg.norm(np.asarray(snapshot.get("evolution_vector") or [0.0]))
                    ),
                    "soul_last_updated": (snapshot.get("soul") or {}).get("last_updated"),
                }
            ),
            "metadata": {"source": "soul_manager", "type": "state_snapshot"},
        }

    def prers_metrics(self) -> dict[str, float]:
        """PRERS item-bank metrics from the SOULManager (t_42ee6cb3, P0).

        Returns self_model_coherence for PRER11_01:
        - Consistency of self-model predictions across recent episodes
        - Measured via evolution vector directional consistency and signature drift stability

        Returns empty dict when no evolution history exists.
        """
        with self._lock:
            if not self.evolution_history:
                return {}

            # Compute directional consistency from recent evolution steps
            recent = [h for h in self.evolution_history[-10:] if np.linalg.norm(h["delta_vector"]) > 1e-10]
            if not recent:
                return {}

            # Get the overall evolution direction
            evo_vec = self.evolution_vector.copy()
            evo_magnitude = float(np.linalg.norm(evo_vec))
            if evo_magnitude < 1e-10:
                return {}

            evo_direction = evo_vec / evo_magnitude

            # Cosine similarity of recent deltas with overall direction
            cosines = []
            for h in recent:
                delta = np.asarray(h["delta_vector"], dtype=np.float64)
                norm = np.linalg.norm(delta)
                if norm > 1e-10:
                    cosines.append(float(np.dot(delta / norm, evo_direction)))

            if not cosines:
                return {}

            directional_consistency = float(np.clip(np.mean(cosines), 0.0, 1.0))

            # Signature drift stability (inverse of recent drift variance)
            recent_drifts = [h.get("drift_after", 0.0) for h in self.history[-10:] if "drift_after" in h]
            drift_stability = 1.0
            if len(recent_drifts) >= 2:
                drift_mean = float(np.mean(recent_drifts))
                drift_var = float(np.var(recent_drifts))
                drift_stability = float(np.clip(1.0 - drift_var / (drift_mean + 1e-8), 0.0, 1.0))

            # Combined coherence: directional consistency weighted by evolution confidence
            # and drift stability
            confidence = self._evolution_confidence(evo_direction, self.evolution_history[-10:])
            coherence = float(np.clip(
                0.6 * directional_consistency + 0.4 * drift_stability * confidence,
                0.0, 1.0
            ))

            return {"self_model_coherence": coherence}


def create_soul_manager(
    config: Any | None = None,
    voice_id: str | None = None,
    load_from_file: str | None = None,
) -> SOULManager:
    """Factory function for SOULManager."""
    return SOULManager(config=config, voice_id=voice_id, load_from_file=load_from_file)
