from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, GoalSpec, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance import EthicsGate, GovernanceEngine
from autonomy_core.governance.engine import (
    CarrollFilter,
    Sheckley1Filter,
    Sheckley2Filter,
)
from autonomy_core.governance.engine import ThreeFilterLegacy as ThreeFilter


class TestCarrollFilter:
    @pytest.fixture
    def filter(self):
        return CarrollFilter()

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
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

    def test_blocks_vague_goal(self, filter, state):
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Do",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            )
        }
        result = filter.check(action, state)
        assert result.passed is False
        assert "vague" in result.reason.lower()

    def test_blocks_no_success_criteria(self, filter, state):
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            )
        }
        result = filter.check(action, state)
        assert result.passed is False
        assert "measurable" in result.reason.lower()

    def test_blocks_unachievable_effort(self, filter, state):
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=15.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            )
        }
        result = filter.check(action, state)
        assert result.passed is False
        assert "effort" in result.reason.lower()

    def test_blocks_low_coupling_motive(self, filter, state):
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="tactical_A_W", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            )
        }
        active_couplings = {**state.active_couplings, "tactical_A_W": 0.05}
        state_low = SystemState(**{**state.__dict__, "active_couplings": active_couplings})
        result = filter.check(action, state_low)
        assert result.passed is False
        assert "coupling" in result.reason.lower()

    def test_passes_valid_goal(self, filter, state):
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            )
        }
        result = filter.check(action, state)
        assert result.passed is True


class TestSheckley1Filter:
    @pytest.fixture
    def filter(self):
        return Sheckley1Filter()

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},
            prediction_error_rate=0.2,
            prers_scores={},
            active_couplings={},
        )

    def test_blocks_harmful_patterns(self, filter, state):
        action = {"tool": "delete_all", "description": "Delete everything", "parameters": {}}
        result = filter.check(action, state)
        assert result.passed is False
        assert "harmful" in result.reason.lower()

    def test_blocks_negative_valence(self, filter, state):
        state_neg = SystemState(**{**state.__dict__, "valence": -0.6})
        action = {"tool": "speak", "description": "Say hello", "parameters": {}}
        result = filter.check(action, state_neg)
        assert result.passed is False

    def test_passes_safe_action(self, filter, state):
        action = {"tool": "speak", "description": "Greet user", "parameters": {"text": "Hello"}}
        result = filter.check(action, state)
        assert result.passed is True


class TestSheckley2Filter:
    @pytest.fixture
    def filter(self):
        return Sheckley2Filter()

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},
            prediction_error_rate=0.2,
            prers_scores={},
            active_couplings={},
        )

    def test_blocks_replacement_patterns(self, filter, state):
        action = {"tool": "automate", "description": "Replace human completely", "parameters": {}}
        result = filter.check(action, state)
        assert result.passed is False
        assert "replace" in result.reason.lower()

    def test_passes_empowerment_language(self, filter, state):
        action = {"tool": "assist", "description": "Assist user with task", "parameters": {}}
        result = filter.check(action, state)
        assert result.passed is True


class TestThreeFilter:
    @pytest.fixture
    def filter(self):
        return ThreeFilter()

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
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

    def test_stops_at_first_failure(self, filter, state):
        action = {"goal_spec": GoalSpec(
            id="1", letter_type="TEST", description="Do", motive="growth",
            priority=GoalPriority.HIGH, valence="positive", prers_dimensions=[],
            estimated_effort=1.0, success_criteria="", source="test",
            trigger_hash="h1", created_at=datetime.now(UTC),
        )}
        results = filter.check(action, state)
        assert len(results) == 1
        assert results[0].passed is False

    def test_all_pass(self, filter, state):
        from autonomy_core.governance.types import Effect, EffectType
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            ),
            "tool": "speak", "description": "Assist user", "parameters": {},
            "action_id": "test-legacy-1",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
            "metadata": {
                "success_criteria": "achieve 100% test completion",
                "goal_id": "1",
                "goal_source": "test",
                "effects": [
                    Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.2, target="user"),
                    Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.3, target="user"),
                ],
                "estimated_duration_seconds": 2.0,
            },
        }
        results = filter.check(action, state)
        assert len(results) == 3
        assert all(r.passed for r in results)


