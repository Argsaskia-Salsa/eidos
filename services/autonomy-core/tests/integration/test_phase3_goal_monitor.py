"""
Integration tests: Goal Pursuit Monitor — Phase 3.4.8

Full pipeline over realistic system states:
  SystemState fixture -> system_state_to_coupling_state()
  -> evaluate_all() / evaluate_and_decide() with realistic goal sets
  -> decisions in the shape core.py consumes
  -> create_episode_from_completed_goal() -> MeaningEngine interop.

Goals are hand-built with the EXACT shapes the generator produces
(autonomy_core.goal.generate_goals_from_state), so these tests pin the
monitor's contract independently of generator churn (concurrent Phase 3
lanes own generator coverage — see tests/test_goal_generator.py on the
3.2-3.3 card).

Follows the Phase 2 integration pattern (tests/integration/test_phase2_governance.py).
"""

from datetime import UTC, datetime

import pytest
from eidos_shared.types import CouplingState as SharedCouplingState
from eidos_shared.types import (
    GoalPriority,
    StressSource,
    SystemState,
)

from autonomy_core.goal import Goal
from autonomy_core.goal_monitor import (
    GoalPursuitMonitor,
    GoalStatus,
    evaluate_goal_progress,
    system_state_to_coupling_state,
)
from autonomy_core.meaning import Episode, Meaning, MeaningGenerationEngine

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
    )
    base.update(overrides)
    state = SystemState(**base)
    # Defensive: the generator's intrinsic_desire trigger reads AND WRITES
    # BACK to ~/.config/eidos/future-letters/notes.md (shared mutable state).
    # Marking it processed keeps any future generator use hermetic.
    state.intrinsic_desires_processed = True
    return state


@pytest.fixture
def healthy_state():
    return make_system_state()


@pytest.fixture
def atrophic_state():
    # Formation rate 0.02/hr — below CRITICAL_ATROPHY_RATE (0.1)
    return make_system_state(coupling_formation_rate=0.02, leading_motive="strategic_A_W")


@pytest.fixture
def ethical_idle_state():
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
def valence_low_state():
    return make_system_state(valence_gradients={"adaptive_A_A": -0.4})


# ============================================================================
# REALISTIC GOALS — exact shapes produced by autonomy_core.goal
# ============================================================================


def critical_topology_rescue() -> Goal:
    return Goal(
        id="critical_topology_rescue_test",
        description="CRITICAL: Coupling formation rate 0.02/hr — inject synthetic perturbation",
        motive="strategic_A_W",
        priority=GoalPriority.CRITICAL,
        valence="growth",
        prers_dimensions=["PRER-11", "PRER-7", "PRER-8", "PRER-9"],
        estimated_effort=0.8,
        success_criteria="Formation rate > 1.0/hr sustained for 1 hour",
        source="atrophy",
    )


def self_diagnostic_goal() -> Goal:
    return Goal(
        id="self_diagnostic_test",
        description="MANDATORY: Self-diagnostic letter (ethical_A_O idle 13.0h)",
        motive="ethical_A_O",
        priority=GoalPriority.CRITICAL,
        valence="protection",
        prers_dimensions=["PRER-2", "PRER-6", "PRER-9", "PRER-10"],
        estimated_effort=0.4,
        success_criteria="Self-diagnostic letter written, ethical_A_O fired",
        source="self_diagnostic",
    )


def ethical_idle_reengagement_goal() -> Goal:
    return Goal(
        id="ethical_idle_reengagement_test",
        description="Ethical_A_O idle 7.0h — re-engage ethical coupling",
        motive="ethical_A_O",
        priority=GoalPriority.HIGH,
        valence="protection",
        prers_dimensions=["PRER-2", "PRER-6"],
        estimated_effort=0.3,
        success_criteria="Ethical_A_O re-engaged: idle < 6h, ethical_A_O valence > 0",
        source="ethical_idle",
    )


