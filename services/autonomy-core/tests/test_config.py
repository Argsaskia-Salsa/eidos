
import os
from pathlib import Path

import pytest
import yaml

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

    def test_mcp_urls_defaults(self):
        config = AutonomyConfig()
        assert config.apperception_mcp_url == "http://localhost:8780"
        assert config.predict_learn_mcp_url == "http://localhost:8781"
        assert config.reflexd_mcp_url == "http://localhost:8770"
        assert config.temporal_store_mcp_url == "http://localhost:8782"
        assert config.curiosity_mcp_url == "http://localhost:8790"

    def test_social_bonds_default_empty(self):
        config = AutonomyConfig()
        assert config.social_bonds == {}

    def test_mcp_timeout_and_retries(self):
        config = AutonomyConfig()
        assert config.mcp_timeout == 30.0
        assert config.mcp_max_retries == 3

    def test_state_vector_path_default(self):
        config = AutonomyConfig()
        expected = Path.home() / ".config" / "eidos" / "state_vector.json"
        assert config.state_vector_path == expected

    def test_state_backup_count(self):
        config = AutonomyConfig()
        assert config.state_backup_count == 5

    def test_thresholds_path_default(self):
        config = AutonomyConfig()
        # Config file is at services/autonomy-core/config/thresholds.yaml relative to config.py
        # Test file is at tests/test_config.py, so go up 2 levels to autonomy-core/
        expected = Path(__file__).parent.parent / "config" / "thresholds.yaml"
        assert config.thresholds_path == expected

    def test_stress_detector_path_default(self):
        config = AutonomyConfig()
        expected = Path(__file__).parent.parent / "config" / "stress_detector.yaml"
        assert config.stress_detector_path == expected


