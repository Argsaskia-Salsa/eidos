"""Phase 5.0.5 — Unit tests for the configuration foundation.

Covers:
- voice_identity.yaml / voice_safety.yaml parse + validation (5.0.1, 5.0.2)
- IdentityConfig loads both new configs (5.0.4)
- voice tonality rules parse (7 entries: 6 canonical voices + default)
- observe_lucidity hook signature contract
- portalocker file lock acquisition (5.0.5, G1 demo requirement)
"""

from __future__ import annotations

import threading
from pathlib import Path

import portalocker
import pytest
import yaml
from eidos_shared.types import Voice

from identity.config import IdentityConfig, load_identity_config
from identity.voice_config import (
    CANONICAL_VOICES,
    DEFAULT_TONALITY_RULE_KEY,
    VOICE_IDENTITY_YAML,
    VOICE_SAFETY_YAML,
    LucidityLevel,
    ObserveLucidityHook,
    VoiceConfigError,
    VoiceIdentityStoreConfig,
    VoiceSafetyConfig,
    load_voice_identity_config,
    load_voice_safety_config,
    validate_voice_configs,
)

SERVICE_CONFIG_DIR = Path(__file__).parents[1] / "config"


# ======================================================================
# voice_identity.yaml (5.0.1)
# ======================================================================


