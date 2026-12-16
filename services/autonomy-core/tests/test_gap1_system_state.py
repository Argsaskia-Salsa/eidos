"""GAP1-P0-2 — idle tracking, SystemState population, StateVector passthrough.

Covers the autonomy-core side of the SystemState extension
(phase1_gap_report_desire.md §3 + §8):

* :class:`autonomy_core.idle_tracking.IdleHoursTracker` — per-motive idle
  clocks for ethical_A_O / strategic_A_W ("increment each tick when the
  coupling has not fired"; firing resets the clock), injectable clock,
  restart seeding, clock-rollback guard.
* :mod:`autonomy_core.system_state_population` — Acceptor comparator
  actuals, fail-soft PRER-11 refresh, idle-hour application.
* ``StateVector`` passthrough of ``strategic_A_W_idle_hours`` /
  ``prer11_activation`` (to_system_state / update_from_system_state /
  dict roundtrip).
* ``AutonomyCore._run_motive_step`` populates ``valence_gradients``
  per-motive from the MotiveHierarchy signatures (gap report §3:
  "EXISTS but unused" → populated, not a single scalar).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from autonomy_core.idle_tracking import TRACKED_MOTIVES, IdleHoursTracker
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.state import StateVector
from autonomy_core.system_state_population import (
    apply_idle_hours,
    record_acceptor_actuals,
    refresh_prer11_activation,
)
from eidos_shared.types import CouplingType, StressSignal, StressSource, SystemState

BASE = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)


class FixedClock:
    """Injectable wall clock for deterministic tracker tests."""

    def __init__(self, start: datetime = BASE) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def make_state(**overrides: Any) -> SystemState:
    """Legacy-complete SystemState for population-helper tests."""
    base: dict[str, Any] = dict(
        timestamp=BASE,
        valence=0.5,
        arousal=0.3,
        clarity=0.8,
        stress_level=0.2,
        stress_source=StressSource.A_W,
        leading_motive="test_motive",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=5.0,
        valence_gradients={"strategic_A_W": 0.3},
        prediction_error_rate=0.05,
        prers_scores={},
        active_couplings={},
    )
    base.update(overrides)
    return SystemState(**base)


# ======================================================================
# IdleHoursTracker
# ======================================================================


class TestIdleHoursTracker:
    def test_starts_at_zero(self) -> None:
        tracker = IdleHoursTracker(now_fn=FixedClock())
        for motive in TRACKED_MOTIVES:
            assert tracker.idle_hours(motive) == 0.0

    def test_accumulates_when_nothing_fires(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)  # 1h
        idle = tracker.update()
        assert idle["ethical_A_O"] == pytest.approx(1.0)
        assert idle["strategic_A_W"] == pytest.approx(1.0)

    def test_fired_motive_resets_its_clock_only(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)
        idle = tracker.update(fired={"ethical_A_O"})
        assert idle["ethical_A_O"] == 0.0
        assert idle["strategic_A_W"] == pytest.approx(1.0)

    def test_accumulates_again_after_firing(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)
        tracker.update(fired={"ethical_A_O"})
        clock.advance(1800)  # 30min
        idle = tracker.update()
        assert idle["ethical_A_O"] == pytest.approx(0.5)
        assert idle["strategic_A_W"] == pytest.approx(1.5)

    def test_untracked_motive_fire_is_ignored(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)
        idle = tracker.update(fired={"tactical_A_W"})
        assert idle["ethical_A_O"] == pytest.approx(1.0)
        assert idle["strategic_A_W"] == pytest.approx(1.0)

    def test_clock_rollback_does_not_go_negative(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)
        tracker.update()
        clock.advance(-7200)  # clock jumped backwards
        idle = tracker.update()
        assert idle["ethical_A_O"] >= 1.0
        assert all(v >= 0.0 for v in idle.values())

    def test_explicit_now_argument(self) -> None:
        tracker = IdleHoursTracker(now_fn=FixedClock())
        idle = tracker.update(now=BASE + timedelta(hours=2))
        assert idle["ethical_A_O"] == pytest.approx(2.0)

    def test_seed_restores_persisted_clocks(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        tracker.seed({"ethical_A_O": 5.0, "strategic_A_W": 2.5, "unknown": 9.0})
        assert tracker.idle_hours("ethical_A_O") == 5.0
        assert tracker.idle_hours("strategic_A_W") == 2.5
        clock.advance(3600)
        idle = tracker.update()
        assert idle["ethical_A_O"] == pytest.approx(6.0)
        assert idle["strategic_A_W"] == pytest.approx(3.5)
        assert "unknown" not in idle

    def test_seed_rejects_non_numeric(self) -> None:
        tracker = IdleHoursTracker(now_fn=FixedClock())
        tracker.seed({"ethical_A_O": "corrupt"})  # must not raise
        assert tracker.idle_hours("ethical_A_O") == 0.0

    def test_explicit_reset(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(3600)
        tracker.update()
        tracker.reset("strategic_A_W")
        assert tracker.idle_hours("strategic_A_W") == 0.0
        assert tracker.idle_hours("ethical_A_O") == pytest.approx(1.0)
        assert tracker.reset is not None  # unknown motive is a no-op
        tracker.reset("unknown_motive")

    def test_naive_clock_normalized(self) -> None:
        naive = datetime(2026, 12, 16, 12, 0, 0)  # no tzinfo

        def naive_clock() -> datetime:
            return naive

        tracker = IdleHoursTracker(now_fn=naive_clock)
        idle = tracker.update(now=BASE + timedelta(hours=1))  # aware
        assert idle["ethical_A_O"] == pytest.approx(1.0)

    def test_last_fired_and_snapshot(self) -> None:
        clock = FixedClock()
        tracker = IdleHoursTracker(now_fn=clock)
        clock.advance(60)
        tracker.update(fired={"ethical_A_O"})
        assert tracker.last_fired("ethical_A_O") == clock.now
        assert tracker.last_fired("strategic_A_W") is None
        snap = tracker.snapshot()
        assert set(snap["idle_hours"]) == set(TRACKED_MOTIVES)
        assert snap["last_fired"]["ethical_A_O"] == clock.now.isoformat()


# ======================================================================
# system_state_population helpers
# ======================================================================


class TestRecordAcceptorActuals:
    def test_copies_measured_affect(self) -> None:
        state = make_state(valence=-0.4, arousal=0.9, clarity=0.2)
        record_acceptor_actuals(state)
        assert state.actual_valence == -0.4
        assert state.actual_arousal == 0.9
        assert state.actual_clarity == 0.2

    def test_defaults_when_unset(self) -> None:
        state = make_state()
        state.valence = 0.0
        state.arousal = 0.0
        state.clarity = 0.0
        record_acceptor_actuals(state)
        assert (state.actual_valence, state.actual_arousal, state.actual_clarity) == (0.0, 0.0, 0.0)


class TestRefreshPrer11:
    def test_refresh_from_prers_scores(self) -> None:
        state = make_state(prers_scores={"PRER-11": 0.7, "PRER-1": 0.5})
        result = refresh_prer11_activation(state)
        assert result == pytest.approx(0.7)
        assert state.prer11_activation == pytest.approx(0.7)

    def test_absent_signal_keeps_baseline(self) -> None:
        state = make_state(prers_scores={"ethical_clarity": 0.5})
        assert refresh_prer11_activation(state) is None
        assert state.prer11_activation == 1.0  # untouched baseline

    def test_non_numeric_signal_is_fail_soft(self) -> None:
        state = make_state(prers_scores={"PRER-11": "not-a-float"})
        assert refresh_prer11_activation(state) is None
        assert state.prer11_activation == 1.0

    def test_out_of_range_signal_clipped(self) -> None:
        state = make_state(prers_scores={"PRER-11": 1.7})
        assert refresh_prer11_activation(state) == 1.0
        state2 = make_state(prers_scores={"PRER-11": -0.3})
        assert refresh_prer11_activation(state2) == 0.0


class TestApplyIdleHours:
    def test_writes_both_fields(self) -> None:
        state = make_state()
        apply_idle_hours(state, {"ethical_A_O": 7.25, "strategic_A_W": 1.5})
        assert state.ethical_A_O_idle_hours == pytest.approx(7.25)
        assert state.strategic_A_W_idle_hours == pytest.approx(1.5)

    def test_unknown_motive_ignored_and_missing_kept(self) -> None:
        state = make_state(ethical_A_O_idle_hours=5.0)
        apply_idle_hours(state, {"ethical_A_O": 6.0, "tactical_A_W": 9.0})
        assert state.ethical_A_O_idle_hours == pytest.approx(6.0)
        assert state.strategic_A_W_idle_hours == 0.0  # default kept


# ======================================================================
# StateVector passthrough
# ======================================================================


class TestStateVectorPassthrough:
    def test_to_system_state_carries_new_fields(self) -> None:
        sv = StateVector(
            valence=0.2,
            strategic_A_W_idle_hours=3.5,
            prer11_activation=0.75,
        )
        ss = sv.to_system_state()
        assert ss.strategic_A_W_idle_hours == 3.5
        assert ss.prer11_activation == 0.75

    def test_update_from_system_state_mirrors_new_fields(self) -> None:
        sv = StateVector(valence=0.2)
        state = make_state(strategic_A_W_idle_hours=4.0, prer11_activation=0.25)
        sv.update_from_system_state(state)
        assert sv.strategic_A_W_idle_hours == 4.0
        assert sv.prer11_activation == 0.25

    def test_update_from_state_keeps_values_for_legacy_shapes(self) -> None:
        """A SystemState-shaped double without the new attrs must not crash."""

        class LegacyState:
            timestamp = BASE
            valence = 0.1
            arousal = 0.1
            clarity = 0.1
            stress_level = 0.0
            stress_source = StressSource.A_W
            leading_motive = "growth"
            coupling_formation_rate = 1.0
            ethical_A_O_idle_hours = 0.0
            valence_gradients: dict[str, float] = {}
            prediction_error_rate = 0.0
            prers_scores: dict[str, float] = {}
            active_couplings: dict[str, float] = {}

        sv = StateVector(strategic_A_W_idle_hours=2.0, prer11_activation=0.6)
        sv.update_from_system_state(LegacyState())  # must not raise
        assert sv.strategic_A_W_idle_hours == 2.0
        assert sv.prer11_activation == 0.6

    def test_dict_roundtrip_includes_new_keys(self) -> None:
        sv = StateVector(strategic_A_W_idle_hours=3.5, prer11_activation=0.75)
        data = sv.to_dict()
        assert data["strategic_A_W_idle_hours"] == 3.5
        assert data["prer11_activation"] == 0.75
        restored = StateVector.from_dict(data)
        assert restored.strategic_A_W_idle_hours == 3.5
        assert restored.prer11_activation == 0.75


# ======================================================================
# valence_gradients population in the motive step (gap report §3)
# ======================================================================


class TestMotiveStepPopulation:
    def _shell(self) -> Any:
        """Minimal self-shell for the unbound ``_run_motive_step`` call.

        ``_run_motive_step`` only touches ``self.motive_hierarchy``, so the
        full AutonomousCore constructor (agenda, governance, persistence,
        MCP clients) is unnecessary here. The class is imported locally so
        the test does not depend on module-global resolution order under
        pytest's assertion rewriting.
        """
        from autonomy_core.core import AutonomousCore  # noqa: PLC0415

        shell = SimpleNamespace(
            motive_hierarchy=MotiveHierarchy(soul_manager=None, coupling_monitor=None)
        )
        return AutonomousCore, shell

    def test_valence_gradients_populated_per_motive(self) -> None:
        core_cls, shell = self._shell()
        state = make_state(valence_gradients={})
        stress = StressSignal(
            level=0.1,
            source=StressSource.A_W,
            coupling_type=CouplingType.TACTICAL_A_W,
            timestamp=BASE,
        )
        asyncio.run(core_cls._run_motive_step(shell, state, stress))
        # Per-motive population: all 5 canonical signatures, float values.
        assert set(state.valence_gradients) == {
            "strategic_A_W",
            "ethical_A_O",
            "adaptive_A_A",
            "pattern_A_W",
            "exploratory_A_W",
        }
        assert all(isinstance(v, float) for v in state.valence_gradients.values())
        # leading motive + valence also updated from the hierarchy
        assert state.leading_motive in state.valence_gradients
        assert state.valence == pytest.approx(
            shell.motive_hierarchy.signatures[state.leading_motive].valence
        )