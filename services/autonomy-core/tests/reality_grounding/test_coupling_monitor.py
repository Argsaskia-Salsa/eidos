"""Phase 4.13 — CouplingMonitor tests (G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.5 (CouplingMonitor + Formation
Rate + Priority Resolution, ~55 of the ~90-test target; CouplingFactory
tests live in test_coupling_factory.py). Single file per module per repo
convention (siblings 4.2/4.3/4.5/4.6 use one file per module):

* Recording — formation events, valence EWMA + gradient, stress channels
* Formation rate — rolling window pruning, per-coupling + aggregate, overrides
* Stress aggregation — A_A > A_W > A_O priority resolution (Phase 4.6 model)
* Priority resolution — formation_rate x |valence| x (1 - stress) (§4.13.4)
* Leading coupling — get_leading_coupling() MOTIVE-step feed (G1 §4, §4.13.3)
* Formation health bands from thresholds.yaml formation_thresholds (G1 §1)
* StateVector sync contract (G1 §4) + observability snapshot
* Constructor validation + clock injection determinism
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autonomy_core.coupling_monitor import (
    FORMATION_WINDOW_HOURS,
    HEALTH_CRITICAL,
    HEALTH_HEALTHY,
    HEALTH_STABLE,
    HEALTH_WARNING,
    CouplingMonitor,
    CouplingState,
)

CONFIG_DIR = Path(__file__).parents[2] / "config"
HOUR = 3600.0


class FakeClock:
    """Injectable monotonic clock for deterministic window math."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(start=10_000.0)


@pytest.fixture
def monitor(clock: FakeClock) -> CouplingMonitor:
    return CouplingMonitor(config={}, clock=clock)


@pytest.fixture
def state_vector():
    from autonomy_core.state import StateVector

    return StateVector()


# ============================================================================
# RECORDING — formation events, valence EWMA + gradient
# ============================================================================


class TestRecordFormation:
    def test_creates_record_for_unknown_coupling(self, monitor):
        monitor.record_formation("c1", 0.5)
        assert monitor.get_state("c1") is not None

    def test_increments_formation_count(self, monitor):
        monitor.record_formation("c1", 0.5)
        monitor.record_formation("c1", 0.6)
        state = monitor.get_state("c1")
        assert state.formation_count == 2

    def test_first_valence_is_ewma_seed(self, monitor):
        monitor.record_formation("c1", 0.5)
        assert monitor.get_state("c1").valence == pytest.approx(0.5)

    def test_ewma_smoothing_on_second_sample(self, monitor):
        # alpha = 0.3: ewma = 0.3 * 0.7 + 0.7 * 0.5 = 0.56
        monitor.record_formation("c1", 0.5)
        monitor.record_formation("c1", 0.7)
        assert monitor.get_state("c1").valence == pytest.approx(0.56)

    def test_valence_clamped_upper(self, monitor):
        monitor.record_formation("c1", 5.0)
        assert monitor.get_state("c1").valence == pytest.approx(1.0)

    def test_valence_clamped_lower(self, monitor):
        monitor.record_formation("c1", -3.0)
        assert monitor.get_state("c1").valence == pytest.approx(-1.0)

    def test_gradient_zero_for_single_sample(self, monitor):
        monitor.record_formation("c1", 0.5)
        assert monitor.get_state("c1").valence_gradient == pytest.approx(0.0)

    def test_gradient_rising_valence(self, monitor):
        monitor.record_formation("c1", 0.0)
        monitor.record_formation("c1", 0.5)
        # (0.5 - 0.0) / (2 - 1) = 0.5
        assert monitor.get_state("c1").valence_gradient == pytest.approx(0.5)

    def test_gradient_falling_valence(self, monitor):
        monitor.record_formation("c1", 0.8)
        monitor.record_formation("c1", 0.2)
        assert monitor.get_state("c1").valence_gradient == pytest.approx(-0.6)

    def test_gradient_bounded_by_window(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, gradient_window=3)
        for v in (0.0, 0.1, 0.2, 0.3, 0.9):
            mon.record_formation("c1", v)
        # History bounded to the last 3 samples: (0.9 - 0.2) / 2 = 0.35
        assert mon.get_state("c1").valence_gradient == pytest.approx(0.35)

    def test_timestamp_defaults_to_clock(self, clock, monitor):
        monitor.record_formation("c1", 0.5)
        assert monitor.get_state("c1").last_formation == clock.now

    def test_explicit_timestamp_used(self, monitor):
        monitor.record_formation("c1", 0.5, timestamp=42.0)
        assert monitor.get_state("c1").last_formation == 42.0

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), "abc", None])
    def test_invalid_valence_raises(self, monitor, bad):
        with pytest.raises(ValueError, match="valence"):
            monitor.record_formation("c1", bad)

    @pytest.mark.parametrize("bad_id", ["", None, 42])
    def test_invalid_coupling_id_raises(self, monitor, bad_id):
        with pytest.raises(ValueError, match="coupling_id"):
            monitor.record_formation(bad_id, 0.5)

    def test_couplings_tracked_independently(self, monitor):
        monitor.record_formation("c1", 0.9)
        monitor.record_formation("c2", 0.1)
        assert monitor.get_state("c1").valence == pytest.approx(0.9)
        assert monitor.get_state("c2").valence == pytest.approx(0.1)


