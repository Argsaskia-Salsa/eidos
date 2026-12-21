"""EIDOS-PERCEIVE-A — async PERCEIVE boundary + coherence propagation.

Covers Steps 1–4 of the fix (parent strategy card t_e8b751ee):

1. Fake async apperception client → ``aexecute()`` returns a real thought
   vector (pending_thought non-None) — the client is awaited, not degraded.
2. Exception from the client → degraded result + WARNING (degradation
   policy preserved on the async path).
3. Sync step double without ``aexecute`` → TickPipeline still works via
   the ``hasattr`` fallback; a step exposing ``aexecute`` is awaited.
4. Coherence propagation: ``TickResult.coherence`` carries the measured
   value and the stress detector receives it (not 0.0); the degraded path
   keeps the legacy fallback (no behavior change on failure paths).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from eidos_shared.types import (
    ApperceptionMode,
    ApperceptionResult,
    CouplingType,
    StressSignal,
    StressSource,
)

from autonomy_core.config import AutonomyConfig
from autonomy_core.outcome_ledger import reset_outcome_ledger
from autonomy_core.steps import PerceiveResult, PerceiveStep
from autonomy_core.tick_pipeline import TICK_STEP_ORDER, TickPipeline

# Sibling stub suite (same directory; pytest prepend import mode puts it on
# sys.path). Reused so the pipeline tests exercise the EXACT shipped stub
# signatures instead of a second copy that could drift.
from test_tick_pipeline import build_stub_registry, kwargs_of


# ======================================================================
# Fakes
# ======================================================================


def make_stress(level: float = 0.4) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_O,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )


class FakeAsyncApperception:
    """eidos ``ApperceptionClient`` shape: async ``apperceive(mass)``."""

    def __init__(self, coherence: float = 0.82, thought=(0.1, 0.2, 0.3)):
        self._coherence = coherence
        self._thought = list(thought)
        self.calls = 0

    async def apperceive(self, mass):  # noqa: ANN001 — duck-typed client
        self.calls += 1
        return SimpleNamespace(
            mode="normal",
            coherence=self._coherence,
            synthesized_mass={"thought_direction": self._thought},
            stress_level=float(mass.get("stress_level", 0.0)),
        )


class FakeAsyncSynthesize:
    """Async client exposing the preferred ``synthesize`` surface."""

    async def synthesize(self, percepts, memory=None, soul_modulation=None):  # noqa: ANN001
        return SimpleNamespace(
            mode=ApperceptionMode.NORMAL,
            coherence=0.75,
            synthesized_mass={"thought_direction": [0.4, 0.5, 0.6]},
        )


class RaisingAsyncApperception:
    """Async client whose RPC is down."""

    async def apperceive(self, mass):  # noqa: ANN001
        raise ConnectionError("RPC down")


# ======================================================================
# 1. aexecute() awaits the async client → real thought vector
# ======================================================================


class TestAexecuteAwaitableClient:
    @pytest.mark.asyncio
    async def test_async_client_yields_real_thought_vector(self):
        client = FakeAsyncApperception()
        step = PerceiveStep(apperception=client)

        result = await step.aexecute(make_stress(), prompt_text="tick analysis")

        assert isinstance(result, PerceiveResult)
        assert result.pending_thought == [0.1, 0.2, 0.3]  # thought_direction
        assert result.apperception_mode == "normal"
        assert result.result is not None
        assert result.result.coherence == 0.82  # measured coherence available
        assert client.calls == 1

    @pytest.mark.asyncio
    async def test_async_synthesize_path_also_awaited(self):
        step = PerceiveStep(apperception=FakeAsyncSynthesize())

        result = await step.aexecute(make_stress())

        assert result.pending_thought == [0.4, 0.5, 0.6]
        assert result.result.coherence == 0.75
        assert result.apperception_mode == ApperceptionMode.NORMAL

    @pytest.mark.asyncio
    async def test_sync_execute_with_async_client_still_degrades(self):
        """Policy preservation: execute() cannot await → close + degrade."""
        client = FakeAsyncApperception()
        step = PerceiveStep(apperception=client)

        result = step.execute(make_stress())

        assert result.apperception_mode == "degraded"
        assert result.pending_thought is None
        assert result.result is None


# ======================================================================
# 2. Client exception → degraded result + WARNING (policy preserved)
# ======================================================================


class TestAexecuteDegradationPolicy:
    @pytest.mark.asyncio
    async def test_client_exception_degrades_with_warning(self, caplog):
        step = PerceiveStep(apperception=RaisingAsyncApperception())

        with caplog.at_level(
            logging.WARNING, logger="autonomy_core.steps.perceive_step"
        ):
            result = await step.aexecute(make_stress())

        assert result.apperception_mode == "degraded"
        assert result.pending_thought is None
        assert result.result is None
        assert any("degrading" in rec.message.lower() for rec in caplog.records)

    @pytest.mark.asyncio
    async def test_wiring_error_still_fails_fast(self):
        """A wiring mistake is NOT degraded — identical on the async path."""
        step = PerceiveStep(apperception=object())
        with pytest.raises(TypeError, match="synthesize"):
            await step.aexecute(make_stress())


# ======================================================================
# 3. TickPipeline: hasattr fallback + async boundary
# ======================================================================


class TestPipelineAsyncBoundary:
    @pytest.mark.asyncio
    async def test_sync_double_without_aexecute_still_works(self):
        """PerceiveStub exposes only execute() — the fallback must carry."""
        log: list = []
        registry = build_stub_registry(log)
        perceive = registry.get("perceive")
        assert not hasattr(perceive, "aexecute")  # sanity: sync-only double

        pipeline = TickPipeline(registry)
        stress = await pipeline.execute_tick()

        outcome = pipeline.last_outcome
        assert stress is not None
        assert outcome.steps_executed == TICK_STEP_ORDER
        assert outcome.results["perceive"] is not None
        # the sync call received the shipped positional args
        call_args = kwargs_of(log, "perceive")["args"]
        assert len(call_args) == 3
        assert isinstance(call_args[2], dict)  # apperception_context
        assert "stress_level" in call_args[2]

    @pytest.mark.asyncio
    async def test_pipeline_awaits_aexecute_when_present(self):
        """A real PerceiveStep (async boundary) is awaited through the tick."""
        log: list = []
        registry = build_stub_registry(log)
        client = FakeAsyncApperception()
        registry.register_instance("perceive", PerceiveStep(apperception=client))

        pipeline = TickPipeline(registry)
        await pipeline.execute_tick()

        outcome = pipeline.last_outcome
        assert client.calls == 1  # the service was actually called
        perceive_result = outcome.results["perceive"]
        assert isinstance(perceive_result, PerceiveResult)
        assert perceive_result.pending_thought == [0.1, 0.2, 0.3]
        assert perceive_result.result.coherence == 0.82

    @pytest.mark.asyncio
    async def test_pipeline_degraded_perceive_keeps_tick_running(self):
        """Client down through the async boundary → degraded, tick continues."""
        log: list = []
        registry = build_stub_registry(log)
        registry.register_instance(
            "perceive", PerceiveStep(apperception=RaisingAsyncApperception())
        )

        pipeline = TickPipeline(registry)
        await pipeline.execute_tick()

        outcome = pipeline.last_outcome
        perceive_result = outcome.results["perceive"]
        assert perceive_result.apperception_mode == "degraded"
        assert perceive_result.pending_thought is None
        assert outcome.steps_executed == TICK_STEP_ORDER  # tick ran to the end


# ======================================================================
# 4. Coherence propagation: TickResult → stress detector (core.py)
# ======================================================================


def _fast_fail_clients(core, monkeypatch) -> None:
    """Pin every external RPC seam except apperception to fail fast."""
    seams = (
        ("predict_learn_client", ("predict", "learn")),
        ("reflexd_client", ("execute_tool",)),
        ("temporal_store_client", ("store_fact", "query_facts", "reconcile")),
        ("curiosity_client", ("tick",)),
    )
    for attr, methods in seams:
        client = getattr(core, attr, None)
        if client is None:
            continue
        for method in methods:
            if hasattr(client, method):
                monkeypatch.setattr(
                    client,
                    method,
                    AsyncMock(side_effect=ConnectionError("rpc down (test)")),
                )


class SpyStressDetector:
    """Records update_from_tick_metrics() kwargs for assertions."""

    def __init__(self):
        self.received: list[dict] = []

    def update_from_tick_metrics(self, **kwargs):
        self.received.append(kwargs)
        return None


async def _make_pipeline_core(tmp_path, monkeypatch):
    """Production-wired core (create_core) with isolated HOME + ledger + spy."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    reset_outcome_ledger()

    from autonomy_core.tick import create_core

    config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
    core = await create_core(config)
    _fast_fail_clients(core, monkeypatch)

    spy = SpyStressDetector()
    monkeypatch.setattr(core.coupling_monitor, "stress_detector", spy, raising=False)
    reset_outcome_ledger()
    return core, spy


