
import pytest

from autonomy_core.config import AutonomyConfig, load_config


class TestAutonomyConfig:
    def test_default_values(self):
        config = AutonomyConfig()
        assert config.tick_interval == 30
        assert config.scheduled_times == ["08:00", "14:00", "20:00"]
        assert config.cooldown_hours == {"CRITICAL": 0, "HIGH": 2, "MEDIUM": 4, "LOW": 8}
        assert config.compact_max_delivered_keep == 50
        assert config.compact_max_total_size_kb == 8
        assert config.stress_threshold_high == 0.7
        assert config.stress_threshold_critical == 0.85
        assert config.governance_enabled is True
        assert config.desire_cycle_interval_hours == 6
        assert config.dream_cycle_interval_hours == 24

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_TICK_INTERVAL", "60")
        monkeypatch.setenv("AUTONOMY_STRESS_THRESHOLD_HIGH", "0.8")
        monkeypatch.setenv("AUTONOMY_GOVERNANCE_ENABLED", "false")

        config = AutonomyConfig()
        assert config.tick_interval == 60
        assert config.stress_threshold_high == 0.8
        assert config.governance_enabled is False

    def test_validation_tick_interval(self):
        with pytest.raises(ValueError):
            AutonomyConfig(tick_interval=0)

    def test_validation_stress_threshold(self):
        with pytest.raises(ValueError):
            AutonomyConfig(stress_threshold_high=1.5)

    def test_validation_cooldown_hours(self):
        config = AutonomyConfig(cooldown_hours={"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3})
        assert config.cooldown_hours["HIGH"] == 1


class TestLoadConfig:
    def test_load_from_yaml(self, tmp_path):
        yaml_content = """
tick_interval: 45
stress_threshold_high: 0.6
governance_enabled: false
"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        config = load_config(config_path)
        assert config.tick_interval == 45
        assert config.stress_threshold_high == 0.6
        assert config.governance_enabled is False

    def test_load_missing_file_returns_defaults(self, tmp_path):
        config = load_config(tmp_path / "nonexistent.yaml")
        assert config.tick_interval == 30

    def test_env_takes_priority_over_yaml(self, tmp_path, monkeypatch):
        yaml_content = "tick_interval: 45\n"
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        monkeypatch.setenv("AUTONOMY_TICK_INTERVAL", "60")
        config = load_config(config_path)
        assert config.tick_interval == 60
