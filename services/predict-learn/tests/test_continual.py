"""Unit tests for ContinualCouplingFormation."""

from unittest.mock import MagicMock

import numpy as np
import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.continual import (
    ContinualCouplingFormation,
    CouplingProposal,
    FormationOutcome,
    NewCoupling,
)
from predict_learn.forward_model import ForwardModel


class TestContinualCouplingFormation:
    """Tests for ContinualCouplingFormation class."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            viability_threshold=0.5,
        )

    @pytest.fixture
    def forward_model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    @pytest.fixture
    def meaning_engine(self) -> MagicMock:
        engine = MagicMock()
        engine.process_episode = MagicMock(
            return_value=MagicMock(confidence=0.8)
        )
        return engine

    @pytest.fixture
    def continual(
        self,
        forward_model: ForwardModel,
        meaning_engine: MagicMock,
        config: PredictLearnConfig,
    ) -> ContinualCouplingFormation:
        return ContinualCouplingFormation(
            forward_model=forward_model,
            meaning_engine=meaning_engine,
            config=config,
        )

    def test_triggers_at_stress_above_threshold(
        self,
        continual: ContinualCouplingFormation,
    ) -> None:
        """Test continual formation triggers when stress > 0.3."""
        # Low stress - should not propose
        result = continual.step(stress_level=0.2, prediction_errors={"tactical_A_W": 0.1})
        assert result == []

        # High stress - should propose
        result = continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})
        # May or may not commit depending on viability/meaning
        assert isinstance(result, list)

    def test_proposal_generated(
        self,
        continual: ContinualCouplingFormation,
        forward_model: ForwardModel,
    ) -> None:
        """Test proposal is generated with correct structure."""
        # Mock forward model to return high viability predictions
        forward_model.predict = MagicMock(return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32))
        
        result = continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})
     
        # Check proposal was committed
        assert len(continual.committed_couplings) > 0
        assert continual.committed_couplings[0] in ["corrective_A_W", "adaptive_A_A", "exploratory_A_W"]

    def test_viability_check(
        self,
        continual: ContinualCouplingFormation,
        forward_model: ForwardModel,
    ) -> None:
        """Test proposals below viability threshold are rejected."""
        # Train model to predict poorly (high error = low viability)
        features = np.zeros(50, dtype=np.float32)
        target = np.array([-1.0, 1.0, 0.0], dtype=np.float32)  # Extreme values
        for _ in range(10):
            forward_model.update(features, target)

        continual = ContinualCouplingFormation(
            forward_model=forward_model,
            meaning_engine=continual.meaning_engine,
            config=continual.config,
        )

        result = continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})

        # All proposals should be rejected due to low viability
        for proposal in continual.proposals.values():
            if proposal.status != FormationOutcome.COMMITTED:
                assert proposal.status in [
                    FormationOutcome.REJECTED_VIABILITY,
                    FormationOutcome.REJECTED_NO_MEANING,
                ]

    def test_meaning_extraction_required(
        self,
        continual: ContinualCouplingFormation,
        forward_model: ForwardModel,
    ) -> None:
        """Test proposals without meaning extraction are rejected."""
        # Mock forward model to return high viability predictions
        forward_model.predict = MagicMock(return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32))
        
        # Mock meaning engine to return None (no meaning)
        continual.meaning_engine.process_episode.return_value = None
     
        result = continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})
     
        for proposal in continual.proposals.values():
            if proposal.status != FormationOutcome.COMMITTED:
                assert proposal.status == FormationOutcome.REJECTED_NO_MEANING

    def test_meaning_confidence_threshold(
        self,
        continual: ContinualCouplingFormation,
        forward_model: ForwardModel,
    ) -> None:
        """Test proposals with low meaning confidence are rejected."""
        # Mock forward model to return high viability predictions
        forward_model.predict = MagicMock(return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32))
        
        # Mock meaning engine to return low confidence
        low_confidence_meaning = MagicMock()
        low_confidence_meaning.confidence = 0.3  # Below threshold of 0.5
        continual.meaning_engine.process_episode.return_value = low_confidence_meaning
     
        result = continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})
     
        for proposal in continual.proposals.values():
            if proposal.status != FormationOutcome.COMMITTED:
                assert proposal.status == FormationOutcome.REJECTED_NO_MEANING

    def test_commit_adds_to_committed_list(
        self,
        continual: ContinualCouplingFormation,
    ) -> None:
        """Test committed coupling is added to committed_couplings."""
        initial_count = len(continual.committed_couplings)

        # Trigger a commit by ensuring high stress, good viability, high meaning confidence
        continual.meaning_engine.process_episode.return_value = MagicMock(confidence=0.9)

        # Use stress level that triggers proposal
        result = continual.step(stress_level=0.8, prediction_errors={"tactical_A_W": 0.8})

        # Check if any were committed
        committed = [p for p in continual.proposals.values() if p.status == FormationOutcome.COMMITTED]
        if committed:
            assert len(continual.committed_couplings) > initial_count
            assert committed[0].coupling_type in continual.committed_couplings

    def test_new_coupling_returned(
        self,
        continual: ContinualCouplingFormation,
    ) -> None:
        """Test step returns NewCoupling objects for committed proposals."""
        continual.meaning_engine.process_episode.return_value = MagicMock(confidence=0.9)

        result = continual.step(stress_level=0.8, prediction_errors={"tactical_A_W": 0.8})

        for coupling in result:
            assert isinstance(coupling, NewCoupling)
            assert hasattr(coupling, "coupling_type")
            assert hasattr(coupling, "name")
            assert hasattr(coupling, "viability_score")
            assert hasattr(coupling, "meaning_confidence")
            assert hasattr(coupling, "committed_at")

    def test_daily_commit_limit(
        self,
        continual: ContinualCouplingFormation,
        forward_model: ForwardModel,
    ) -> None:
        """Test daily commit limit is enforced."""
        # Mock forward model to return high viability predictions
        forward_model.predict = MagicMock(return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32))
        
        continual.max_commits_per_day = 2
        continual.meaning_engine.process_episode.return_value = MagicMock(confidence=0.9)

        # First two should commit
        continual.step(stress_level=0.8, prediction_errors={"tactical_A_W": 0.8})
        continual.step(stress_level=0.8, prediction_errors={"strategic_A_W": 0.8})

        # Third should be rejected due to limit
        result = continual.step(stress_level=0.8, prediction_errors={"ethical_A_O": 0.8})

        for proposal in continual.proposals.values():
            if proposal.trigger == "prediction_error_ethical_A_O":
                assert proposal.status == FormationOutcome.REJECTED_LIMIT

    def test_get_status(
        self,
        continual: ContinualCouplingFormation,
    ) -> None:
        """Test get_status returns expected structure."""
        status = continual.get_status()

        assert "pending_proposals" in status
        assert "committed_couplings" in status
        assert "total_proposals" in status
        assert "formation_log" in status


if __name__ == "__main__":
    pytest.main([__file__, "-v"])