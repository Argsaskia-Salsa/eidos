from sqlalchemy import inspect

from temporal_store.models import TemporalFact


class TestTemporalFactModel:
    def test_table_name(self):
        assert TemporalFact.__tablename__ == "temporal_facts"

    def test_columns_exist(self):
        columns = {c.name for c in TemporalFact.__table__.columns}
        expected = {
            "fact_id", "content_hash", "content", "occurred_at",
            "valid_to", "status", "tags", "source", "created_at", "updated_at"
        }
        assert expected.issubset(columns)

    def test_primary_key(self):
        pk_columns = [c.name for c in TemporalFact.__table__.primary_key.columns]
        assert pk_columns == ["fact_id"]

    def test_unique_constraint_on_content_hash(self):
        unique_constraints = [
            c for c in TemporalFact.__table__.constraints
            if hasattr(c, 'columns') and len(c.columns) == 1
        ]
        content_hash_unique = any(
            "content_hash" in [col.name for col in c.columns]
            for c in unique_constraints
        )
        assert content_hash_unique

    def test_indexes_exist(self):
        index_names = {idx.name for idx in TemporalFact.__table__.indexes}
        expected_indexes = {
            "idx_temporal_occurred",
            "idx_temporal_status",
            "idx_temporal_hash",
            "idx_temporal_source",
        }
        for idx in expected_indexes:
            assert any(idx in name for name in index_names), f"Index {idx} not found"

    def test_column_types(self):
        insp = inspect(TemporalFact)
        cols = {c.name: c.type for c in insp.columns}
        assert str(cols["fact_id"]).startswith("VARCHAR")
        assert str(cols["content_hash"]).startswith("VARCHAR")
        assert str(cols["content"]).startswith("TEXT")
        assert str(cols["occurred_at"]).startswith("DATETIME")
        assert str(cols["status"]).startswith("VARCHAR")
        assert str(cols["tags"]).startswith("JSON")
        assert str(cols["source"]).startswith("VARCHAR")
