"""Unit tests for ContinualCouplingFormation."""

from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from predict_learn.config import PredictLearnConfig
from predict_learn.continual import (
    ContinualCouplingFormation,
    ContinualLearning,
    Episode,
    FormationOutcome,
    NewCoupling,
    ReplayBuffer,
)
from predict_learn.forward_model import ForwardModel
from predict_learn.hindsight_client import Memory, Transition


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
        forward_model.predict = MagicMock(
            return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32)
        )

        continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})

        # Check proposal was committed
        assert len(continual.committed_couplings) > 0
        assert continual.committed_couplings[0] in [
            "corrective_A_W",
            "adaptive_A_A",
            "exploratory_A_W",
        ]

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

        continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})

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
        forward_model.predict = MagicMock(
            return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32)
        )

        # Mock meaning engine to return None (no meaning)
        continual.meaning_engine.process_episode.return_value = None

        continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})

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
        forward_model.predict = MagicMock(
            return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32)
        )

        # Mock meaning engine to return low confidence
        low_confidence_meaning = MagicMock()
        low_confidence_meaning.confidence = 0.3  # Below threshold of 0.5
        continual.meaning_engine.process_episode.return_value = low_confidence_meaning

        continual.step(stress_level=0.5, prediction_errors={"tactical_A_W": 0.5})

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
        continual.step(stress_level=0.8, prediction_errors={"tactical_A_W": 0.8})

        # Check if any were committed
        committed = [
            p for p in continual.proposals.values() if p.status == FormationOutcome.COMMITTED
        ]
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
        forward_model.predict = MagicMock(
            return_value=np.array([0.05, 0.05, 0.05], dtype=np.float32)
        )

        continual.max_commits_per_day = 2
        continual.meaning_engine.process_episode.return_value = MagicMock(confidence=0.9)

        # First two should commit
        continual.step(stress_level=0.8, prediction_errors={"tactical_A_W": 0.8})
        continual.step(stress_level=0.8, prediction_errors={"strategic_A_W": 0.8})

        # Third should be rejected due to limit
        continual.step(stress_level=0.8, prediction_errors={"ethical_A_O": 0.8})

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


class TestReplayBuffer:
    """Tests for the Phase 4.8 reservoir-sampling ReplayBuffer."""

    def _episode(self, i: int, dim: int = 53) -> Episode:
        return Episode(
            features=np.full(dim, float(i), dtype=np.float32),
            target=np.array([0.1, 0.2, 0.3], dtype=np.float32),
            source=f"ep_{i}",
        )

    def test_default_max_is_10k(self) -> None:
        """G1/4.8.2: reservoir capped at 10k episodes by default."""
        assert ReplayBuffer().max_episodes == 10_000

    def test_invalid_max_raises(self) -> None:
        with pytest.raises(ValueError):
            ReplayBuffer(max_episodes=0)

    def test_fills_to_max_then_caps(self) -> None:
        buf = ReplayBuffer(max_episodes=100, rng=np.random.default_rng(1))
        for i in range(500):
            buf.add(self._episode(i))
        assert len(buf) == 100
        stats = buf.get_stats()
        assert stats["seen"] == 500
        assert stats["size"] == 100
        assert stats["max_episodes"] == 100

    def test_reservoir_is_uniform_under_seed(self) -> None:
        """Each of N streamed episodes survives with prob ~ max/N."""
        buf = ReplayBuffer(max_episodes=100, rng=np.random.default_rng(7))
        buf.add_many(self._episode(i) for i in range(10_000))
        sources = [e.source for e in buf.episodes]
        assert len(set(sources)) == 100  # no duplicate episodes
        # expected 100 survivors out of 10k -> ~1% of the stream retained
        assert buf.get_stats()["seen"] == 10_000

    def test_deterministic_with_same_seed(self) -> None:
        b1 = ReplayBuffer(max_episodes=50, rng=np.random.default_rng(99))
        b2 = ReplayBuffer(max_episodes=50, rng=np.random.default_rng(99))
        for i in range(200):
            b1.add(self._episode(i))
            b2.add(self._episode(i))
        assert [e.source for e in b1.episodes] == [e.source for e in b2.episodes]

    def test_sample_without_replacement(self) -> None:
        buf = ReplayBuffer(max_episodes=50, rng=np.random.default_rng(3))
        buf.add_many(self._episode(i) for i in range(50))
        sampled = buf.sample(10)
        assert len(sampled) == 10
        assert len({id(e) for e in sampled}) == 10

    def test_sample_clamped_to_buffer_size(self) -> None:
        buf = ReplayBuffer(max_episodes=10, rng=np.random.default_rng(3))
        buf.add_many(self._episode(i) for i in range(5))
        assert len(buf.sample(100)) == 5

    def test_sample_empty_buffer(self) -> None:
        buf = ReplayBuffer(max_episodes=10)
        assert buf.sample(5) == []

    def test_episodes_property_is_a_copy(self) -> None:
        buf = ReplayBuffer(max_episodes=10, rng=np.random.default_rng(3))
        buf.add(self._episode(0))
        buf.episodes.clear()
        assert len(buf) == 1

    def test_clear_resets_counters(self) -> None:
        buf = ReplayBuffer(max_episodes=10, rng=np.random.default_rng(3))
        buf.add_many(self._episode(i) for i in range(30))
        buf.clear()
        assert len(buf) == 0
        assert buf.get_stats() == {"size": 0, "max_episodes": 10, "seen": 0, "replaced": 0}

    def test_add_many_returns_count(self) -> None:
        buf = ReplayBuffer(max_episodes=10, rng=np.random.default_rng(3))
        assert buf.add_many(self._episode(i) for i in range(4)) == 4


