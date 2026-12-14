"""Integration tests for IntrinsicDesireEngine.generate_desires() with realistic SystemState."""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from eidos_shared.types import SystemState, StressSource

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesire, IntrinsicDesireEngine, IntrinsicDesireType


@pytest.fixture
def engine():
    """Create engine with clean trigger history."""
    engine = IntrinsicDesireEngine(AutonomyConfig())
    engine.reset_seen_triggers()
    return engine


@pytest.fixture
def realistic_system_state():
    """Build a realistic SystemState with all fields populated."""
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.1,
        arousal=0.5,
        clarity=0.6,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="adaptive_A_A",
        coupling_formation_rate=0.3,
        ethical_A_O_idle_hours=8.0,
        valence_gradients={
            "adaptive_A_A": -0.4,
            "ethical_A_O": -0.2,
            "strategic_A_W": 0.1,
            "tactical_A_W": 0.05,
            "pattern_A_W": -0.1,
        },
        prediction_error_rate=0.25,
        prers_scores={
            "clarity": 0.6,
            "ethical_clarity": 0.5,
            "competence": 0.7,
            "valence": 0.4,
            "agency": 0.5,
            "openness": 0.6,
            "novelty": 0.7,
            "causal": 0.5,
            "meaning": 0.4,
            "mastery": 0.3,
            "meta_learning": 0.4,
        },
        active_couplings={
            "tactical_A_W": 0.6,
            "strategic_A_W": 0.4,
            "ethical_A_O": 0.3,
            "pattern_A_W": 0.5,
            "exploratory_A_W": 0.2,
            "intrinsic_A_A": 0.4,
            "tactical_A_A": 0.3,
        },
        verification_completed=True,
        meaning_extracted=True,
        curiosity_drive=0.4,
        curiosity_safety_gate=True,
        prer11_activation=0.7,
    )


