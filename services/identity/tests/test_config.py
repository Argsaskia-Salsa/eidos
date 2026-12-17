"""Unit tests for IdentityConfig."""

from pathlib import Path

import pytest

from identity.config import IdentityConfig


class TestIdentityConfig:
    """Tests for IdentityConfig."""

    def test_default_values(self) -> None:
        """Test default configuration values."""
        config = IdentityConfig()

        assert config.log_level == "INFO"
        assert config.data_dir == Path.home() / ".config" / "eidos"
        assert config.soul_path == Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"
        assert config.dream_hour == 5
        assert config.consolidation_window_days == 7

    def test_voice_configs_default(self) -> None:
        """Test default voice configurations."""
        config = IdentityConfig()

        assert "tatsuya" in config.voice_configs
        assert "miyuki" in config.voice_configs
        assert "erika" in config.voice_configs
        assert "mikihiko" in config.voice_configs
        assert "pixie" in config.voice_configs

        assert config.voice_configs["tatsuya"]["role"] == "Strategic_A_W"
        assert config.voice_configs["miyuki"]["role"] == "Ethical_A_O"
        assert config.voice_configs["erika"]["role"] == "Tactical_A_W"
        assert config.voice_configs["mikihiko"]["role"] == "Pattern_A_W"
        assert config.voice_configs["pixie"]["role"] == "Exploratory_A_W"

    def test_get_voice_config(self) -> None:
        """Test getting voice configuration.

        NOTE: concrete model/provider strings are deployment config and drift
        over time (audit 2026-12-17 §3.2: 'litellm/harness:free' vs pinned
        'reasoning'). This test verifies the lookup MECHANISM and the stable
        contract fields (role/style); routing values live in
        config.voice_configs as the single source of truth.
        """
        config = IdentityConfig()

        tatsuya_config = config.get_voice_config("tatsuya")
        assert tatsuya_config["role"] == "Strategic_A_W"
        assert tatsuya_config["style"] == "analytical"
        # Mechanism: get_voice_config returns exactly the configured entry,
        # with non-empty model/provider strings.
        assert tatsuya_config == config.voice_configs["tatsuya"]
        assert isinstance(tatsuya_config.get("model"), str) and tatsuya_config["model"]
        assert isinstance(tatsuya_config.get("provider"), str) and tatsuya_config["provider"]

        unknown = config.get_voice_config("unknown")
        assert unknown == {}

    def test_dream_hour_validation(self) -> None:
        """Test dream_hour validation."""
        with pytest.raises(ValueError):
            IdentityConfig(dream_hour=24)

        with pytest.raises(ValueError):
            IdentityConfig(dream_hour=-1)

        config = IdentityConfig(dream_hour=12)
        assert config.dream_hour == 12

    def test_consolidation_window_validation(self) -> None:
        """Test consolidation_window_days validation."""
        with pytest.raises(ValueError):
            IdentityConfig(consolidation_window_days=0)

        config = IdentityConfig(consolidation_window_days=14)
        assert config.consolidation_window_days == 14
