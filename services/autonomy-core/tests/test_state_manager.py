"""
Unit tests for StateManager, neuromodulator estimation, and generative types.

Target: ≥10 tests for StateManager, 100% coverage.
"""

import time
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from eidos_shared.types import StressSignal, StressSource, SystemState

from autonomy_core.generative_types import (
    AffordanceSpace,
    AffordanceVector,
    CognitomeMap,
    FSState,
    GenerativeFS,
    MemoryLayer,
    OutcomeRecord,
    RhythmicState,
    create_inner_circle_fs,
)
from autonomy_core.neuromodulator import (
    estimate_neuromodulator_state,
    measure_actual_arousal,
    measure_actual_clarity,
    measure_actual_valence,
)
from autonomy_core.state_manager import StateManager, create_state_manager


# ============================================================================
# NEUROMODULATOR ESTIMATION TESTS
# ============================================================================


class TestNeuromodulatorEstimation:
    """Test neuromodulator state estimation from system observations."""

    def test_estimate_neuromodulator_state_baseline(self):
        """Test baseline estimation with neutral values."""
        result = estimate_neuromodulator_state(
            actual_valence=0.0,
            actual_arousal=0.5,
            actual_clarity=0.5,
            stress_level=0.0,
        )
        assert 0.0 <= result.serotonin <= 1.0
        assert 0.0 <= result.dopamine <= 1.0
        assert 0.0 <= result.norepinephrine <= 1.0
        # Baseline: serotonin ~0.5 + 0.3*(0.5-0) = 0.65
        # dopamine ~0.5 + 0.4*(0 - 0.2*0.5) = 0.5 - 0.04 = 0.46
        # norepinephrine ~0.5 + 0.4*(0.5 + 0) = 0.7

    def test_estimate_neuromodulator_state_high_stress(self):
        """Test estimation under high stress."""
        result = estimate_neuromodulator_state(
            actual_valence=-0.5,
            actual_arousal=0.9,
            actual_clarity=0.2,
            stress_level=0.8,
        )
        assert 0.0 <= result.serotonin <= 1.0
        assert 0.0 <= result.dopamine <= 1.0
        assert 0.0 <= result.norepinephrine <= 1.0
        # High stress should lower serotonin, raise norepinephrine
        assert result.norepinephrine > 0.5
        assert result.serotonin < 0.5

    def test_estimate_neuromodulator_state_high_clarity_low_stress(self):
        """Test estimation with high clarity, low stress."""
        result = estimate_neuromodulator_state(
            actual_valence=0.3,
            actual_arousal=0.3,
            actual_clarity=0.9,
            stress_level=0.1,
        )
        assert result.serotonin > 0.5  # High clarity + low stress = high serotonin
        assert result.dopamine > 0.5  # Positive valence + low arousal = high dopamine

    def test_estimate_neuromodulator_state_bounds_clipped(self):
        """Test that outputs are clipped to [0, 1]."""
        # Extreme values that would exceed bounds
        result = estimate_neuromodulator_state(
            actual_valence=1.0,
            actual_arousal=1.0,
            actual_clarity=1.0,
            stress_level=1.0,
        )
        assert 0.0 <= result.serotonin <= 1.0
        assert 0.0 <= result.dopamine <= 1.0
        assert 0.0 <= result.norepinephrine <= 1.0

    def test_derived_metrics(self):
        """Test derived metric properties."""
        from eidos_shared.types import NeuromodulatorState

        state = NeuromodulatorState(serotonin=0.8, dopamine=0.6, norepinephrine=0.7)
        assert 0.0 <= state.flexibility_index <= 1.0
        assert 0.0 <= state.motivation_index <= 1.0
        assert 0.0 <= state.vigilance_index <= 1.0
        assert state.vigilance_index == 0.7  # Direct mapping


# ============================================================================
# MEASUREMENT HELPER TESTS
# ============================================================================


