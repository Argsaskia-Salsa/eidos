"""Tests for FutureLettersConfig."""

import os
from pathlib import Path

from future_letters.config import FutureLettersConfig


def test_config_defaults():
    """Test default configuration values."""
    from datetime import time

    config = FutureLettersConfig()

    assert config.notes_path == Path.home() / ".config" / "eidos" / "future-letters" / "notes.md"
    assert config.session_context_dir == Path.home() / ".hermes" / "session_context"
    assert config.verification_file == "future_letters_verification.md"
    assert config.scheduled_times == [time(8, 0), time(14, 0), time(20, 0)]
    assert config.window_minutes == 30
    assert config.cooldown_hours["self_diagnostic"] == 12
    assert config.cooldown_hours["scheduled"] == 5
    assert config.compact_max_delivered_keep == 50
    assert config.compact_max_total_size_kb == 8
    assert config.compact_max_age_days == 30
    assert config.metrics_enabled is True
    assert config.max_hours_without_delivery == 24


def test_config_env_override():
    """Test environment variable override."""
    os.environ["FUTURE_LETTERS_WINDOW_MINUTES"] = "45"
    os.environ["FUTURE_LETTERS_COMPACT_MAX_DELIVERED_KEEP"] = "100"

    try:
        config = FutureLettersConfig()
        assert config.window_minutes == 45
        assert config.compact_max_delivered_keep == 100
    finally:
        del os.environ["FUTURE_LETTERS_WINDOW_MINUTES"]
        del os.environ["FUTURE_LETTERS_COMPACT_MAX_DELIVERED_KEEP"]


def test_config_scheduled_times_parsing():
    """Test scheduled times are parsed correctly."""
    config = FutureLettersConfig()

    # Should be time objects
    from datetime import time
    assert all(isinstance(t, time) for t in config.scheduled_times)
    assert config.scheduled_times[0] == time(8, 0)
    assert config.scheduled_times[1] == time(14, 0)
    assert config.scheduled_times[2] == time(20, 0)
