"""Phase 5.7 — Offline Crystallization (WhiteNoiseField).

Ported from ``coupling_architecture`` (``apperception.WhiteNoiseField`` +
``dream_cycle._offline_crystallization`` / ``_synthesize_ground_from_logs`` /
``_consolidate_ground``) for the eidos identity service (PHASE5_KANBAN.md §7).

The module implements the post-dream-cycle consolidation pass:

* :class:`WhiteNoiseField` — faithful port of the Ornstein-Uhlenbeck
  (mean-reverting stochastic motion) field used as the subconscious
  background during apperceptive pause.
* :func:`synthesize_ground` / :func:`consolidate_ground` — PRERS-space
  ground consolidation from dream cycle outputs (the ``dream_cycle_update``
  evolution log entries), with the reference ``0.9``/``0.1`` slow-blend.
* :class:`OfflineCrystallizer` — the consolidation engine:
  ``crystallize(evolution_entries, soul_state, max_concepts)`` extracts
  concept candidates from the evolution log, scores them with stochastic
  resonance synthesis + frequency/recency persistence, detects atrophy
  (7-day grace, then exponential decay below threshold → archived), and
  ``run(manager, apply=True)`` applies the result to a SOULManager
  (new concepts via ``save()``, reinforcement via
  ``reinforce_irreducible_concept()``, atrophy via
  ``archive_irreducible_concept()``, signature reinforcement via
  ``apply_prers_deltas()``).

Scheduling (5.7.5): daily 06:30 via ``systemd/identity-crystallization.timer``
(``scripts/run_crystallization.py``) after the dream cycle, or on demand via
the MCP ``crystallize_identity`` tool.

Scoring model (documented for G4 review):

* ``base = min(1, reinforcement_count / REINFORCEMENT_SATURATION)`` — the
  persistence score is primarily reinforcement frequency in the evolution
  log (PHASE5_KANBAN.md technical note).
* ``decay`` — 1.0 within the 7-day grace window; after that
  ``0.5 ** ((recency_days - grace) / half_life)`` (exponential atrophy).
* ``resonance ∈ [0, 1]`` — WhiteNoiseField stochastic-resonance synthesis:
  an OU field in concept-salience space forced with each concept's daily
  salience; resonance is the fraction of trajectory steps the field state
  stays above the background ground. Sustained reinforcement resonates;
  one-off bursts decay away.
* ``persistence = clamp01(base * decay) * (0.8 + 0.2 * resonance)`` — the
  resonance modulates within ±20% so frequency/recency stay dominant.

Known parser limitation: ``dream_cycle_update`` entries are split on
``; <field>=`` boundaries (the canonical layout from
``SOULManager._format_dream_cycle_entry``), so JSON payloads containing
``;`` survive; payloads containing a literal ``; prers=``-style boundary
inside a string value would mis-split (not produced by the reference
formatter).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import time
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from identity.soul_manager import PRERS_DIMENSIONS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration constants (single source; PHASE5_KANBAN.md §7 technical notes)
# ---------------------------------------------------------------------------

#: Default number of irreducible core concepts kept (mirrors the 7 Ghost
#: Anchors invariant).
DEFAULT_MAX_CONCEPTS = 7

#: Reinforcement mentions at which the frequency base score saturates at 1.0.
REINFORCEMENT_SATURATION = 5.0

#: Crystallization window: only evolution log entries newer than this are
#: considered (matches EVOLUTION_LOG_WINDOW_DAYS).
EVOLUTION_WINDOW_DAYS = 7.0

#: Atrophy grace: no decay while a concept is reinforced within this many
#: days ("concepts not reinforced in 7 days decay" — 5.7.3).
ATROPHY_GRACE_DAYS = 7.0

#: Exponential atrophy half-life AFTER the grace window.
ATROPHY_HALF_LIFE_DAYS = 7.0

#: Persistence scores below this threshold archive (5.7.3).
ATROPHY_THRESHOLD = 0.1

#: WhiteNoiseField parameters for the dream (offline) state — ported from
#: ``dream_cycle._offline_crystallization`` (lower temperature = more
#: focused, higher momentum = more stable drift).
DREAM_TEMPERATURE = 0.15
DREAM_MOMENTUM = 0.95

#: OU step size for the resonance trajectory (per evolution-log day bucket).
RESONANCE_DT = 0.5

#: Learning rate for concept-reinforcement PRERS deltas (5.7.4) — smaller
#: than the dream-cycle default (0.1) because crystallization is incremental.
CONCEPT_REINFORCEMENT_LR = 0.05

#: Max top concepts whose PRERS profile reinforces the signature per run.
MAX_PRERS_REINFORCEMENTS = 3

#: Evolution log entry kinds produced/consumed by this module.
KIND_DREAM_CYCLE_UPDATE = "dream_cycle_update"
KIND_EVOLUTION_UPDATE = "evolution_update"
KIND_CRYSTALLIZATION_RUN = "crystallization_run"

#: Insights emitted by ``run()``'s ``apply_prers_deltas`` reinforcement are
#: prefixed with this marker; extraction skips them so crystallization does
#: not self-reinforce through its own log echo (echo-prefix guard).
CRYSTALLIZATION_ECHO_PREFIX = "crystallized concept reinforcement: "

#: Ground consolidation blend (reference ``_consolidate_ground``: 0.9 old +
#: 0.1 newly consolidated dream output).
GROUND_CONSOLIDATION_BLEND = 0.9

#: State file for cross-run ground consolidation (atomic JSON, fail-soft).
DEFAULT_STATE_PATH = Path.home() / ".config" / "eidos" / "identity" / "crystallization_state.json"
STATE_VERSION = 1

_DIM = len(PRERS_DIMENSIONS)
_PRERS_INDEX: dict[str, int] = {name.lower(): i for i, name in enumerate(PRERS_DIMENSIONS)}
_PRERS_INDEX.update({name.lower().replace("-", "_"): i for i, name in enumerate(PRERS_DIMENSIONS)})

_DREAM_FIELD_KEYS = ("drift", "prers", "coupling_changes", "lucidity_markers", "insights")
_DREAM_FIELD_SPLIT = re.compile(r";\s*(drift|prers|coupling_changes|lucidity_markers|insights)=")


# ---------------------------------------------------------------------------
# WhiteNoiseField — Ornstein-Uhlenbeck stochastic field (5.7.1)
# ---------------------------------------------------------------------------


class WhiteNoiseField:
    """Subconscious background during apperceptive pause.

    Continuous stochastic fluctuations in embedding space. Implements the
    Ornstein-Uhlenbeck process: mean-reverting stochastic motion.

    Faithful port of ``coupling_architecture.apperception.WhiteNoiseField``::

        dX = -momentum * (X - ground) * dt + temperature * sqrt(dt) * dW

    Fluctuations drift, but are pulled toward ``ground`` (the fixed point).
    """

    def __init__(
        self,
        dim: int,
        ground: np.ndarray,
        temperature: float = 0.3,
        momentum: float = 0.9,
        seed: int | None = None,
    ) -> None:
        self.dim = dim
        self.ground = np.asarray(ground, dtype=np.float32)  # APPERCEPTION_GROUND (fixed point)
        self.temperature = temperature  # noise amplitude
        self.momentum = momentum  # persistence of fluctuations
        self._rng = np.random.default_rng(seed)

        # Initialize state near ground
        self.state = self.ground + self._rng.normal(0, 0.01, dim).astype(np.float32)
        self._history: deque[np.ndarray] = deque(maxlen=200)

    def step(self, dt: float = 1.0) -> np.ndarray:
        """Ornstein-Uhlenbeck step: mean-reverting stochastic motion.

        Fluctuations drift, but are pulled toward ground.

        dX = -momentum * (X - ground) * dt + temperature * sqrt(dt) * dW
        """
        # Mean reversion (drift toward ground)
        drift = -self.momentum * (self.state - self.ground) * dt

        # Stochastic component
        noise = self._rng.normal(0, self.temperature * math.sqrt(dt), self.dim)

        # Update state
        self.state = self.state + drift + noise.astype(np.float32)

        # Record history
        self._history.append(self.state.copy())

        return self.state.copy()

    def set_temperature(self, temperature: float) -> None:
        """Set noise temperature (modulation by stress level).

        Higher temperature = more exploration/noise. Lower temperature =
        more focused/exploitation. Clamped to ``[0.01, 1.0]``.
        """
        self.temperature = max(0.01, min(1.0, temperature))

    def sample_trajectory(self, steps: int, dt: float = 1.0) -> list[np.ndarray]:
        """Generate full trajectory during pause."""
        return [self.step(dt) for _ in range(steps)]

    def get_current_state(self) -> np.ndarray:
        """Return a copy of the current state vector."""
        return self.state.copy()

    def get_history_array(self) -> np.ndarray:
        """Return history as array ``[steps, dim]``."""
        if not self._history:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack(list(self._history))

    def reset(self, near_ground: bool = True) -> None:
        """Reset to initial state (near ground, or fully random)."""
        if near_ground:
            self.state = self.ground + self._rng.normal(0, 0.01, self.dim).astype(np.float32)
        else:
            self.state = self._rng.normal(0, 1.0, self.dim).astype(np.float32)
        self._history.clear()


# ---------------------------------------------------------------------------
# Evolution log entry parsing
# ---------------------------------------------------------------------------


def _coerce_entry(entry: Any) -> dict[str, Any]:
    """Normalize an evolution log entry to ``{"timestamp": float, "content": str}``.

    Accepts dicts (``SOULManager.get_evolution_log()`` / snapshot form) and
    objects with ``timestamp`` / ``content`` attributes
    (``soul_manager.EvolutionLogEntry``).
    """
    if isinstance(entry, Mapping):
        return {"timestamp": float(entry["timestamp"]), "content": str(entry["content"])}
    return {
        "timestamp": float(getattr(entry, "timestamp")),
        "content": str(getattr(entry, "content")),
    }


def _entry_kind(content: str) -> str:
    """Entry 'kind' = text before the first ':' (mirrors ``_dedup_kind``)."""
    head, sep, _ = content.partition(":")
    return head.strip() if sep else content.strip()


def _split_dream_fields(body: str) -> dict[str, str]:
    """Split a ``dream_cycle_update`` body on ``; <field>=`` boundaries.

    Splitting on known field keys (not on every ``;``) keeps JSON payloads
    containing semicolons intact. The capture group preserves each field's
    key: ``re.split`` yields ``[first, key1, value1, key2, value2, ...]``.
    """
    fields: dict[str, str] = {}
    parts = _DREAM_FIELD_SPLIT.split(body)
    # First segment carries its own ``key=value`` (no leading '; ' boundary).
    first_key, _, first_value = parts[0].partition("=")
    if first_key.strip() in _DREAM_FIELD_KEYS:
        fields[first_key.strip()] = first_value.strip()
    for i in range(1, len(parts) - 1, 2):
        key, value = parts[i], parts[i + 1].strip()
        if key in _DREAM_FIELD_KEYS:
            fields[key] = value
    return fields


def parse_dream_cycle_update(body: str) -> dict[str, Any]:
    """Parse the ``dream_cycle_update`` body into typed fields.

    Returns ``{"drift": float, "prers": dict, "coupling_changes": Any,
    "lucidity_markers": Any, "insights": list}``; malformed JSON components
    degrade to empty containers (fail-soft).
    """
    raw = _split_dream_fields(body)
    out: dict[str, Any] = {
        "drift": 0.0,
        "prers": {},
        "coupling_changes": {},
        "lucidity_markers": {},
        "insights": [],
    }
    try:
        out["drift"] = float(raw.get("drift", 0.0) or 0.0)
    except (TypeError, ValueError):
        pass
    for key in ("prers", "coupling_changes", "lucidity_markers", "insights"):
        text = raw.get(key)
        if not text:
            continue
        try:
            out[key] = json.loads(text)
        except (TypeError, ValueError):
            logger.warning("Malformed dream_cycle_update field %s; ignoring", key)
    return out


def parse_evolution_update(body: str) -> dict[str, float]:
    """Parse an ``evolution_update`` body (``key=value, key=value``)."""
    updates: dict[str, float] = {}
    for part in body.split(","):
        key, _, value = part.partition("=")
        key = key.strip()
        if not key:
            continue
        try:
            updates[key] = float(value)
        except (TypeError, ValueError):
            continue
    return updates


def normalize_concept_id(text: str) -> str:
    """Canonical concept id: lowercase alphanumerics + underscores, ≤64 chars."""
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return slug[:64] if slug else "concept"


# ---------------------------------------------------------------------------
# Reinforcement extraction
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReinforcementEvent:
    """One concept mention extracted from an evolution log entry."""

    timestamp: float
    concept_id: str
    text: str
    kind: str
    weight: float = 1.0
    prers: dict[str, float] = field(default_factory=dict)


def extract_reinforcements(entries: list[dict[str, Any]]) -> list[ReinforcementEvent]:
    """Extract concept reinforcement events from parsed log entries.

    * ``dream_cycle_update`` — each non-echo ``insights[i]`` is a concept
      mention carrying the entry's normalized PRERS deltas.
    * ``evolution_update`` — each updated key is a concept mention.
    * ``crystallization_run`` — skipped (module's own echo).
    * any other kind — the whole (trimmed, ≤200 char) content is a concept
      mention (manual/free-form entries are legitimate signals).
    """
    events: list[ReinforcementEvent] = []
    for entry in entries:
        content = str(entry.get("content", ""))
        timestamp = float(entry.get("timestamp", 0.0))
        kind = _entry_kind(content)
        body = content.partition(":")[2].strip() if ":" in content else content

        if kind == KIND_DREAM_CYCLE_UPDATE:
            parsed = parse_dream_cycle_update(body)
            prers = {
                str(k).lower(): float(v)
                for k, v in (parsed.get("prers") or {}).items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
            for insight in parsed.get("insights") or []:
                text = str(insight).strip()
                if not text or text.startswith(CRYSTALLIZATION_ECHO_PREFIX):
                    continue
                events.append(
                    ReinforcementEvent(
                        timestamp=timestamp,
                        concept_id=normalize_concept_id(text),
                        text=text,
                        kind=kind,
                        prers=prers,
                    )
                )
        elif kind == KIND_EVOLUTION_UPDATE:
            for key in parse_evolution_update(body):
                events.append(
                    ReinforcementEvent(
                        timestamp=timestamp,
                        concept_id=normalize_concept_id(key),
                        text=key,
                        kind=kind,
                    )
                )
        elif kind == KIND_CRYSTALLIZATION_RUN:
            continue
        else:
            text = content.strip()[:200]
            if text:
                events.append(
                    ReinforcementEvent(
                        timestamp=timestamp,
                        concept_id=normalize_concept_id(text),
                        text=text,
                        kind=kind or "freeform",
                    )
                )
    return events


# ---------------------------------------------------------------------------
# Ground synthesis / consolidation (PRERS space) — 5.7.1
# ---------------------------------------------------------------------------


def synthesize_ground(
    evolution_entries: Iterable[Mapping[str, Any] | Any],
    dim: int = _DIM,
) -> np.ndarray:
    """Synthesize the PRERS-space APPERCEPTION ground from dream outputs.

    Aggregates the ``prers`` deltas of every ``dream_cycle_update`` entry
    (the dream cycle's consolidated output), normalizes to the unit sphere.
    Mirrors the reference ``_synthesize_ground_from_logs`` (salience-weighted
    aggregation + normalization). With no PRERS data the uniform baseline
    ``ones/sqrt(dim)`` is returned (reference fallback).
    """
    vec = np.zeros(dim, dtype=np.float32)
    for entry in evolution_entries:
        parsed = _coerce_entry(entry)
        content = str(parsed.get("content", ""))
        if _entry_kind(content) != KIND_DREAM_CYCLE_UPDATE:
            continue
        body = content.partition(":")[2].strip() if ":" in content else ""
        dream = parse_dream_cycle_update(body)
        for name, value in (dream.get("prers") or {}).items():
            idx = _PRERS_INDEX.get(str(name).lower())
            if idx is None or idx >= dim:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                vec[idx] += float(value)
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        return (vec / norm).astype(np.float32)
    return (np.ones(dim, dtype=np.float32) / math.sqrt(dim))


def consolidate_ground(
    previous: np.ndarray | None,
    dream_vector: np.ndarray | None,
    blend: float = GROUND_CONSOLIDATION_BLEND,
) -> np.ndarray:
    """Slow-blend newly consolidated dream output into the existing ground.

    ``ground = blend * previous + (1 - blend) * dream_vector``, normalized.
    Ported from the reference ``_consolidate_ground`` (0.9/0.1 slow
    consolidation). Missing inputs degrade gracefully.
    """
    if previous is None and dream_vector is None:
        return np.ones(_DIM, dtype=np.float32) / math.sqrt(_DIM)
    if previous is None:
        previous = np.zeros_like(np.asarray(dream_vector, dtype=np.float32))
    if dream_vector is None:
        dream_vector = np.zeros_like(np.asarray(previous, dtype=np.float32))
    blended = blend * np.asarray(previous, dtype=np.float32) + (1.0 - blend) * np.asarray(
        dream_vector, dtype=np.float32
    )
    norm = float(np.linalg.norm(blended))
    if norm <= 1e-10:
        return np.ones(_DIM, dtype=np.float32) / math.sqrt(_DIM)
    return (blended / norm).astype(np.float32)


# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------


@dataclass
class _ConceptSlot:
    """Internal aggregation slot: one concept candidate's window evidence."""

    mentions: list[float] = field(default_factory=list)
    kinds: set[str] = field(default_factory=set)
    text: str = ""
    prers: list[dict[str, float]] = field(default_factory=list)


@dataclass
class CrystallizedConcept:
    """One irreducible core concept with its persistence score (5.7.2)."""

    concept_id: str
    text: str
    persistence_score: float
    reinforcement_count: int
    resonance: float
    first_seen: float
    last_reinforced: float
    status: str  # "active" | "archived"
    prers_profile: dict[str, float] = field(default_factory=dict)
    source_kinds: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe dict (written into SOUL.md ``irreducible_core``)."""
        return {
            "concept_id": self.concept_id,
            "text": self.text,
            "persistence_score": round(float(self.persistence_score), 4),
            "reinforcement_count": int(self.reinforcement_count),
            "resonance": round(float(self.resonance), 4),
            "first_seen": float(self.first_seen),
            "last_reinforced": float(self.last_reinforced),
            "status": self.status,
            "prers_profile": {str(k): float(v) for k, v in self.prers_profile.items()},
            "source_kinds": list(self.source_kinds),
        }


@dataclass
class CrystallizationResult:
    """Aggregated output of one crystallization pass (G4 acceptance surface)."""

    concepts: list[CrystallizedConcept] = field(default_factory=list)
    archived: list[CrystallizedConcept] = field(default_factory=list)
    ground: list[float] = field(default_factory=list)
    timestamp: float = 0.0
    window_days: float = EVOLUTION_WINDOW_DAYS
    temperature: float = DREAM_TEMPERATURE
    momentum: float = DREAM_MOMENTUM

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe serialization (MCP tool / runner script output)."""
        return {
            "concepts": [c.to_dict() for c in self.concepts],
            "archived": [c.to_dict() for c in self.archived],
            "ground": [float(g) for g in self.ground],
            "timestamp": float(self.timestamp),
            "window_days": float(self.window_days),
            "temperature": float(self.temperature),
            "momentum": float(self.momentum),
            "summary": {
                "concepts_crystallized": len(self.concepts),
                "concepts_archived": len(self.archived),
                "ground_norm": round(float(np.linalg.norm(self.ground)) if self.ground else 0.0, 4),
            },
        }


# ---------------------------------------------------------------------------
# OfflineCrystallizer — the consolidation engine (5.7.2-5.7.4)
# ---------------------------------------------------------------------------


class OfflineCrystallizer:
    """WhiteNoiseField offline synthesis over the SOUL.md evolution log.

    The consolidation engine behind the 06:30 ``identity-crystallization``
    timer and the MCP ``crystallize_identity`` tool (5.7.5).

    Args:
        max_concepts: default cap for :meth:`crystallize` output.
        window_days: evolution log window considered (default 7).
        atrophy_threshold: persistence below which a core concept archives.
        grace_days: reinforcement grace before decay starts (default 7).
        half_life_days: exponential decay half-life after grace (default 7).
        saturation: reinforcement mentions saturating the frequency base.
        temperature/momentum: WhiteNoiseField dream-state parameters.
        seed: RNG seed for reproducible resonance synthesis.
        state_path: atomic JSON state file for cross-run ground
            consolidation (None disables persistence).
        ground: preloaded PRERS-space ground vector (overrides state file).
    """

    def __init__(
        self,
        max_concepts: int = DEFAULT_MAX_CONCEPTS,
        window_days: float = EVOLUTION_WINDOW_DAYS,
        atrophy_threshold: float = ATROPHY_THRESHOLD,
        grace_days: float = ATROPHY_GRACE_DAYS,
        half_life_days: float = ATROPHY_HALF_LIFE_DAYS,
        saturation: float = REINFORCEMENT_SATURATION,
        temperature: float = DREAM_TEMPERATURE,
        momentum: float = DREAM_MOMENTUM,
        seed: int | None = None,
        state_path: Path | str | None = DEFAULT_STATE_PATH,
        ground: np.ndarray | None = None,
    ) -> None:
        self.max_concepts = max(1, int(max_concepts))
        self.window_days = float(window_days)
        self.atrophy_threshold = float(atrophy_threshold)
        self.grace_days = float(grace_days)
        self.half_life_days = float(half_life_days)
        self.saturation = float(saturation)
        self.temperature = float(temperature)
        self.momentum = float(momentum)
        self.seed = seed
        self.state_path = Path(state_path) if state_path is not None else None
        self._ground = None if ground is None else np.asarray(ground, dtype=np.float32)

    # ------------------------------------------------------------------
    # Scoring helpers
    # ------------------------------------------------------------------
    def decay_factor(self, recency_days: float) -> float:
        """Exponential atrophy decay for a concept's recency.

        1.0 within the grace window (a concept reinforced in the last 7 days
        does not decay); after the grace window, half the score is lost every
        ``half_life_days`` (5.7.3: "concepts not reinforced in 7 days decay").
        """
        if recency_days <= self.grace_days:
            return 1.0
        elapsed = recency_days - self.grace_days
        return 0.5 ** (elapsed / self.half_life_days)

    def _compute_resonance(
        self, salience_matrix: np.ndarray, active_ids: list[str]
    ) -> dict[str, float]:
        """Stochastic-resonance synthesis via the WhiteNoiseField.

        Runs an OU field in concept-salience space (dim = number of window
        concepts). The field's ground is the overall background salience;
        each day bucket's per-concept salience is injected as external
        forcing before the OU step. A concept's resonance is the fraction of
        trajectory steps its state stays above the background — sustained
        reinforcement resonates, one-off bursts decay toward the ground.
        """
        if salience_matrix.size == 0 or not active_ids:
            return dict.fromkeys(active_ids, 0.0)
        n_buckets, n_concepts = salience_matrix.shape
        background = float(salience_matrix.mean())
        ground_vec = np.full(n_concepts, background, dtype=np.float32)
        field = WhiteNoiseField(
            dim=n_concepts,
            ground=ground_vec,
            temperature=self.temperature,
            momentum=self.momentum,
            seed=self.seed,
        )
        above = np.zeros(n_concepts, dtype=np.float64)
        for t in range(n_buckets):
            # External forcing: today's observed salience per concept.
            field.state = field.state + salience_matrix[t]
            state = field.step(dt=RESONANCE_DT)
            above += (state > ground_vec).astype(np.float64)
        index = {cid: i for i, cid in enumerate(active_ids)}
        return {cid: float(above[index[cid]] / n_buckets) for cid in active_ids}

    # ------------------------------------------------------------------
    # crystallize (5.7.2 + 5.7.3)
    # ------------------------------------------------------------------
    def crystallize(
        self,
        evolution_entries: Iterable[Any],
        soul_state: Mapping[str, Any] | None,
        max_concepts: int | None = None,
        now: float | None = None,
    ) -> CrystallizationResult:
        """Crystallize irreducible core concepts with persistence scores.

        Args:
            evolution_entries: log entries (dicts ``{"timestamp", "content"}``
                or ``EvolutionLogEntry``-like objects), e.g. from
                ``SOULManager.get_evolution_log()``.
            soul_state: state dict from ``SOULManager.load()`` / snapshot —
                ``irreducible_core`` (existing concepts, for atrophy and
                cumulative reinforcement), ``archived_core`` (revival source).
            max_concepts: cap for the returned active concepts.
            now: reference time (default ``time.time()``; injectable for
                deterministic tests).

        Returns:
            :class:`CrystallizationResult` — top concepts (active, sorted by
            persistence score), atrophy-archived concepts, and the
            consolidated PRERS-space ground vector.
        """
        now = time.time() if now is None else float(now)
        cap = self.max_concepts if max_concepts is None else max(1, int(max_concepts))
        soul_state = soul_state if soul_state is not None else {}

        cutoff = now - self.window_days * 86400.0
        entries = [_coerce_entry(e) for e in (evolution_entries or [])]
        entries = [e for e in entries if e["timestamp"] >= cutoff]

        core = {
            str(c["concept_id"]): c
            for c in (soul_state.get("irreducible_core") or [])
            if c.get("concept_id")
        }
        archived_prev = {
            str(c["concept_id"]): c
            for c in (soul_state.get("archived_core") or [])
            if c.get("concept_id")
        }

        events = [e for e in extract_reinforcements(entries) if e.timestamp >= cutoff]

        # ---- aggregate per concept ------------------------------------
        agg: dict[str, _ConceptSlot] = {}
        for event in events:
            slot = agg.setdefault(event.concept_id, _ConceptSlot(text=event.text))
            slot.mentions.append(event.timestamp)
            slot.kinds.add(event.kind)
            if event.prers:
                slot.prers.append(event.prers)

        # Existing core concepts are persistent members even when the window
        # holds no fresh mentions (their atrophy is decided by recency).
        for concept_id, concept in core.items():
            agg.setdefault(
                concept_id,
                _ConceptSlot(kinds={"core"}, text=str(concept.get("text", concept_id))),
            )

        # ---- per-concept scoring --------------------------------------
        candidates: list[CrystallizedConcept] = []
        resonance_ids: list[str] = []
        salience_rows: list[tuple[str, list[float]]] = []
        for concept_id, slot in agg.items():
            mentions: list[float] = slot.mentions
            in_core = concept_id in core
            core_concept = core.get(concept_id, {})

            core_count = int(core_concept.get("reinforcement_count", 1) or 1)
            core_last = float(
                core_concept.get("last_reinforced")
                or core_concept.get("crystallized_at")
                or 0.0
            )
            if in_core and core_last > 0.0:
                # Cumulative count: core field + mentions since the last
                # recorded reinforcement (no double counting across runs).
                new_mentions = [ts for ts in mentions if ts > core_last]
                count = core_count + len(new_mentions)
                last = max([core_last, *mentions])
                first = float(core_concept.get("crystallized_at") or min(mentions or [core_last]))
            else:
                count = len(mentions) if mentions else 1
                last = max(mentions) if mentions else float(
                    core_concept.get("crystallized_at") or now
                )
                first = min(mentions) if mentions else last

            # PRERS profile: mean of the dream_cycle_update prers deltas of
            # the mentions that carried them (reinforcement source, 5.7.4).
            prers_profiles: list[dict[str, float]] = slot.prers
            prers_profile: dict[str, float] = {}
            if prers_profiles:
                keys = {k for profile in prers_profiles for k in profile}
                for key in keys:
                    values = [profile[key] for profile in prers_profiles if key in profile]
                    prers_profile[key] = sum(values) / len(values)

            resonance_ids.append(concept_id)
            salience_rows.append((concept_id, mentions))
            candidates.append(
                CrystallizedConcept(
                    concept_id=concept_id,
                    text=slot.text,
                    persistence_score=0.0,  # filled after resonance
                    reinforcement_count=max(1, count),
                    resonance=0.0,
                    first_seen=first,
                    last_reinforced=last,
                    status="active",
                    prers_profile=prers_profile,
                    source_kinds=sorted(slot.kinds),
                )
            )

        # ---- stochastic resonance synthesis (WhiteNoiseField) ---------
        concept_index = {c.concept_id: i for i, c in enumerate(candidates)}
        n_buckets = max(1, math.ceil(self.window_days))
        matrix = np.zeros((n_buckets, len(candidates)), dtype=np.float64)
        for row_concept_id, row_mentions in salience_rows:
            col = concept_index.get(row_concept_id)
            if col is None:
                continue
            for ts in row_mentions:
                days_ago = (now - ts) / 86400.0
                bucket = n_buckets - 1 - int(days_ago)  # chronological order
                if 0 <= bucket < n_buckets:
                    matrix[bucket, col] += 1.0
        # Only concepts with fresh mentions participate in resonance; stale
        # core concepts score resonance 0 (their decay decides atrophy).
        resonating = [
            cid for cid in resonance_ids
            if any(ts >= cutoff for ts in agg[cid].mentions)
        ]
        resonance = self._compute_resonance(matrix, resonating)

        # ---- persistence scoring + atrophy (5.7.2 + 5.7.3) ------------
        result_archived: list[CrystallizedConcept] = []
        active: list[CrystallizedConcept] = []
        for concept in candidates:
            base = min(1.0, concept.reinforcement_count / self.saturation)
            recency_days = max(0.0, (now - concept.last_reinforced) / 86400.0)
            decay = self.decay_factor(recency_days)
            concept.resonance = resonance.get(concept.concept_id, 0.0)
            concept.persistence_score = max(
                0.0, min(1.0, base * decay) * (0.8 + 0.2 * concept.resonance)
            )
            if concept.persistence_score < self.atrophy_threshold:
                concept.status = "archived"
                # Only pre-existing (core or previously archived) concepts
                # are "archived"; fresh candidates below threshold simply do
                # not crystallize.
                if concept.concept_id in core or concept.concept_id in archived_prev:
                    result_archived.append(concept)
            else:
                active.append(concept)

        active.sort(
            key=lambda c: (-c.persistence_score, -c.last_reinforced, c.concept_id)
        )
        result_archived.sort(key=lambda c: c.concept_id)

        # ---- ground consolidation (5.7.1) -----------------------------
        dream_vector = synthesize_ground(entries)
        ground = consolidate_ground(self._ground, dream_vector)

        return CrystallizationResult(
            concepts=active[:cap],
            archived=result_archived,
            ground=ground.tolist(),
            timestamp=now,
            window_days=self.window_days,
            temperature=self.temperature,
            momentum=self.momentum,
        )

    # ------------------------------------------------------------------
    # run — scheduled / on-demand entry point (5.7.4 + 5.7.5)
    # ------------------------------------------------------------------
    def run(
        self,
        manager: Any,
        apply: bool = True,
        max_concepts: int | None = None,
    ) -> CrystallizationResult:
        """Full crystallization pass against a SOULManager (or facade).

        Reads the evolution log + SOUL state, crystallizes, and — when
        ``apply`` is true — writes the result back:

        * new concepts via ``manager.save({}, concepts)`` (stamped
          ``crystallized_at``, deduped by ``concept_id``),
        * reinforced existing concepts via
          ``manager.reinforce_irreducible_concept()``,
        * atrophied concepts via ``manager.archive_irreducible_concept()``,
        * signature reinforcement of top resonant concepts via
          ``manager.apply_prers_deltas()`` (echo-prefixed insights, capped
          at ``MAX_PRERS_REINFORCEMENTS``),
        * one ``crystallization_run`` evolution log entry (day-deduped),
        * consolidated ground persisted to the state file.

        The persisted ground (cross-run consolidation, 5.7.1) is loaded from
        the state file when no ground was injected via the constructor.
        """
        if self._ground is None:
            self._ground = self.load_ground()
        state = manager.load()
        entries = manager.get_evolution_log()
        result = self.crystallize(entries, state, max_concepts=max_concepts)
        if not apply:
            return result

        core_ids = {
            str(c["concept_id"])
            for c in (state.get("irreducible_core") or [])
            if c.get("concept_id")
        }

        new_concepts = [
            c.to_dict() for c in result.concepts if c.concept_id not in core_ids
        ]
        if new_concepts:
            manager.save({}, new_concepts)

        for concept in result.concepts:
            if concept.concept_id in core_ids:
                manager.reinforce_irreducible_concept(
                    concept.concept_id,
                    {
                        "last_reinforced": concept.last_reinforced,
                        "reinforcement_count": concept.reinforcement_count,
                        "persistence_score": round(concept.persistence_score, 4),
                        "resonance": round(concept.resonance, 4),
                        "status": "active",
                    },
                )

        for concept in result.archived:
            if concept.concept_id in core_ids:
                manager.archive_irreducible_concept(concept.concept_id)

        prers_reinforced = 0
        for concept in result.concepts[:MAX_PRERS_REINFORCEMENTS]:
            if concept.prers_profile:
                manager.apply_prers_deltas(
                    dict(concept.prers_profile),
                    learning_rate=CONCEPT_REINFORCEMENT_LR,
                    insights=[f"{CRYSTALLIZATION_ECHO_PREFIX}{concept.concept_id}"],
                )
                prers_reinforced += 1

        manager.log_evolution(
            f"{KIND_CRYSTALLIZATION_RUN}: "
            f"concepts={len(result.concepts)}, "
            f"archived={len(result.archived)}, "
            f"prers_reinforced={prers_reinforced}, "
            f"ground_norm={float(np.linalg.norm(result.ground)):.4f}",
            dedup_by_day=True,
        )
        self._save_state(result.ground, result.timestamp)
        logger.info(
            "Offline crystallization: %d concepts, %d archived, %d prers-reinforced",
            len(result.concepts),
            len(result.archived),
            prers_reinforced,
        )
        return result

    # ------------------------------------------------------------------
    # State persistence (cross-run ground consolidation)
    # ------------------------------------------------------------------
    def _load_state(self) -> dict[str, Any]:
        """Load the crystallization state file (fail-soft → {})."""
        if self.state_path is None:
            return {}
        try:
            data = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def load_ground(self) -> np.ndarray | None:
        """Return the persisted consolidated ground (None when absent)."""
        data = self._load_state()
        ground = data.get("ground")
        if not isinstance(ground, list) or not ground:
            return None
        try:
            return np.asarray(ground, dtype=np.float32)
        except (TypeError, ValueError):
            return None

    def _save_state(self, ground: list[float], timestamp: float) -> None:
        """Atomically persist the consolidated ground (fail-soft)."""
        if self.state_path is None:
            return
        target = Path(self.state_path)
        payload = {
            "version": STATE_VERSION,
            "timestamp": float(timestamp),
            "ground": [float(g) for g in ground],
        }
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent, delete=False, suffix=".tmp"
            ) as tmp:
                json.dump(payload, tmp)
                tmp_path = tmp.name
            os.replace(tmp_path, target)
        except OSError:
            logger.warning("Failed to persist crystallization state to %s", target)


__all__ = [
    "ATROPHY_GRACE_DAYS",
    "ATROPHY_HALF_LIFE_DAYS",
    "ATROPHY_THRESHOLD",
    "CONCEPT_REINFORCEMENT_LR",
    "DEFAULT_MAX_CONCEPTS",
    "DEFAULT_STATE_PATH",
    "DREAM_MOMENTUM",
    "DREAM_TEMPERATURE",
    "EVOLUTION_WINDOW_DAYS",
    "REINFORCEMENT_SATURATION",
    "CrystallizationResult",
    "CrystallizedConcept",
    "OfflineCrystallizer",
    "ReinforcementEvent",
    "WhiteNoiseField",
    "consolidate_ground",
    "extract_reinforcements",
    "normalize_concept_id",
    "parse_dream_cycle_update",
    "parse_evolution_update",
    "synthesize_ground",
]