# ============================================================================
# RECORDING — stress signals per channel
# ============================================================================


class TestRecordStress:
    def test_stress_creates_record_without_formation(self, monitor):
        monitor.record_stress("c1", "A_W", 0.4)
        state = monitor.get_state("c1")
        assert state is not None
        assert state.stress == pytest.approx(0.4)
        assert state.formation_count == 0

    def test_channel_level_stored(self, monitor):
        monitor.record_stress("c1", "A_O", 0.7)
        state = monitor.get_state("c1")
        assert state.stress_channels == {"A_O": pytest.approx(0.7)}

    def test_multiple_channels_stored_separately(self, monitor):
        monitor.record_stress("c1", "A_W", 0.3)
        monitor.record_stress("c1", "A_A", 0.6)
        state = monitor.get_state("c1")
        assert state.stress_channels["A_W"] == pytest.approx(0.3)
        assert state.stress_channels["A_A"] == pytest.approx(0.6)

    def test_level_clamped_high(self, monitor):
        monitor.record_stress("c1", "A_W", 1.5)
        assert monitor.get_stress("c1") == pytest.approx(1.0)

    def test_level_clamped_low(self, monitor):
        monitor.record_stress("c1", "A_W", -0.5)
        assert monitor.get_stress("c1") == pytest.approx(0.0)

    def test_latest_level_wins_per_channel(self, monitor):
        monitor.record_stress("c1", "A_W", 0.2)
        monitor.record_stress("c1", "A_W", 0.9)
        assert monitor.get_stress("c1") == pytest.approx(0.9)

    @pytest.mark.parametrize("bad_channel", ["A_X", "a_w", "", None, "AW"])
    def test_invalid_channel_raises(self, monitor, bad_channel):
        with pytest.raises(ValueError, match="channel"):
            monitor.record_stress("c1", bad_channel, 0.5)

    @pytest.mark.parametrize("bad_level", [float("nan"), float("inf"), "x", None])
    def test_invalid_level_raises(self, monitor, bad_level):
        with pytest.raises(ValueError, match="level"):
            monitor.record_stress("c1", "A_W", bad_level)

    @pytest.mark.parametrize("bad_id", ["", None, 7])
    def test_invalid_coupling_id_raises(self, monitor, bad_id):
        with pytest.raises(ValueError, match="coupling_id"):
            monitor.record_stress(bad_id, "A_W", 0.5)

    def test_register_coupling_idempotent_no_reset(self, monitor):
        monitor.record_formation("c1", 0.5)
        monitor.register_coupling("c1")
        assert monitor.get_state("c1").formation_count == 1

    def test_register_coupling_sets_kind(self, monitor):
        monitor.register_coupling("c1", kind="tool")
        assert monitor.get_state("c1").kind == "tool"

    def test_register_invalid_id_raises(self, monitor):
        with pytest.raises(ValueError, match="coupling_id"):
            monitor.register_coupling("")


