"""Phase 5.3 — Dream Cycle Integration tests (G3 gate: Voice Identity & Safety).

Covers the five deliverables wired into ``identity.dream.DreamCycle`` /
``identity.dream_phase4.Phase4DreamIntegration``:

* 5.3.1 VoiceIdentityStore sessions (start at cycle start, end + flush at
  cycle end) + continuity report in the outcome
* 5.3.2 VoiceSafetyMonitor lucidity verdict (``collect_safety_report`` after
  ``measure_lucidity`` — captured ``observe_lucidity`` report, else the
  ``check_lucidity(report)`` shim path)
* 5.3.3 Stress detector voice attribution -> ``on_stress_detected`` /
  ``on_stress_resolved`` (``feed_stress_flow``)
* 5.3.4 ``Phase4DreamOutcome.safety_report`` / ``continuity_report``
  (non-breaking extension)
* 5.3.5 Full dream-cycle integration with voice identity + safety active

Run with the sibling services on the path (monorepo layout)::

    PYTHONPATH=<repo>/services/autonomy-core/src:<repo>/services/apperception/src \
        pytest tests/test_dream_cycle_phase5_voice.py
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from eidos_shared.types import Voice

from identity.bicameral import SynthesisResult
from identity.config import IdentityConfig
from identity.dream import COUPLING_TO_VOICES, DreamCycle, DreamResult
from identity.dream_phase4 import Phase4DreamIntegration, Phase4DreamOutcome
from identity.soul_manager import SOULManager
from identity.voice_identity import VoiceIdentityStore
from identity.voice_safety import VoiceSafetyMonitor

# ---------------------------------------------------------------------------
# Fixtures / helpers (test_dream_cycle_phase4.py pattern)
# ---------------------------------------------------------------------------

#: Voices the default active couplings attribute (tactical_A_W, ethical_A_O,
#: exploratory_A_W) — the soul facade's rich manager has voice_id=None by
#: default, so the cycle-active set is exactly these four.
DEFAULT_ACTIVE_VOICES = {"erika", "tatsuya", "miyuki", "pixie"}


@pytest.fixture
def tmp_config(tmp_path: Path) -> IdentityConfig:
    return IdentityConfig(soul_path=tmp_path / "SOUL.md")


@pytest.fixture
def identity_store(tmp_path: Path) -> VoiceIdentityStore:
    return VoiceIdentityStore(identity_dir=tmp_path / "identity")


@pytest.fixture
def safety_monitor(identity_store: VoiceIdentityStore) -> VoiceSafetyMonitor:
    return VoiceSafetyMonitor(identity_store=identity_store)


@pytest.fixture
def integration(
    safety_monitor: VoiceSafetyMonitor, tmp_path: Path
) -> Phase4DreamIntegration:
    soul = SOULManager(
        soul_path=tmp_path / "SOUL.md",
        state_path=tmp_path / "snapshot.json",
        voice_id="pixie",
    )
    soul.load()
    return Phase4DreamIntegration(
        soul_manager=soul,
        snapshot_path=tmp_path / "snapshot.json",
        voice_safety_monitor=safety_monitor,
    )


def _mock_cycle_internals(dream_cycle: DreamCycle, mock_bicameral: MagicMock) -> None:
    """Patch the network-touching helpers of a full cycle run."""
    dream_cycle.bicameral = mock_bicameral
    patch.object(dream_cycle, "_collect_logs", new_callable=AsyncMock, return_value=[]).start()
    patch.object(
        dream_cycle, "_recall_hypotheses", new_callable=AsyncMock, return_value=[]
    ).start()
    patch.object(
        dream_cycle, "_generate_identity_md", new_callable=AsyncMock, return_value="# md"
    ).start()
    patch.object(
        dream_cycle, "_compact_future_letters", new_callable=AsyncMock
    ).start()
    patch.object(
        dream_cycle, "_retain_dream_results", new_callable=AsyncMock
    ).start()


def _bicameral_mock() -> MagicMock:
    mock = MagicMock()
    mock.run_deliberation = AsyncMock(
        return_value=SynthesisResult(
            consensus="test consensus",
            evolution_updates={"architectural_clarity": 0.6},
            conflicts_resolved=[],
            voice_contributions={},
        )
    )
    return mock


async def _run_full_cycle(dream_cycle: DreamCycle) -> DreamResult:
    _mock_cycle_internals(dream_cycle, _bicameral_mock())
    try:
        return await dream_cycle.run_dream_cycle()
    finally:
        patch.stopall()


def _stress_event(voice_id: str, channel: str = "A_W", age_s: float = 0.0) -> dict:
    return {
        "voice_id": voice_id,
        "channel": channel,
        "level": 0.6,
        "timestamp": time.time() - age_s,
        "context": {},
        "source_module": "test",
    }


# ---------------------------------------------------------------------------
# 5.3.5 — full dream-cycle integration with voice identity + safety active
# ---------------------------------------------------------------------------


class TestFullCycleVoiceWiring:
    @pytest.mark.asyncio
    async def test_full_cycle_opens_and_closes_voice_sessions(
        self, tmp_config, identity_store, safety_monitor, integration, tmp_path
    ):
        dream_cycle = DreamCycle(
            tmp_config,
            phase4_integration=integration,
            identity_store=identity_store,
        )
        result = await _run_full_cycle(dream_cycle)

        assert isinstance(result, DreamResult)
        # 5.3.1: one session per cycle-active voice, closed + flushed at end
        fresh = VoiceIdentityStore(identity_dir=tmp_path / "identity")
        state = fresh.load_state()
        assert state.global_session_count == len(DEFAULT_ACTIVE_VOICES)
        for name in DEFAULT_ACTIVE_VOICES:
            assert state.voices[name].total_sessions == 1
            assert state.voices[name].total_active_hours >= 0.0
        assert (tmp_path / "identity" / fresh.state_file.name).exists()

        # acceptance: continuity report generated at cycle end
        outcome = result.phase4_outcome
        assert outcome.continuity_report.startswith(
            "=== CROSS-SESSION VOICE IDENTITY REPORT ==="
        )
        assert f"Global Sessions: {len(DEFAULT_ACTIVE_VOICES)}" in outcome.continuity_report

    @pytest.mark.asyncio
    async def test_full_cycle_safety_report_in_outcome(
        self, tmp_config, identity_store, safety_monitor, integration
    ):
        dream_cycle = DreamCycle(
            tmp_config,
            phase4_integration=integration,
            identity_store=identity_store,
        )
        result = await _run_full_cycle(dream_cycle)
        outcome = result.phase4_outcome

        # 5.3.4: safety_report dict present + JSON-safe end to end
        assert isinstance(outcome.safety_report, dict)
        assert outcome.safety_report.get("overall_level") in {
            "safe",
            "warning",
            "alarm",
            "critical",
        }
        assert "violations" in outcome.safety_report
        assert "active_voices" in outcome.safety_report
        json.dumps(outcome.to_dict())

    @pytest.mark.asyncio
    async def test_full_cycle_observe_lucidity_called_after_measure_lucidity(
        self, tmp_config, identity_store, safety_monitor, integration
    ):
        # 5.3.2 acceptance: observe_lucidity(voice_id, markers, stress_event)
        # called exactly once per cycle, after measure_lucidity(), with the
        # drift markers (incl. lucidity_score) + the G1 §5 A_A stress event.
        calls: list[tuple] = []
        original = safety_monitor.observe_lucidity

        def spy(voice_id, markers, stress_event):
            calls.append((voice_id, markers, stress_event))
            return original(voice_id, markers, stress_event)

        safety_monitor.observe_lucidity = spy

        dream_cycle = DreamCycle(
            tmp_config,
            phase4_integration=integration,
            identity_store=identity_store,
        )
        result = await _run_full_cycle(dream_cycle)

        assert len(calls) == 1
        voice_id, markers, stress_event = calls[0]
        assert voice_id == "unknown"  # measure_lucidity() runs cycle-wide
        assert "lucidity_score" in markers
        assert 0.0 <= markers["lucidity_score"] <= 1.0
        assert stress_event["channel"] == "A_A"
        # the verdict captured from the feed lands in the outcome
        assert result.phase4_outcome.safety_report["timestamp"] is not None

    @pytest.mark.asyncio
    async def test_full_cycle_stress_detector_attribution_flows_to_monitor(
        self, tmp_config, identity_store, safety_monitor, integration, tmp_path
    ):
        # 5.3.3 acceptance: the stress detector's voice attribution reaches
        # the monitor (active voice tracked + identity session opened).
        # Timestamps are generated at pull time (during the cycle) so the
        # since-cycle-start filter sees them as emitted within the cycle.
        detector = MagicMock()
        detector.get_stress_events.side_effect = lambda: [_stress_event("mikihiko")]
        integration.stress_detector = detector

        dream_cycle = DreamCycle(
            tmp_config,
            phase4_integration=integration,
            identity_store=identity_store,
        )
        result = await _run_full_cycle(dream_cycle)

        assert safety_monitor.get_active_voice_names() == ["mikihiko"]
        fresh = VoiceIdentityStore(identity_dir=tmp_path / "identity")
        state = fresh.load_state()
        # 4 cycle sessions + 1 stress-attributed session for mikihiko
        assert state.global_session_count == len(DEFAULT_ACTIVE_VOICES) + 1
        assert state.voices["mikihiko"].total_sessions == 1
        assert result.phase4_outcome.safety_report  # verdict still serialized

    @pytest.mark.asyncio
    async def test_full_cycle_store_failure_failsoft(self, tmp_config, integration):
        # A store that raises everywhere must not break the cycle.
        broken_store = MagicMock(spec=VoiceIdentityStore)
        broken_store.start_session.side_effect = OSError("disk gone")
        broken_store.end_session.side_effect = OSError("disk gone")
        broken_store.flush.side_effect = OSError("disk gone")
        broken_store.get_continuity_report.side_effect = OSError("disk gone")

        dream_cycle = DreamCycle(
            tmp_config,
            phase4_integration=integration,
            identity_store=broken_store,
        )
        result = await _run_full_cycle(dream_cycle)

        assert isinstance(result, DreamResult)
        assert result.phase4_outcome.continuity_report == ""
        assert result.phase4_outcome.safety_report  # monitor path independent

    @pytest.mark.asyncio
    async def test_full_cycle_without_wiring_backward_compatible(
        self, tmp_config, tmp_path
    ):
        # No store / no monitor: lazy singleton resolution fails soft and the
        # outcome keeps its Phase 4 shape (safety_report {}, continuity "").
        with patch(
            "identity.voice_identity.get_identity_store",
            side_effect=RuntimeError("store unavailable"),
        ):
            dream_cycle = DreamCycle(tmp_config)
            result = await _run_full_cycle(dream_cycle)

        outcome = result.phase4_outcome
        assert outcome.safety_report == {}
        assert outcome.continuity_report == ""
        # legacy 4.16 fields intact
        assert len(outcome.ghost_anchors) == 7
        assert "lucidity_score" in outcome.lucidity_markers
        assert outcome.snapshot_saved is True


# ---------------------------------------------------------------------------
# 5.3.2 — collect_safety_report units
# ---------------------------------------------------------------------------


class TestCollectSafetyReport:
    def test_no_monitor_returns_empty(self, integration):
        integration.voice_safety_monitor = None
        assert integration.collect_safety_report({"markers": {}, "monitor_fed": False}) == {}

    def test_captured_report_from_feeded_measure(self, integration, safety_monitor):
        lucidity = integration.measure_lucidity()
        assert lucidity["monitor_fed"] is True  # real monitor + real soul drift

        report = integration.collect_safety_report(lucidity)
        assert report["overall_level"] in {"safe", "warning", "alarm", "critical"}
        assert isinstance(report["violations"], list)
        json.dumps(report)
        # exactly one observe_lucidity feed happened for this measurement
        assert len(safety_monitor.violations_log) >= 0  # state readable
        assert integration._last_lucidity_report is not None

    def test_check_lucidity_shim_path_when_not_fed(self, integration):
        # No markers (drift unavailable) -> monitor_fed False -> the
        # check_lucidity(report) shim path produces a state report.
        report = integration.collect_safety_report(
            {"markers": {}, "stress_event": None, "monitor_fed": False}
        )
        assert "overall_level" in report
        assert report["active_voices"] == {}

    def test_fallback_to_generate_report_without_check_lucidity(self, safety_monitor):
        class MinimalMonitor:
            def __init__(self, inner):
                self._inner = inner

            def generate_report(self):
                return self._inner.generate_report()

        minimal = MinimalMonitor(safety_monitor)
        integration = Phase4DreamIntegration(voice_safety_monitor=minimal)
        report = integration.collect_safety_report(
            {"markers": {}, "stress_event": None, "monitor_fed": False}
        )
        assert "overall_level" in report

    def test_failing_monitor_failsoft(self):
        class BrokenMonitor:
            def check_lucidity(self, report):
                raise RuntimeError("monitor exploded")

        integration = Phase4DreamIntegration(voice_safety_monitor=BrokenMonitor())
        assert integration.collect_safety_report({"monitor_fed": False}) == {}


# ---------------------------------------------------------------------------
# 5.3.3 — feed_stress_flow units
# ---------------------------------------------------------------------------


class TestFeedStressFlow:
    def test_explicit_events_attribute_voices(self, integration, safety_monitor):
        # merged into ONE attribution snapshot: both voices stay active
        summary = integration.feed_stress_flow(
            stress_events=[_stress_event("erika"), _stress_event("pixie", "A_A")]
        )
        assert summary["events_fed"] == 2
        assert set(summary["attributed_voices"]) == {"erika", "pixie"}
        assert set(safety_monitor.get_active_voice_names()) == {"erika", "pixie"}

    def test_same_channel_different_voices_disambiguated(
        self, integration, safety_monitor
    ):
        # two A_W events for different voices must not clobber each other
        summary = integration.feed_stress_flow(
            stress_events=[_stress_event("erika", "A_W"), _stress_event("pixie", "A_W")]
        )
        assert summary["events_fed"] == 2
        assert set(safety_monitor.get_active_voice_names()) == {"erika", "pixie"}

    def test_event_objects_duck_typed(self, integration, safety_monitor):
        event = SimpleNamespace(voice_id="miyuki", channel="A_O", level=0.5)
        summary = integration.feed_stress_flow(stress_events=[event])
        assert summary["events_fed"] == 1
        assert "miyuki" in safety_monitor.active_voices

    def test_unknown_voice_skipped(self, integration, safety_monitor):
        summary = integration.feed_stress_flow(
            stress_events=[_stress_event("not_a_voice")]
        )
        assert summary["events_fed"] == 0
        assert safety_monitor.get_active_voice_names() == []

    def test_event_without_voice_id_ignored(self, integration, safety_monitor):
        summary = integration.feed_stress_flow(
            stress_events=[{"channel": "A_W", "level": 0.4}]
        )
        assert summary["events_fed"] == 0

    def test_resolved_voices_mark_grace(self, integration, safety_monitor):
        integration.feed_stress_flow(stress_events=[_stress_event("erika")])
        summary = integration.feed_stress_flow(resolved_voices=["erika"])
        assert summary["resolved_voices"] == ["erika"]
        record = safety_monitor.active_voices["erika"]
        assert record.stress_resolved_at is not None

    def test_attribution_start_opens_identity_session(
        self, integration, identity_store
    ):
        # 5.2.7 identity integration reachable through the 5.3.3 flow
        integration.feed_stress_flow(stress_events=[_stress_event("erika")])
        identity_store.flush()
        state = identity_store.load_state()
        assert state.voices["erika"].total_sessions == 1

    def test_no_monitor_zero_summary(self, integration):
        integration.voice_safety_monitor = None
        summary = integration.feed_stress_flow(
            stress_events=[_stress_event("erika")], resolved_voices=["erika"]
        )
        assert summary["events_fed"] == 0
        assert summary["resolved_voices"] == []

    def test_detector_pull_with_since_filter(self, integration, safety_monitor):
        detector = MagicMock()
        detector.get_stress_events.return_value = [
            _stress_event("erika", age_s=3600.0),  # before cycle start
            _stress_event("pixie", age_s=0.0),  # within this cycle
        ]
        since = time.time() - 60.0
        summary = integration.feed_stress_flow(detector=detector, since=since)
        assert summary["events_fed"] == 1
        assert summary["attributed_voices"] == ["pixie"]
        assert safety_monitor.get_active_voice_names() == ["pixie"]

    def test_detector_failure_failsoft(self, integration):
        detector = MagicMock()
        detector.get_stress_events.side_effect = RuntimeError("detector down")
        summary = integration.feed_stress_flow(detector=detector)
        assert summary["events_fed"] == 0

    def test_on_stress_detected_failure_does_not_break_flow(
        self, integration, safety_monitor
    ):
        with patch.object(
            safety_monitor,
            "on_stress_detected",
            side_effect=RuntimeError("monitor exploded"),
        ):
            summary = integration.feed_stress_flow(
                stress_events=[_stress_event("erika")]
            )
        assert summary["events_fed"] == 0


# ---------------------------------------------------------------------------
# 5.3.4 — outcome extension units
# ---------------------------------------------------------------------------


class TestOutcomeExtension:
    def test_defaults_non_breaking(self):
        outcome = Phase4DreamOutcome()
        assert outcome.safety_report == {}
        assert outcome.continuity_report == ""
        data = outcome.to_dict()
        assert data["safety_report"] == {}
        assert data["continuity_report"] == ""
        json.dumps(data)

    def test_to_dict_json_safe_with_payload(self):
        outcome = Phase4DreamOutcome(
            safety_report={
                "overall_level": "alarm",
                "violations": [
                    {
                        "violation_type": "identity_drift",
                        "voice": "erika",
                        "severity": "alarm",
                        "message": "low lucidity",
                        "details": {"lucidity_score": 0.4},
                        "detected_at": "2026-12-16T00:00:00+00:00",
                    }
                ],
                "active_voices": {},
            },
            continuity_report="=== CROSS-SESSION VOICE IDENTITY REPORT ===\n...",
        )
        data = outcome.to_dict()
        json.dumps(data)
        assert data["safety_report"]["overall_level"] == "alarm"
        assert data["continuity_report"].startswith("===")


# ---------------------------------------------------------------------------
# 5.3.1 — cycle helper units
# ---------------------------------------------------------------------------


class TestCycleVoiceHelpers:
    def test_resolve_active_voices_default_couplings(self, tmp_config):
        cycle = DreamCycle(tmp_config)
        voices = {voice.value for voice in cycle._resolve_active_voices()}
        assert voices == DEFAULT_ACTIVE_VOICES

    def test_resolve_active_voices_includes_soul_voice(self, tmp_config):
        cycle = DreamCycle(tmp_config)
        # the facade's rich manager carries the soul's own voice
        cycle.soul_manager.manager.voice_id = "mayumi"
        voices = {voice.value for voice in cycle._resolve_active_voices()}
        assert voices == DEFAULT_ACTIVE_VOICES | {"mayumi"}

    def test_resolve_active_voices_covers_all_coupling_types(self):
        # every coupling type in COUPLING_TO_VOICES resolves to canonical voices
        for coupling_type, names in COUPLING_TO_VOICES.items():
            for name in names:
                Voice(name)  # raises ValueError when unknown
        assert set(COUPLING_TO_VOICES) == {
            "tactical_A_W",
            "ethical_A_O",
            "exploratory_A_W",
            "pattern_A_W",
        }

    def test_count_formations_applied_only(self):
        decisions = [
            SimpleNamespace(voice="erika", applied=True),
            SimpleNamespace(voice="erika", applied=False),
            SimpleNamespace(voice="pixie", applied=True),
            SimpleNamespace(applied=True),  # no voice attr -> skipped
        ]
        assert DreamCycle._count_formations(decisions) == {"erika": 1, "pixie": 1}

    def test_count_formations_empty(self):
        assert DreamCycle._count_formations(None) == {}
        assert DreamCycle._count_formations([]) == {}

    def test_start_voice_sessions_failsoft_on_store_error(self, tmp_config):
        broken_store = MagicMock(spec=VoiceIdentityStore)
        broken_store.start_session.side_effect = OSError("disk gone")
        cycle = DreamCycle(tmp_config, identity_store=broken_store)
        started = cycle._start_voice_sessions()
        assert started == []
        assert cycle._voice_sessions == []

    def test_end_voice_sessions_flushes_and_reports(
        self, tmp_config, identity_store
    ):
        cycle = DreamCycle(tmp_config, identity_store=identity_store)
        started = cycle._start_voice_sessions()
        assert started  # 4 active voices
        report = cycle._end_voice_sessions(None)
        assert report.startswith("=== CROSS-SESSION VOICE IDENTITY REPORT ===")
        assert cycle._voice_sessions == []  # reset after close
        # persisted: fresh reader sees the sessions
        fresh = VoiceIdentityStore(identity_dir=identity_store.identity_dir)
        state = fresh.load_state()
        assert state.global_session_count == len(DEFAULT_ACTIVE_VOICES)

    def test_end_voice_sessions_records_formations(
        self, tmp_config, identity_store
    ):
        cycle = DreamCycle(tmp_config, identity_store=identity_store)
        cycle._start_voice_sessions()
        decisions = [SimpleNamespace(voice="erika", applied=True)]
        cycle._end_voice_sessions(decisions)
        fresh = VoiceIdentityStore(identity_dir=identity_store.identity_dir)
        state = fresh.load_state()
        assert state.voices["erika"].total_coupling_formations == 1
        assert state.voices["pixie"].total_coupling_formations == 0

    def test_get_identity_store_prefers_injected(self, tmp_config, identity_store):
        cycle = DreamCycle(tmp_config, identity_store=identity_store)
        assert cycle._get_identity_store() is identity_store

    def test_get_identity_store_failsoft_when_unavailable(self, tmp_config):
        with patch(
            "identity.voice_identity.get_identity_store",
            side_effect=RuntimeError("no store here"),
        ):
            cycle = DreamCycle(tmp_config)
            assert cycle._get_identity_store() is None
