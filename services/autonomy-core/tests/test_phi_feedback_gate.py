"""
Tests for phi_feedback_gate module.
"""

import pytest
from autonomy_core.phi_feedback_gate import (
    PhiFeedbackConfig,
    PhiFeedbackResult,
    compute_phi_feedback,
    apply_phi_feedback,
)
from autonomy_core.phi_monitor import PhiResult
import numpy as np


class MockStateVector:
    """Mock StateVector for testing."""
    def __init__(self, prers_scores=None, valence=0.0):
        self.prers_scores = prers_scores or {}
        self.valence = valence
        self._last_phi_feedback_cycle = -999
        self.phi_history = []


class TestPhiFeedbackConfig:
    """Tests for PhiFeedbackConfig."""
    
    def test_default_config(self):
        """Test default configuration values."""
        config = PhiFeedbackConfig()
        assert config.update_threshold == 0.1
        assert config.max_update_per_cycle == 0.2
        assert config.min_phi_for_architectural == 0.05
        assert config.min_stability_for_coherence == 0.5
        assert config.min_mice_for_exploration == 1
        assert config.cooldown_cycles == 1
        assert config.valence_dampening == 0.5


class TestComputePhiFeedback:
    """Tests for compute_phi_feedback function."""
    
    def test_architectural_clarity_update(self):
        """Test architectural_clarity update when phi changes significantly."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.8,
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
        )
        
        assert "architectural_clarity" in result.updates
        assert result.updates["architectural_clarity"] > 0.5
        assert "Phi=0.800" in result.reasons["architectural_clarity"]
    
    def test_no_update_below_threshold(self):
        """Test no update when phi change is below threshold."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.55,  # Only 0.05 change from 0.5
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
        )
        
        assert "architectural_clarity" not in result.updates
        assert "architectural_clarity" in result.skipped
    
    def test_cooldown_blocks_updates(self):
        """Test cooldown prevents updates."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.8,
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        # current_cycle=1, last_feedback_cycle=0, cooldown=1 -> 1-0=1 NOT < 1, so NOT blocked
        # Use current_cycle=1, last_feedback_cycle=1 to block (1-1=0 < 1)
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=1,  # Same cycle, cooldown active
            valence=0.0,
        )
        
        assert result.updates == {}
        assert "all" in result.skipped
        assert "Cooldown active" in result.skipped["all"]
    
    def test_valence_dampening(self):
        """Test valence dampening reduces update magnitude."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.75,  # 0.25 change, won't hit max_update_per_cycle=0.2 clamp
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        config = PhiFeedbackConfig(max_update_per_cycle=0.5)  # Disable clamp for this test
        
        # With negative valence, update should be dampened
        result_dampened = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=-0.5,
            config=config,
        )
        
        # Without dampening
        result_undampened = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
            config=config,
        )
        
        assert "architectural_clarity" in result_dampened.updates
        assert "architectural_clarity" in result_undampened.updates
        # Dampened update should be smaller
        assert result_dampened.updates["architectural_clarity"] < result_undampened.updates["architectural_clarity"]
    
    def test_long_term_coherence_from_crystallized(self):
        """Test long_term_coherence update from crystallized concepts."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.3,
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        crystallized = [
            {"concept_id": "c1", "stability_score": 0.9},
            {"concept_id": "c2", "stability_score": 0.85},
        ]
        
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=crystallized,
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
        )
        
        assert "long_term_coherence" in result.updates
        assert result.updates["long_term_coherence"] > 0.5
        assert "Crystallized=2" in result.reasons["long_term_coherence"]
    
    def test_no_coherence_update_without_crystallized(self):
        """Test no long_term_coherence update without crystallized concepts."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.3,
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
        )
        
        assert "long_term_coherence" not in result.updates
        assert "long_term_coherence" in result.skipped
        assert "No crystallized concepts" in result.skipped["long_term_coherence"]
    
    def test_exploratory_from_mice(self):
        """Test exploratory_A_W update from MICE count."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.03,  # Below min_phi_for_architectural=0.05, won't trigger architectural_clarity
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        mice = [
            {"phi": 0.4, "elements": [0, 1]},
            {"phi": 0.5, "elements": [2, 3]},
            {"phi": 0.6, "elements": [4, 0]},
            {"phi": 0.7, "elements": [1, 2]},  # 4 MICE above 0.3 -> rate=0.8, delta=0.3 > threshold
        ]
        
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=mice,
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
        )
        
        assert "exploratory_A_W" in result.updates
        assert result.updates["exploratory_A_W"] != 0.5
        assert "MICE>0.3=4" in result.reasons["exploratory_A_W"]
    
    def test_max_update_clamp(self):
        """Test max update per cycle is clamped."""
        prers = {"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5}
        phi_result = PhiResult(
            phi=0.9,  # Large jump
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        config = PhiFeedbackConfig(max_update_per_cycle=0.2)
        result = compute_phi_feedback(
            prers_scores=prers,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            current_cycle=1,
            last_feedback_cycle=-999,
            valence=0.0,
            config=config,
        )
        
        assert "architectural_clarity" in result.updates
        # Should be clamped to 0.5 + 0.2 = 0.7 max
        assert result.updates["architectural_clarity"] <= 0.7


class TestApplyPhiFeedback:
    """Tests for apply_phi_feedback async function."""
    
    @pytest.mark.asyncio
    async def test_apply_updates_state_vector(self):
        """Test apply_phi_feedback updates state vector."""
        state_vector = MockStateVector(
            prers_scores={"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5},
            valence=0.0,
        )
        phi_result = PhiResult(
            phi=0.8,
            mice=[{"phi": 0.4, "elements": [0, 1]}],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        crystallized = [{"concept_id": "c1", "stability_score": 0.9}]
        
        result = await apply_phi_feedback(
            state_vector=state_vector,
            phi_result=phi_result,
            mice=phi_result.mice,
            crystallized_concepts=crystallized,
            dream_cycle_count=1,
        )
        
        assert "architectural_clarity" in result.updates
        assert state_vector.prers_scores["architectural_clarity"] == result.updates["architectural_clarity"]
        assert state_vector._last_phi_feedback_cycle == 1
        assert len(state_vector.phi_history) == 1
        assert state_vector.phi_history[0]["cycle"] == 1
        assert state_vector.phi_history[0]["phi"] == 0.8
    
    @pytest.mark.asyncio
    async def test_no_update_no_history(self):
        """Test no phi_history entry when no updates applied."""
        state_vector = MockStateVector(
            prers_scores={"architectural_clarity": 0.5, "long_term_coherence": 0.5, "exploratory_A_W": 0.5},
            valence=0.0,
        )
        phi_result = PhiResult(
            phi=0.51,  # Too small change
            mice=[],
            computation_time_ms=5.0,
            subsets_evaluated=26,
            partitions_evaluated=90
        )
        
        result = await apply_phi_feedback(
            state_vector=state_vector,
            phi_result=phi_result,
            mice=[],
            crystallized_concepts=[],
            dream_cycle_count=1,
        )
        
        assert result.updates == {}
        assert state_vector._last_phi_feedback_cycle == -999  # Unchanged
        assert len(state_vector.phi_history) == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])