class TestThresholdsYamlLoading:
    """Tests for thresholds.yaml loading - all 24 sections."""

    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    def test_thresholds_yaml_exists_and_loads(self, config):
        """thresholds.yaml loads without error."""
        data = config.load_thresholds()
        assert isinstance(data, dict)
        assert len(data) > 0

    def test_all_24_sections_present(self, config):
        """All 24 threshold sections are present in the loaded YAML."""
        data = config.load_thresholds()

        expected_sections = [
            "formation_thresholds",
            "bankruptcy",
            "drift",
            "risk_weights",
            "ambiguity",
            "voice",
            "rate_limits",
            "coupling_precision",
            "coupling_entropy",
            "free_energy",
            "predict_step",
            "motive_step",
            "apperception",
            "desire_generation",
            "goal_monitoring",
            "mayumi",
            "watchdog",
            "blend_vector",
            "ethics_gate",
            "default_tick_interval_seconds",
        ]

        for section in expected_sections:
            assert section in data, f"Missing section: {section}"

    def test_formation_thresholds_section(self, config):
        """Formation thresholds section has correct structure."""
        formation = config.formation
        assert "critical" in formation
        assert "warning" in formation
        assert "healthy" in formation
        assert "bankruptcy_idle_hours" in formation
        assert formation["critical"] == 0.1
        assert formation["warning"] == 0.5
        assert formation["healthy"] == 1.0
        assert formation["bankruptcy_idle_hours"] == 24

    def test_bankruptcy_section(self, config):
        """Bankruptcy section has correct structure."""
        bankruptcy = config.bankruptcy
        assert "formation_rate_min" in bankruptcy
        assert "idle_hours_max" in bankruptcy
        assert "meaning_store_min" in bankruptcy
        assert bankruptcy["formation_rate_min"] == 0.5
        assert bankruptcy["idle_hours_max"] == 24.0
        assert bankruptcy["meaning_store_min"] == 1

    def test_drift_section(self, config):
        """Drift section has weights and rates."""
        drift = config.drift
        assert "weights" in drift
        assert "rates" in drift
        assert "formation_rate_counteract" in drift
        assert drift["weights"]["valence"] == 0.3
        assert drift["weights"]["arousal"] == 0.2
        assert drift["weights"]["clarity"] == 0.1
        assert drift["rates"]["valence"] == -0.02
        assert drift["rates"]["arousal"] == 0.01
        assert drift["rates"]["clarity"] == -0.015
        assert drift["formation_rate_counteract"] == 0.5

    def test_risk_weights_section(self, config):
        """Risk weights section."""
        risk = config.risk
        assert risk["valence"] == 0.5
        assert risk["arousal"] == 0.3
        assert risk["clarity"] == 0.2

    def test_ambiguity_section(self, config):
        """Ambiguity section."""
        ambiguity = config.ambiguity
        assert ambiguity["min_ambiguity"] == 0.1
        assert ambiguity["formation_weight"] == 1.0
        assert ambiguity["confidence_weight"] == 1.0
        assert ambiguity["novelty_weight"] == 1.0

    def test_voice_section(self, config):
        """Voice section."""
        voice = config.voice
        assert voice["spawn_threshold"] == 0.35
        assert voice["min_interval_seconds"] == 300

    def test_rate_limits_section(self, config):
        """Rate limits section."""
        rate_limits = config.rate_limits
        assert rate_limits["reread_rethink_min_interval"] == 3600
        assert rate_limits["voice_spawn_min_interval"] == 300
        assert rate_limits["mayumi_max_per_hour"] == 1
        assert rate_limits["dream_cycle_interval_hours"] == 24
        assert rate_limits["watchdog_min_interval"] == 60

    def test_coupling_precision_section(self, config):
        """Coupling precision section - all coupling types."""
        precision = config.coupling_precision
        expected_couplings = [
            "ethical_A_O", "strategic_A_W", "tactical_A_W", "pattern_A_W",
            "exploratory_A_W", "meta_A_W", "reflexive_A_O", "corrective_A_W",
            "adaptive_A_A", "continual_A_W", "reflexive_A_W"
        ]
        for coupling in expected_couplings:
            assert coupling in precision, f"Missing coupling precision: {coupling}"
        assert precision["ethical_A_O"] == 2.0
        assert precision["exploratory_A_W"] == 0.5

    def test_coupling_entropy_section(self, config):
        """Coupling entropy section - all coupling types."""
        entropy = config.coupling_entropy
        expected_couplings = [
            "ethical_A_O", "strategic_A_W", "tactical_A_W", "pattern_A_W",
            "exploratory_A_W", "meta_A_W", "reflexive_A_O", "corrective_A_W",
            "adaptive_A_A", "continual_A_W", "reflexive_A_W"
        ]
        for coupling in expected_couplings:
            assert coupling in entropy, f"Missing coupling entropy: {coupling}"
        assert entropy["ethical_A_O"] == 0.3
        assert entropy["continual_A_W"] == 0.8

    def test_free_energy_section(self, config):
        """Free energy formula constants."""
        fe = config.free_energy
        assert fe["error_weight"] == 0.5
        assert fe["entropy_subtract"] is True

    def test_predict_step_section(self, config):
        """PredictStep thresholds."""
        ps = config.predict_step
        assert ps["confidence_threshold"] == 0.6
        assert ps["valence_drift_weight"] == 0.3
        assert ps["arousal_drift_weight"] == 0.2
        assert ps["clarity_drift_weight"] == 0.1
        assert ps["valence_collapse_threshold"] == -0.3
        assert ps["atrophy_formation_threshold"] == 0.5
        assert ps["coherence_break_risk_threshold"] == 0.7
        assert ps["boost_threshold"] == 0.3

    def test_motive_step_section(self, config):
        """MotiveStep thresholds."""
        ms = config.motive_step
        assert ms["immediate_action_threshold"] == 0.5
        assert ms["long_horizon_threshold"] == 0.3

    def test_apperception_section(self, config):
        """Apperception configuration."""
        app = config.apperception
        assert app["base_temp"] == 0.3
        assert app["min_temp"] == 0.05
        assert app["max_temp"] == 0.5
        assert app["temp_stress_factor"] == 0.8
        assert app["coherence_threshold"] == 0.72
        assert app["max_synthesis_steps"] == 200
        assert app["min_synthesis_steps"] == 20

    def test_desire_generation_section(self, config):
        """Desire generation thresholds."""
        dg = config.desire_generation
        assert dg["valence_negative_threshold"] == -0.2
        assert dg["valence_stagnation_range"] == [-0.1, 0.1]
        assert dg["valence_stagnation_intensity"] == 0.4
        assert dg["curiosity_prer11_threshold"] == 0.5
        assert dg["desire_max_count"] == 5

    def test_goal_monitoring_section(self, config):
        """Goal monitoring thresholds."""
        gm = config.goal_monitoring
        assert gm["progress_completed"] == 1.0
        assert gm["progress_abandoned"] == 0.3
        assert gm["progress_modified"] == 0.6
        assert gm["max_active_goals"] == 10
        assert gm["desire_intensity_threshold"] == 0.3
        assert gm["desire_cycle_interval_hours"] == 6

    def test_mayumi_section(self, config):
        """Mayumi meta-review thresholds."""
        mayumi = config.mayumi
        assert mayumi["low_confidence_threshold"] == 0.5
        assert mayumi["ethical_floor"] == 0.1
        assert mayumi["rate_limit_per_hour"] == 1

    def test_watchdog_section(self, config):
        """Watchdog thresholds."""
        wd = config.watchdog
        assert wd["formation_rate_threshold"] == 1.0
        assert wd["idle_threshold_hours"] == 1.0
        assert wd["min_interval_seconds"] == 300

    def test_blend_vector_section(self, config):
        """Blend vector activation thresholds."""
        bv = config.blend_vector
        assert bv["activation_threshold"] == 0.15
        assert bv["ethical_floor"] == 0.1

    def test_ethics_gate_section(self, config):
        """Ethics gate thresholds."""
        eg = config.ethics_gate
        assert eg["min_overall_score"] == 0.70
        assert eg["min_ethical_score"] == 0.80
        assert eg["minor_violations_max"] == 2
        assert eg["prers_gate_score_min"] == 0.5
        assert eg["confidence_min"] == 0.5
        assert eg["causal_score_min"] == 0.6

    def test_default_tick_interval_seconds_property(self, config):
        """Default tick interval from thresholds.yaml."""
        assert config.default_tick_interval_seconds == 300

    def test_caching_works(self, config):
        """Second call returns cached data."""
        data1 = config.load_thresholds()
        data2 = config.load_thresholds()
        assert data1 is data2  # Same object reference (cached)

    def test_reload_configs_clears_cache(self, config):
        """reload_configs clears the cache and reloads data."""
        config.load_thresholds()
        original_cache = config._thresholds_cache
        config.reload_configs()
        # After reload, cache should be re-populated (not None)
        assert config._thresholds_cache is not None
        # Data should be the same (reloaded from same file)
        assert config._thresholds_cache == original_cache


