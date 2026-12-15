#!/usr/bin/env python3
"""Phase 3.6 — Agenda Engine Extension unit tests (PHASE3_KANBAN.md §6, 3.6.5).

Covers:
- AgendaGoal dataclass: all queue fields + from_goal()/to_legacy_goal() (3.6.1, 3.6.2)
- compute_priority() formula: deadline_urgency*0.30 + intensity*0.25
  + coupling_strength*0.20 + feasibility*0.10 + user_value*0.15 (3.6.3)
- AgendaEngine: goal management, action queue, reprioritize heap rebuild (3.6.4)
- ThreeFilter integration: to_action_plan() -> governance ActionPlan (3.6.4)
- GoalMonitor integration: evaluate_all() / evaluate_and_decide() (3.6.4)
- StateVector sync: sync_from_state_vector() / sync_to_state_vector() (3.6.4)
- T5.5 TTL cleanup + clarification/rejection escalation (3.6.4)

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain; coverage is measured separately with `coverage run`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from eidos_shared.types import (
    DeliveryPriority,
    GoalPriority,
    GoalSpec,
    ScheduledDelivery,
    StressSource,
    SystemState,
)

from autonomy_core.agenda import (
    AgendaAction,
    AgendaEngine,
    AgendaGoal,
    ActionType,
    compute_deadline_urgency,
    compute_priority,
    create_agenda_engine,
)
from autonomy_core.config import AutonomyConfig
from autonomy_core.goal import Goal
from autonomy_core.goal_monitor import CouplingState, GoalPursuitMonitor
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.types import (
    ActionPlan,
    Effect,
    EffectType,
    FilterVerdict,
    ThreeFilterResult,
)
from autonomy_core.state import StateVector


# ============================================================================
# FIXTURES / HELPERS
# ============================================================================


def make_system_state(
    leading_motive: str = "adaptive_A_A",
    valence_gradients: dict[str, float] | None = None,
    formation_rate: float = 0.6,
) -> SystemState:
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.1,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.2,
        stress_source=StressSource.A_W,
        leading_motive=leading_motive,
        coupling_formation_rate=formation_rate,
        ethical_A_O_idle_hours=0.0,
        valence_gradients=valence_gradients if valence_gradients is not None else {},
        prediction_error_rate=0.1,
        prers_scores={},
        active_couplings={},
    )


def make_goal(goal_id: str = "g1", **overrides) -> AgendaGoal:
    defaults = dict(
        goal_id=goal_id,
        description="Test goal: restore formation capacity",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-7"],
        estimated_effort=0.5,
        success_criteria="Formation rate > 0.5/hr sustained for 1 hour",
        source="atrophy",
    )
    defaults.update(overrides)
    return AgendaGoal(**defaults)


def make_legacy_goal(goal_id: str = "lg1", **overrides) -> Goal:
    defaults = dict(
        id=goal_id,
        description="Legacy test goal",
        motive="strategic_A_W",
        priority=GoalPriority.MEDIUM,
        valence="growth",
        prers_dimensions=["PRER-7"],
        estimated_effort=0.4,
        success_criteria="Formation rate > 0.3/hr",
        source="valence",
    )
    defaults.update(overrides)
    return Goal(**defaults)


def make_action(action_id: str, goal_id: str = "g1", **overrides) -> AgendaAction:
    defaults = dict(
        type=ActionType.TOOL_CALL,
        params={"content": "payload", "path": "notes/payload.md"},
        estimated_effort=0.2,
    )
    defaults.update(overrides)
    return AgendaAction(action_id=action_id, goal_id=goal_id, **defaults)


def make_spec(spec_id: str = "s1", **overrides) -> GoalSpec:
    defaults = dict(
        id=spec_id,
        letter_type="TEST",
        description="Spec goal",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-7"],
        estimated_effort=0.3,
        success_criteria="Done when test passes",
        source="future_letters",
        trigger_hash=f"hash_{spec_id}",
        created_at=datetime.now(UTC),
    )
    defaults.update(overrides)
    return GoalSpec(**defaults)


@pytest.fixture
def engine() -> AgendaEngine:
    return AgendaEngine()


@pytest.fixture
def state() -> SystemState:
    return make_system_state(
        leading_motive="adaptive_A_A",
        valence_gradients={"strategic_A_W": 0.0, "pattern_A_W": 0.0},
    )


# ============================================================================
# 3.6.1 / 3.6.2 — AgendaGoal dataclass + conversions
# ============================================================================


class TestAgendaGoalDataclass:
    def test_all_queue_fields_exist(self):
        field_names = {f.name for f in AgendaGoal.__dataclass_fields__.values()}
        required = {
            # core identity
            "goal_id",
            "description",
            "motive",
            "priority",
            "valence",
            "prers_dimensions",
            "estimated_effort",
            "success_criteria",
            "source",
            # queue extensions (3.6.1)
            "deadline",
            "coupling_strength",
            "feasibility",
            "status",
            "progress",
            "intensity",
            "urgency",
            "user_value",
            "computed_priority",
        }
        assert required.issubset(field_names)

    def test_queue_field_defaults(self):
        goal = make_goal()
        assert goal.deadline is None
        assert goal.coupling_strength == 0.0
        assert goal.feasibility == 0.5
        assert goal.status == "pending"
        assert goal.progress == 0.0
        assert goal.intensity == 0.5
        assert goal.urgency == 0.0
        assert goal.user_value == 0.0
        assert goal.computed_priority == 0.0


class TestAgendaGoalConversion:
    def test_from_goal_copies_identity_fields(self):
        legacy = make_legacy_goal()
        agenda = AgendaGoal.from_goal(legacy)

        assert agenda.goal_id == legacy.id
        assert agenda.description == legacy.description
        assert agenda.motive == legacy.motive
        assert agenda.priority == legacy.priority
        assert agenda.valence == legacy.valence
        assert agenda.prers_dimensions == legacy.prers_dimensions
        assert agenda.estimated_effort == legacy.estimated_effort
        assert agenda.success_criteria == legacy.success_criteria
        assert agenda.source == legacy.source
        assert agenda.timestamp == legacy.timestamp
        # queue fields start at defaults
        assert agenda.status == "pending"
        assert agenda.computed_priority == 0.0

    def test_to_legacy_goal_roundtrip(self):
        legacy = make_legacy_goal()
        agenda = AgendaGoal.from_goal(legacy)
        restored = agenda.to_legacy_goal()

        assert isinstance(restored, Goal)
        assert restored.id == legacy.id
        assert restored.description == legacy.description
        assert restored.motive == legacy.motive
        assert restored.priority == legacy.priority
        assert restored.valence == legacy.valence
        assert restored.prers_dimensions == legacy.prers_dimensions
        assert restored.estimated_effort == legacy.estimated_effort
        assert restored.success_criteria == legacy.success_criteria
        assert restored.source == legacy.source
        assert restored.timestamp == legacy.timestamp

    def test_from_goal_preserves_queue_state_on_engine_readd(self, engine):
        """Re-adding the same goal_id preserves computed queue state."""
        engine.add_goal(make_goal("g1"))
        engine.update_goal("g1", computed_priority=0.77, status="active", progress=0.4)
        engine.add_action(make_action("a1", "g1"))

        # Re-add a fresh object with the same id (e.g. after persistence reload)
        engine.add_goal(make_goal("g1", description="updated description"))

        goal = engine.get_goal("g1")
        assert goal.description == "updated description"
        assert goal.computed_priority == 0.77
        assert goal.status == "active"
        assert goal.progress == 0.4
        # regression: action mapping must survive re-add
        assert engine.goal_actions["g1"] == ["a1"]
        assert engine.pop_next_action_new() is not None


# ============================================================================
# 3.6.3 — compute_priority formula
# ============================================================================


class TestComputePriority:
    def test_baseline_formula_exact_value(self, state):
        """No deadline, no user value: 0.5*0.25 + 0.3*0.20 + 0.5*0.10 = 0.235."""
        goal = make_goal(motive="pattern_A_W", intensity=0.5, coupling_strength=0.3)
        # valence_gradients pattern_A_W=0.0 -> feasibility 0.5; motive != leading
        assert compute_priority(goal, state) == pytest.approx(0.235)

    def test_leading_motive_coupling_bump(self):
        """Motive == leading motive raises coupling_strength to >= 0.8."""
        state = make_system_state(
            leading_motive="strategic_A_W", valence_gradients={"strategic_A_W": 0.0}
        )
        goal = make_goal(motive="strategic_A_W", intensity=0.5, coupling_strength=0.2)
        # 0 + 0.125 + 0.8*0.20 + 0.5*0.10 + 0 = 0.335
        assert compute_priority(goal, state) == pytest.approx(0.335)

    def test_leading_motive_bump_never_lowers(self):
        state = make_system_state(
            leading_motive="strategic_A_W", valence_gradients={"strategic_A_W": 0.0}
        )
        goal = make_goal(motive="strategic_A_W", intensity=0.5, coupling_strength=0.95)
        # coupling stays 0.95 (bump is max(), not override)
        # 0 + 0.125 + 0.19 + 0.05 + 0 = 0.365
        assert compute_priority(goal, state) == pytest.approx(0.365)

    def test_overdue_deadline_max_urgency(self, state):
        goal = make_goal(
            motive="pattern_A_W",
            intensity=0.5,
            coupling_strength=0.3,
            deadline=datetime.now(UTC) - timedelta(hours=1),
        )
        # 1.0*0.30 + 0.125 + 0.06 + 0.05 + 0 = 0.535
        assert compute_priority(goal, state) == pytest.approx(0.535)

    def test_user_value_weight(self, state):
        base = make_goal(motive="pattern_A_W", intensity=0.5, coupling_strength=0.3)
        valued = make_goal(
            motive="pattern_A_W", intensity=0.5, coupling_strength=0.3, user_value=1.0
        )
        assert compute_priority(valued, state) - compute_priority(base, state) == pytest.approx(
            0.15
        )

    def test_intensity_weight(self, state):
        low = make_goal(motive="pattern_A_W", intensity=0.0, coupling_strength=0.0)
        high = make_goal(motive="pattern_A_W", intensity=1.0, coupling_strength=0.0)
        assert compute_priority(high, state) - compute_priority(low, state) == pytest.approx(
            0.25
        )

    def test_weights_sum_to_one_at_max(self):
        """All components at 1.0 -> priority clamps to exactly 1.0 (weights sum to 1)."""
        state = make_system_state(
            leading_motive="strategic_A_W", valence_gradients={"strategic_A_W": 0.5}
        )
        goal = make_goal(
            motive="strategic_A_W",
            intensity=1.0,
            coupling_strength=1.0,
            user_value=1.0,
            deadline=datetime.now(UTC) - timedelta(minutes=5),
        )
        # feasibility: valence 0.5 -> 1.0; urgency 1.0
        # 0.30 + 0.25 + 0.20 + 0.10 + 0.15 = 1.00
        assert compute_priority(goal, state) == pytest.approx(1.0)

    def test_feasibility_mapping_from_valence(self):
        for valence, expected in [(0.5, 1.0), (0.0, 0.5), (-0.5, 0.0), (-2.0, 0.0), (2.0, 1.0)]:
            state = make_system_state(
                leading_motive="other", valence_gradients={"strategic_A_W": valence}
            )
            goal = make_goal(motive="strategic_A_W", intensity=0.0, coupling_strength=0.0)
            assert compute_priority(goal, state) == pytest.approx(expected * 0.10)

    def test_clamped_to_unit_interval(self, state):
        extreme = make_goal(
            motive="strategic_A_W",
            intensity=5.0,
            coupling_strength=5.0,
            user_value=5.0,
            deadline=datetime.now(UTC) - timedelta(hours=1),
        )
        assert 0.0 <= compute_priority(extreme, state) <= 1.0
        negative = make_goal(motive="strategic_A_W", intensity=-1.0, coupling_strength=-1.0)
        assert 0.0 <= compute_priority(negative, state) <= 1.0

    def test_state_without_valence_info_uses_neutral_feasibility(self):
        """State with no valence attributes -> feasibility neutral 0.5."""
        goal = make_goal(motive="strategic_A_W", intensity=0.0, coupling_strength=0.0)
        # plain object without leading_motive / valence_gradients
        assert compute_priority(goal, object()) == pytest.approx(0.05)

    def test_coupling_state_input_supported(self):
        """goal_monitor.CouplingState (valence_* attrs) is also accepted."""
        coupling = CouplingState(strategic_A_W_valence=0.5, leading_motive="strategic_A_W")
        goal = make_goal(motive="strategic_A_W", intensity=0.5, coupling_strength=0.1)
        # 0 + 0.125 + 0.8*0.20 + 1.0*0.10 + 0 = 0.385
        assert compute_priority(goal, coupling) == pytest.approx(0.385)


class TestDeadlineUrgency:
    def test_no_deadline_zero(self, state):
        assert compute_deadline_urgency(make_goal(deadline=None), state) == 0.0

    def test_overdue_max(self, state):
        goal = make_goal(deadline=datetime.now(UTC) - timedelta(hours=2))
        assert compute_deadline_urgency(goal, state) == 1.0

    def test_monotonic_decay(self, state):
        now = datetime.now(UTC)
        u_1h = compute_deadline_urgency(make_goal(deadline=now + timedelta(hours=1)), state)
        u_24h = compute_deadline_urgency(make_goal(deadline=now + timedelta(hours=24)), state)
        u_72h = compute_deadline_urgency(make_goal(deadline=now + timedelta(hours=72)), state)
        u_168h = compute_deadline_urgency(make_goal(deadline=now + timedelta(hours=168)), state)
        assert u_1h >= u_24h >= u_72h >= u_168h > 0.0
        assert u_24h == pytest.approx(24.0 / 25.0)
        assert u_72h == pytest.approx(24.0 / 73.0)


# ============================================================================
# 3.6.4 — AgendaEngine goal management
# ============================================================================


class TestGoalManagement:
    def test_add_get_update_remove(self, engine):
        goal = make_goal("g1")
        engine.add_goal(goal)
        assert engine.get_goal("g1") is goal

        assert engine.update_goal("g1", progress=0.5, status="active") is True
        assert engine.get_goal("g1").progress == 0.5
        assert engine.get_goal("g1").status == "active"
        assert engine.get_goal("g1").updated_at is not None

        assert engine.remove_goal("g1") is True
        assert engine.get_goal("g1") is None

    def test_update_unknown_goal_returns_false(self, engine):
        assert engine.update_goal("nope", progress=1.0) is False

    def test_update_ignores_unknown_fields(self, engine):
        engine.add_goal(make_goal("g1"))
        assert engine.update_goal("g1", not_a_field=42) is True
        assert not hasattr(engine.get_goal("g1"), "not_a_field")

    def test_remove_unknown_goal_returns_false(self, engine):
        assert engine.remove_goal("nope") is False

    def test_remove_goal_cascades_actions(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.add_action(make_action("a1", "g1"))
        engine.add_action(make_action("a2", "g1"))

        assert engine.remove_goal("g1") is True
        assert "a1" not in engine.actions
        assert "a2" not in engine.actions
        assert engine.action_heap == []
        assert engine.action_queue == []
        assert "g1" not in engine.goal_actions

    def test_get_active_goals_excludes_terminal(self, engine):
        for gid, status in [
            ("g1", "pending"),
            ("g2", "active"),
            ("g3", "blocked"),
            ("g4", "completed"),
            ("g5", "abandoned"),
            ("g6", "denied"),
        ]:
            engine.add_goal(make_goal(gid))
            engine.update_goal(gid, status=status)

        active_ids = {g.goal_id for g in engine.get_active_goals()}
        assert active_ids == {"g1", "g2", "g3"}

    def test_active_goals_property_alias(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.update_goal("g1", status="active")
        assert [g.goal_id for g in engine.active_goals] == ["g1"]

    def test_get_goals_by_source_and_motive(self, engine):
        engine.add_goal(make_goal("g1", source="atrophy", motive="strategic_A_W"))
        engine.add_goal(make_goal("g2", source="ethical_idle", motive="ethical_A_O"))
        engine.add_goal(make_goal("g3", source="atrophy", motive="ethical_A_O"))

        assert {g.goal_id for g in engine.get_goals_by_source("atrophy")} == {"g1", "g3"}
        assert {g.goal_id for g in engine.get_goals_by_motive("ethical_A_O")} == {"g2", "g3"}

    def test_legacy_positional_config_call(self):
        """AgendaEngine(config) — legacy positional call style (tick.py)."""
        config = AutonomyConfig()
        engine = AgendaEngine(config)
        assert engine.config is config
        assert isinstance(engine.goal_monitor, GoalPursuitMonitor)

    def test_factory_function(self):
        monitor = GoalPursuitMonitor()
        engine = create_agenda_engine(goal_monitor=monitor)
        assert engine.goal_monitor is monitor


# ============================================================================
# 3.6.4 — Action queue
# ============================================================================


class TestActionQueue:
    def test_pop_order_follows_goal_priority(self, engine):
        engine.add_goal(make_goal("high", computed_priority=0.9))
        engine.add_goal(make_goal("low", computed_priority=0.1))
        engine.add_action(make_action("a_high", "high"))
        engine.add_action(make_action("a_low", "low"))

        first = engine.pop_next_action_new()
        second = engine.pop_next_action_new()
        assert first.action_id == "a_high"
        assert second.action_id == "a_low"
        assert first.status == "running"
        assert first.started_at is not None

    def test_pop_empty_returns_none(self, engine):
        assert engine.pop_next_action_new() is None

    def test_pop_skips_completed_actions(self, engine):
        engine.add_goal(make_goal("g1", computed_priority=0.5))
        engine.add_action(make_action("a1", "g1"))
        engine.add_action(make_action("a2", "g1"))

        engine.complete_action("a1")
        popped = engine.pop_next_action_new()
        assert popped.action_id == "a2"

    def test_add_actions_for_goal_assigns_goal_id(self, engine):
        goal = make_goal("g1")
        engine.add_goal(goal)
        actions = [
            AgendaAction(action_id="b1", goal_id="", type=ActionType.LLM_REASON),
            AgendaAction(action_id="b2", goal_id="", type=ActionType.INTERNAL),
        ]
        engine.add_actions_for_goal(goal, actions)
        assert all(a.goal_id == "g1" for a in actions)
        assert engine.goal_actions["g1"] == ["b1", "b2"]
        assert engine.pop_next_action_new() is not None
        assert engine.pop_next_action_new() is not None
        assert engine.pop_next_action_new() is None

    def test_complete_action_updates_progress_and_status(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.add_action(make_action("a1", "g1"))
        engine.add_action(make_action("a2", "g1"))

        engine.complete_action("a1", result="ok")
        goal = engine.get_goal("g1")
        assert goal.progress == pytest.approx(0.5)
        assert goal.status == "active"

        engine.complete_action("a2", result="ok")
        assert goal.progress == pytest.approx(1.0)
        assert goal.status == "completed"

    def test_complete_unknown_action_returns_false(self, engine):
        assert engine.complete_action("nope") is False

    def test_fail_action_records_error(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.add_action(make_action("a1", "g1"))
        assert engine.fail_action("a1", "boom") is True
        assert engine.actions["a1"].status == "failed"
        assert engine.actions["a1"].error == "boom"

    def test_requeue_after_three_filter_deferral(self, engine):
        engine.add_goal(make_goal("g1", computed_priority=0.5))
        action = make_action("a1", "g1")
        engine.add_action(action)

        popped = engine.pop_next_action_new()
        assert popped is action

        # ThreeFilter deferred -> requeue
        engine.requeue_action(action)
        assert action.status == "pending"
        assert action.started_at is None

        repopped = engine.pop_next_action_new()
        assert repopped is action
        assert action.status == "running"

    def test_requeue_unknown_action_noop(self, engine):
        orphan = make_action("ghost", "g_missing")
        engine.requeue_action(orphan)  # must not raise
        assert engine.action_heap == []

    def test_should_act_now_new(self, engine):
        assert engine.should_act_now_new(object()) is False

        engine.add_goal(make_goal("g1"))
        engine.update_goal("g1", status="active")
        # active goal with zero actions -> worth acting
        assert engine.should_act_now_new(object()) is True

        engine.add_action(make_action("a1", "g1"))
        assert engine.should_act_now_new(object()) is True

    def test_should_act_now_new_pending_goal_without_actions(self, engine):
        engine.add_goal(make_goal("g1"))  # status pending
        assert engine.should_act_now_new(object()) is False


# ============================================================================
# 3.6.4 — Reprioritization
# ============================================================================


class TestReprioritize:
    def test_reprioritize_updates_computed_priorities(self, engine):
        state = make_system_state(
            leading_motive="pattern_A_W",
            valence_gradients={"pattern_A_W": 0.5, "strategic_A_W": -0.5},
        )
        goal_a = make_goal("A", motive="strategic_A_W", intensity=0.1, coupling_strength=0.0)
        goal_b = make_goal("B", motive="pattern_A_W", intensity=0.9, coupling_strength=0.9)
        engine.add_goal(goal_a)
        engine.add_goal(goal_b)

        engine.reprioritize(state)

        # A: 0 + 0.1*0.25 + 0 + 0.0*0.10 + 0 = 0.025
        # B: 0 + 0.9*0.25 + 0.9*0.20 + 1.0*0.10 + 0 = 0.505
        assert goal_a.computed_priority == pytest.approx(0.025)
        assert goal_b.computed_priority == pytest.approx(0.505)

    def test_reprioritize_rebuilds_action_heap(self, engine):
        """Heap order after reprioritize follows NEW goal priorities."""
        state = make_system_state(
            leading_motive="pattern_A_W",
            valence_gradients={"pattern_A_W": 0.5, "strategic_A_W": -0.5},
        )
        engine.add_goal(make_goal("A", motive="strategic_A_W", intensity=0.1))
        engine.add_goal(make_goal("B", motive="pattern_A_W", intensity=0.9))
        # Actions added while computed_priority is still 0.0 for both goals
        engine.add_action(make_action("aA", "A"))
        engine.add_action(make_action("aB", "B"))

        engine.reprioritize(state)
        first = engine.pop_next_action_new()
        assert first.action_id == "aB"  # B now outranks A

    def test_reprioritize_syncs_legacy_queue_coupling(self, engine):
        spec = make_spec("legacy1")
        engine.enqueue(spec, coupling_strength=0.1)

        class MockState:
            active_couplings = {"strategic_A_W": 0.9}

        engine.reprioritize(MockState())
        assert engine.get_pending()[0].coupling_strength == 0.9


# ============================================================================
# 3.6.4 — ThreeFilter integration
# ============================================================================


class TestThreeFilterIntegration:
    def test_to_action_plan_returns_governance_action_plan(self, engine):
        engine.add_goal(make_goal("g1", motive="strategic_A_W", source="atrophy"))
        action = make_action("a1", "g1")
        plan = engine.to_action_plan(action)

        assert isinstance(plan, ActionPlan)
        assert plan.action_id == "a1"
        assert plan.action_type == "tool_call"
        assert plan.coupling_type == "strategic_A_W"
        assert plan.metadata["goal_id"] == "g1"
        assert plan.metadata["goal_source"] == "atrophy"
        assert plan.metadata["success_criteria"] == "Formation rate > 0.5/hr sustained for 1 hour"

    def test_coupling_type_mapped_from_goal_motive(self, engine):
        engine.add_goal(make_goal("g1", motive="ethical_A_O"))
        plan = engine.to_action_plan(make_action("a1", "g1"))
        assert plan.coupling_type == "ethical_A_O"
        assert plan.sandbox.require_approval is True

    def test_content_param_creates_reversible_file_op_effect(self, engine):
        engine.add_goal(make_goal("g1"))
        action = make_action("a1", "g1", params={"content": "payload", "path": "notes/x.md"})
        plan = engine.to_action_plan(action)

        assert len(plan.effects) == 1
        effect = plan.effects[0]
        assert effect.type == EffectType.FILE_OP
        assert effect.target == "notes/x.md"
        assert effect.magnitude == pytest.approx(0.3)
        assert effect.reversible is True
        assert plan.reversibility.level.value == "fully_reversible"
        assert plan.estimated_duration_seconds == pytest.approx(0.2)

    def test_action_without_content_declares_no_effects(self, engine):
        """Watchbird guard: an action declaring no changes gets an empty contract."""
        engine.add_goal(make_goal("g1"))
        plan = engine.to_action_plan(make_action("a1", "g1", params={}))
        assert plan.effects == []

    def test_gate_passes_wellformed_plan(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.add_action(make_action("a1", "g1"))
        action = engine.pop_next_action_new()

        result = ThreeFilter().evaluate(engine.to_action_plan(action))
        assert isinstance(result, ThreeFilterResult)
        assert result.overall == FilterVerdict.PASS
        assert result.passed is True

    def test_gate_fails_empty_effects_contract(self, engine):
        engine.add_goal(make_goal("g1"))
        plan = engine.to_action_plan(make_action("a1", "g1", params={}))

        result = ThreeFilter().evaluate(plan)
        assert result.overall == FilterVerdict.FAIL
        assert result.carroll.verdict == FilterVerdict.FAIL

    def test_gate_ask_for_unlinked_action_then_requeue(self, engine):
        """Carroll ASK (no goal link) -> action requeueable via requeue_action."""
        engine.add_goal(make_goal("g1"))
        action = make_action("a1", "g1")
        engine.add_action(action)
        engine.pop_next_action_new()  # mark running

        # Manual plan missing goal linkage -> Carroll ASK
        unlinked = ActionPlan(
            action_id="a1",
            action_type="tool_call",
            coupling_type="strategic_A_W",
            effects=[Effect(type=EffectType.FILE_OP, magnitude=0.2, reversible=True)],
            metadata={"success_criteria": "formation rate > 0.5 target"},
        )
        result = ThreeFilter().evaluate(unlinked)
        assert result.overall == FilterVerdict.ASK

        # Deferral flow: requeue the running action
        engine.requeue_action(action)
        assert action.status == "pending"
        assert engine.pop_next_action_new() is action


# ============================================================================
# 3.6.4 — GoalMonitor integration
# ============================================================================


class TestGoalMonitorIntegration:
    @pytest.fixture
    def coupling(self) -> CouplingState:
        return CouplingState(
            formation_rate=0.6,
            strategic_A_W_valence=0.1,
            ethical_A_O_valence=0.0,
            adaptive_A_A_valence=0.2,
            leading_motive="adaptive_A_A",
        )

    def test_evaluate_all_covers_active_goals_only(self, engine, coupling):
        engine.add_goal(make_goal("m1"))
        engine.add_goal(make_goal("m2"))
        engine.add_goal(make_goal("m3"))
        engine.update_goal("m3", status="completed")

        evaluations = engine.evaluate_all(coupling)
        assert len(evaluations) == 2
        assert {e.goal_id for e in evaluations} == {"m1", "m2"}

    def test_evaluate_and_decide_structure(self, engine, coupling):
        engine.add_goal(make_goal("m1"))
        engine.add_goal(make_goal("m2"))

        decisions = engine.evaluate_and_decide(coupling)
        assert set(decisions.keys()) == {"continue", "modify", "abandon"}
        total = sum(len(v) for v in decisions.values())
        assert total == 2
        for entry in decisions["continue"] + decisions["modify"] + decisions["abandon"]:
            assert "goal_id" in entry
            assert "evaluation" in entry
            assert "decision" in entry

    def test_monitor_history_populated(self, engine, coupling):
        engine.add_goal(make_goal("m1"))
        engine.evaluate_all(coupling)
        assert len(engine.goal_monitor.evaluation_history) == 1


# ============================================================================
# 3.6.4 — StateVector sync
# ============================================================================


class TestStateVectorSync:
    def test_sync_from_creates_goals_from_agenda_specs(self, engine):
        sv = StateVector(agenda=[make_spec("s1"), make_spec("s2", motive="ethical_A_O")])
        engine.sync_from_state_vector(sv)

        assert set(engine.goals.keys()) == {"s1", "s2"}
        assert engine.goals["s1"].status == "pending"
        assert engine.goals["s1"].priority == GoalPriority.HIGH
        assert engine.goals["s2"].motive == "ethical_A_O"

    def test_sync_from_refreshes_existing_goal_keeps_queue_state(self, engine):
        spec = make_spec("s1", priority=GoalPriority.HIGH)
        sv = StateVector(agenda=[spec])
        engine.sync_from_state_vector(sv)
        engine.update_goal("s1", status="active", progress=0.3)

        # Delivery pipeline raises the spec priority
        spec.priority = GoalPriority.CRITICAL
        engine.sync_from_state_vector(sv)

        goal = engine.get_goal("s1")
        assert goal.priority == GoalPriority.CRITICAL
        assert goal.status == "active"  # queue state preserved
        assert goal.progress == pytest.approx(0.3)

    def test_sync_from_imports_embedded_delivery_specs(self, engine):
        spec = make_spec("s9")
        delivery = ScheduledDelivery(
            goal_spec_id="s9",
            letter_type="TEST",
            delivery_time=datetime.now(UTC) + timedelta(hours=2),
            slot="slot-1",
            trigger_hash="h9",
            priority=DeliveryPriority.MEDIUM,
            cooldown_remaining_hours=0.0,
            goal_spec=spec,
        )
        sv = StateVector(scheduled_deliveries=[delivery])
        engine.sync_from_state_vector(sv)
        assert "s9" in engine.goals

    def test_sync_to_refreshes_priority_without_injection(self, engine):
        spec = make_spec("s1", priority=GoalPriority.HIGH)
        sv = StateVector(agenda=[spec])
        engine.sync_from_state_vector(sv)
        engine.update_goal("s1", priority=GoalPriority.CRITICAL)

        engine.sync_to_state_vector(sv)
        assert spec.priority == GoalPriority.CRITICAL

        # Goals absent from the delivery agenda are NOT injected
        engine.add_goal(make_goal("autonomous_only"))
        engine.sync_to_state_vector(sv)
        assert [s.id for s in sv.agenda] == ["s1"]


# ============================================================================
# 3.6.4 — T5.5 TTL cleanup + escalation
# ============================================================================


class TestTTLCleanup:
    def test_ttl_defaults_come_from_teleological_config(self, engine):
        from autonomy_core.teleological_config import CONFIG

        assert engine.pending_ttl_seconds == CONFIG.PENDING_TTL_SECONDS
        assert engine.clarify_ttl_seconds == CONFIG.CLARIFY_TTL_SECONDS
        assert engine.denied_ttl_seconds == CONFIG.DENIED_TTL_SECONDS

    def test_pending_ttl_expiry_denies(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.get_goal("g1").updated_at = datetime.now(UTC) - timedelta(hours=2)

        engine._check_ttl_and_cleanup()
        goal = engine.get_goal("g1")
        assert goal.status == "denied"
        assert goal.metadata.get("ttl_expired") is True

    def test_pending_within_ttl_untouched(self, engine):
        engine.add_goal(make_goal("g1"))
        engine._check_ttl_and_cleanup()
        assert engine.get_goal("g1").status == "pending"

    def test_clarify_ttl_expiry_denies(self, engine):
        engine.add_goal(make_goal("g1", status="clarify"))
        engine.get_goal("g1").updated_at = datetime.now(UTC) - timedelta(hours=25)

        engine._check_ttl_and_cleanup()
        assert engine.get_goal("g1").status == "denied"

    def test_denied_ttl_expiry_removes(self, engine):
        engine.add_goal(make_goal("g1", status="denied"))
        engine.get_goal("g1").updated_at = datetime.now(UTC) - timedelta(days=8)

        engine._check_ttl_and_cleanup()
        assert engine.get_goal("g1") is None

    def test_active_goal_never_ttl_expired(self, engine):
        engine.add_goal(make_goal("g1", status="active"))
        engine.get_goal("g1").updated_at = datetime.now(UTC) - timedelta(days=30)

        engine._check_ttl_and_cleanup()
        assert engine.get_goal("g1").status == "active"

    def test_custom_ttl_zero_expires_immediately(self, engine):
        engine.pending_ttl_seconds = 0
        engine.add_goal(make_goal("g1"))
        engine.get_goal("g1").updated_at = datetime.now(UTC) - timedelta(seconds=1)

        engine._check_ttl_and_cleanup()
        assert engine.get_goal("g1").status == "denied"


class TestClarificationAndEscalation:
    def test_request_clarification_sets_status(self, engine):
        engine.add_goal(make_goal("g1"))
        assert engine.request_clarification("g1") is True
        assert engine.get_goal("g1").status == "clarify"
        assert engine.clarification_counts["g1"] == 1

    def test_clarification_daily_limit(self, engine):
        engine.add_goal(make_goal("g1"))
        assert engine.request_clarification("g1") is True
        assert engine.request_clarification("g1") is True
        assert engine.request_clarification("g1") is True
        assert engine.request_clarification("g1") is False  # 4th denied
        assert engine.clarification_counts["g1"] == 3

    def test_clarification_counts_reset_daily(self, engine):
        engine.add_goal(make_goal("g1"))
        for _ in range(3):
            engine.request_clarification("g1")
        assert engine.request_clarification("g1") is False

        # Simulate a day passing, then run cleanup (resets counters)
        engine.last_clarification_reset = datetime.now(UTC) - timedelta(seconds=86401)
        engine._check_ttl_and_cleanup()
        assert engine.request_clarification("g1") is True

    def test_request_clarification_unknown_goal(self, engine):
        # No goal in engine: still counts against the limit, returns True/False
        assert engine.request_clarification("ghost") is True

    def test_record_rejection_escalation(self, engine):
        engine.add_goal(make_goal("g1"))
        assert engine.record_rejection("g1") is False
        assert engine.record_rejection("g1") is False
        assert engine.record_rejection("g1") is True  # 3rd rejection escalates

        goal = engine.get_goal("g1")
        assert goal.metadata.get("escalated") is True
        assert "Rejected 3 times" in goal.metadata.get("escalation_reason", "")
        assert goal.metadata.get("escalated_at")

    def test_get_escalated_goals(self, engine):
        engine.add_goal(make_goal("g1"))
        engine.add_goal(make_goal("g2"))
        assert engine.get_escalated_goals() == []

        for _ in range(3):
            engine.record_rejection("g1")
        escalated = engine.get_escalated_goals()
        assert [g.goal_id for g in escalated] == ["g1"]

    def test_stats_include_escalation_and_sources(self, engine):
        engine.add_goal(make_goal("g1", source="atrophy"))
        for _ in range(3):
            engine.record_rejection("g1")

        stats = engine.get_stats()
        assert stats["total_goals"] == 1
        assert stats["active_goals"] == 1
        assert stats["escalated_goals"] == 1
        assert stats["by_source"] == {"atrophy": 1}