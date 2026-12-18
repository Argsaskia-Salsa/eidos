"""Epic 7.12.5 — Property-based tests for core invariants (Hypothesis).

Invariants covered (AC + Honoka design-note additions):

1. RhythmicState phase purity — ``phase(now)`` is a pure function of
   (anchor_ts, inter_beat_interval, now): deterministic, bounded in
   [0, 1), and independent of the wall clock when ``now`` is injected.
2. AffordanceSpace projection monotonicity — horizon decay is monotone:
   longer horizon ⇒ greater decay factor; valence potential non-increasing
   (for vp ≥ 0), clarity cost non-decreasing, spatial weight non-increasing.
3. ``net_value`` ordering preservation under ``project_horizon`` decay
   (Honoka) — affordances differing only in valence potential keep their
   net_value ordering at any horizon.
4. OutcomeLedger horizon enforcement (M08/T7.5) — sub-minimum horizons
   rejected; predictions not due before the horizon, due after it.
5. FS determinism under fixed clock — identical clock/inputs ⇒ identical
   generative state.
6. Neuromodulator estimation stays in [0, 1] under extreme
   valence/arousal/clarity/stress (Honoka).
7. SelfEfficacy axes stay in [0, 1] under repeated updates (Honoka).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from autonomy_core.generative_core import GenerativeCore
from autonomy_core.generative_types import (
    AffordanceSpace,
    AffordanceVector,
    MemoryLayer,
    RhythmicState,
)
from autonomy_core.neuromodulator import estimate_neuromodulator_state
from autonomy_core.outcome_ledger import OutcomeLedger, OutcomeLedgerConfig
from autonomy_core.self_efficacy import SelfEfficacyTracker

HYP = settings(
    max_examples=50,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)

FINITE = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False)
UNIT = st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)
T0 = 1_700_000_000.0


class FixedClock:
    """Injectable clock — deterministic phase/horizon computation."""

    def __init__(self, t: float = T0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class _FakeMonitor:
    def get_formation_rate(self, window_hours=None):
        return {"rate_per_hour": 1.5, "idle_hours": 0.0}


class _FakeHierarchy:
    def __init__(self):
        self.signatures = {
            "adaptive_A_A": SimpleNamespace(id="adaptive_A_A", valence=0.3),
            "ethical_A_O": SimpleNamespace(id="ethical_A_O", valence=0.4),
        }

    def select_leading(self, context):
        return SimpleNamespace(leading=next(iter(self.signatures.values())))


def _memory_layer() -> MemoryLayer:
    return list(MemoryLayer)[0]


# ============================================================================
# 1. RhythmicState phase purity
# ============================================================================


class TestPhasePurity:
    @HYP
    @given(
        anchor=st.floats(min_value=1.0, max_value=1e9, allow_nan=False, allow_infinity=False),
        interval=st.floats(min_value=0.1, max_value=1e4, allow_nan=False, allow_infinity=False),
        elapsed=st.floats(min_value=0.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
    )
    def test_phase_pure_bounded_deterministic(self, anchor, interval, elapsed):
        rs = RhythmicState(coherence=0.5, inter_beat_interval=interval, anchor_ts=anchor)
        now = anchor + elapsed * interval
        p1 = rs.phase(now)
        p2 = rs.phase(now)  # purity: repeated calls are identical
        assert p1 == p2
        assert 0.0 <= p1 < 1.0

    def test_phase_never_touches_wall_clock(self, monkeypatch):
        import time as time_mod

        rs = RhythmicState(coherence=0.5, inter_beat_interval=10.0, anchor_ts=1000.0)

        def boom():
            raise AssertionError("phase(now) must not read the wall clock")

        monkeypatch.setattr(time_mod, "time", boom)
        assert rs.phase(1000.0) == 0.0
        assert rs.phase(1005.0) == pytest.approx(0.5)
        assert rs.phase(1015.0) == pytest.approx(0.5)  # one full interval later
        assert rs.phase(1030.0) == pytest.approx(0.0)  # three intervals → wrap

    @HYP
    @given(
        anchor=st.floats(min_value=-1e9, max_value=0.0, allow_nan=False, allow_infinity=False),
        now=st.floats(min_value=-1e9, max_value=1e9, allow_nan=False, allow_infinity=False),
    )
    def test_unanchored_phase_is_zero(self, anchor, now):
        rs = RhythmicState(coherence=0.5, inter_beat_interval=10.0, anchor_ts=anchor)
        assert rs.phase(now) == 0.0


# ============================================================================
# 2. AffordanceSpace projection monotonicity + net_value ordering
# ============================================================================


class TestProjectionMonotonicity:
    @HYP
    @given(
        vp=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        cc=UNIT,
        sw=UNIT,
        h1=st.floats(min_value=0.0, max_value=168.0, allow_nan=False, allow_infinity=False),
        dh=st.floats(min_value=0.0, max_value=168.0, allow_nan=False, allow_infinity=False),
    )
    def test_decay_fields_monotonic_in_horizon(self, vp, cc, sw, h1, dh):
        space = AffordanceSpace()
        space.add_affordance(
            "fs_p",
            AffordanceVector(
                action_type="probe",
                coupling_target="ethical_A_O",
                valence_potential=vp,
                clarity_cost=cc,
                effort_estimate=0.3,
                spatial_weight=sw,
                source_memory=_memory_layer(),
                fs_id="fs_p",
            ),
        )
        p1 = space.project_horizon("fs_p", h1)[0]
        p2 = space.project_horizon("fs_p", h1 + dh)[0]

        d1 = p1.metadata["decay_factor"]
        d2 = p2.metadata["decay_factor"]
        assert d2 >= d1 - 1e-12, "decay factor must be monotone in horizon"

        eps = 1e-9
        if vp >= 0:
            assert p2.valence_potential <= p1.valence_potential + eps
        else:
            assert p2.valence_potential >= p1.valence_potential - eps
        assert p2.clarity_cost >= p1.clarity_cost - eps, "clarity cost grows with horizon"
        assert p2.spatial_weight <= p1.spatial_weight + eps, "salience decays with horizon"

    @HYP
    @given(
        vp_lo=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        gap=st.floats(min_value=1e-6, max_value=2.0, allow_nan=False, allow_infinity=False),
        cc=UNIT,
        hours=st.floats(min_value=0.0, max_value=168.0, allow_nan=False, allow_infinity=False),
    )
    def test_net_value_ordering_preserved_under_decay(self, vp_lo, gap, cc, hours):
        """Honoka 7.12.5 addition: two affordances differing only in
        valence potential keep their net_value ordering at any horizon —
        the decay factor (1 − 0.5·d) ≥ 0.5 scales the gap but never flips it."""
        vp_hi = vp_lo + gap
        assume(vp_hi <= 1.0)
        space = AffordanceSpace()
        for tag, vp in (("lo", vp_lo), ("hi", vp_hi)):
            space.add_affordance(
                "fs_n",
                AffordanceVector(
                    action_type=tag,
                    coupling_target="ethical_A_O",
                    valence_potential=vp,
                    clarity_cost=cc,
                    effort_estimate=0.25,
                    spatial_weight=0.5,
                    source_memory=_memory_layer(),
                    fs_id="fs_n",
                ),
            )
        projected = {v.action_type: v for v in space.project_horizon("fs_n", hours)}
        assert projected["hi"].net_value > projected["lo"].net_value


# ============================================================================
# 3. OutcomeLedger horizon enforcement (M08/T7.5)
# ============================================================================


class TestLedgerHorizonEnforcement:
    @HYP
    @given(
        horizon=st.floats(
            min_value=0.0, max_value=0.499999, allow_nan=False, allow_infinity=False
        )
    )
    def test_sub_minimum_horizon_rejected(self, horizon):
        ledger = OutcomeLedger(
            now_fn=lambda: T0,
            config=OutcomeLedgerConfig(persistence_enabled=False),
        )
        with pytest.raises(ValueError):
            ledger.record_prediction(
                fs_id="f", goal_id="g",
                predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.7,
                horizon_hours=horizon,
            )

    @HYP
    @given(
        horizon=st.floats(min_value=0.5, max_value=100.0, allow_nan=False, allow_infinity=False),
        frac=st.floats(min_value=0.0, max_value=0.999, allow_nan=False, allow_infinity=False),
    )
    def test_not_due_before_horizon(self, horizon, frac):
        ledger = OutcomeLedger(
            now_fn=lambda: T0,
            config=OutcomeLedgerConfig(persistence_enabled=False),
        )
        ledger.record_prediction(
            fs_id="f", goal_id="g",
            predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.7,
            horizon_hours=horizon,
        )
        pred = ledger.get_pending_predictions()[0]
        now = T0 + frac * horizon * 3600.0
        assert not pred.is_due(now)
        assert pred.hours_until_validation(now) > 0.0

    @HYP
    @given(
        horizon=st.floats(min_value=0.5, max_value=100.0, allow_nan=False, allow_infinity=False),
    )
    def test_due_one_second_after_horizon(self, horizon):
        ledger = OutcomeLedger(
            now_fn=lambda: T0,
            config=OutcomeLedgerConfig(persistence_enabled=False),
        )
        ledger.record_prediction(
            fs_id="f", goal_id="g",
            predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.7,
            horizon_hours=horizon,
        )
        pred = ledger.get_pending_predictions()[0]
        due_at = T0 + horizon * 3600.0
        assert not pred.is_due(due_at - 1.0)  # still pending 1s early
        assert pred.is_due(due_at + 1.0)  # validates after the horizon


# ============================================================================
# 4. FS determinism under fixed clock
# ============================================================================


class TestFSDeterminism:
    @HYP
    @given(
        cycles=st.integers(min_value=1, max_value=8),
        dt=st.floats(min_value=0.05, max_value=10.0, allow_nan=False, allow_infinity=False),
    )
    def test_identical_clocks_identical_state(self, cycles, dt):
        def build():
            clock = FixedClock()
            ledger = OutcomeLedger(
                now_fn=clock,
                config=OutcomeLedgerConfig(persistence_enabled=False),
            )
            core = GenerativeCore(
                coupling_monitor=_FakeMonitor(),
                motive_hierarchy=_FakeHierarchy(),
                outcome_ledger=ledger,
                now_fn=clock,
            )
            core.start()
            for _ in range(cycles):
                clock.advance(dt)
                core.tick()
            return core

        ma = build().get_metrics()
        mb = build().get_metrics()
        for key in (
            "cycles_completed",
            "current_fs_state",
            "current_rhythm_coherence",
            "predictions_made",
            "affordances_generated",
            "no_positive_affordance_cycles",
        ):
            assert ma[key] == mb[key], f"nondeterministic {key}: {ma[key]} != {mb[key]}"
        # phase compares with tolerance: the rhythm anchor is wall-clock set
        # at start() (µs-scale jitter between the two builds). Exact phase
        # determinism under a controlled anchor: TestPhasePurity above.
        assert ma["current_phase"] == pytest.approx(mb["current_phase"], abs=1e-2)


# ============================================================================
# 5. Neuromodulator bounds under extremes (Honoka)
# ============================================================================


class TestNeuromodulatorBounds:
    @HYP
    @given(v=FINITE, a=FINITE, c=FINITE, s=FINITE)
    def test_channels_bounded_under_extremes(self, v, a, c, s):
        state = estimate_neuromodulator_state(
            actual_valence=v, actual_arousal=a, actual_clarity=c, stress_level=s
        )
        for channel in (state.serotonin, state.dopamine, state.norepinephrine):
            assert 0.0 <= channel <= 1.0, f"channel out of [0,1] for v={v} a={a} c={c} s={s}"
            assert channel == channel  # not NaN


# ============================================================================
# 6. SelfEfficacy axes under repeated updates (Honoka)
# ============================================================================


class TestSelfEfficacyBounds:
    @HYP
    @given(
        updates=st.lists(
            st.tuples(
                st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
                st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
                st.sampled_from(["coupling:d0", "coupling:d1", None]),
            ),
            min_size=1,
            max_size=12,
        )
    )
    def test_axes_bounded_under_repeated_updates(self, updates, tmp_path):
        tracker = SelfEfficacyTracker(state_dir=str(tmp_path / "se"))
        for outcome, credibility, domain in updates:
            # outcomes far outside [0,1] are clamped by the tracker's
            # documented _normalize_outcome contract
            tracker.update_mastery(outcome, domain=domain)
            tracker.update_vicarious(outcome, domain=domain, credibility=credibility)
            assert 0.0 <= tracker.get_mastery_score() <= 1.0
            assert 0.0 <= tracker.get_mastery(domain) <= 1.0