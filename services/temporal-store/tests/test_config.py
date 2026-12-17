from pathlib import Path

from temporal_store.config import TemporalStoreConfig


class TestTemporalStoreConfig:
    def test_default_values(self, tmp_path, monkeypatch):
        # Hermetic defaults: pydantic-settings loads ".env" relative to CWD,
        # and the service's deployment .env overrides ALERT_TAGS
        # (audit 2026-12-17 §3.2: config drift vs pinned defaults). Run from
        # an empty dir so only code-level defaults apply.
        monkeypatch.chdir(tmp_path)
        config = TemporalStoreConfig()
        assert config.db_path == Path.home() / ".config" / "eidos" / "temporal.db"
        assert config.reconcile_interval_hours == 6
        assert len(config.tag_batches) == 19
        assert config.alert_tags == ["speech", "deadline", "meeting", "clan"]

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("RECONCILE_INTERVAL_HOURS", "12")
        monkeypatch.setenv("DB_PATH", "/custom/path/temporal.db")
        config = TemporalStoreConfig()
        assert config.reconcile_interval_hours == 12
        assert config.db_path == Path("/custom/path/temporal.db")

    def test_tag_batches_contains_expected_tags(self):
        config = TemporalStoreConfig()
        expected_tags = [
            "clan", "leo", "speech", "training", "meeting", "deadline",
            "future-letter", "bicameral", "dream", "user", "agent",
            "prediction", "forward_model", "autonomous_tick", "error",
            "decision", "commitment", "promise", "schedule"
        ]
        for tag in expected_tags:
            assert tag in config.tag_batches
