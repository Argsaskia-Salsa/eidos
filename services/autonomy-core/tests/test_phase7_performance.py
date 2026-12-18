"""Epic 7.12.4 — Performance benchmarks.

AC: benchmarks recorded, baseline gated. Target: tick latency ≤ existing
``autonomous_tick`` p99 × 1.2 (baseline recorded by 7.3.4, re-gated here
per Honoka's design note).

Since Phase 7 runs TickPipeline + GenerativeCore **sequentially**, both are
measured separately *and* combined — the combined latency is what gates
the p99.

Recorded markers (visible in captured test output):
- ``PHASE7_PERFORMANCE_BENCHMARK`` — pipeline / generative / combined p99
  vs. the legacy ``autonomous_tick`` baseline + budget
- ``GENERATIVE_CORE_CYCLE_BENCHMARK`` — mean/max GenerativeCore cycle time
- ``PHASE7_MEMORY_BENCHMARK`` — tracemalloc peak over 200 real-step ticks
"""

from __future__ import annotations

import time
import tracemalloc
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from eidos_shared.types import (
    ApperceptionMode,
    ApperceptionResult,
    StressSignal,
    StressSource,
    CouplingType,
)

from autonomy_core.generative_core import GenerativeCore
from autonomy_core.motive import CouplingSignature, LeadingMotiveResult
from autonomy_core.outcome_ledger import OutcomeLedger, OutcomeLedgerConfig
from autonomy_core.tick_pipeline import TickPipeline, build_default_registry


# ---------------------------------------------------------------------------
# Measurement helpers (7.3.4 harness pattern)
# ---------------------------------------------------------------------------


async def _measure_latencies(run_once, n: int, warmup: int) -> list[float]:
    """Warmup + n timed runs; returns per-run durations in milliseconds."""
    for _ in range(warmup):
        await run_once()
    times_ms: list[float] = []
    for _ in range(n):
        started = time.perf_counter()
        await run_once()
        times_ms.append((time.perf_counter() - started) * 1000.0)
    return times_ms


def _measure_latencies_sync(run_once, n: int, warmup: int) -> list[float]:
    for _ in range(warmup):
        run_once()
    times_ms: list[float] = []
    for _ in range(n):
        started = time.perf_counter()
        run_once()
        times_ms.append((time.perf_counter() - started) * 1000.0)
    return times_ms


def _p99(times_ms: list[float]) -> float:
    return float(np.percentile(times_ms, 99))


# ---------------------------------------------------------------------------
# Component builders
# ---------------------------------------------------------------------------


def _perf_registry():
    """Real-step registry with mocked externals (probe-verified wiring)."""
    monitor = MagicMock()
    monitor.get_formation_rate.return_value = {
        "rate_per_hour": 1.0,
        "idle_hours": 0.0,
    }
    detector = MagicMock()
    detector.detect.return_value = StressSignal(
        level=0.4,
        source=StressSource.A_W,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )
    motive = MagicMock()
    motive.select_leading.return_value = LeadingMotiveResult(
        leading=CouplingSignature(
            id="ethical_A_O",
            activation=0.5,
            valence=0.2,
            ethical_weight=0.6,
            prers_profile={},
            stress_triggers={},
            last_fired_hours_ago=0.0,
        ),
        all_scores={},
        shift_event=None,
        rationale="perf-benchmark",
    )
    return build_default_registry(
        stress_detector=detector,
        coupling_monitor=monitor,
        apperception=MagicMock(),
        forward_model=MagicMock(),
        motive_hierarchy=motive,
        goal_generator=MagicMock(generate_goals=MagicMock(return_value=[])),
        goal_monitor=MagicMock(
            evaluate_all=MagicMock(return_value=[]),
            get_goals_to_continue=MagicMock(return_value=[]),
            get_goals_to_modify=MagicMock(return_value=[]),
            get_goals_to_abandon=MagicMock(return_value=[]),
        ),
        reality_test=MagicMock(),
        effect_gateway=MagicMock(
            execute=AsyncMock(
                return_value=SimpleNamespace(executed=True, status="ok")
            )
        ),
        activate_fn=AsyncMock(return_value={"success": True}),
    )


