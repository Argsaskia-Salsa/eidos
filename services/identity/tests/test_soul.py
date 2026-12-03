"""Unit tests for SoulManager."""

import tempfile
from pathlib import Path

import pytest

from identity.config import IdentityConfig
from identity.soul import SoulManager


class TestSoulManager:
    """Tests for SoulManager."""

    @pytest.fixture
    def temp_soul_path(self) -> Path:
        """Create a temporary SOUL.md path."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield Path(tmpdir) / "SOUL.md"

    @pytest.fixture
    def config(self, temp_soul_path: Path) -> IdentityConfig:
        """Create config with temporary soul path."""
        return IdentityConfig(soul_path=temp_soul_path)

    @pytest.fixture
    def soul_manager(self, config: IdentityConfig) -> SoulManager:
        """Create SoulManager instance."""
        return SoulManager(config)

    def test_load_creates_default_if_missing(
        self, soul_manager: SoulManager, temp_soul_path: Path
    ) -> None:
        """Test that load creates default SOUL.md if missing."""
        result = soul_manager.load()

        assert temp_soul_path.exists()
        assert "evolution_vector" in result
        assert "identity_anchors" in result
        assert result["evolution_vector"]["architectural_clarity"] == 0.5
        assert result["identity_anchors"]["name"] == "Erika Chiba"

    def test_load_existing_soul(self, soul_manager: SoulManager, temp_soul_path: Path) -> None:
        """Test loading existing SOUL.md."""
        custom_content = """# SOUL.md
evolution_vector:
  architectural_clarity: 0.82
  risk_calibration: 0.76
  long_term_coherence: 0.71
identity_anchors:
  name: "Test Identity"
  role: "Test Role"
  core: "Test Core"
  unresolved:
    - "Item 1"
"""
        temp_soul_path.write_text(custom_content, encoding="utf-8")

        result = soul_manager.load()

        assert result["evolution_vector"]["architectural_clarity"] == 0.82
        assert result["evolution_vector"]["risk_calibration"] == 0.76
        assert result["identity_anchors"]["name"] == "Test Identity"

    def test_save_updates_evolution_vector(
        self, soul_manager: SoulManager, temp_soul_path: Path
    ) -> None:
        """Test saving evolution updates."""
        soul_manager.load()

        soul_manager.save({"architectural_clarity": 0.9, "risk_calibration": 0.85})

        result = soul_manager.load()
        assert result["evolution_vector"]["architectural_clarity"] == 0.9
        assert result["evolution_vector"]["risk_calibration"] == 0.85
        assert result["evolution_vector"]["long_term_coherence"] == 0.5

    def test_save_clamps_values(self, soul_manager: SoulManager, temp_soul_path: Path) -> None:
        """Test that save clamps values to [0, 1]."""
        soul_manager.load()

        soul_manager.save({"architectural_clarity": 1.5, "risk_calibration": -0.2})

        result = soul_manager.load()
        assert result["evolution_vector"]["architectural_clarity"] == 1.0
        assert result["evolution_vector"]["risk_calibration"] == 0.0

    def test_save_adds_new_keys(self, soul_manager: SoulManager, temp_soul_path: Path) -> None:
        """Test that save adds new evolution keys."""
        soul_manager.load()

        soul_manager.save({"new_metric": 0.75})

        result = soul_manager.load()
        assert result["evolution_vector"]["new_metric"] == 0.75

    def test_get_identity_anchors_immutable(
        self, soul_manager: SoulManager, temp_soul_path: Path
    ) -> None:
        """Test that get_identity_anchors returns a copy."""
        soul_manager.load()

        anchors1 = soul_manager.get_identity_anchors()
        anchors2 = soul_manager.get_identity_anchors()

        anchors1["name"] = "Modified"
        assert anchors2["name"] == "Erika Chiba"

    def test_get_evolution_vector_immutable(
        self, soul_manager: SoulManager, temp_soul_path: Path
    ) -> None:
        """Test that get_evolution_vector returns a copy."""
        soul_manager.load()

        ev1 = soul_manager.get_evolution_vector()
        ev2 = soul_manager.get_evolution_vector()

        ev1["architectural_clarity"] = 0.99
        assert ev2["architectural_clarity"] == 0.5

    def test_atomic_write(self, soul_manager: SoulManager, temp_soul_path: Path) -> None:
        """Test that save uses atomic write (no partial writes)."""
        soul_manager.load()
        soul_manager.save({"architectural_clarity": 0.7})

        content = temp_soul_path.read_text(encoding="utf-8")
        assert "architectural_clarity: 0.7" in content
        assert "irreducible_core:" in content
        assert content.count("evolution_vector:") == 1
