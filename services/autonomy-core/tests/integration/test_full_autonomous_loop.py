"""Epic 7.12.2 — Integration tests: full autonomous loop.

End-to-end through production wiring (``tick.create_core`` → ``run_tick``):
stress → 11-step TickPipeline → GenerativeCore FS cycle → OutcomeLedger
deferred validation. AC: ≥5 integration tests (6 here).

Environment isolation:
- ``HOME`` is redirected to ``tmp_path`` so the OutcomeLedger singleton's
  persistence and any ``Path.home()`` resolution land in the test sandbox.
- State vector → ``tmp_path``; teleological storage is isolated by the
  repo conftest autouse fixture.
- Real MCP clients are constructed (production wiring), but their endpoints
  are absent in the test context — steps are fail-soft by construction
  (Epic 7.2); explicit degradation paths are asserted in
  ``tests/test_failsoft.py`` and in ``test_perceive_degrades_...`` below.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.core import TickResult
from autonomy_core.outcome_ledger import reset_outcome_ledger
from autonomy_core.phase4_tick import Phase4TickResult
from autonomy_core.tick import create_core, run_tick
from autonomy_core.tick_pipeline import TICK_STEP_ORDER

#: Contract keys of GenerativeCore.get_metrics() (Epic 7.4.2).
GENERATIVE_METRIC_KEYS = {
    "cycles_completed",
    "predictions_made",
    "affordances_generated",
    "preventive_plans_created",
    "hindsight_consolidations",
    "avg_prediction_confidence",
    "avg_affordance_net_value",
    "fs_survival_score",
    "last_cycle_duration_s",
    "no_positive_affordance_cycles",
    "degraded_phases",
    "current_rhythm_coherence",
    "current_phase",
    "current_fs_state",
}


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """HOME → tmp sandbox + ledger singleton reset (isolation both ways)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    reset_outcome_ledger()
    yield home
    reset_outcome_ledger()


def _fast_fail_clients(core, monkeypatch) -> None:
    """Make every external RPC seam fail fast and deterministically.

    Real clients are constructed by create_core; in the test context their
    endpoints are absent, so RPCs fail anyway — this just removes retry/
    timeout latency and pins the failure mode.
    """
    seams = (
        ("apperception_client", ("apperceive",)),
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


async def _make_core(tmp_path):
    config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
    return await create_core(config)


# ============================================================================
# 1. Single full loop: stress → 11 steps → generative FS → ledger
# ============================================================================


@pytest.mark.asyncio
async def test_full_loop_single_tick_end_to_end(isolated_home, tmp_path):
    core = await _make_core(tmp_path)

    # 7.11 wiring must be present on the production core
    assert core.tick_pipeline is not None
    assert core.generative_core is not None
    assert core.outcome_ledger is not None

    result = await run_tick(core)

    assert isinstance(result, TickResult)
    assert result.tick_count == 1
    assert result.stress_signal is not None
    assert result.error is None
    assert result.state_persisted is True

    # stress → 11-step pipeline
    outcome = result.pipeline_outcome
    assert outcome is not None
    assert outcome.steps_executed == TICK_STEP_ORDER
    assert outcome.stress is not None

    # → generative FS cycle
    assert result.generative_metrics is not None
    assert GENERATIVE_METRIC_KEYS <= set(result.generative_metrics)

    # → outcome ledger processed
    assert result.outcome_ledger_processed >= 0


# ============================================================================
# 2. Sustained loop: five consecutive ticks, no degradation
# ============================================================================


@pytest.mark.asyncio
async def test_full_loop_sustained_five_ticks(isolated_home, tmp_path, monkeypatch):
    core = await _make_core(tmp_path)
    _fast_fail_clients(core, monkeypatch)

    for i in range(1, 6):
        result = await run_tick(core)
        assert isinstance(result, TickResult)
        assert result.tick_count == i
        assert result.error is None, f"tick {i}: {result.error}"
        assert result.pipeline_outcome is not None
        assert result.generative_metrics is not None
        assert result.state_persisted is True

    assert core.tick_pipeline.tick_count == 5


# ============================================================================
# 3. Generative metrics contract through the full loop
# ============================================================================


@pytest.mark.asyncio
async def test_generative_metrics_contract(isolated_home, tmp_path, monkeypatch):
    core = await _make_core(tmp_path)
    _fast_fail_clients(core, monkeypatch)

    result = await run_tick(core)
    metrics = result.generative_metrics
    assert metrics is not None
    assert GENERATIVE_METRIC_KEYS <= set(metrics)
    assert metrics["cycles_completed"] >= 0
    assert isinstance(metrics["degraded_phases"], dict)
    assert isinstance(metrics["current_fs_state"], str)
    assert 0.0 <= metrics["current_rhythm_coherence"] <= 1.0


# ============================================================================
# 4. Mid-tick degradation: apperception down → degraded, tick continues
# ============================================================================


@pytest.mark.asyncio
async def test_perceive_degrades_when_apperception_down(
    isolated_home, tmp_path, monkeypatch
):
    core = await _make_core(tmp_path)
    monkeypatch.setattr(
        core.apperception_client,
        "apperceive",
        AsyncMock(side_effect=ConnectionError("RPC down")),
    )

    result = await run_tick(core)

    # tick continues — degraded, not aborted
    assert result.error is None
    perceive_result = result.pipeline_outcome.results["perceive"]
    assert perceive_result.apperception_mode == "degraded"
    # no thought vector when degraded
    assert perceive_result.pending_thought is None


# ============================================================================
# 5. Backward-compatible dispatch: no pipeline → legacy Phase 4 loop
# ============================================================================


@pytest.mark.asyncio
async def test_run_tick_falls_back_without_pipeline(isolated_home, tmp_path):
    core = await _make_core(tmp_path)
    core.tick_pipeline = None  # simulate legacy wiring
    result = await run_tick(core)
    assert isinstance(result, Phase4TickResult)


# ============================================================================
# 6. Outcome ledger wired, sandboxed, and functional through the core
# ============================================================================


@pytest.mark.asyncio
async def test_outcome_ledger_wired_and_sandboxed(isolated_home, tmp_path):
    core = await _make_core(tmp_path)
    ledger = core.outcome_ledger
    assert ledger is not None
    # Singleton persistence must live under the sandboxed HOME
    assert str(ledger._persistence_dir).startswith(str(isolated_home))

    # Functional roundtrip through the core's ledger
    pid = ledger.record_prediction(
        fs_id="fs_integration",
        goal_id="goal_integration",
        predicted_valence=0.5,
        predicted_arousal=0.4,
        predicted_clarity=0.7,
        horizon_hours=1.0,
    )
    assert pid
    assert any(p.prediction_id == pid for p in ledger.get_pending_predictions())

    result = await run_tick(core)
    assert result.outcome_ledger_processed >= 0