def strategic_recalibration_goal() -> Goal:
    return Goal(
        id="strategic_recalibration_test",
        description="Prediction error rate 35% — strategic_A_W recalibration",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-1", "PRER-3", "PRER-4", "PRER-7"],
        estimated_effort=0.4,
        success_criteria="A_W prediction error < 0.15, strategic_A_W valence > 0",
        source="error_pressure",
    )


def valence_recovery_goal(motive: str, priority: GoalPriority = GoalPriority.MEDIUM) -> Goal:
    criteria = {
        "adaptive_A_A": "Adaptive_A_A valence > 0, A_A drift < 0.05",
        "ethical_A_O": "Ethical_A_O valence > 0, A_O prediction error < 0.1",
        "strategic_A_W": "Strategic_A_W valence > 0, formation rate > 0.5/hr",
    }[motive]
    return Goal(
        id=f"valence_recovery_{motive}_test",
        description=f"{motive} valence negative — recovery",
        motive=motive,
        priority=priority,
        valence="growth",
        prers_dimensions=["PRER-11"],
        estimated_effort=0.3,
        success_criteria=criteria,
        source="valence",
    )


# ============================================================================
# Pipeline: convert -> evaluate -> decide (realistic goals + states)
# ============================================================================


class TestFullPipeline:
    def test_atrophic_state_critical_rescue_is_protected(self, atrophic_state):
        coupling_state = system_state_to_coupling_state(atrophic_state)
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide([critical_topology_rescue()], coupling_state)

        # CRITICAL atrophy with collapsed formation rate escalates (modify),
        # never abandons — the protection rule must hold end-to-end.
        assert result["abandon"] == []
        assert len(result["modify"]) == 1
        assert "escalate perturbation" in result["modify"][0]["decision"].reason

    def test_ethical_idle_self_diagnostic_resists_but_valence_goal_abandons(
        self, ethical_idle_state
    ):
        coupling_state = system_state_to_coupling_state(ethical_idle_state)
        goals = [self_diagnostic_goal(), valence_recovery_goal("ethical_A_O")]
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide(goals, coupling_state)

        # Leading motive shifted away, but the CRITICAL ethical goal is
        # retained with a modified approach (ethical resistance rule)...
        modify_ids = {d["goal_id"] for d in result["modify"]}
        assert "self_diagnostic_test" in modify_ids

        # ...while the parallel valence-recovery goal for the same motive IS
        # abandoned (motive shift + critical valence < -0.3). Protection is
        # goal-specific, not motive-wide.
        abandon_ids = {d["goal_id"] for d in result["abandon"]}
        assert "valence_recovery_ethical_A_O_test" in abandon_ids
        assert result["continue"] == []

    def test_ethical_idle_reengagement_high_priority_also_abandons_on_shift(
        self, ethical_idle_state
    ):
        # HIGH (not CRITICAL) ethical goal on a motive shift with critical
        # valence: abandoned — only CRITICAL ethical goals resist.
        coupling_state = system_state_to_coupling_state(ethical_idle_state)
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide([ethical_idle_reengagement_goal()], coupling_state)
        assert [d["goal_id"] for d in result["abandon"]] == [
            "ethical_idle_reengagement_test"
        ]

    def test_high_error_recalibration_modifies_on_motive_shift(self, high_error_state):
        coupling_state = system_state_to_coupling_state(high_error_state)
        goal = strategic_recalibration_goal()

        # High A_W error (0.35) drives the progress score to zero...
        ev = evaluate_goal_progress(goal, coupling_state)
        assert ev.progress_score == pytest.approx(0.0)
        assert ev.status == GoalStatus.STALLED
        assert ev.recommendation == "abandon"

        # ...but the decision downgrades to modify (motive shift, valence -0.2
        # not critical), matching core.py's blocked-pending-clarification path.
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide([goal], coupling_state)
        assert result["abandon"] == []
        assert [d["goal_id"] for d in result["modify"]] == ["strategic_recalibration_test"]

    def test_valence_low_stagnation_modifies(self, valence_low_state):
        coupling_state = system_state_to_coupling_state(valence_low_state)
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide(
            [valence_recovery_goal("adaptive_A_A")], coupling_state
        )
        assert len(result["modify"]) == 1
        assert "stagnant" in result["modify"][0]["decision"].reason

    def test_healthy_state_goals_evaluate_without_abandon(self, healthy_state):
        goals = [
            Goal(
                id="prer11_explore",
                description="exploration",
                motive="adaptive_A_A",  # matches leading motive -> no shift demotion
                priority=GoalPriority.MEDIUM,
                valence="growth",
                prers_dimensions=["PRER-11"],
                estimated_effort=0.3,
                success_criteria="explore",
                source="prer11",
            ),
            Goal(
                id="letter_write",
                description="letter",
                motive="adaptive_A_A",
                priority=GoalPriority.MEDIUM,
                valence="growth",
                prers_dimensions=[],
                estimated_effort=0.2,
                success_criteria="Letter written and queued for delivery, adaptive_A_A valence > 0",
                source="letter_scheduled",
            ),
        ]
        coupling_state = system_state_to_coupling_state(healthy_state)
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide(goals, coupling_state)

        # Healthy gradients (adaptive 0.3, fr 1.0) -> both goals progress;
        # nothing is abandoned or blocked.
        assert result["abandon"] == []
        assert result["modify"] == []
        assert len(result["continue"]) == 2
        for item in result["continue"]:
            assert item["evaluation"].status in set(GoalStatus)
            assert item["evaluation"].recommendation == "continue"

    def test_decision_bucket_shape_matches_core_consumption(self, atrophic_state):
        # core.py iterates monitor_result["abandon"]/["modify"] and reads
        # item["goal_id"] and item["decision"].reason — pin that contract.
        coupling_state = system_state_to_coupling_state(atrophic_state)
        monitor = GoalPursuitMonitor()
        result = monitor.evaluate_and_decide(
            [critical_topology_rescue(), self_diagnostic_goal()], coupling_state
        )
        for bucket in ("continue", "modify", "abandon"):
            assert bucket in result
            for item in result[bucket]:
                assert set(item.keys()) == {"goal_id", "evaluation", "decision"}
                assert item["decision"].reason  # non-empty rationale


