"""
Unit tests for Teleological Configuration (Phase 3.1)
"""

import pytest
from datetime import time
from pathlib import Path

from autonomy_core.config import AutonomyConfig, load_config
from autonomy_core.teleological_config import (
    TeleologicalConfig,
    CONFIG,
    get_prers_mapping,
    load_prers_mapping,
    PRERS_MAPPING,
)


class TestTeleologicalConfig:
    """Test TeleologicalConfig dataclass."""

    def test_config_is_frozen(self):
        """Test that TeleologicalConfig is frozen (immutable)."""
        config = TeleologicalConfig()
        with pytest.raises(Exception):
            config.ATROPHY_WARNING_RATE = 0.99

    def test_default_values(self):
        """Test all default values are set correctly."""
        config = TeleologicalConfig()

        # Timezone & Scheduling
        assert config.TIMEZONE.key == "UTC"
        assert config.SCHEDULED_TIMES == (time(8, 0), time(14, 0), time(20, 0))
        assert config.SCHEDULED_WINDOW_MINUTES == 15

        # Goal Generator Thresholds
        assert config.ATROPHY_WARNING_RATE == 0.5
        assert config.CRITICAL_ATROPHY_RATE == 0.1
        assert config.ETHICAL_IDLE_THRESHOLD_HOURS == 6.0
        assert config.ETHICAL_CRITICAL_IDLE_HOURS == 12.0
        assert config.NEGATIVE_VALENCE_THRESHOLD == -0.3
        assert config.VALENCE_COLLAPSE_MIN_MOTIVES == 2
        assert config.HIGH_ERROR_THRESHOLD == 0.25
        assert config.PRER11_ACTIVATION_BASELINE == 0.5

        # Goal Monitor Thresholds
        assert config.VALENCE_RECOVERY_THRESHOLD == -0.1
        assert config.PREDICTION_ERROR_RECOVERY == 0.1
        assert config.ATROPHY_RECOVERY_RATE == 1.0
        assert config.VALENCE_ABANDON_THRESHOLD == -0.5
        assert config.PREDICTION_ERROR_ABANDON == 0.5

        # Delivery Scheduler Thresholds
        assert config.FORMATION_RATE_CRITICAL == 0.1
        assert config.FORMATION_RATE_WARNING == 0.5
        assert config.VALENCE_COLLAPSE_THRESHOLD == 2
        assert config.PREDICTION_ERROR_THRESHOLD == 0.25

        # Cooldowns (populated in __post_init__)
        assert config.COOLDOWN_HOURS is not None
        assert config.COOLDOWN_HOURS["self_diagnostic"] == 12
        assert config.COOLDOWN_HOURS["scheduled"] == 5

        # Anti-starvation
        assert config.MAX_HOURS_WITHOUT_DELIVERY == 24

        # Feature flags
        assert config.TELEOLOGICAL_ENABLED is True
        assert config.LEGACY_CRON_FALLBACK is True

        # Metrics
        assert config.METRICS_ENABLED is True
        assert config.METRICS_PATH == "~/.hermes/metrics/future_letters_delivery.jsonl"

        # Persistence
        assert config.TELEOLOGICAL_STORAGE_PATH == "~/.hermes/teleological_state.json"

        # Agenda TTL
        assert config.PENDING_TTL_SECONDS == 3600
        assert config.CLARIFY_TTL_SECONDS == 86400
        assert config.DENIED_TTL_SECONDS == 604800

    def test_convenience_exports(self):
        """Test convenience exports match config."""
        from autonomy_core.teleological_config import (
            ATROPHY_WARNING_RATE,
            CRITICAL_ATROPHY_RATE,
            ETHICAL_IDLE_THRESHOLD,
            ETHICAL_CRITICAL_IDLE_HOURS,
            NEGATIVE_VALENCE_THRESHOLD,
            HIGH_ERROR_THRESHOLD,
            FORMATION_RATE_CRITICAL,
            FORMATION_RATE_WARNING,
            VALENCE_RECOVERY_THRESHOLD,
            VALENCE_ABANDON_THRESHOLD,
            PREDICTION_ERROR_RECOVERY,
            PREDICTION_ERROR_ABANDON,
            ATROPHY_RECOVERY_RATE,
            COOLDOWN_HOURS,
            MAX_HOURS_WITHOUT_DELIVERY,
            TELEOLOGICAL_ENABLED,
            LEGACY_CRON_FALLBACK,
            PRER11_ACTIVATION_BASELINE,
            METRICS_ENABLED,
            METRICS_PATH,
            TELEOLOGICAL_STORAGE_PATH,
            PENDING_TTL_SECONDS,
            CLARIFY_TTL_SECONDS,
            DENIED_TTL_SECONDS,
        )

        assert ATROPHY_WARNING_RATE == CONFIG.ATROPHY_WARNING_RATE
        assert CRITICAL_ATROPHY_RATE == CONFIG.CRITICAL_ATROPHY_RATE
        assert ETHICAL_IDLE_THRESHOLD == CONFIG.ETHICAL_IDLE_THRESHOLD_HOURS
        assert ETHICAL_CRITICAL_IDLE_HOURS == CONFIG.ETHICAL_CRITICAL_IDLE_HOURS
        assert NEGATIVE_VALENCE_THRESHOLD == CONFIG.NEGATIVE_VALENCE_THRESHOLD
        assert HIGH_ERROR_THRESHOLD == CONFIG.HIGH_ERROR_THRESHOLD
        assert FORMATION_RATE_CRITICAL == CONFIG.FORMATION_RATE_CRITICAL
        assert FORMATION_RATE_WARNING == CONFIG.FORMATION_RATE_WARNING
        assert VALENCE_RECOVERY_THRESHOLD == CONFIG.VALENCE_RECOVERY_THRESHOLD
        assert VALENCE_ABANDON_THRESHOLD == CONFIG.VALENCE_ABANDON_THRESHOLD
        assert PREDICTION_ERROR_RECOVERY == CONFIG.PREDICTION_ERROR_RECOVERY
        assert PREDICTION_ERROR_ABANDON == CONFIG.PREDICTION_ERROR_ABANDON
        assert ATROPHY_RECOVERY_RATE == CONFIG.ATROPHY_RECOVERY_RATE
        assert COOLDOWN_HOURS == CONFIG.COOLDOWN_HOURS
        assert MAX_HOURS_WITHOUT_DELIVERY == CONFIG.MAX_HOURS_WITHOUT_DELIVERY
        assert TELEOLOGICAL_ENABLED == CONFIG.TELEOLOGICAL_ENABLED
        assert LEGACY_CRON_FALLBACK == CONFIG.LEGACY_CRON_FALLBACK
        assert PRER11_ACTIVATION_BASELINE == CONFIG.PRER11_ACTIVATION_BASELINE
        assert METRICS_ENABLED == CONFIG.METRICS_ENABLED
        assert METRICS_PATH == CONFIG.METRICS_PATH
        assert TELEOLOGICAL_STORAGE_PATH == CONFIG.TELEOLOGICAL_STORAGE_PATH
        assert PENDING_TTL_SECONDS == CONFIG.PENDING_TTL_SECONDS
        assert CLARIFY_TTL_SECONDS == CONFIG.CLARIFY_TTL_SECONDS
        assert DENIED_TTL_SECONDS == CONFIG.DENIED_TTL_SECONDS


