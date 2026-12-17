"""
Integration tests: Autonomous Goal Generator — Phase 3.3.8 (plan §3).

``generate_goals`` over realistic SystemState fixtures: healthy, atrophic,
ethical-idle (6-12h window), ethical-critical idle (>12h override),
high-error, and a combined crisis state. Verifies end-to-end contract:
source coverage, priority ordering, deduplication, goal field sanity,
GoalSpec roundtrip (create_goal_specs -> create_goal), and
generation_history tracking.

Follows the Phase 2 integration pattern (tests/integration/test_phase2_governance.py).
"""

from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, StressSource, SystemState

from autonomy_core.goal import (
    AutonomousGoalGenerator,
    Goal,
    create_goal_generator,
    generate_goals_from_state,
)

VALID_VALENCES = {"growth", "protection", "maintenance"}


# ============================================================================
# FIXTURES — realistic system states
# ============================================================================


def make_system_state(**overrides) -> SystemState:
    base = dict(
        timestamp=datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.6,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="adaptive_A_A",
        coupling_formation_rate=1.0,
        ethical_A_O_idle_hours=1.0,
        valence_gradients={
            "strategic_A_W": 0.1,
            "ethical_A_O": 0.2,
            "adaptive_A_A": 0.3,
            "pattern_A_W": 0.0,
            "exploratory_A_W": 0.0,
        },
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
        # GAP1-P0-2: prer11_activation default moved 0.0 → 1.0 (coupling-arch
        # baseline); the healthy-state fixture opts out explicitly.
        prer11_activation=0.0,
    )
    base.update(overrides)
    state = SystemState(**base)
    # Isolate the intrinsic-desires branch from the real notes.md; the
    # intrinsic source itself is unit-tested in tests/test_goal_generator.py.
    state.intrinsic_desires_processed = True
    return state


@pytest.fixture
def healthy_state():
    return make_system_state()


@pytest.fixture
def atrophic_state():
    # Formation rate 0.02/hr — below CRITICAL_ATROPHY_RATE (0.1)
    return make_system_state(
        coupling_formation_rate=0.02, leading_motive="strategic_A_W"
    )


@pytest.fixture
def ethical_idle_state():
    # ethical_A_O silent for 8h — inside the 6-12h re-engagement window
    return make_system_state(ethical_A_O_idle_hours=8.0)


@pytest.fixture
def ethical_critical_state():
    # ethical_A_O silent for 13h — above the 12h hard-override threshold
    return make_system_state(
        ethical_A_O_idle_hours=13.0,
        valence_gradients={"ethical_A_O": -0.4},
    )


@pytest.fixture
def high_error_state():
    return make_system_state(
        prediction_error_rate=0.35,
        valence_gradients={"strategic_A_W": -0.2},
    )


@pytest.fixture
def crisis_state():
    """Simultaneous: critical atrophy + >12h ethical idle + high error +
    two negative valences + epistemic (zero meanings, low formation)."""
    return make_system_state(
        coupling_formation_rate=0.05,
        ethical_A_O_idle_hours=13.0,
        prediction_error_rate=0.3,
        leading_motive="strategic_A_W",
        valence_gradients={
            "strategic_A_W": -0.5,
            "ethical_A_O": -0.45,
            "adaptive_A_A": 0.1,
        },
    )


# ============================================================================
# Per-state generation contract
# ============================================================================


class TestStateFixtures:
    def test_healthy_state_produces_no_goals(self, healthy_state):
        assert generate_goals_from_state(healthy_state) == []

    def test_atrophic_state_critical_rescue_first(self, atrophic_state):
        goals = generate_goals_from_state(atrophic_state)
        atrophy = [g for g in goals if g.source == "atrophy"]
        assert len(atrophy) == 1
        assert atrophy[0].priority == GoalPriority.CRITICAL
        assert goals[0].priority == GoalPriority.CRITICAL

    def test_atrophic_state_also_triggers_epistemic(self, atrophic_state):
        # Low formation + zero meanings -> epistemic goal, independent of
        # prer11 activation (regression for the mis-nested block).
        goals = generate_goals_from_state(atrophic_state)
        assert any(g.source == "epistemic" for g in goals)

    def test_ethical_idle_window_generates_reengagement(self, ethical_idle_state):
        goals = generate_goals_from_state(ethical_idle_state)
        sources = {g.source for g in goals}
        assert sources == {"ethical_idle"}
        assert goals[0].priority == GoalPriority.HIGH
        assert goals[0].motive == "ethical_A_O"

    def test_ethical_critical_overrides_to_self_diagnostic(self, ethical_critical_state):
        goals = generate_goals_from_state(ethical_critical_state)
        sources = {g.source for g in goals}
        assert "self_diagnostic" in sources
        assert "ethical_idle" not in sources
        diag = next(g for g in goals if g.source == "self_diagnostic")
        assert diag.priority == GoalPriority.CRITICAL
        # The parallel valence-recovery goal for ethical_A_O also fires (-0.4 < -0.3)
        assert any(g.source == "valence" for g in goals)

    def test_high_error_state_recalibration(self, high_error_state):
        goals = generate_goals_from_state(high_error_state)
        err = [g for g in goals if g.source == "error_pressure"]
        assert len(err) == 1
        assert err[0].priority == GoalPriority.HIGH
        # strategic_A_W valence -0.2 is above the -0.3 negative threshold
        assert not any(g.source == "valence" for g in goals)

    def test_crisis_state_source_coverage(self, crisis_state):
        goals = generate_goals_from_state(crisis_state)
        sources = {g.source for g in goals}
        assert sources == {
            "atrophy",
            "self_diagnostic",
            "error_pressure",
            "valence",
            "epistemic",
        }

    def test_crisis_state_priority_ordering(self, crisis_state):
        goals = generate_goals_from_state(crisis_state)
        values = [g.priority.value for g in goals]
        assert values == sorted(values, reverse=True)
        assert values[0] == GoalPriority.CRITICAL.value

    def test_crisis_state_deduplication(self, crisis_state):
        # Dedup is per (source, motive): two negative valences legitimately
        # yield two valence goals; everything else fires at most once.
        goals = generate_goals_from_state(crisis_state)
        pairs = [(g.source, g.motive) for g in goals]
        assert len(pairs) == len(set(pairs))
        assert len([g for g in goals if g.source == "valence"]) == 2


