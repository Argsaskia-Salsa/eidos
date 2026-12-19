import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from integration import (
    get_temporal_store,
    init_temporal_store,
    is_temporal_store_available,
    retain_with_dual_write,
    write_to_temporal_store,
)


def _by_id(store, fact_id):
    """Look up a persisted fact by id.

    ``TemporalStore.get_by_hash`` matches on ``content_hash``, while
    ``write_fact`` returns the ``fact_id`` — the two only coincide by content
    derivation, so read-back verification goes through ``all_facts``.
    """
    return next((f for f in store.all_facts() if f["fact_id"] == fact_id), None)


class TestHindsightDualWrite:
    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        try:
            db_path.unlink(missing_ok=True)
        except PermissionError:
            pass

    def test_init_temporal_store(self, temp_db):
        result = init_temporal_store(temp_db)
        assert result is True
        assert is_temporal_store_available() is True
        assert get_temporal_store() is not None

    def test_write_to_temporal_store(self, temp_db):
        init_temporal_store(temp_db)

        now = datetime.now(UTC)
        fact_id = write_to_temporal_store(
            content="Test content",
            occurred_at=now,
            tags=["test", "dual_write"],
            status="active",
            source="hindsight",
        )

        assert fact_id is not None
        assert len(fact_id) == 16

        # Verify it was written
        store = get_temporal_store()
        result = _by_id(store, fact_id)
        assert result is not None
        assert result["content"] == "Test content"
        assert "test" in result["tags"]

    def test_write_to_temporal_store_idempotent(self, temp_db):
        init_temporal_store(temp_db)

        now = datetime.now(UTC)
        content = "Idempotent test"

        fact_id1 = write_to_temporal_store(content, now, ["tag1"])
        fact_id2 = write_to_temporal_store(content, now, ["tag2"])

        assert fact_id1 == fact_id2

        store = get_temporal_store()
        result = _by_id(store, fact_id1)
        assert result["tags"] == ["tag2"]  # Updated tags

    def test_write_to_temporal_store_unavailable(self):
        # Don't initialize temporal store
        now = datetime.now(UTC)
        fact_id = write_to_temporal_store(
            content="Test",
            occurred_at=now,
            tags=["test"],
        )
        assert fact_id is None

    @pytest.mark.asyncio
    async def test_retain_with_dual_write(self, temp_db):
        init_temporal_store(temp_db)

        # Mock Hindsight client
        mock_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.operation_id = "op_123"
        mock_client.aretain_batch = AsyncMock(return_value=mock_resp)

        now = datetime.now(UTC)
        hindsight_op_id, temporal_fact_id = await retain_with_dual_write(
            hindsight_client=mock_client,
            bank_id="hermes",
            content="Dual write test content",
            occurred_at=now,
            tags=["test", "dual_write"],
            status="active",
            source="hindsight",
        )

        assert hindsight_op_id == "op_123"
        assert temporal_fact_id is not None

        # Verify temporal store write
        store = get_temporal_store()
        result = _by_id(store, temporal_fact_id)
        assert result is not None
        assert result["content"] == "Dual write test content"
        assert "test" in result["tags"]

    @pytest.mark.asyncio
    async def test_retain_with_dual_write_hindsight_fails(self, temp_db):
        init_temporal_store(temp_db)

        # Mock Hindsight client to fail
        mock_client = AsyncMock()
        mock_client.aretain_batch = AsyncMock(side_effect=Exception("Hindsight down"))

        now = datetime.now(UTC)
        hindsight_op_id, temporal_fact_id = await retain_with_dual_write(
            hindsight_client=mock_client,
            bank_id="hermes",
            content="Hindsight fail test",
            occurred_at=now,
            tags=["test"],
        )

        assert hindsight_op_id is None
        # Temporal store should still succeed
        assert temporal_fact_id is not None

        store = get_temporal_store()
        result = _by_id(store, temporal_fact_id)
        assert result is not None
        assert result["content"] == "Hindsight fail test"

    @pytest.mark.asyncio
    async def test_retain_with_dual_write_temporal_fails(self, temp_db, monkeypatch):
        init_temporal_store(temp_db)

        # Mock Hindsight client
        mock_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.operation_id = "op_456"
        mock_client.aretain_batch = AsyncMock(return_value=mock_resp)

        # Make the temporal write fail. ``engine.dispose()`` does NOT block
        # subsequent writes under SQLAlchemy 2.x (the pool recreates
        # connections), so fail the write directly instead.
        store = get_temporal_store()

        def _boom(**kwargs):
            raise RuntimeError("temporal store down")

        monkeypatch.setattr(store, "write_fact", _boom)

        now = datetime.now(UTC)
        hindsight_op_id, temporal_fact_id = await retain_with_dual_write(
            hindsight_client=mock_client,
            bank_id="hermes",
            content="Temporal fail test",
            occurred_at=now,
            tags=["test"],
        )

        assert hindsight_op_id == "op_456"
        assert temporal_fact_id is None  # Temporal write failed
