"""Shared fixtures for future-letters tests.

Provides the AutonomousGoalGenerator integration helpers used by
pipeline/goal-lifecycle tests (Phase 3.7, FL-002 Variant V).
"""

import pytest
from autonomy_core.goal import AutonomousGoalGenerator


class RecordingGoalGenerator(AutonomousGoalGenerator):
    """Real AutonomousGoalGenerator that records lifecycle calls.

    ``update_goal_state`` is a no-op stub in autonomy-core (it only logs),
    so tests that need to OBSERVE goal state transitions wrap the real
    generator and record every call. ``create_goal`` delegates unchanged,
    so goals produced here are genuine autonomy-core Goal objects.
    """

    def __init__(self):
        super().__init__()
        self.created_goals: list = []
        self.state_updates: list[tuple[str, str]] = []

    def create_goal(self, spec):
        goal = super().create_goal(spec)
        self.created_goals.append(goal)
        return goal

    def update_goal_state(self, goal_id, state):
        self.state_updates.append((goal_id, state))
        super().update_goal_state(goal_id, state)


@pytest.fixture
def recording_goal_generator():
    """Fresh RecordingGoalGenerator instance (test-isolated)."""
    return RecordingGoalGenerator()


@pytest.fixture
def template_content_generator():
    """Hermetic content generator: template content, no LLM/gateway calls.

    Matches the GenerateContentStep contract:
    (letter_type, config, context, llm_gateway) -> str
    """
    from future_letters.notes import generate_letter_content

    async def _generate(letter_type, config, context=None, llm_gateway=None):
        return generate_letter_content(letter_type)

    return _generate
