"""
Unit tests for GenerativeCore — Epic 7.4 (4-phase FS cycle).

Covers: 4-phase cycle, FS lifecycle (FORMING/ACTIVE/DISSOLVING), bankruptcy
detection, rhythm coherence, GenerativeMetrics, OutcomeLedger integration
(M08/T7.5 deferred validation + horizon enforcement), valence floor
fail-closed behavior, Hindsight graceful degradation, sequential-mode
snapshot immutability, and clock injection.
"""

from __future__ import annotations

import logging
import time
from dataclasses import FrozenInstanceError, field
from dataclasses import dataclass as dc
from pathlib import Path
from types import SimpleNamespace

import pytest

from eidos_shared.types import SystemState
from autonomy_core.generative_core import (
    DEFAULT_FS_ID,
    FS_FACTORIES,
    GenerativeCore,
    GenerativeMetrics,
    TickSnapshot,
    attach_generative_core,
    build_fs,
)
from autonomy_core.generative_types import (
    AffordanceVector,
    FSState,
    GenerativeFS,
    MemoryLayer,
)


# ============================================================================
# FAKES
# ============================================================================


class FixedClock:
    """Injectable fake clock — deterministic phase/horizon/beat computation."""

    def __init__(self, start: float | None = None):
        # Offset from real time so wall-clock anchors (reset_for_fs) stay in
        # the recent past; phase math is still fully deterministic per test.
        self.t = start if start is not None else time.time() + 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def sig(sig_id: str, valence: float) -> SimpleNamespace:
    return SimpleNamespace(id=sig_id, valence=valence)


class FakeMotiveHierarchy:
    def __init__(self, valences: dict[str, float] | None = None, as_list: bool = False):
        vals = valences or {"adaptive_A_A": 0.3, "ethical_A_O": 0.4}
        sigs = [sig(sid, v) for sid, v in vals.items()]
        self.signatures = sigs if as_list else {s.id: s for s in sigs}

    def select_leading(self, context):
        first = next(iter(self.signatures.values() if isinstance(self.signatures, dict) else self.signatures))
        return SimpleNamespace(leading=first)


class FakeCouplingMonitor:
    def get_formation_rate(self, window_hours: float | None = None) -> dict:
        return {"rate_per_hour": 1.5}


@dc
class FakePredCtx:
    predicted_valence: float = 0.5
    predicted_arousal: float = 0.3
    predicted_clarity: float = 0.7
    prediction_horizon_hours: float = 6.0
    confidence: float = 0.7
    preventive_plans: list = field(default_factory=list)


class FakePredictStep:
    def __init__(self, ctx: FakePredCtx | None = None):
        self.calls: list[dict] = []
        self._ctx = ctx or FakePredCtx()

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return self._ctx


class FakePending:
    """Mimics the eidos 7.6 PredictedOutcome shape (is_due(now) method)."""

    def __init__(self, prediction_id: str, fs_id: str, validation_timestamp: float, horizon_hours: float):
        self.prediction_id = prediction_id
        self.fs_id = fs_id
        self.validation_timestamp = validation_timestamp
        self.horizon_hours = horizon_hours

    def is_due(self, now: float) -> bool:
        return now >= self.validation_timestamp