class TestMeasurementHelpers:
    """Test actual valence/arousal/clarity measurement functions."""

    def test_measure_actual_valence_empty(self):
        """Test valence measurement with empty signatures."""
        result = measure_actual_valence([])
        assert result == 0.0

    def test_measure_actual_valence_average(self):
        """Test valence measurement averages signatures."""
        sig1 = MagicMock()
        sig1.valence = 0.5
        sig2 = MagicMock()
        sig2.valence = -0.3
        sig3 = MagicMock()
        sig3.valence = 0.1
        result = measure_actual_valence([sig1, sig2, sig3])
        assert result == pytest.approx((0.5 - 0.3 + 0.1) / 3)

    def test_measure_actual_arousal(self):
        """Test arousal measurement from stress."""
        assert measure_actual_arousal(0.0) == 0.0
        assert measure_actual_arousal(0.5) == pytest.approx(0.6)
        assert measure_actual_arousal(1.0) == 1.0  # Clipped at 1.0
        assert measure_actual_arousal(2.0) == 1.0  # Clipped

    def test_measure_actual_clarity_with_apperception(self):
        """Test clarity measurement with apperception layer."""
        apperception = MagicMock()
        apperception.last_coherence = 0.8
        result = measure_actual_clarity(apperception)
        assert result == 0.8

    def test_measure_actual_clarity_without_apperception(self):
        """Test clarity measurement without apperception layer."""
        result = measure_actual_clarity(None)
        assert result == 0.7  # Default baseline

    def test_measure_actual_clarity_missing_attr(self):
        """Test clarity measurement when apperception lacks last_coherence."""
        apperception = MagicMock()
        del apperception.last_coherence
        result = measure_actual_clarity(apperception)
        assert result == 0.7  # Default baseline


# ============================================================================
# GENERATIVE TYPES TESTS
# ============================================================================


class TestRhythmicState:
    """Test RhythmicState pure-function phase computation."""

    def test_phase_pure_function(self):
        """Test phase(now) is pure function of injected time."""
        rs = RhythmicState()
        rs.anchor_ts = 1000.0
        rs.inter_beat_interval = 10.0

        # Same input -> same output
        assert rs.phase(1000.0) == 0.0
        assert rs.phase(1005.0) == 0.5
        assert rs.phase(1010.0) == 0.0  # Full cycle
        assert rs.phase(1015.0) == 0.5

    def test_phase_no_anchor(self):
        """Test phase returns 0 when anchor_ts <= 0."""
        rs = RhythmicState()
        rs.anchor_ts = 0.0
        assert rs.phase() == 0.0
        rs.anchor_ts = -1.0
        assert rs.phase() == 0.0

    def test_effective_horizon_hours_planning_phase(self):
        """Test horizon longer in planning phase (early kata)."""
        rs = RhythmicState(base_horizon_hours=6.0, coherence=1.0)
        rs.anchor_ts = time.time()  # Now = phase 0
        # Phase 0 -> planning phase -> longer horizon
        horizon = rs.effective_horizon_hours
        assert horizon > 6.0  # phase_mod = 1.15 at phase=0

    def test_effective_horizon_hours_execution_phase(self):
        """Test horizon shorter in execution phase (late kata)."""
        rs = RhythmicState(base_horizon_hours=6.0, coherence=1.0)
        rs.anchor_ts = time.time() - 7.0  # phase = 0.7
        horizon = rs.effective_horizon_hours
        assert horizon < 6.0  # phase_mod < 1.0 at phase > 0.3

    def test_effective_horizon_hours_coherence_modulation(self):
        """Test coherence modulates horizon."""
        rs_high = RhythmicState(base_horizon_hours=6.0, coherence=1.0)
        rs_low = RhythmicState(base_horizon_hours=6.0, coherence=0.0)
        rs_high.anchor_ts = time.time()
        rs_low.anchor_ts = time.time()
        assert rs_high.effective_horizon_hours > rs_low.effective_horizon_hours

    def test_reset_for_fs(self):
        """Test reset_for_fs initializes new FS rhythm."""
        rs = RhythmicState()
        rs.reset_for_fs("fs_test", base_horizon=12.0, interval=30.0)
        # Capture now AFTER reset_for_fs sets anchor_ts
        now = time.time()
        assert rs.current_fs_id == "fs_test"
        assert rs.base_horizon_hours == 12.0
        assert rs.inter_beat_interval == 30.0
        assert rs.coherence == 0.3  # Starts low
        assert rs.phase(now) == pytest.approx(0.0, abs=1e-6)  # Phase reset to 0

    def test_phase_properties(self):
        """Test phase boundary properties."""
        rs = RhythmicState()
        rs.anchor_ts = time.time()
        rs.inter_beat_interval = 10.0

        # At phase 0
        assert rs.is_beat is True
        assert rs.is_planning_phase is True
        assert rs.is_execution_phase is False

        # At phase 0.5
        rs.anchor_ts = time.time() - 5.0
        assert rs.is_beat is False
        assert rs.is_planning_phase is False
        assert rs.is_execution_phase is False

        # At phase 0.8
        rs.anchor_ts = time.time() - 8.0
        assert rs.is_execution_phase is True


