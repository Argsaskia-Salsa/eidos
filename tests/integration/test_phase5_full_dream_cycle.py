"""Phase 5.9.1 — Full dream cycle E2E (G5 gate).

NREM → REM → Postmortem → Mental Model Audit executed with the complete
Phase 5 wiring: VoiceIdentityStore + VoiceSafetyMonitor + SOUL evolution +
identity snapshot injection.

Cross-service integration test: the REAL ``DreamCycle`` runs with real
Phase 5 components (store, monitor, SOUL manager, snapshot hook). Only the
network-touching internals are stubbed — bicameral deliberation, log
collection, Hindsight retention, and the PRERS collector's background
persistence tasks (which would otherwise touch the user-home state file).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from identity.bicameral import SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.dream_phase4 import Phase4DreamIntegration
from identity.soul_manager import SOULManager
from identity.voice_identity import VoiceIdentityStore
from identity.voice_safety import VoiceSafetyMonitor

#: Cycle-active voices: default couplings (tactical_A_W, ethical_A_O,
#: exploratory_A_W) + the bound soul voice (5.3 semantics).
DEFAULT_ACTIVE_VOICES = {"erika", "tatsuya", "miyuki", "pixie"}


# ---------------------------------------------------------------------------
# Helpers (test_dream_cycle_phase5_voice.py pattern, extended for 5.9)
# ---------------------------------------------------------------------------


def _bicameral_mock() -> MagicMock:
    mock = MagicMock()
    mock.run_deliberation = AsyncMock(
        return_value=SynthesisResult(
            consensus="e2e consensus",
            evolution_updates={"architectural_clarity": 0.6},
            conflicts_resolved=[],
            voice_contributions={},
        )
    )
    return mock


def _stub_prers_collector(dream_cycle: DreamCycle) -> None:
    """Replace the cycle's PRERS collector with an inert stub.

    The production collector points at the user-home state file and spawns
    background asyncio persistence tasks; the E2E test must touch neither.
    """
    stub = MagicMock()
    stub.start = AsyncMock()
    stub.stop = AsyncMock()
    stub.collect_dream_cycle_sample = AsyncMock()
    dream_cycle.prers_collector = stub


def _mock_cycle_internals(dream_cycle: DreamCycle) -> None:
    """Patch the network-touching helpers of a full cycle run."""
    dream_cycle.bicameral = _bicameral_mock()
    patch.object(
        dream_cycle, "_collect_logs", new_callable=AsyncMock, return_value=[]
    ).start()
    patch.object(
        dream_cycle, "_recall_hypotheses", new_callable=AsyncMock, return_value=[]
    ).start()
    for name in ("_generate_identity_md", "_compact_future_letters", "_retain_dream_results"):
        patch.object(dream_cycle, name, new_callable=AsyncMock).start()
    _stub_prers_collector(dream_cycle)


async def _run_full_cycle(dream_cycle: DreamCycle) -> DreamResult:
    _mock_cycle_internals(dream_cycle)
    try:
        return await dream_cycle.run_dream_cycle()
    finally:
        patch.stopall()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sandbox(tmp_path: Path) -> IdentityConfig:
    return IdentityConfig(
        soul_path=tmp_path / "SOUL.md",
        session_context_dir=tmp_path / "session_context",
    )


@pytest.fixture
def store(tmp_path: Path) -> VoiceIdentityStore:
    return VoiceIdentityStore(identity_dir=tmp_path / "identity")


@pytest.fixture
def monitor(store: VoiceIdentityStore) -> VoiceSafetyMonitor:
    return VoiceSafetyMonitor(identity_store=store)


@pytest.fixture
def integration(monitor: VoiceSafetyMonitor, tmp_path: Path) -> Phase4DreamIntegration:
    soul = SOULManager(
        soul_path=tmp_path / "SOUL.md",
        state_path=tmp_path / "soul_state.json",
        voice_id="pixie",
    )
    soul.load()
    return Phase4DreamIntegration(
        soul_manager=soul,
        snapshot_path=tmp_path / "soul_state.json",
        voice_safety_monitor=monitor,
    )


def _make_cycle(sandbox, integration, store, monitor) -> DreamCycle:
    return DreamCycle(
        sandbox,
        phase4_integration=integration,
        identity_store=store,
        voice_safety_monitor=monitor,
    )


# ---------------------------------------------------------------------------
# 5.9.1 — full cycle E2E
# ---------------------------------------------------------------------------


class TestFullDreamCycleE2E:
    @pytest.mark.asyncio
    async def test_full_cycle_wires_identity_safety_and_snapshot(
        self, sandbox, store, monitor, integration, tmp_path
    ):
        """One full cycle: sessions, continuity, safety verdict, snapshot."""
        cycle = _make_cycle(sandbox, integration, store, monitor)
        result = await _run_full_cycle(cycle)

        assert isinstance(result, DreamResult)
        outcome = result.phase4_outcome
        assert outcome is not None

        # VoiceIdentityStore: one session per cycle-active voice, closed + flushed
        fresh = VoiceIdentityStore(identity_dir=tmp_path / "identity")
        state = fresh.load_state()
        assert state.global_session_count == len(DEFAULT_ACTIVE_VOICES)
        for name in DEFAULT_ACTIVE_VOICES:
            assert state.voices[name].total_sessions == 1
            assert state.voices[name].total_active_hours >= 0.0

        # Continuity report carried in the outcome (5.3.1)
        assert outcome.continuity_report.startswith(
            "=== CROSS-SESSION VOICE IDENTITY REPORT ==="
        )
        assert f"Global Sessions: {len(DEFAULT_ACTIVE_VOICES)}" in outcome.continuity_report

        # VoiceSafetyMonitor lucidity verdict (5.3.2), JSON-safe (5.3.4)
        assert isinstance(outcome.safety_report, dict)
        json.dumps(outcome.safety_report)

        # Identity snapshot hook (5.8.6): identity.md written, hard 8KB cap
        identity_md = tmp_path / "session_context" / "identity.md"
        assert identity_md.exists()
        assert identity_md.stat().st_size <= 8 * 1024
        snap = outcome.identity_snapshot
        assert snap["path"] == str(identity_md)
        assert snap["written"] is True
        assert snap["size_bytes"] == identity_md.stat().st_size

    @pytest.mark.asyncio
    async def test_two_cycles_accumulate_continuity(
        self, sandbox, store, monitor, integration, tmp_path
    ):
        """Cross-session continuity accumulates across consecutive cycles."""
        cycle = _make_cycle(sandbox, integration, store, monitor)
        first = await _run_full_cycle(cycle)
        second = await _run_full_cycle(cycle)

        assert first.phase4_outcome is not None
        assert second.phase4_outcome is not None
        assert f"Global Sessions: {len(DEFAULT_ACTIVE_VOICES)}" in (
            first.phase4_outcome.continuity_report
        )
        assert f"Global Sessions: {2 * len(DEFAULT_ACTIVE_VOICES)}" in (
            second.phase4_outcome.continuity_report
        )

        fresh = VoiceIdentityStore(identity_dir=tmp_path / "identity")
        state = fresh.load_state()
        assert state.global_session_count == 2 * len(DEFAULT_ACTIVE_VOICES)
        for name in DEFAULT_ACTIVE_VOICES:
            assert state.voices[name].total_sessions == 2

    @pytest.mark.asyncio
    async def test_soul_evolution_flows_into_identity_snapshot(
        self, sandbox, store, monitor, integration, tmp_path
    ):
        """SOUL evolution log (5.4.2 format) → snapshot sections (5.9.1 chain)."""
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "soul_state.json",
            voice_id="pixie",
        )
        soul.load()
        soul.apply_prers_deltas(
            {"PRER-1": 0.1, "PRER-6": -0.05},
            coupling_changes={"strengthened": ["tactical_A_W"]},
            lucidity_markers={"lucidity_score": 0.9},
            insights=["evolution flows into snapshot"],
        )
        soul.save({})

        cycle = _make_cycle(sandbox, integration, store, monitor)
        result = await _run_full_cycle(cycle)
        assert result.phase4_outcome is not None

        identity_md = tmp_path / "session_context" / "identity.md"
        assert identity_md.exists()
        content = identity_md.read_text(encoding="utf-8")
        assert content.startswith("# Identity Snapshot")
        # Key-insights extractor picked up the seeded evolution entry
        assert "evolution flows into snapshot" in content
        assert len(content.encode("utf-8")) <= 8 * 1024

    @pytest.mark.asyncio
    async def test_broken_store_does_not_break_cycle(
        self, sandbox, monitor, integration, tmp_path
    ):
        """Fail-soft governance: a raising store never breaks the cycle."""

        class BrokenStore:
            def start_session(self, voice):
                raise RuntimeError("disk on fire")

            def end_session(self, voice, hours, formations):
                raise RuntimeError("disk on fire")

            def flush(self):
                raise RuntimeError("disk on fire")

            def get_continuity_report(self):
                raise RuntimeError("disk on fire")

        cycle = _make_cycle(sandbox, integration, BrokenStore(), monitor)
        result = await _run_full_cycle(cycle)
        assert isinstance(result, DreamResult)
        # Cycle still completed its phases; continuity report stays empty
        assert result.phase4_outcome is not None
        assert result.phase4_outcome.continuity_report == ""

    @pytest.mark.asyncio
    async def test_outcome_serialization_e2e(self, sandbox, store, monitor, integration):
        """Phase4DreamOutcome.to_dict() stays JSON-safe with all Phase 5 fields."""
        cycle = _make_cycle(sandbox, integration, store, monitor)
        result = await _run_full_cycle(cycle)
        outcome = result.phase4_outcome
        assert outcome is not None

        payload = outcome.to_dict()
        roundtripped = json.loads(json.dumps(payload))  # must not raise
        assert roundtripped["continuity_report"].startswith("===")
        assert isinstance(roundtripped["safety_report"], dict)
        assert "path" in roundtripped["identity_snapshot"]