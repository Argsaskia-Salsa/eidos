"""Phase 8C-2 — Stress History Persistence tests (autonomy-core side).

Covers the per-tick writer hook in TickPipeline, the StressHistoryWriter
component, build_default_registry wiring, the TemporalStoreClient stress
methods, and the voice-profile staleness detector (Miyuki-reviewed
attribution: role id + dominant channel only, never personal data).
"""

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from typing import Any

import numpy as np
import pytest

from eidos_shared.types import CouplingType, StressSignal, StressSource

from autonomy_core.config import AutonomyConfig
from autonomy_core.mcp_client import TemporalStoreClient
from autonomy_core.steps import ScanResult
from autonomy_core.stress import (
    CouplingStressDetector,
    StressDetector,
    VoiceProfileStalenessDetector,
    STRESS_HISTORY_VOICES,
)
from autonomy_core.tick_pipeline import (
    ComponentRegistry,
    StressHistoryWriter,
    TickPipeline,
    build_default_registry,
)
from autonomy_core.steps import StressHistoryStep
from identity.soul_manager import SOULManager

SERVICE_ROOT = Path(__file__).parents[1]  # services/autonomy-core
CONFIG_DIR = SERVICE_ROOT / "config"
STRESS_CONFIG_PATH = CONFIG_DIR / "stress_detector.yaml"


# ---------------------------------------------------------------- fakes ---


class FakeStressStore:
    """Captures store_stress_row payloads; optional raise-on-write."""
    def __init__(self, raise_on_write: bool = False) -> None:
        self.rows: list[dict[str, Any]] = []
        self.raise_on_write = raise_on_write

    async def store_stress_row(self, **kwargs: Any) -> dict[str, Any]:
        if self.raise_on_write:
            raise OSError("store down")
        self.rows.append(dict(kwargs))
        return {"stored": True, "tick_id": kwargs.get("tick_id")}

    async def query_stress_trend(self, **kwargs: Any) -> dict[str, Any]:
        return {"rows": [], "count": 0, "hours": 24}

    async def prune_stress_history(self, **kwargs: Any) -> dict[str, Any]:
        return {"deleted": 0, "retention_days": 30}


# recording stubs for the 11 tick steps (exact 7.2 call shapes)


class _ScanStub:
    name = "scan"

    def __init__(
        self, log: list, stress: StressSignal, channel_levels: dict | None = None
    ) -> None:
        self.log = log
        self.stress = stress
        self.channel_levels = channel_levels

    def execute(self, context=None) -> ScanResult:
        self.log.append(("scan", (), {}))
        return ScanResult(
            stress=self.stress, context=context, channel_levels=self.channel_levels
        )


class _StepStub:
    def __init__(self, log: list, name: str, result: object = None) -> None:
        self.log = log
        self.name = name
        self.result = result or SimpleNamespace()

    def execute(self, *args: object, **kwargs: object) -> object:
        self.log.append((self.name, args, kwargs))
        return self.result


class _ActivateStub:
    name = "activate"

    def __init__(self, log: list) -> None:
        self.log = log

    async def execute(self, *args: object, **kwargs: object) -> SimpleNamespace:
        self.log.append(("activate", args, kwargs))
        return SimpleNamespace(
            success=True, blend_vector={}, primary_coupling="ethical_A_O"
        )


def build_stub_registry(
    log: list, stress: StressSignal, channel_levels: dict | None = None, stress_history_writer=None
) -> ComponentRegistry:
    registry = ComponentRegistry()
    registry.register_instance("scan", _ScanStub(log, stress, channel_levels))
    # STRESS_HISTORY step (Phase 8C-2) — no-op when writer is None
    from autonomy_core.steps import StressHistoryStep
    registry.register_instance("stress_history", StressHistoryStep(stress_history_writer=stress_history_writer))
    registry.register_instance(
        "motive",
        _StepStub(log, "motive", SimpleNamespace(leading=SimpleNamespace(id="motive-1"))),
    )
    registry.register_instance(
        "perceive", _StepStub(log, "perceive", SimpleNamespace(pending_thought=None))
    )
    registry.register_instance("predict", _StepStub(log, "predict"))
    registry.register_instance(
        "goal",
        _StepStub(
            log,
            "goal",
            SimpleNamespace(
                active_goals=[],
                new_goals=[],
                evaluations=[],
                decisions={},
                bankruptcy=None,
            ),
        ),
    )
    registry.register_instance(
        "prioritize",
        _StepStub(
            log,
            "prioritize",
            SimpleNamespace(priority_coupling="ethical_A_O", updated_context={}),
        ),
    )
    registry.register_instance(
        "reality_test",
        _StepStub(log, "reality_test", SimpleNamespace(should_activate=True)),
    )
    registry.register_instance("activate", _ActivateStub(log))
    registry.register_instance("learn", _StepStub(log, "learn"))
    registry.register_instance("dream", _StepStub(log, "dream"))
    registry.register_instance("voice", _StepStub(log, "voice"))
    return registry