class TestTeleologicalYAMLLoading:
    """Test teleological.yaml loading via AutonomyConfig."""

    def test_teleological_path_exists(self):
        """Test that teleological.yaml exists at expected path."""
        config = AutonomyConfig()
        assert config.teleological_path.exists()

    def test_load_teleological_config(self):
        """Test loading teleological.yaml returns dict with all keys."""
        config = AutonomyConfig()
        teleological = config.load_teleological_config()

        assert isinstance(teleological, dict)
        assert "timezone" in teleological
        assert "scheduled_times" in teleological
        assert "atrophy_warning_rate" in teleological
        assert "critical_atrophy_rate" in teleological
        assert "ethical_idle_threshold_hours" in teleological
        assert "ethical_critical_idle_hours" in teleological
        assert "negative_valence_threshold" in teleological
        assert "high_error_threshold" in teleological
        assert "prer11_activation_baseline" in teleological
        assert "valence_recovery_threshold" in teleological
        assert "prediction_error_recovery" in teleological
        assert "atrophy_recovery_rate" in teleological
        assert "valence_abandon_threshold" in teleological
        assert "prediction_error_abandon" in teleological
        assert "cooldown_hours" in teleological
        assert "teleological_storage_path" in teleological
        assert "pending_ttl_seconds" in teleological
        assert "clarify_ttl_seconds" in teleological
        assert "denied_ttl_seconds" in teleological

    def test_teleological_properties_accessible(self):
        """Test all teleological properties are accessible via AutonomyConfig."""
        config = AutonomyConfig()

        # All properties should return values without error
        assert config.teleological_scheduled_times == ["08:00", "14:00", "20:00"]
        assert config.teleological_scheduled_window_minutes == 15
        assert config.teleological_atrophy_warning_rate == 0.5
        assert config.teleological_critical_atrophy_rate == 0.1
        assert config.teleological_ethical_idle_threshold_hours == 6.0
        assert config.teleological_ethical_critical_idle_hours == 12.0
        assert config.teleological_negative_valence_threshold == -0.3
        assert config.teleological_valence_collapse_min_motives == 2
        assert config.teleological_high_error_threshold == 0.25
        assert config.teleological_prer11_activation_baseline == 0.5
        assert config.teleological_valence_recovery_threshold == -0.1
        assert config.teleological_prediction_error_recovery == 0.1
        assert config.teleological_atrophy_recovery_rate == 1.0
        assert config.teleological_valence_abandon_threshold == -0.5
        assert config.teleological_prediction_error_abandon == 0.5
        assert config.teleological_formation_rate_critical == 0.1
        assert config.teleological_formation_rate_warning == 0.5
        assert config.teleological_valence_collapse_threshold == 2
        assert config.teleological_prediction_error_threshold == 0.25
        assert isinstance(config.teleological_cooldown_hours, dict)
        assert config.teleological_max_hours_without_delivery == 24
        assert config.teleological_enabled is True
        assert config.teleological_legacy_cron_fallback is True
        assert config.teleological_metrics_enabled is True
        assert config.teleological_metrics_path == "~/.hermes/metrics/future_letters_delivery.jsonl"
        assert config.teleological_storage_path == "~/.hermes/teleological_state.json"
        assert config.teleological_pending_ttl_seconds == 3600
        assert config.teleological_clarify_ttl_seconds == 86400
        assert config.teleological_denied_ttl_seconds == 604800

    def test_reload_configs_clears_teleological_cache(self):
        """Test reload_configs clears and reloads teleological cache."""
        config = AutonomyConfig()
        # Load once to populate cache
        _ = config.load_teleological_config()
        assert config._teleological_cache is not None
        cache_before = config._teleological_cache

        # Reload should clear and repopulate cache
        config.reload_configs()
        # Cache should be repopulated (not None)
        assert config._teleological_cache is not None
        # But it should be a new dict object
        assert config._teleological_cache is not cache_before

    def test_load_teleological_alias(self):
        """Test load_teleological() is an alias for load_teleological_config() (3.1.4)."""
        config = AutonomyConfig()
        assert config.load_teleological() == config.load_teleological_config()


