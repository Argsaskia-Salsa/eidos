#!/usr/bin/env python3
"""Run 100 ticks, measure performance."""
import asyncio
import statistics
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "services" / "autonomy-core" / "src"))

from autonomy_core import AutonomousCore
from autonomy_core.config import AutonomyConfig, load_config
from autonomy_core.mcp_client import ApperceptionClient, PredictLearnClient, ReflexdClient
from autonomy_core.agenda import AgendaEngine
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.governance import GovernanceEngine
from autonomy_core.stress import StressDetector
from autonomy_core.state import create_state_vector


class MockApperceptionClient:
    """Mock client for benchmarking without network calls."""

    async def apperceive(self, mass):
        from eidos_shared.types import ApperceptionResult, ApperceptionMode
        return ApperceptionResult(
            mode=ApperceptionMode.NORMAL,
            coherence=0.8,
            synthesized_mass={"valence": 0.5, "arousal": 0.3, "clarity": 0.7},
            stress_level=0.1,
        )

    async def health_check(self):
        return True

    async def close(self):
        pass

    def get_circuit_breaker_state(self):
        return {"state": "closed"}


class MockPredictLearnClient:
    """Mock client for benchmarking."""

    async def predict(self, candidates, system_state):
        from eidos_shared.types import PreventivePlan
        return [
            PreventivePlan(
                action={"tool": "speak", "parameters": {"text": "test"}},
                predicted_state={"valence": 0.6, "arousal": 0.4, "clarity": 0.8},
                acceptor_score={"viability": 0.7, "valence": 0.6, "arousal": 0.4, "clarity": 0.8},
                confidence=0.8,
            )
        ]

    async def learn(self, prediction, actual):
        return {"status": "updated"}

    async def model_status(self):
        return {"status": "ok"}

    async def health_check(self):
        return True

    async def close(self):
        pass

    def get_circuit_breaker_state(self):
        return {"state": "closed"}


class MockReflexdClient:
    """Mock client for benchmarking."""

    async def execute_tool(self, tool_name, arguments):
        return {"status": "executed"}

    async def health_check(self):
        return True

    async def close(self):
        pass

    def get_circuit_breaker_state(self):
        return {"state": "closed"}


async def benchmark():
    config = AutonomyConfig(
        tick_interval=30,
        apperception_mcp_url="http://localhost:8780",
        predict_learn_mcp_url="http://localhost:8781",
        reflexd_mcp_url="http://localhost:8770",
    )

    state, persistence = create_state_vector(config)

    agenda = AgendaEngine(config)
    desire_engine = IntrinsicDesireEngine(config)
    motive_hierarchy = MotiveHierarchy()
    governance = GovernanceEngine(config)
    stress_detector = StressDetector(config)

    apperception_client = MockApperceptionClient()
    predict_learn_client = MockPredictLearnClient()
    reflexd_client = MockReflexdClient()

    core = AutonomousCore(
        config=config,
        agenda_engine=agenda,
        desire_engine=desire_engine,
        motive_hierarchy=motive_hierarchy,
        governance_engine=governance,
        stress_detector=stress_detector,
        state_vector=state,
        state_persistence=persistence,
        apperception_client=apperception_client,
        predict_learn_client=predict_learn_client,
        reflexd_client=reflexd_client,
    )

    latencies = []
    for i in range(100):
        start = time.perf_counter()
        result = await core.autonomous_tick()
        elapsed = (time.perf_counter() - start) * 1000
        latencies.append(elapsed)

        if i % 20 == 0:
            print(f"Tick {i}: {elapsed:.1f}ms (stress={result.stress_signal.level:.2f})")

    print(f"\nResults (100 ticks):")
    print(f"  p50: {statistics.median(latencies):.1f}ms")
    print(f"  p95: {statistics.quantiles(latencies, n=20)[18]:.1f}ms")
    print(f"  p99: {max(latencies):.1f}ms")
    print(f"  mean: {statistics.mean(latencies):.1f}ms")
    print(f"  min: {min(latencies):.1f}ms")
    print(f"  max: {max(latencies):.1f}ms")

    # Memory check
    try:
        import psutil
        process = psutil.Process()
        print(f"  Memory: {process.memory_info().rss / 1024 / 1024:.1f} MB")
    except ImportError:
        print("  Memory: psutil not available")

    # Check if p95 target met
    p95 = statistics.quantiles(latencies, n=20)[18]
    if p95 < 200:
        print(f"\nPASS: p95 ({p95:.1f}ms) < 200ms target")
        return 0
    else:
        print(f"\nFAIL: p95 ({p95:.1f}ms) >= 200ms target")
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(benchmark())
    sys.exit(exit_code)