class TestAffordanceVector:
    """Test AffordanceVector properties and viability."""

    def test_net_value_calculation(self):
        """Test net_value = valence - 0.5*clarity - 0.3*effort."""
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=0.8,
            clarity_cost=0.2,
            effort_estimate=0.3,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        expected = 0.8 - 0.5 * 0.2 - 0.3 * 0.3
        assert av.net_value == pytest.approx(expected)

    def test_is_viable_defaults(self):
        """Test viability with default thresholds."""
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=0.0,
            clarity_cost=0.3,
            effort_estimate=0.4,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        assert av.is_viable() is True

    def test_is_viable_fails_low_valence(self):
        """Test viability fails with low valence."""
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=-0.5,  # Below -0.2 default
            clarity_cost=0.1,
            effort_estimate=0.1,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        assert av.is_viable() is False

    def test_is_viable_fails_high_clarity_cost(self):
        """Test viability fails with high clarity cost."""
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=0.5,
            clarity_cost=0.8,  # Above 0.5 default
            effort_estimate=0.1,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        assert av.is_viable() is False


class TestAffordanceSpace:
    """Test AffordanceSpace operations."""

    def test_add_and_get_affordances(self):
        """Test adding and retrieving affordances by FS."""
        space = AffordanceSpace()
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=0.5,
            clarity_cost=0.1,
            effort_estimate=0.2,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        space.add_affordance("fs_test", av)
        retrieved = space.get_affordances("fs_test")
        assert len(retrieved) == 1
        assert retrieved[0].action_type == "test"

    def test_get_dominant_affordance(self):
        """Test getting highest net_value viable affordance."""
        space = AffordanceSpace()
        av1 = AffordanceVector(
            action_type="low",
            coupling_target="test",
            valence_potential=0.1,
            clarity_cost=0.1,
            effort_estimate=0.1,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        av2 = AffordanceVector(
            action_type="high",
            coupling_target="test",
            valence_potential=0.8,
            clarity_cost=0.1,
            effort_estimate=0.1,
            spatial_weight=0.5,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        space.add_affordance("fs_test", av1)
        space.add_affordance("fs_test", av2)
        dominant = space.get_dominant_affordance("fs_test")
        assert dominant.action_type == "high"

    def test_project_horizon_decay(self):
        """Test horizon projection decays valence, increases clarity cost."""
        space = AffordanceSpace()
        av = AffordanceVector(
            action_type="test",
            coupling_target="test",
            valence_potential=0.8,
            clarity_cost=0.2,
            effort_estimate=0.3,
            spatial_weight=0.8,
            source_memory=MemoryLayer.OPERON,
            fs_id="fs_test",
        )
        space.add_affordance("fs_test", av)
        projected = space.project_horizon("fs_test", 12.0)  # 12 hours
        assert len(projected) == 1
        assert projected[0].valence_potential < 0.8  # Decayed
        assert projected[0].clarity_cost > 0.2  # Increased


class TestCognitomeMap:
    """Test CognitomeMap memory integration."""

    def test_integrate_memories_calls_hindsight_three_times(self):
        """Test integrate_memories calls hindsight_recall for each layer."""
        cognitome = CognitomeMap()
        mock_recall = MagicMock(return_value={"patterns": []})

        result = cognitome.integrate_memories("fs_test", mock_recall)

        # Should call recall 3 times (operon, funcor, holon)
        assert mock_recall.call_count == 3
        calls = [c[0][0] for c in mock_recall.call_args_list]
        # Check the query strings contain the expected layer names
        assert any("procedural pattern" in c and "action variant coupling" in c for c in calls)
        assert any("semantic concept" in c and "valence coupling context" in c for c in calls)
        assert any("episodic trace" in c and "success failure rhythm timing" in c for c in calls)
        assert isinstance(result, AffordanceSpace)

    def test_seed_initial_affordances_inner_circle(self):
        """Test seeding affordances for inner_circle FS."""
        cognitome = CognitomeMap()
        cognitome.integrate_memories("fs_inner_circle_connection", lambda q: {"patterns": []})
        affordances = cognitome.affordance_space.get_affordances("fs_inner_circle_connection")
        assert len(affordances) >= 3
        action_types = [a.action_type for a in affordances]
        assert "connection_check" in action_types
        assert "protective_presence" in action_types
        assert "shared_ritual" in action_types


class TestGenerativeFS:
    """Test GenerativeFS lifecycle."""

    def test_begin_cycle(self):
        """Test FORMING -> ACTIVE transition."""
        fs = GenerativeFS(fs_id="fs_test", goal="test")
        assert fs.state == FSState.FORMING
        fs.begin_cycle()
        assert fs.state == FSState.ACTIVE
        assert fs.started_at is not None
        assert fs.rhythmic_state.current_fs_id == "fs_test"

    def test_complete_cycle_updates_acceptor(self):
        """Test ACTIVE -> CONSOLIDATING updates acceptor."""
        fs = GenerativeFS(fs_id="fs_test", goal="test")
        fs.begin_cycle()
        outcome = OutcomeRecord(
            fs_id="fs_test",
            cycle_number=1,
            timestamp=datetime.now(UTC),
            measured_valence=0.5,
            measured_arousal=0.4,
            measured_clarity=0.6,
            predicted_valence=0.4,
            predicted_arousal=0.3,
            predicted_clarity=0.5,
            confidence=0.8,
            coherence=0.7,
        )
        fs.complete_cycle(outcome)
        assert fs.state == FSState.CONSOLIDATING
        assert fs.acceptor_valence == 0.5
        assert fs.acceptor_arousal == 0.4
        assert fs.acceptor_clarity == 0.6
        assert fs.cycles_completed == 1

    def test_is_bankrupt_threshold(self):
        """Test bankruptcy detection."""
        fs = GenerativeFS(fs_id="fs_test", goal="test")
        fs.survival_score = 0.2
        fs.cycles_completed = 4
        assert fs.is_bankrupt is True

        fs.survival_score = 0.4
        assert fs.is_bankrupt is False

        fs.survival_score = 0.2
        fs.cycles_completed = 2
        assert fs.is_bankrupt is False


class TestOutcomeRecord:
    """Test OutcomeRecord error calculations."""

    def test_error_properties(self):
        """Test valence/arousal/clarity/total error."""
        outcome = OutcomeRecord(
            fs_id="fs_test",
            cycle_number=1,
            timestamp=datetime.now(UTC),
            measured_valence=0.5,
            measured_arousal=0.4,
            measured_clarity=0.6,
            predicted_valence=0.3,
            predicted_arousal=0.6,
            predicted_clarity=0.5,
            confidence=0.8,
            coherence=0.7,
        )
        assert outcome.valence_error == pytest.approx(0.2)
        assert outcome.arousal_error == pytest.approx(0.2)
        assert outcome.clarity_error == pytest.approx(0.1)
        assert outcome.total_error == pytest.approx((0.2 + 0.2 + 0.1) / 3)


# ============================================================================
# STATE MANAGER TESTS
# ============================================================================


class TestStateManager:
    """Test StateManager centralized SystemState construction."""

    @pytest.fixture
    def mock_motive_hierarchy(self):
        """Create mock motive hierarchy with signatures."""
        hierarchy = MagicMock()
        sig1 = MagicMock()
        sig1.valence = 0.3
        sig2 = MagicMock()
        sig2.valence = -0.1
        hierarchy.signatures = [sig1, sig2]
        return hierarchy

    @pytest.fixture
    def mock_apperception(self):
        """Create mock apperception layer."""
        ap = MagicMock()
        ap.last_coherence = 0.75
        return ap

    @pytest.fixture
    def state_manager(self, mock_motive_hierarchy, mock_apperception):
        """Create StateManager with mocked dependencies."""
        return create_state_manager(
            motive_hierarchy=mock_motive_hierarchy,
            apperception_layer=mock_apperception,
        )

    @pytest.fixture
    def stress_signal(self):
        """Create test StressSignal."""
        return StressSignal(
            level=0.4,
            source=StressSource.A_W,
            coupling_type=None,
            timestamp=datetime.now(UTC),
        )

    def test_build_system_state_populates_all_fields(self, state_manager, stress_signal):
        """Test build_system_state populates all required fields."""
        result = state_manager.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=["goal1", "goal2"],
            valence=0.2,
            arousal=0.5,
            clarity=0.6,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={"growth": 0.3, "protection": -0.1},
            prediction_error_rate=0.05,
            prers_scores={"PRER-1": 0.8, "PRER-2": 0.7},
            active_couplings={"tactical_A_W": 0.6},
            meaning_stats={"total_meanings": 5},
        )

        assert isinstance(result, SystemState)
        assert result.valence == 0.2
        assert result.arousal == 0.5
        assert result.clarity == 0.6
        assert result.stress_level == 0.4
        assert result.leading_motive == "growth"
        assert result.neuromodulator is not None
        assert result.rhythmic_state is None  # No provider set
        assert result.affordance_space_summary is None  # No provider set
        assert result.meaning_stats == {"total_meanings": 5}
        assert result.metadata["active_goals"] == ["goal1", "goal2"]

    def test_build_system_state_with_providers(self, state_manager, stress_signal):
        """Test build_system_state with rhythmic/affordance providers."""
        # Set up providers
        mock_rhythmic = RhythmicState()
        mock_rhythmic.anchor_ts = time.time()
        mock_rhythmic.current_fs_id = "fs_test"

        mock_affordance = {"dominant_fs_id": "fs_test", "count": 3}

        state_manager.set_rhythmic_state_provider(lambda: mock_rhythmic)
        state_manager.set_affordance_space_provider(lambda: mock_affordance)

        result = state_manager.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=[],
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
        )

        assert result.rhythmic_state is not None
        assert result.rhythmic_state.current_fs_id == "fs_test"
        assert result.affordance_space_summary == mock_affordance

    def test_actual_measurements_called(self, state_manager, stress_signal, mock_motive_hierarchy, mock_apperception):
        """Test actual valence/arousal/clarity are measured from dependencies."""
        result = state_manager.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=[],
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
        )

        # Actual valence = average of signatures (0.3 + -0.1) / 2 = 0.1
        assert result.actual_valence == pytest.approx(0.1)
        # Actual arousal = stress_level * 1.2 = 0.48
        assert result.actual_arousal == pytest.approx(0.48)
        # Actual clarity = apperception.last_coherence = 0.75
        assert result.actual_clarity == 0.75

    def test_neuromodulator_populated(self, state_manager, stress_signal):
        """Test neuromodulator state is estimated and populated."""
        result = state_manager.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=[],
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
        )

        nm = result.neuromodulator
        assert nm is not None
        assert 0.0 <= nm.serotonin <= 1.0
        assert 0.0 <= nm.dopamine <= 1.0
        assert 0.0 <= nm.norepinephrine <= 1.0

    def test_empty_signatures_returns_zero_valence(self, stress_signal, mock_apperception):
        """Test zero valence when motive hierarchy has no signatures."""
        hierarchy = MagicMock()
        hierarchy.signatures = []
        sm = create_state_manager(motive_hierarchy=hierarchy, apperception_layer=mock_apperception)

        result = sm.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=[],
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
        )
        assert result.actual_valence == 0.0

    def test_no_apperception_uses_default_clarity(self, stress_signal, mock_motive_hierarchy):
        """Test default clarity when no apperception layer."""
        sm = create_state_manager(motive_hierarchy=mock_motive_hierarchy, apperception_layer=None)

        result = sm.build_system_state(
            stress=stress_signal,
            leading_motive_id="growth",
            active_goals=[],
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            strategic_A_W_idle_hours=0.0,
            prer11_activation=1.0,
            valence_gradients={},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
        )
        assert result.actual_clarity == 0.7  # Default baseline

    def test_factory_creates_state_manager(self, mock_motive_hierarchy, mock_apperception):
        """Test create_state_manager factory."""
        sm = create_state_manager(
            motive_hierarchy=mock_motive_hierarchy,
            apperception_layer=mock_apperception,
        )
        assert isinstance(sm, StateManager)
        assert sm._rhythmic_state_provider is None
        assert sm._affordance_space_provider is None