class TestDesireGenerationIntegration:
    """Integration tests for generate_desires() with full SystemState."""

    def test_generate_desires_returns_list_of_intrinsic_desires(self, engine, realistic_system_state):
        """generate_desires() should return a list of IntrinsicDesire objects."""
        desires = engine.generate_desires(realistic_system_state)

        assert isinstance(desires, list)
        for d in desires:
            assert isinstance(d, IntrinsicDesire)

    def test_generate_desires_at_least_one_desire(self, engine, realistic_system_state):
        """Should generate at least one desire given realistic state with multiple drivers."""
        desires = engine.generate_desires(realistic_system_state)

        assert len(desires) >= 1, "Should generate at least one desire from realistic state"

    def test_desires_have_valid_types(self, engine, realistic_system_state):
        """All generated desires should have valid IntrinsicDesireType values."""
        desires = engine.generate_desires(realistic_system_state)

        valid_types = {t.value for t in IntrinsicDesireType}
        for d in desires:
            assert d.desire_type in IntrinsicDesireType
            assert d.desire_type.value in valid_types

    def test_desires_have_valid_intensities(self, engine, realistic_system_state):
        """All desires should have intensity in valid range [0.3, 1.0]."""
        desires = engine.generate_desires(realistic_system_state)

        for d in desires:
            assert 0.3 <= d.intensity <= 1.0, f"Intensity {d.intensity} out of range [0.3, 1.0]"

    def test_desires_have_trigger_hashes(self, engine, realistic_system_state):
        """All desires should have non-empty trigger_hash for idempotency."""
        desires = engine.generate_desires(realistic_system_state)

        for d in desires:
            assert d.trigger_hash, "trigger_hash should not be empty"
            assert len(d.trigger_hash) == 16, "trigger_hash should be 16-char SHA256 prefix"

    def test_no_duplicate_trigger_hashes_in_output(self, engine, realistic_system_state):
        """Output should not contain duplicate trigger hashes."""
        desires = engine.generate_desires(realistic_system_state)

        trigger_hashes = [d.trigger_hash for d in desires]
        assert len(trigger_hashes) == len(set(trigger_hashes)), "Duplicate trigger hashes found"

    def test_desires_sorted_by_intensity_descending(self, engine, realistic_system_state):
        """Desires should be sorted by intensity descending (highest first)."""
        desires = engine.generate_desires(realistic_system_state)

        intensities = [d.intensity for d in desires]
        assert intensities == sorted(intensities, reverse=True), "Desires not sorted by intensity descending"

    def test_future_letters_integration_writes_to_notes(self, engine, realistic_system_state):
        """Desires should be written to notes.md via future_letters integration."""
        # Mock the future_letters modules to avoid dependency chain
        import sys
        from unittest.mock import MagicMock
        
        mock_config = MagicMock()
        mock_config.notes_path = "/tmp/test_notes.md"
        
        mock_future_letters_config = MagicMock()
        mock_future_letters_config.FutureLettersConfig = MagicMock(return_value=mock_config)
        
        mock_future_letters_notes = MagicMock()
        mock_append_letter = MagicMock()
        mock_future_letters_notes.append_letter = mock_append_letter
        
        # Patch sys.modules before the import happens
        with patch.dict('sys.modules', {
            'future_letters': MagicMock(),
            'future_letters.config': mock_future_letters_config,
            'future_letters.notes': mock_future_letters_notes,
        }):
            desires = engine.generate_desires(realistic_system_state)

            # Verify append_letter was called for each desire
            assert mock_append_letter.call_count == len(desires), "Should call append_letter for each desire"

            # Verify the letter structure
            for call in mock_append_letter.call_args_list:
                args, kwargs = call
                letter = args[1]  # Second arg is the letter dict
                assert letter["letter_type"] == "INTRINSIC_DESIRE"
                assert "trigger_hash" in letter
                assert "priority" in letter
                assert letter["priority"] in ("HIGH", "MEDIUM", "LOW")
                assert "title" in letter
                assert "content" in letter

    def test_top_n_limit_respected(self, engine):
        """Should limit output to top 5 desires even when many are generated."""
        # Create state that generates many desires
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=-0.5,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.5,
            stress_source=StressSource.A_W,
            leading_motive="growth",
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=12.0,
            valence_gradients={
                f"motive_{i}": -0.8 for i in range(10)
            },
            prediction_error_rate=0.3,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.9,
        )

        desires = engine.generate_desires(state)

        assert len(desires) <= 5, f"Should limit to 5 desires, got {len(desires)}"

    def test_different_desire_sources_generated(self, engine, realistic_system_state):
        """Realistic state should trigger multiple desire sources."""
        desires = engine.generate_desires(realistic_system_state)

        sources = {d.source for d in desires}
        # With realistic state, we expect multiple sources:
        # - valence_gap (negative valence gradients)
        # - ethical_drive (idle > 6h)
        # - curiosity (high prer11, low formation)
        # - motive_alignment (leading motive negative)
        # - meaning_gap (via meaning engine)
        expected_sources = {"valence_gap", "ethical_drive", "curiosity", "motive_alignment"}
        assert len(sources & expected_sources) >= 2, f"Expected multiple sources, got: {sources}"

    def test_valence_gap_desires_for_negative_gradients(self, engine, realistic_system_state):
        """Negative valence gradients should generate MASTERY desires."""
        desires = engine.generate_desires(realistic_system_state)

        mastery_desires = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.MASTERY and d.source == "valence_gap"
        ]
        assert len(mastery_desires) >= 1, "Should generate MASTERY desires for negative valence"
        # adaptive_A_A has -0.4 valence
        adaptive_desires = [d for d in mastery_desires if d.related_motive == "adaptive_A_A"]
        assert len(adaptive_desires) >= 1
        assert adaptive_desires[0].valence_gap > 0.3

    def test_ethical_idle_generates_protection_desire(self, engine, realistic_system_state):
        """ethical_A_O_idle_hours > 6 should generate PROTECTION desire."""
        desires = engine.generate_desires(realistic_system_state)

        protection = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.PROTECTION and d.source == "ethical_drive"
        ]
        assert len(protection) >= 1, "Should generate PROTECTION desire for ethical idle > 6h"
        assert protection[0].ethical_weight == 1.0

    def test_high_prer11_generates_exploration(self, engine):
        """High prer11_activation should generate EXPLORATION desire."""
        # Use state with high PRER-11 but fewer competing high-intensity desires
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="adaptive_A_A",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={"adaptive_A_A": 0.0},
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.8,
        )

        desires = engine.generate_desires(state)

        exploration = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.EXPLORATION and d.source == "curiosity"
        ]
        assert len(exploration) >= 1, "Should generate EXPLORATION for high PRER-11"
        assert exploration[0].curiosity_score > 0.8

    def test_low_formation_generates_understanding(self, engine):
        """Low coupling_formation_rate should generate UNDERSTANDING desire."""
        # Use state with low formation but fewer competing desires
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="strategic_A_W",
            coupling_formation_rate=0.2,
            ethical_A_O_idle_hours=1.0,
            valence_gradients={"strategic_A_W": 0.0},
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        understanding = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.UNDERSTANDING and d.source == "curiosity"
        ]
        assert len(understanding) >= 1, "Should generate UNDERSTANDING for low formation rate"
        assert understanding[0].related_motive == "strategic_A_W"

    def test_motive_alignment_for_leading_motive(self, engine, realistic_system_state):
        """Leading motive with negative valence should generate alignment desire."""
        desires = engine.generate_desires(realistic_system_state)

        alignment = [d for d in desires if d.source == "motive_alignment"]
        assert len(alignment) >= 1, "Should generate motive_alignment desire"
        assert alignment[0].related_motive == "adaptive_A_A"
        assert alignment[0].desire_type == IntrinsicDesireType.MASTERY

    def test_adaptive_exploration_when_leading_and_low_formation(self, engine):
        """Leading motive adaptive_A_A with low formation -> EXPLORATION."""
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source=StressSource.A_W,
            leading_motive="adaptive_A_A",
            coupling_formation_rate=0.3,  # Low formation
            ethical_A_O_idle_hours=2.0,
            valence_gradients={"adaptive_A_A": 0.0},
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        adaptive_explore = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.EXPLORATION
            and d.source == "motive_alignment"
            and d.related_motive == "adaptive_A_A"
        ]
        assert len(adaptive_explore) >= 1
        assert adaptive_explore[0].curiosity_score > 0.7
        assert adaptive_explore[0].novelty_score > 0.7

    def test_positive_valence_generates_creation_desires(self, engine):
        """Positive valence gradients should generate CREATION desires."""
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.5,
            arousal=0.5,
            clarity=0.6,
            stress_level=0.2,
            stress_source=StressSource.A_W,
            leading_motive="expression",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={"adaptive_A_A": 0.6, "ethical_A_O": 0.5},
            prediction_error_rate=0.1,
            prers_scores={"clarity": 0.7, "meaning": 0.6},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        creation = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.CREATION and d.source == "valence_gap"
        ]
        assert len(creation) >= 1, "Should generate CREATION desires for positive valence"
        assert creation[0].valence_gap_addressed == 0.0  # Not a gap, but opportunity

    def test_stagnation_generates_mastery_refinement(self, engine):
        """Stagnating valence (near zero) should generate MASTERY_REFINEMENT."""
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source=StressSource.A_W,
            leading_motive="growth",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={"adaptive_A_A": 0.05, "ethical_A_O": -0.05},
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        refinement = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
            and d.source == "valence_stagnation"
        ]
        assert len(refinement) >= 1, "Should generate MASTERY_REFINEMENT for stagnation"
        for d in refinement:
            assert d.intensity == 0.4
            assert d.valence_gap_addressed == 0.3

    def test_generation_history_recorded(self, engine, realistic_system_state):
        """Generation should be recorded in history."""
        initial_count = len(engine.generation_history)

        desires = engine.generate_desires(realistic_system_state)

        assert len(engine.generation_history) == initial_count + 1
        record = engine.generation_history[-1]
        assert record["desires_generated"] == len(desires)
        assert record["types"] == [d.desire_type.value for d in desires]
        assert "timestamp" in record

    def test_get_generation_stats(self, engine, realistic_system_state):
        """get_generation_stats should return correct stats."""
        engine.generate_desires(realistic_system_state)
        engine.generate_desires(realistic_system_state)

        stats = engine.get_generation_stats()

        assert stats["total_generations"] == 2
        assert stats["total_desires"] > 0
        assert "type_distribution" in stats
        assert stats["avg_per_generation"] > 0