class TestPRERSMapping:
    """Test PRERS mapping loading."""

    def test_prers_mapping_file_exists(self):
        """Test prers_mapping.yaml exists."""
        config_path = Path(__file__).parent.parent / "config" / "prers_mapping.yaml"
        assert config_path.exists()

    def test_load_prers_mapping(self):
        """Test loading PRERS mapping returns dict with all sources."""
        mapping = load_prers_mapping()

        assert isinstance(mapping, dict)
        # Core sources
        assert "atrophy" in mapping
        assert "ethical_idle" in mapping
        assert "self_diagnostic" in mapping
        assert "valence" in mapping
        assert "error_pressure" in mapping
        assert "prer11" in mapping
        assert "maintenance" in mapping
        # Future-Letters sources
        assert "letter_scheduled" in mapping
        assert "verification_report" in mapping
        assert "meaning_sharing" in mapping
        assert "meaning_sharing_alt" in mapping
        # Epistemic
        assert "epistemic" in mapping
        # Intrinsic
        assert "intrinsic_desire" in mapping
        # Letter delivery
        assert "letter_delivery" in mapping
        assert "letter_reflection" in mapping

        # All values should be lists of PRER strings
        for source, prers in mapping.items():
            assert isinstance(prers, list)
            for prer in prers:
                assert isinstance(prer, str)
                assert prer.startswith("PRER-")

    def test_get_prers_mapping_cached(self):
        """Test get_prers_mapping uses cache."""
        # First call loads
        mapping1 = get_prers_mapping()
        # Second call should return cached
        mapping2 = get_prers_mapping()
        assert mapping1 is mapping2  # Same object (cached)

    def test_prers_mapping_completeness(self):
        """Test PRERS mapping covers all expected goal sources."""
        mapping = get_prers_mapping()

        # Atrophy should have PRER-11, PRER-7, PRER-4
        assert "PRER-11" in mapping["atrophy"]
        assert "PRER-7" in mapping["atrophy"]
        assert "PRER-4" in mapping["atrophy"]

        # Self-diagnostic should have PRER-2,6,9,10
        assert "PRER-2" in mapping["self_diagnostic"]
        assert "PRER-6" in mapping["self_diagnostic"]
        assert "PRER-9" in mapping["self_diagnostic"]
        assert "PRER-10" in mapping["self_diagnostic"]

        # Epistemic should have multiple PRERs
        assert len(mapping["epistemic"]) >= 4

    def test_prers_mapping_module_export(self):
        """Test PRERS_MAPPING module attribute resolves lazily from YAML (3.1.3).

        The module-level PRERS_MAPPING export is served via PEP 562 __getattr__
        and must return the actual YAML mapping, not an empty dict.
        """
        import autonomy_core.teleological_config as tc

        assert tc.PRERS_MAPPING == get_prers_mapping()
        assert len(tc.PRERS_MAPPING) > 0
        assert "atrophy" in tc.PRERS_MAPPING

    def test_meaning_engine_uses_single_source(self):
        """Test meaning.py _source_to_prers resolves from prers_mapping.yaml (3.1.3)."""
        from autonomy_core.meaning import _source_to_prers

        mapping = get_prers_mapping()
        for source in ("atrophy", "ethical_idle", "letter_scheduled", "self_diagnostic"):
            assert _source_to_prers(source) == mapping[source]
        # Unknown sources keep the historical fallback
        assert _source_to_prers("unknown_source_xyz") == ["PRER-11"]


class TestConfigIntegration:
    """Integration tests for config loading."""

    def test_load_config_from_yaml(self):
        """Test load_config works with config.yaml."""
        config_path = Path(__file__).parent.parent.parent / "config.yaml"
        if config_path.exists():
            config = load_config(config_path)
            assert isinstance(config, AutonomyConfig)
            assert config.teleological_path.exists()

    def test_singleton_config(self):
        """Test CONFIG singleton exists."""
        assert CONFIG is not None
        assert isinstance(CONFIG, TeleologicalConfig)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])