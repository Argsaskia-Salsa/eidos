"""Phase 8B — Write Queue: dual-write queue with retry + dead-letter (P1 migration).

Port of coupling-architecture ``write_queue.py`` (T6.6) into temporal-store.
The audit (core_modules_audit.md #22) called this the strongest genuine-gap
signal: the hindsight plugin's ``retain_with_dual_write`` is fire-and-forget —
a failed temporal write is silently lost. This queue persists every write
task in SQLite, retries with exponential backoff, and dead-letters exhausted
tasks for backfill.

Covers: enqueue persistence, backpressure, worker processing + outcome
persistence, retry-then-success, dead-letter after max attempts, backlog
reload on restart (load_pending), dual-write semantics (temporal primary —
a hindsight-only success does NOT mark the task processed), backfill, stats,
env-path overrides.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from temporal_store.write_queue import (
    WriteQueue,
    WriteTask,
    default_db_path,
    default_dead_letter_path,
)


class FakeStore:
    """Minimal temporal-store double; optionally fails the first N calls."""

    def __init__(self, fail_times: int = 0):
        self.fail_times = fail_times
        self.calls = 0
        self.written: list[dict] = []

    def write_fact(
        self,
        content: str,
        occurred_at: datetime,
        tags: list[str],
        status: str = "active",
        source: str = "hindsight",
        valid_to: datetime | None = None,
    ) -> str:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError(f"simulated write failure #{self.calls}")
        self.written.append(
            {
                "content": content,
                "occurred_at": occurred_at,
                "tags": tags,
                "status": status,
                "source": source,
            }
        )
        return f"fact_{self.calls}"


class FakeHindsightWriter:
    """Hindsight sink double matching the documented retain contract."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.retained: list[dict] = []

    def retain(self, **kwargs) -> str:
        if self.fail:
            raise RuntimeError("hindsight unavailable")
        self.retained.append(kwargs)
        return "op_1"


def make_queue(
    tmp_path: Path,
    store: FakeStore,
    hindsight=None,
    **kwargs,
) -> WriteQueue:
    kwargs.setdefault("max_attempts_default", 5)
    return WriteQueue(
        store,
        hindsight_writer=hindsight,
        db_path=tmp_path / "wq.db",
        dead_letter_path=tmp_path / "dead_letter.jsonl",
        base_retry_delay=kwargs.pop("base_retry_delay", 0.01),
        **kwargs,
    )


def wait_for(predicate, timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def row_status(db_path: Path, task_id: str) -> tuple[str, int]:
    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT status, attempts FROM write_queue WHERE task_id=?", (task_id,)
        ).fetchone()
        return (row[0], row[1]) if row else ("missing", -1)
    finally:
        con.close()


OCCURRED = "2026-12-19T03:00:00+00:00"


# ---------------------------------------------------------------------------
# enqueue / backpressure
# ---------------------------------------------------------------------------


def test_enqueue_persists_row(tmp_path):
    store = FakeStore()
    queue = make_queue(tmp_path, store)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=["t1"])
    status, attempts = row_status(tmp_path / "wq.db", task_id)
    assert status == "active"
    assert attempts == 0
    assert queue.get_stats()["enqueued"] == 1
    queue.close()


def test_backpressure_full_removes_row(tmp_path):
    from queue import Full

    store = FakeStore()
    queue = make_queue(tmp_path, store, max_queue_size=1)
    first = queue.enqueue(content="fact 1", occurred_at=OCCURRED, tags=[])
    with pytest.raises(Full):
        queue.enqueue(
            content="fact 2", occurred_at=OCCURRED, tags=[], block=False
        )
    # The rejected task must NOT leave a stranded row behind.
    assert row_status(tmp_path / "wq.db", "missing")[0] == "missing"
    status, _ = row_status(tmp_path / "wq.db", first)
    assert status == "active"
    queue.close()


# ---------------------------------------------------------------------------
# worker processing
# ---------------------------------------------------------------------------


