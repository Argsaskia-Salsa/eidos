from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy


class TestIntrinsicDesireEngine:
    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    @pytest.fixture
    def engine(self, config):
        return IntrinsicDesireEngine(config)

    @pytest.fixture
    def base_state(self):
        return SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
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

    def test_generate_valence_driven_desires_negative(self, engine, base_state):
        state = SystemState(**{**base_state.__dict__, "valence": -0.5})
        desires = engine.generate_desires(state)

        recovery = [d for d in desires if d.motive == "recovery"]
        assert len(recovery) == 1
        assert recovery[0].valence > 0
        assert recovery[0].letter_type == "SELF_CARE"

    def test_generate_valence_driven_desires_neutral(self, engine, base_state):
        state = SystemState(**{**base_state.__dict__, "valence": 0.1})
        desires = engine.generate_desires(state)

        growth = [d for d in desires if d.motive == "growth"]
        assert len(growth) == 1
        assert growth[0].letter_type == "EXPLORATION"

    def test_generate_valence_driven_desires_positive(self, engine, base_state):
        state = SystemState(**{**base_state.__dict__, "valence": 0.6})
        desires = engine.generate_desires(state)

        expression = [d for d in desires if d.motive == "expression"]
        assert len(expression) == 1
        assert expression[0].letter_type == "CREATIVE_OUTPUT"

    def test_generate_error_pressure_drives_high(self, engine, base_state):
        state = SystemState(**{**base_state.__dict__, "prediction_error_rate": 0.6})
        desires = engine.generate_desires(state)

        error_drives = [d for d in desires if d.motive == "error_correction"]
        assert len(error_drives) == 1
        assert error_drives[0].urgency > 0.8

    def test_generate_atrophy_drives(self, engine, base_state):
        state = SystemState(**{
            **base_state.__dict__,
            "active_couplings": dict.fromkeys(base_state.active_couplings, 0.1),
        })
        desires = engine.generate_desires(state)

        atrophy = [d for d in desires if d.source == "atrophy_prevention"]
        assert len(atrophy) == 7

    def test_deduplication_by_trigger_hash(self, engine, base_state):
        desires1 = engine.generate_desires(base_state)
        desires2 = engine.generate_desires(base_state)

        all_hashes = [d.trigger_hash for d in desires1 + desires2]
        unique_hashes = set(all_hashes)
        assert len(all_hashes) == len(unique_hashes)

    def test_create_goal_specs(self, engine, base_state):
        desires = engine.generate_desires(base_state)
        goals = engine.create_goal_specs(desires)

        assert len(goals) == len(desires)
        for goal in goals:
            assert goal.priority in list(GoalPriority)
            assert goal.trigger_hash


class TestMotiveHierarchy:
    @pytest.fixture
    def hierarchy(self):
        return MotiveHierarchy()

    @pytest.fixture
    def base_state(self):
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

    def test_select_leading_returns_result(self, hierarchy, base_state):
        from autonomy_core.config import AutonomyConfig
        from autonomy_core.desire import IntrinsicDesireEngine

        engine = IntrinsicDesireEngine(AutonomyConfig())
        desires = engine.generate_desires(base_state)

        result = hierarchy.select_leading(base_state, desires)

        assert result.leading_motive in [d.motive for d in desires]
        assert 0 <= result.confidence <= 1.0
        assert len(result.active_drives) == len(desires)

    def test_select_leading_empty_desires(self, hierarchy, base_state):
        result = hierarchy.select_leading(base_state, [])

        assert result.leading_motive == "idle"
        assert result.confidence == 0.1
        assert result.active_drives == []

    def test_error_correction_highest_priority(self, hierarchy, base_state):
        from autonomy_core.desire import Desire

        desires = [
            Desire(
                id="1", motive="growth", trigger="t1", trigger_hash="h1",
                valence=0.5, urgency=0.5, description="", letter_type="",
                prers_dimensions=[], estimated_effort=0.5, success_criteria="",
                source="", created_at=datetime.now(UTC),
            ),
            Desire(
                id="2", motive="error_correction", trigger="t2", trigger_hash="h2",
                valence=0.5, urgency=0.9, description="", letter_type="",
                prers_dimensions=[], estimated_effort=0.5, success_criteria="",
                source="", created_at=datetime.now(UTC),
            ),
        ]

        result = hierarchy.select_leading(base_state, desires)
        assert result.leading_motive == "error_correction"
