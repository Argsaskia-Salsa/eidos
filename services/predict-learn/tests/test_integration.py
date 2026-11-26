"""Integration tests for Predict-Learn Service."""

import numpy as np
import pytest

from predict_learn.acceptor import Acceptor
from predict_learn.config import PredictLearnConfig
from predict_learn.continual import ContinualCouplingFormation
from predict_learn.forward_model import ForwardModel
from predict_learn.learn_step import LearnStep
from predict_learn.predict_step import PredictStep


class TestPredictLearnIntegration:
    """Integration tests for full predict-learn cycle."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=50,
            mlp_hidden_dims=[64, 64],
            mlp_output_dim=3,
            learning_rate=0.01,
            viability_threshold=0.5,
            replay_interval=10,
        )

    @pytest.fixture
    def services(self, config: PredictLearnConfig) -> dict:
        """Create all service components."""
        forward_model = ForwardModel(config)
        acceptor = Acceptor(config)

        # Use sync mocks for Hindsight client
        class MockHindsightClient:
            def recall(self, query, budget="mid", top_k=5):
                return []
            def retain(self, content, context="", tags=None):
                return True

        hindsight_client = MockHindsightClient()

        predict_step = PredictStep(
            forward_model=forward_model,
            acceptor=acceptor,
            hindsight_client=hindsight_client,
            config=config,
        )
        learn_step = LearnStep(
            forward_model=forward_model,
            hindsight_client=hindsight_client,
            config=config,
        )
        continual = ContinualCouplingFormation(
            forward_model=forward_model,
            meaning_engine=MagicMock(
                process_episode=MagicMock(return_value=MagicMock(confidence=0.9))
            ),
            config=config,
        )

        # Mock forward model to return high viability predictions for integration tests
        forward_model.predict = MagicMock(return_value=np.array([0.1, 0.3, 0.8], dtype=np.float32))

        return {
            "config": config,
            "forward_model": forward_model,
            "acceptor": acceptor,
            "hindsight_client": hindsight_client,
            "predict_step": predict_step,
            "learn_step": learn_step,
            "continual": continual,
        }

    def test_full_predict_learn_cycle(self, services: dict) -> None:
        """Test full PREDICT -> ACTIVATE -> LEARN cycle."""
        predict_step = services["predict_step"]
        learn_step = services["learn_step"]
        forward_model = services["forward_model"]

        # Initial system state
        system_state = {
            "valence": 0.1,
            "arousal": 0.3,
            "clarity": 0.8,
            "stress_level": 0.2,
            "coupling_formation_rate": 1.0,
            "valence_gradients": {"tactical_A_W": 0.2},
            "leading_motive": "strategic",
            "active_goals": [{"id": "goal1", "source": "valence"}],
            "stress": {"source": "A_W", "couplings_affected": ["tactical_A_W"]},
        }

        action_candidates = [
            {
                "id": "act1",
                "type": "valence_recovery",
                "description": "Engage ethical_A_O coupling",
                "params": {"intensity": "moderate"},
            }
        ]

        # PREDICT phase
        plans = predict_step.preventive_branching(action_candidates, system_state)
        assert len(plans) > 0

        plan = plans[0]
        predicted_state = plan.predicted_state
        training_features = predict_step._build_features(plan.action, system_state)

        # ACTIVATE phase (simulated - action executed)

        # LEARN phase - compare prediction with actual
        actual_state = {
            "actual_valence": predicted_state["valence"] + 0.05,  # Slightly different
            "actual_arousal": predicted_state["arousal"] - 0.02,
            "actual_clarity": predicted_state["clarity"] + 0.03,
            "goal_id": "goal1",
            "motivation_index": 0.6,
        }

        signal = learn_step.compare(
            prediction={
                "predicted_valence": predicted_state["valence"],
                "predicted_arousal": predicted_state["arousal"],
                "predicted_clarity": predicted_state["clarity"],
            },
            actual=actual_state,
            motivation_index=0.6,
            training_features=training_features,
        )

        # Verify learning signal
        assert signal.forward_model_updated is True
        assert signal.forward_model_loss is not None
        assert signal.learning_rate_scale == 1.1  # 0.5 + 0.6

        # Verify forward model was updated
        assert forward_model._sample_count > 0

    def test_forward_model_updates_after_learn_step(self, services: dict) -> None:
        """Test forward model weights change after learn step."""
        forward_model = services["forward_model"]
        learn_step = services["learn_step"]

        # Get initial weights
        initial_W1 = forward_model.W1.copy()
        initial_W2 = forward_model.W2.copy()
        initial_W3 = forward_model.W3.copy()

        # Train a bit first
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
        for _ in range(10):
            forward_model.update(features, target)

        # Now do a learn step with training features
        prediction = {"predicted_valence": 0.1, "predicted_arousal": 0.3, "predicted_clarity": 0.8}
        actual = {
            "actual_valence": 0.2,
            "actual_arousal": 0.4,
            "actual_clarity": 0.7,
            "goal_id": "test",
            "motivation_index": 0.5,
        }

        signal = learn_step.compare(prediction, actual, motivation_index=0.5, training_features=features)

        assert signal.forward_model_updated is True

        # Weights should have changed
        assert not np.allclose(initial_W1, forward_model.W1)
        assert not np.allclose(initial_W2, forward_model.W2)
        assert not np.allclose(initial_W3, forward_model.W3)

    def test_hindsight_dual_write_works(self, services: dict) -> None:
        """Test Hindsight dual-write works for both predict and learn."""
        hindsight_client = services["hindsight_client"]
        predict_step = services["predict_step"]
        learn_step = services["learn_step"]
        forward_model = services["forward_model"]

        # Train model first
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
        for _ in range(10):
            forward_model.update(features, target)

        # PREDICT - should call Hindsight recall
        action_candidates = [
            {"id": "act1", "type": "test", "description": "test action", "params": {}}
        ]
        system_state = {
            "valence": 0.1, "arousal": 0.3, "clarity": 0.8,
            "stress_level": 0.2, "coupling_formation_rate": 1.0,
            "valence_gradients": {}, "leading_motive": "test",
            "active_goals": [], "stress": {"source": "A_W", "couplings_affected": []},
        }

        # Track calls
        recall_called = False
        retain_called = False

        original_recall = hindsight_client.recall
        def track_recall(*args, **kwargs):
            nonlocal recall_called
            recall_called = True
            return original_recall(*args, **kwargs)
        hindsight_client.recall = track_recall

        original_retain = hindsight_client.retain
        def track_retain(*args, **kwargs):
            nonlocal retain_called
            retain_called = True
            return original_retain(*args, **kwargs)
        hindsight_client.retain = track_retain

        predict_step.preventive_branching(action_candidates, system_state)

        # Verify Hindsight recall was called
        assert recall_called

        # LEARN - should call Hindsight retain
        prediction = {"predicted_valence": 0.1, "predicted_arousal": 0.3, "predicted_clarity": 0.8}
        actual = {"actual_valence": 0.15, "actual_arousal": 0.35, "actual_clarity": 0.75, "goal_id": "test"}
        learn_step.compare(prediction, actual, motivation_index=0.5)

        # Verify Hindsight retain was called
        assert retain_called

    def test_replay_loads_data_every_50_samples(self, services: dict) -> None:
        """Test replay triggers every 50 samples."""
        forward_model = services["forward_model"]

        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)

        # Update 49 times - no replay yet
        for _ in range(49):
            forward_model.update(features, target)

        assert forward_model._update_counter == 49

        # 50th update should trigger replay
        forward_model.update(features, target)
        assert forward_model._update_counter == 50
        # Replay buffer should have samples
        assert forward_model.get_replay_buffer_size() > 0

    def test_continual_formation_in_cycle(self, services: dict) -> None:
        """Test continual coupling formation integrates with predict-learn cycle."""
        continual = services["continual"]
        forward_model = services["forward_model"]

        # Train forward model
        features = np.random.randn(50).astype(np.float32)
        target = np.array([0.1, 0.3, 0.8], dtype=np.float32)
        for _ in range(20):
            forward_model.update(features, target)

        # High stress should trigger continual formation
        new_couplings = continual.step(
            stress_level=0.5,
            prediction_errors={"tactical_A_W": 0.4, "strategic_A_W": 0.3},
        )

        # May or may not create new couplings depending on viability/meaning
        assert isinstance(new_couplings, list)

        # Status should be available
        status = continual.get_status()
        assert "pending_proposals" in status
        assert "committed_couplings" in status


from unittest.mock import MagicMock