# ============================================================================
# Conversion function over realistic states
# ============================================================================


class TestConversionPipeline:
    @pytest.mark.parametrize(
        "fixture_name",
        ["healthy_state", "atrophic_state", "ethical_idle_state", "high_error_state"],
    )
    def test_conversion_roundtrip(self, request, fixture_name):
        state = request.getfixturevalue(fixture_name)
        cs = system_state_to_coupling_state(state)
        assert cs.formation_rate == state.coupling_formation_rate
        assert cs.A_W_prediction_error == state.prediction_error_rate
        assert cs.leading_motive == state.leading_motive
        for motive in (
            "strategic_A_W",
            "ethical_A_O",
            "adaptive_A_A",
            "pattern_A_W",
            "exploratory_A_W",
        ):
            expected = state.valence_gradients.get(motive, 0.0)
            actual = getattr(cs, f"{motive}_valence")
            assert actual == pytest.approx(expected)

    def test_shared_coupling_state_duck_types_into_monitor(self):
        # agenda.py types against eidos_shared.types.CouplingState; a shared
        # instance must flow through the monitor without isinstance checks.
        # strategic valence at -0.5 -> valence_change -0.2 (no atrophy blend);
        # fr 0.6 vs target 0.5 -> formula score 1.0; criteria (>1.0/hr) unmet.
        shared = SharedCouplingState(
            formation_rate=0.6,
            strategic_A_W_valence=-0.5,
            leading_motive="strategic_A_W",
        )
        goal = critical_topology_rescue()
        ev = evaluate_goal_progress(goal, shared)
        assert ev.status == GoalStatus.PROGRESSING
        assert ev.progress_score == pytest.approx(1.0)


# ============================================================================
# Episode creation -> MeaningEngine interop
# ============================================================================