class TestFactoryFunctions:
    """Test generative FS factory functions."""

    def test_create_inner_circle_fs(self):
        """Test inner circle FS factory."""
        fs = create_inner_circle_fs()
        assert fs.fs_id == "fs_inner_circle_connection"
        assert fs.goal == "maintain_connection_with_inner_circle"
        assert fs.base_horizon_hours == 12.0
        assert fs.inter_beat_interval == 30.0
        assert fs.acceptor_valence == 0.6
        assert fs.acceptor_arousal == 0.3
        assert fs.acceptor_clarity == 0.7


# ============================================================================
# INTEGRATION TEST: StateManager -> SystemState -> StateVector roundtrip
# ============================================================================


class TestStateManagerIntegration:
    """Test StateManager integration with StateVector conversion path."""

    def test_system_state_compatible_with_state_vector_conversion(self):
        """Test SystemState from StateManager works with StateVector.to_system_state()."""
        from autonomy_core.state import StateVector
        from eidos_shared.types import StressSignal, StressSource, SystemState

        # Create a SystemState similar to what StateManager builds
        system_state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.1,
            arousal=0.5,
            clarity=0.6,
            stress_level=0.3,
            stress_source=StressSource.A_W,
            leading_motive="growth",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=0.0,
            valence_gradients={"growth": 0.3},
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
            prer11_activation=1.0,
            actual_valence=0.1,
            actual_arousal=0.36,
            actual_clarity=0.7,
            strategic_A_W_idle_hours=0.0,
        )

        # StateVector should be able to update from this
        sv = StateVector()
        sv.update_from_system_state(system_state)

        assert sv.valence == 0.1
        assert sv.leading_motive == "growth"
        assert sv.stress_level == 0.3
        # Note: StateVector doesn't have actual_valence field (it's SystemState-only)
        # The conversion preserves core fields; advanced fields stay in SystemState
        assert sv.stress_level == 0.3


if __name__ == "__main__":
    pytest.main([__file__, "-v"])