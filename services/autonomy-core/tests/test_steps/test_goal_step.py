"""Unit tests for GoalStep (Epic 7.2.5) — bankruptcy-gated generation."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from autonomy_core.goal_monitor import CouplingState
from autonomy_core.steps import GoalStep, GoalStepResult


def make_goal(goal_id: str = "g1"):
    return SimpleNamespace(
        id=goal_id,
        coupling_type=None,
        source="intrinsic_desire",
        status="active",
        progress=0.0,
        name=f"goal {goal_id}",
        description=f"test goal {goal_id}",
    )


def make_monitor():
    monitor = MagicMock()
    monitor.evaluate_all.return_value = []
    return monitor


class TestGoalStepGeneration:
    def test_generates_and_returns_goals(self):
        generator = MagicMock()
        generator.generate_goals.return_value = [make_goal("g1"), make_goal("g2")]
        step = GoalStep(goal_generator=generator, goal_monitor=make_monitor())

        result = step.execute(
            leading_motive=SimpleNamespace(id="strategic_A_W"),
            system_state=SimpleNamespace(),
            stress_signal=None,
            active_goals=[],
        )

        assert isinstance(result, GoalStepResult)
        assert [g.id for g in result.new_goals] == ["g1", "g2"]
        assert [g.id for g in result.active_goals] == ["g1", "g2"]
        generator.generate_goals.assert_called_once_with(state=SimpleNamespace())

    def test_active_plus_new_goals_combined(self):
        generator = MagicMock()
        generator.generate_goals.return_value = [make_goal("new")]
        monitor = make_monitor()
        step = GoalStep(goal_generator=generator, goal_monitor=monitor)
        existing = make_goal("existing")

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[existing],
        )

        assert [g.id for g in result.active_goals] == ["existing", "new"]
        # Monitor evaluates the combined set with a default-constructible state
        evaluated_goals = monitor.evaluate_all.call_args[0][0]
        assert [g.id for g in evaluated_goals] == ["existing", "new"]
        assert isinstance(monitor.evaluate_all.call_args[0][1], CouplingState)

    def test_goal_episodes_registered_with_attribution(self):
        generator = MagicMock()
        generator.generate_goals.return_value = [make_goal("g7")]
        step = GoalStep(goal_generator=generator, goal_monitor=make_monitor())

        step.execute(
            leading_motive=SimpleNamespace(id="strategic_A_W"),
            system_state=None,
            stress_signal=SimpleNamespace(level=0.42),
            active_goals=[],
        )

        episode = step.goal_episodes["g7"]
        assert episode["goal"].id == "g7"
        assert episode["leading_motive"] == "strategic_A_W"
        assert episode["stress_level"] == 0.42
        assert episode["outcome"] is None

    def test_monitor_buckets_collected_into_decisions(self):
        generator = MagicMock()
        generator.generate_goals.return_value = []
        monitor = make_monitor()
        goals = [make_goal("g1"), make_goal("g2")]
        monitor.get_goals_to_continue.return_value = [goals[0]]
        monitor.get_goals_to_modify.return_value = []
        monitor.get_goals_to_abandon.return_value = [goals[1]]
        step = GoalStep(goal_generator=generator, goal_monitor=monitor)

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=goals,
        )

        assert result.decisions["continue"] == [goals[0]]
        assert result.decisions["abandon"] == [goals[1]]
        assert result.decisions["modify"] == []

    def test_bankruptcy_none_when_no_gate_injected(self):
        generator = MagicMock()
        generator.generate_goals.return_value = []
        step = GoalStep(goal_generator=generator, goal_monitor=make_monitor())

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[],
        )

        assert result.bankruptcy is None
        generator.generate_goals.assert_called_once()


class TestGoalStepBankruptcyGate:
    """Acceptance 7.2.5: bankruptcy gate integration (fail-closed)."""

    def test_bankruptcy_suspends_generation(self):
        gate = MagicMock()
        gate.evaluate.return_value = SimpleNamespace(
            bankrupt=True, reason="formation_rate=0.80/hr with meaning_store=0 for 30.0h"
        )
        generator = MagicMock()
        monitor = make_monitor()
        step = GoalStep(
            goal_generator=generator, goal_monitor=monitor, bankruptcy_gate=gate
        )
        existing = make_goal("existing")

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[existing],
        )

        generator.generate_goals.assert_not_called()
        monitor.evaluate_all.assert_not_called()
        assert result.new_goals == []
        assert result.evaluations == []
        assert result.decisions == {}
        assert [g.id for g in result.active_goals] == ["existing"]  # fail-closed
        assert result.bankruptcy is not None and result.bankruptcy.bankrupt is True

    def test_gate_receives_generative_fs(self):
        fs = SimpleNamespace(is_bankrupt=False)
        gate = MagicMock()
        gate.evaluate.return_value = SimpleNamespace(bankrupt=False)
        generator = MagicMock()
        generator.generate_goals.return_value = []
        step = GoalStep(
            goal_generator=generator,
            goal_monitor=make_monitor(),
            bankruptcy_gate=gate,
            generative_fs=fs,
        )

        step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[],
        )

        gate.evaluate.assert_called_once_with(generative_fs=fs)

    def test_bankrupt_generative_fs_alone_suspends(self):
        """Secondary Anokhin signal: is_bankrupt FS suspends the cycle."""
        gate = MagicMock()
        gate.evaluate.return_value = SimpleNamespace(
            bankrupt=True, reason="generative_fs_bankrupt"
        )
        generator = MagicMock()
        step = GoalStep(
            goal_generator=generator, goal_monitor=make_monitor(), bankruptcy_gate=gate
        )

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[],
        )

        generator.generate_goals.assert_not_called()
        assert result.bankruptcy.bankrupt is True

    def test_gate_passing_does_not_suspend(self):
        gate = MagicMock()
        gate.evaluate.return_value = SimpleNamespace(bankrupt=False)
        generator = MagicMock()
        generator.generate_goals.return_value = [make_goal("g1")]
        step = GoalStep(
            goal_generator=generator, goal_monitor=make_monitor(), bankruptcy_gate=gate
        )

        result = step.execute(
            leading_motive=SimpleNamespace(id="m"),
            system_state=None,
            stress_signal=None,
            active_goals=[],
        )

        generator.generate_goals.assert_called_once()
        assert [g.id for g in result.active_goals] == ["g1"]
        assert result.bankruptcy.bankrupt is False