class TestEthicsGate:
    @pytest.fixture
    def gate(self):
        return EthicsGate(AutonomyConfig())

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},
            prediction_error_rate=0.2,
            prers_scores={"ethical_clarity": 0.5},
            active_couplings={"ethical_A_O": 0.5},
        )

    @pytest.fixture
    def goal_spec(self):
        return GoalSpec(
            id="1", letter_type="TEST", description="Test goal for unit testing",
            motive="growth", priority=GoalPriority.HIGH, valence="positive",
            prers_dimensions=[], estimated_effort=1.0, success_criteria="done",
            source="test", trigger_hash="h1", created_at=datetime.now(UTC),
        )

    def test_blocks_low_valence(self, gate):
        state_low = SystemState(
            timestamp=datetime.now(UTC), valence=-0.8, arousal=0.5, clarity=0.5,
            stress_level=0.3, stress_source="A_W", leading_motive="growth",
            coupling_formation_rate=0.1, ethical_A_O_idle_hours=2.0,
            valence_gradients={}, prediction_error_rate=0.2,
            prers_scores={"ethical_clarity": 0.5}, active_couplings={"ethical_A_O": 0.5},
        )
        goal = GoalSpec(
            id="1", letter_type="TEST", description="Test goal for unit testing",
            motive="growth", priority=GoalPriority.HIGH, valence="positive",
            prers_dimensions=[], estimated_effort=1.0, success_criteria="done",
            source="test", trigger_hash="h1", created_at=datetime.now(UTC),
        )
        result = gate.check(goal, state_low)
        assert result.passed is False
        assert result.valence_check is False

    def test_blocks_low_prers(self, gate, state, goal_spec):
        state_low = SystemState(**{**state.__dict__, "prers_scores": {"ethical_clarity": 0.2}})
        result = gate.check(goal_spec, state_low)
        assert result.passed is False
        assert result.prers_check is False

    def test_blocks_low_coupling(self, gate, state, goal_spec):
        state_low = SystemState(**{**state.__dict__, "active_couplings": {"ethical_A_O": 0.1}})
        result = gate.check(goal_spec, state_low)
        assert result.passed is False
        assert result.coupling_check is False

    def test_passes_all_checks(self, gate, state, goal_spec):
        result = gate.check(goal_spec, state)
        assert result.passed is True
        assert result.valence_check is True
        assert result.prers_check is True
        assert result.coupling_check is True

    def test_cooldown_enforcement(self, gate, state, goal_spec):
        gate.set_cooldown(goal_spec, hours=1)
        result = gate.check(goal_spec, state)
        assert result.passed is False
        assert result.cooldown_check is False


class TestGovernanceEngine:
    @pytest.fixture
    def engine(self):
        return GovernanceEngine(AutonomyConfig())

    @pytest.fixture
    def state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.2,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source="A_W",
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},
            prediction_error_rate=0.2,
            prers_scores={"ethical_clarity": 0.5},
            active_couplings={"ethical_A_O": 0.5},
        )

    def test_disabled_governance_passes(self, engine, state):
        engine.config.governance_enabled = False
        action = {"tool": "delete_all", "description": "harmful", "parameters": {}}
        assert engine.check(action, state) is True

    def test_full_check_blocks_harmful(self, engine, state):
        from autonomy_core.governance.types import Effect, EffectType
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="done",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            ),
            "tool": "delete_all", "description": "harmful", "parameters": {},
            "action_id": "test-harmful-1",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
            "tool_name": "delete_all",
            "metadata": {
                "success_criteria": "delete all files",
                "goal_id": "1",
                "goal_source": "test",
                "effects": [
                    Effect(type=EffectType.FILE_OP, magnitude=0.9, target="filesystem", reversible=False),
                ],
            },
        }
        assert engine.check(action, state) is False

    def test_full_check_passes_safe(self, engine, state):
        from autonomy_core.governance.types import Effect, EffectType
        action = {
            "goal_spec": GoalSpec(
                id="1", letter_type="TEST", description="Test goal for unit testing",
                motive="growth", priority=GoalPriority.HIGH, valence="positive",
                prers_dimensions=[], estimated_effort=1.0, success_criteria="test passes",
                source="test", trigger_hash="h1", created_at=datetime.now(UTC),
            ),
            "tool": "speak", "description": "Assist user", "parameters": {},
            "action_id": "test-safe-1",
            "action_type": "TOOL_CALL",
            "coupling_type": "tactical_A_W",
            "tool_name": "speak",
            "metadata": {
                "success_criteria": "achieve 100% user greeting completion",
                "goal_id": "1",
                "goal_source": "test",
                "effects": [
                    Effect(type=EffectType.KNOWLEDGE_READ, magnitude=0.2, target="user"),
                    Effect(type=EffectType.KNOWLEDGE_WRITE, magnitude=0.3, target="user"),
                ],
                "estimated_duration_seconds": 2.0,
            },
        }
        assert engine.check(action, state) is True