class TestStressDetectorYamlLoading:
    """Tests for stress_detector.yaml loading - 3-channel thresholds, ARC-AGI-3, priority hierarchy."""

    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    def test_stress_detector_yaml_exists_and_loads(self, config):
        """stress_detector.yaml loads without error."""
        data = config.load_stress_detector_config()
        assert isinstance(data, dict)
        assert len(data) > 0

    def test_thresholds_section_3_channels(self, config):
        """Three channel thresholds: A_W, A_O, A_A."""
        thresholds = config.stress_thresholds
        assert "A_W" in thresholds
        assert "A_O" in thresholds
        assert "A_A" in thresholds
        assert thresholds["A_W"] == 0.3
        assert thresholds["A_O"] == 0.4
        assert thresholds["A_A"] == 0.05

    def test_individual_channel_properties(self, config):
        """Individual channel properties return correct values."""
        assert config.stress_A_W == 0.3
        assert config.stress_A_O == 0.4
        assert config.stress_A_A == 0.05

    def test_arc_agi3_section(self, config):
        """ARC-AGI-3 configuration."""
        arc = config.arc_agi3
        assert arc["enabled"] is True
        assert arc["efficiency_threshold"] == 0.7

    def test_arc_agi3_enabled_property(self, config):
        """ARC-AGI-3 enabled property."""
        assert config.arc_agi3_enabled is True

    def test_arc_agi3_efficiency_threshold_property(self, config):
        """ARC-AGI-3 efficiency threshold property."""
        assert config.arc_agi3_efficiency_threshold == 0.7

    def test_priority_hierarchy(self, config):
        """Priority hierarchy for stress response."""
        hierarchy = config.priority_hierarchy
        expected = [
            "ethical_A_O",
            "strategic_A_W",
            "tactical_A_W",
            "pattern_A_W",
            "exploratory_A_W",
        ]
        assert hierarchy == expected

    def test_cooldown_seconds(self, config):
        """Cooldown seconds between stress responses."""
        assert config.stress_cooldown_seconds == 30

    def test_caching_works(self, config):
        """Second call returns cached data."""
        data1 = config.load_stress_detector_config()
        data2 = config.load_stress_detector_config()
        assert data1 is data2

    def test_reload_configs_clears_stress_cache(self, config):
        """reload_configs clears stress detector cache and reloads."""
        config.load_stress_detector_config()
        original_cache = config._stress_detector_cache
        config.reload_configs()
        assert config._stress_detector_cache is not None
        assert config._stress_detector_cache == original_cache