# ============================================================================
# FORMATION RATE — rolling window
# ============================================================================


class TestFormationRate:
    def test_empty_monitor_legacy_dict_contract(self, monitor):
        # Contract consumed by teleological_persistence._get_system_state():
        # an empty monitor must yield rate_per_hour 0.0 and idle_hours 0.0.
        stats = monitor.get_formation_rate()
        assert stats["rate_per_hour"] == 0.0
        assert stats["idle_hours"] == 0.0
        assert stats["count"] == 0
        assert stats["is_atrophying"] is False

    def test_zero_for_unknown_coupling(self, monitor):
        assert monitor.get_coupling_formation_rate("nope") == 0.0

    def test_rate_counts_events_in_window(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 2 * HOUR)
        monitor.record_formation("c1", 0.5, timestamp=clock.now - HOUR)
        # 2 events / 24 h window
        assert monitor.get_coupling_formation_rate("c1") == pytest.approx(
            2 / FORMATION_WINDOW_HOURS
        )

    def test_window_prunes_old_events(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 48 * HOUR)
        monitor.record_formation("c1", 0.5, timestamp=clock.now - HOUR)
        # Only the recent event survives the 24 h window.
        assert monitor.get_coupling_formation_rate("c1") == pytest.approx(
            1 / FORMATION_WINDOW_HOURS
        )

    def test_window_boundary_event_counts(self, clock, monitor):
        # Event exactly at the cutoff (ts >= cutoff) is included.
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 24 * HOUR)
        assert monitor.get_coupling_formation_rate("c1") == pytest.approx(
            1 / FORMATION_WINDOW_HOURS
        )

    def test_aggregate_rate_sums_couplings(self, monitor):
        monitor.record_formation("c1", 0.5)
        monitor.record_formation("c1", 0.5)
        monitor.record_formation("c2", 0.5)
        stats = monitor.get_formation_rate()
        assert stats["rate_per_hour"] == pytest.approx(3 / FORMATION_WINDOW_HOURS)
        assert stats["count"] == 3

    def test_idle_hours_since_last_formation(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 2 * HOUR)
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 0.5 * HOUR)
        assert monitor.get_formation_rate()["idle_hours"] == pytest.approx(0.5)

    def test_idle_hours_zero_when_all_events_out_of_window(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 48 * HOUR)
        stats = monitor.get_formation_rate()
        assert stats["idle_hours"] == 0.0
        assert stats["rate_per_hour"] == 0.0

    def test_is_atrophying_flag(self, clock, monitor):
        # 1 event / 24 h → rate ~0.042 < critical 0.1; idle 2 h > 1 h.
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 2 * HOUR)
        assert monitor.get_formation_rate()["is_atrophying"] is True

    def test_not_atrophying_when_idle_short(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 0.5 * HOUR)
        assert monitor.get_formation_rate()["is_atrophying"] is False

    def test_custom_window_constructor(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, window_hours=1.0)
        mon.record_formation("c1", 0.5, timestamp=clock.now - 0.5 * HOUR)
        mon.record_formation("c1", 0.5, timestamp=clock.now - 2 * HOUR)
        assert mon.get_coupling_formation_rate("c1") == pytest.approx(1.0)

    def test_per_call_window_override(self, clock, monitor):
        monitor.record_formation("c1", 0.5, timestamp=clock.now - 0.5 * HOUR)
        assert monitor.get_coupling_formation_rate("c1", window_hours=1.0) == pytest.approx(
            1.0
        )
        # The override never mutates the monitor's default window.
        assert monitor.window_hours == pytest.approx(FORMATION_WINDOW_HOURS)

    @pytest.mark.parametrize("bad", [0, -1.0])
    def test_invalid_window_raises(self, monitor, bad):
        with pytest.raises(ValueError, match="window_hours"):
            CouplingMonitor(config={}, window_hours=bad)
        with pytest.raises(ValueError, match="window_hours"):
            monitor.get_coupling_formation_rate("c1", window_hours=bad)
        with pytest.raises(ValueError, match="window_hours"):
            monitor.get_formation_rate(window_hours=bad)

    def test_event_buffer_bounded_by_max_events(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, max_events=2)
        for i in range(5):
            mon.record_formation("c1", 0.5, timestamp=clock.now - i)
        state = mon.get_state("c1")
        # formation_count is cumulative, but the rate reflects the bounded buffer.
        assert state.formation_count == 5
        assert state.formation_rate == pytest.approx(2 / FORMATION_WINDOW_HOURS)