class _FakeMonitor:
    def get_formation_rate(self, window_hours=None):
        return {"rate_per_hour": 1.5, "idle_hours": 0.0}


class _FakeHierarchy:
    def select_leading(self, context):
        return SimpleNamespace(
            leading=SimpleNamespace(id="ethical_A_O", valence=0.3)
        )


def _perf_generative_core() -> GenerativeCore:
    ledger = OutcomeLedger(
        now_fn=time.time,
        config=OutcomeLedgerConfig(persistence_enabled=False),
    )
    return GenerativeCore(
        coupling_monitor=_FakeMonitor(),
        motive_hierarchy=_FakeHierarchy(),
        outcome_ledger=ledger,
    )


# ---------------------------------------------------------------------------
# Baseline: legacy autonomous_tick (7.3.4 fixture, copied verbatim)
# ---------------------------------------------------------------------------


@pytest.fixture
def baseline_core(tmp_path):
    """Real AutonomousCore with mocked MCP clients (test_core.py pattern,
    legacy autonomous_tick path — no pipeline attached)."""
    from autonomy_core.agenda import AgendaEngine
    from autonomy_core.config import AutonomyConfig
    from autonomy_core.core import AutonomousCore
    from autonomy_core.desire import IntrinsicDesireEngine
    from autonomy_core.governance import GovernanceEngine
    from autonomy_core.mcp_client import (
        ApperceptionClient,
        CuriosityClient,
        PredictLearnClient,
        ReflexdClient,
        TemporalStoreClient,
    )
    from autonomy_core.motive import MotiveHierarchy
    from autonomy_core.state import StateVector, StateVectorPersistence
    from autonomy_core.stress import StressDetector
    from autonomy_core.teleological_persistence import create_teleological_persistence

    config = AutonomyConfig()

    apperception = AsyncMock(spec=ApperceptionClient)
    apperception.apperceive.return_value = ApperceptionResult(
        mode=ApperceptionMode.NORMAL, coherence=0.8,
        synthesized_mass={"valence": 0.3, "arousal": 0.5, "clarity": 0.6},
        stress_level=0.2,
    )
    predict_learn = AsyncMock(spec=PredictLearnClient)
    predict_learn.predict.return_value = {"plans": []}
    predict_learn.learn.return_value = {}
    reflexd = AsyncMock(spec=ReflexdClient)
    reflexd.execute_tool.return_value = {"success": True}
    temporal_store = AsyncMock(spec=TemporalStoreClient)
    curiosity = AsyncMock(spec=CuriosityClient)
    curiosity.tick.return_value = {"result": {"structuredContent": {
        "drive_value": 0.3, "components": {}, "safety_gate_open": True,
        "modulations": {},
    }}}

    state = StateVector(
        valence=0.2,
        active_couplings={"ethical_A_O": 0.5},
        prers_scores={"ethical_clarity": 0.5},
        coupling_formation_rate=1.0,
        valence_gradients={
            "strategic_A_W": 0.0, "ethical_A_O": 0.1, "adaptive_A_A": 0.2,
            "pattern_A_W": 0.1, "exploratory_A_W": 0.15,
        },
        last_desire_cycle=datetime.now(UTC),  # prevent autonomous goal spam
    )
    persistence = MagicMock(spec=StateVectorPersistence)
    teleological_persistence = create_teleological_persistence(
        storage_path=tmp_path / "teleological.json",
    )

    return AutonomousCore(
        config=config,
        agenda_engine=AgendaEngine(config),
        desire_engine=IntrinsicDesireEngine(config),
        motive_hierarchy=MotiveHierarchy(soul_manager=None, coupling_monitor=None),
        governance_engine=GovernanceEngine(config),
        stress_detector=StressDetector(config),
        state_vector=state,
        state_persistence=persistence,
        apperception_client=apperception,
        predict_learn_client=predict_learn,
        reflexd_client=reflexd,
        temporal_store_client=temporal_store,
        curiosity_client=curiosity,
        teleological_persistence=teleological_persistence,
    )


