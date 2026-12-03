"""
SoulManager - Manages SOUL.md persistence and identity evolution.
"""

import os
import tempfile
import time
from typing import Any

import yaml

from identity.config import IdentityConfig

DEFAULT_SOUL_CONTENT = """# SOUL.md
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


class SoulManager:
    """Manages SOUL.md file: loading, parsing, saving evolution updates with time decay."""

    # Decay half-life in hours (value decays toward 0.5 baseline)
    DECAY_HALF_LIFE_HOURS = 24.0
    BASELINE = 0.5

    def __init__(self, config: IdentityConfig) -> None:
        self.config = config
        self.soul_path = config.soul_path
        self._evolution_vector: dict[str, float] = {}
        self._identity_anchors: dict[str, Any] = {}
        self._last_updated: float = 0.0
        self._loaded = False
        self._irreducible_core: list[dict] = []

    def load(self) -> dict[str, Any]:
        """Load and parse SOUL.md, extracting evolution_vector, identity_anchors, and last_updated."""
        if not self.soul_path.exists():
            self._ensure_parent_dir()
            self._write_default()
            return self.load()
        content = self.soul_path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(content)

        if not parsed:
            parsed = {}

        self._evolution_vector = parsed.get("evolution_vector", {})
        self._identity_anchors = parsed.get("identity_anchors", {})
        self._irreducible_core = parsed.get("irreducible_core", [])
        self._last_updated = parsed.get("last_updated", 0.0)
        self._loaded = True

        return {
            "evolution_vector": self._evolution_vector.copy(),
            "identity_anchors": self._identity_anchors.copy(),
            "irreducible_core": self._irreducible_core.copy(),
            "last_updated": self._last_updated,
        }

    def save(self, evolution_updates: dict[str, float], crystallized_concepts: list[dict] = None) -> None:
        """Update evolution_vector by setting values (clamped to [0, 1]) and atomically write SOUL.md.

        Args:
            evolution_updates: Dictionary of dimension -> new values (will be clamped to [0, 1])
            crystallized_concepts: Optional list of crystallized concepts to add to irreducible_core
        """
        if not self._loaded:
            self.load()

        for key, value in evolution_updates.items():
            # Set value directly, clamp to [0, 1]
            self._evolution_vector[key] = max(0.0, min(1.0, value))

        # Handle crystallized concepts
        if crystallized_concepts:
            for concept in crystallized_concepts:
                # Check if concept already exists (by concept_id)
                existing_ids = {c.get('concept_id') for c in self._irreducible_core}
                if concept.get('concept_id') not in existing_ids:
                    concept['crystallized_at'] = time.time()
                    self._irreducible_core.append(concept)

        self._last_updated = time.time()

        irreducible_core = self._irreducible_core.copy()

        self._last_updated = time.time()

        data = {
            "evolution_vector": self._evolution_vector,
            "identity_anchors": self._identity_anchors,
            "last_updated": self._last_updated,
            "irreducible_core": self._irreducible_core,
        }

        content = yaml.dump(data, default_flow_style=False, sort_keys=False, allow_unicode=True)
        header = "# SOUL.md\n"
        full_content = header + content

        self._ensure_parent_dir()
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.soul_path.parent, delete=False, suffix=".tmp"
        ) as tmp:
            tmp.write(full_content)
            tmp_path = tmp.name

        os.replace(tmp_path, self.soul_path)

    def get_identity_anchors(self) -> dict[str, Any]:
        """Return immutable identity anchors."""
        if not self._loaded:
            self.load()
        return self._identity_anchors.copy()

    def get_evolution_vector(self) -> dict[str, float]:
        """Return current evolution vector with time decay applied."""
        if not self._loaded:
            self.load()

        # Apply time decay toward baseline (0.5)
        decayed_vector = self._apply_decay(self._evolution_vector.copy())
        return decayed_vector

    def _apply_decay(self, vector: dict[str, float]) -> dict[str, float]:
        """Apply exponential decay toward baseline (0.5) based on elapsed time."""
        if self._last_updated == 0:
            return vector

        elapsed_hours = (time.time() - self._last_updated) / 3600.0
        if elapsed_hours < 1.0:
            return vector

        # Exponential decay: value = baseline + (current - baseline) * decay_factor
        # Half-life formula: decay_factor = 0.5^(elapsed_hours / half_life)
        decay_factor = 0.5 ** (elapsed_hours / self.DECAY_HALF_LIFE_HOURS)
        baseline = self.BASELINE

        decayed = {}
        for key, value in vector.items():
            decayed[key] = baseline + (value - baseline) * decay_factor
        return decayed

    def get_evolution_vector_raw(self) -> dict[str, float]:
        """Return raw evolution vector without decay (for debugging/history)."""
        if not self._loaded:
            self.load()
        return self._evolution_vector.copy()

    def get_last_updated(self) -> float:
        """Return last update timestamp."""
        if not self._loaded:
            self.load()
        return self._last_updated

    def get_irreducible_core(self) -> list[dict]:
        """Return crystallized concepts (irreducible core)."""
        if not self._loaded:
            self.load()
        return self._irreducible_core.copy()

    def _ensure_parent_dir(self) -> None:
        """Ensure parent directory exists."""
        self.soul_path.parent.mkdir(parents=True, exist_ok=True)

    def _write_default(self) -> None:
        """Write default SOUL.md content."""
        self._ensure_parent_dir()
        self.soul_path.write_text(DEFAULT_SOUL_CONTENT, encoding="utf-8")