class FakeLedger:
    """OutcomeLedger seam fake — mirrors the eidos 7.6 API exactly."""

    def __init__(self, clock: FixedClock):
        self.clock = clock
        self.predictions: dict[str, FakePending] = {}
        self.recorded: list[dict] = []
        self.measure_calls: list[dict] = []
        self._pid_counter = 0

    def record_prediction(
        self,
        fs_id: str,
        goal_id: str,
        predicted_valence: float,
        predicted_arousal: float,
        predicted_clarity: float,
        horizon_hours: float | None = None,
        confidence: float = 0.5,
        leading_motive: str = "",
        **kw,
    ) -> str:
        # M08/T7.5 floor — the real ledger raises below 0.5h; the fake asserts.
        assert horizon_hours is not None and horizon_hours >= 0.5, (
            f"horizon {horizon_hours} below 0.5h floor"
        )
        # Monotonic ids — a validated prediction's id is never reused
        pid = f"pred-{self._pid_counter}"
        self._pid_counter += 1
        self.predictions[pid] = FakePending(
            pid, fs_id, self.clock() + horizon_hours * 3600, horizon_hours
        )
        self.recorded.append(
            {
                "fs_id": fs_id,
                "goal_id": goal_id,
                "predicted_valence": predicted_valence,
                "predicted_arousal": predicted_arousal,
                "predicted_clarity": predicted_clarity,
                "horizon_hours": horizon_hours,
                "confidence": confidence,
                "leading_motive": leading_motive,
            }
        )
        return pid

    def record_measurement(
        self,
        prediction_id: str,
        measured_valence: float,
        measured_arousal: float,
        measured_clarity: float,
        measurement_source: str = "external",
        **kw,
    ) -> str | None:
        self.measure_calls.append(
            {
                "prediction_id": prediction_id,
                "measured_valence": measured_valence,
                "measured_arousal": measured_arousal,
                "measured_clarity": measured_clarity,
                "source": measurement_source,
            }
        )
        p = self.predictions.get(prediction_id)
        if p is None:
            return None
        if not p.is_due(self.clock()):
            return None  # deferred before horizon (M08)
        del self.predictions[prediction_id]
        return prediction_id

    def get_pending_predictions(self, fs_id: str | None = None) -> list[FakePending]:
        out = list(self.predictions.values())
        if fs_id:
            out = [p for p in out if p.fs_id == fs_id]
        return out


class FakeStateManager:
    def __init__(self):
        self.rhythmic_provider = None
        self.affordance_provider = None

    def set_rhythmic_state_provider(self, provider):
        self.rhythmic_provider = provider

    def set_affordance_space_provider(self, provider):
        self.affordance_provider = provider


class FakeHost:
    def __init__(self, with_deps: bool = True):
        if with_deps:
            self.coupling_monitor = FakeCouplingMonitor()
            self.motive_hierarchy = FakeMotiveHierarchy()
            self.state_manager = FakeStateManager()
        self.apperception_layer = None


# ============================================================================
# HELPERS
# ============================================================================


def make_core(clock: FixedClock | None = None, ledger=None, predict_step=True, **kw) -> GenerativeCore:
    clock = clock or FixedClock()
    if ledger is None:
        ledger = FakeLedger(clock)
    core = GenerativeCore(
        coupling_monitor=FakeCouplingMonitor(),
        motive_hierarchy=FakeMotiveHierarchy(),
        hindsight_recall_fn=lambda q: {},
        hindsight_retain_fn=lambda **kwargs: None,
        predict_step=FakePredictStep() if predict_step else None,
        outcome_ledger=ledger,
        now_fn=clock,
        **kw,
    )
    return core


def anchor_beat(core: GenerativeCore, clock: FixedClock) -> None:
    """Anchor the FS rhythm so phase(clock) == 0.0 (a beat)."""
    core.fs.rhythmic_state.anchor_ts = clock()


# ============================================================================
# 7.4.1 — 4-phase cycle + PoC FS
# ============================================================================