# ============================================================================
# STRESS AGGREGATION — A_A > A_W > A_O (Phase 4.6 model)
# ============================================================================


class TestStressAggregation:
    def test_zero_when_no_channels(self, monitor):
        monitor.record_formation("c1", 0.5)
        assert monitor.get_stress("c1") == pytest.approx(0.0)

    def test_zero_for_unknown_coupling(self, monitor):
        assert monitor.get_stress("nope") == pytest.approx(0.0)

    def test_single_channel_level(self, monitor):
        monitor.record_stress("c1", "A_O", 0.4)
        assert monitor.get_stress("c1") == pytest.approx(0.4)

    def test_a_a_outranks_a_w_regardless_of_magnitude(self, monitor):
        monitor.record_stress("c1", "A_W", 0.9)
        monitor.record_stress("c1", "A_A", 0.2)
        assert monitor.get_stress("c1") == pytest.approx(0.2)

    def test_a_w_outranks_a_o(self, monitor):
        monitor.record_stress("c1", "A_O", 0.8)
        monitor.record_stress("c1", "A_W", 0.3)
        assert monitor.get_stress("c1") == pytest.approx(0.3)

    def test_zero_channels_skipped(self, monitor):
        monitor.record_stress("c1", "A_W", 0.0)
        monitor.record_stress("c1", "A_O", 0.6)
        assert monitor.get_stress("c1") == pytest.approx(0.6)

    def test_all_zero_channels(self, monitor):
        monitor.record_stress("c1", "A_W", 0.0)
        monitor.record_stress("c1", "A_A", 0.0)
        assert monitor.get_stress("c1") == pytest.approx(0.0)


# ============================================================================
# PRIORITY RESOLUTION — formation_rate x |valence| x (1 - stress)
# ============================================================================


class TestPriorityResolution:
    def test_formula_matches_spec(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, window_hours=1.0)
        # 3 events in a 1 h window → rate 3.0; valence 0.5; stress 0.25
        for _ in range(3):
            mon.record_formation("c1", 0.5)
        mon.record_stress("c1", "A_W", 0.25)
        expected = 3.0 * 0.5 * (1.0 - 0.25)
        assert mon.priority_score("c1") == pytest.approx(expected)

    def test_absolute_valence_used(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, window_hours=1.0)
        mon.record_formation("c1", -0.8)
        mon.record_formation("c2", 0.8)
        # Negative valence contributes |valence| — same priority magnitude.
        assert mon.priority_score("c1") == pytest.approx(mon.priority_score("c2"))

    def test_zero_valence_gives_zero_priority(self, monitor):
        monitor.record_formation("c1", 0.0)
        assert monitor.priority_score("c1") == pytest.approx(0.0)

    def test_full_stress_zeroes_priority(self, monitor):
        monitor.record_formation("c1", 0.9)
        monitor.record_stress("c1", "A_A", 1.0)
        assert monitor.priority_score("c1") == pytest.approx(0.0)

    def test_unknown_coupling_zero(self, monitor):
        assert monitor.priority_score("nope") == pytest.approx(0.0)

    def test_priority_matches_state_priority_field(self, monitor):
        monitor.record_formation("c1", 0.6)
        monitor.record_stress("c1", "A_O", 0.3)
        state = monitor.get_state("c1")
        assert state.priority == pytest.approx(monitor.priority_score("c1"))

    def test_rank_couplings_sorted_descending(self, monitor):
        monitor.record_formation("low", 0.1)
        monitor.record_formation("high", 0.9)
        monitor.record_formation("mid", 0.5)
        ranking = monitor.rank_couplings()
        ids = [cid for cid, _ in ranking]
        assert ids[0] == "high"
        assert ids[-1] == "low"

    def test_rank_tie_break_by_rate_then_id(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, window_hours=1.0)
        # Same priority, different rates: higher rate first.
        mon.record_formation("a", 0.5)  # rate 1.0, priority 0.5
        mon.record_formation("b", 0.5)
        mon.record_formation("b", 0.5)  # rate 2.0, priority 1.0
        ranking = mon.rank_couplings()
        assert ranking[0][0] == "b"

    def test_rank_complete_tie_break_by_id(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, window_hours=1.0)
        mon.record_formation("zeta", 0.5)
        mon.record_formation("alpha", 0.5)
        ranking = mon.rank_couplings()
        assert ranking[0][0] == "alpha"  # id ascending on full tie