# ------------------------------------------------------------ writer -----


class TestStressHistoryWriter:
    @pytest.mark.asyncio
    async def test_write_tick_payload_from_channel_levels(self):
        store = FakeStressStore()
        writer = StressHistoryWriter(store, stress_detector=None)
        stress = StressSignal(
            level=0.42,
            source=StressSource.A_O,
            coupling_type=CouplingType.ETHICAL_A_O,
            timestamp=datetime.now(UTC),
            voice_id="miyuki",
        )
        channel_levels = {"A_W": 0.1, "A_O": 0.9, "A_A": 0.2}
        await writer.write_tick(tick_id=7, stress=stress, channel_levels=channel_levels)

        assert len(store.rows) == 1
        row = store.rows[0]
        assert row["tick_id"] == 7
        assert isinstance(row["timestamp"], float)
        assert row["A_W"] == pytest.approx(0.1)
        assert row["A_O"] == pytest.approx(0.9)
        assert row["A_A"] == pytest.approx(0.2)
        attribution = json.loads(row["voice_attribution_json"])
        assert attribution == {"voice_id": "miyuki", "dominant": "A_O", "confidence": None}

    @pytest.mark.asyncio
    async def test_write_tick_no_voice_id(self):
        store = FakeStressStore()
        writer = StressHistoryWriter(store, stress_detector=None)
        stress = StressSignal(
            level=0.3,
            source=StressSource.A_W,
            coupling_type=CouplingType.TACTICAL_A_W,
            timestamp=datetime.now(UTC),
        )
        await writer.write_tick(
            tick_id=1, stress=stress,
            channel_levels={"A_W": 0.3, "A_O": 0.0, "A_A": 0.0},
        )
        attribution = json.loads(store.rows[0]["voice_attribution_json"])
        assert attribution == {"voice_id": None, "dominant": "A_W", "confidence": None}

    @pytest.mark.asyncio
    async def test_write_tick_falls_back_to_detector_compute_channel_levels(
        self, tmp_path
    ):
        store = FakeStressStore()
        soul = SOULManager(
            soul_path=tmp_path / "stress_history_soul.md",
            state_path=tmp_path / "stress_history_soul_state.json",
        )
        # Orthogonal-ish signature → drift above the 0.05 A_A threshold.
        vec = np.zeros(soul.signature_dim, dtype=np.float64)
        vec[0] = 1.0
        soul.set_signature(vec)
        detector = CouplingStressDetector(
            AutonomyConfig(stress_detector_path=STRESS_CONFIG_PATH),
            soul_manager=soul,
            voice_id="erika",
        )
        levels = detector.compute_channel_levels()
        assert levels["A_A"] > 0.05  # real upstream data
        writer = StressHistoryWriter(store, stress_detector=detector)
        stress = StressSignal(
            level=levels["A_A"],
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=datetime.now(UTC),
            voice_id="erika",
        )
        await writer.write_tick(tick_id=2, stress=stress)  # detector fallback
        row = store.rows[0]
        assert row["A_A"] == pytest.approx(levels["A_A"])

    @pytest.mark.asyncio
    async def test_write_tick_legacy_detector_dominant_channel_fallback(self):
        store = FakeStressStore()
        writer = StressHistoryWriter(
            store, stress_detector=StressDetector()
        )  # no compute_channel_levels
        stress = StressSignal(
            level=0.6,
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=datetime.now(UTC),
            voice_id="tatsuya",
        )
        await writer.write_tick(tick_id=3, stress=stress)
        row = store.rows[0]
        # Aggregate attributed to the dominant channel only.
        assert row["A_A"] == pytest.approx(0.6)
        assert row["A_W"] == pytest.approx(0.0)
        assert row["A_O"] == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_writer_raise_propagates_to_pipeline_boundary(self):
        store = FakeStressStore(raise_on_write=True)
        writer = StressHistoryWriter(store, stress_detector=None)
        stress = StressSignal(
            level=0.1,
            source=StressSource.A_W,
            coupling_type=CouplingType.TACTICAL_A_W,
            timestamp=datetime.now(UTC),
        )
        with pytest.raises(OSError):
            await writer.write_tick(tick_id=4, stress=stress)


