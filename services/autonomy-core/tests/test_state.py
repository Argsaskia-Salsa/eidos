
import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.state import StateVector, StateVectorPersistence, create_state_vector


class TestStateVector:
    @pytest.fixture
    def state(self):
        return StateVector(
            valence=0.5,
            arousal=0.6,
            clarity=0.7,
            leading_motive="growth",
        )

    def test_to_dict_roundtrip(self, state):
        data = state.to_dict()
        restored = StateVector.from_dict(data)

        assert restored.valence == state.valence
        assert restored.arousal == state.arousal
        assert restored.clarity == state.clarity
        assert restored.leading_motive == state.leading_motive

    def test_to_system_state(self, state):
        sys_state = state.to_system_state()
        assert sys_state.valence == state.valence
        assert sys_state.arousal == state.arousal
        assert sys_state.clarity == state.clarity

    def test_update_from_system_state(self, state):
        from datetime import UTC, datetime

        from eidos_shared.types import SystemState

        new_state = SystemState(
            timestamp=datetime.now(UTC),
            valence=-0.3,
            arousal=0.8,
            clarity=0.4,
            stress_level=0.5,
            stress_source="A_W",
            leading_motive="recovery",
            coupling_formation_rate=0.2,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={},
            prediction_error_rate=0.1,
            prers_scores={},
            active_couplings={},
        )

        state.update_from_system_state(new_state)
        assert state.valence == -0.3
        assert state.arousal == 0.8
        assert state.leading_motive == "recovery"

    def test_desire_cycle_due(self, state):
        from datetime import UTC, datetime, timedelta

        state.last_desire_cycle = datetime.now(UTC) - timedelta(hours=7)
        assert state.desire_cycle_due(6) is True

        state.last_desire_cycle = datetime.now(UTC) - timedelta(hours=3)
        assert state.desire_cycle_due(6) is False

    def test_dream_cycle_due(self, state):
        from datetime import UTC, datetime, timedelta

        state.last_dream_cycle = datetime.now(UTC) - timedelta(hours=25)
        assert state.dream_cycle_due(24) is True

        state.last_dream_cycle = datetime.now(UTC) - timedelta(hours=12)
        assert state.dream_cycle_due(24) is False


class TestStateVectorPersistence:
    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    @pytest.fixture
    def persistence(self, config, tmp_path):
        config.state_vector_path = tmp_path / "state_vector.json"
        return StateVectorPersistence(config)

    def test_save_load_roundtrip(self, persistence):
        state = StateVector(valence=0.5, arousal=0.6, tick_count=5)
        persistence.save(state)

        loaded = persistence.load()
        assert loaded.valence == 0.5
        assert loaded.arousal == 0.6
        assert loaded.tick_count == 5

    def test_load_returns_default_when_missing(self, persistence):
        state = persistence.load()
        assert isinstance(state, StateVector)
        assert state.tick_count == 0

    def test_atomic_write(self, persistence):
        state = StateVector(valence=0.5)
        persistence.save(state)

        assert persistence.path.exists()
        assert not persistence.path.with_suffix(".tmp").exists()

    def test_backup_rotation(self, persistence):
        for i in range(7):
            state = StateVector(valence=0.1 * i, tick_count=i)
            persistence.save(state)

        backups = list(persistence.path.parent.glob("state_vector.json.bak*"))
        assert len(backups) <= persistence.backup_count

    def test_get_state_for_mcp(self, persistence):
        state = StateVector(valence=0.5, arousal=0.6)
        persistence.save(state)

        mcp_data = persistence.get_state_for_mcp()
        assert mcp_data["valence"] == 0.5
        assert mcp_data["arousal"] == 0.6


class TestCreateStateVector:
    def test_factory_returns_tuple(self, tmp_path):
        config = AutonomyConfig()
        config.state_vector_path = tmp_path / "state_vector.json"

        state, persistence = create_state_vector(config)
        assert isinstance(state, StateVector)
        assert isinstance(persistence, StateVectorPersistence)