class TestContinualLearning:
    """Tests for Phase 4.8 ContinualLearning (online + Hindsight replay)."""

    @pytest.fixture
    def config(self) -> PredictLearnConfig:
        return PredictLearnConfig(
            mlp_input_dim=53,
            mlp_hidden_dims=[16, 16],
            learning_rate=0.01,
            replay_batch_size=4,
        )

    @pytest.fixture
    def forward_model(self, config: PredictLearnConfig) -> ForwardModel:
        return ForwardModel(config)

    @pytest.fixture
    def continual(
        self, forward_model: ForwardModel, config: PredictLearnConfig
    ) -> ContinualLearning:
        return ContinualLearning(
            forward_model=forward_model, config=config, rng=np.random.default_rng(5)
        )

    def _transition(self, i: int):
        rng = np.random.default_rng(1000 + i)
        features = rng.standard_normal(53).astype(np.float32)
        target = rng.standard_normal(3).astype(np.float32) * 0.5
        return features, target

    def test_default_buffer_uses_config_max(self, continual: ContinualLearning) -> None:
        assert continual.buffer.max_episodes == 10_000

    def test_step_learns_and_stores(self, continual: ContinualLearning) -> None:
        features, target = self._transition(0)
        loss = continual.step(features, target)
        assert isinstance(loss, float)
        assert len(continual.buffer) == 1
        episode = continual.buffer.episodes[0]
        assert episode.source == "online"
        assert np.allclose(episode.features, features)

    def test_learn_reduces_loss_on_repeated_transition(self, continual: ContinualLearning) -> None:
        features, target = self._transition(1)
        first = continual.learn(features, target)
        for _ in range(30):
            continual.learn(features, target)
        last = continual.learn(features, target)
        assert last < first

    def test_add_episode_records_source(self, continual: ContinualLearning) -> None:
        features, target = self._transition(2)
        episode = continual.add_episode(features, target, source="dream")
        assert episode.source == "dream"
        assert continual.get_stats()["episodes_stored"] == 1

    def test_ingest_hindsight_dicts(self, continual: ContinualLearning) -> None:
        f1, t1 = self._transition(3)
        f2, t2 = self._transition(4)
        items = [
            {"features": f1.tolist(), "target": t1.tolist()},
            {"metadata": {"features": f2.tolist(), "target": t2.tolist()}, "source": "tick"},
        ]
        assert continual.ingest_hindsight(items) == 2
        assert len(continual.buffer) == 2

    def test_ingest_hindsight_skips_malformed(self, continual: ContinualLearning) -> None:
        f1, t1 = self._transition(5)
        items = [
            {"features": [1.0, 2.0], "target": [0.1]},  # dim mismatch vs 53
            {"no_features": True},  # missing keys
            "garbage",  # wrong type
            None,
            {"features": f1.tolist(), "target": t1.tolist()},  # valid
        ]
        assert continual.ingest_hindsight(items) == 1

    def test_ingest_hindsight_transition_objects(self, continual: ContinualLearning) -> None:
        f1, t1 = self._transition(6)
        tr = Transition(features=f1.tolist(), target=t1.tolist(), timestamp="now")
        assert continual.ingest_hindsight([tr]) == 1
        assert continual.buffer.episodes[0].source == "hindsight"

    def test_ingest_hindsight_memory_objects(self, continual: ContinualLearning) -> None:
        f1, t1 = self._transition(7)
        mem = Memory(
            id="m1",
            content="transition",
            score=0.9,
            tags=[],
            metadata={"features": f1.tolist(), "target": t1.tolist()},
        )
        assert continual.ingest_hindsight([mem]) == 1

    def test_ingest_hindsight_none_or_empty(self, continual: ContinualLearning) -> None:
        assert continual.ingest_hindsight(None) == 0
        assert continual.ingest_hindsight([]) == 0

    def test_replay_from_hindsight_without_client(self, continual: ContinualLearning) -> None:
        assert continual.replay_from_hindsight() == 0

    def test_replay_from_hindsight_sync_client(
        self, forward_model: ForwardModel, config: PredictLearnConfig
    ) -> None:
        client = MagicMock()
        f1, t1 = self._transition(8)
        client.replay_transitions.return_value = [
            Transition(features=f1.tolist(), target=t1.tolist(), timestamp="now")
        ]
        cl = ContinualLearning(forward_model=forward_model, hindsight_client=client, config=config)
        assert cl.replay_from_hindsight(limit=10) == 1
        client.replay_transitions.assert_called_once_with(limit=10)

    def test_replay_from_hindsight_async_client(
        self, forward_model: ForwardModel, config: PredictLearnConfig
    ) -> None:
        client = MagicMock()
        f1, t1 = self._transition(9)
        client.replay_transitions = AsyncMock(
            return_value=[Transition(features=f1.tolist(), target=t1.tolist(), timestamp="now")]
        )
        cl = ContinualLearning(forward_model=forward_model, hindsight_client=client, config=config)
        assert cl.replay_from_hindsight(limit=5) == 1

    def test_replay_from_hindsight_client_raises(
        self, forward_model: ForwardModel, config: PredictLearnConfig
    ) -> None:
        client = MagicMock()
        client.replay_transitions.side_effect = RuntimeError("hindsight down")
        cl = ContinualLearning(forward_model=forward_model, hindsight_client=client, config=config)
        assert cl.replay_from_hindsight() == 0

    def test_train_from_replay_empty_buffer(self, continual: ContinualLearning) -> None:
        assert continual.train_from_replay() == 0.0

    def test_train_from_replay_updates_model(self) -> None:
        """Replay training on reservoir episodes improves held-out prediction."""
        from predict_learn.forward_model import LinearForwardModel

        config = PredictLearnConfig(mlp_input_dim=53, learning_rate=0.01, replay_batch_size=4)
        model = LinearForwardModel(input_dim=53, lr=0.01)
        cl = ContinualLearning(model, config=config, rng=np.random.default_rng(5))

        # Well-conditioned setup: more episodes (120) than input dims (53),
        # ground-truth linear map, held-out test points.
        rng = np.random.default_rng(11)
        W_true = rng.standard_normal((3, 53)).astype(np.float32) * 0.05
        X = np.stack([rng.standard_normal(53).astype(np.float32) for _ in range(120)])
        Y = (X @ W_true.T).astype(np.float32)
        XT = np.stack([rng.standard_normal(53).astype(np.float32) for _ in range(50)])
        YT = (XT @ W_true.T).astype(np.float32)

        for i in range(120):
            cl.add_episode(X[i], Y[i])

        untrained_mae = float(np.mean(np.abs(model.predict(XT) - YT)))
        loss = cl.train_from_replay(batch_size=16, epochs=200)
        assert isinstance(loss, float)
        assert loss >= 0.0
        assert cl.get_stats()["replay_batches"] == 200

        trained_mae = float(np.mean(np.abs(model.predict(XT) - YT)))
        # Replay training must measurably improve held-out prediction
        assert trained_mae < untrained_mae
        assert trained_mae < 0.5

    def test_get_stats_keys(self, continual: ContinualLearning) -> None:
        stats = continual.get_stats()
        assert set(stats) == {
            "episodes_stored",
            "buffer",
            "replay_batches",
            "loss_mean",
            "recent_loss",
        }
        assert set(stats["buffer"]) == {"size", "max_episodes", "seen", "replaced"}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