# ----------------------------------------------------------- pipeline -----


class TestTickPipelineStressHistoryHook:
    @pytest.mark.asyncio
    async def test_one_row_per_tick_in_tick_order(self):
        store = FakeStressStore()
        log: list = []
        stress = StressSignal(
            level=0.5,
            source=StressSource.A_W,
            coupling_type=CouplingType.TACTICAL_A_W,
            timestamp=datetime.now(UTC),
            voice_id="erika",
        )
        channel_levels = {"A_W": 0.7, "A_O": 0.1, "A_A": 0.2}
        writer = StressHistoryWriter(store, stress_detector=None)
        registry = build_stub_registry(log, stress, channel_levels, stress_history_writer=writer)
        pipeline = TickPipeline(registry)

        await pipeline.execute_tick()
        assert len(store.rows) == 1
        assert store.rows[0]["tick_id"] == 1
        assert store.rows[0]["A_W"] == pytest.approx(0.7)
        json.loads(store.rows[0]["voice_attribution_json"])

        await pipeline.execute_tick()
        assert len(store.rows) == 2
        assert store.rows[1]["tick_id"] == 2

        # stress_history runs after SCAN, before MOTIVE.
        names = [name for name, _, _ in log]
        assert names.count("scan") == 2
        assert pipeline.last_outcome is not None
        assert "stress_history" in pipeline.last_outcome.steps_executed

    @pytest.mark.asyncio
    async def test_writer_failure_never_fails_the_tick(self):
        store = FakeStressStore(raise_on_write=True)
        log: list = []
        stress = StressSignal(
            level=0.2,
            source=StressSource.A_O,
            coupling_type=CouplingType.ETHICAL_A_O,
            timestamp=datetime.now(UTC),
            voice_id="mikihiko",
        )
        writer = StressHistoryWriter(store, stress_detector=None)
        registry = build_stub_registry(log, stress, stress_history_writer=writer)
        pipeline = TickPipeline(registry)

        returned = await pipeline.execute_tick()
        assert returned is stress  # tick completed, signal returned unmutated
        assert len(store.rows) == 0  # the write raised; nothing appended

    @pytest.mark.asyncio
    async def test_pipeline_without_writer_is_unchanged(self):
        store = FakeStressStore()
        log: list = []
        stress = StressSignal(
            level=0.1,
            source=StressSource.A_W,
            coupling_type=CouplingType.TACTICAL_A_W,
            timestamp=datetime.now(UTC),
        )
        registry = build_stub_registry(log, stress)
        pipeline = TickPipeline(registry)
        # stress_history step exists but has no writer (no-op)
        stress_history_step = pipeline._steps["stress_history"]
        assert stress_history_step._writer is None

        await pipeline.execute_tick()
        assert pipeline.last_outcome is not None
        assert len(store.rows) == 0
        # stress_history still runs (as no-op) and is recorded in steps_executed
        assert "stress_history" in pipeline.last_outcome.steps_executed


# --------------------------------------------------------- registry ------


class TestBuildDefaultRegistryWiring:
    def test_stress_history_step_registered_when_temporal_store_client_given(self):
        store = FakeStressStore()
        registry = build_default_registry(
            stress_detector=StressDetector(AutonomyConfig()),
            temporal_store_client=store,
        )
        assert registry.has("stress_history")
        step = registry.get("stress_history")
        assert isinstance(step, StressHistoryStep)
        assert step._writer is not None
        assert step._writer._store is store

    def test_stress_history_step_noop_without_temporal_store_client(self):
        registry = build_default_registry(
            stress_detector=StressDetector(AutonomyConfig())
        )
        assert registry.has("stress_history")
        step = registry.get("stress_history")
        assert isinstance(step, StressHistoryStep)
        assert step._writer is None


# ----------------------------------------------------------- client ------


