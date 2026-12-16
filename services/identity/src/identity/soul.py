"""
SoulManager facade — public API for soul persistence and identity evolution.

Phase 4.4 (G1 §3): this module is the **public facade**. The full
implementation lives in :mod:`identity.soul_manager` (``SOULManager``); the
legacy ``SoulManager`` class below delegates to it, so all existing imports
(``from identity.soul import SoulManager``) and tests keep working unchanged.
New code should import ``SOULManager`` from ``identity.soul_manager``
directly.
"""

from __future__ import annotations

from typing import Any

from identity.soul_manager import (
    DEFAULT_GHOST_ANCHORS,
    DEFAULT_SOUL_CONTENT,
    PRERS_DIMENSIONS,
    SOULManager,
)

__all__ = [
    "DEFAULT_GHOST_ANCHORS",
    "DEFAULT_SOUL_CONTENT",
    "PRERS_DIMENSIONS",
    "SOULManager",
    "SoulManager",
]


class SoulManager:
    """Manages SOUL.md file: loading, parsing, saving evolution updates with time decay.

    Facade (G1 §3): delegates all state handling to an internal
    :class:`identity.soul_manager.SOULManager`. Public behavior is unchanged:

    * ``load()`` / ``save()`` parse and atomically write SOUL.md
    * ``get_evolution_vector()`` returns the decayed SOUL.md evolution dict
    * ``get_identity_anchors()`` returns the SOUL.md identity anchors mapping
    """

    # Decay half-life in hours (value decays toward 0.5 baseline)
    DECAY_HALF_LIFE_HOURS = SOULManager.DECAY_HALF_LIFE_HOURS
    BASELINE = SOULManager.BASELINE

    def __init__(self, config: Any) -> None:
        self.config = config
        self.soul_path = config.soul_path
        # Full implementation (PRERS-11 tracking, drift, evolution, log)
        self._manager = SOULManager(config=config)

    @property
    def manager(self) -> SOULManager:
        """The underlying full SOULManager (new code may use it directly)."""
        return self._manager

    # ------------------------------------------------------------------
    # Legacy API (unchanged behavior)
    # ------------------------------------------------------------------
    def load(self) -> dict[str, Any]:
        """Load and parse SOUL.md, extracting evolution_vector, anchors, last_updated."""
        return self._manager.load()

    def save(
        self, evolution_updates: dict[str, float], crystallized_concepts: list[dict] | None = None
    ) -> None:
        """Update evolution_vector (clamped to [0, 1]) and atomically write SOUL.md."""
        self._manager.save(evolution_updates, crystallized_concepts)

    def get_identity_anchors(self) -> dict[str, Any]:
        """Return the SOUL.md identity anchors mapping (immutable copy)."""
        return self._manager.get_soul_anchors()

    def get_evolution_vector(self) -> dict[str, float]:
        """Return current evolution vector with time decay applied."""
        return self._manager.get_soul_evolution_vector()

    def get_evolution_vector_raw(self) -> dict[str, float]:
        """Return raw evolution vector without decay (for debugging/history)."""
        return self._manager.get_soul_evolution_vector_raw()

    def get_last_updated(self) -> float:
        """Return last update timestamp."""
        return self._manager.get_last_updated()

    def get_irreducible_core(self) -> list[dict]:
        """Return crystallized concepts (irreducible core)."""
        return self._manager.get_irreducible_core()

    def get_archived_core(self) -> list[dict]:
        """Return archived (atrophied) crystallized concepts (Phase 5.7.3)."""
        return self._manager.get_archived_core()

    def reinforce_irreducible_concept(self, concept_id: str, updates: dict[str, Any]) -> bool:
        """Merge reinforcement updates into an existing core concept (5.7.4)."""
        return self._manager.reinforce_irreducible_concept(concept_id, updates)

    def archive_irreducible_concept(self, concept_id: str) -> bool:
        """Move a core concept to ``archived_core`` (atrophy, Phase 5.7.3)."""
        return self._manager.archive_irreducible_concept(concept_id)

    # ------------------------------------------------------------------
    # Phase 4.4 API passthroughs (G1 §3: facade also exposes the new surface)
    # ------------------------------------------------------------------
    def get_signature(self) -> list[float]:
        """Current PRERS-11 signature vector (copy)."""
        return self._manager.get_signature()

    def update_signature(
        self,
        coupling_type: str,
        result: dict[str, Any] | None = None,
        prers_profile: dict[str, float] | None = None,
        learning_rate: float = 0.05,
    ) -> None:
        """Update the signature from a coupling activation."""
        self._manager.update_signature(coupling_type, result, prers_profile, learning_rate)

    def measure_signature_drift(
        self, current_vector: Any | None = None, baseline_vector: Any | None = None
    ) -> dict[str, float]:
        """Cosine distance + magnitude change against the baseline (A_A channel)."""
        return self._manager.measure_signature_drift(current_vector, baseline_vector)

    def apply_prers_deltas(
        self,
        prers_deltas: dict[Any, float],
        learning_rate: float = 0.1,
        coupling_changes: dict[str, Any] | list[Any] | None = None,
        lucidity_markers: dict[str, Any] | None = None,
        insights: list[Any] | None = None,
    ) -> None:
        """Apply dream-cycle PRERS deltas to the signature.

        Phase 5.4 (5.4.2): forwards ``coupling_changes`` / ``lucidity_markers``
        / ``insights`` to the rich manager, which records them in the
        evolution log (same-day dedup).
        """
        self._manager.apply_prers_deltas(
            prers_deltas,
            learning_rate=learning_rate,
            coupling_changes=coupling_changes,
            lucidity_markers=lucidity_markers,
            insights=insights,
        )

    def get_evolution_modulation(self) -> dict[str, Any]:
        """Apperception/bicameral modulation factors from the evolution vector."""
        return self._manager.get_evolution_modulation()

    def drift_stress_event(self, voice_id: Any = None) -> dict[str, Any]:
        """G1 §5 StressEvent dict (A_A channel) from the signature drift."""
        return self._manager.drift_stress_event(voice_id)

    def get_ghost_anchors(self) -> dict[int, str]:
        """The 7 narrative Ghost Anchors."""
        return self._manager.get_identity_anchors()

    # ------------------------------------------------------------------
    # Phase 5.4 API passthroughs (5.4.1-5.4.3)
    # ------------------------------------------------------------------
    def log_evolution(
        self, content: str, timestamp: float | None = None, dedup_by_day: bool = False
    ) -> bool:
        """Append an evolution log entry (deduped; optional same-day dedup)."""
        return self._manager.log_evolution(content, timestamp, dedup_by_day)

    def get_evolution_log(self) -> list[dict[str, Any]]:
        """The evolution log (windowed, capped) as dicts."""
        return self._manager.get_evolution_log()

    def get_title(self) -> str | None:
        """SOUL.md frontmatter title (None when unset)."""
        return self._manager.get_title()

    def get_version(self) -> Any:
        """SOUL.md frontmatter version (None when unset)."""
        return self._manager.get_version()

    def get_evolution_log_config(self) -> dict[str, Any]:
        """Frontmatter ``evolution_log`` config (empty when unset)."""
        return self._manager.get_evolution_log_config()

    def save_state(self, path: Any = None, retain_hindsight: bool | None = None) -> Any:
        """Atomic JSON snapshot persistence (G1 §7)."""
        return self._manager.save_state(path, retain_hindsight)

    def load_state(self, path: Any = None) -> bool:
        """Restore state from a JSON snapshot."""
        return self._manager.load_state(path)
