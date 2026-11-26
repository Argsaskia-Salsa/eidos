import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from temporal_store.config import TemporalStoreConfig
from temporal_store.reconcile import reconcile
from temporal_store.store import TemporalStore


class TestTemporalStoreIntegration:
    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        try:
            db_path.unlink(missing_ok=True)
        except PermissionError:
            pass

    @pytest.fixture
    def config(self, temp_db):
        config = TemporalStoreConfig()
        config.db_path = temp_db
        config.hindsight_url = "http://localhost:8888"
        config.hindsight_bank = "hermes"
        config.tag_batches = ["prediction", "forward_model", "autonomous_tick"]
        config.alert_tags = ["speech", "deadline", "meeting", "clan"]
        return config

    @pytest.mark.asyncio
    async def test_predict_learn_retain_dual_write(self, config):
        """Test that predict-learn retain results in dual-write to temporal store."""
        store = TemporalStore(config.db_path)

        prediction_content = (
            "Prediction: User will attend meeting\n"
            "Valence: 0.8\nArousal: 0.5\nClarity: 0.9\nConfidence: 0.7"
        )
        mock_results = [{
            "content": prediction_content,
            "occurred_at": datetime.now(UTC).isoformat(),
            "tags": ["prediction", "forward_model", "autonomous_tick"],
            "metadata": {"valence": "0.8", "confidence": "0.7"},
        }]

        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=mock_results),
        ):
            report = await reconcile(config)

        assert report.missing_in_temporal == 1
        assert report.fixed == 1

        # Verify the fact was written with correct tags
        import hashlib
        content_hash = hashlib.sha256(prediction_content.encode()).hexdigest()
        fact = store.get_by_hash(content_hash)
        assert fact is not None
        assert fact["source"] == "hindsight_reconcile"
        assert "prediction" in fact["tags"]
        assert "forward_model" in fact["tags"]

        store.close()

    @pytest.mark.asyncio
    async def test_reconciliation_zero_data_loss(self, config):
        """Test that reconciliation doesn't lose data."""
        store = TemporalStore(config.db_path)

        # Add facts to temporal store
        now = datetime.now(UTC)
        store.write_fact("Fact 1", now, ["prediction"], status="active", source="hindsight")
        store.write_fact("Fact 2", now, ["forward_model"], status="active", source="hindsight")
        store.write_fact("Fact 3", now, ["autonomous_tick"], status="active", source="manual")

        # Mock hindsight to return only Fact 1 and Fact 2
        # (Fact 3 is manual, not in hindsight)
        mock_results = [
            {
                "content": "Fact 1",
                "occurred_at": now.isoformat(),
                "tags": ["prediction"],
                "metadata": {},
            },
            {
                "content": "Fact 2",
                "occurred_at": now.isoformat(),
                "tags": ["forward_model"],
                "metadata": {},
            },
        ]

        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=mock_results),
        ):
            report = await reconcile(config)

        # Fact 1 and 2 should match, Fact 3 should be orphaned
        assert report.orphaned_in_temporal == 1
        assert report.missing_in_temporal == 0

        # Verify all facts still exist in temporal store
        assert len(store.all_hashes()) == 3

        store.close()

    @pytest.mark.asyncio
    async def test_forward_model_replay_loads_data(self, config):
        """Test that forward model replay can load data from temporal store."""
        store = TemporalStore(config.db_path)

        # Add some forward model transitions
        now = datetime.now(UTC)
        transitions = [
            {
                "state": {"valence": 0.1, "arousal": 0.2},
                "action": {"type": "speak", "content": "Hello"},
                "next_state": {"valence": 0.3, "arousal": 0.4},
                "reward": 0.5,
            },
            {
                "state": {"valence": 0.3, "arousal": 0.4},
                "action": {"type": "move", "direction": "left"},
                "next_state": {"valence": 0.2, "arousal": 0.3},
                "reward": 0.1,
            },
        ]

        for i, t in enumerate(transitions):
            import json
            content = json.dumps(t)
            store.write_fact(
                content, now, ["forward_model", "autonomous_tick"], source="predict_learn"
            )

        # Verify we can query them
        results = store.query(tags_any=["forward_model"], limit=100)
        assert len(results) == 2

        # Verify we can get by hash
        for r in results:
            fact = store.get_by_hash(r["content_hash"])
            assert fact is not None

        store.close()