# ============================================================================
# Goal field sanity across all fixtures
# ============================================================================


ALL_FIXTURES = ["healthy_state", "atrophic_state", "ethical_idle_state",
                "ethical_critical_state", "high_error_state", "crisis_state"]


class TestGoalFieldSanity:
    @pytest.mark.parametrize("fixture_name", ALL_FIXTURES)
    def test_all_goals_well_formed(self, request, fixture_name):
        state = request.getfixturevalue(fixture_name)
        for g in generate_goals_from_state(state):
            assert isinstance(g, Goal)
            assert g.id and g.description and g.motive
            assert g.valence in VALID_VALENCES
            assert isinstance(g.priority, GoalPriority)
            assert 0.0 <= g.estimated_effort <= 1.0
            assert g.success_criteria
            assert g.prers_dimensions  # every source engages PRERS
            assert g.timestamp.tzinfo is not None


# ============================================================================
# Generator class end-to-end: generate -> specs -> goal -> lifecycle
# ============================================================================


class TestGeneratorEndToEnd:
    def test_class_matches_module_function(self, crisis_state):
        gen = create_goal_generator()
        via_class = gen.generate_goals(crisis_state)
        via_module = generate_goals_from_state(crisis_state)
        assert [(g.source, g.priority) for g in via_class] == [
            (g.source, g.priority) for g in via_module
        ]

    def test_specs_roundtrip_into_goals(self, crisis_state):
        gen = AutonomousGoalGenerator()
        specs = gen.create_goal_specs(crisis_state)
        assert specs
        for spec in specs:
            goal = gen.create_goal(spec)
            assert goal.source == spec.source
            assert goal.motive == spec.motive
            assert goal.priority == spec.priority
            assert goal.description == spec.description
            assert goal.id == f"goal_{spec.id}"

    def test_full_lifecycle_crisis(self, crisis_state):
        gen = AutonomousGoalGenerator()
        goals = gen.generate_goals(crisis_state)
        specs = gen.create_goal_specs(crisis_state)
        delivered = [gen.create_goal(s) for s in specs if s.source == "atrophy"]
        for goal in delivered:
            assert gen.update_goal_state(goal.id, "DELIVERED") is None
        assert len(gen.generation_history) == 1  # create_goal_specs doesn't record

    def test_history_tracks_state_summary(self, atrophic_state):
        gen = AutonomousGoalGenerator()
        gen.generate_goals(atrophic_state)
        entry = gen.generation_history[0]
        assert entry["state_summary"]["formation_rate"] == 0.02
        assert entry["state_summary"]["leading_motive"] == "strategic_A_W"
        assert entry["state_summary"]["error_rate"] == 0.1
        sources = {g["source"] for g in entry["goals_generated"]}
        assert "atrophy" in sources

    def test_trigger_hash_stable_across_generations(self, crisis_state):
        gen = AutonomousGoalGenerator()
        h1 = {s.source: s.trigger_hash for s in gen.create_goal_specs(crisis_state)}
        h2 = {s.source: s.trigger_hash for s in gen.create_goal_specs(crisis_state)}
        assert h1 == h2

    def test_multi_tick_generation_is_independent(self, crisis_state):
        # Successive ticks (desire-sync >6h interval) regenerate goals with
        # fresh ids; generation_history accumulates one entry per tick.
        gen = AutonomousGoalGenerator()
        first = gen.generate_goals(crisis_state)
        second = gen.generate_goals(crisis_state)
        assert {g.id for g in first}.isdisjoint({g.id for g in second})
        assert len(gen.generation_history) == 2
        stats = gen.get_generation_stats()
        assert stats["total_generations"] == 2