def test_worker_processes_and_marks_processed(tmp_path):
    store = FakeStore()
    queue = make_queue(tmp_path, store)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=["t1"])
    queue.start()
    assert wait_for(lambda: row_status(tmp_path / "wq.db", task_id)[0] == "processed")
    queue.stop()
    assert len(store.written) == 1
    assert store.written[0]["content"] == "fact A"
    assert isinstance(store.written[0]["occurred_at"], datetime)
    status, attempts = row_status(tmp_path / "wq.db", task_id)
    assert status == "processed"
    assert attempts == 1
    queue.close()


def test_occurred_at_string_parsed(tmp_path):
    store = FakeStore()
    queue = make_queue(tmp_path, store)
    queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    queue.start()
    assert wait_for(lambda: len(store.written) == 1)
    queue.stop()
    assert store.written[0]["occurred_at"] == datetime.fromisoformat(OCCURRED)
    queue.close()


def test_dual_write_calls_hindsight(tmp_path):
    store = FakeStore()
    hindsight = FakeHindsightWriter()
    queue = make_queue(tmp_path, store, hindsight=hindsight)
    queue.enqueue(
        content="fact A", occurred_at=OCCURRED, tags=["t1"], context="ctx", metadata={"k": "v"}
    )
    queue.start()
    assert wait_for(lambda: len(hindsight.retained) == 1)
    queue.stop()
    entry = hindsight.retained[0]
    assert entry["content"] == "fact A"
    assert entry["tags"] == ["t1"]
    assert isinstance(entry["timestamp"], datetime)
    queue.close()


def test_skip_hindsight_flag(tmp_path):
    store = FakeStore()
    hindsight = FakeHindsightWriter()
    queue = make_queue(tmp_path, store, hindsight=hindsight)
    queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[], skip_hindsight=True)
    queue.start()
    assert wait_for(lambda: len(store.written) == 1)
    queue.stop()
    assert hindsight.retained == []
    queue.close()


def test_hindsight_failure_does_not_block_temporal(tmp_path):
    store = FakeStore()
    hindsight = FakeHindsightWriter(fail=True)
    queue = make_queue(tmp_path, store, hindsight=hindsight)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    queue.start()
    # Temporal write succeeded → task processed despite hindsight failure.
    assert wait_for(lambda: row_status(tmp_path / "wq.db", task_id)[0] == "processed")
    queue.stop()
    queue.close()


def test_temporal_failure_with_hindsight_success_retries(tmp_path):
    """Deviation from legacy: temporal is PRIMARY — a hindsight-only success
    must NOT mark the task processed (else the temporal fact is silently lost).
    """
    store = FakeStore(fail_times=99)
    hindsight = FakeHindsightWriter(fail=False)
    queue = make_queue(tmp_path, store, hindsight=hindsight, max_attempts_default=2)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    queue.start()
    assert wait_for(lambda: row_status(tmp_path / "wq.db", task_id)[0] == "dead_letter")
    queue.stop()
    assert len(store.written) == 0
    assert len(hindsight.retained) >= 2
    queue.close()


# ---------------------------------------------------------------------------
# retry / dead-letter
# ---------------------------------------------------------------------------


def test_retry_then_success(tmp_path):
    store = FakeStore(fail_times=1)
    queue = make_queue(tmp_path, store)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    queue.start()
    assert wait_for(lambda: row_status(tmp_path / "wq.db", task_id)[0] == "processed")
    queue.stop()
    stats = queue.get_stats()
    assert stats["retried"] == 1
    assert stats["processed"] == 1
    status, attempts = row_status(tmp_path / "wq.db", task_id)
    assert status == "processed"
    assert attempts == 2
    queue.close()


def test_dead_letter_after_max_attempts(tmp_path):
    store = FakeStore(fail_times=99)
    queue = make_queue(tmp_path, store, max_attempts_default=2)
    task_id = queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=["t1"])
    queue.start()
    dl_path = tmp_path / "dead_letter.jsonl"
    assert wait_for(lambda: dl_path.exists() and dl_path.read_text().strip() != "")
    assert wait_for(lambda: row_status(tmp_path / "wq.db", task_id)[0] == "dead_letter")
    queue.stop()

    entry = json.loads(dl_path.read_text().strip())
    assert entry["task_id"] == task_id
    assert entry["content"] == "fact A"
    assert entry["attempts"] == 2
    assert entry["last_error"]
    stats = queue.get_stats()
    assert stats["dead_lettered"] == 1
    assert stats["failed"] == 1
    queue.close()


