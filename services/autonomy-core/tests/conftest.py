import asyncio
from datetime import UTC, datetime

import pytest
from eidos_shared.types import (
    GoalPriority,
    GoalSpec,
    StressSource,
    SystemState,
)


@pytest.fixture(autouse=True)
def _isolate_teleological_storage(tmp_path, monkeypatch):
    """Keep teleological snapshots out of the real ~/.hermes path in tests.

    AutonomousCore's default construction and tick.py's create_core() both
    resolve TeleologicalPersistence to TELEOLOGICAL_STORAGE_PATH
    (~/.hermes/teleological_state.json). Without isolation, every test run
    loads and re-saves that file, accumulating artifacts (goals/meanings)
    across sessions and leaking them into assertions. Tests that inject an
    explicit storage_path or monkeypatch HOME are unaffected.
    """
    from autonomy_core import core as core_module
    from autonomy_core import tick as tick_module
    from autonomy_core.teleological_persistence import (
        create_teleological_persistence as real_factory,
    )

    isolated = tmp_path / "teleological_state.json"

    def factory(**kwargs):
        kwargs.setdefault("storage_path", isolated)
        return real_factory(**kwargs)

    monkeypatch.setattr(core_module, "create_teleological_persistence", factory)
    monkeypatch.setattr(tick_module, "create_teleological_persistence", factory)


@pytest.fixture
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def base_system_state():
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={"clarity": 0.5, "ethical_clarity": 0.5},
        active_couplings={
            "tactical_A_W": 0.5,
            "strategic_A_W": 0.5,
            "ethical_A_O": 0.5,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.5,
            "intrinsic_A_A": 0.5,
            "tactical_A_A": 0.5,
        },
    )


@pytest.fixture
def sample_goal_spec():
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