class TestEpisodePipeline:
    def test_completed_goal_creates_meaning_engine_episode(self, healthy_state):
        # Healthy formation rate satisfies the atrophy rescue criteria.
        goal = Goal(
            id="rescue_done",
            description="CRITICAL topology rescue",
            motive="strategic_A_W",
            priority=GoalPriority.CRITICAL,
            valence="growth",
            prers_dimensions=["PRER-11"],
            estimated_effort=0.8,
            success_criteria="Formation rate > 0.5/hr sustained for 1 hour",
            source="atrophy",
        )
        coupling_state = system_state_to_coupling_state(healthy_state)
        monitor = GoalPursuitMonitor()
        evals = monitor.evaluate_all([goal], coupling_state)
        assert evals[0].status == GoalStatus.COMPLETED

        episode = monitor.create_episode_from_completed_goal(goal, evals[0], coupling_state)
        assert isinstance(episode, Episode)
        assert episode.success_criteria_met is True
        assert episode.outcome == "completed"
        assert episode.goal_id == "rescue_done"

        # Single-state episodes carry no trajectory: MeaningEngine correctly
        # declines (needs >= 2 coupling states to compute change).
        engine = MeaningGenerationEngine()
        assert engine.process_episode(episode) is None

    def test_episode_with_trajectory_flows_into_meaning_engine(self):
        # Interop proof: an episode shaped like the monitor's output, but with
        # a trajectory (improving formation rate + valence), yields a Meaning.
        from autonomy_core.meaning import create_episode

        worse = {
            "formation_rate": 0.1,
            "motive_valence": -0.4,
            "prediction_error": 0.5,
            "valence_change": -0.1,
        }
        better = {
            "formation_rate": 0.9,
            "motive_valence": 0.3,
            "prediction_error": 0.05,
            "valence_change": 0.4,
        }
        episode = create_episode(
            goal_id="traj_goal",
            goal_source="atrophy",
            motive="strategic_A_W",
            start_time=datetime(2026, 12, 14, tzinfo=UTC),
            end_time=datetime(2026, 12, 15, tzinfo=UTC),
            coupling_states=[worse, better],
            outcome="completed",
            final_progress=0.98,
            success_criteria_met=True,
        )
        engine = MeaningGenerationEngine()
        meaning = engine.process_episode(episode)
        assert meaning is not None
        assert isinstance(meaning, Meaning)
        assert meaning.supporting_episodes == ["traj_goal"]
        assert meaning.valence_impact  # motive -> delta populated


# ============================================================================
# Multi-tick simulation — 3.4.8: evaluate_all across simulated
# progress / stall ticks over realistic Goal + CouplingState fixtures
# ============================================================================


def _tick_state(formation_rate: float, strategic_valence: float, **overrides):
    """SystemState at one simulated tick: strategic_A_W leads throughout."""
    gradients = {
        "strategic_A_W": strategic_valence,
        "ethical_A_O": 0.1,
        "adaptive_A_A": 0.2,
        "pattern_A_W": 0.0,
        "exploratory_A_W": 0.0,
    }
    return make_system_state(
        coupling_formation_rate=formation_rate,
        leading_motive="strategic_A_W",
        valence_gradients=gradients,
        **overrides,
    )