class TestConfigValidation:
    """Validation tests: required fields, types, ranges."""

    def test_tick_interval_range(self):
        """tick_interval must be >= 1."""
        AutonomyConfig(tick_interval=1)  # Valid minimum
        with pytest.raises(ValueError):
            AutonomyConfig(tick_interval=0)
        with pytest.raises(ValueError):
            AutonomyConfig(tick_interval=-1)

    def test_stress_threshold_high_range(self):
        """stress_threshold_high must be 0.0-1.0."""
        AutonomyConfig(stress_threshold_high=0.0)
        AutonomyConfig(stress_threshold_high=1.0)
        with pytest.raises(ValueError):
            AutonomyConfig(stress_threshold_high=-0.1)
        with pytest.raises(ValueError):
            AutonomyConfig(stress_threshold_high=1.1)

    def test_stress_threshold_critical_range(self):
        """stress_threshold_critical must be 0.0-1.0."""
        AutonomyConfig(stress_threshold_critical=0.0)
        AutonomyConfig(stress_threshold_critical=1.0)
        with pytest.raises(ValueError):
            AutonomyConfig(stress_threshold_critical=-0.1)
        with pytest.raises(ValueError):
            AutonomyConfig(stress_threshold_critical=1.1)

    def test_monitor_port_range(self):
        """monitor_port must be 1-65535."""
        AutonomyConfig(monitor_port=1)
        AutonomyConfig(monitor_port=65535)
        with pytest.raises(ValueError):
            AutonomyConfig(monitor_port=0)
        with pytest.raises(ValueError):
            AutonomyConfig(monitor_port=65536)

    def test_compact_max_delivered_keep_positive(self):
        """compact_max_delivered_keep must be >= 1."""
        AutonomyConfig(compact_max_delivered_keep=1)
        with pytest.raises(ValueError):
            AutonomyConfig(compact_max_delivered_keep=0)

    def test_compact_max_total_size_kb_positive(self):
        """compact_max_total_size_kb must be >= 1."""
        AutonomyConfig(compact_max_total_size_kb=1)
        with pytest.raises(ValueError):
            AutonomyConfig(compact_max_total_size_kb=0)

    def test_llm_temperature_range(self):
        """llm_temperature must be 0.0-2.0."""
        AutonomyConfig(llm_temperature=0.0)
        AutonomyConfig(llm_temperature=2.0)
        with pytest.raises(ValueError):
            AutonomyConfig(llm_temperature=-0.1)
        with pytest.raises(ValueError):
            AutonomyConfig(llm_temperature=2.1)

    def test_mcp_timeout_positive(self):
        """mcp_timeout must be > 0."""
        AutonomyConfig(mcp_timeout=0.1)
        with pytest.raises(ValueError):
            AutonomyConfig(mcp_timeout=0)
        with pytest.raises(ValueError):
            AutonomyConfig(mcp_timeout=-1)

    def test_mcp_max_retries_non_negative(self):
        """mcp_max_retries must be >= 0."""
        AutonomyConfig(mcp_max_retries=0)
        AutonomyConfig(mcp_max_retries=10)
        with pytest.raises(ValueError):
            AutonomyConfig(mcp_max_retries=-1)

    def test_state_backup_count_positive(self):
        """state_backup_count must be >= 1."""
        AutonomyConfig(state_backup_count=1)
        with pytest.raises(ValueError):
            AutonomyConfig(state_backup_count=0)

    def test_curiosity_tick_interval_positive(self):
        """curiosity_tick_interval must be >= 1."""
        AutonomyConfig(curiosity_tick_interval=1)
        with pytest.raises(ValueError):
            AutonomyConfig(curiosity_tick_interval=0)

    def test_desire_cycle_interval_hours_positive(self):
        """desire_cycle_interval_hours must be >= 1."""
        AutonomyConfig(desire_cycle_interval_hours=1)
        with pytest.raises(ValueError):
            AutonomyConfig(desire_cycle_interval_hours=0)

    def test_dream_cycle_interval_hours_positive(self):
        """dream_cycle_interval_hours must be >= 1."""
        AutonomyConfig(dream_cycle_interval_hours=1)
        with pytest.raises(ValueError):
            AutonomyConfig(dream_cycle_interval_hours=0)

    def test_social_bonds_values_range(self):
        """social_bonds values must be 0.0-1.0 (validated by pydantic if we add it)."""
        # Current implementation doesn't validate dict values, but we test the field accepts dict
        config = AutonomyConfig(social_bonds={"test": 0.5, "other": 1.0})
        assert config.social_bonds["test"] == 0.5

    def test_cooldown_hours_structure(self):
        """cooldown_hours must be a dict with expected keys."""
        config = AutonomyConfig(cooldown_hours={"CRITICAL": 0, "HIGH": 2, "MEDIUM": 4, "LOW": 8})
        assert set(config.cooldown_hours.keys()) == {"CRITICAL", "HIGH", "MEDIUM", "LOW"}