# ---------------------------------------------------------------------------
# Benchmarks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_combined_p99_within_baseline_budget(baseline_core):
    """AC 7.12.4: pipeline + GenerativeCore (sequential, per Honoka) p99 ≤
    legacy autonomous_tick p99 × 1.2. Separate component numbers are
    recorded too, so a future regression can be attributed."""
    # --- pipeline side: real steps, mocked externals ---
    pipeline = TickPipeline(_perf_registry())
    pipeline_times = await _measure_latencies(
        lambda: pipeline.execute_tick(), n=150, warmup=20
    )

    # --- generative side: 4-phase FS cycle ---
    generative = _perf_generative_core()
    generative.start()
    generative_times = _measure_latencies_sync(
        generative.tick, n=150, warmup=20
    )

    # --- combined: sequential per tick (what 7.11 actually runs) ---
    async def combined_tick():
        await pipeline.execute_tick()
        generative.tick()

    combined_times = await _measure_latencies(
        combined_tick, n=150, warmup=20
    )

    # --- baseline: legacy autonomous_tick with mocked clients ---
    baseline_times = await _measure_latencies(
        lambda: baseline_core.autonomous_tick(), n=100, warmup=10
    )

    pipeline_p99 = _p99(pipeline_times)
    generative_p99 = _p99(generative_times)
    combined_p99 = _p99(combined_times)
    baseline_p99 = _p99(baseline_times)
    budget_ms = baseline_p99 * 1.2
    ratio = combined_p99 / baseline_p99 if baseline_p99 > 0 else 0.0

    print(
        f"PHASE7_PERFORMANCE_BENCHMARK "
        f"pipeline_p99_ms={pipeline_p99:.4f} "
        f"generative_p99_ms={generative_p99:.4f} "
        f"combined_p99_ms={combined_p99:.4f} "
        f"baseline_autonomous_tick_p99_ms={baseline_p99:.4f} "
        f"ratio={ratio:.4f} budget_ms={budget_ms:.4f} "
        f"pipeline_samples={len(pipeline_times)} "
        f"generative_samples={len(generative_times)} "
        f"combined_samples={len(combined_times)} "
        f"baseline_samples={len(baseline_times)}"
    )

    assert pipeline_p99 > 0.0
    assert generative_p99 > 0.0
    assert combined_p99 > 0.0
    assert baseline_p99 > 0.0
    assert combined_p99 <= budget_ms, (
        f"combined p99 {combined_p99:.3f}ms exceeds budget {budget_ms:.3f}ms "
        f"(baseline p99 {baseline_p99:.3f}ms × 1.2); "
        f"pipeline={pipeline_p99:.3f}ms generative={generative_p99:.3f}ms"
    )


def test_generative_cycle_time_recorded():
    """Benchmarks recorded (AC): mean/max GenerativeCore 4-phase cycle time
    over 50 cycles with the default (wall-clock) now_fn."""
    core = _perf_generative_core()
    core.start()
    durations_ms = _measure_latencies_sync(core.tick, n=50, warmup=5)
    mean_ms = sum(durations_ms) / len(durations_ms)
    max_ms = max(durations_ms)
    print(
        f"GENERATIVE_CORE_CYCLE_BENCHMARK mean_ms={mean_ms:.4f} "
        f"max_ms={max_ms:.4f} cycles={len(durations_ms)}"
    )
    assert mean_ms > 0.0
    # generous ceiling — the real gate is the tick-level p99 above
    assert max_ms < 5000.0, f"generative cycle blew up: max {max_ms:.1f}ms"


def test_memory_footprint_recorded():
    """Benchmarks recorded (AC): tracemalloc peak over 200 real-step ticks
    (warmup excluded). Generous ceiling — catches runaway allocation, not
    micro-drift."""

    async def _scenario() -> tuple[int, int]:
        pipeline = TickPipeline(_perf_registry())
        for _ in range(20):
            await pipeline.execute_tick()  # warmup (not traced)
        tracemalloc.start()
        try:
            for _ in range(200):
                await pipeline.execute_tick()
            current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        return current, peak

    current, peak = __import__("asyncio").run(_scenario())
    peak_mb = peak / 1e6
    current_mb = current / 1e6
    print(
        f"PHASE7_MEMORY_BENCHMARK peak_mb={peak_mb:.2f} "
        f"current_mb={current_mb:.2f} ticks=200"
    )
    assert peak_mb < 256.0, f"runaway allocation: peak {peak_mb:.1f}MB over 200 ticks"