class TestFourPhaseCycle:
    def test_poc_dominant_affordance_positive_valence(self):
        """PoC AC: fs_inner_circle_connection dominant affordance valence > 0."""
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()  # first tick runs GENERATE (builds affordance space)

        fs = core.fs
        assert fs is not None and fs.fs_id == DEFAULT_FS_ID
        dominant = fs.affordance_space.get_dominant_affordance(fs.fs_id)
        assert dominant is not None, "PoC FS must produce a dominant affordance"
        assert dominant.valence_potential > 0, (
            f"PoC AC violation: dominant valence {dominant.valence_potential} <= 0"
        )
        assert core.metrics.affordances_generated > 0

    def test_four_phases_execute_in_order(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()
        anchor_beat(core, clock)
        core.tick()

        phases_seen = set(core.metrics.phase_durations.keys())
        assert {"GENERATE", "ENTAIN", "PROJECT", "CONSOLIDATE"} <= phases_seen

    def test_fs_cycle_completes_on_beat(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()

        fs = core.fs
        assert fs.cycles_completed == 1
        assert len(fs.outcome_records) == 1
        assert fs.state == FSState.ACTIVE  # non-bankrupt → begin_cycle again
        assert core.metrics.cycles_completed == 1
        record = fs.outcome_records[0]
        assert record.measurement_source == "probe"
        assert record.fs_id == DEFAULT_FS_ID

    def test_consolidate_writes_three_memories_on_beat(self):
        """CONSOLIDATE stores the episode via hindsight retain (3 memories)."""
        retained: list[dict] = []
        clock = FixedClock()
        core = make_core(clock=clock)
        core.hindsight_retain = lambda **kwargs: retained.append(kwargs)
        core.start()
        anchor_beat(core, clock)
        core.tick()

        assert core.metrics.hindsight_consolidations == 1
        contexts = {r.get("context") for r in retained}
        assert contexts == {"operon_procedural", "funcor_semantic", "holon_episodic"}

    def test_max_cycles_stops_core(self):
        clock = FixedClock()
        core = make_core(clock=clock, max_cycles=2)
        core.start()
        for _ in range(4):
            anchor_beat(core, clock)
            core.tick()
        assert core.running is False
        assert core.metrics.cycles_completed == 2


# ============================================================================
# FS lifecycle + bankruptcy + rhythm
# ============================================================================


class TestFSLifecycle:
    def test_start_activates_fs(self):
        core = make_core()
        assert core.fs is None
        core.start()
        assert core.fs is not None
        assert core.fs.state == FSState.ACTIVE
        assert core.running is True
        core.stop()
        assert core.running is False

    def test_bankruptcy_detection_dissolves_fs(self, caplog):
        """Anokhin bankruptcy: survival < 0.3 after >3 cycles → DISSOLVING."""
        clock = FixedClock()
        # Negative valences → measured_valence <= -0.2 → cycle_success = 0
        core = make_core(clock=clock)
        core.motive_hierarchy = FakeMotiveHierarchy({"adaptive_A_A": -0.5, "ethical_A_O": -0.4})
        core.start()
        core.fs.survival_score = 0.25
        core.fs.cycles_completed = 5
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()
        assert core.fs.state == FSState.DISSOLVING
        assert "BANKRUPT" in caplog.text
        # DISSOLVING FS no longer produces on subsequent ticks
        cycles_before = core.metrics.cycles_completed
        anchor_beat(core, clock)
        core.tick()
        assert core.fs.state == FSState.DISSOLVING

    def test_rhythm_coherence_tracked_and_capped(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        # Pre-fill near the cap
        core.metrics.rhythm_coherence_history = [0.3] * 1000
        anchor_beat(core, clock)
        core.tick()
        assert len(core.metrics.rhythm_coherence_history) == 1000
        assert core.metrics.rhythm_coherence_history[-1] == pytest.approx(0.3)

    def test_entrainment_strength_within_bounds(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()
        e = core.fs.rhythmic_state.entrainment_strength
        assert 0.0 <= e <= 1.0

    def test_build_fs_registry(self):
        fs = build_fs("fs_combat_engagement")
        assert fs.fs_id == "fs_combat_engagement"
        assert fs.inter_beat_interval == 5.0  # fast rhythm
        learning = build_fs("fs_exploratory_learning")
        assert learning.base_horizon_hours == 24.0  # medium/long horizon
        assert set(FS_FACTORIES) == {
            "fs_inner_circle_connection",
            "fs_combat_engagement",
            "fs_exploratory_learning",
        }
        with pytest.raises(KeyError):
            build_fs("fs_does_not_exist")


# ============================================================================
# 7.4.2 — GenerativeMetrics
# ============================================================================


class TestMetrics:
    def test_get_metrics_exposes_required_fields(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()

        m = core.get_metrics()
        # AC fields: cycles, predictions, affordances, preventive plans,
        # consolidations, survival score
        for key in (
            "cycles_completed",
            "predictions_made",
            "affordances_generated",
            "preventive_plans_created",
            "hindsight_consolidations",
            "fs_survival_score",
            "avg_prediction_confidence",
            "avg_affordance_net_value",
            "last_cycle_duration_s",
            "current_fs_state",
            "no_positive_affordance_cycles",
            "degraded_phases",
            "avg_phase_durations",
        ):
            assert key in m, f"get_metrics() missing {key}"
        assert m["cycles_completed"] == 1
        assert m["predictions_made"] == 1
        assert m["current_fs_state"] == "active"

    def test_metrics_dataclass_defaults(self):
        m = GenerativeMetrics()
        assert m.cycles_completed == 0
        assert m.fs_survival_score == 1.0
        assert m.rhythm_coherence_history == []


# ============================================================================
# PROJECT phase — valence floor, PredictStep seam, horizon
# ============================================================================


class TestProjectPhase:
    def test_valence_floor_fail_closed_and_observable(self, caplog):
        """Honoka option (a): no positive affordance → PROJECT skipped,
        marked warning logged, counter incremented — never an unhandled assert."""
        clock = FixedClock()
        step = FakePredictStep()
        core = make_core(clock=clock)
        core.predict_step = step
        core.start()
        # Replace affordances with a viable-but-non-positive one
        core.fs.affordance_space.affordances[DEFAULT_FS_ID] = [
            AffordanceVector(
                action_type="avoidant_probe",
                coupling_target="ethical_A_O",
                valence_potential=-0.1,  # viable (>= -0.2) but NOT positive
                clarity_cost=0.1,
                effort_estimate=0.1,
                spatial_weight=0.9,
                source_memory=MemoryLayer.OPERON,
                fs_id=DEFAULT_FS_ID,
            )
        ]
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()

        assert step.calls == [], "PROJECT must not predict without positive affordance"
        assert core.metrics.no_positive_affordance_cycles == 1
        assert "VALENCE_FLOOR" in caplog.text
        # Cycle still completes (fail-closed, not fail-crash)
        assert core.metrics.cycles_completed == 1

    def test_missing_predict_step_degrades_project(self, caplog):
        clock = FixedClock()
        core = make_core(clock=clock, predict_step=False)
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()
        assert core.metrics.predictions_made == 0
        assert core.metrics.degraded_phases.get("PROJECT", 0) >= 1
        assert "PredictStep" in caplog.text
        assert core.metrics.cycles_completed == 1  # degraded, not aborted

    def test_predict_step_receives_fs_horizon_and_state(self):
        """T7.6: horizon passed via parameter (single horizon source)."""
        clock = FixedClock()
        step = FakePredictStep()
        core = make_core(clock=clock)
        core.predict_step = step
        core.start()
        anchor_beat(core, clock)  # phase = 0 → phase_mod = 1.15
        core.tick()

        assert len(step.calls) == 1
        call = step.calls[0]
        # T7.6: horizon = effective_horizon_hours at snapshot time (phase 0 →
        # phase_mod 1.15; coherence 0.3 after reset → coherence_mod 0.65).
        # Computed from LIVE fs config so the test survives 7.5 horizon tuning.
        base = core.fs.rhythmic_state.base_horizon_hours
        expected_horizon = base * (1.0 + 0.5 * (0.3 - 0.0)) * (0.5 + 0.5 * 0.3)
        assert call["horizon_hours"] == pytest.approx(expected_horizon)
        assert isinstance(call["system_state"], SystemState)
        assert call["leading_motive"] == "adaptive_A_A"
        assert core.metrics.predictions_made == 1
        assert core.metrics.avg_prediction_confidence == pytest.approx(0.7)

    def test_preventive_plans_augmented_from_affordances(self):
        """Empty PredictStep plans → affordance-based plans (top 5)."""
        clock = FixedClock()
        step = FakePredictStep(ctx=FakePredCtx(preventive_plans=[]))
        core = make_core(clock=clock)
        core.predict_step = step
        core.start()
        anchor_beat(core, clock)
        core.tick()

        assert core.metrics.preventive_plans_created == 3  # seeded inner-circle affordances
        # NOTE: get_predictive_context() is reset to None by _complete_fs_cycle
        # after a beat cycle — the augmented plans live on the PredictStep's ctx.
        assert len(step._ctx.preventive_plans) == 3
        assert all(p["plan_type"] == "affordance_plan" for p in step._ctx.preventive_plans)

    def test_snapshot_system_state_built_from_motives(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        anchor_beat(core, clock)
        core.tick()
        snap = core._snapshot
        assert isinstance(snap, TickSnapshot)
        # mean(0.3, 0.4) = 0.35
        assert snap.system_state.actual_valence == pytest.approx(0.35)
        assert snap.system_state.valence_gradients == {"adaptive_A_A": 0.3, "ethical_A_O": 0.4}
        assert snap.phase == pytest.approx(0.0)
        assert snap.is_beat is True

    def test_motive_signatures_accepts_list_shape(self):
        """MotiveHierarchy may keep signatures as dict or list — both work."""
        clock = FixedClock()
        core = make_core(clock=clock)
        core.motive_hierarchy = FakeMotiveHierarchy({"adaptive_A_A": 0.2}, as_list=True)
        core.start()
        anchor_beat(core, clock)
        core.tick()
        assert core._snapshot.system_state.valence_gradients == {"adaptive_A_A": 0.2}


# ============================================================================
# 7.4.4 — OutcomeLedger integration (M08/T7.5)
# ============================================================================


class TestOutcomeLedgerIntegration:
    def test_ledger_prediction_recorded_at_fs_start(self):
        clock = FixedClock()
        ledger = FakeLedger(clock)
        core = make_core(clock=clock, ledger=ledger)
        core.start()

        assert len(ledger.recorded) == 1
        rec = ledger.recorded[0]
        # Acceptor setpoints of the inner-circle FS
        assert rec["predicted_valence"] == pytest.approx(0.6)
        assert rec["predicted_arousal"] == pytest.approx(0.3)
        assert rec["predicted_clarity"] == pytest.approx(0.7)
        assert rec["horizon_hours"] >= 0.5
        assert rec["goal_id"] == "maintain_connection_with_inner_circle"

    def test_ledger_validation_deferred_before_horizon_m08(self):
        """M08/T7.5: no comparison before the horizon — measurement deferred."""
        clock = FixedClock()
        ledger = FakeLedger(clock)
        core = make_core(clock=clock, ledger=ledger)
        core.start()
        anchor_beat(core, clock)
        core.tick()  # cycle completes, but horizon (>=6h) has not passed

        assert ledger.measure_calls == [], "comparison attempted before horizon (M08 violation)"
        # start() prediction + the next cycle's prediction — both still pending
        assert len(ledger.predictions) == 2

    def test_ledger_validation_executed_at_horizon(self):
        clock = FixedClock()
        ledger = FakeLedger(clock)
        core = make_core(clock=clock, ledger=ledger)
        core.start()
        rec = ledger.recorded[0]
        # Advance past the validation horizon
        clock.advance((rec["horizon_hours"] + 1.0) * 3600)
        anchor_beat(core, clock)
        core.tick()

        assert len(ledger.measure_calls) == 1
        call = ledger.measure_calls[0]
        assert call["source"] == "probe"
        assert call["measured_valence"] == pytest.approx(0.35)  # mean(0.3, 0.4)
        # Validated prediction leaves the pending set; the new cycle's
        # prediction (recorded at cycle completion) remains pending.
        assert "pred-0" not in ledger.predictions
        assert len(ledger.predictions) == 1
        # The core now tracks the NEW cycle's prediction (source behavior:
        # _complete_fs_cycle re-records after begin_cycle)
        assert core._cycle_prediction_id == "pred-1"

    def test_ledger_horizon_floor_enforced(self):
        """Horizon passed to the ledger is always >= 0.5h (M08 floor)."""
        clock = FixedClock()
        ledger = FakeLedger(clock)
        core = make_core(clock=clock, ledger=ledger)
        core.start()
        # Shrink the rhythm horizon far below the floor (AFTER begin_cycle —
        # reset_for_fs would otherwise overwrite it with defaults)
        core.fs.rhythmic_state.base_horizon_hours = 0.01
        core._record_cycle_prediction()
        assert ledger.recorded[-1]["horizon_hours"] == pytest.approx(0.5)

    def test_prediction_due_handles_both_api_shapes(self):
        """Seam tolerates eidos is_due(now), upstream property, raw timestamp."""

        class UpstreamStyle:
            is_due_for_validation = True

        class EidosStyle:
            def __init__(self, vt):
                self.validation_timestamp = vt

            def is_due(self, now):
                return now >= self.validation_timestamp

        class RawStyle:
            def __init__(self, vt):
                self.validation_timestamp = vt

        assert GenerativeCore._prediction_due(UpstreamStyle(), 0.0) is True
        assert GenerativeCore._prediction_due(EidosStyle(100.0), 101.0) is True
        assert GenerativeCore._prediction_due(EidosStyle(100.0), 99.0) is False
        assert GenerativeCore._prediction_due(RawStyle(50.0), 60.0) is True

    def test_real_outcome_ledger_end_to_end(self, tmp_path):
        """Integration with the actual Epic 7.6 OutcomeLedger (clock-injected)."""
        from autonomy_core.outcome_ledger import OutcomeLedger, OutcomeLedgerConfig

        clock = FixedClock()
        ledger = OutcomeLedger(
            config=OutcomeLedgerConfig(
                persistence_dir=Path(tmp_path) / "ledger",
                hindsight_adapter_path=None,
            ),
            now_fn=clock,
        )
        core = make_core(clock=clock, ledger=ledger)
        core.start()

        pending = ledger.get_pending_predictions(fs_id=DEFAULT_FS_ID)
        assert len(pending) == 1
        pred = pending[0]

        # Before horizon: cycle completion must NOT compare
        anchor_beat(core, clock)
        core.tick()
        assert len(ledger.get_comparisons()) == 0

        # Advance past horizon → next cycle completion validates
        clock.advance((pred.horizon_hours + 1.0) * 3600)
        anchor_beat(core, clock)
        core.tick()
        assert len(ledger.get_comparisons()) == 1
        comparison = ledger.get_comparisons()[0]
        assert comparison.prediction.fs_id == DEFAULT_FS_ID


# ============================================================================
# Hindsight graceful degradation (Honoka)
# ============================================================================


class TestHindsightDegradation:
    def test_recall_failure_cycle_completes_seeded(self, caplog):
        """Broken recall fns: CognitomeMap degrades internally (types layer),
        seeded affordances survive, tick completes."""
        clock = FixedClock()

        def broken_recall(query):
            raise RuntimeError("hindsight offline")

        core = make_core(clock=clock)
        core.hindsight_recall = broken_recall
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()  # must not raise

        # Seeded inner-circle affordances still available
        assert len(core.fs.affordance_space.get_affordances(DEFAULT_FS_ID)) > 0
        assert core.metrics.cycles_completed == 1

    def test_integrate_failure_degrades_generate(self, caplog, monkeypatch):
        """Seam layer: if integrate_memories itself raises, GENERATE degrades
        to seeded affordances with a marked warning — tick never aborts."""
        clock = FixedClock()
        core = make_core(clock=clock)

        def broken_integrate(fs_id, recall_fn):
            raise RuntimeError("cognitome integration failure")

        monkeypatch.setattr(core.cognitome, "integrate_memories", broken_integrate)
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()  # must not raise

        assert core.metrics.degraded_phases.get("GENERATE", 0) == 1
        assert "GENERATE degraded" in caplog.text
        # Fallback seeding still populated the space
        assert len(core.fs.affordance_space.get_affordances(DEFAULT_FS_ID)) > 0
        assert core.metrics.cycles_completed == 1

    def test_retain_failure_cycle_completes(self, caplog):
        """Broken retain fns: store_episode degrades internally (types layer
        best-effort), tick completes with a warning."""
        clock = FixedClock()

        def broken_retain(**kwargs):
            raise RuntimeError("hindsight offline")

        core = make_core(clock=clock)
        core.hindsight_retain = broken_retain
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()  # must not raise

        assert "retain failed" in caplog.text or "CONSOLIDATE degraded" in caplog.text
        assert core.metrics.cycles_completed == 1

    def test_store_episode_failure_degrades_consolidate(self, caplog, monkeypatch):
        """Seam layer: if store_episode itself raises, CONSOLIDATE degrades
        with a marked warning — tick never aborts."""
        clock = FixedClock()
        core = make_core(clock=clock)

        def broken_store(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(core.cognitome, "store_episode", broken_store)
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()  # must not raise

        assert core.metrics.degraded_phases.get("CONSOLIDATE", 0) == 1
        assert core.metrics.hindsight_consolidations == 0
        assert "CONSOLIDATE degraded" in caplog.text
        assert core.metrics.cycles_completed == 1  # tick completed anyway

    def test_social_entrainment_baseline_on_recall_failure(self):
        clock = FixedClock()

        def broken_recall(query):
            raise RuntimeError("hindsight offline")

        core = make_core(clock=clock)
        core.hindsight_recall = broken_recall
        core.start()
        anchor_beat(core, clock)
        core.tick()
        # Baseline 0.3 social → entrainment within bounds even degraded
        e = core.fs.rhythmic_state.entrainment_strength
        assert 0.0 <= e <= 1.0


# ============================================================================
# 7.4.3 — attach_generative_core + sequential mode
# ============================================================================


class TestAttachAndSequential:
    def test_attach_wires_host_and_state_manager(self):
        clock = FixedClock()
        host = FakeHost()
        core = attach_generative_core(host, now_fn=clock)

        assert host.generative_core is core
        assert core.running is True
        assert core.coupling_monitor is host.coupling_monitor
        assert core.motive_hierarchy is host.motive_hierarchy
        # StateManager providers wired (7.1.2 late binding)
        sm = host.state_manager
        assert sm.rhythmic_provider is not None
        assert sm.affordance_provider is not None
        rs = sm.rhythmic_provider()
        assert rs is core.fs.rhythmic_state
        summary = sm.affordance_provider()
        assert isinstance(summary, dict)

    def test_attach_requires_coupling_monitor_and_motive_hierarchy(self):
        class Bare:
            pass

        with pytest.raises(ValueError, match="coupling_monitor"):
            attach_generative_core(Bare())

    def test_snapshot_immutable_sequential_interleaving(self):
        """Sequential mode: per-tick snapshot is frozen; pipeline reads
        between generative ticks observe a consistent, immutable state."""
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()

        pipeline_reads = []
        for i in range(5):
            anchor_beat(core, clock)
            core.tick()
            snap = core._snapshot
            # Snapshot is immutable — a concurrent reader cannot observe a
            # half-written state (seed for the parallel follow-up phase).
            with pytest.raises(FrozenInstanceError):
                snap.phase = 0.99
            pipeline_reads.append((snap.phase, snap.is_beat, snap.coherence))
            clock.advance(30.0)

        assert len(pipeline_reads) == 5
        assert all(p == 0.0 and beat and coh == pytest.approx(0.3) for p, beat, coh in pipeline_reads)
        assert core.metrics.cycles_completed == 5

    def test_tick_is_noop_when_not_running(self):
        core = make_core()
        core.tick()  # never started
        assert core.metrics.cycles_completed == 0
        assert core.fs is None


# ============================================================================
# Clock injection (G4: deterministic under fixed clock)
# ============================================================================


class TestClockInjection:
    def test_fixed_clock_determinism(self):
        t0 = 1_900_000_000.0
        core_a = make_core(clock=FixedClock(t0))
        core_b = make_core(clock=FixedClock(t0))
        core_a.start()
        core_b.start()
        anchor_beat(core_a, FixedClock(t0))
        anchor_beat(core_b, FixedClock(t0))
        core_a.tick()
        core_b.tick()

        ma, mb = core_a.get_metrics(), core_b.get_metrics()
        assert ma["current_phase"] == mb["current_phase"]
        assert ma["avg_affordance_net_value"] == pytest.approx(mb["avg_affordance_net_value"])
        assert ma["cycles_completed"] == mb["cycles_completed"] == 1

    def test_effective_horizon_pure_function_of_phase(self):
        """_effective_horizon_hours is pure: same inputs → same output."""
        fs = GenerativeFS(fs_id="fs_test", base_horizon_hours=6.0)
        fs.rhythmic_state.coherence = 0.8
        h1 = GenerativeCore._effective_horizon_hours(fs, 0.0)
        h2 = GenerativeCore._effective_horizon_hours(fs, 0.0)
        assert h1 == h2 == pytest.approx(6.0 * 1.15 * 0.9)
        # Early kata (phase 0) horizon > late kata (phase 0.9) horizon
        assert h1 > GenerativeCore._effective_horizon_hours(fs, 0.9)


# ============================================================================
# Defensive branches — degradation paths and guards (coverage)
# ============================================================================


class TestDefensiveBranches:
    def test_start_when_already_running_warns(self, caplog):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.start()
        fs_before = core.fs
        with caplog.at_level(logging.WARNING):
            core.start()  # second start must be a no-op with a warning
        assert "already running" in caplog.text
        assert core.fs is fs_before  # FS not rebuilt

    def test_stop_when_not_running_is_noop(self):
        core = make_core()
        core.stop()  # never started — must not raise
        assert core.running is False

    def test_social_entrainment_uses_recall_patterns(self):
        clock = FixedClock()
        core = make_core(clock=clock)
        core.hindsight_recall = lambda q: {"patterns": [{"a": 1}, {"b": 2}, {"c": 3}]}
        core.start()
        anchor_beat(core, clock)
        core.tick()
        # 3 patterns * 0.1 = 0.3 social entrainment (below 1.0 cap)
        e = core.fs.rhythmic_state.entrainment_strength
        assert 0.0 <= e <= 1.0

    def test_predict_step_exception_degrades_project(self, caplog):
        clock = FixedClock()

        class ExplodingStep:
            def execute(self, **kwargs):
                raise RuntimeError("forward model broken")

        core = make_core(clock=clock)
        core.predict_step = ExplodingStep()
        core.start()
        anchor_beat(core, clock)
        with caplog.at_level(logging.WARNING):
            core.tick()  # must not raise

        assert core.metrics.degraded_phases.get("PROJECT", 0) == 1
        assert core.metrics.predictions_made == 0
        assert "PROJECT degraded" in caplog.text
        assert core.metrics.cycles_completed == 1

    def test_stress_detector_seam_used_when_available(self):
        from datetime import UTC, datetime

        from eidos_shared.types import CouplingType, StressSignal, StressSource

        clock = FixedClock()

        class FakeStressDetector:
            def detect(self, system_state):
                return StressSignal(
                    level=0.9,
                    source=StressSource.A_W,
                    coupling_type=CouplingType.TACTICAL_A_W,
                    timestamp=datetime.now(UTC),
                )

        class MonitorWithDetector:
            def __init__(self):
                self.stress_detector = FakeStressDetector()

            def get_formation_rate(self, window_hours=None):
                return {"rate_per_hour": 2.0}

        core = GenerativeCore(
            coupling_monitor=MonitorWithDetector(),
            motive_hierarchy=FakeMotiveHierarchy(),
            hindsight_recall_fn=lambda q: {},
            hindsight_retain_fn=lambda **kw: None,
            predict_step=None,
            outcome_ledger=FakeLedger(clock),
            now_fn=clock,
        )
        core.start()
        anchor_beat(core, clock)
        core.tick()
        snap = core._snapshot
        # The detector's signal (level 0.9) must flow into the snapshot
        assert snap.stress.level == pytest.approx(0.9)
        assert snap.stress.source == StressSource.A_W

    def test_select_leading_failure_falls_back(self):
        clock = FixedClock()
        core = make_core(clock=clock)

        class BrokenHierarchy:
            def __init__(self):
                self.signatures = {"adaptive_A_A": sig("adaptive_A_A", 0.3)}

            def select_leading(self, context):
                raise RuntimeError("motive engine down")

        core.motive_hierarchy = BrokenHierarchy()
        core.start()
        anchor_beat(core, clock)
        core.tick()
        assert core._snapshot.system_state.leading_motive == "adaptive_A_A"
        assert core.metrics.cycles_completed == 1

    def test_ledger_load_failure_degrades_gracefully(self, caplog, monkeypatch):
        clock = FixedClock()
        core = make_core(clock=clock)
        core._outcome_ledger = None  # force lazy load

        import autonomy_core.outcome_ledger as ol_module

        def broken_get_ledger(*args, **kwargs):
            raise RuntimeError("ledger subsystem unavailable")

        monkeypatch.setattr(ol_module, "get_outcome_ledger", broken_get_ledger)
        with caplog.at_level(logging.WARNING):
            core.start()  # _record_cycle_prediction -> _get_ledger -> degraded
            anchor_beat(core, clock)
            core.tick()  # must not raise

        assert "OutcomeLedger unavailable" in caplog.text
        assert core.metrics.cycles_completed == 1

    def test_status_helpers_before_start(self):
        core = make_core()
        assert core.get_predictive_context() is None
        assert core.get_fs_status() == {"status": "NO_FS"}
        m = core.get_metrics()
        assert m["current_fs_state"] == "NONE"
        assert m["cycles_completed"] == 0
        status = core.get_cognitome_status()
        assert "memory_counts" in status