from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, GoalSpec

from autonomy_core.agenda import AgendaEngine, IntentStatus
from autonomy_core.config import AutonomyConfig


class TestAgendaEngine:
    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    @pytest.fixture
    def agenda(self, config):
        return AgendaEngine(config)

    @pytest.fixture
    def sample_goal(self):
        return GoalSpec(
            id="test-1",
            letter_type="TEST",
            description="Test goal for unit testing",
            motive="growth",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=["valence"],
            estimated_effort=0.5,
            success_criteria="test passes",
            source="test",
            trigger_hash="abc123",
            created_at=datetime.now(UTC),
        )

    def test_enqueue_dequeue_order_by_priority(self, agenda, sample_goal):
        low_goal = GoalSpec(
            **{**sample_goal.__dict__, "id": "low", "priority": GoalPriority.LOW}
        )
        high_goal = GoalSpec(
            **{**sample_goal.__dict__, "id": "high", "priority": GoalPriority.HIGH}
        )

        agenda.enqueue(low_goal, coupling_strength=0.5, feasibility=1.0)
        agenda.enqueue(high_goal, coupling_strength=0.5, feasibility=1.0)

        first = agenda.dequeue()
        assert first.goal_spec.id == "high"

        second = agenda.dequeue()
        assert second.goal_spec.id == "low"

    def test_reprioritize_formula(self, agenda, sample_goal):
        agenda.enqueue(sample_goal, coupling_strength=0.5, feasibility=1.0)

        class MockState:
            active_couplings: dict = {"growth": 0.9}  # noqa: RUF012

        agenda.reprioritize(MockState())

        intent = agenda.get_pending()[0]
        assert intent.coupling_strength == 0.9
        assert intent.priority > 0.5

    def test_should_act_now_returns_true_when_coupling_high(self, agenda, sample_goal):
        agenda.enqueue(sample_goal, coupling_strength=0.8, feasibility=1.0)
        intent = agenda.pop_next_action()

        class MockState:
            active_couplings: dict = {"growth": 0.8}  # noqa: RUF012

        assert agenda.should_act_now(intent, MockState()) is True

    def test_should_act_now_returns_false_when_coupling_low(self, agenda, sample_goal):
        agenda.enqueue(sample_goal, coupling_strength=0.2, feasibility=1.0)
        intent = agenda.pop_next_action()

        class MockState:
            active_couplings: dict = {"growth": 0.2}  # noqa: RUF012

        assert agenda.should_act_now(intent, MockState()) is False

    def test_pop_next_action_marks_in_progress(self, agenda, sample_goal):
        agenda.enqueue(sample_goal)
        intent = agenda.pop_next_action()

        assert intent.status == IntentStatus.IN_PROGRESS
        assert intent.attempts == 1

    def test_complete_intent_moves_to_completed(self, agenda, sample_goal):
        agenda.enqueue(sample_goal)
        intent = agenda.pop_next_action()
        agenda.complete_intent(intent)

        assert intent.status == IntentStatus.COMPLETED
        assert len(agenda._completed) == 1

    def test_fail_intent_after_max_attempts(self, agenda, sample_goal):
        agenda.enqueue(sample_goal)
        intent = agenda.pop_next_action()
        intent.max_attempts = 1

        class MockState:
            active_couplings: dict = {"growth": 0.8}  # noqa: RUF012

        agenda.should_act_now(intent, MockState())
        assert intent.status == IntentStatus.FAILED

    def test_priority_formula_components(self, agenda):
        goal = GoalSpec(
            id="test",
            letter_type="TEST",
            description="Test goal with deadline",
            motive="test",
            priority=GoalPriority.HIGH,
            valence="positive",
            prers_dimensions=[],
            estimated_effort=1.0,
            success_criteria="done",
            source="test",
            trigger_hash="hash",
            created_at=datetime.now(UTC),
        )

        agenda.enqueue(goal, coupling_strength=1.0, feasibility=1.0)

        class MockState:
            active_couplings: dict = {"test": 1.0}  # noqa: RUF012

        agenda.reprioritize(MockState())

        intent = agenda.get_pending()[0]
        assert 0 <= intent.priority <= 1.0
