"""Unit tests for VoiceStep (Epic 7.2.11) — threshold, spawn, rate limit."""

import time
from unittest.mock import MagicMock

from autonomy_core.steps import VoiceResult, VoiceStep
from autonomy_core.steps.constants import VOICE_COUPLING_MAP


def make_stress(level: float = 0.5, couplings=None, voice_id=None):
    stress = MagicMock()
    stress.level = level
    stress.source = "a_w"
    stress.coupling_type = "strategic_A_W"
    stress.voice_id = voice_id
    if couplings is not None:
        stress.couplings_affected = couplings
    return stress


class TestVoiceStepThreshold:
    """Acceptance 7.2.11: stress-triggered with a specified threshold."""

    def test_below_threshold_does_not_spawn(self):
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.35, voice_spawn_min_interval_s=0)

        result = step.execute(make_stress(0.2))

        assert isinstance(result, VoiceResult)
        assert result.spawned is False
        assert result.reason == "below_threshold"
        spawn.assert_not_called()

    def test_at_or_above_threshold_spawns(self):
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.35, voice_spawn_min_interval_s=0)

        result = step.execute(make_stress(0.5))

        assert result.spawned is True
        assert result.reason == "spawned"
        spawn.assert_called_once()
        assert "Stress level 0.50" in spawn.call_args[0][0]

    def test_default_threshold_from_yaml_constants(self):
        step = VoiceStep(voice_spawn_fn=MagicMock())
        assert step.voice_spawn_threshold == 0.35
        assert step.voice_spawn_min_interval_s == 300.0

    def test_config_section_overrides(self):
        config = {"voice": {"spawn_threshold": 0.6, "min_interval_seconds": 60}}
        step = VoiceStep(voice_spawn_fn=MagicMock(), config=config)
        assert step.voice_spawn_threshold == 0.6
        assert step.voice_spawn_min_interval_s == 60


class TestVoiceStepSpawning:
    def test_no_handler_fail_soft(self):
        step = VoiceStep(voice_spawn_threshold=0.1, voice_spawn_min_interval_s=0)

        result = step.execute(make_stress(0.5))

        assert result.spawned is False
        assert result.reason == "no_handler"

    def test_spawn_exception_reported_not_raised(self):
        spawn = MagicMock(side_effect=RuntimeError("identity down"))
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.1, voice_spawn_min_interval_s=0)

        result = step.execute(make_stress(0.5))

        assert result.spawned is False
        assert result.reason == "spawn_error"

    def test_voice_coupling_map_attribution(self):
        """VOICE_COUPLING_MAP: stress couplings → requested voices."""
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.1, voice_spawn_min_interval_s=0)

        result = step.execute(make_stress(0.5, couplings=["ethical_A_O", "pattern_A_W"]))

        assert "miyuki" in result.voices_requested
        assert "mikihiko" in result.voices_requested

    def test_task_text_includes_voice_attribution(self):
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.1, voice_spawn_min_interval_s=0)

        step.execute(make_stress(0.5, voice_id="pixie"))

        task = spawn.call_args[0][0]
        assert "pixie" in task


class TestVoiceStepRateLimit:
    def test_min_interval_blocks_second_spawn(self):
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.1, voice_spawn_min_interval_s=300)

        first = step.execute(make_stress(0.5))
        second = step.execute(make_stress(0.6))

        assert first.spawned is True
        assert second.spawned is False
        assert second.reason == "rate_limited"

    def test_zero_interval_allows_repeat_spawns(self):
        spawn = MagicMock()
        step = VoiceStep(voice_spawn_fn=spawn, voice_spawn_threshold=0.1, voice_spawn_min_interval_s=0)

        assert step.execute(make_stress(0.5)).spawned is True
        assert step.execute(make_stress(0.5)).spawned is True
        assert spawn.call_count == 2

    def test_injected_rate_limiters_preferred(self):
        limiters = MagicMock()
        limiters.check_voice_spawn.return_value = False
        spawn = MagicMock()
        step = VoiceStep(
            voice_spawn_fn=spawn,
            voice_spawn_threshold=0.1,
            voice_spawn_min_interval_s=0,
            rate_limiters=limiters,
        )

        result = step.execute(make_stress(0.5))

        limiters.check_voice_spawn.assert_called_once()
        assert result.reason == "rate_limited"
        spawn.assert_not_called()

    def test_map_covers_six_voices(self):
        assert len(VOICE_COUPLING_MAP) == 6
        assert VOICE_COUPLING_MAP["tatsuya"] == "strategic_A_W"
        assert VOICE_COUPLING_MAP["pixie"] == "exploratory_A_W"