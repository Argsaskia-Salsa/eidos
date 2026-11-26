import hashlib
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from temporal_store.store import TemporalStore


class TestTemporalStore:
    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        # Cleanup - try to unlink, ignore permission errors on Windows
        try:
            db_path.unlink(missing_ok=True)
        except PermissionError:
            pass

    @pytest.fixture
    def store(self, temp_db):
        store = TemporalStore(temp_db)
        yield store
        store.close()

    def _content_hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def test_write_fact_returns_fact_id(self, store):
        fact_id = store.write_fact(
            content="Test fact content",
            occurred_at=datetime.now(UTC),
            tags=["test", "unit"],
        )
        assert fact_id is not None
        assert len(fact_id) == 16

    def test_write_fact_idempotent(self, store):
        content = "Idempotent test content"
        occurred_at = datetime.now(UTC)
        tags = ["test"]

        fact_id1 = store.write_fact(content, occurred_at, tags)
        fact_id2 = store.write_fact(content, occurred_at, tags)

        assert fact_id1 == fact_id2

    def test_write_fact_updates_metadata_on_duplicate(self, store):
        content = "Duplicate test content"
        occurred_at = datetime.now(UTC)

        fact_id1 = store.write_fact(content, occurred_at, ["tag1"], status="active", source="test1")
        fact_id2 = store.write_fact(content, occurred_at, ["tag2"], status="closed", source="test2")

        assert fact_id1 == fact_id2

        content_hash = self._content_hash(content)
        result = store.get_by_hash(content_hash)
        assert result is not None
        assert result["status"] == "closed"
        assert result["source"] == "test2"
        assert "tag2" in result["tags"]

    def test_query_by_time_range(self, store):
        now = datetime.now(UTC)
        past = now - timedelta(hours=2)
        future = now + timedelta(hours=2)

        store.write_fact("Past fact", past, ["past"])
        store.write_fact("Present fact", now, ["present"])
        store.write_fact("Future fact", future, ["future"])

        results = store.query(occurred_after=past, occurred_before=now, limit=10)
        assert len(results) >= 2
        for r in results:
            assert r["occurred_at"] <= now.isoformat()

    def test_query_by_status(self, store):
        now = datetime.now(UTC)
        store.write_fact("Active fact", now, ["test"], status="active")
        store.write_fact("Closed fact", now, ["test"], status="closed")
        store.write_fact("Superseded fact", now, ["test"], status="superseded")

        active = store.query(statuses=["active"], limit=10)
        closed = store.query(statuses=["closed"], limit=10)

        assert len(active) >= 1
        assert len(closed) >= 1
        for r in active:
            assert r["status"] == "active"
        for r in closed:
            assert r["status"] == "closed"

    def test_query_tags_any(self, store):
        now = datetime.now(UTC)
        store.write_fact("Fact A", now, ["tag1", "tag2"])
        store.write_fact("Fact B", now, ["tag3"])
        store.write_fact("Fact C", now, ["tag1", "tag3"])

        results = store.query(tags_any=["tag1"], limit=10)
        assert len(results) >= 2
        for r in results:
            assert "tag1" in r["tags"]

    def test_query_tags_all(self, store):
        now = datetime.now(UTC)
        store.write_fact("Fact A", now, ["tag1", "tag2"])
        store.write_fact("Fact B", now, ["tag3"])
        store.write_fact("Fact C", now, ["tag1", "tag3"])

        results = store.query(tags_all=["tag1", "tag3"], limit=10)
        assert len(results) >= 1
        for r in results:
            assert "tag1" in r["tags"]
            assert "tag3" in r["tags"]

    def test_all_hashes(self, store):
        now = datetime.now(UTC)
        store.write_fact("Fact 1", now, ["test"])
        store.write_fact("Fact 2", now, ["test"])
        store.write_fact("Fact 3", now, ["test"])

        hashes = store.all_hashes()
        assert len(hashes) >= 3

    def test_all_facts(self, store):
        now = datetime.now(UTC)
        store.write_fact("Fact 1", now, ["test"])
        store.write_fact("Fact 2", now, ["test"])

        facts = store.all_facts(limit=10)
        assert len(facts) >= 2

    def test_get_by_hash(self, store):
        now = datetime.now(UTC)
        content = "Hash lookup test"
        store.write_fact(content, now, ["test"])

        content_hash = self._content_hash(content)
        result = store.get_by_hash(content_hash)
        assert result is not None
        assert result["content"] == content

    def test_get_by_hash_not_found(self, store):
        result = store.get_by_hash("nonexistent_hash")
        assert result is None

    def test_query_order_by_occurred_at_desc(self, store):
        now = datetime.now(UTC)
        past = now - timedelta(hours=1)
        older = now - timedelta(hours=2)

        store.write_fact("Oldest", older, ["test"])
        store.write_fact("Middle", past, ["test"])
        store.write_fact("Newest", now, ["test"])

        results = store.query(limit=10)
        assert len(results) >= 3
        assert results[0]["content"] == "Newest"
        assert results[1]["content"] == "Middle"
        assert results[2]["content"] == "Oldest"