# ============================================================================
# LEADING COUPLING — MOTIVE step feed (G1 §4)
# ============================================================================


class TestLeadingCoupling:
    def test_none_when_empty(self, monitor):
        assert monitor.get_leading_coupling() is None

    def test_returns_highest_priority(self, monitor):
        monitor.record_formation("c1", 0.3)
        monitor.record_formation("c2", 0.9)
        leading = monitor.get_leading_coupling()
        assert leading.coupling_id == "c2"

    def test_stress_demotes_leading(self, monitor):
        # c1: high rate x valence but fully stressed; c2: modest, unstressed.
        monitor.record_formation("c1", 0.9)
        monitor.record_formation("c1", 0.9)
        monitor.record_formation("c1", 0.9)
        monitor.record_stress("c1", "A_A", 1.0)
        monitor.record_formation("c2", 0.5)
        leading = monitor.get_leading_coupling()
        assert leading.coupling_id == "c2"

    def test_zero_valence_never_leads_alone(self, monitor):
        monitor.record_formation("flat", 0.0)
        monitor.record_formation("active", 0.4)
        assert monitor.get_leading_coupling().coupling_id == "active"

    def test_returns_kind_when_registered(self, monitor):
        monitor.register_coupling("c1", kind="identity")
        monitor.record_formation("c1", 0.5)
        assert monitor.get_leading_coupling().kind == "identity"

    def test_state_is_frozen_snapshot(self, monitor):
        monitor.record_formation("c1", 0.5)
        snapshot = monitor.get_leading_coupling()
        monitor.record_formation("c1", 0.9)
        # Snapshot taken before the second formation is unchanged.
        assert snapshot.valence == pytest.approx(0.5)
        assert snapshot.formation_count == 1

    def test_leading_reflects_window_pruning(self, clock):
        mon = CouplingMonitor(config={}, clock=clock)
        mon.record_formation("old", 0.9, timestamp=clock.now - 48 * HOUR)
        mon.record_formation("recent", 0.1, timestamp=clock.now)
        assert mon.get_leading_coupling().coupling_id == "recent"

    def test_leading_state_fields_complete(self, monitor):
        monitor.record_formation("c1", 0.5, timestamp=123.0)
        state = monitor.get_leading_coupling()
        assert isinstance(state, CouplingState)
        assert state.coupling_id == "c1"
        assert state.last_formation == 123.0
        assert state.health in (
            HEALTH_CRITICAL,
            HEALTH_WARNING,
            HEALTH_STABLE,
            HEALTH_HEALTHY,
        )


# ============================================================================
# FORMATION HEALTH BANDS — thresholds.yaml formation_thresholds (G1 §1)
# ============================================================================