class TestDesireGenerationEdgeCases:
    """Edge case integration tests."""

    def test_empty_valence_gradients_fallback(self, engine):
        """Should handle empty valence_gradients with global valence fallback."""
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=-0.5,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source=StressSource.A_W,
            leading_motive="growth",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={},  # Empty - should fallback to global
            prediction_error_rate=0.2,
            prers_scores={"clarity": 0.5},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        # Should generate MASTERY desire for global negative valence
        mastery = [d for d in desires if d.desire_type == IntrinsicDesireType.MASTERY]
        assert len(mastery) >= 1
        assert mastery[0].related_motive == "global"

    def test_all_fields_populated_in_desire(self, engine, realistic_system_state):
        """Every field of IntrinsicDesire should be populated."""
        desires = engine.generate_desires(realistic_system_state)

        for d in desires:
            # Required fields
            assert d.id
            assert d.desire_type
            assert d.intensity is not None
            assert d.source
            assert d.description
            assert d.related_motive
            assert d.valence_gap is not None
            assert d.suggested_goal
            assert d.trigger_hash
            assert d.created_at
            assert d.state == "PENDING"
            assert d.goal_id is None

            # Metadata scores
            assert hasattr(d, "valence_gap_addressed")
            assert hasattr(d, "curiosity_score")
            assert hasattr(d, "ethical_weight")
            assert hasattr(d, "novelty_score")
            assert hasattr(d, "protection_score")
            assert hasattr(d, "mastery_score")
            assert hasattr(d, "understanding_score")

    def test_negative_ethical_valence_generates_protection(self, engine):
        """Negative ethical valence should generate protection desire."""
        state = SystemState(
            timestamp=datetime.now(UTC),
            valence=0.0,
            arousal=0.5,
            clarity=0.5,
            stress_level=0.3,
            stress_source=StressSource.A_O,
            leading_motive="ethical_alignment",
            coupling_formation_rate=1.0,
            ethical_A_O_idle_hours=2.0,
            valence_gradients={"ethical_A_O": -0.5},
            prediction_error_rate=0.2,
            prers_scores={"ethical_clarity": 0.3},
            active_couplings={},
            prer11_activation=0.0,
        )

        desires = engine.generate_desires(state)

        protection = [
            d for d in desires
            if d.desire_type == IntrinsicDesireType.PROTECTION and d.source == "ethical_drive"
        ]
        assert len(protection) >= 1
        assert protection[0].valence_gap > 0.4
        assert protection[0].ethical_weight > 0.8


if __name__ == "__main__":
    pytest.main([__file__, "-v"])