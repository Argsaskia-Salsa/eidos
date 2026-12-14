#!/usr/bin/env python3
"""Tests for autonomy_core.motive — Motive Hierarchy (task t_de2b4c92).

Covers subtasks 3.7 (unit: scoring, overrides, shift detection, rationale)
and 3.8 (integration: select_leading with realistic signatures + context).
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from autonomy_core.motive import (
    Context,
    CouplingSignature,
    LeadingMotiveResult,
    MotiveHierarchy,
    MotiveShift,
    check_hard_overrides,
    compute_leading_score,
    compute_shift_reason,
    create_motive_hierarchy,
    generate_rationale,
    select_leading_motive,
)

NEUTRAL = Context()  # err 0.0, formation 1.0, no flags, no previous


# --------------------------------------------------------------------------
# Fixtures / helpers
# --------------------------------------------------------------------------


def make_sig(
    sig_id: str = "test_A_W",
    activation: float = 0.5,
    valence: float = 0.2,
    ethical_weight: float = 0.3,
    last_fired: float = 1.0,
    trend: float = 0.0,
) -> CouplingSignature:
    return CouplingSignature(
        id=sig_id,
        activation=activation,
        valence=valence,
        ethical_weight=ethical_weight,
        prers_profile={"PRER-1": 0.5},
        stress_triggers={},
        last_fired_hours_ago=last_fired,
        valence_trend=trend,
    )


def realistic_signatures() -> list[CouplingSignature]:
    """Five canonical signatures with plausible live values."""
    return [
        CouplingSignature(
            id="strategic_A_W",
            activation=0.9,
            valence=0.3,
            ethical_weight=0.3,
            prers_profile={"PRER-1": 0.6, "PRER-7": 0.8},
            stress_triggers={"A_W>0.4": "recalibrate"},
            last_fired_hours_ago=2.0,
            valence_trend=0.0,
        ),
        CouplingSignature(
            id="ethical_A_O",
            activation=0.5,
            valence=0.2,
            ethical_weight=0.9,
            prers_profile={"PRER-2": 0.9},
            stress_triggers={"A_O>0.25": "engage"},
            last_fired_hours_ago=3.0,
            valence_trend=0.0,
        ),
        CouplingSignature(
            id="adaptive_A_A",
            activation=0.7,
            valence=0.4,
            ethical_weight=0.2,
            prers_profile={"PRER-11": 1.0},
            stress_triggers={},
            last_fired_hours_ago=0.5,
            valence_trend=0.1,
        ),
        CouplingSignature(
            id="pattern_A_W",
            activation=0.4,
            valence=0.1,
            ethical_weight=0.2,
            prers_profile={"PRER-8": 0.9},
            stress_triggers={},
            last_fired_hours_ago=4.0,
            valence_trend=0.0,
        ),
        CouplingSignature(
            id="exploratory_A_W",
            activation=0.3,
            valence=0.15,
            ethical_weight=0.1,
            prers_profile={"PRER-9": 0.7},
            stress_triggers={},
            last_fired_hours_ago=8.0,
            valence_trend=0.05,
        ),
    ]


class FakeSoulManager:
    """Duck-typed SOULManager stand-in."""

    def __init__(
        self,
        evolution_vector: dict[str, float] | None = None,
        evolution_history: list | None = None,
    ) -> None:
        self._evolution_vector = evolution_vector or {}
        self.evolution_history = evolution_history or []

    def get_evolution_vector(self) -> dict[str, float]:
        return dict(self._evolution_vector)


class FakeCouplingMonitor:
    """Duck-typed CouplingMonitor stand-in."""

    def __init__(self, rate_per_hour: float = 1.0, idle_hours: float = 0.0) -> None:
        self.rate_per_hour = rate_per_hour
        self.idle_hours = idle_hours
        self.stress_detector: object | None = None

    def get_formation_rate(self, window_hours: float | None = None) -> dict:
        return {
            "count": int(self.rate_per_hour * 4),
            "rate_per_hour": self.rate_per_hour,
            "idle_hours": self.idle_hours,
            "is_atrophying": self.rate_per_hour < 0.1 and self.idle_hours > 1.0,
            "free_energy_per_coupling": {},
        }


class BrokenMonitor:
    """Monitor whose get_formation_rate raises."""

    def get_formation_rate(self, window_hours: float | None = None) -> dict:
        raise TypeError("monitor offline")


# ==========================================================================
# 3.1 — Dataclasses
# ==========================================================================


class TestDataclasses:
    def test_coupling_signature_defaults(self):
        sig = make_sig(trend=0.0)
        assert sig.valence_trend == 0.0
        assert sig.id == "test_A_W"

    def test_context_defaults(self):
        ctx = Context()
        assert ctx.prediction_error_rate == 0.0
        assert ctx.coupling_formation_rate == 1.0
        assert ctx.requires_immediate_action is False
        assert ctx.requires_long_horizon is False
        assert ctx.previous_leading is None

    def test_motive_shift_auto_timestamp_utc(self):
        shift = MotiveShift(from_motive="a", to_motive="b", reason="r")
        assert shift.timestamp.tzinfo is not None  # UTC-aware (eidos convention)
        assert shift.from_motive == "a" and shift.to_motive == "b"

    def test_leading_motive_result_shape(self):
        sig = make_sig()
        result = LeadingMotiveResult(
            leading=sig, all_scores={"test_A_W": 0.4}, rationale="because"
        )
        assert result.leading is sig
        assert result.shift_event is None
        assert result.all_scores["test_A_W"] == 0.4


# ==========================================================================
# 3.2 — Scoring
# ==========================================================================


class TestScoring:
    def test_base_score(self):
        # 0.8 × 0.5, all multipliers neutral → 0.4
        sig = make_sig(activation=0.8, valence=0.5, ethical_weight=0.0)
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(0.4)

    def test_negative_valence_clamped(self):
        sig = make_sig(valence=-0.5)
        # base uses max(valence, 0.01) → 0.5 × 0.01 = 0.005
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(0.005)

    def test_zero_error_rate_does_not_zero_scores(self):
        # Regression: upstream bug multiplied by raw error_pressure, making
        # every score 0.0 when prediction_error_rate == 0.
        sig = make_sig(activation=0.8, valence=0.5, ethical_weight=0.0)
        score = compute_leading_score(sig, Context(prediction_error_rate=0.0))
        assert score > 0.0

    def test_error_pressure_multiplier(self):
        sig = make_sig(activation=0.8, valence=0.5, ethical_weight=0.0)
        base = compute_leading_score(sig, NEUTRAL)
        pressured = compute_leading_score(sig, Context(prediction_error_rate=0.25))
        # error_pressure = 0.5 → (1 + 0.5) = 1.5
        assert pressured == pytest.approx(base * 1.5)

    def test_ethical_urgency_high(self):
        sig = make_sig(ethical_weight=0.9, last_fired=15.0)
        base = make_sig(ethical_weight=0.9, last_fired=1.0)
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(
            compute_leading_score(base, NEUTRAL) * 2.0
        )

    def test_ethical_urgency_mid(self):
        sig = make_sig(ethical_weight=0.6, last_fired=8.0)
        base = make_sig(ethical_weight=0.6, last_fired=1.0)
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(
            compute_leading_score(base, NEUTRAL) * 1.5
        )

    def test_ethical_urgency_boundaries(self):
        fresh = make_sig(ethical_weight=0.9, last_fired=1.0)
        fresh_score = compute_leading_score(fresh, NEUTRAL)

        # Weight 0.9, idle exactly 12h → NOT > 12 → no 2.0 multiplier, but
        # the mid tier still applies (weight > 0.5 AND idle > 6) → ×1.5
        sig12 = make_sig(ethical_weight=0.9, last_fired=12.0)
        assert compute_leading_score(sig12, NEUTRAL) == pytest.approx(fresh_score * 1.5)

        # Weight 0.6, idle exactly 6h → NOT > 6 → no multiplier at all
        sig6 = make_sig(ethical_weight=0.6, last_fired=6.0)
        assert compute_leading_score(sig6, NEUTRAL) == pytest.approx(fresh_score)

        # Weight 0.6, idle 6.1h → mid tier applies
        sig61 = make_sig(ethical_weight=0.6, last_fired=6.1)
        assert compute_leading_score(sig61, NEUTRAL) == pytest.approx(fresh_score * 1.5)

    def test_atrophy_critical(self):
        sig = make_sig(ethical_weight=0.0)
        score = compute_leading_score(sig, Context(coupling_formation_rate=0.05))
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 3.0)

    def test_atrophy_warning(self):
        sig = make_sig(ethical_weight=0.0)
        score = compute_leading_score(sig, Context(coupling_formation_rate=0.3))
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 1.5)

    def test_atrophy_boundaries(self):
        sig = make_sig(ethical_weight=0.0)
        # Exactly 0.1 → not critical, but warning applies (0.1 < 0.5)
        assert compute_leading_score(
            sig, Context(coupling_formation_rate=0.1)
        ) == pytest.approx(compute_leading_score(sig, NEUTRAL) * 1.5)
        # Exactly 0.5 → no factor
        assert compute_leading_score(
            sig, Context(coupling_formation_rate=0.5)
        ) == pytest.approx(compute_leading_score(sig, NEUTRAL))

    def test_executor_bias_erika(self):
        sig = make_sig(sig_id="adaptive_A_A", ethical_weight=0.0)
        score = compute_leading_score(
            sig, Context(requires_immediate_action=True)
        )
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 1.3)

    def test_executor_bias_tatsuya(self):
        sig = make_sig(sig_id="strategic_A_W", ethical_weight=0.0)
        score = compute_leading_score(sig, Context(requires_long_horizon=True))
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 1.2)

    def test_executor_bias_ethical_penalty(self):
        sig = make_sig(sig_id="ethical_A_O", ethical_weight=0.0)
        score = compute_leading_score(
            sig, Context(requires_immediate_action=True)
        )
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 0.9)

    def test_executor_bias_case_insensitive(self):
        sig = make_sig(sig_id="ADAPTIVE_A_A", ethical_weight=0.0)
        score = compute_leading_score(
            sig, Context(requires_immediate_action=True)
        )
        assert score == pytest.approx(compute_leading_score(sig, NEUTRAL) * 1.3)

    def test_valence_momentum_positive(self):
        sig = make_sig(trend=0.2, ethical_weight=0.0)
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(
            compute_leading_score(make_sig(ethical_weight=0.0), NEUTRAL) * 1.1
        )

    def test_valence_momentum_negative(self):
        sig = make_sig(trend=-0.2, ethical_weight=0.0)
        assert compute_leading_score(sig, NEUTRAL) == pytest.approx(
            compute_leading_score(make_sig(ethical_weight=0.0), NEUTRAL) * 0.9
        )

    def test_all_factors_combine(self):
        sig = make_sig(
            activation=0.5,
            valence=0.4,
            ethical_weight=0.8,
            last_fired=13.0,
            trend=0.1,
        )
        ctx = Context(
            prediction_error_rate=0.1,
            coupling_formation_rate=0.2,
            requires_immediate_action=True,
        )
        expected = (
            (0.5 * 0.4)  # base
            * 2.0  # ethical urgency (weight > 0.7, idle > 12)
            * 1.2  # 1 + error_pressure (0.1 × 2)
            * 1.5  # atrophy warning (formation < 0.5)
            * 1.0  # no executor bias for this id
            * 1.05  # valence momentum
        )
        assert compute_leading_score(sig, ctx) == pytest.approx(expected)


# ==========================================================================
# 3.3 — Hard overrides
# ==========================================================================


class TestHardOverrides:
    def test_ethical_override_fires(self):
        sigs = [
            make_sig("ethical_A_O", ethical_weight=0.8, last_fired=15.0),
            make_sig("strategic_A_W", last_fired=2.0),
        ]
        result = check_hard_overrides(sigs, Context())
        assert result is not None and result.id == "ethical_A_O"

    def test_ethical_override_idle_boundary(self):
        sigs = [make_sig("ethical_A_O", ethical_weight=0.8, last_fired=12.0)]
        assert check_hard_overrides(sigs, Context()) is None

    def test_ethical_override_weight_boundary(self):
        sigs = [make_sig("ethical_A_O", ethical_weight=0.7, last_fired=15.0)]
        assert check_hard_overrides(sigs, Context()) is None

    def test_atrophy_override_fires(self):
        sigs = [make_sig("strategic_A_W"), make_sig("adaptive_A_A")]
        result = check_hard_overrides(sigs, Context(coupling_formation_rate=0.05))
        assert result is not None and result.id == "strategic_A_W"

    def test_atrophy_override_boundary(self):
        sigs = [make_sig("strategic_A_W")]
        # Exactly 0.1 → invariant requires < 0.1
        assert check_hard_overrides(sigs, Context(coupling_formation_rate=0.1)) is None

    def test_ethical_takes_priority_when_both_fire(self):
        sigs = [
            make_sig("ethical_A_O", ethical_weight=0.8, last_fired=15.0),
            make_sig("strategic_A_W"),
        ]
        result = check_hard_overrides(sigs, Context(coupling_formation_rate=0.05))
        assert result is not None and result.id == "ethical_A_O"

    def test_atrophy_without_strategic_returns_none(self):
        sigs = [make_sig("adaptive_A_A")]
        assert check_hard_overrides(sigs, Context(coupling_formation_rate=0.05)) is None

    def test_case_insensitive_ids(self):
        sigs = [make_sig("ETHICAL_A_O", ethical_weight=0.8, last_fired=15.0)]
        assert check_hard_overrides(sigs, Context()) is not None

    def test_no_override_neutral(self):
        sigs = [make_sig("strategic_A_W"), make_sig("ethical_A_O", ethical_weight=0.9)]
        assert check_hard_overrides(sigs, Context()) is None


# ==========================================================================
# 3.7 — Shift detection & rationale generation
# ==========================================================================


class TestShiftDetection:
    def test_empty_raises(self):
        with pytest.raises(ValueError, match="No signatures"):
            select_leading_motive([], Context())

    def test_single_signature(self):
        result = select_leading_motive([make_sig("only_A_W")], Context())
        assert result.leading.id == "only_A_W"
        assert result.rationale == "Only available motive"
        assert result.shift_event is None
        assert set(result.all_scores) == {"only_A_W"}

    def test_shift_detected_when_leading_changes(self):
        sigs = realistic_signatures()
        ctx = Context(
            requires_long_horizon=True,
            previous_leading=sigs[2],  # adaptive_A_A was leading
        )
        result = select_leading_motive(sigs, ctx)
        assert result.leading.id == "strategic_A_W"
        assert result.shift_event is not None
        assert result.shift_event.from_motive == "adaptive_A_A"
        assert result.shift_event.to_motive == "strategic_A_W"

    def test_no_shift_when_same_leading(self):
        sigs = realistic_signatures()
        ctx = Context(previous_leading=sigs[2])  # adaptive_A_A leads neutrally
        result = select_leading_motive(sigs, ctx)
        assert result.leading.id == "adaptive_A_A"
        assert result.shift_event is None

    def test_no_previous_leading_no_shift(self):
        result = select_leading_motive(realistic_signatures(), Context())
        assert result.shift_event is None

    def test_override_shift_reason(self):
        sigs = realistic_signatures()
        sigs[1].last_fired_hours_ago = 15.0  # ethical idle > 12h, weight 0.9
        ctx = Context(previous_leading=sigs[2])
        result = select_leading_motive(sigs, ctx)
        assert result.leading.id == "ethical_A_O"
        assert result.shift_event is not None
        assert "Hard override" in result.shift_event.reason
        assert result.rationale.startswith("HARD OVERRIDE")

    def test_all_scores_present_for_all_signatures(self):
        result = select_leading_motive(realistic_signatures(), Context())
        assert set(result.all_scores) == {
            "strategic_A_W",
            "ethical_A_O",
            "adaptive_A_A",
            "pattern_A_W",
            "exploratory_A_W",
        }
        assert all(score > 0 for score in result.all_scores.values())


class TestRationaleGeneration:
    def test_margin_over_second(self):
        sigs = realistic_signatures()
        scored = sorted(
            ((compute_leading_score(s, NEUTRAL), s) for s in sigs),
            key=lambda p: p[0],
            reverse=True,
        )
        rationale = generate_rationale(scored[0][1], scored, NEUTRAL)
        assert "margin over" in rationale
        assert scored[1][1].id in rationale

    def test_ethical_urgency_part(self):
        sig = make_sig("ethical_A_O", ethical_weight=0.8, last_fired=15.0)
        rationale = generate_rationale(sig, [(1.0, sig)], Context())
        assert "Ethical urgency" in rationale
        assert "multiplier 2.0" in rationale

    def test_atrophy_warning_parts(self):
        sig = make_sig(ethical_weight=0.0)
        warn = generate_rationale(sig, [(1.0, sig)], Context(coupling_formation_rate=0.3))
        assert "Atrophy warning" in warn and "factor 1.5" in warn
        crit = generate_rationale(sig, [(1.0, sig)], Context(coupling_formation_rate=0.05))
        assert "factor 3.0" in crit

    def test_prediction_error_part(self):
        sig = make_sig(ethical_weight=0.0)
        rationale = generate_rationale(
            sig, [(1.0, sig)], Context(prediction_error_rate=0.25)
        )
        assert "Prediction error pressure: 25%" in rationale

    def test_negative_valence_note(self):
        sig = make_sig(valence=-0.5, ethical_weight=0.0)
        rationale = generate_rationale(sig, [(0.1, sig)], Context())
        assert "negative valence" in rationale
        assert "overridden by urgency" in rationale

    def test_shift_reason_components(self):
        sig = make_sig(
            "ethical_A_O", ethical_weight=0.8, last_fired=15.0, trend=0.1
        )
        scored = [(1.0, sig)]
        ctx = Context(
            prediction_error_rate=0.3, coupling_formation_rate=0.3
        )
        reason = compute_shift_reason(scored, ctx)
        assert "formation rate below atrophy threshold" in reason
        assert "high prediction error pressure" in reason
        assert "ethical urgency threshold exceeded" in reason
        assert "improving valence momentum" in reason

    def test_shift_reason_default(self):
        sig = make_sig(ethical_weight=0.0)
        reason = compute_shift_reason([(1.0, sig)], Context())
        assert reason == "contextual rebalancing"


# ==========================================================================
# 3.5 / 3.6 — MotiveHierarchy
# ==========================================================================


class TestMotiveHierarchyLoading:
    def test_loads_without_dependencies(self):
        hierarchy = MotiveHierarchy()
        assert set(hierarchy.signatures) == set(MotiveHierarchy.CANONICAL_SIGNATURES)
        # Neutral baseline profiles applied
        assert hierarchy.signatures["adaptive_A_A"].activation == 0.45
        assert hierarchy.signatures["adaptive_A_A"].valence == 0.2
        assert hierarchy.signatures["ethical_A_O"].ethical_weight == 0.9

    def test_auto_load_false(self):
        hierarchy = MotiveHierarchy(auto_load=False)
        assert hierarchy.signatures == {}
        hierarchy.refresh_signatures()
        assert len(hierarchy.signatures) == 5

    def test_derives_from_evolution_vector(self):
        soul = FakeSoulManager(
            evolution_vector={
                "PRER-1": 0.4,
                "PRER-3": 0.2,
                "PRER-4": 0.1,
                "PRER-7": 0.3,
            }
        )
        hierarchy = MotiveHierarchy(soul_manager=soul)
        strategic = hierarchy.signatures["strategic_A_W"]
        # mean(|0.4|,|0.2|,|0.1|,|0.3|) = 0.25 → ×2 = 0.5 activation
        assert strategic.activation == pytest.approx(0.5)
        assert strategic.valence == pytest.approx(0.25)
        # Signatures without signal fall back to baselines
        assert hierarchy.signatures["pattern_A_W"].activation == 0.3

    def test_prers_profile_is_11_dim_with_bias(self):
        soul = FakeSoulManager(evolution_vector={"PRER-8": 0.5})
        hierarchy = MotiveHierarchy(soul_manager=soul)
        profile = hierarchy.signatures["pattern_A_W"].prers_profile
        assert len(profile) == 11
        assert "PRER-11" in profile
        assert profile["PRER-8"] == pytest.approx(1.0)  # 0.5 + 0.5 bias

    def test_formation_rate_idle_fallback(self):
        monitor = FakeCouplingMonitor(rate_per_hour=0.5, idle_hours=7.0)
        hierarchy = MotiveHierarchy(coupling_monitor=monitor)
        assert hierarchy.signatures["strategic_A_W"].last_fired_hours_ago == 7.0

    def test_stress_detector_last_fired(self):
        monitor = FakeCouplingMonitor(idle_hours=99.0)
        monitor.stress_detector = SimpleNamespace(
            _last_fired={"ethical_A_O": time.time() - 5 * 3600}
        )
        hierarchy = MotiveHierarchy(coupling_monitor=monitor)
        ethical = hierarchy.signatures["ethical_A_O"]
        assert ethical.last_fired_hours_ago == pytest.approx(5.0, abs=0.1)
        # Others fall back to monitor idle
        assert hierarchy.signatures["strategic_A_W"].last_fired_hours_ago == 99.0

    def test_stress_detector_non_dict_ignored(self):
        monitor = FakeCouplingMonitor(idle_hours=3.0)
        monitor.stress_detector = SimpleNamespace(_last_fired="corrupted")
        hierarchy = MotiveHierarchy(coupling_monitor=monitor)
        assert hierarchy.signatures["strategic_A_W"].last_fired_hours_ago == 3.0

    def test_broken_dependencies_fall_back(self):
        hierarchy = MotiveHierarchy(
            soul_manager=object(),  # no get_evolution_vector
            coupling_monitor=BrokenMonitor(),  # raises TypeError
        )
        assert len(hierarchy.signatures) == 5
        assert hierarchy.signatures["strategic_A_W"].last_fired_hours_ago == 0.0

    def test_evolution_history_valence_trend(self):
        history = [
            {"delta_vector": [0.11] * 11},
            {"delta_vector": [0.22] * 11},
        ]
        soul = FakeSoulManager(evolution_vector={f"PRER-{i}": 0.1 for i in range(1, 12)},
                               evolution_history=history)
        hierarchy = MotiveHierarchy(soul_manager=soul)
        strategic = hierarchy.signatures["strategic_A_W"]
        # (4 dims × (0.11 + 0.22)) / (4 dims × 2 entries) / 2 entries = 0.0825
        assert strategic.valence_trend == pytest.approx(0.0825)

    def test_evolution_history_malformed_entries_skipped(self):
        history = [
            "not-a-dict",
            {"delta_vector": [0.2]},  # shorter than strategic dims
            {},  # no delta_vector
        ]
        soul = FakeSoulManager(
            evolution_vector={"PRER-1": 0.3}, evolution_history=history
        )
        hierarchy = MotiveHierarchy(soul_manager=soul)
        # Only index 0 counted: 0.2 / 1 / 3 ≈ 0.0667
        assert hierarchy.signatures["strategic_A_W"].valence_trend == pytest.approx(
            0.2 / 3
        )

    def test_non_numeric_stress_last_fired_falls_back(self):
        monitor = FakeCouplingMonitor(idle_hours=4.0)
        monitor.stress_detector = SimpleNamespace(
            _last_fired={"strategic_A_W": "not-a-number"}
        )
        hierarchy = MotiveHierarchy(coupling_monitor=monitor)
        assert hierarchy.signatures["strategic_A_W"].last_fired_hours_ago == 4.0

    def test_refresh_picks_up_monitor_changes(self):
        monitor = FakeCouplingMonitor(rate_per_hour=1.0, idle_hours=1.0)
        hierarchy = MotiveHierarchy(coupling_monitor=monitor)
        assert hierarchy.signatures["pattern_A_W"].last_fired_hours_ago == 1.0
        monitor.idle_hours = 13.0
        hierarchy.refresh_signatures()
        assert hierarchy.signatures["pattern_A_W"].last_fired_hours_ago == 13.0


class TestMotiveHierarchySelection:
    def test_select_leading_returns_result(self):
        hierarchy = MotiveHierarchy()
        result = hierarchy.select_leading(Context())
        assert isinstance(result, LeadingMotiveResult)
        assert result.leading.id in MotiveHierarchy.CANONICAL_SIGNATURES
        assert result.rationale != ""
        assert set(result.all_scores) == set(MotiveHierarchy.CANONICAL_SIGNATURES)

    def test_previous_leading_tracked_and_injected(self):
        hierarchy = MotiveHierarchy()
        monitor = FakeCouplingMonitor(rate_per_hour=1.0, idle_hours=0.0)
        hierarchy.coupling_monitor = monitor

        first = hierarchy.select_leading(Context())
        assert hierarchy.previous_leading is not None
        assert hierarchy.previous_leading.id == first.leading.id

        # Force a different leader via Tatsuya bias; internal previous_leading
        # must produce a shift event on the next call.
        monitor.idle_hours = 15.0  # ethical override fires
        second = hierarchy.select_leading(Context(requires_long_horizon=True))
        assert second.leading.id == "ethical_A_O"  # ethical checked first
        assert second.shift_event is not None
        assert second.shift_event.from_motive == first.leading.id

    def test_caller_previous_leading_respected(self):
        hierarchy = MotiveHierarchy()
        stale = make_sig("pattern_A_W")
        ctx = Context(previous_leading=stale)
        result = hierarchy.select_leading(ctx)
        # Caller's context object is not mutated (replace() is used internally)
        assert ctx.previous_leading is stale
        assert result.shift_event is None or result.shift_event.from_motive == stale.id


class TestMotiveHierarchyReconfigure:
    def test_dict_error_adjusts_valence_trends(self):
        hierarchy = MotiveHierarchy()
        before = {sid: s.valence_trend for sid, s in hierarchy.signatures.items()}
        hierarchy.reconfigure_on_error({"source": "A_O", "magnitude": 1.0})
        ethical = hierarchy.signatures["ethical_A_O"]
        assert ethical.valence_trend == pytest.approx(before["ethical_A_O"] - 0.15)
        # Unaffected signatures untouched
        assert hierarchy.signatures["strategic_A_W"].valence_trend == pytest.approx(
            before["strategic_A_W"]
        )
        assert hierarchy.last_reconfiguration is not None
        assert hierarchy.last_reconfiguration["error_source"] == "A_O"

    def test_object_error_supported(self):
        hierarchy = MotiveHierarchy()
        err = SimpleNamespace(source="A_W", magnitude=0.5, coupling_type="world")
        hierarchy.reconfigure_on_error(err)
        for sig_id in ("strategic_A_W", "pattern_A_W", "exploratory_A_W"):
            assert hierarchy.signatures[sig_id].valence_trend == pytest.approx(-0.05)
        assert hierarchy.last_reconfiguration["coupling_type"] == "world"

    def test_adjustments_persist_across_refresh(self):
        hierarchy = MotiveHierarchy()
        hierarchy.reconfigure_on_error({"source": "A_O", "magnitude": 0.5})
        expected = hierarchy.signatures["ethical_A_O"].valence_trend
        hierarchy.refresh_signatures()
        assert hierarchy.signatures["ethical_A_O"].valence_trend == pytest.approx(
            expected
        )

    def test_trend_clamped(self):
        hierarchy = MotiveHierarchy()
        hierarchy.reconfigure_on_error({"source": "A_O", "magnitude": 100.0})
        assert hierarchy.signatures["ethical_A_O"].valence_trend >= -0.5

    def test_unknown_source_no_adjustment_but_logged(self):
        hierarchy = MotiveHierarchy()
        # A_A source adjusts ALL signatures per Phase 3.6 requirements
        before_all = {sig_id: sig.valence_trend for sig_id, sig in hierarchy.signatures.items()}
        hierarchy.reconfigure_on_error({"source": "A_A", "magnitude": 1.0})
        # All signatures should have valence_trend decreased by 0.05
        for sig_id, sig in hierarchy.signatures.items():
            expected = before_all[sig_id] - 0.05
            assert sig.valence_trend == pytest.approx(expected), (
                f"{sig_id}: got {sig.valence_trend}, expected {expected}"
            )
        assert hierarchy.last_reconfiguration["error_source"] == "A_A"
        # Unknown source: no adjustments but still logged
        before_mystery = {sig_id: sig.valence_trend for sig_id, sig in hierarchy.signatures.items()}
        hierarchy.reconfigure_on_error({"source": "MYSTERY", "magnitude": 2.0})
        for sig_id, sig in hierarchy.signatures.items():
            assert sig.valence_trend == pytest.approx(before_mystery[sig_id]), (
                f"{sig_id} should not change for unknown source"
            )
        assert hierarchy.last_reconfiguration["error_source"] == "MYSTERY"
        assert len(hierarchy._reconfiguration_log) == 2

    def test_missing_magnitude_defaults_zero(self):
        hierarchy = MotiveHierarchy()
        before = hierarchy.signatures["ethical_A_O"].valence_trend
        hierarchy.reconfigure_on_error({"source": "A_O"})
        assert hierarchy.signatures["ethical_A_O"].valence_trend == pytest.approx(before)

    def test_log_capped_at_100(self):
        hierarchy = MotiveHierarchy()
        for _ in range(105):
            hierarchy.reconfigure_on_error({"source": "A_A", "magnitude": 0.01})
        assert len(hierarchy._reconfiguration_log) == 100


class TestDefensiveBranches:
    def test_unknown_signature_ids(self):
        soul = FakeSoulManager(evolution_history=[{"delta_vector": [0.1] * 11}])
        hierarchy = MotiveHierarchy(soul_manager=soul)
        assert hierarchy._compute_activation("unknown_X_Y", {}) == 0.5
        assert hierarchy._compute_valence("unknown_X_Y", {}) == 0.0
        assert hierarchy._compute_valence_trend("unknown_X_Y") == 0.0
        assert hierarchy._has_signal("unknown_X_Y", {"PRER-1": 0.5}) is False

    def test_reconfigure_with_empty_hierarchy(self):
        hierarchy = MotiveHierarchy(auto_load=False)
        hierarchy.reconfigure_on_error({"source": "A_O", "magnitude": 0.5})
        assert hierarchy.signatures == {}
        assert hierarchy.last_reconfiguration is not None
        assert hierarchy.last_reconfiguration["error_source"] == "A_O"


class TestMotiveHierarchyStateAndFactory:
    def test_hierarchy_state_export(self):
        hierarchy = MotiveHierarchy()
        hierarchy.reconfigure_on_error({"source": "A_A", "magnitude": 0.1})
        state = hierarchy.get_hierarchy_state()
        assert set(state["signatures"]) == set(MotiveHierarchy.CANONICAL_SIGNATURES)
        sig_state = state["signatures"]["adaptive_A_A"]
        assert {"id", "activation", "valence", "ethical_weight", "prers_profile",
                "stress_triggers", "last_fired_hours_ago", "valence_trend"} <= set(
            sig_state
        )
        assert state["previous_leading"] is None
        assert hierarchy.last_reconfiguration is not None
        assert hierarchy.last_reconfiguration["error_source"] == "A_A"
        assert state["last_reconfiguration"] is not None
        assert state["last_reconfiguration"]["error_source"] == "A_A"
        assert state["canonical_signatures"] == MotiveHierarchy.CANONICAL_SIGNATURES

    def test_factory_creates_hierarchy(self):
        hierarchy = create_motive_hierarchy(FakeSoulManager(), FakeCouplingMonitor())
        assert isinstance(hierarchy, MotiveHierarchy)
        assert len(hierarchy.signatures) == 5

    def test_factory_defaults(self):
        hierarchy = create_motive_hierarchy()
        assert isinstance(hierarchy, MotiveHierarchy)
        assert hierarchy.soul_manager is None


# ==========================================================================
# 3.8 — Integration: select_leading with realistic signatures + context
# ==========================================================================


class TestIntegrationSelectLeading:
    def test_neutral_context_adaptive_leads(self):
        sigs = realistic_signatures()
        result = select_leading_motive(sigs, Context())
        # adaptive_A_A: 0.7 × 0.4 × 1.05 momentum = 0.294 (highest)
        assert result.leading.id == "adaptive_A_A"
        assert result.all_scores["adaptive_A_A"] == pytest.approx(0.294)
        assert all(score > 0 for score in result.all_scores.values())
        assert "margin over" in result.rationale

    def test_erika_immediate_action_bias(self):
        sigs = realistic_signatures()
        ctx = Context(requires_immediate_action=True)
        result = select_leading_motive(sigs, ctx)
        # adaptive_A_A × 1.3 = 0.3822; ethical_A_O × 0.9 penalized
        assert result.leading.id == "adaptive_A_A"
        assert result.all_scores["adaptive_A_A"] == pytest.approx(0.294 * 1.3)
        assert result.all_scores["ethical_A_O"] == pytest.approx(0.10 * 0.9)

    def test_tatsuya_long_horizon_bias(self):
        sigs = realistic_signatures()
        ctx = Context(requires_long_horizon=True)
        result = select_leading_motive(sigs, ctx)
        # strategic_A_W: 0.9 × 0.3 × 1.2 = 0.324 > adaptive 0.294
        assert result.leading.id == "strategic_A_W"
        assert result.all_scores["strategic_A_W"] == pytest.approx(0.324)

    def test_atrophic_topology_hard_override(self):
        sigs = realistic_signatures()
        ctx = Context(coupling_formation_rate=0.05)
        result = select_leading_motive(sigs, ctx)
        assert result.leading.id == "strategic_A_W"
        assert result.rationale.startswith("HARD OVERRIDE")
        # Scores still computed for transparency
        assert len(result.all_scores) == 5

    def test_miyuki_idle_hard_override(self):
        sigs = realistic_signatures()
        sigs[1].last_fired_hours_ago = 15.0  # ethical_A_O idle > 12h
        result = select_leading_motive(sigs, Context())
        assert result.leading.id == "ethical_A_O"
        assert result.rationale.startswith("HARD OVERRIDE")

    def test_shift_sequence_across_selections(self):
        sigs = realistic_signatures()
        adaptive = sigs[2]

        first = select_leading_motive(sigs, Context())
        assert first.leading.id == "adaptive_A_A"
        assert first.shift_event is None

        second = select_leading_motive(
            sigs, Context(requires_long_horizon=True, previous_leading=adaptive)
        )
        assert second.leading.id == "strategic_A_W"
        assert second.shift_event is not None
        assert second.shift_event.from_motive == "adaptive_A_A"
        assert second.shift_event.to_motive == "strategic_A_W"
        assert second.shift_event.reason != ""

    def test_high_prediction_error_scales_scores(self):
        sigs = realistic_signatures()
        neutral = select_leading_motive(sigs, Context())
        pressured = select_leading_motive(sigs, Context(prediction_error_rate=0.4))
        # error_pressure = 0.8 → every score × 1.8, ranking preserved
        for sig_id, score in neutral.all_scores.items():
            assert pressured.all_scores[sig_id] == pytest.approx(score * 1.8)
        assert pressured.leading.id == neutral.leading.id

    def test_hierarchy_end_to_end(self):
        soul = FakeSoulManager(
            evolution_vector={f"PRER-{i}": 0.25 for i in range(1, 12)}
        )
        monitor = FakeCouplingMonitor(rate_per_hour=0.8, idle_hours=2.0)
        hierarchy = create_motive_hierarchy(soul, monitor)

        result = hierarchy.select_leading(Context(requires_immediate_action=True))
        assert isinstance(result, LeadingMotiveResult)
        assert result.leading.id in MotiveHierarchy.CANONICAL_SIGNATURES

        # Reconfigure after a prediction error; subsequent selection must
        # reflect the adjusted valence trends.
        hierarchy.reconfigure_on_error(
            {"source": "A_O", "magnitude": 1.0, "coupling_type": "ethical"}
        )
        # Ethical trend: 0.0 baseline − 0.15 × 1.0 magnitude
        assert hierarchy.signatures["ethical_A_O"].valence_trend == pytest.approx(-0.15)
        after = hierarchy.select_leading(Context(requires_immediate_action=True))
        assert after.leading.id in result.all_scores
        # Adjustment survives the refresh inside select_leading
        assert hierarchy.signatures["ethical_A_O"].valence_trend == pytest.approx(-0.15)