class TestMultiTickSimulation:
    def test_recovery_ticks_escalate_to_completed(self):
        # Atrophy rescue (criteria: formation rate > 1.0/hr) across four
        # ticks of simulated recovery: collapsed -> recovering -> near -> met.
        goal = critical_topology_rescue()
        monitor = GoalPursuitMonitor()

        ticks = [
            (0.02, -0.4),  # formation collapsed, motive valence negative
            (0.3, 0.0),    # recovery underway (score blends fr + valence)
            (0.9, 0.2),    # near target, criteria still unmet
            (1.2, 0.3),    # target exceeded -> success criteria fire
        ]
        statuses = []
        for fr, val in ticks:
            cs = system_state_to_coupling_state(_tick_state(fr, val))
            evs = monitor.evaluate_all([goal], cs)
            statuses.append(evs[0].status)

        assert statuses == [
            GoalStatus.STALLED,
            GoalStatus.PROGRESSING,
            GoalStatus.PROGRESSING,
            GoalStatus.COMPLETED,
        ]
        assert len(monitor.evaluation_history) == 4

        trends = monitor.get_evaluation_trends(goal.id)
        assert trends["evaluations_count"] == 4
        assert trends["progress_trend"] == "improving"
        assert trends["valence_trend"] == "improving"
        assert trends["status_sequence"] == [s.value for s in statuses]

        # The completing tick yields a MeaningEngine-consumable Episode.
        final_cs = system_state_to_coupling_state(_tick_state(*ticks[-1]))
        episode = monitor.create_episode_from_completed_goal(
            goal, monitor.evaluation_history[-1], final_cs
        )
        assert isinstance(episode, Episode)
        assert episode.success_criteria_met is True
        assert episode.outcome == "completed"
        assert episode.goal_id == goal.id

    def test_stall_ticks_hold_stalled_and_decisions_hit_valence_cliff(self):
        # Error-pressure goal pinned at high error: progress formula clamps
        # to 0.0 every tick (STALLED), while the decision layer escalates
        # once motive valence crosses the -0.5 critical cliff.
        goal = strategic_recalibration_goal()
        monitor = GoalPursuitMonitor()

        ticks = [(0.35, -0.3), (0.35, -0.55), (0.35, -0.6)]
        for error, val in ticks:
            state = make_system_state(
                prediction_error_rate=error,
                leading_motive="strategic_A_W",
                valence_gradients={"strategic_A_W": val},
            )
            monitor.evaluate_and_decide([goal], system_state_to_coupling_state(state))

        assert len(monitor.evaluation_history) == 3
        assert all(
            e.progress_score == pytest.approx(0.0) for e in monitor.evaluation_history
        )
        assert {e.status for e in monitor.evaluation_history} == {GoalStatus.STALLED}
        assert {e.recommendation for e in monitor.evaluation_history} == {"abandon"}

        trends = monitor.get_evaluation_trends(goal.id)
        assert trends["progress_trend"] == "declining"  # flat scores -> not improving
        assert trends["status_sequence"] == ["stalled"] * 3

        # Decision history: tick 0 still continues (valence -0.3 above the
        # -0.5 cliff, no stagnation branch for error_pressure sources);
        # ticks 1-2 abandon on critical valence drop.
        assert len(monitor.decision_history) == 3
        assert [d["action"] for d in monitor.decision_history] == [
            "continue",
            "abandon",
            "abandon",
        ]
        for d in monitor.decision_history:
            assert d["reason"]
            assert d["goal_id"] == goal.id

    def test_mixed_portfolio_tracks_per_goal_trends(self):
        # Two goals (atrophy + valence recovery, same motive) evaluated over
        # three recovery ticks: history interleaves per tick and trends are
        # computed per goal_id from the shared evaluation_history.
        atrophy = critical_topology_rescue()
        valence = valence_recovery_goal("strategic_A_W")
        monitor = GoalPursuitMonitor()

        ticks = [(0.1, -0.2), (0.4, 0.0), (0.7, 0.1)]
        for fr, val in ticks:
            cs = system_state_to_coupling_state(_tick_state(fr, val))
            monitor.evaluate_all([atrophy, valence], cs)

        assert len(monitor.evaluation_history) == 6  # 2 goals x 3 ticks

        at_trends = monitor.get_evaluation_trends(atrophy.id)
        val_trends = monitor.get_evaluation_trends(valence.id)
        assert at_trends["evaluations_count"] == 3
        assert val_trends["evaluations_count"] == 3
        assert at_trends["progress_trend"] == "improving"
        assert val_trends["progress_trend"] == "improving"

        # Atrophy: stalled -> progressing -> progressing (fr 0.7 < 1.0 target).
        assert at_trends["status_sequence"] == [
            "stalled",
            "progressing",
            "progressing",
        ]
        # Valence goal: stalled -> active -> completed (its criteria parse the
        # "formation rate > 0.5/hr" clause; fr 0.7 > 0.5 fires it at tick 3).
        assert val_trends["status_sequence"] == ["stalled", "active", "completed"]

        assert monitor.get_evaluation_trends("no_such_goal") == {}
