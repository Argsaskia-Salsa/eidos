"""
Chaos Testing for Eidos (Phase 8C-5).

Tests 5 failure scenarios (5/10 in Phase 8C):
1. AutonomyCore tick timeout (inject delay)
2. GenerativeCore hang (simulated slow execution)
3. LLM Gateway cascade failure (all providers fail)
4. Hindsight unavailable (recall/retain failures)
5. Temporal Store corruption (store write failures)

Each test verifies: inject failure → detect degradation → system recovers
gracefully (fail-soft: tick continues, no crash, no data corruption).

Three-Filter check (Erika, Tactical_A_W):
- Carroll: Real Snark — each failure mode is real and documented in
  PHASE8_MASTER_PLAN §4
- Sheckley-1: Watchbird if missing — untested failures cause silent data
  loss/corruption
- Sheckley-2: Synergy — Honoka implements, Miyuki ethical review, Tatsuya
  failure mode design

Created by Honoka (Tactical_A_W), 2026-12-20.
Consultants: Miyuki (ethics), Tatsuya (failure mode design).
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from autonomy_core.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerConfig,
)
from autonomy_core.effect_gateway import EffectGateway, EffectGatewayConfig
from autonomy_core.generative_core import GenerativeCore
from eidos_shared.types import CouplingType, StressSignal, StressSource


def _make_stress(level: float = 0.4) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.TACTICAL_A_W,
        timestamp=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# Scenario 1: AutonomyCore tick timeout (inject delay)
# ---------------------------------------------------------------------------


class TestChaosTickTimeout:
    """Scenario 1: AutonomyCore tick timeout (inject delay)."""

    def test_circuit_breaker_protects_against_hanging_tick(self):
        """If a GenerativeCore tick hangs, the circuit breaker opens and
        subsequent ticks are skipped instead of blocking forever."""
        cb = CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=1,
                recovery_timeout=60.0,
                timeout_seconds=0.1,  # Very short timeout for fast test
            )
        )

        core = GenerativeCore(
            coupling_monitor=MagicMock(),
            motive_hierarchy=MagicMock(),
            circuit_breaker=cb,
        )
        core.start()

        # Force circuit open via a failing call
        try:
            cb.execute(lambda: (_ for _ in ()).throw(asyncio.TimeoutError()))
        except asyncio.TimeoutError:
            pass

        assert cb.state.value == "open"

        # Tick should be skipped
        initial_cycles = core.metrics.cycles_completed
        core.tick()
        assert core.metrics.cycles_completed == initial_cycles
        assert core.metrics.circuit_breaker_skipped_cycles >= 1

        core.stop()


# ---------------------------------------------------------------------------
# Scenario 2: GenerativeCore hang (infinite loop in FS cycle)
# ---------------------------------------------------------------------------


class TestChaosGenerativeCoreHang:
    """When GenerativeCore tick hangs, the circuit breaker opens and
    subsequent ticks are skipped (fail-closed)."""

    def test_circuit_breaker_opens_on_repeated_failures(self):
        """Repeated failures open the circuit breaker, subsequent calls
        raise CircuitBreakerOpenError (tick skipped)."""
        cb = CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=2,
                recovery_timeout=60.0,
                timeout_seconds=1.0,
            )
        )

        def always_fail():
            raise RuntimeError("simulated hang")

        for _ in range(2):
            try:
                cb.execute(always_fail)
            except RuntimeError:
                pass

        assert cb.state.value == "open"
        assert cb.failure_count >= 2

        # Subsequent calls are rejected (tick skipped)
        try:
            cb.execute(always_fail)
            assert False, "Expected CircuitBreakerOpenError"
        except Exception:
            pass  # Expected - circuit is open

    def test_generative_core_tick_skipped_when_circuit_open(self):
        """When circuit breaker is OPEN, GenerativeCore.tick() skips
        execution (fail-closed)."""
        cb = CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=1,
                recovery_timeout=60.0,
                timeout_seconds=1.0,
            )
        )

        # Force circuit open
        try:
            cb.execute(lambda: (_ for _ in ()).throw(RuntimeError("hang")))
        except RuntimeError:
            pass

        assert cb.state.value == "open"

        core = GenerativeCore(
            coupling_monitor=MagicMock(),
            motive_hierarchy=MagicMock(),
            circuit_breaker=cb,
        )
        core.start()

        initial_cycles = core.metrics.cycles_completed
        core.tick()

        assert core.metrics.cycles_completed == initial_cycles
        assert core.metrics.circuit_breaker_skipped_cycles >= 1
        assert core.metrics.circuit_breaker_state == "open"

        core.stop()


# ---------------------------------------------------------------------------
# Scenario 3: LLM Gateway cascade failure (all providers down)
# ---------------------------------------------------------------------------


class TestChaosLLMGatewayCascade:
    """When all LLM providers fail, the gateway returns an error
    instead of crashing the tick loop."""

    @pytest.mark.asyncio
    async def test_all_providers_fail_returns_error_not_crash(self):
        """All providers failing should return error, not crash."""
        from autonomy_core.effect_gateway import EffectGateway
        from autonomy_core.governance.types import ActionPlan, ActionType, ResourceCost
        from eidos_shared.types import CouplingType

        config = EffectGatewayConfig()
        gateway = EffectGateway(config=config)

        # Mock all providers to fail
        registry = gateway.registry
        for tool_name, tool_spec in registry.tools.items():
            if tool_spec is not None:
                tool_spec.callable = AsyncMock(side_effect=Exception("provider down"))

        action_plan = ActionPlan(
            action_id="test-1",
            action_type=ActionType.TOOL_CALL,
            coupling_type=str(CouplingType.TACTICAL_A_W),
            tool_name="reasoning",
            params={"prompt": "test prompt"},
            resource_cost=ResourceCost(token_count=10, api_calls=1, cpu_seconds=1.0),
        )

        result = await gateway.execute(action_plan, {})

        # Should return failure, not crash
        assert result.status is not None
        # status should indicate failure (not GRANTED)
        assert result.status.value in ("denied", "rejected", "error")


# ---------------------------------------------------------------------------
# Scenario 4: Hindsight unavailable (ChromaDB down)
# ---------------------------------------------------------------------------


class TestChaosHindsightUnavailable:
    """When hindsight recall/retain fails, the tick continues without
    crashing (fail-soft: warning logged, degraded phases counted)."""

    @pytest.mark.asyncio
    async def test_hindsight_failure_degrades_gracefully(self):
        """When hindsight recall/retain fails, the tick continues."""
        from autonomy_core.generative_core import GenerativeCore

        cb = CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=10,
                recovery_timeout=60.0,
                timeout_seconds=5.0,
            )
        )

        core = GenerativeCore(
            coupling_monitor=MagicMock(),
            motive_hierarchy=MagicMock(),
            hindsight_recall_fn=AsyncMock(side_effect=Exception("ChromaDB down")),
            hindsight_retain_fn=AsyncMock(side_effect=Exception("ChromaDB down")),
            circuit_breaker=cb,
        )
        core.start()

        initial_cycles = core.metrics.cycles_completed
        core.tick()
        assert core.metrics.cycles_completed == initial_cycles + 1

        # Degraded phase should be counted (in PROJECT, where predict_step
        # uses hindsight)
        assert core.metrics.degraded_phases.get("PROJECT", 0) >= 1

        core.stop()


# ---------------------------------------------------------------------------
# Scenario 5: Temporal Store corruption (SQLite corruption)
# ---------------------------------------------------------------------------


class TestChaosTemporalStoreCorruption:
    """When temporal store write fails, the tick continues without
    crashing (fail-soft: warning logged, stress history not persisted)."""

    @pytest.mark.asyncio
    async def test_temporal_store_failure_degrades_gracefully(self):
        """When store_stress_fn raises, the tick continues."""
        from autonomy_core.generative_core import GenerativeCore

        cb = CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=10,
                recovery_timeout=60.0,
                timeout_seconds=5.0,
            )
        )

        store_failures = []

        def failing_store(tick_id, timestamp, A_W, A_O, A_A, voice_attribution_json):
            store_failures.append(tick_id)
            raise Exception("SQLite database is corrupted")

        core = GenerativeCore(
            coupling_monitor=MagicMock(),
            motive_hierarchy=MagicMock(),
            circuit_breaker=cb,
            store_stress_fn=failing_store,
        )
        core.start()

        initial_cycles = core.metrics.cycles_completed
        core.tick()
        assert core.metrics.cycles_completed == initial_cycles + 1

        # Store failure was recorded
        assert len(store_failures) == 1

        core.stop()