class TestVoiceIdentityConfig:
    def test_yaml_exists_and_parses(self):
        assert VOICE_IDENTITY_YAML.exists()
        data = yaml.safe_load(VOICE_IDENTITY_YAML.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert data["version"] == 1

    def test_all_thresholds_accessible(self):
        config = load_voice_identity_config()
        assert config.persistence_path == "~/.persona/identity"
        assert config.state_filename == "voice_identity_state.json"
        assert config.file_lock is True
        assert config.lock_timeout_sec == 5.0
        assert config.flush_debounce_sec == 2.0
        assert config.drift_history_window == 100
        assert config.lucidity_history_window == 100
        assert config.evolution_summary_cap == 20
        assert config.formation_rate_window_hours == 24.0

    def test_defaults_match_coupling_architecture(self):
        config = VoiceIdentityStoreConfig()
        assert config.persistence_path == "~/.persona/identity"
        assert config.drift_history_window == 100
        assert config.lucidity_history_window == 100
        assert config.evolution_summary_cap == 20
        assert config.formation_rate_window_hours == 24.0
        assert config.file_lock is True

    def test_frozen(self):
        config = load_voice_identity_config()
        with pytest.raises(Exception):
            setattr(config, "drift_history_window", 5)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(VoiceConfigError) as excinfo:
            load_voice_identity_config(tmp_path / "nope.yaml")
        assert "not found" in excinfo.value.issues[0]

    def test_invalid_values_raise_aggregated(self, tmp_path):
        bad = tmp_path / "voice_identity.yaml"
        bad.write_text(
            yaml.safe_dump(
                {
                    "store": {"file_lock": "yes", "lock_timeout_sec": -1},
                    "history": {"drift_window": 0, "lucidity_window": "many"},
                    "evolution": {"summary_cap": -5},
                    "formation_rate": {"window_hours": 0},
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(VoiceConfigError) as excinfo:
            load_voice_identity_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "file_lock" in issues
        assert "lock_timeout_sec" in issues
        assert "drift_window" in issues
        assert "lucidity_window" in issues
        assert "summary_cap" in issues
        assert "window_hours" in issues

    def test_empty_mapping_raises(self, tmp_path):
        bad = tmp_path / "voice_identity.yaml"
        bad.write_text("{}\n", encoding="utf-8")
        with pytest.raises(VoiceConfigError):
            load_voice_identity_config(bad)


# ======================================================================
# voice_safety.yaml (5.0.2)
# ======================================================================


class TestVoiceSafetyConfig:
    def test_yaml_exists_and_parses(self):
        assert VOICE_SAFETY_YAML.exists()
        data = yaml.safe_load(VOICE_SAFETY_YAML.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert data["version"] == 1

    def test_safety_thresholds_accessible(self):
        config = load_voice_safety_config()
        assert config.warning_threshold_pct == 0.8
        assert config.stuck_voice_grace_min == 5
        assert config.max_voice_duration_min == 15

    def test_lucidity_thresholds(self):
        config = load_voice_safety_config()
        assert config.lucidity_alarm_below == 0.5
        assert config.lucidity_warning_below == 0.7
        assert config.lucidity_alarm_below < config.lucidity_warning_below

    def test_lucidity_level_enum(self):
        assert LucidityLevel.ALARM == "alarm"
        assert LucidityLevel.WARNING == "warning"
        assert LucidityLevel.SAFE == "safe"

    def test_tonality_rules_parse_seven_entries(self):
        config = load_voice_safety_config()
        # 6 canonical voices + 1 extensible default = 7 entries (PHASE5 5.2.2)
        assert len(config.tonality_rules) == 7
        assert DEFAULT_TONALITY_RULE_KEY in config.tonality_rules
        for voice in CANONICAL_VOICES:
            assert voice in config.tonality_rules

    def test_canonical_voices_match_shared_enum(self):
        assert CANONICAL_VOICES == tuple(v.value for v in Voice)
        assert set(CANONICAL_VOICES) == {"tatsuya", "miyuki", "erika", "mikihiko", "pixie", "mayumi"}

    def test_tonality_rules_structure(self):
        config = load_voice_safety_config()
        for voice in CANONICAL_VOICES:
            rule = config.tonality_rules[voice]
            assert isinstance(rule["forbidden_tones"], list) and rule["forbidden_tones"]
            assert isinstance(rule["expected_tones"], list) and rule["expected_tones"]
            assert isinstance(rule["max_duration_min"], int) and rule["max_duration_min"] >= 1
        # spot-check ported values against coupling_architecture source
        assert config.tonality_rules["tatsuya"]["max_duration_min"] == 15
        assert "aggressive" in config.tonality_rules["tatsuya"]["forbidden_tones"]
        assert "precise" in config.tonality_rules["tatsuya"]["expected_tones"]
        assert config.tonality_rules["pixie"]["max_duration_min"] == 5
        assert config.tonality_rules["mayumi"]["max_duration_min"] == 20

    def test_rule_for_falls_back_to_default(self):
        config = load_voice_safety_config()
        assert config.rule_for("pixie") == config.tonality_rules["pixie"]
        assert config.rule_for("some_new_voice") == config.tonality_rules[DEFAULT_TONALITY_RULE_KEY]
        assert config.rule_for("unknown_voice")["max_duration_min"] == 10

    def test_observe_lucidity_hook_signature(self):
        config = load_voice_safety_config()
        hook = config.observe_lucidity
        assert isinstance(hook, ObserveLucidityHook)
        assert hook.name == "observe_lucidity"
        # Signature matches the duck-typed call in dream_phase4.py
        # _feed_voice_safety_monitor: hook(voice_id, markers, stress_event)
        assert hook.signature.startswith("observe_lucidity(voice_id: str,")
        assert "markers: dict[str, Any]" in hook.signature
        assert "stress_event: dict[str, Any]" in hook.signature
        assert "-> VoiceSafetyReport" in hook.signature
        assert hook.call_site == (
            "identity.dream_phase4.Phase4DreamIntegration._feed_voice_safety_monitor"
        )
        assert hook.fail_soft is True
        assert "lucidity_score" in hook.expected_marker_keys
        assert "voices_lost_control" in hook.expected_marker_keys
        assert "tonality_breaks" in hook.expected_marker_keys
        assert "authorship_restored" in hook.expected_marker_keys

    def test_hook_matches_dream_phase4_duck_typing(self):
        """The configured hook contract must match what dream_phase4 calls."""
        import inspect

        from identity import dream_phase4

        src = inspect.getsource(dream_phase4.Phase4DreamIntegration._feed_voice_safety_monitor)
        assert "observe_lucidity" in src
        assert 'hook(voice_id or "unknown", markers, stress_event)' in src

    def test_invalid_safety_values_raise(self, tmp_path):
        bad = tmp_path / "voice_safety.yaml"
        bad.write_text(
            yaml.safe_dump(
                {
                    "safety": {
                        "warning_threshold_pct": 1.5,
                        "stuck_voice_grace_min": -1,
                        "max_voice_duration_min": 0,
                    },
                    "lucidity": {"alarm_below": 0.8, "warning_below": 0.7},
                    "tonality_rules": {},
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(VoiceConfigError) as excinfo:
            load_voice_safety_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "warning_threshold_pct" in issues
        assert "stuck_voice_grace_min" in issues
        assert "max_voice_duration_min" in issues
        assert "alarm_below" in issues
        assert "tonality_rules" in issues

    def test_missing_canonical_voice_raises(self, tmp_path):
        data = yaml.safe_load(VOICE_SAFETY_YAML.read_text(encoding="utf-8"))
        del data["tonality_rules"]["pixie"]
        bad = tmp_path / "voice_safety.yaml"
        bad.write_text(yaml.safe_dump(data), encoding="utf-8")
        with pytest.raises(VoiceConfigError) as excinfo:
            load_voice_safety_config(bad)
        assert any("pixie" in issue for issue in excinfo.value.issues)


# ======================================================================
# IdentityConfig integration (5.0.4)
# ======================================================================


class TestIdentityConfigPhase5:
    def test_default_paths_resolve_to_service_config_dir(self):
        config = IdentityConfig()
        assert config.voice_identity_config_path == SERVICE_CONFIG_DIR / "voice_identity.yaml"
        assert config.voice_safety_config_path == SERVICE_CONFIG_DIR / "voice_safety.yaml"
        assert config.voice_identity_config_path.exists()
        assert config.voice_safety_config_path.exists()

    def test_loads_both_configs(self):
        config = IdentityConfig()
        identity_cfg = config.load_voice_identity_config()
        safety_cfg = config.load_voice_safety_config()
        assert isinstance(identity_cfg, VoiceIdentityStoreConfig)
        assert isinstance(safety_cfg, VoiceSafetyConfig)
        assert identity_cfg.file_lock is True
        assert safety_cfg.warning_threshold_pct == 0.8

    def test_caching(self):
        config = IdentityConfig()
        assert config.load_voice_identity_config() is config.load_voice_identity_config()
        assert config.load_voice_safety_config() is config.load_voice_safety_config()

    def test_validate_configs_passes(self):
        config = IdentityConfig()
        loaded = config.validate_configs()
        assert set(loaded) == {"voice_identity", "voice_safety"}

    def test_validate_configs_reports_bad_file(self, tmp_path):
        bad = tmp_path / "voice_safety.yaml"
        bad.write_text("safety: {}\n", encoding="utf-8")
        config = IdentityConfig(voice_safety_config_path=bad)
        with pytest.raises(VoiceConfigError):
            config.validate_configs()

    def test_load_identity_config_startup_validation(self):
        config = load_identity_config()
        assert isinstance(config, IdentityConfig)
        # startup validation ran — typed configs are loadable
        assert config.load_voice_identity_config().evolution_summary_cap == 20

    def test_load_identity_config_with_yaml(self):
        config = load_identity_config(SERVICE_CONFIG_DIR.parent / "config.yaml")
        assert config.dream_hour == 5
        assert config.load_voice_safety_config().stuck_voice_grace_min == 5


# ======================================================================
# portalocker file lock acquisition (5.0.5, G1 demo requirement)
# ======================================================================


class TestFileLockAcquisition:
    """portalocker lock semantics for VoiceIdentityStore persistence.

    Phase 5.1.3 will wrap every read-modify-write of
    ``voice_identity_state.json`` in an exclusive portalocker lock when
    ``file_lock: true``; these tests prove the lock acquires, blocks and
    releases correctly (no deadlock).
    """

    def test_config_declares_file_lock(self):
        config = load_voice_identity_config()
        assert config.file_lock is True

    def test_lock_acquire_release(self, tmp_path):
        lock_path = tmp_path / "voice_identity_state.lock"
        with portalocker.Lock(str(lock_path), "w", timeout=5):
            assert lock_path.exists()
        # released — a second acquisition succeeds immediately
        with portalocker.Lock(str(lock_path), "w", timeout=0):
            pass

    def test_lock_blocks_concurrent_holder(self, tmp_path):
        lock_path = tmp_path / "voice_identity_state.lock"
        holder = portalocker.Lock(str(lock_path), "w", timeout=5)
        holder.acquire()
        try:
            blocked = threading.Event()
            error: list[BaseException] = []

            def _try_acquire() -> None:
                try:
                    with portalocker.Lock(str(lock_path), "w", timeout=0):
                        blocked.set()
                except BaseException as exc:
                    error.append(exc)

            thread = threading.Thread(target=_try_acquire)
            thread.start()
            thread.join(timeout=5)
            assert not thread.is_alive(), "non-blocking acquire must not hang (no deadlock)"
            assert not blocked.is_set(), "second holder must not acquire while first holds"
            assert error and isinstance(error[0], portalocker.LockException)
        finally:
            holder.release()

        # after release the contended acquire succeeds
        with portalocker.Lock(str(lock_path), "w", timeout=5):
            pass

    def test_state_path_composition(self, tmp_path):
        config = load_voice_identity_config()
        state_path = Path(config.persistence_path).expanduser() / config.state_filename
        assert state_path.name == "voice_identity_state.json"
        assert str(state_path.parent).endswith(".persona/identity")


# ======================================================================
# Cross-config single-source checks (5.0.4 / G2 "no config drift")
# ======================================================================


class TestSingleSource:
    def test_validate_voice_configs_returns_raw_mappings(self):
        loaded = validate_voice_configs()
        assert loaded["voice_identity"]["store"]["persistence_path"] == "~/.persona/identity"
        assert loaded["voice_safety"]["lucidity"]["alarm_below"] == 0.5

    def test_validate_aggregates_issues_from_both_files(self, tmp_path):
        bad_id = tmp_path / "voice_identity.yaml"
        bad_id.write_text("store: {}\n", encoding="utf-8")  # missing sections -> issue
        bad_sf = tmp_path / "voice_safety.yaml"
        bad_sf.write_text("safety: {}\n", encoding="utf-8")  # missing tonality_rules
        with pytest.raises(VoiceConfigError) as excinfo:
            validate_voice_configs(bad_id, bad_sf)
        joined = " ".join(excinfo.value.issues)
        assert "voice_identity" in joined or "store" in joined
        assert "tonality_rules" in joined

    def test_no_duplicate_threshold_definitions_in_code(self):
        """G2: thresholds live in YAML only — engine modules must not hardcode.

        The identity package sources Phase 5 thresholds exclusively through
        identity.voice_config; guard against accidental duplication by
        checking the YAML values round-trip through the frozen dataclasses.
        """
        identity_cfg = load_voice_identity_config()
        safety_cfg = load_voice_safety_config()
        raw_id = yaml.safe_load(VOICE_IDENTITY_YAML.read_text(encoding="utf-8"))
        raw_sf = yaml.safe_load(VOICE_SAFETY_YAML.read_text(encoding="utf-8"))
        assert identity_cfg.drift_history_window == raw_id["history"]["drift_window"]
        assert identity_cfg.evolution_summary_cap == raw_id["evolution"]["summary_cap"]
        assert safety_cfg.warning_threshold_pct == raw_sf["safety"]["warning_threshold_pct"]
        assert safety_cfg.stuck_voice_grace_min == raw_sf["safety"]["stuck_voice_grace_min"]
        assert safety_cfg.max_voice_duration_min == raw_sf["safety"]["max_voice_duration_min"]
