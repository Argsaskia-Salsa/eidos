#!/usr/bin/env python3
"""Phase 3.6.6 — Integration: AgendaEngine + AutonomousGoalGenerator +
GoalPursuitMonitor + ThreeFilter governance.

Exercises the teleological cycle end-to-end on a degraded system state:

    generator.generate_goals(state)
        -> AgendaGoal.from_goal(...) -> AgendaEngine.add_goal
        -> engine.reprioritize(state)
        -> pop_next_action_new() -> to_action_plan() -> ThreeFilter().evaluate()
        -> (PASS) complete_action | (ASK/DEFER) requeue_action
        -> engine.evaluate_and_decide(system_state_to_coupling_state(state))
        -> record_rejection x3 -> get_escalated_goals()

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain; coverage is measured separately with `coverage run`).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, StressSource, SystemState

from autonomy_core.agenda import ActionType, AgendaAction, AgendaEngine, AgendaGoal
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import system_state_to_coupling_state
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.types import ActionPlan, FilterVerdict, ThreeFilterResult


def degraded_state() -> SystemState:
    """System state that should trigger multiple goal sources.

    - formation_rate 0.05 < 0.1  -> CRITICAL atrophy rescue
    - prediction_error 0.3 > 0.25 -> error pressure
    - ethical idle 13h > 12h     -> self_diagnostic (hard override)
    - negative strategic/ethical valence -> valence recovery goals
    """
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=-0.2,
        arousal=0.6,
        clarity=0.4,
        stress_level=0.7,
        stress_source=StressSource.A_W,
        leading_motive="strategic_A_W",
        coupling_formation_rate=0.05,
        ethical_A_O_idle_hours=13.0,
        valence_gradients={
            "strategic_A_W": -0.4,
            "ethical_A_O": -0.2,
            "adaptive_A_A": 0.0,
        },
        prediction_error_rate=0.3,
        prers_scores={},
        active_couplings={},
    )


class TestTeleologicalCycleIntegration:
    @pytest.fixture
    def cycle(self):
        state = degraded_state()
        generator = AutonomousGoalGenerator()
        goals = generator.generate_goals(state)
        engine = AgendaEngine()
        for goal in goals:
            engine.add_goal(AgendaGoal.from_goal(goal))
        engine.reprioritize(state)
        return state, generator, goals, engine

    def test_generator_produces_critical_atrophy_goal(self, cycle):
        _state, _generator, goals, _engine = cycle
        atrophy = [
            g for g in goals if g.source == "atrophy" and g.priority == GoalPriority.CRITICAL
        ]
        assert len(atrophy) == 1
        assert len(goals) >= 2

    def test_reprioritize_ranks_leading_motive_goals_on_top(self, cycle):
        state, _generator, _goals, engine = cycle
        top = max(engine.goals.values(), key=lambda g: g.computed_priority)
        # With leading_motive=strategic_A_W, strategic goals get the coupling
        # bump (0.8) — the top-ranked cluster must include the critical atrophy goal.
        top_cluster = {
            g.source for g in engine.goals.values() if g.computed_priority == top.computed_priority
        }
        assert "atrophy" in top_cluster
        # Non-leading-motive goals must rank strictly below the top
        ethical_goals = engine.get_goals_by_motive("ethical_A_O")
        assert ethical_goals
        for g in ethical_goals:
            assert g.computed_priority < top.computed_priority

    def test_gate_flow_pass_or_defer_with_requeue(self, cycle):
        _state, _generator, _goals, engine = cycle
        top = max(engine.goals.values(), key=lambda g: g.computed_priority)

        actions = [
            AgendaAction(
                action_id="act_gate",
                goal_id=top.goal_id,
                type=ActionType.TOOL_CALL,
                params={"content": "synthetic perturbation payload", "path": "notes/perturbation.md"},
                estimated_effort=0.4,
            ),
            AgendaAction(
                action_id="act_reason",
                goal_id=top.goal_id,
                type=ActionType.LLM_REASON,
                params={"prompt": "analyze topology collapse risk"},
                estimated_effort=0.2,
            ),
        ]
        engine.add_actions_for_goal(top, actions)

        gate_action = engine.pop_next_action_new()
        assert gate_action is not None
        assert gate_action.action_id == "act_gate"  # heap tie-break by action_id

        plan = engine.to_action_plan(gate_action)
        assert isinstance(plan, ActionPlan)
        assert plan.metadata["goal_id"] == top.goal_id

        result = ThreeFilter().evaluate(plan)
        assert isinstance(result, ThreeFilterResult)

        if result.overall == FilterVerdict.PASS:
            engine.complete_action(gate_action.action_id, result="perturbation injected")
            goal = engine.get_goal(top.goal_id)
            assert goal.progress == pytest.approx(0.5)  # 1 of 2 actions done
        else:
            # ASK/DEFER: the deferral flow must requeue the action
            assert result.overall in (FilterVerdict.ASK, FilterVerdict.DEFER)
            engine.requeue_action(gate_action)
            assert gate_action.status == "pending"
            repopped = engine.pop_next_action_new()
            assert repopped is gate_action

    def test_monitor_decisions_cover_all_active_goals(self, cycle):
        state, _generator, _goals, engine = cycle
        coupling = system_state_to_coupling_state(state)
        decisions = engine.evaluate_and_decide(coupling)

        assert set(decisions.keys()) == {"continue", "modify", "abandon"}
        total = sum(len(v) for v in decisions.values())
        assert total == len(engine.get_active_goals())
        decided_ids = {
            entry["goal_id"]
            for entries in decisions.values()
            for entry in entries
        }
        assert decided_ids == {g.goal_id for g in engine.get_active_goals()}

    def test_escalation_flow_after_repeated_rejections(self, cycle):
        _state, _generator, _goals, engine = cycle
        victim = engine.get_active_goals()[0]

        assert engine.record_rejection(victim.goal_id) is False
        assert engine.record_rejection(victim.goal_id) is False
        assert engine.record_rejection(victim.goal_id) is True

        escalated = engine.get_escalated_goals()
        assert [g.goal_id for g in escalated] == [victim.goal_id]
        assert victim.metadata.get("escalated") is True

        stats = engine.get_stats()
        assert stats["escalated_goals"] == 1
        assert stats["total_goals"] == len(engine.goals)

    def test_regeneration_is_idempotent_in_engine(self, cycle):
        """Second generation pass + re-add must not duplicate engine goals."""
        state, generator, _goals, engine = cycle
        before = len(engine.goals)

        new_goals = generator.generate_goals(state)
        for goal in new_goals:
            engine.add_goal(AgendaGoal.from_goal(goal))

        # Goals carry uuid-suffixed ids, so counts may grow; but re-adding the
        # SAME id (persistence reload pattern) must not duplicate or reset state.
        snapshot_id = next(iter(engine.goals))
        engine.update_goal(snapshot_id, status="active", progress=0.4)
        engine.add_goal(AgendaGoal.from_goal(engine.goals[snapshot_id].to_legacy_goal()))
        assert len(engine.goals) == before + len(new_goals)
        assert engine.get_goal(snapshot_id).status == "active"
        assert engine.get_goal(snapshot_id).progress == pytest.approx(0.4)

    def test_monitor_history_accumulates_across_cycles(self, cycle):
        state, _generator, _goals, engine = cycle
        coupling = system_state_to_coupling_state(state)
        engine.evaluate_all(coupling)
        engine.evaluate_all(coupling)
        assert len(engine.goal_monitor.evaluation_history) == 2 * len(engine.get_active_goals())