class TestTemporalStoreClientStressMethods:
    @pytest.mark.asyncio
    async def test_store_stress_row_forwards_payload(self):
        client = TemporalStoreClient(base_url="http://localhost:8782")
        with patch.object(client, "_call_tool", new=AsyncMock()) as m:
            m.return_value = {"stored": True, "tick_id": 9}
            result = await client.store_stress_row(
                tick_id=9,
                timestamp=1234567890.0,
                A_W=0.1,
                A_O=0.2,
                A_A=0.3,
                voice_attribution_json='{"voice_id":"pixie","dominant":"A_W","confidence":null}',
            )
        m.assert_awaited_once_with(
            "store_stress",
            {
                "tick_id": 9,
                "timestamp": 1234567890.0,
                "A_W": 0.1,
                "A_O": 0.2,
                "A_A": 0.3,
                "voice_attribution_json": '{"voice_id":"pixie","dominant":"A_W","confidence":null}',
            },
        )
        assert result == {"stored": True, "tick_id": 9}

    @pytest.mark.asyncio
    async def test_query_stress_trend_forwards_hours(self):
        client = TemporalStoreClient(base_url="http://localhost:8782")
        with patch.object(client, "_call_tool", new=AsyncMock()) as m:
            m.return_value = {"rows": [], "count": 0, "hours": 12}
            result = await client.query_stress_trend(hours=12)
        m.assert_awaited_once_with("query_stress_trend", {"hours": 12})
        assert result["hours"] == 12

    @pytest.mark.asyncio
    async def test_prune_stress_history_forwards_retention_days(self):
        client = TemporalStoreClient(base_url="http://localhost:8782")
        with patch.object(client, "_call_tool", new=AsyncMock()) as m:
            m.return_value = {"deleted": 42, "retention_days": 7}
            result = await client.prune_stress_history(retention_days=7)
        m.assert_awaited_once_with("prune_stress_history", {"retention_days": 7})
        assert result == {"deleted": 42, "retention_days": 7}


# ------------------------------------------------------- staleness --------


class TestVoiceProfileStalenessDetector:
    def test_known_voices(self):
        assert STRESS_HISTORY_VOICES == (
            "tatsuya",
            "miyuki",
            "erika",
            "mikihiko",
            "pixie",
        )

    def test_fresh_when_dominant_voice_matches_active(self):
        now = time.time()
        rows = [
            {
                "timestamp": now,
                "voice_attribution": {"voice_id": "erika", "dominant": "A_A", "confidence": None},
            },
            {"timestamp": now - 100, "voice_attribution": {"voice_id": "erika"}},
        ]
        detector = VoiceProfileStalenessDetector(
            active_voice_id="erika", staleness_window_hours=24
        )
        assessment = detector.assess(rows)
        assert assessment["stale"] is False
        assert assessment["active_voice"] == "erika"
        assert assessment["dominant_voice"] == "erika"
        assert assessment["rows_in_window"] == 2
        assert assessment["reason"] == "fresh"

    def test_stale_when_no_rows_in_window(self):
        now = time.time()
        rows = [
            {"timestamp": now - 48 * 3600, "voice_attribution": {"voice_id": "erika"}},
        ]
        detector = VoiceProfileStalenessDetector(
            active_voice_id="erika", staleness_window_hours=24
        )
        assessment = detector.assess(rows, now=now)
        assert assessment["stale"] is True
        assert assessment["dominant_voice"] is None
        assert assessment["rows_in_window"] == 0
        assert "no stress_history rows" in assessment["reason"]

    def test_stale_when_dominant_voice_differs_from_active(self):
        now = time.time()
        rows = [
            {"timestamp": now - 100, "voice_attribution": {"voice_id": "miyuki"}},
            {"timestamp": now, "voice_attribution": {"voice_id": "miyuki"}},
        ]
        detector = VoiceProfileStalenessDetector(active_voice_id="erika")
        assessment = detector.assess(rows, now=now)
        assert assessment["stale"] is True
        assert assessment["dominant_voice"] == "miyuki"
        assert "dominant voice miyuki != active voice erika" in assessment["reason"]

    def test_rows_outside_window_are_not_counted(self):
        now = time.time()
        rows = [
            {"timestamp": now - 5 * 3600, "voice_attribution": {"voice_id": "erika"}},
            {"timestamp": now - 30 * 3600, "voice_attribution": {"voice_id": "erika"}},
        ]
        detector = VoiceProfileStalenessDetector(
            active_voice_id="erika", staleness_window_hours=24
        )
        assessment = detector.assess(rows, now=now)
        assert assessment["stale"] is False
        assert assessment["rows_in_window"] == 1

    def test_bare_voice_id_key_is_accepted(self):
        now = time.time()
        rows = [{"timestamp": now, "voice_id": "tatsuya"}]
        detector = VoiceProfileStalenessDetector(active_voice_id="tatsuya")
        assessment = detector.assess(rows, now=now)
        assert assessment["stale"] is False
        assert assessment["dominant_voice"] == "tatsuya"

    def test_empty_rows_are_stale(self):
        detector = VoiceProfileStalenessDetector(active_voice_id="pixie")
        assessment = detector.assess([])
        assert assessment["stale"] is True
        assert assessment["rows_in_window"] == 0
