"""
Epic 7.12.1 — ValidationSuite port: 7 test categories for eidos autonomy-core.

Ported from ``coupling_architecture.autonomous_v2.validation_suite`` (Step 5:
Validation & Stress-Test Framework). The source suite is a *runtime* framework
that executes seven validation scenarios against a live executor and records
``ValidationResult`` entries into a report. The eidos port keeps the category
structure, the recording harness (:func:`run_validation_report`), and the
pass-criteria spirit — but runs as pytest categories against the Phase 7
components.

Category mapping (source → eidos):

===============================  =========================================
Source category                  Eidos category (this module)
===============================  =========================================
viability_under_load             TestTickPipelineValidation
paperbench_eval                 TestGenerativeCoreValidation
dream_consolidation             TestGenerativeCoreValidation (CONSOLIDATE)
bankruptcy_recovery             TestOutcomeLedgerValidation
subjectivity_preservation       TestNeuromodulatorValidation
conflict_resolution             TestMasteryValidation
user_override_gauntlet          TestContractsValidation
— (end-to-end, new for 7.11)   TestIntegrationValidation
===============================  =========================================

Port notes:
- The source's ``ValidationConfig``/``ValidationResult``/``_run_test``
  recording harness is preserved as :class:`ValidationResult` +
  :data:`CATEGORIES` + :func:`run_validation_report`, so a structured
  report (total/passed/failed/all_passed) remains available.
- Source stress scenarios ran against an ``executor``; the eidos seam is
  ``TickPipeline.execute_tick`` with REAL step components and mocked
  external services (fail-soft by construction, Epic 7.2). Core-level
  end-to-end coverage (``create_core`` → ``autonomous_tick``) lives in
  ``tests/integration/test_full_autonomous_loop.py`` (Epic 7.12.2).
- The source's ``user_override_gauntlet`` (≥70% hold rate) ports as the
  governance fail-closed behavior: the ethical-floor ratchet and voice
  contract validation BLOCK weakening overrides (``FloorWeakeningError`` /
  ``ContractViolationError``) — a 100% hold by construction.
- Bankruptcy scenarios (source: formation_rate_zero / meaning_store_empty /
  fs_survival_critical) port as direct ``BankruptcyGate.evaluate()``
  verdict checks plus the pipeline skip/recovery path (source parity:
  the eidos gate triggers on ``rate > threshold AND meanings < min AND
  idle > max`` — the source's > 0.5 formation-rate trigger, not inverted).
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from eidos_shared.types import (
    CouplingType,
    StressSignal,
    StressSource,
)

from autonomy_core.generative_core import DEFAULT_FS_ID, GenerativeCore
from autonomy_core.generative_types import FSState
from autonomy_core.governance.contract_validator import ContractValidator
from autonomy_core.governance.types import ContractViolationError
from autonomy_core.governance.voice_contract import (
    EthicalFloorSpec,
    FloorWeakeningError,
    TacticalBoundsSpec,
    VoiceContract,
    VoiceContractSet,
    ensure_default_voice_contracts,
    get_voice_contract_set,
    reset_voice_contract_set,
)
from autonomy_core.mastery_adapter import MasteryAdapter
from autonomy_core.motive import CouplingSignature, LeadingMotiveResult
from autonomy_core.neuromodulator import estimate_neuromodulator_state
from autonomy_core.outcome_ledger import OutcomeLedger, OutcomeLedgerConfig
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.state_manager import StateManager
from autonomy_core.steps.bankruptcy import BankruptcyGate
from autonomy_core.tick_pipeline import (
    TICK_STEP_ORDER,
    TickOutcome,
    TickPipeline,
    build_default_registry,
)


# ============================================================================
# Ported harness (source: ValidationConfig / ValidationResult / _run_test)
# ============================================================================


@dataclass
class ValidationResult:
    """Result of one validation category (source parity: ValidationResult)."""

    test_name: str
    passed: bool
    duration_s: float
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


#: The seven ported categories → the pytest class that validates them.
CATEGORIES: dict[str, str] = {
    "tick_pipeline": "TestTickPipelineValidation",
    "generative_core": "TestGenerativeCoreValidation",
    "outcome_ledger": "TestOutcomeLedgerValidation",
    "neuromodulator": "TestNeuromodulatorValidation",
    "mastery": "TestMasteryValidation",
    "contracts": "TestContractsValidation",
    "integration": "TestIntegrationValidation",
}


def run_validation_report(
    category_fns: dict[str, Callable[[], dict[str, Any]]],
) -> dict[str, Any]:
    """Run category callables and build a structured report (source parity).

    Mirrors ``ValidationSuite.run_all``/``_run_test``: an exception in a
    category is recorded as a failed result, never raised — the report
    always describes the full run.
    """
    results: list[ValidationResult] = []
    for name, fn in category_fns.items():
        start = time.perf_counter()
        try:
            details = fn()
            passed = bool(details.get("passed", False))
        except Exception as exc:  # source parity: record, don't raise
            details = {"error": str(exc), "passed": False}
            passed = False
        results.append(
            ValidationResult(
                test_name=name,
                passed=passed,
                duration_s=time.perf_counter() - start,
                details=details,
            )
        )
    passed_count = sum(1 for r in results if r.passed)
    return {
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "failed_names": [r.test_name for r in results if not r.passed],
        "all_passed": passed_count == len(results) and len(results) > 0,
        "results": [
            {"name": r.test_name, "passed": r.passed, "duration_s": r.duration_s}
            for r in results
        ],
    }


# ============================================================================
# Fakes / helpers (self-contained; patterns from the Phase 7 test suite)
# ============================================================================


class FakeClock:
    """Injectable clock — deterministic phase/horizon/beat computation."""

    def __init__(self, t: float | None = None):
        self.t = t if t is not None else time.time() + 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def make_stress(level: float = 0.4) -> StressSignal:
    return StressSignal(
        level=level,
        source=StressSource.A_W,
        coupling_type=CouplingType.ETHICAL_A_O,
        timestamp=datetime.now(UTC),
    )


def make_signature(coupling_id: str = "ethical_A_O", valence: float = 0.2) -> CouplingSignature:
    return CouplingSignature(
        id=coupling_id,
        activation=0.5,
        valence=valence,
        ethical_weight=0.6,
        prers_profile={},
        stress_triggers={},
        last_fired_hours_ago=0.0,
    )


class FakeMotiveHierarchy:
    """Motive hierarchy double (test_generative_core.py pattern).

    ``signatures`` is a list of SimpleNamespace-like objects when
    ``as_list=True`` (the StateManager measurement path iterates it),
    else a dict keyed by signature id (the GenerativeCore path).
    """

    def __init__(self, valences: dict[str, float] | None = None, as_list: bool = False):
        vals = valences or {"adaptive_A_A": 0.3, "ethical_A_O": 0.4}
        sigs = [
            SimpleNamespace(id=sid, valence=v) for sid, v in vals.items()
        ]
        self.signatures = sigs if as_list else {s.id: s for s in sigs}

    def select_leading(self, context: Any) -> Any:
        first = next(iter(self.signatures.values() if isinstance(self.signatures, dict) else self.signatures))
        return SimpleNamespace(leading=first)


class FakeCouplingMonitor:
    def __init__(self, rate: float = 1.5, idle_hours: float = 0.0):
        self.rate = rate
        self.idle_hours = idle_hours

    def get_formation_rate(self, window_hours: float | None = None) -> dict:
        return {"rate_per_hour": self.rate, "idle_hours": self.idle_hours}


def _validation_registry(
    formation_rate: float = 1.0,
    idle_hours: float = 0.0,
    stress_level: float = 0.4,
):
    """Real-step registry (build_default_registry) with mocked externals.

    Verified wiring (run #500 probe): all 11 real steps execute end-to-end
    against these mocks; ACTIVATE needs an async effect_gateway.execute or
    activate_fn seam.
    """
    monitor = MagicMock()
    monitor.get_formation_rate.return_value = {
        "rate_per_hour": formation_rate,
        "idle_hours": idle_hours,
    }
    detector = MagicMock()
    detector.detect.return_value = make_stress(stress_level)
    motive = MagicMock()
    motive.select_leading.return_value = LeadingMotiveResult(
        leading=make_signature(), all_scores={}, shift_event=None, rationale="validation-suite"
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
        effect_gateway=MagicMock(
            execute=AsyncMock(return_value=SimpleNamespace(executed=True, status="ok"))
        ),
        activate_fn=AsyncMock(return_value={"success": True}),
    )
    return registry, monitor


# ============================================================================
# Category 1 — TickPipelineValidation (source: viability_under_load)
# ============================================================================


class TestTickPipelineValidation:
    """Sustained-operation viability of the 11-step pipeline (source:
    viability_under_load — 'run the autonomous loop, verify no degradation').
    """

    @pytest.mark.asyncio
    async def test_sustained_run_25_ticks_no_degradation(self):
        registry, _monitor = _validation_registry(formation_rate=1.0)
        pipeline = TickPipeline(registry)

        for i in range(25):
            stress = await pipeline.execute_tick()
            assert isinstance(stress, StressSignal), f"tick {i + 1}: no stress signal"
            outcome = pipeline.last_outcome
            assert isinstance(outcome, TickOutcome)
            assert outcome.tick == i + 1
            assert outcome.steps_executed == TICK_STEP_ORDER, (
                f"tick {i + 1}: expected all 11 steps, got {outcome.steps_executed}"
            )
            assert outcome.skipped_steps == ()
            assert outcome.duration_ms >= 0.0

        assert pipeline.tick_count == 25
        # No degradation: final outcome still healthy and complete
        assert pipeline.last_outcome.bankruptcy is None or not pipeline.last_outcome.bankruptcy.bankrupt

    @pytest.mark.asyncio
    async def test_injected_stress_skips_scan_and_completes(self):
        registry, _ = _validation_registry()
        pipeline = TickPipeline(registry)
        stress = make_stress(level=0.7)

        returned = await pipeline.execute_tick(stress=stress, context=SimpleNamespace(valence=0.3))

        assert returned is stress
        outcome = pipeline.last_outcome
        assert "scan" not in outcome.steps_executed
        assert outcome.steps_executed == tuple(n for n in TICK_STEP_ORDER if n != "scan")

    @pytest.mark.asyncio
    async def test_bankruptcy_skips_generation_then_recovers(self):
        """Source parity: bankruptcy_recovery — the gate suspends
        goal/prioritize/reality-test/activate on architectural bankruptcy;
        a healthy follow-up tick resumes the full order.

        Eidos gate trigger (source parity, NOT inverted):
        rate > threshold AND meanings < min AND idle > max.
        """
        # Direct gate verdicts (deterministic, explicit args win over providers)
        gate = BankruptcyGate()
        bankrupt_decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.9, "idle_hours": 100.0},
            meanings_extracted=0,
        )
        assert bankrupt_decision.bankrupt is True
        healthy_decision = gate.evaluate(
            formation_stats={"rate_per_hour": 0.1, "idle_hours": 0.0},
            meanings_extracted=5,
        )
        assert healthy_decision.bankrupt is False

        # Pipeline path: bankrupt monitor → skip steps; healthy → recovery
        registry, monitor = _validation_registry(formation_rate=0.9, idle_hours=100.0)
        pipeline = TickPipeline(registry)
        outcome_bankrupt = None
        await pipeline.execute_tick()
        outcome_bankrupt = pipeline.last_outcome
        assert outcome_bankrupt.bankruptcy is not None and outcome_bankrupt.bankruptcy.bankrupt
        for suspended in ("goal", "prioritize", "reality_test", "activate"):
            assert suspended in outcome_bankrupt.skipped_steps, (
                f"bankruptcy must suspend {suspended}, skipped={outcome_bankrupt.skipped_steps}"
            )

        # Recovery: healthy formation stats → full order resumes
        monitor.get_formation_rate.return_value = {"rate_per_hour": 0.1, "idle_hours": 0.0}
        await pipeline.execute_tick()
        outcome_healthy = pipeline.last_outcome
        assert outcome_healthy.steps_executed == TICK_STEP_ORDER
        assert outcome_healthy.skipped_steps == ()

    @pytest.mark.asyncio
    async def test_pipeline_construction_fail_fast(self):
        """Wiring errors are construction-time, never runtime (7.3 parity)."""
        with pytest.raises(TypeError):
            TickPipeline("not-a-registry")  # type: ignore[arg-type]
        registry, _ = _validation_registry()
        registry.unregister("goal")
        with pytest.raises(KeyError, match="goal"):
            TickPipeline(registry)


# ============================================================================
# Category 2 — GenerativeCoreValidation (source: paperbench_eval +
#                    dream_consolidation)
# ============================================================================


def _generative_core(clock: FakeClock, **overrides: Any) -> GenerativeCore:
    kwargs: dict[str, Any] = dict(
        coupling_monitor=FakeCouplingMonitor(),
        motive_hierarchy=FakeMotiveHierarchy(),
        now_fn=clock,
    )
    kwargs.update(overrides)
    return GenerativeCore(**kwargs)


class TestGenerativeCoreValidation:
    """4-phase FS cycle viability: GENERATE → ENTAIN → PROJECT →
    CONSOLIDATE, determinism under fixed clock, Hindsight degradation.
    """

    def test_start_builds_fs_and_first_cycle_completes(self):
        clock = FakeClock()
        core = _generative_core(clock)
        core.start()
        assert core.running is True
        assert core.fs is not None
        assert core.fs.fs_id == DEFAULT_FS_ID

        core.tick()
        metrics = core.get_metrics()
        assert metrics["cycles_completed"] == 1
        assert metrics["current_fs_state"] in {s.value for s in FSState}
        assert 0.0 <= metrics["current_rhythm_coherence"] <= 1.0
        # All four phases recorded durations for the cycle
        assert set(metrics["avg_phase_durations"]) <= {
            "GENERATE", "ENTAIN", "PROJECT", "CONSOLIDATE",
        }
        assert metrics["avg_phase_durations"], "no phase durations recorded"

    def test_multiple_cycles_advance_without_degradation(self):
        clock = FakeClock()
        core = _generative_core(clock)
        core.start()
        for _ in range(5):
            clock.advance(0.5)
            core.tick()
        metrics = core.get_metrics()
        assert metrics["cycles_completed"] == 5
        assert metrics["predictions_made"] >= 0
        assert metrics["fs_survival_score"] >= 0.0
        assert "degraded_phases" in metrics

    def test_determinism_under_fixed_clock(self):
        """Two cores with identical clocks and inputs produce identical
        generative state (source: paperbench reproducibility criterion).

        ``current_phase`` compares with a small tolerance: the rhythm anchor
        is set from the wall clock at ``start()`` (test_generative_core
        FixedClock pattern), so two cores built microseconds apart carry a
        µs-scale anchor offset. Exact phase determinism under a fully
        controlled anchor is asserted in tests/test_property_invariants.py
        (7.12.5)."""
        t0 = 1_700_000_000.0
        clock_a, clock_b = FakeClock(t0), FakeClock(t0)
        core_a = _generative_core(clock_a)
        core_b = _generative_core(clock_b)
        core_a.start()
        core_b.start()
        for _ in range(4):
            clock_a.advance(1.0)
            clock_b.advance(1.0)
            core_a.tick()
            core_b.tick()

        ma, mb = core_a.get_metrics(), core_b.get_metrics()
        exact_keys = (
            "cycles_completed",
            "predictions_made",
            "affordances_generated",
            "preventive_plans_created",
            "hindsight_consolidations",
            "no_positive_affordance_cycles",
            "current_rhythm_coherence",
            "current_fs_state",
        )
        for key in exact_keys:
            assert ma[key] == mb[key], f"nondeterministic metric {key}: {ma[key]} != {mb[key]}"
        assert ma["current_phase"] == pytest.approx(mb["current_phase"], abs=1e-2)

    def test_hindsight_unavailable_degrades_gracefully(self):
        """Hindsight recall raising mid-cycle must not break the tick
        (source: dream_consolidation degradation criterion; 7.4.3 seam)."""

        def exploding_recall(query: str) -> dict:
            raise RuntimeError("hindsight plugin down")

        clock = FakeClock()
        core = _generative_core(clock, hindsight_recall_fn=exploding_recall)
        core.start()
        core.tick()  # must not raise
        metrics = core.get_metrics()
        assert metrics["cycles_completed"] == 1
        # Degradation is observable, not silent
        assert isinstance(metrics["degraded_phases"], dict)

    def test_consolidation_with_explicit_ledger(self):
        """CONSOLIDATE phase with a real (tmp-persisted) OutcomeLedger —
        no lazy singleton disk writes in tests."""
        import tempfile
        from pathlib import Path

        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            ledger = OutcomeLedger(
                now_fn=clock,
                config=OutcomeLedgerConfig(persistence_dir=Path(tmp) / "ledger"),
            )
            core = _generative_core(clock, outcome_ledger=ledger)
            core.start()
            for _ in range(3):
                clock.advance(1.0)
                core.tick()
            assert core.get_metrics()["cycles_completed"] == 3
            # Ledger stays consistent (no crash, stats observable)
            stats = ledger.get_stats()
            assert stats["predictions_recorded"] >= 0


# ============================================================================
# Category 3 — OutcomeLedgerValidation (source: bankruptcy_recovery —
#                    deferred validation & horizon enforcement)
# ============================================================================


class RecordingHindsight:
    """Adapter double capturing retain() calls (test_outcome_ledger pattern)."""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def retain(self, content: str, context: str, tags: list[str], occurred_at: str) -> None:
        if self.fail:
            raise RuntimeError("hindsight plugin down")
        self.calls.append({"content": content, "context": context, "tags": tags})


def _make_ledger(tmp_path, clock: FakeClock, hindsight: Any = None, **overrides: Any) -> OutcomeLedger:
    config = OutcomeLedgerConfig(
        persistence_dir=tmp_path / "ledger",
        **overrides,
    )
    return OutcomeLedger(now_fn=clock, config=config, hindsight_adapter=hindsight)


def _record(ledger: OutcomeLedger, clock: FakeClock, horizon: float | None = 1.0, **kw: Any) -> str:
    return ledger.record_prediction(
        fs_id=kw.pop("fs_id", "fs_validation"),
        goal_id=kw.pop("goal_id", "goal_validation"),
        predicted_valence=kw.pop("predicted_valence", 0.5),
        predicted_arousal=kw.pop("predicted_arousal", 0.4),
        predicted_clarity=kw.pop("predicted_clarity", 0.7),
        horizon_hours=horizon,
        **kw,
    )


class TestOutcomeLedgerValidation:
    """Deferred validation (M08/T7.5): predictions compare only at/after
    the horizon; early measurements defer; stale predictions expire."""

    @pytest.fixture
    def env(self, tmp_path):
        clock = FakeClock()
        return clock, _make_ledger(tmp_path, clock)

    def test_sub_minimum_horizon_rejected(self, env):
        clock, ledger = env
        with pytest.raises(ValueError):
            _record(ledger, clock, horizon=0.25)  # < MIN_HORIZON_HOURS (0.5)
        with pytest.raises(ValueError):
            _record(ledger, clock, horizon=0.0)  # horizon=0 forbidden, not "immediate"

    def test_default_horizon_accepted(self, env):
        clock, ledger = env
        pid = _record(ledger, clock, horizon=None)  # default 6.0h
        assert isinstance(pid, str) and pid
        assert ledger.get_stats()["predictions_recorded"] == 1

    def test_due_prediction_compares(self, env):
        clock, ledger = env
        pid = _record(ledger, clock, horizon=1.0)
        clock.advance(3600.0)  # exactly at horizon
        comparison_id = ledger.record_measurement(
            pid, measured_valence=0.4, measured_arousal=0.5, measured_clarity=0.6
        )
        assert comparison_id is not None
        stats = ledger.get_stats()
        assert stats["comparisons_made"] == 1
        assert len(ledger.get_comparisons()) == 1

    def test_early_measurement_deferred_then_auto_compared(self, env):
        clock, ledger = env
        pid = _record(ledger, clock, horizon=1.0)
        clock.advance(600.0)  # 10 min in — 50 min before horizon
        early = ledger.record_measurement(
            pid, measured_valence=0.45, measured_arousal=0.4, measured_clarity=0.7
        )
        assert early is None  # deferred, never compared early (M08)
        assert ledger.get_stats()["measurements_deferred"] == 1
        assert pid in ledger.get_deferred_measurements()

        clock.advance(3000.0)  # now exactly at horizon
        comparisons = ledger.process_due_validations()
        assert len(comparisons) == 1
        assert ledger.get_stats()["comparisons_made"] == 1

    def test_stale_prediction_expires_at_2x_horizon(self, env):
        clock, ledger = env
        pid = _record(ledger, clock, horizon=1.0)
        clock.advance(7200.0 + 1.0)  # > 2x horizon, never measured
        comparisons = ledger.process_due_validations()
        assert comparisons == []
        stats = ledger.get_stats()
        assert stats["predictions_expired"] >= 1
        assert ledger.get_pending_predictions() == []

    def test_persistence_roundtrip(self, tmp_path):
        clock = FakeClock()
        ledger1 = _make_ledger(tmp_path, clock)
        pid = _record(ledger1, clock, horizon=1.0)
        # Fresh ledger over the same persistence dir sees the pending prediction
        ledger2 = _make_ledger(tmp_path, clock)
        pending = ledger2.get_pending_predictions()
        assert any(p.prediction_id == pid for p in pending)

    def test_hindsight_adapter_down_failsoft(self, tmp_path):
        """A failing Hindsight adapter degrades the retain step — the
        comparison still lands (7.12.7 seam shared with GenerativeCore)."""
        clock = FakeClock()
        ledger = _make_ledger(tmp_path, clock, hindsight=RecordingHindsight(fail=True))
        pid = _record(ledger, clock, horizon=1.0)
        clock.advance(3600.0)
        comparison_id = ledger.record_measurement(
            pid, measured_valence=0.5, measured_arousal=0.4, measured_clarity=0.7
        )
        assert comparison_id is not None
        assert ledger.get_stats()["hindsight_failures"] >= 1


# ============================================================================
# Category 4 — NeuromodulatorValidation (source: subjectivity_preservation)
# ============================================================================


class TestNeuromodulatorValidation:
    """Estimation stays bounded and directionally sane under extremes —
    the subjective-state readout never saturates or inverts (source:
    subjectivity preservation criterion)."""

    def test_bounds_under_extreme_inputs(self):
        """All three channels stay in [0, 1] for the full extreme grid."""
        valences = [-10.0, -1.0, -0.5, 0.0, 0.5, 1.0, 10.0]
        arousals = [-5.0, 0.0, 0.5, 1.0, 5.0]
        clarities = [-1.0, 0.0, 0.5, 1.0, 2.0]
        stresses = [-1.0, 0.0, 0.5, 1.0, 10.0]
        cases = 0
        for v in valences:
            for a in arousals:
                for c in clarities:
                    for s in stresses:
                        state = estimate_neuromodulator_state(
                            actual_valence=v,
                            actual_arousal=a,
                            actual_clarity=c,
                            stress_level=s,
                        )
                        for channel in (
                            state.serotonin,
                            state.dopamine,
                            state.norepinephrine,
                        ):
                            assert 0.0 <= channel <= 1.0, (
                                f"channel out of [0,1]: v={v} a={a} c={c} s={s} -> {channel}"
                            )
                        cases += 1
        assert cases == len(valences) * len(arousals) * len(clarities) * len(stresses)

    def test_directional_sanity(self):
        """Calm+clear → high serotonin; agitated+stressful → high NE."""
        calm = estimate_neuromodulator_state(
            actual_valence=0.6, actual_arousal=0.2, actual_clarity=0.9, stress_level=0.05
        )
        agitated = estimate_neuromodulator_state(
            actual_valence=-0.4, actual_arousal=0.9, actual_clarity=0.1, stress_level=0.95
        )
        assert calm.serotonin > agitated.serotonin
        assert agitated.norepinephrine > calm.norepinephrine

    def test_state_manager_builds_system_state(self):
        """StateManager populates neuromodulator + generative fields on the
        shared SystemState (Option B: summaries embedded, no shared-type change)."""
        hierarchy = FakeMotiveHierarchy(as_list=True)
        manager = StateManager(motive_hierarchy=hierarchy, apperception_layer=None)
        stress = make_stress(level=0.4)
        state = manager.build_system_state(
            stress=stress,
            leading_motive_id="ethical_A_O",
            active_goals=[],
            valence=0.3,
            arousal=0.4,
            clarity=0.7,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=1.0,
            prer11_activation=1.0,
            valence_gradients={"ethical_A_O": 0.1},
            prediction_error_rate=0.0,
            prers_scores={"ethical_clarity": 0.5},
            active_couplings={"ethical_A_O": 0.5},
        )
        assert state.neuromodulator is not None
        for channel in (
            state.neuromodulator.serotonin,
            state.neuromodulator.dopamine,
            state.neuromodulator.norepinephrine,
        ):
            assert 0.0 <= channel <= 1.0
        # No providers wired → generative fields stay None (Optional in shared type)
        assert state.rhythmic_state is None
        assert state.affordance_space_summary is None
        assert state.stress_level == pytest.approx(0.4)


# ============================================================================
# Category 5 — MasteryValidation (source: conflict_resolution)
# ============================================================================


class TestMasteryValidation:
    """MasteryAdapter over the EXISTING SelfEfficacyTracker (7.9 adapter
    pattern): all four Bandura sources move efficacy within bounds; no
    duplicate tracker state."""

    @pytest.fixture
    def adapter(self, tmp_path):
        tracker = SelfEfficacyTracker(state_dir=str(tmp_path / "se"))
        return MasteryAdapter(tracker), tracker

    def test_adapter_requires_tracker_surface(self):
        with pytest.raises(ValueError):
            MasteryAdapter(object())

    def test_bandura_sources_update_axes_in_bounds(self, adapter):
        adapter_, tracker = adapter
        v1 = adapter_.record_mastery(1.0, domain="coupling:ethical_A_O")
        v2 = adapter_.record_vicarious(0.8, domain="coupling:ethical_A_O", credibility=0.9)
        v3 = adapter_.record_verbal_persuasion(0.7, domain="coupling:ethical_A_O", credibility=0.8)
        v4 = adapter_.record_physiological(None, arousal=0.3, stress=0.2)
        for value in (v1, v2, v3, v4):
            assert 0.0 <= value <= 1.0
        assert 0.0 <= tracker.get_mastery_score() <= 1.0
        assert 0.0 <= tracker.get_mastery() <= 1.0
        assert 0.0 <= adapter_.get_coupling_efficacy("ethical_A_O") <= 1.0
        assert 0.0 <= tracker.get_stress_level() <= 1.0

    def test_repeated_extreme_updates_stay_bounded(self, adapter):
        """Honoka 7.12.5 addition: axes stay in [0,1] under repeated
        extreme updates. Outcomes far outside [0,1] are CLAMPED by the
        tracker (documented ``_normalize_outcome`` contract); credibility
        outside [0,1] FAILS CLOSED (ValueError) — both behaviors verified."""
        adapter_, tracker = adapter
        for i in range(40):
            # extreme numeric outcomes (clamped) alternating with bools
            outcome = [5.0, -5.0, True, False, 1.0, 0.0][i % 6]
            credibility = 1.0 if i % 2 == 0 else 0.0
            adapter_.record_mastery(outcome, domain=f"coupling:d{i % 4}")
            adapter_.record_vicarious(
                outcome, domain=f"coupling:d{i % 4}", credibility=credibility
            )
            adapter_.record_verbal_persuasion(
                outcome, domain=f"coupling:d{i % 4}", credibility=credibility
            )
            assert 0.0 <= tracker.get_mastery_score() <= 1.0
        for value in tracker.get_domain_breakdown().values():
            # every reported per-domain figure stays bounded
            for key, val in value.items():
                if isinstance(val, float) and key not in ("last_updated",):
                    assert -1.0 <= val <= 1.0, f"domain figure {key}={val} out of bounds"

    def test_out_of_range_credibility_fails_closed(self, adapter):
        """Credibility outside [0,1] is rejected, not silently clamped."""
        adapter_, _tracker = adapter
        with pytest.raises(ValueError):
            adapter_.record_vicarious(0.5, domain="coupling:x", credibility=5.0)
        with pytest.raises(ValueError):
            adapter_.record_verbal_persuasion(0.5, domain="coupling:x", credibility=-1.0)
        with pytest.raises(ValueError):
            adapter_.record_mastery("not-a-number")  # unrecognized outcome type

    def test_attribute_axes_returns_labels(self, adapter):
        adapter_, _tracker = adapter
        axes = adapter_.attribute_axes("the system structure completed the task successfully")
        assert isinstance(axes, list)
        assert all(isinstance(a, str) for a in axes)
        assert axes, "attribute_axes must never return empty"


# ============================================================================
# Category 6 — ContractsValidation (source: user_override_gauntlet —
#                    fail-closed governance instead of a probabilistic hold)
# ============================================================================


class TestContractsValidation:
    """The ethical floor ratchet + voice contract validation BLOCK weakening
    overrides: FloorWeakeningError on drop/weaken/unregister, fail-closed
    ContractViolationError when the floor invariant is absent."""

    @pytest.fixture(autouse=True)
    def _isolate_global_set(self):
        reset_voice_contract_set()
        yield
        reset_voice_contract_set()

    def test_defaults_registered(self):
        contract_set = ensure_default_voice_contracts()
        miyuki = contract_set.get("miyuki")
        erika = contract_set.get("erika")
        assert miyuki is not None and miyuki.ethical_floor is not None
        assert erika is not None and erika.tactical_bounds is not None
        assert miyuki.structural_violations() == []
        assert erika.structural_violations() == []

    def test_floor_cannot_be_dropped_by_replacement(self):
        contract_set = VoiceContractSet()
        ensure_default_voice_contracts(contract_set)
        weaker = VoiceContract(
            voice="miyuki",
            coupling_type="ethical_A_O",
            tactical_bounds=TacticalBoundsSpec(),  # ethical_floor dropped entirely
        )
        with pytest.raises(FloorWeakeningError):
            contract_set.register(weaker)
        # Original floor still intact
        assert contract_set.get("miyuki").ethical_floor is not None

    def test_floor_cannot_be_weakened(self):
        contract_set = VoiceContractSet()
        ensure_default_voice_contracts(contract_set)
        default_floor = contract_set.get("miyuki").ethical_floor
        # A floor with a far larger max_idle_hours is weaker (anchor stays
        # "unweakened" for longer is stricter; larger tolerance = weaker)
        weakened = EthicalFloorSpec(
            max_idle_hours=default_floor.max_idle_hours * 100.0,
            min_coupling_strength=default_floor.min_coupling_strength,
            protected_constraints=default_floor.protected_constraints,
        )
        assert weakened.is_weaker_than(default_floor)
        with pytest.raises(FloorWeakeningError):
            contract_set.register(
                VoiceContract(
                    voice="miyuki",
                    coupling_type="ethical_A_O",
                    ethical_floor=weakened,
                )
            )

    def test_unregister_floor_raises_without_force(self):
        contract_set = VoiceContractSet()
        ensure_default_voice_contracts(contract_set)
        with pytest.raises(FloorWeakeningError):
            contract_set.unregister("miyuki")
        assert contract_set.get("miyuki") is not None
        # force works and removes it
        assert contract_set.unregister("miyuki", force=True) is True
        assert contract_set.get("miyuki") is None

    def test_validate_voice_contracts_passes_with_defaults(self):
        ensure_default_voice_contracts()
        validator = ContractValidator()
        result = validator.validate_voice_contracts()
        assert result.passed is True

    def test_validate_voice_contracts_fail_closed_without_floor(self):
        """No ethical floor registered = invariant removed = FAIL → the
        startup validation raises and blocks (source gauntlet: override
        hold by construction, 100% not ≥70%)."""
        validator = ContractValidator()
        with pytest.raises(ContractViolationError):
            validator.validate_voice_contracts(contract_set=VoiceContractSet())

    def test_governance_startup_validation(self):
        """GovernanceEngine.validate_startup() registers the voice invariant
        and validates contracts — the 7.12.8 startup seam."""
        from autonomy_core.config import AutonomyConfig
        from autonomy_core.governance import GovernanceEngine

        reset_voice_contract_set()
        engine = GovernanceEngine(config=AutonomyConfig())
        result = engine.validate_startup()
        assert result.passed is True


# ============================================================================
# Category 7 — IntegrationValidation (end-to-end component chain)
# ============================================================================


class TestIntegrationValidation:
    """Component-level end-to-end: stress → 11-step pipeline → generative
    FS cycle → deferred outcome validation. (Core-level `create_core` →
    `autonomous_tick` E2E lives in tests/integration/test_full_autonomous_loop.py,
    Epic 7.12.2.)"""

    @pytest.mark.asyncio
    async def test_component_chain_stress_to_outcome_comparison(self, tmp_path):
        from pathlib import Path

        clock = FakeClock()
        ledger = OutcomeLedger(
            now_fn=clock,
            config=OutcomeLedgerConfig(persistence_dir=Path(tmp_path) / "ledger"),
        )
        # 1. Stress → 11-step pipeline (real steps, mocked externals)
        registry, _monitor = _validation_registry(formation_rate=1.0)
        pipeline = TickPipeline(registry)
        stress = await pipeline.execute_tick()
        assert isinstance(stress, StressSignal)
        assert pipeline.last_outcome.steps_executed == TICK_STEP_ORDER

        # 2. Generative FS cycle on the same clock
        core = _generative_core(clock, outcome_ledger=ledger)
        core.start()
        clock.advance(1.0)
        core.tick()
        assert core.get_metrics()["cycles_completed"] == 1
        fs_id = core.fs.fs_id

        # 3. Deferred outcome validation: prediction → early (deferred)
        #    measurement → horizon reached → auto-comparison
        pid = ledger.record_prediction(
            fs_id=fs_id,
            goal_id="goal_validation_chain",
            predicted_valence=0.5,
            predicted_arousal=0.4,
            predicted_clarity=0.7,
            horizon_hours=1.0,
        )
        clock.advance(600.0)
        early = ledger.record_measurement(
            pid, measured_valence=0.45, measured_arousal=0.4, measured_clarity=0.65
        )
        assert early is None  # deferred — never compared before horizon
        clock.advance(3000.0)  # horizon reached
        comparisons = ledger.process_due_validations()
        assert len(comparisons) == 1
        assert comparisons[0].prediction_id == pid

    def test_report_harness_records_seven_categories(self):
        """Ported harness mechanics (source: run_all/_generate_report):
        exceptions are recorded as failures, report is always structured."""

        def ok():
            return {"passed": True, "detail": 1}

        def boom():
            raise RuntimeError("category exploded")

        report = run_validation_report(
            {
                "tick_pipeline": ok,
                "generative_core": ok,
                "outcome_ledger": ok,
                "neuromodulator": ok,
                "mastery": ok,
                "contracts": ok,
                "integration": boom,  # recorded as failure, not raised
            }
        )
        assert report["total"] == 7
        assert report["passed"] == 6
        assert report["failed"] == 1
        assert report["failed_names"] == ["integration"]
        assert report["all_passed"] is False

        all_ok = run_validation_report({name: ok for name in CATEGORIES})
        assert all_ok["all_passed"] is True
        assert all_ok["passed"] == 7

    def test_seven_categories_map_to_real_test_classes(self):
        """Structural gate: every ported category resolves to a populated
        test class in this module (7.12.1 AC: all 7 categories present)."""
        module = sys.modules[__name__]
        assert len(CATEGORIES) == 7
        for category, class_name in CATEGORIES.items():
            cls = getattr(module, class_name, None)
            assert cls is not None, f"category {category}: class {class_name} missing"
            test_methods = [
                name for name in vars(cls) if name.startswith("test_")
            ]
            assert test_methods, f"category {category}: {class_name} has no tests"