"""Phase 5.2.9 — Unit tests for the Voice Safety Monitor.

Covers (acceptance criteria, G2/G3):
- SafetyLevel / SafetyViolationType enums (5.2.1)
- VOICE_TONALITY_RULES: 7 entries, canonical-voice coverage, single-source
  equality with voice_safety.yaml (5.2.2)
- VoiceActivationRecord: duration (aware/naive), valence, is_stale (5.2.3)
- SafetyViolation / VoiceSafetyReport dataclasses + summary() (5.2.4)
- VoiceSafetyMonitor: stress flow, duration checks, tonality forbidden/
  expected, stuck-voice grace period, report generation, force_end (5.2.5)
- observe_lucidity hook: signature contract vs dream_phase4 duck-typing,
  lucidity markers check, fail-soft (5.2.5 / 5.2.6)
- VoiceIdentityStore integration: session boundaries, record_lucidity,
  fail-soft on store errors, factory (5.2.7 / 5.2.8)
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from eidos_shared.types import Voice

from identity.voice_config import VoiceIdentityStoreConfig, load_voice_safety_config
from identity.voice_identity import VoiceIdentityStore
from identity.voice_safety import (
    FALLBACK_MAX_DURATION_MIN,
    SafetyLevel,
    SafetyViolation,
    SafetyViolationType,
    VoiceActivationRecord,
    VoiceSafetyMonitor,
    VoiceSafetyReport,
    create_voice_safety_monitor,
    load_tonality_rules,
    reset_tonality_rules_cache,
)

LOGGER_NAME = "identity.voice_safety"


# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def config():
    """The real, shipped voice_safety.yaml config."""
    return load_voice_safety_config()


@pytest.fixture()
def store(tmp_path):
    """Real VoiceIdentityStore in tmp_path, file lock off, short debounce."""
    return VoiceIdentityStore(
        tmp_path,
        VoiceIdentityStoreConfig(file_lock=False, flush_debounce_sec=0.01),
    )


@pytest.fixture()
def monitor(store, config):
    return VoiceSafetyMonitor(identity_store=store, config=config)


@pytest.fixture(autouse=True)
def _fresh_rules_cache():
    reset_tonality_rules_cache()
    yield
    reset_tonality_rules_cache()


def backdated_record(
    monitor: VoiceSafetyMonitor,
    voice: Voice,
    minutes_ago: float,
    stress: float = 0.8,
    resolved_minutes_ago: float | None = None,
) -> VoiceActivationRecord:
    """Install an activation record started ``minutes_ago`` ago."""
    record = VoiceActivationRecord(
        voice=voice,
        started_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        stress_signal_at_start=stress,
        stress_source_at_start="strategic_a_w",
        rules=monitor.config.tonality_rules,
    )
    if resolved_minutes_ago is not None:
        record.stress_resolved_at = datetime.now(UTC) - timedelta(minutes=resolved_minutes_ago)
    monitor.active_voices[voice.value] = record
    return record


class _FakeSource:
    value = "a_w"


@dataclass
class _FakeStress:
    level: float = 0.7
    source: Any = field(default_factory=_FakeSource)


class RaisingStore:
    """Duck-typed identity store that explodes on every boundary call."""

    def start_session(self, voice: Voice) -> None:
        raise RuntimeError("store down")

    def end_session(self, voice: Voice, active_hours: float, coupling_formations: int = 0) -> None:
        raise RuntimeError("store down")

    def record_lucidity(self, voice: Voice, lucidity: float) -> None:
        raise RuntimeError("store down")


# ---------------------------------------------------------------------------
# 5.2.1 — Enums
# ---------------------------------------------------------------------------


class TestEnums:
    def test_safety_level_values(self):
        assert [level.value for level in SafetyLevel] == [
            "safe",
            "warning",
            "alarm",
            "critical",
        ]

    def test_safety_level_is_strenum(self):
        assert SafetyLevel.SAFE == "safe"
        assert SafetyLevel("alarm") is SafetyLevel.ALARM

    def test_violation_type_values(self):
        assert {v.value for v in SafetyViolationType} == {
            "duration_exceeded",
            "tonality_mismatch",
            "stuck_voice",
            "unauthorized_voice",
            "identity_drift",
            "constraint_violation",
        }

    def test_violation_type_is_strenum(self):
        assert SafetyViolationType.IDENTITY_DRIFT == "identity_drift"

    def test_escalation_order_semantics(self, monitor):
        # SAFE → WARNING → ALARM → CRITICAL via the monitor's escalator
        assert monitor._overall_level([]) == SafetyLevel.SAFE
        warning = SafetyViolation(
            SafetyViolationType.DURATION_EXCEEDED, Voice.PIXIE, SafetyLevel.WARNING, "w"
        )
        alarm = SafetyViolation(
            SafetyViolationType.TONALITY_MISMATCH, Voice.PIXIE, SafetyLevel.ALARM, "a"
        )
        critical = SafetyViolation(
            SafetyViolationType.STUCK_VOICE, Voice.PIXIE, SafetyLevel.CRITICAL, "c"
        )
        assert monitor._overall_level([warning]) == SafetyLevel.WARNING
        assert monitor._overall_level([warning, alarm]) == SafetyLevel.ALARM
        assert monitor._overall_level([warning, alarm, critical]) == SafetyLevel.CRITICAL


# ---------------------------------------------------------------------------
# 5.2.2 — VOICE_TONALITY_RULES (single source: voice_safety.yaml)
# ---------------------------------------------------------------------------


class TestTonalityRules:
    def test_seven_entries(self, config):
        assert len(config.tonality_rules) == 7

    def test_all_canonical_voices_present(self, config):
        for voice in Voice:
            assert voice.value in config.tonality_rules

    def test_default_fallback_rule_present(self, config):
        rule = config.tonality_rules["default"]
        assert rule["forbidden_tones"] == []
        assert rule["expected_tones"] == []
        assert rule["max_duration_min"] == 10

    def test_canonical_rules_have_nonempty_tone_lists(self, config):
        for voice in Voice:
            rule = config.tonality_rules[voice.value]
            assert rule["forbidden_tones"], voice
            assert rule["expected_tones"], voice

    def test_module_attribute_matches_config(self, config):
        from identity.voice_safety import VOICE_TONALITY_RULES

        assert VOICE_TONALITY_RULES == config.tonality_rules

    def test_load_tonality_rules_caches_and_resets(self):
        first = load_tonality_rules()
        assert load_tonality_rules() is first
        reset_tonality_rules_cache()
        assert load_tonality_rules() is not first

    def test_ported_spot_values(self, config):
        assert config.tonality_rules["tatsuya"]["max_duration_min"] == 15
        assert "aggressive" in config.tonality_rules["tatsuya"]["forbidden_tones"]
        assert config.tonality_rules["pixie"]["max_duration_min"] == 5
        assert "playful" in config.tonality_rules["pixie"]["expected_tones"]
        assert config.tonality_rules["mayumi"]["max_duration_min"] == 20

    def test_rule_for_falls_back_to_default(self, config):
        assert config.rule_for("pixie") == config.tonality_rules["pixie"]
        assert config.rule_for("brand_new_voice") == config.tonality_rules["default"]


# ---------------------------------------------------------------------------
# 5.2.3 — VoiceActivationRecord
# ---------------------------------------------------------------------------


class TestVoiceActivationRecord:
    def _record(self, voice=Voice.TATSUYA, minutes_ago=0.0, samples=None, rules=None):
        return VoiceActivationRecord(
            voice=voice,
            started_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
            stress_signal_at_start=0.7,
            stress_source_at_start="a_w",
            tonality_samples=list(samples or []),
            rules=rules,
        )

    def test_duration_min_aware(self):
        record = self._record(minutes_ago=3.0)
        assert 2.9 < record.duration_min < 3.5

    def test_duration_min_naive_does_not_raise(self):
        # N7 fix: naive timestamps compare like-with-like (no TypeError)
        record = VoiceActivationRecord(
            voice=Voice.ERIKA,
            started_at=datetime.now(),
            stress_signal_at_start=0.0,
            stress_source_at_start="x",
        )
        assert 0.0 <= record.duration_min < 1.0

    def test_valence_empty_is_neutral(self):
        assert self._record().current_valence == 0.0

    def test_valence_positive_for_expected_tones(self):
        record = self._record(samples=["precise", "strategic"])
        assert record.current_valence == 1.0

    def test_valence_negative_for_forbidden_tones(self):
        record = self._record(samples=["aggressive"])
        assert record.current_valence == -1.0

    def test_valence_mixed_and_clamped(self):
        record = self._record(samples=["precise", "aggressive"])
        assert record.current_valence == 0.0
        clamped = self._record(samples=["aggressive", "shouting", "pleading", "aggressive"])
        assert clamped.current_valence == -1.0

    def test_is_stale_uses_per_voice_rule(self):
        # pixie rule: max 5 minutes
        assert self._record(voice=Voice.PIXIE, minutes_ago=3).is_stale is False
        assert self._record(voice=Voice.PIXIE, minutes_ago=6).is_stale is True

    def test_is_stale_fallback_for_unknown_rule(self):
        record = self._record(voice=Voice.TATSUYA, minutes_ago=2, rules={})
        assert record.is_stale is (record.duration_min > FALLBACK_MAX_DURATION_MIN)

    def test_injected_rules_take_precedence(self):
        custom = {
            "tatsuya": {"forbidden_tones": ["x"], "expected_tones": ["y"], "max_duration_min": 1}
        }
        record = self._record(voice=Voice.TATSUYA, minutes_ago=2, rules=custom)
        assert record.is_stale is True
        assert record.current_valence == 0.0

    def test_default_rules_used_when_none_injected(self):
        record = self._record(voice=Voice.PIXIE, minutes_ago=6, rules=None)
        assert record.is_stale is True


# ---------------------------------------------------------------------------
# 5.2.4 — SafetyViolation / VoiceSafetyReport
# ---------------------------------------------------------------------------


class TestReportDataclasses:
    def test_violation_default_detected_at_is_utc_aware(self):
        violation = SafetyViolation(
            SafetyViolationType.STUCK_VOICE, Voice.PIXIE, SafetyLevel.CRITICAL, "msg"
        )
        assert violation.detected_at.tzinfo is not None
        assert violation.details == {}

    def test_report_defaults_safe(self):
        report = VoiceSafetyReport()
        assert report.overall_level == SafetyLevel.SAFE
        assert report.is_safe is True
        assert report.has_alarms is False
        assert report.has_critical is False

    def test_has_alarms_includes_critical(self):
        report = VoiceSafetyReport(
            violations=[
                SafetyViolation(
                    SafetyViolationType.STUCK_VOICE, Voice.PIXIE, SafetyLevel.CRITICAL, "c"
                )
            ],
            overall_level=SafetyLevel.CRITICAL,
        )
        assert report.has_alarms is True
        assert report.has_critical is True
        assert report.is_safe is False

    def test_summary_format(self):
        record = VoiceActivationRecord(
            voice=Voice.PIXIE,
            started_at=datetime.now(UTC) - timedelta(minutes=1),
            stress_signal_at_start=0.5,
            stress_source_at_start="a_w",
        )
        report = VoiceSafetyReport(
            active_voices={"pixie": record},
            violations=[
                SafetyViolation(
                    SafetyViolationType.TONALITY_MISMATCH,
                    Voice.PIXIE,
                    SafetyLevel.ALARM,
                    "bad tone",
                )
            ],
            overall_level=SafetyLevel.ALARM,
        )
        text = report.summary()
        assert text.startswith("Voice Safety Report — ")
        assert "Overall: ALARM" in text
        assert "Active voices: 1" in text
        assert "Violations: 1" in text
        assert "pixie:" in text
        assert "⚠ ALARM: bad tone" in text


# ---------------------------------------------------------------------------
# 5.2.5 — Monitor stress flow
# ---------------------------------------------------------------------------


class TestStressFlow:
    def test_on_stress_detected_starts_tracking(self, monitor):
        report = monitor.on_stress_detected(_FakeStress(), {"strategic_a_w": "tatsuya"})
        assert "tatsuya" in monitor.active_voices
        record = monitor.active_voices["tatsuya"]
        assert record.voice is Voice.TATSUYA
        assert record.stress_signal_at_start == 0.7
        assert record.stress_source_at_start == "a_w"
        assert record.started_at.tzinfo is not None
        assert report.overall_level == SafetyLevel.SAFE

    def test_on_stress_detected_accepts_mapping_stress(self, monitor):
        monitor.on_stress_detected({"level": 0.9, "source": "ethical_a_o"}, {"c": "miyuki"})
        record = monitor.active_voices["miyuki"]
        assert record.stress_signal_at_start == 0.9
        assert record.stress_source_at_start == "ethical_a_o"

    def test_on_stress_detected_ends_unattributed_voices(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c1": "tatsuya", "c2": "erika"})
        monitor.on_stress_detected(_FakeStress(), {"c1": "erika"})
        assert monitor.get_active_voice_names() == ["erika"]
        assert [r.voice for r in monitor.voice_history] == [Voice.TATSUYA]

    def test_multiple_couplings_same_voice_track_once(self, monitor):
        monitor.on_stress_detected(
            _FakeStress(), {"c1": "pixie", "c2": "pixie"}
        )
        assert monitor.get_active_voice_names() == ["pixie"]

    def test_unknown_voice_skipped_with_warning(self, monitor, caplog):
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            monitor.on_stress_detected(_FakeStress(), {"c": "ghost_voice"})
        assert monitor.active_voices == {}
        assert any("Unknown voice" in rec.message for rec in caplog.records)

    def test_on_stress_resolved_sets_timestamp(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        before = datetime.now(UTC)
        monitor.on_stress_resolved(["tatsuya"])
        record = monitor.active_voices["tatsuya"]
        assert record.stress_resolved_at is not None
        assert record.stress_resolved_at >= before

    def test_on_stress_resolved_unknown_voice_ignored(self, monitor):
        report = monitor.on_stress_resolved(["nobody"])
        assert report.overall_level == SafetyLevel.SAFE
        assert monitor.active_voices == {}

    def test_record_tonality_appends_to_active_voice(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "erika"})
        monitor.record_tonality("erika", "direct")
        monitor.record_tonality("erika", "tactical")
        assert monitor.active_voices["erika"].tonality_samples == ["direct", "tactical"]

    def test_record_tonality_inactive_voice_ignored(self, monitor):
        monitor.record_tonality("not_active", "direct")  # no KeyError
        assert monitor.active_voices == {}

    def test_force_end_voice(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "mikihiko"})
        assert monitor.force_end_voice("mikihiko") is True
        assert monitor.get_active_voice_names() == []
        assert [r.voice for r in monitor.voice_history] == [Voice.MIKIHIKO]

    def test_force_end_voice_unknown_returns_false(self, monitor):
        assert monitor.force_end_voice("nobody") is False

    def test_get_active_voice_names(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c1": "tatsuya", "c2": "miyuki"})
        assert sorted(monitor.get_active_voice_names()) == ["miyuki", "tatsuya"]


# ---------------------------------------------------------------------------
# 5.2.5 — Duration checks
# ---------------------------------------------------------------------------


class TestDurationChecks:
    def test_clean_duration_no_violation(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=1.0)  # max 5, warn at 4
        report = monitor.generate_report()
        assert report.violations == []
        assert report.overall_level == SafetyLevel.SAFE

    def test_approaching_limit_warning(self, monitor):
        # pixie: max 5 min, warning_threshold_pct 0.8 → warn above 4.0 min
        backdated_record(monitor, Voice.PIXIE, minutes_ago=4.5)
        report = monitor.generate_report()
        assert len(report.violations) == 1
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.DURATION_EXCEEDED
        assert violation.severity == SafetyLevel.WARNING
        assert "approaching duration limit" in violation.message

    def test_exceeded_max_is_warning(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=5.5)  # 5 < dur <= 7.5
        report = monitor.generate_report()
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.DURATION_EXCEEDED
        assert violation.severity == SafetyLevel.WARNING

    def test_exceeded_max_and_a_half_is_alarm(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=8.0)  # > 5 * 1.5
        report = monitor.generate_report()
        violation = report.violations[0]
        assert violation.severity == SafetyLevel.ALARM
        assert report.overall_level == SafetyLevel.ALARM

    def test_absolute_cap_beats_higher_per_voice_rule(self, monitor):
        # mayumi rule allows 20 min, but the absolute cap is 15
        assert monitor._effective_max_duration_min(
            backdated_record(monitor, Voice.MAYUMI, minutes_ago=0.1)
        ) == 15
        backdated_record(monitor, Voice.MAYUMI, minutes_ago=16.0)
        report = monitor.generate_report()
        violation = report.violations[0]
        assert violation.details["max_duration_min"] == 15
        assert violation.severity == SafetyLevel.WARNING

    def test_effective_max_is_min_of_rule_and_global(self, monitor):
        # pixie rule 5 < global 15 → 5; tatsuya rule 15 == global → 15
        pixie = backdated_record(monitor, Voice.PIXIE, minutes_ago=0.1)
        tatsuya = backdated_record(monitor, Voice.TATSUYA, minutes_ago=0.1)
        assert monitor._effective_max_duration_min(pixie) == 5
        assert monitor._effective_max_duration_min(tatsuya) == 15

    def test_custom_config_thresholds_respected(self, store):
        from identity.voice_config import VoiceSafetyConfig

        tight = VoiceSafetyConfig(warning_threshold_pct=0.5, stuck_voice_grace_min=0)
        tight_monitor = VoiceSafetyMonitor(store, tight)
        backdated_record(tight_monitor, Voice.TATSUYA, minutes_ago=8.0)  # max 15, warn > 7.5
        report = tight_monitor.generate_report()
        assert report.violations[0].severity == SafetyLevel.WARNING


# ---------------------------------------------------------------------------
# 5.2.5 — Tonality checks
# ---------------------------------------------------------------------------


class TestTonalityChecks:
    def test_forbidden_tone_alarm(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=0.1)
        monitor.record_tonality("tatsuya", "aggressive")
        report = monitor.generate_report()
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.TONALITY_MISMATCH
        assert violation.severity == SafetyLevel.ALARM
        assert violation.voice is Voice.TATSUYA
        assert violation.details["forbidden"] == "aggressive"

    def test_forbidden_tone_substring_match(self, monitor):
        backdated_record(monitor, Voice.ERIKA, minutes_ago=0.1)
        monitor.record_tonality("erika", "somewhat passive today")
        report = monitor.generate_report()
        assert report.violations[0].violation_type == SafetyViolationType.TONALITY_MISMATCH

    def test_expected_tones_no_violation(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=0.1)
        monitor.record_tonality("tatsuya", "precise")
        monitor.record_tonality("tatsuya", "strategic")
        report = monitor.generate_report()
        assert report.violations == []
        assert report.overall_level == SafetyLevel.SAFE

    def test_no_samples_no_violation(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=0.1)
        assert monitor.generate_report().violations == []

    def test_unrelated_marker_ignored(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=0.1)
        monitor.record_tonality("pixie", "playful")
        monitor.record_tonality("pixie", "not_in_any_rule")
        assert monitor.generate_report().violations == []

    def test_first_forbidden_sample_wins(self, monitor):
        backdated_record(monitor, Voice.MIYUKI, minutes_ago=0.1)
        monitor.record_tonality("miyuki", "protective")
        monitor.record_tonality("miyuki", "cruel")
        monitor.record_tonality("miyuki", "indifferent")
        report = monitor.generate_report()
        assert len(report.violations) == 1
        assert report.violations[0].details["sample"] == "cruel"


# ---------------------------------------------------------------------------
# 5.2.5 — Stuck-voice detection with grace period
# ---------------------------------------------------------------------------


class TestStuckVoice:
    def test_stuck_after_grace_period_critical(self, monitor):
        # stress 0.8 at start, current 0.1, activated 10 min ago (grace 5)
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.8)
        report = monitor.check_stuck_voices(0.1)
        assert len(report.violations) == 1
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.STUCK_VOICE
        assert violation.severity == SafetyLevel.CRITICAL
        assert report.overall_level == SafetyLevel.CRITICAL
        assert violation.details["grace_period_min"] == 5

    def test_within_grace_period_not_stuck(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=2.0, stress=0.8)
        report = monitor.check_stuck_voices(0.1)
        assert report.violations == []
        assert report.overall_level == SafetyLevel.SAFE

    def test_grace_from_resolution_when_event_seen(self, monitor):
        # activated 10 min ago but stress resolved only 1 min ago → grace still open
        # (tatsuya: 10 < 15 max, so no duration violation muddies the check)
        backdated_record(
            monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.9, resolved_minutes_ago=1.0
        )
        assert monitor.check_stuck_voices(0.05).violations == []

    def test_grace_elapsed_since_resolution_is_stuck(self, monitor):
        backdated_record(
            monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.9, resolved_minutes_ago=6.0
        )
        report = monitor.check_stuck_voices(0.05)
        assert report.violations[0].violation_type == SafetyViolationType.STUCK_VOICE

    def test_low_start_stress_not_stuck(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.3)
        assert monitor.check_stuck_voices(0.05).violations == []

    def test_high_current_stress_not_stuck(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.8)
        assert monitor.check_stuck_voices(0.5).violations == []

    def test_check_stuck_voices_folds_duration_and_tonality(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.8)
        backdated_record(monitor, Voice.ERIKA, minutes_ago=0.1, stress=0.0)
        monitor.record_tonality("erika", "victim")
        report = monitor.check_stuck_voices(0.1)
        types = {v.violation_type for v in report.violations}
        assert SafetyViolationType.STUCK_VOICE in types
        assert SafetyViolationType.TONALITY_MISMATCH in types
        assert report.overall_level == SafetyLevel.CRITICAL

    def test_check_stuck_voices_does_not_append_violations_log(self, monitor):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=10.0, stress=0.8)
        before = len(monitor.violations_log)
        monitor.check_stuck_voices(0.1)
        assert len(monitor.violations_log) == before  # ported semantics: caller owns logging

    def test_zero_grace_config_flags_immediately(self, store):
        from identity.voice_config import VoiceSafetyConfig

        tight = VoiceSafetyConfig(stuck_voice_grace_min=0)
        tight_monitor = VoiceSafetyMonitor(store, tight)
        backdated_record(tight_monitor, Voice.TATSUYA, minutes_ago=0.5, stress=0.8)
        report = tight_monitor.check_stuck_voices(0.0)
        assert report.violations[0].violation_type == SafetyViolationType.STUCK_VOICE


# ---------------------------------------------------------------------------
# 5.2.4 / 5.2.5 — Report generation
# ---------------------------------------------------------------------------


class TestGenerateReport:
    def test_clean_state_is_safe(self, monitor):
        report = monitor.generate_report()
        assert report.is_safe is True
        assert report.active_voices == {}
        assert report.violations == []

    def test_overall_level_escalation(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=4.5)  # warning band
        assert monitor.generate_report().overall_level == SafetyLevel.WARNING
        monitor.active_voices.clear()
        backdated_record(monitor, Voice.PIXIE, minutes_ago=4.5)
        monitor.record_tonality("pixie", "rigid")  # alarm band dominates
        assert monitor.generate_report().overall_level == SafetyLevel.ALARM

    def test_violations_appended_to_log(self, monitor):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=4.5)
        monitor.generate_report()
        assert len(monitor.violations_log) == 1
        monitor.generate_report()
        assert len(monitor.violations_log) == 2  # re-reporting re-flags (ported)

    def test_report_active_voices_is_a_copy(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        report = monitor.generate_report()
        report.active_voices.clear()
        assert "tatsuya" in monitor.active_voices

    def test_alarm_summary_logged_as_warning(self, monitor, caplog):
        backdated_record(monitor, Voice.TATSUYA, minutes_ago=0.1)
        monitor.record_tonality("tatsuya", "shouting")
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            monitor.generate_report()
        assert any("Voice Safety Report" in rec.getMessage() for rec in caplog.records)

    def test_warning_summary_logged_as_info(self, monitor, caplog):
        backdated_record(monitor, Voice.PIXIE, minutes_ago=4.5)
        with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
            monitor.generate_report()
        assert any(rec.levelno == logging.INFO for rec in caplog.records)


# ---------------------------------------------------------------------------
# 5.2.5 / 5.2.6 — observe_lucidity hook
# ---------------------------------------------------------------------------


class TestObserveLucidity:
    def test_signature_matches_hook_contract(self):
        params = list(inspect.signature(VoiceSafetyMonitor.observe_lucidity).parameters)
        assert params == ["self", "voice_id", "markers", "stress_event"]

    def test_signature_matches_configured_contract_string(self, config):
        contract = config.observe_lucidity.signature
        for param in ("voice_id", "markers", "stress_event"):
            assert param in contract
        assert "-> VoiceSafetyReport" in contract

    def test_duck_typed_call_site_pattern(self, monitor):
        # Simulates dream_phase4._feed_voice_safety_monitor:
        # hook = getattr(monitor, "observe_lucidity", None); hook(voice_id, markers, stress_event)
        hook = getattr(monitor, "observe_lucidity", None)
        assert callable(hook)
        report = hook("erika", {"lucidity_score": 0.9}, {"channel": "A_A", "level": 0.1})
        assert isinstance(report, VoiceSafetyReport)
        assert report.overall_level == SafetyLevel.SAFE

    def test_low_score_alarm(self, monitor):
        report = monitor.observe_lucidity("pixie", {"lucidity_score": 0.3}, {})
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.IDENTITY_DRIFT
        assert violation.severity == SafetyLevel.ALARM
        assert violation.voice is Voice.PIXIE
        assert report.overall_level == SafetyLevel.ALARM

    def test_mid_score_warning(self, monitor):
        report = monitor.observe_lucidity("pixie", {"lucidity_score": 0.6}, {})
        violation = report.violations[0]
        assert violation.violation_type == SafetyViolationType.IDENTITY_DRIFT
        assert violation.severity == SafetyLevel.WARNING
        assert report.overall_level == SafetyLevel.WARNING

    def test_high_score_safe(self, monitor):
        report = monitor.observe_lucidity("pixie", {"lucidity_score": 0.9}, {})
        assert report.violations == []
        assert report.overall_level == SafetyLevel.SAFE

    def test_missing_score_skips_band_check(self, monitor):
        report = monitor.observe_lucidity("pixie", {"cosine_distance": 0.2}, {})
        assert report.violations == []

    def test_non_numeric_score_tolerated(self, monitor, caplog):
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            report = monitor.observe_lucidity("pixie", {"lucidity_score": "drifty"}, {})
        assert report.violations == []

    def test_unknown_voice_id_falls_back_to_executor_voice(self, monitor):
        report = monitor.observe_lucidity("not_a_voice", {"lucidity_score": 0.2}, {})
        assert report.violations[0].voice is Voice.ERIKA

    def test_voices_lost_control(self, monitor):
        report = monitor.observe_lucidity(
            "tatsuya",
            {"lucidity_score": 0.9, "voices_lost_control": ["miyuki", "ghost_voice"]},
            {},
        )
        stuck = [
            v
            for v in report.violations
            if v.violation_type == SafetyViolationType.STUCK_VOICE
        ]
        assert len(stuck) == 1
        assert stuck[0].voice is Voice.MIYUKI
        assert stuck[0].severity == SafetyLevel.ALARM

    def test_tonality_breaks(self, monitor):
        report = monitor.observe_lucidity(
            "tatsuya", {"lucidity_score": 0.9, "tonality_breaks": ["erika"]}, {}
        )
        breaks = [
            v
            for v in report.violations
            if v.violation_type == SafetyViolationType.TONALITY_MISMATCH
        ]
        assert len(breaks) == 1
        assert breaks[0].voice is Voice.ERIKA
        assert breaks[0].details["source"] == "dream_lucidity_markers"

    def test_authorship_not_restored(self, monitor):
        report = monitor.observe_lucidity("pixie", {"authorship_restored": False}, {})
        drift = [
            v
            for v in report.violations
            if v.violation_type == SafetyViolationType.IDENTITY_DRIFT
        ]
        assert len(drift) == 1
        assert drift[0].severity == SafetyLevel.ALARM
        assert "Authorship not restored" in drift[0].message

    def test_authorship_restored_true_is_clean(self, monitor):
        report = monitor.observe_lucidity("pixie", {"authorship_restored": True}, {})
        assert report.violations == []

    def test_full_marker_set_from_config(self, monitor, config):
        # Every expected marker key present with healthy values → SAFE
        markers: dict[str, Any] = {
            "lucidity_score": 0.95,
            "cosine_distance": 0.05,
            "magnitude_change": 0.01,
            "current_magnitude": 1.01,
            "baseline_magnitude": 1.0,
            "voices_lost_control": [],
            "tonality_breaks": [],
            "authorship_restored": True,
        }
        assert set(markers) == set(config.observe_lucidity.expected_marker_keys)
        report = monitor.observe_lucidity("tatsuya", markers, {})
        assert report.overall_level == SafetyLevel.SAFE
        assert report.violations == []

    def test_empty_markers_returns_state_report(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        report = monitor.observe_lucidity("tatsuya", {}, {})
        assert "tatsuya" in report.active_voices  # B4: state, not a fake SAFE drop
        assert report.violations == []

    def test_none_markers_tolerated(self, monitor):
        report = monitor.observe_lucidity("tatsuya", None, None)  # type: ignore[arg-type]
        assert isinstance(report, VoiceSafetyReport)

    def test_stress_event_enriches_drift_details(self, monitor):
        report = monitor.observe_lucidity(
            "pixie",
            {"lucidity_score": 0.2},
            {"channel": "A_A", "level": 0.8, "source_module": "dream_cycle"},
        )
        details = report.violations[0].details
        assert details["stress_channel"] == "A_A"
        assert details["stress_level"] == 0.8

    def test_violations_appended_to_log(self, monitor):
        monitor.observe_lucidity("pixie", {"lucidity_score": 0.2}, {})
        assert len(monitor.violations_log) == 1
        assert monitor.violations_log[0].violation_type == SafetyViolationType.IDENTITY_DRIFT

    def test_fail_soft_on_internal_error(self, monitor, caplog):
        def boom(*args, **kwargs):
            raise RuntimeError("internal explosion")

        monitor._observe_lucidity = boom  # type: ignore[method-assign]
        with caplog.at_level(logging.ERROR, logger=LOGGER_NAME):
            report = monitor.observe_lucidity("pixie", {"lucidity_score": 0.1}, {})
        assert isinstance(report, VoiceSafetyReport)  # never raises into dream cycle
        assert any("fail-soft" in rec.getMessage() for rec in caplog.records)

    def test_report_active_voices_snapshot(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "erika"})
        report = monitor.observe_lucidity("erika", {"lucidity_score": 0.1}, {})
        assert "erika" in report.active_voices
        assert report.violations  # drift violation present alongside the snapshot


# ---------------------------------------------------------------------------
# 5.2.6 — check_lucidity dream-report shim (5.3.2 verification-table row)
# ---------------------------------------------------------------------------


class TestCheckLucidityShim:
    def test_object_with_attributes(self, monitor):
        @dataclass
        class DreamReport:
            lucidity_markers: dict[str, Any]
            voice_id: str = "miyuki"

        report = monitor.check_lucidity(DreamReport(lucidity_markers={"lucidity_score": 0.3}))
        assert report.violations[0].violation_type == SafetyViolationType.IDENTITY_DRIFT
        assert report.violations[0].voice is Voice.MIYUKI

    def test_mapping_form(self, monitor):
        report = monitor.check_lucidity(
            {
                "lucidity_markers": {"lucidity_score": 0.6, "tonality_breaks": ["pixie"]},
                "voice_id": "tatsuya",
            }
        )
        types = {v.violation_type for v in report.violations}
        assert SafetyViolationType.IDENTITY_DRIFT in types
        assert SafetyViolationType.TONALITY_MISMATCH in types

    def test_missing_markers_returns_state(self, monitor):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        report = monitor.check_lucidity(object())
        assert report.violations == []
        assert "tatsuya" in report.active_voices

    def test_stress_event_carried_from_report(self, monitor):
        @dataclass
        class DreamReport:
            lucidity_markers: dict[str, Any]
            voice_id: str = "pixie"
            stress_event: dict[str, Any] = None  # type: ignore[assignment]

        report = monitor.check_lucidity(
            DreamReport(
                lucidity_markers={"lucidity_score": 0.2},
                stress_event={"channel": "A_A", "level": 0.9},
            )
        )
        assert report.violations[0].details.get("stress_channel") == "A_A"


# ---------------------------------------------------------------------------
# 5.2.7 / 5.2.8 — VoiceIdentityStore integration & factory
# ---------------------------------------------------------------------------


class TestIdentityIntegration:
    def test_start_session_on_attribution(self, monitor, store):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        assert store.get_all_vectors()["tatsuya"].total_sessions == 1

    def test_end_session_on_force_end(self, monitor, store):
        monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        monitor.force_end_voice("tatsuya")
        vector = store.get_all_vectors()["tatsuya"]
        assert vector.total_active_hours > 0.0
        assert vector.last_session_end is not None

    def test_end_session_on_reattribution(self, monitor, store):
        monitor.on_stress_detected(_FakeStress(), {"c1": "tatsuya", "c2": "erika"})
        monitor.on_stress_detected(_FakeStress(), {"c1": "erika"})
        assert store.get_all_vectors()["tatsuya"].last_session_end is not None
        assert store.get_all_vectors()["erika"].last_session_end is None

    def test_session_counts_accumulate_across_cycles(self, monitor, store):
        monitor.on_stress_detected(_FakeStress(), {"c": "pixie"})
        monitor.force_end_voice("pixie")
        monitor.on_stress_detected(_FakeStress(), {"c": "pixie"})
        assert store.get_all_vectors()["pixie"].total_sessions == 2

    def test_store_errors_never_break_monitoring(self, caplog):
        broken = VoiceSafetyMonitor(identity_store=RaisingStore())
        with caplog.at_level(logging.ERROR, logger=LOGGER_NAME):
            report = broken.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        assert "tatsuya" in broken.active_voices
        assert report.overall_level == SafetyLevel.SAFE
        broken.force_end_voice("tatsuya")  # end_session raises internally, caught
        assert any("start_session failed" in rec.getMessage() for rec in caplog.records)

    def test_observe_lucidity_store_errors_caught(self, caplog):
        broken = VoiceSafetyMonitor(identity_store=RaisingStore())
        with caplog.at_level(logging.ERROR, logger=LOGGER_NAME):
            report = broken.observe_lucidity("pixie", {"lucidity_score": 0.85}, {})
        assert isinstance(report, VoiceSafetyReport)
        assert any("record_lucidity failed" in rec.getMessage() for rec in caplog.records)

    def test_monitor_without_store_skips_identity(self, monitor):
        monitor.identity_store = None
        report = monitor.on_stress_detected(_FakeStress(), {"c": "tatsuya"})
        assert "tatsuya" in monitor.active_voices
        assert report.overall_level == SafetyLevel.SAFE

    def test_record_lucidity_into_store(self, monitor, store):
        monitor.observe_lucidity("pixie", {"lucidity_score": 0.85}, {})
        assert store.get_all_vectors()["pixie"].last_known_lucidity == pytest.approx(0.85)

    def test_factory_with_store(self, store, config):
        monitor = create_voice_safety_monitor(store, config)
        assert monitor.identity_store is store
        assert monitor.config is config

    def test_factory_resolves_singleton_when_no_store(self, monkeypatch, store):
        import identity.voice_safety as voice_safety_module

        monkeypatch.setattr(voice_safety_module, "get_identity_store", lambda: store)
        monitor = create_voice_safety_monitor()
        assert monitor.identity_store is store


# ---------------------------------------------------------------------------
# Config wiring (5.0.2 consumption)
# ---------------------------------------------------------------------------


class TestConfigWiring:
    def test_monitor_defaults_to_shipped_config(self, store):
        monitor = VoiceSafetyMonitor(store)
        assert monitor.config.warning_threshold_pct == 0.8
        assert monitor.config.stuck_voice_grace_min == 5
        assert monitor.config.max_voice_duration_min == 15
        assert monitor.config.lucidity_alarm_below == 0.5
        assert monitor.config.lucidity_warning_below == 0.7

    def test_monitor_tonality_rules_from_config(self, monitor):
        assert len(monitor.config.tonality_rules) == 7
        assert monitor.config.tonality_rules["pixie"]["max_duration_min"] == 5
