"""Phase 8C-2 — Stress History Persistence tests (temporal-store side).

Honoka's schema (docs/runbooks/stress_history_persistence.md §2) is the
spec: ``stress_history`` table, one row per tick, ``get_stress_trend``
query API, 30-day retention prune, fail-soft writes.
"""

import json
import time
from unittest import mock

import pytest
from sqlalchemy import inspect

from temporal_store.models import StressHistoryRow
from temporal_store.store import TemporalStore


@pytest.fixture
def store(tmp_path):
    return TemporalStore(tmp_path / "stress_history_test.db")


# ---------------------------------------------------------------- table ----

def test_stress_history_table_created_on_startup(store, tmp_path):
    """Acceptance: ``stress_history`` table exists in the temporal store."""
    inspector = inspect(store.engine)
    assert "stress_history" in inspector.get_table_names()
    columns = {col["name"] for col in inspector.get_columns("stress_history")}
    assert {"tick_id", "timestamp", "A_W", "A_O", "A_A", "voice_attribution_json"} <= columns
    indexes = {idx["name"] for idx in inspector.get_indexes("stress_history")}
    assert "idx_stress_history_timestamp" in indexes


# --------------------------------------------------------------- write ----

def test_write_stress_row_roundtrip(store):
    now = time.time()
    attribution = json.dumps(
        {"voice_id": "erika", "dominant": "A_O", "confidence": None}
    )
    assert store.write_stress_row(
        tick_id=1, timestamp=now, A_W=0.2, A_O=0.5, A_A=0.1,
        voice_attribution_json=attribution,
    ) is True

    rows = store.get_stress_trend(hours=24)
    assert len(rows) == 1
    row = rows[0]
    assert row["tick_id"] == 1
    assert row["timestamp"] == now
    assert row["A_W"] == pytest.approx(0.2)
    assert row["A_O"] == pytest.approx(0.5)
    assert row["A_A"] == pytest.approx(0.1)
    assert row["voice_attribution"] == {
        "voice_id": "erika", "dominant": "A_O", "confidence": None
    }


def test_write_stress_row_insert_or_replace(store):
    """Re-writing the same tick_id replaces the row (one row per tick)."""
    now = time.time()
    store.write_stress_row(
        tick_id=5, timestamp=now, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"pixie","dominant":"A_W","confidence":0.5}',
    )
    store.write_stress_row(
        tick_id=5, timestamp=now + 10, A_W=0.9, A_O=0.9, A_A=0.9,
        voice_attribution_json='{"voice_id":"miyuki","dominant":"A_A","confidence":0.9}',
    )
    rows = store.get_stress_trend(hours=24)
    assert len(rows) == 1
    assert rows[0]["tick_id"] == 5
    assert rows[0]["A_W"] == pytest.approx(0.9)
    assert rows[0]["voice_attribution"]["voice_id"] == "miyuki"


def test_channel_levels_clamped_to_unit_interval(store):
    """Out-of-range channel levels are clamped to [0, 1] on write."""
    store.write_stress_row(
        tick_id=2, timestamp=time.time(), A_W=1.5, A_O=-0.3, A_A=0.5,
        voice_attribution_json='{"voice_id":"tatsuya","dominant":"A_W","confidence":null}',
    )
    row = store.get_stress_trend(hours=24)[0]
    assert row["A_W"] == pytest.approx(1.0)
    assert row["A_O"] == pytest.approx(0.0)
    assert row["A_A"] == pytest.approx(0.5)


# ------------------------------------------------------------ trend query --

def test_get_stress_trend_respects_time_window(store):
    """Rows outside the ``hours`` window are excluded."""
    now = time.time()
    old = now - 48 * 3600  # 48 h ago — outside a 24 h window
    store.write_stress_row(
        tick_id=10, timestamp=old, A_W=0.5, A_O=0.5, A_A=0.5,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_A","confidence":null}',
    )
    store.write_stress_row(
        tick_id=11, timestamp=now, A_W=0.4, A_O=0.4, A_A=0.4,
        voice_attribution_json='{"voice_id":"mikihiko","dominant":"A_W","confidence":null}',
    )
    rows = store.get_stress_trend(hours=24)
    assert [row["tick_id"] for row in rows] == [11]


def test_get_stress_trend_oldest_first(store):
    base = time.time()
    store.write_stress_row(
        tick_id=21, timestamp=base + 20, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    store.write_stress_row(
        tick_id=20, timestamp=base + 10, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    rows = store.get_stress_trend(hours=24)
    assert [row["tick_id"] for row in rows] == [20, 21]


def test_empty_trend_returns_empty_list(store):
    """Query on an empty table returns ``[]`` — callers treat as stalesafe."""
    assert store.get_stress_trend(hours=24) == []


def test_malformed_voice_attribution_tolerated_per_row(store):
    """Parse errors on ``voice_attribution_json`` never fail the query."""
    store.write_stress_row(
        tick_id=31, timestamp=time.time(), A_W=0.2, A_O=0.2, A_A=0.2,
        voice_attribution_json="{not json",
    )
    rows = store.get_stress_trend(hours=24)
    assert len(rows) == 1
    assert rows[0]["voice_attribution"] is None


# ------------------------------------------------------------ retention ----

def test_prune_stress_history_removes_old_rows(store):
    now = time.time()
    old = now - 40 * 86400  # beyond a 30-day window
    store.write_stress_row(
        tick_id=40, timestamp=old, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    store.write_stress_row(
        tick_id=41, timestamp=now, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    deleted = store.prune_stress_history(retention_days=30)
    assert deleted == 1
    rows = store.get_stress_trend(hours=24 * 365)
    assert [row["tick_id"] for row in rows] == [41]


def test_prune_retention_days_is_configurable(store):
    now = time.time()
    store.write_stress_row(
        tick_id=50, timestamp=now - 10 * 86400, A_W=0.1, A_O=0.1, A_A=0.1,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    deleted = store.prune_stress_history(retention_days=5)
    assert deleted == 1


# -------------------------------------------------------------- fail-soft --

def test_write_stress_row_never_raises(store):
    """A broken store returns False instead of raising — ticks continue."""
    with mock.patch.object(
        store.engine, "connect", side_effect=OSError("disk gone")
    ):
        assert store.write_stress_row(
            tick_id=60, timestamp=time.time(), A_W=0.1, A_O=0.1, A_A=0.1,
            voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
        ) is False


def test_mean_stress_and_dominant_voice(store):
    base = time.time()
    store.write_stress_row(
        tick_id=70, timestamp=base, A_W=0.6, A_O=0.0, A_A=0.0,
        voice_attribution_json='{"voice_id":"erika","dominant":"A_W","confidence":null}',
    )
    store.write_stress_row(
        tick_id=71, timestamp=base + 100, A_W=0.0, A_O=0.6, A_A=0.0,
        voice_attribution_json='{"voice_id":"miyuki","dominant":"A_O","confidence":null}',
    )
    assert store.mean_stress(hours=24) == pytest.approx((0.2 + 0.2) / 2)
    assert store.dominant_voice(hours=24) in ("erika", "miyuki")
    assert store.stress_velocity(hours=24) == pytest.approx(0.0)