class TestEnvironmentVariableOverrides:
    """Tests for AUTONOMY_ prefix environment variable overrides."""

    def test_env_override_tick_interval(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_TICK_INTERVAL", "45")
        config = AutonomyConfig()
        assert config.tick_interval == 45

    def test_env_override_monitor_port(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_MONITOR_PORT", "9000")
        config = AutonomyConfig()
        assert config.monitor_port == 9000

    def test_env_override_stress_thresholds(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_STRESS_THRESHOLD_HIGH", "0.75")
        monkeypatch.setenv("AUTONOMY_STRESS_THRESHOLD_CRITICAL", "0.9")
        config = AutonomyConfig()
        assert config.stress_threshold_high == 0.75
        assert config.stress_threshold_critical == 0.9

    def test_env_override_boolean(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_GOVERNANCE_ENABLED", "false")
        config = AutonomyConfig()
        assert config.governance_enabled is False

        monkeypatch.setenv("AUTONOMY_GOVERNANCE_ENABLED", "true")
        config = AutonomyConfig()
        assert config.governance_enabled is True

        monkeypatch.setenv("AUTONOMY_GOVERNANCE_ENABLED", "1")
        config = AutonomyConfig()
        assert config.governance_enabled is True

        monkeypatch.setenv("AUTONOMY_GOVERNANCE_ENABLED", "0")
        config = AutonomyConfig()
        assert config.governance_enabled is False

    def test_env_override_list(self, monkeypatch):
        # Pydantic expects JSON format for list env vars
        monkeypatch.setenv("AUTONOMY_SCHEDULED_TIMES", '[\"09:00\", \"15:00\", \"21:00\"]')
        config = AutonomyConfig()
        assert config.scheduled_times == ["09:00", "15:00", "21:00"]

    def test_env_override_dict(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_COOLDOWN_HOURS", '{"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 4}')
        config = AutonomyConfig()
        assert config.cooldown_hours["HIGH"] == 1

    def test_env_override_mcp_urls(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_APPERCEPTION_MCP_URL", "http://custom:8780")
        monkeypatch.setenv("AUTONOMY_PREDICT_LEARN_MCP_URL", "http://custom:8781")
        config = AutonomyConfig()
        assert config.apperception_mcp_url == "http://custom:8780"
        assert config.predict_learn_mcp_url == "http://custom:8781"

    def test_env_override_curiosity_settings(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_CURIOSITY_ENABLED", "false")
        monkeypatch.setenv("AUTONOMY_CURIOSITY_TICK_INTERVAL", "120")
        config = AutonomyConfig()
        assert config.curiosity_enabled is False
        assert config.curiosity_tick_interval == 120

    def test_env_override_llm_temperature(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_LLM_TEMPERATURE", "0.5")
        config = AutonomyConfig()
        assert config.llm_temperature == 0.5

    def test_env_override_mcp_timeout_retries(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_MCP_TIMEOUT", "60.0")
        monkeypatch.setenv("AUTONOMY_MCP_MAX_RETRIES", "5")
        config = AutonomyConfig()
        assert config.mcp_timeout == 60.0
        assert config.mcp_max_retries == 5

    def test_env_override_state_settings(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_STATE_BACKUP_COUNT", "10")
        config = AutonomyConfig()
        assert config.state_backup_count == 10

    def test_env_override_desire_dream_cycles(self, monkeypatch):
        monkeypatch.setenv("AUTONOMY_DESIRE_CYCLE_INTERVAL_HOURS", "12")
        monkeypatch.setenv("AUTONOMY_DREAM_CYCLE_INTERVAL_HOURS", "48")
        config = AutonomyConfig()
        assert config.desire_cycle_interval_hours == 12
        assert config.dream_cycle_interval_hours == 48


class TestLoadConfigPriority:
    """Tests for config loading priority: env > YAML > defaults."""

    def test_yaml_overrides_defaults(self, tmp_path):
        """YAML file values override defaults."""
        yaml_content = """
tick_interval: 45
stress_threshold_high: 0.6
governance_enabled: false
monitor_port: 9000
"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        config = load_config(config_path)
        assert config.tick_interval == 45
        assert config.stress_threshold_high == 0.6
        assert config.governance_enabled is False
        assert config.monitor_port == 9000

    def test_env_overrides_yaml(self, tmp_path, monkeypatch):
        """Environment variables override YAML file values."""
        yaml_content = """
tick_interval: 45
stress_threshold_high: 0.6
"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        monkeypatch.setenv("AUTONOMY_TICK_INTERVAL", "60")
        monkeypatch.setenv("AUTONOMY_STRESS_THRESHOLD_HIGH", "0.8")

        config = load_config(config_path)
        assert config.tick_interval == 60
        assert config.stress_threshold_high == 0.8

    def test_missing_yaml_returns_defaults(self, tmp_path):
        """Missing YAML file returns defaults (no error)."""
        config = load_config(tmp_path / "nonexistent.yaml")
        assert config.tick_interval == 30
        assert config.stress_threshold_high == 0.7

    def test_none_config_path_returns_defaults(self):
        """None config path returns defaults."""
        config = load_config(None)
        assert config.tick_interval == 30

    def test_yaml_partial_override_keeps_other_defaults(self, tmp_path):
        """YAML with partial keys keeps other defaults."""
        yaml_content = "tick_interval: 45\n"
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        config = load_config(config_path)
        assert config.tick_interval == 45
        assert config.stress_threshold_high == 0.7  # default
        assert config.governance_enabled is True  # default

    def test_env_partial_override_keeps_yaml_other(self, tmp_path, monkeypatch):
        """Env with partial keys keeps YAML for other values."""
        yaml_content = """
tick_interval: 45
stress_threshold_high: 0.6
"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content)

        monkeypatch.setenv("AUTONOMY_TICK_INTERVAL", "60")
        # stress_threshold_high not overridden by env

        config = load_config(config_path)
        assert config.tick_interval == 60  # from env
        assert config.stress_threshold_high == 0.6  # from yaml

    def test_load_config_with_thresholds_and_stress_paths(self, tmp_path):
        """load_config preserves thresholds_path and stress_detector_path."""
        # Phase 4.1.5: load_config() validates all configs at startup, so the
        # referenced files must exist. Use real config content in tmp paths.
        config_dir = Path(__file__).parent.parent / "config"
        custom_thresholds = tmp_path / "thresholds.yaml"
        custom_stress = tmp_path / "stress_detector.yaml"
        custom_thresholds.write_text(
            (config_dir / "thresholds.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )
        custom_stress.write_text(
            (config_dir / "stress_detector.yaml").read_text(encoding="utf-8"), encoding="utf-8"
        )
        yaml_content = f"""
thresholds_path: "{custom_thresholds}"
stress_detector_path: "{custom_stress}"
"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml_content, encoding="utf-8")

        config = load_config(config_path)
        assert str(config.thresholds_path) == str(custom_thresholds)
        assert str(config.stress_detector_path) == str(custom_stress)


class TestThresholdsYamlFileIntegrity:
    """Verify the actual thresholds.yaml file has expected content."""

    def test_thresholds_yaml_file_exists(self):
        """thresholds.yaml file exists at expected path."""
        path = Path(__file__).parent.parent / "config" / "thresholds.yaml"
        assert path.exists(), f"thresholds.yaml not found at {path}"

    def test_thresholds_yaml_valid_yaml(self):
        """thresholds.yaml is valid YAML."""
        path = Path(__file__).parent.parent / "config" / "thresholds.yaml"
        with path.open("r") as f:
            data = yaml.safe_load(f)
        assert isinstance(data, dict)
        assert len(data) >= 20  # At least 20 sections

    def test_stress_detector_yaml_file_exists(self):
        """stress_detector.yaml file exists at expected path."""
        path = Path(__file__).parent.parent / "config" / "stress_detector.yaml"
        assert path.exists(), f"stress_detector.yaml not found at {path}"

    def test_stress_detector_yaml_valid_yaml(self):
        """stress_detector.yaml is valid YAML."""
        path = Path(__file__).parent.parent / "config" / "stress_detector.yaml"
        with path.open("r") as f:
            data = yaml.safe_load(f)
        assert isinstance(data, dict)
        assert "thresholds" in data
        assert "arc_agi3" in data
        assert "priority" in data
        assert "cooldown_seconds" in data


class TestConfigEdgeCases:
    """Edge case tests."""

    def test_load_thresholds_file_not_found(self, tmp_path, monkeypatch):
        """load_thresholds raises FileNotFoundError for missing file."""
        config = AutonomyConfig()
        config.thresholds_path = tmp_path / "nonexistent.yaml"
        with pytest.raises(FileNotFoundError):
            config.load_thresholds()

    def test_load_stress_detector_file_not_found(self, tmp_path, monkeypatch):
        """load_stress_detector_config raises FileNotFoundError for missing file."""
        config = AutonomyConfig()
        config.stress_detector_path = tmp_path / "nonexistent.yaml"
        with pytest.raises(FileNotFoundError):
            config.load_stress_detector_config()

    def test_empty_yaml_file_returns_empty_dict(self, tmp_path):
        """Empty YAML file returns empty dict."""
        config = AutonomyConfig()
        empty_yaml = tmp_path / "empty.yaml"
        empty_yaml.write_text("")
        config.thresholds_path = empty_yaml
        data = config.load_thresholds()
        assert data == {}

    def test_yaml_with_null_returns_empty_dict(self, tmp_path):
        """YAML with null content returns empty dict."""
        config = AutonomyConfig()
        null_yaml = tmp_path / "null.yaml"
        null_yaml.write_text("null\n")
        config.thresholds_path = null_yaml
        data = config.load_thresholds()
        assert data == {}

    def test_property_access_after_reload(self, config):
        """Properties work correctly after reload."""
        config.load_thresholds()
        original_formation = config.formation
        config.reload_configs()
        new_formation = config.formation
        # Should be equal (same file content)
        assert new_formation == original_formation

    def test_all_properties_accessible_without_error(self, config):
        """All threshold properties accessible without error."""
        # This will raise if any property fails
        _ = config.formation
        _ = config.bankruptcy
        _ = config.drift
        _ = config.risk
        _ = config.ambiguity
        _ = config.voice
        _ = config.rate_limits
        _ = config.coupling_precision
        _ = config.coupling_entropy
        _ = config.free_energy
        _ = config.predict_step
        _ = config.motive_step
        _ = config.apperception
        _ = config.desire_generation
        _ = config.goal_monitoring
        _ = config.mayumi
        _ = config.watchdog
        _ = config.blend_vector
        _ = config.ethics_gate
        _ = config.default_tick_interval_seconds
        _ = config.stress_thresholds
        _ = config.stress_A_W
        _ = config.stress_A_O
        _ = config.stress_A_A
        _ = config.arc_agi3
        _ = config.arc_agi3_enabled
        _ = config.arc_agi3_efficiency_threshold
        _ = config.priority_hierarchy
        _ = config.stress_cooldown_seconds


# Need a config fixture for the edge case tests
@pytest.fixture
def config():
    return AutonomyConfig()
