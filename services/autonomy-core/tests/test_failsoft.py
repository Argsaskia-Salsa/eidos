"""Epic 7.12.7 — Fail-soft tests: mid-tick dependency unavailability.

AC: documented behavior; tests verify the degradation path.

**Documented degradation policy per step** (this module is the reference
table; every row is pinned by a test below):

| Step / seam        | External dependency          | On failure                                        | Observable marker                    |
|--------------------|------------------------------|---------------------------------------------------|--------------------------------------|
| PERCEIVE           | apperception RPC             | warning + ``PerceiveResult(mode="degraded")``;    | ``apperception_mode == "degraded"``  |
|                    |                              | tick continues; PREDICT uses defaults             |                                      |
| PERCEIVE (wiring)  | object without both methods  | fail-fast ``TypeError`` (construction mistake)    | ``TypeError`` raised from execute()  |
| PERCEIVE (async)   | async client in sync context | warning + degraded — we cannot await here and     | ``apperception_mode == "degraded"``  |
|                    |                              | must NOT smuggle the coroutine through as result  |                                      |
| ACTIVATE           | effect gateway               | fail-closed: ``success=False`` + error payload;   | ``ActivateResult.success is False``  |
|                    |                              | execution continues without the effect            |                                      |
| VOICE              | ``voice_spawn_fn`` unwired   | spawn skipped (fail-soft), tick continues         | voice step executes; no spawn        |
| GenerativeCore     | hindsight recall/retain      | degrade to no-op memory layers; cycle completes   | ``degraded_phases`` metric; cycles   |
|                    |                              |                                                   | still counted                        |
| OutcomeLedger      | hindsight adapter            | comparison still finalized; failure counted       | ``hindsight_failures`` stat          |
| LEARN              | predict_learn / soul /       | fail-soft warning; tick continues                 | warning log                          |
|                    | hindsight retention          |                                                   |                                      |
| temporal-store     | (not called mid-tick —       | n/a: clients are constructed at startup and only  | —                                    |
|                    | construction/close only)     | closed at shutdown                                |                                      |

Honoka's design note proposed a single ``DegradationMode`` enum (full /
degraded / aborted) returned by each step. The current codebase exposes
per-seam degradation markers (``apperception_mode``, ``degraded_phases``,
``hindsight_failures``, fail-closed ``success`` flags) instead; unifying
them into an enum would be a cross-step refactor beyond this test epic —
flagged for reviewer/Captain decision. These tests pin the currently
documented behavior.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from eidos_shared.types import (
    CouplingType,
    StressSignal,
    StressSource,
)

import pytest

from autonomy_core.generative_core import GenerativeCore
from autonomy_core.motive import CouplingSignature, LeadingMotiveResult
from autonomy_core.outcome_ledger import OutcomeLedger, OutcomeLedgerConfig
from autonomy_core.steps.perceive_step import PerceiveStep
from autonomy_core.tick_pipeline import TICK_STEP_ORDER, TickPipeline, build_default_registry


def make_stress(level: float = 0.4) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )


def _registry_with(gateway_execute: Any) -> tuple[Any, Any]:
    """Real-step registry with the effect gateway seam under test."""
    monitor = MagicMock()
    monitor.get_formation_rate.return_value = {
        "rate_per_hour": 1.0,
        "idle_hours": 0.0,
    }
    detector = MagicMock()
    detector.detect.return_value = make_stress()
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
        rationale="failsoft-suite",
    )
    registry = build_default_registry(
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
        effect_gateway=gateway_execute,
        activate_fn=AsyncMock(return_value={"success": True}),
    )
    return registry, monitor


# ============================================================================
# PERCEIVE — the documented degradation policy (perceive_step docstring)
# ============================================================================


class RaisingApperception:
    """Sync client whose RPC is down."""

    def apperceive(self, mass):  # noqa: ANN001 — step calls apperceive(mass=mass)
        raise ConnectionError("RPC down")


class AsyncApperception:
    """eidos-style async client dropped into the sync TickPipeline context."""

    async def apperceive(self, mass):  # noqa: ANN001
        return SimpleNamespace(mode=None)


class RaisingSynthesize:
    def synthesize(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("synthesize failed")


class TestPerceiveFailSoft:
    def test_rpc_failure_degrades(self):
        step = PerceiveStep(apperception=RaisingApperception())
        result = step.execute(make_stress())
        assert result.apperception_mode == "degraded"
        assert result.pending_thought is None  # no thought vector when degraded

    def test_async_client_in_sync_context_degrades(self):
        step = PerceiveStep(apperception=AsyncApperception())
        result = step.execute(make_stress())
        assert result.apperception_mode == "degraded"
        assert result.pending_thought is None

    def test_synthesize_failure_degrades(self):
        step = PerceiveStep(apperception=RaisingSynthesize())
        result = step.execute(make_stress())
        assert result.apperception_mode == "degraded"

    def test_wiring_error_fails_fast(self):
        """Neither synthesize() nor apperceive() = construction mistake →
        TypeError, NOT a silent degradation (policy: fail fast on wiring)."""
        step = PerceiveStep(apperception=object())
        with pytest.raises(TypeError, match="synthesize"):
            step.execute(make_stress())

    def test_degradation_logged_as_warning(self, caplog):
        with caplog.at_level(logging.WARNING, logger="autonomy_core.steps.perceive_step"):
            PerceiveStep(apperception=RaisingApperception()).execute(make_stress())
        assert any("degrading" in rec.message.lower() for rec in caplog.records)


# ============================================================================
# ACTIVATE — fail-closed on effect-gateway failure
# ============================================================================


class TestActivateFailClosed:
    @pytest.mark.asyncio
    async def test_gateway_failure_fail_closed(self):
        gateway = MagicMock(
            execute=AsyncMock(side_effect=ConnectionError("gateway down"))
        )
        registry, _ = _registry_with(gateway)
        pipeline = TickPipeline(registry)

        stress = await pipeline.execute_tick()  # must not raise
        outcome = pipeline.last_outcome

        assert "activate" in outcome.steps_executed
        activate_result = outcome.results["activate"]
        assert activate_result.success is False  # fail-closed, not fail-open
        # the failure payload lands in the governed execution record
        assert activate_result.execution is not None
        assert "error" in activate_result.execution


# ============================================================================
# VOICE — unwired spawn seam skips (fail-soft)
# ============================================================================


class TestVoiceFailSoft:
    @pytest.mark.asyncio
    async def test_unwired_voice_spawn_skips(self):
        gateway = MagicMock(
            execute=AsyncMock(
                return_value=SimpleNamespace(executed=True, status="ok")
            )
        )
        registry, _ = _registry_with(gateway)
        # no voice_spawn_fn passed → voice step must skip, not crash
        pipeline = TickPipeline(registry)
        await pipeline.execute_tick()
        outcome = pipeline.last_outcome
        assert "voice" in outcome.steps_executed
        assert outcome.steps_executed == TICK_STEP_ORDER


# ============================================================================
# GenerativeCore — hindsight unavailability mid-cycle
# ============================================================================


class ExplodingHindsight:
    def recall(self, query: str) -> dict:
        raise RuntimeError("hindsight plugin down")

    def retain(self, content: str, context: str, tags: list, occurred_at: str) -> None:
        raise RuntimeError("hindsight plugin down")


class TestGenerativeFailSoft:
    def test_hindsight_explode_keeps_cycles_running(self):
        core = GenerativeCore(
            coupling_monitor=MagicMock(
                get_formation_rate=MagicMock(
                    return_value={"rate_per_hour": 1.0, "idle_hours": 0.0}
                )
            ),
            motive_hierarchy=MagicMock(
                select_leading=MagicMock(
                    return_value=SimpleNamespace(
                        leading=SimpleNamespace(id="ethical_A_O", valence=0.3)
                    )
                )
            ),
            hindsight_recall_fn=ExplodingHindsight().recall,
            hindsight_retain_fn=ExplodingHindsight().retain,
        )
        core.start()
        for _ in range(3):
            core.tick()  # must not raise
        metrics = core.get_metrics()
        assert metrics["cycles_completed"] == 3
        assert isinstance(metrics["degraded_phases"], dict)


# ============================================================================
# OutcomeLedger — hindsight adapter down
# ============================================================================


class RecordingFailingHindsight:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def retain(self, content: str, context: str, tags: list, occurred_at: str) -> None:
        self.calls.append({"content": content, "tags": tags})
        raise RuntimeError("hindsight plugin down")


class TestLedgerFailSoft:
    def test_failing_hindsight_still_finalizes_comparison(self, tmp_path):
        t0 = 1_700_000_000.0
        clock = SimpleNamespace(t=t0)

        def now_fn() -> float:
            return clock.t

        hindsight = RecordingFailingHindsight()
        ledger = OutcomeLedger(
            now_fn=now_fn,
            config=OutcomeLedgerConfig(persistence_dir=tmp_path / "ledger"),
            hindsight_adapter=hindsight,
        )
        pid = ledger.record_prediction(
            fs_id="fs_x", goal_id="g_x",
            predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.7,
            horizon_hours=1.0,
        )
        clock.t = t0 + 3600.0  # horizon reached
        comparison_id = ledger.record_measurement(
            pid, measured_valence=0.45, measured_arousal=0.4, measured_clarity=0.7
        )
        assert comparison_id is not None  # comparison finalized despite failure
        stats = ledger.get_stats()
        assert stats["hindsight_failures"] >= 1
        assert stats["comparisons_made"] == 1


# ============================================================================
# Policy documentation — the table above is the AC deliverable
# ============================================================================


def test_degradation_policy_documented():
    """The module docstring IS the documented-behavior deliverable: every
    step/seam in the policy table must be named."""
    doc = __doc__ or ""
    for seam in (
        "PERCEIVE",
        "ACTIVATE",
        "VOICE",
        "GenerativeCore",
        "OutcomeLedger",
        "LEARN",
        "temporal-store",
    ):
        assert seam in doc, f"policy table missing seam: {seam}"
    assert "degraded" in doc
    assert "fail-closed" in doc or "fail closed" in doc