def test_get_dead_letter(tmp_path):
    store = FakeStore(fail_times=99)
    queue = make_queue(tmp_path, store, max_attempts_default=1)
    queue.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    queue.enqueue(content="fact B", occurred_at=OCCURRED, tags=[])
    queue.start()
    dl_path = tmp_path / "dead_letter.jsonl"
    assert wait_for(lambda: dl_path.exists() and len(dl_path.read_text().strip().splitlines()) == 2)
    queue.stop()
    entries = queue.get_dead_letter(limit=10)
    assert {e["content"] for e in entries} == {"fact A", "fact B"}
    queue.close()


# ---------------------------------------------------------------------------
# restart / backlog reload
# ---------------------------------------------------------------------------


def test_load_pending_reloads_backlog(tmp_path):
    store = FakeStore()
    db = tmp_path / "wq.db"
    # First process: enqueue but never start workers.
    q1 = WriteQueue(
        store, db_path=db, dead_letter_path=tmp_path / "dl.jsonl",
        base_retry_delay=0.01,
    )
    q1.enqueue(content="fact A", occurred_at=OCCURRED, tags=[])
    q1.enqueue(content="fact B", occurred_at=OCCURRED, tags=[])
    q1.close()

    # Second process on the same DB: backlog must be reloaded and processed.
    store2 = FakeStore()
    q2 = WriteQueue(
        store2, db_path=db, dead_letter_path=tmp_path / "dl.jsonl",
        base_retry_delay=0.01,
    )
    assert q2.load_pending() == 2
    q2.start()
    assert wait_for(lambda: len(store2.written) == 2)
    q2.stop()
    q2.close()


# ---------------------------------------------------------------------------
# backfill
# ---------------------------------------------------------------------------


def test_backfill_dead_letter(tmp_path):
    store = FakeStore()
    dl_path = tmp_path / "dead_letter.jsonl"
    entry = {
        "task_id": "wq_dead1",
        "content": "old fact",
        "occurred_at": OCCURRED,
        "tags": ["t1"],
        "status": "dead_letter",
        "source": "hindsight",
        "memory_id": None,
        "correlation_id": None,
        "namespace": None,
        "context": None,
        "metadata": None,
        "attempts": 5,
        "last_error": "boom",
        "failed_at": OCCURRED,
    }
    dl_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")

    queue = make_queue(tmp_path, store)
    reprocessed = queue.backfill_dead_letter()
    assert reprocessed == 1
    assert len(store.written) == 1
    assert store.written[0]["content"] == "old fact"
    assert dl_path.read_text(encoding="utf-8").strip() == ""
    queue.close()


# ---------------------------------------------------------------------------
# paths / stats / misc
# ---------------------------------------------------------------------------


def test_default_paths_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("EIDOS_WRITE_QUEUE_DB", str(tmp_path / "custom.db"))
    monkeypatch.setenv("EIDOS_DEAD_LETTER_LOG", str(tmp_path / "custom.jsonl"))
    assert default_db_path() == tmp_path / "custom.db"
    assert default_dead_letter_path() == tmp_path / "custom.jsonl"


def test_legacy_env_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("EIDOS_WRITE_QUEUE_DB", raising=False)
    monkeypatch.setenv("COUPLING_WRITE_QUEUE_DB", str(tmp_path / "legacy.db"))
    assert default_db_path() == tmp_path / "legacy.db"


def test_stats_shape(tmp_path):
    store = FakeStore()
    queue = make_queue(tmp_path, store)
    stats = queue.get_stats()
    for key in ("enqueued", "processed", "retried", "dead_lettered", "failed"):
        assert key in stats
    assert "queue_size" in stats
    queue.close()


def test_write_task_dataclass_defaults():
    task = WriteTask(task_id="t", content="c", occurred_at=OCCURRED, tags=[])
    assert task.status == "active"
    assert task.source == "hindsight"
    assert task.max_attempts == 5
    assert task.skip_hindsight is False