class TestClassifyFormation:
    @pytest.fixture
    def mon(self, clock):
        return CouplingMonitor(config={}, clock=clock)

    def test_critical_below_threshold(self, mon):
        assert mon.classify_formation(0.05) == HEALTH_CRITICAL

    def test_warning_band(self, mon):
        assert mon.classify_formation(0.3) == HEALTH_WARNING

    def test_stable_middle_band(self, mon):
        assert mon.classify_formation(0.7) == HEALTH_STABLE

    def test_healthy_at_or_above(self, mon):
        assert mon.classify_formation(1.2) == HEALTH_HEALTHY

    @pytest.mark.parametrize(
        ("rate", "expected"),
        [
            (0.0, HEALTH_CRITICAL),
            (0.1, HEALTH_WARNING),   # critical boundary is inclusive
            (0.49, HEALTH_WARNING),
            (0.5, HEALTH_STABLE),    # warning boundary is inclusive
            (0.99, HEALTH_STABLE),
            (1.0, HEALTH_HEALTHY),   # healthy boundary is inclusive
        ],
    )
    def test_band_boundaries(self, mon, rate, expected):
        assert mon.classify_formation(rate) == expected

    def test_non_numeric_rates_critical(self, mon):
        assert mon.classify_formation("abc") == HEALTH_CRITICAL

    def test_custom_thresholds_from_config(self, clock):
        cfg = {
            "formation_thresholds": {
                "critical": 0.2,
                "warning": 0.6,
                "healthy": 0.9,
            }
        }
        mon = CouplingMonitor(config=cfg, clock=clock)
        assert mon.classify_formation(0.1) == HEALTH_CRITICAL
        assert mon.classify_formation(0.4) == HEALTH_WARNING
        assert mon.classify_formation(0.7) == HEALTH_STABLE
        assert mon.classify_formation(0.9) == HEALTH_HEALTHY

    def test_invalid_config_values_fall_back_to_defaults(self, clock):
        cfg = {"formation_thresholds": {"critical": "oops", "warning": None}}
        mon = CouplingMonitor(config=cfg, clock=clock)
        # Falls back to built-in mirrors (0.1 / 0.5 / 1.0).
        assert mon.classify_formation(0.05) == HEALTH_CRITICAL
        assert mon.classify_formation(0.3) == HEALTH_WARNING

    def test_defaults_mirror_thresholds_yaml(self, clock):
        import yaml

        from autonomy_core.coupling_monitor import _DEFAULT_FORMATION_THRESHOLDS

        yaml_path = CONFIG_DIR / "thresholds.yaml"
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        thresholds = data["formation_thresholds"]
        assert _DEFAULT_FORMATION_THRESHOLDS["critical"] == pytest.approx(
            thresholds["critical"]
        )
        assert _DEFAULT_FORMATION_THRESHOLDS["warning"] == pytest.approx(
            thresholds["warning"]
        )
        assert _DEFAULT_FORMATION_THRESHOLDS["healthy"] == pytest.approx(
            thresholds["healthy"]
        )

    def test_health_field_uses_band(self, monitor):
        monitor.record_formation("c1", 0.5)  # 1 event / 24 h → critical band
        assert monitor.get_state("c1").health == HEALTH_CRITICAL


# ============================================================================
# CONFIG INTEGRATION
# ============================================================================


class TestConfigIntegration:
    def test_autonomy_config_real_file(self, clock):
        from autonomy_core.config import AutonomyConfig

        cfg = AutonomyConfig()
        mon = CouplingMonitor(config=cfg, clock=clock)
        # Real thresholds.yaml: critical 0.1 / warning 0.5 / healthy 1.0.
        assert mon.classify_formation(0.3) == HEALTH_WARNING
        assert mon.classify_formation(1.0) == HEALTH_HEALTHY

    def test_config_object_with_loader(self, clock):
        class LoaderConfig:
            def load_thresholds(self):
                return {"formation_thresholds": {"critical": 0.5}}

        mon = CouplingMonitor(config=LoaderConfig(), clock=clock)
        assert mon.classify_formation(0.3) == HEALTH_CRITICAL

    def test_config_without_section_uses_defaults(self, clock):
        mon = CouplingMonitor(config={"unrelated": True}, clock=clock)
        assert mon.classify_formation(0.3) == HEALTH_WARNING


# ============================================================================
# STATEVECTOR SYNC (G1 §4) + SNAPSHOT
# ============================================================================


