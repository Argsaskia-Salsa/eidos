"""SoulManager - Manages SOUL.md persistence and identity evolution."""

import os
import tempfile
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
"""


class SoulManager:
    """Manages SOUL.md file: loading, parsing, saving evolution updates."""

    def __init__(self, config: IdentityConfig) -> None:
        self.config = config
        self.soul_path = config.soul_path
        self._evolution_vector: dict[str, float] = {}
        self._identity_anchors: dict[str, Any] = {}
        self._loaded = False

    def load(self) -> dict[str, Any]:
        """Load and parse SOUL.md, extracting evolution_vector and identity_anchors."""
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
        self._loaded = True

        return {
            "evolution_vector": self._evolution_vector.copy(),
            "identity_anchors": self._identity_anchors.copy(),
        }

    def save(self, evolution_updates: dict[str, float]) -> None:
        """Update evolution_vector by adding increments and atomically write SOUL.md."""
        if not self._loaded:
            self.load()

        for key, increment in evolution_updates.items():
            current = self._evolution_vector.get(key, 0.0)
            # Add increment to current value, clamp to [0, 1]
            self._evolution_vector[key] = max(0.0, min(1.0, current + increment))

        data = {
            "evolution_vector": self._evolution_vector,
            "identity_anchors": self._identity_anchors,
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
        """Return current evolution vector."""
        if not self._loaded:
            self.load()
        return self._evolution_vector.copy()

    def _ensure_parent_dir(self) -> None:
        """Ensure parent directory exists."""
        self.soul_path.parent.mkdir(parents=True, exist_ok=True)

    def _write_default(self) -> None:
        """Write default SOUL.md content."""
        self._ensure_parent_dir()
        self.soul_path.write_text(DEFAULT_SOUL_CONTENT, encoding="utf-8")
