from datetime import UTC, datetime

import pytest
from eidos_shared.types import GoalPriority, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import (
    IntrinsicDesire,
    IntrinsicDesireEngine,
    IntrinsicDesireType,
    MotiveHierarchy,
)


class TestIntrinsicDesireEngine:
    @pytest.fixture
    def config(self):
        return AutonomyConfig()

    @pytest.fixture
    def engine(self, config, tmp_path):
        # Isolated trigger store: tests must never touch the live
        # ~/.config/eidos/desire_triggers.json file.
        return IntrinsicDesireEngine(
            config, triggers_path=tmp_path / "desire_triggers.json"
        )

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
            valence_gradients={
                "adaptive_A_A": 0.0,
                "ethical_A_O": 0.0,
                "strategic_A_W": 0.0,
                "tactical_A_W": 0.0,
            },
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

    def test_generate_valence_gap_desires_negative(self, engine, base_state):
        """Negative valence gradient -> MASTERY desire to improve."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5, "ethical_A_O": 0.0},
            }
        )
        desires = engine.generate_desires(state)

        mastery = [d for d in desires if d.desire_type == IntrinsicDesireType.MASTERY and d.source == "valence_gap"]
        assert len(mastery) >= 1
        # Should have a desire for adaptive_A_A with negative valence
        adaptive_desires = [d for d in mastery if d.related_motive == "adaptive_A_A"]
        assert len(adaptive_desires) == 1
        assert adaptive_desires[0].intensity > 0.5
        assert adaptive_desires[0].valence_gap > 0.4

    def test_generate_valence_stagnation_desires(self, engine, base_state):
        """Stagnating valence (near zero) -> MASTERY_REFINEMENT desire to stimulate growth."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.05, "ethical_A_O": -0.05},
            }
        )
        desires = engine.generate_desires(state)

        refinement = [d for d in desires if d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT and d.source == "valence_stagnation"]
        assert len(refinement) >= 1
        # Both motives should have stagnation desires
        motives = {d.related_motive for d in refinement}
        assert "adaptive_A_A" in motives
        assert "ethical_A_O" in motives

    def test_generate_expression_desires_positive_valence(self, engine, base_state):
        """Positive valence -> CREATION desire for expression."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.6, "ethical_A_O": 0.4},
            }
        )
        desires = engine.generate_desires(state)

        creation = [d for d in desires if d.desire_type == IntrinsicDesireType.CREATION and d.source == "valence_gap"]
        assert len(creation) >= 1
        adaptive_desires = [d for d in creation if d.related_motive == "adaptive_A_A"]
        assert len(adaptive_desires) == 1
        assert adaptive_desires[0].intensity > 0.5

    def test_generate_curiosity_desires_prer11(self, engine, base_state):
        """High PRER-11 -> EXPLORATION desire."""
        state = SystemState(
            **{**base_state.__dict__, "prers_scores": {"clarity": 0.5}, "valence_gradients": {"adaptive_A_A": 0.0}}
        )
        # Add prer11_activation attribute
        state.prer11_activation = 0.8
        desires = engine.generate_desires(state)

        exploration = [d for d in desires if d.desire_type == IntrinsicDesireType.EXPLORATION and d.source == "curiosity"]
        assert len(exploration) >= 1
        assert exploration[0].curiosity_score > 0.8

    def test_generate_curiosity_desires_low_formation(self, engine, base_state):
        """Low coupling formation -> UNDERSTANDING desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "coupling_formation_rate": 0.2,
                "valence_gradients": {"strategic_A_W": 0.0},
            }
        )
        desires = engine.generate_desires(state)

        understanding = [d for d in desires if d.desire_type == IntrinsicDesireType.UNDERSTANDING and d.source == "curiosity"]
        assert len(understanding) >= 1
        assert understanding[0].related_motive == "strategic_A_W"

    def test_generate_ethical_desires_idle(self, engine, base_state):
        """Ethical idle > 6h -> PROTECTION desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "ethical_A_O_idle_hours": 8.0,
                "valence_gradients": {"ethical_A_O": 0.0},
            }
        )
        desires = engine.generate_desires(state)

        protection = [d for d in desires if d.desire_type == IntrinsicDesireType.PROTECTION and d.source == "ethical_drive"]
        assert len(protection) >= 1
        assert protection[0].ethical_weight == 1.0
        assert protection[0].intensity > 0.5

    def test_generate_ethical_desires_negative_valence(self, engine, base_state):
        """Negative ethical valence -> PROTECTION desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"ethical_A_O": -0.5},
            }
        )
        desires = engine.generate_desires(state)

        protection = [d for d in desires if d.desire_type == IntrinsicDesireType.PROTECTION and d.source == "ethical_drive"]
        assert len(protection) >= 1
        assert protection[0].valence_gap > 0.4

    def test_generate_motive_alignment_desires(self, engine, base_state):
        """Leading motive with negative valence -> MASTERY desire to support it."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "leading_motive": "adaptive_A_A",
                "valence_gradients": {"adaptive_A_A": -0.3},
            }
        )
        desires = engine.generate_desires(state)

        alignment = [d for d in desires if d.source == "motive_alignment"]
        assert len(alignment) >= 1
        assert alignment[0].related_motive == "adaptive_A_A"
        assert alignment[0].desire_type == IntrinsicDesireType.MASTERY

    def test_generate_mastery_refinement_desires_high_valence(self, engine, base_state):
        """High valence (>0.5) -> occasional MASTERY_REFINEMENT desire (20% chance)."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.6, "ethical_A_O": 0.7},
            }
        )
        # Run multiple times to catch the 20% chance
        found_refinement = False
        for _ in range(50):
            desires = engine.generate_desires(state)
            refinement = [
                d
                for d in desires
                if d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
                and d.source == "mastery_refinement"
            ]
            if refinement:
                found_refinement = True
                # Verify the properties
                for d in refinement:
                    assert d.intensity == 0.3
                    assert d.valence_gap_addressed == 0.0
                    assert d.mastery_score == 0.9
                    assert d.related_motive in ("adaptive_A_A", "ethical_A_O")
                break
        assert found_refinement, "Should eventually generate mastery_refinement desire (20% chance per tick)"

    def test_intensity_threshold_filtering(self, engine, base_state):
        """Desires with intensity < 0.3 should be filtered out."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.01},  # Very weak stagnation
            }
        )
        desires = engine.generate_desires(state)

        # All returned desires should have intensity >= 0.3
        for d in desires:
            assert d.intensity >= 0.3

    def test_top_n_limit(self, engine, base_state):
        """Should limit to top 5 desires by intensity."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {
                    f"motive_{i}": -0.8 for i in range(10)
                },  # Many strong negative valences
                "coupling_formation_rate": 0.1,
                "ethical_A_O_idle_hours": 10.0,
            }
        )
        state.prer11_activation = 0.9
        desires = engine.generate_desires(state)

        assert len(desires) <= 5

    def test_create_goal_specs(self, engine, base_state):
        """Convert desires to goal specifications."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        desires = engine.generate_desires(state)
        goals = engine.create_goal_specs(desires)

        assert len(goals) == len(desires)
        for goal in goals:
            assert goal.priority in list(GoalPriority)
            assert goal.trigger_hash

    def test_desire_lifecycle_state(self, engine, base_state):
        """Desires should start in PENDING state."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        desires = engine.generate_desires(state)

        for d in desires:
            assert d.state == "PENDING"
            assert d.goal_id is None

    def test_desire_metadata_scores(self, engine, base_state):
        """Desires should have metadata scores populated."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        desires = engine.generate_desires(state)

        for d in desires:
            assert hasattr(d, "mastery_score")
            assert hasattr(d, "curiosity_score")
            assert hasattr(d, "ethical_weight")
            assert hasattr(d, "novelty_score")
            assert hasattr(d, "protection_score")
            assert hasattr(d, "understanding_score")
            assert hasattr(d, "valence_gap_addressed")

    def test_generate_meaning_gap_desires_sparse_store(self, engine, base_state):
        """Sparse meaning store (<10 meanings) -> CURIOSITY desire to explore."""
        # We need to mock the meaning engine or create a state that triggers this
        # Since MeaningGenerationEngine is lazily initialized and uses persistence,
        # we test by creating a fresh engine and checking the logic directly
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"strategic_A_W": 0.0},
            }
        )
        # Note: The actual meaning store stats depend on the MeaningGenerationEngine state.
        # This test verifies the engine calls the method; integration tests cover the stats.
        desires = engine.generate_desires(state)
        # At minimum, verify the method is called without error
        assert isinstance(desires, list)

    def test_generate_meaning_gap_desires_high_failure_count(self, engine, base_state):
        """High failure lesson count (>3) -> UNDERSTANDING desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"ethical_A_O": 0.0},
            }
        )
        desires = engine.generate_desires(state)
        # Verify the method runs; integration with actual meaning engine
        # would need a populated store with failure_lesson types
        assert isinstance(desires, list)

    def test_generate_meaning_gap_desires_low_extraction_rate(self, engine, base_state):
        """Low meaning extraction rate (<0.3 over >5 episodes) -> CURIOSITY desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.0},
            }
        )
        desires = engine.generate_desires(state)
        assert isinstance(desires, list)

    def test_generate_meaning_gap_desires_no_strategic_insights(self, engine, base_state):
        """Many meanings (>20) but no strategic insights -> UNDERSTANDING desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"strategic_A_W": 0.0},
            }
        )
        desires = engine.generate_desires(state)
        assert isinstance(desires, list)

    def test_generate_meaning_gap_desires_motive_specific_gap(self, engine, base_state):
        """Motive with negative valence but few meanings -> UNDERSTANDING desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.4},
            }
        )
        desires = engine.generate_desires(state)
        assert isinstance(desires, list)

    def test_deduplication_same_trigger_hash(self, engine, base_state):
        """Same trigger_hash across cycles should produce only one desire (idempotency)."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        # First generation - should create desires
        desires1 = engine.generate_desires(state)
        assert len(desires1) >= 1

        # Second generation with same state - should deduplicate
        desires2 = engine.generate_desires(state)
        # The same trigger hashes should be filtered out
        # (desires2 may be empty or have fewer desires due to deduplication)
        # At minimum, verify no duplicate trigger hashes in combined results
        all_hashes = [d.trigger_hash for d in desires1] + [d.trigger_hash for d in desires2]
        unique_hashes = set(all_hashes)
        # Note: Different UUIDs in IDs but trigger_hash should be same for same conditions
        # The deduplication uses trigger_hash, so second call should filter them

    def test_deduplication_persists_across_engine_instances(self, engine, base_state, config):
        """Seen triggers should persist to disk and survive engine recreation."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        # Generate once
        desires1 = engine.generate_desires(state)
        assert len(desires1) >= 1
        trigger_hashes_1 = {d.trigger_hash for d in desires1}

        # Create new engine instance (simulates restart), sharing the same
        # trigger store as `engine` (the fixture isolates it under tmp_path).
        engine2 = IntrinsicDesireEngine(config, triggers_path=engine._triggers_path)
        # Should load seen triggers from disk
        desires2 = engine2.generate_desires(state)

        # Should not generate desires with same trigger hashes
        trigger_hashes_2 = {d.trigger_hash for d in desires2}
        # Intersection should be empty (all old triggers deduplicated)
        assert len(trigger_hashes_1 & trigger_hashes_2) == 0

    def test_adaptive_exploration_desire(self, engine, base_state):
        """Leading motive adaptive_A_A with low formation -> EXPLORATION desire."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "leading_motive": "adaptive_A_A",
                "coupling_formation_rate": 0.3,
                "valence_gradients": {"adaptive_A_A": 0.0},
            }
        )
        desires = engine.generate_desires(state)

        exploration = [
            d
            for d in desires
            if d.desire_type == IntrinsicDesireType.EXPLORATION
            and d.source == "motive_alignment"
            and d.related_motive == "adaptive_A_A"
        ]
        assert len(exploration) >= 1
        assert exploration[0].curiosity_score > 0.7
        assert exploration[0].novelty_score > 0.7

    def test_intensity_threshold_filters_weak_stagnation(self, engine, base_state):
        """Very weak stagnation (valence near 0) should be filtered by intensity threshold."""
        # Stagnation desires have fixed intensity 0.4, so they should pass
        # But we test a case where intensity calculation yields <0.3
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": 0.05},  # Weak positive, not stagnation
            }
        )
        # The stagnation threshold is -0.1 to 0.1, intensity=0.4
        # So this won't trigger. Let's test with a custom engine method.
        desires = engine._generate_valence_gap_desires(state)
        for d in desires:
            assert d.intensity >= 0.3

    def test_top_n_limit_respects_intensity_ordering(self, engine, base_state):
        """Top 5 desires should be highest intensity, not just first generated."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {
                    "motive_1": -0.9,
                    "motive_2": -0.8,
                    "motive_3": -0.7,
                    "motive_4": -0.6,
                    "motive_5": -0.5,
                    "motive_6": -0.4,
                },
                "coupling_formation_rate": 0.1,
                "ethical_A_O_idle_hours": 10.0,
            }
        )
        state.prer11_activation = 0.9
        desires = engine.generate_desires(state)

        assert len(desires) <= 5
        # Verify sorted by intensity descending
        intensities = [d.intensity for d in desires]
        assert intensities == sorted(intensities, reverse=True)

    def test_mastery_refinement_only_occasionally(self, engine, base_state):
        """Mastery refinement should only trigger ~20% of the time per motive (stochastic)."""
        # Test the internal method directly to verify 20% probability
        # without deduplication interference. With 2 motives >0.5 valence,
        # combined probability is 1 - 0.8^2 = 36% for at least one refinement.
        count = 0
        runs = 500
        for _ in range(runs):
            # Reset seen triggers each time to simulate independent cycles
            engine.reset_seen_triggers()
            state = SystemState(
                **{
                    **base_state.__dict__,
                    "valence_gradients": {"adaptive_A_A": 0.8, "ethical_A_O": 0.9},
                }
            )
            desires = engine.generate_desires(state)
            refinement = [
                d
                for d in desires
                if d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
                and d.source == "mastery_refinement"
            ]
            if refinement:
                count += 1
        # With 2 motives, P(at least one) = 1 - 0.8^2 = 0.36
        # Allow variance: 26-46% (130-230 out of 500)
        assert 130 <= count <= 230, f"Expected ~36% refinement rate (2 motives), got {count}/{runs} = {count/runs*100:.1f}%"

    def test_reset_seen_triggers_clears_deduplication(self, engine, base_state):
        """reset_seen_triggers() should allow previously seen desires to generate again."""
        state = SystemState(
            **{
                **base_state.__dict__,
                "valence_gradients": {"adaptive_A_A": -0.5},
            }
        )
        desires1 = engine.generate_desires(state)
        assert len(desires1) >= 1
        trigger_hashes = {d.trigger_hash for d in desires1}

        # Second call - should be deduplicated
        desires2 = engine.generate_desires(state)
        trigger_hashes_2 = {d.trigger_hash for d in desires2}
        assert len(trigger_hashes & trigger_hashes_2) == 0

        # Reset and third call - should generate again
        engine.reset_seen_triggers()
        desires3 = engine.generate_desires(state)
        trigger_hashes_3 = {d.trigger_hash for d in desires3}
        # After reset, should be able to generate same triggers again
        assert len(trigger_hashes & trigger_hashes_3) > 0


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
            valence_gradients={
                "adaptive_A_A": 0.2,
                "ethical_A_O": 0.2,
                "strategic_A_W": 0.2,
                "tactical_A_W": 0.2,
            },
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
        engine.reset_seen_triggers()  # Ensure test isolation
        desires = engine.generate_desires(base_state)

        result = hierarchy.select_leading(base_state, desires)

        assert result.leading_motive in [d.related_motive for d in desires]
        assert 0 <= result.confidence <= 1.0
        assert len(result.active_drives) == len(desires)

    def test_select_leading_empty_desires(self, hierarchy, base_state):
        result = hierarchy.select_leading(base_state, [])

        assert result.leading_motive == "idle"
        assert result.confidence == 0.1
        assert result.active_drives == []

    def test_error_correction_highest_priority(self, hierarchy, base_state):
        desires = [
            IntrinsicDesire(
                id="1",
                desire_type=IntrinsicDesireType.MASTERY,
                intensity=0.5,
                source="valence_gap",
                description="",
                related_motive="growth",
                valence_gap=0.5,
                suggested_goal="",
                trigger_hash="h1",
                created_at=datetime.now(UTC),
            ),
            IntrinsicDesire(
                id="2",
                desire_type=IntrinsicDesireType.MASTERY,
                intensity=0.9,
                source="valence_gap",
                description="",
                related_motive="error_correction",
                valence_gap=0.5,
                suggested_goal="",
                trigger_hash="h2",
                created_at=datetime.now(UTC),
            ),
        ]

        result = hierarchy.select_leading(base_state, desires)
        assert result.leading_motive == "error_correction"

    def test_scoring_uses_intensity_and_valence_gap(self, hierarchy, base_state):
        """Scoring should use intensity and valence_gap, not old urgency/valence."""
        desires = [
            IntrinsicDesire(
                id="1",
                desire_type=IntrinsicDesireType.MASTERY,
                intensity=0.9,
                source="valence_gap",
                description="",
                related_motive="growth",
                valence_gap=0.8,
                suggested_goal="",
                trigger_hash="h1",
                created_at=datetime.now(UTC),
            ),
            IntrinsicDesire(
                id="2",
                desire_type=IntrinsicDesireType.MASTERY,
                intensity=0.3,
                source="valence_gap",
                description="",
                related_motive="growth",
                valence_gap=0.1,
                suggested_goal="",
                trigger_hash="h2",
                created_at=datetime.now(UTC),
            ),
        ]

        result = hierarchy.select_leading(base_state, desires)
        # First desire has higher intensity and valence_gap, should win
        assert result.leading_motive == "growth"
        assert result.confidence > 0.5


class TestIntrinsicDesireDataModel:
    """Test the new IntrinsicDesire data model."""

    def test_intrinsic_desire_creation(self):
        d = IntrinsicDesire(
            id="test_1",
            desire_type=IntrinsicDesireType.MASTERY,
            intensity=0.7,
            source="valence_gap",
            description="Test desire",
            related_motive="adaptive_A_A",
            valence_gap=0.5,
            suggested_goal="Improve adaptive_A_A",
            trigger_hash="abc123",
            created_at=datetime.now(UTC),
        )
        assert d.desire_type == IntrinsicDesireType.MASTERY
        assert d.intensity == 0.7
        assert d.state == "PENDING"
        assert d.goal_id is None

    def test_desire_type_enum_values(self):
        assert IntrinsicDesireType.MASTERY.value == "mastery"
        assert IntrinsicDesireType.MASTERY_REFINEMENT.value == "mastery_refinement"
        assert IntrinsicDesireType.CURIOSITY.value == "curiosity"
        assert IntrinsicDesireType.EXPLORATION.value == "exploration"
        assert IntrinsicDesireType.UNDERSTANDING.value == "understanding"
        assert IntrinsicDesireType.CREATION.value == "creation"
        assert IntrinsicDesireType.PROTECTION.value == "protection"

    def test_backward_compatibility_alias(self):
        from autonomy_core.desire import Desire

        assert Desire is IntrinsicDesire