@pytest.mark.asyncio
async def test_measured_coherence_reaches_tick_result_and_stress_detector(
    tmp_path, monkeypatch
):
    """Healthy service: measured coherence → TickResult + stress detector."""
    core, spy = await _make_pipeline_core(tmp_path, monkeypatch)
    measured = ApperceptionResult(
        mode=ApperceptionMode.NORMAL,
        coherence=0.9,
        synthesized_mass={"thought_direction": [0.2, 0.3, 0.4]},
        stress_level=0.1,
    )
    apperceive = AsyncMock(return_value=measured)
    monkeypatch.setattr(core.apperception_client, "apperceive", apperceive)

    result = await core.autonomous_tick()

    assert result.error is None
    # the apperception service was called this tick (acceptance: every tick)
    assert apperceive.called

    # PREDICT receives a real thought vector (pending_thought non-None)
    perceive = result.pipeline_outcome.results["perceive"]
    assert perceive.pending_thought is not None
    assert perceive.pending_thought == [0.2, 0.3, 0.4]

    # TickResult.coherence carries the measured value
    assert result.coherence == 0.9

    # stress detector receives the measured value — not 0.0
    assert len(spy.received) == 1
    assert spy.received[0]["coherence"] == 0.9


@pytest.mark.asyncio
async def test_degraded_perceive_keeps_legacy_coherence_fallback(
    tmp_path, monkeypatch
):
    """Failure path unchanged: degraded perceive → coherence stays None,
    stress detector falls back to the legacy system-state value (0.0 —
    SystemState carries no coherence field)."""
    core, spy = await _make_pipeline_core(tmp_path, monkeypatch)
    monkeypatch.setattr(
        core.apperception_client,
        "apperceive",
        AsyncMock(side_effect=ConnectionError("RPC down (test)")),
    )

    result = await core.autonomous_tick()

    assert result.error is None
    perceive = result.pipeline_outcome.results["perceive"]
    assert perceive.apperception_mode == "degraded"
    assert result.coherence is None  # no measured value → legacy fallback
    assert len(spy.received) == 1
    assert spy.received[0]["coherence"] == 0.0