class TestStateVectorSync:
    def test_writes_aggregate_formation_rate(self, monitor, state_vector):
        monitor.record_formation("c1", 0.5)
        monitor.record_formation("c2", 0.5)
        monitor.sync_to_state_vector(state_vector)
        assert state_vector.coupling_formation_rate == pytest.approx(
            2 / FORMATION_WINDOW_HOURS
        )

    def test_writes_active_couplings_with_priority(self, monitor, state_vector):
        monitor.record_formation("c1", 0.5)
        monitor.sync_to_state_vector(state_vector)
        assert "c1" in state_vector.active_couplings
        assert state_vector.active_couplings["c1"] == pytest.approx(
            monitor.priority_score("c1")
        )

    def test_zero_priority_couplings_excluded(self, monitor, state_vector):
        monitor.record_formation("flat", 0.0)  # priority 0
        monitor.record_formation("active", 0.5)
        monitor.sync_to_state_vector(state_vector)
        assert "flat" not in state_vector.active_couplings
        assert "active" in state_vector.active_couplings

    def test_empty_monitor_clears_active_couplings(self, monitor, state_vector):
        state_vector.active_couplings = {"stale": 1.0}
        monitor.sync_to_state_vector(state_vector)
        assert state_vector.active_couplings == {}

    def test_tolerates_partial_state_vector(self, monitor):
        class Partial:
            pass

        # No exception when fields are absent (test doubles / old shapes).
        monitor.record_formation("c1", 0.5)
        monitor.sync_to_state_vector(Partial())


class TestSnapshot:
    def test_snapshot_shape(self, monitor):
        monitor.record_formation("c1", 0.5)
        snap = monitor.snapshot()
        assert set(snap) == {
            "couplings",
            "aggregate_formation_rate",
            "leading_coupling_id",
            "tracked_count",
            "window_hours",
        }
        assert snap["tracked_count"] == 1
        assert snap["window_hours"] == FORMATION_WINDOW_HOURS

    def test_snapshot_leading_id(self, monitor):
        monitor.record_formation("low", 0.1)
        monitor.record_formation("high", 0.9)
        assert monitor.snapshot()["leading_coupling_id"] == "high"

    def test_snapshot_none_leading_when_empty(self, monitor):
        assert monitor.snapshot()["leading_coupling_id"] is None


# ============================================================================
# CONSTRUCTOR VALIDATION + CLOCK DETERMINISM
# ============================================================================


class TestConstructorValidation:
    @pytest.mark.parametrize("alpha", [0, -0.1, 1.5])
    def test_invalid_valence_alpha_raises(self, clock, alpha):
        with pytest.raises(ValueError, match="valence_alpha"):
            CouplingMonitor(config={}, clock=clock, valence_alpha=alpha)

    def test_valence_alpha_one_allowed(self, clock):
        mon = CouplingMonitor(config={}, clock=clock, valence_alpha=1.0)
        mon.record_formation("c1", 0.2)
        mon.record_formation("c1", 0.8)
        # alpha=1.0 → valence tracks the latest sample exactly.
        assert mon.get_state("c1").valence == pytest.approx(0.8)

    @pytest.mark.parametrize("window", [0, 1])
    def test_invalid_gradient_window_raises(self, clock, window):
        with pytest.raises(ValueError, match="gradient_window"):
            CouplingMonitor(config={}, clock=clock, gradient_window=window)

    @pytest.mark.parametrize("max_events", [0, -3])
    def test_invalid_max_events_raises(self, clock, max_events):
        with pytest.raises(ValueError, match="max_events"):
            CouplingMonitor(config={}, clock=clock, max_events=max_events)

    def test_clock_injection_determinism(self):
        clock_a = FakeClock(start=500.0)
        clock_b = FakeClock(start=500.0)
        mon_a = CouplingMonitor(config={}, clock=clock_a)
        mon_b = CouplingMonitor(config={}, clock=clock_b)
        mon_a.record_formation("c1", 0.5)
        mon_b.record_formation("c1", 0.5)
        assert mon_a.get_leading_coupling() == mon_b.get_leading_coupling()
