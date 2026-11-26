import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from temporal_store.config import TemporalStoreConfig
from temporal_store.reconcile import ReconciliationReport, reconcile
from temporal_store.store import TemporalStore


class TestReconciliation:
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
        config.tag_batches = ["test_tag"]
        config.alert_tags = ["alert_tag"]
        return config

    def test_reconciliation_report_creation(self):
        report = ReconciliationReport(timestamp=datetime.now(UTC))
        assert report.missing_in_temporal == 0
        assert report.orphaned_in_temporal == 0
        assert report.status_mismatch == 0
        assert report.hash_collision == 0
        assert report.fixed == 0
        assert report.errors == []

    def test_reconciliation_report_to_dict(self):
        report = ReconciliationReport(
            timestamp=datetime.now(UTC),
            missing_in_temporal=5,
            orphaned_in_temporal=2,
            status_mismatch=1,
            fixed=5,
            errors=["error1"],
        )
        d = report.to_dict()
        assert d["missing_in_temporal"] == 5
        assert d["orphaned_in_temporal"] == 2
        assert d["status_mismatch"] == 1
        assert d["fixed"] == 5
        assert d["errors"] == ["error1"]

    @pytest.mark.asyncio
    async def test_reconcile_missing_in_temporal_backfilled(self, config):
        store = TemporalStore(config.db_path)

        mock_results = [{
            "content": "Hindsight only fact",
            "occurred_at": datetime.now(UTC).isoformat(),
            "tags": ["test_tag"],
            "metadata": {},
        }]

        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=mock_results),
        ):
            report = await reconcile(config)

        assert report.missing_in_temporal == 1
        assert report.fixed == 1

        # Verify it was backfilled
        import hashlib
        content_hash = hashlib.sha256(b"Hindsight only fact").hexdigest()
        fact = store.get_by_hash(content_hash)
        assert fact is not None
        assert fact["source"] == "hindsight_reconcile"

        store.close()

    @pytest.mark.asyncio
    async def test_reconcile_orphaned_in_temporal_flagged(self, config):
        store = TemporalStore(config.db_path)

        # Add a fact to temporal store that doesn't exist in hindsight
        now = datetime.now(UTC)
        store.write_fact("Orphaned fact", now, ["test_tag"], source="manual")

        # Mock hindsight to return empty
        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=[]),
        ):
            report = await reconcile(config)

        assert report.orphaned_in_temporal == 1

        store.close()

    @pytest.mark.asyncio
    async def test_reconcile_status_mismatch_alerted(self, config):
        store = TemporalStore(config.db_path)

        now = datetime.now(UTC)
        content = "Status mismatch fact"

        # Write to temporal store with status "closed"
        store.write_fact(content, now, ["alert_tag"], status="closed", source="hindsight")

        # Mock hindsight to return same content with "active" status
        mock_results = [{
            "content": content,
            "occurred_at": now.isoformat(),
            "tags": ["alert_tag"],
            "metadata": {"status": "active"},
        }]

        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=mock_results),
        ):
            report = await reconcile(config)

        assert report.status_mismatch == 1

        store.close()

    @pytest.mark.asyncio
    async def test_reconcile_no_status_mismatch_for_non_alert_tags(self, config):
        store = TemporalStore(config.db_path)

        now = datetime.now(UTC)
        content = "Non-alert status mismatch"

        # Write to temporal store with status "closed" but tag not in alert_tags
        store.write_fact(content, now, ["non_alert_tag"], status="closed", source="hindsight")

        # Mock hindsight to return same content with "active" status
        mock_results = [{
            "content": content,
            "occurred_at": now.isoformat(),
            "tags": ["non_alert_tag"],
            "metadata": {"status": "active"},
        }]

        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(return_value=mock_results),
        ):
            report = await reconcile(config)

        assert report.status_mismatch == 0  # Should not alert for non-alert tags

        store.close()

    @pytest.mark.asyncio
    async def test_reconcile_handles_errors_gracefully(self, config):
        # Mock hindsight to raise an exception
        with patch(
            "temporal_store.reconcile._recall_hindsight_by_tags",
            new=AsyncMock(side_effect=Exception("Connection failed")),
        ):
            report = await reconcile(config)

        assert len(report.errors) > 0
        assert "Connection failed" in report.errors[0]
