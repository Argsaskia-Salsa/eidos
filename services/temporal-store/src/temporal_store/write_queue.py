"""Write Queue — dual-write queue with retry and dead-letter (Phase 8B, P1).

Port of coupling-architecture ``write_queue.py`` (T6.6) into temporal-store.
Audit reference: ``docs/decisions/phase8/core_modules_audit.md`` #22 — the
strongest genuine-gap signal: the Hindsight plugin's ``retain_with_dual_write``
is fire-and-forget, so a failed temporal write is silently lost. This queue
makes the dual-write durable:

* every task is persisted in SQLite **before** it is queued (the table is the
  only durable answer to "what is still unwritten");
* background workers retry with exponential backoff up to ``max_attempts``;
* exhausted tasks move to a dead-letter JSONL file and can be reprocessed
  via :meth:`WriteQueue.backfill_dead_letter` (part of the cycle, not a
  manual utility);
* ``load_pending`` reloads the persisted backlog on restart (oldest-first,
  bounded by queue capacity) — daemons no longer strand rows;
* backpressure: ``enqueue(block=False)`` raises ``queue.Full`` and removes
  the stranded row.

Deliberate deviations from the coupling-architecture reference (Sheckley-1
porting review, Phase 8B):

* **Temporal store is PRIMARY** — a task is ``processed`` only when the
  temporal write succeeds. A hindsight-only success does NOT mark the task
  processed (legacy treated "at least one sink" as success, which silently
  loses the temporal fact). Hindsight failures are logged, never fatal.
* **eidos ``write_fact`` contract** — ``occurred_at`` arrives as an ISO string
  and is parsed to ``datetime``; ``correlation_id`` is not a temporal-store
  column, so it stays in the queue row (audit trail) and is passed to the
  hindsight sink only.
* **Hindsight sink is an adapter** — ``hindsight_writer`` must expose
  ``retain(content=..., context=..., metadata=..., tags=..., timestamp=...,
  memory_id=..., correlation_id=...)``; the plugin's async ``aretain_batch``
  can be wrapped by a thin adapter (follow-up card).
* **Paths** — defaults live under ``~/.config/eidos`` (same durable tree as
  ``temporal.db``); ``EIDOS_WRITE_QUEUE_DB`` / ``EIDOS_DEAD_LETTER_LOG``
  override (legacy ``COUPLING_*`` names honored as fallback for migration).
* **Thread safety** — all SQLite access is serialized under an RLock (the
  reference shared one connection across threads unguarded).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Full, Queue
from typing import Any

logger = logging.getLogger(__name__)

# Durable state lives under ~/.config/eidos (same tree as temporal.db);
# tests/scripts resolve their own via EIDOS_WRITE_QUEUE_DB /
# EIDOS_DEAD_LETTER_LOG (legacy COUPLING_* names honored as fallback).
DEFAULT_DB_PATH = Path.home() / ".config" / "eidos" / "write_queue.db"
DEFAULT_DEAD_LETTER_PATH = Path.home() / ".config" / "eidos" / "dead_letter.jsonl"
ENV_DB_PATH = "EIDOS_WRITE_QUEUE_DB"
ENV_DEAD_LETTER_LOG = "EIDOS_DEAD_LETTER_LOG"
ENV_DB_PATH_LEGACY = "COUPLING_WRITE_QUEUE_DB"
ENV_DEAD_LETTER_LEGACY = "COUPLING_DEAD_LETTER_LOG"


def default_db_path() -> Path:
    """Resolve the queue database path (env override → legacy fallback → default)."""
    env = os.environ.get(ENV_DB_PATH) or os.environ.get(ENV_DB_PATH_LEGACY)
    return Path(env) if env else DEFAULT_DB_PATH


def default_dead_letter_path() -> Path:
    """Resolve the dead-letter log path (env override → legacy fallback → default)."""
    env = os.environ.get(ENV_DEAD_LETTER_LOG) or os.environ.get(ENV_DEAD_LETTER_LEGACY)
    return Path(env) if env else DEFAULT_DEAD_LETTER_PATH


def _parse_occurred_at(value: str | datetime) -> datetime:
    """Accept ISO-8601 strings (Z or offset) or datetimes; return aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass
class WriteTask:
    """A single durable write task."""

    task_id: str
    content: str
    occurred_at: str
    tags: list[str]
    status: str = "active"
    source: str = "hindsight"
    memory_id: str | None = None
    correlation_id: str | None = None
    namespace: str | None = None
    context: str | None = None
    metadata: dict[str, Any] | None = None
    skip_hindsight: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    attempts: int = 0
    max_attempts: int = 5
    last_error: str | None = None
    last_attempt_at: str | None = None


class WriteQueue:
    """Thread-safe write queue with retry and dead-letter for the temporal store.

    Dual-write semantics: the temporal store is the primary sink (a task is
    only ``processed`` when its temporal write succeeds); the optional
    hindsight sink is best-effort and its failures are logged, never fatal.
    """

    def __init__(
        self,
        temporal_store: Any,
        hindsight_writer: Any | None = None,
        db_path: str | Path | None = None,
        max_queue_size: int = 10000,
        worker_threads: int = 1,
        base_retry_delay: float = 1.0,
        max_retry_delay: float = 60.0,
        dead_letter_path: str | Path | None = None,
        max_attempts_default: int = 5,
    ) -> None:
        self.temporal_store = temporal_store
        self.hindsight_writer = hindsight_writer
        self.db_path = str(Path(db_path) if db_path else default_db_path())
        self.max_queue_size = max_queue_size
        self.worker_threads = worker_threads
        self.base_retry_delay = base_retry_delay
        self.max_retry_delay = max_retry_delay
        self.max_attempts_default = max_attempts_default
        self.dead_letter_path = str(
            Path(dead_letter_path) if dead_letter_path else default_dead_letter_path()
        )

        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_lock = threading.RLock()
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

        self.queue: Queue[WriteTask] = Queue(maxsize=max_queue_size)
        self.dead_letter: list[WriteTask] = []
        self.workers: list[threading.Thread] = []
        self.running = False
        self._stop_event = threading.Event()
        self._dl_lock = threading.Lock()
        self.stats = {
            "enqueued": 0,
            "processed": 0,
            "retried": 0,
            "dead_lettered": 0,
            "failed": 0,
        }

    # -- schema ------------------------------------------------------------

    def _init_schema(self) -> None:
        with self._db_lock:
            self.db.executescript(
                """
                CREATE TABLE IF NOT EXISTS write_queue (
                    task_id        TEXT PRIMARY KEY,
                    content        TEXT NOT NULL,
                    occurred_at    TEXT NOT NULL,
                    tags           TEXT NOT NULL,
                    status         TEXT NOT NULL,
                    source         TEXT NOT NULL,
                    memory_id      TEXT,
                    correlation_id TEXT,
                    namespace      TEXT,
                    context        TEXT,
                    metadata       TEXT,
                    created_at     TEXT NOT NULL,
                    attempts       INTEGER DEFAULT 0,
                    max_attempts   INTEGER DEFAULT 5,
                    last_error     TEXT,
                    last_attempt_at TEXT,
                    updated_at     TEXT NOT NULL,
                    processed_at   TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_write_queue_status ON write_queue(status);
                CREATE INDEX IF NOT EXISTS idx_write_queue_created ON write_queue(created_at);
                """
            )
            # Crash recovery: tasks that failed at least once but were never
            # resolved go back to 'retrying' so load_pending() picks them up.
            self.db.execute(
                "UPDATE write_queue SET status='retrying' WHERE status='active' "
                "AND attempts > 0 AND processed_at IS NULL"
            )
            self.db.commit()

    # -- enqueue -------------------------------------------------------------

    def enqueue(
        self,
        content: str,
        occurred_at: str,
        tags: list[str],
        status: str = "active",
        source: str = "hindsight",
        memory_id: str | None = None,
        correlation_id: str | None = None,
        namespace: str | None = None,
        context: str | None = None,
        metadata: dict[str, Any] | None = None,
        skip_hindsight: bool = False,
        max_attempts: int | None = None,
        block: bool = True,
        timeout: float | None = None,
    ) -> str:
        """Persist + queue a write task; returns the task_id.

        Raises ``queue.Full`` when the in-memory queue is saturated and
        ``block=False`` (or the timeout expires); the stranded row is removed
        so backpressure never leaves orphan rows behind.
        """
        task_id = f"wq_{uuid.uuid4().hex[:12]}"
        attempts_default = (
            self.max_attempts_default if max_attempts is None else max_attempts
        )
        task = WriteTask(
            task_id=task_id,
            content=content,
            occurred_at=occurred_at,
            tags=tags,
            status=status,
            source=source,
            memory_id=memory_id,
            correlation_id=correlation_id,
            namespace=namespace,
            context=context,
            metadata=metadata,
            skip_hindsight=skip_hindsight,
            max_attempts=attempts_default,
        )

        now = datetime.now(UTC).isoformat()
        with self._db_lock:
            self.db.execute(
                """
                INSERT INTO write_queue
                (task_id, content, occurred_at, tags, status, source, memory_id,
                 correlation_id, namespace, context, metadata, created_at,
                 attempts, max_attempts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.content,
                    task.occurred_at,
                    json.dumps(tags, ensure_ascii=False),
                    task.status,
                    task.source,
                    task.memory_id,
                    task.correlation_id,
                    task.namespace,
                    task.context,
                    json.dumps(metadata, ensure_ascii=False) if metadata else None,
                    task.created_at,
                    task.attempts,
                    task.max_attempts,
                    now,
                ),
            )
            self.db.commit()

        try:
            self.queue.put(task, block=block, timeout=timeout)
        except Full:
            with self._db_lock:
                self.db.execute("DELETE FROM write_queue WHERE task_id=?", (task_id,))
                self.db.commit()
            raise

        with self._stats_lock_guard():
            self.stats["enqueued"] += 1
        logger.debug("Enqueued write task %s", task_id)
        return task_id

    def _stats_lock_guard(self) -> threading.RLock:
        return self._db_lock

    # -- backlog reload ------------------------------------------------------

    def load_pending(self, limit: int | None = None) -> int:
        """Reload unfinished persisted tasks into the in-memory queue (oldest-first).

        Workers used to see only what the current process had enqueued, so
        every daemon restart stranded the persisted backlog. Reload is bounded
        (never larger than the queue capacity).
        """
        cap = limit if limit is not None else self.max_queue_size
        with self._db_lock:
            rows = self.db.execute(
                "SELECT task_id, content, occurred_at, tags, status, source, memory_id, "
                "correlation_id, namespace, context, metadata, attempts, max_attempts, "
                "created_at FROM write_queue "
                "WHERE status IN ('active','retrying') AND attempts < max_attempts "
                "ORDER BY created_at ASC LIMIT ?",
                (cap,),
            ).fetchall()
        # Dedup against the in-memory queue: tasks enqueued in THIS process are
        # already resident; reloading them would double-write (latent bug in the
        # coupling-architecture reference — fixed here, Phase 8B porting review).
        with self.queue.mutex:
            resident_ids = {task.task_id for task in self.queue.queue}
        loaded = 0
        for row in rows:
            if row[0] in resident_ids:
                continue
            task = WriteTask(
                task_id=row[0],
                content=row[1],
                occurred_at=row[2],
                tags=json.loads(row[3] or "[]"),
                status=row[4],
                source=row[5],
                memory_id=row[6],
                correlation_id=row[7],
                namespace=row[8],
                context=row[9],
                metadata=json.loads(row[10]) if row[10] else None,
                attempts=row[11] or 0,
                max_attempts=row[12] or self.max_attempts_default,
                created_at=row[13],
            )
            try:
                self.queue.put_nowait(task)
                loaded += 1
            except Full:
                break
        if loaded:
            logger.info("WriteQueue: reloaded %d pending task(s) from %s", loaded, self.db_path)
        return loaded

    # -- worker lifecycle ----------------------------------------------------

    def start(self) -> None:
        """Start background worker threads (and reload the persisted backlog)."""
        if self.running:
            logger.warning("WriteQueue already running")
            return
        self.running = True
        self._stop_event.clear()
        self.load_pending()
        for index in range(self.worker_threads):
            worker = threading.Thread(
                target=self._worker_loop,
                daemon=True,
                name=f"WriteQueue-Worker-{index}",
            )
            worker.start()
            self.workers.append(worker)
        logger.info("WriteQueue started with %d worker(s)", self.worker_threads)

    def stop(self, timeout: float = 10.0) -> None:
        """Stop worker threads, waiting up to ``timeout`` seconds."""
        if not self.running:
            return
        self.running = False
        self._stop_event.set()
        for worker in self.workers:
            worker.join(timeout=timeout)
        self.workers.clear()
        logger.info("WriteQueue stopped")

    def close(self) -> None:
        """Stop workers and close the queue database."""
        self.stop()
        with self._db_lock:
            self.db.close()
        logger.info("WriteQueue closed")

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                task = self.queue.get(timeout=1.0)
            except Empty:
                continue
            try:
                if self._process_task(task):
                    with self._db_lock:
                        self.stats["processed"] += 1
                else:
                    self._handle_failure(task)
            finally:
                self.queue.task_done()

    # -- processing ------------------------------------------------------------

    def _process_task(self, task: WriteTask) -> bool:
        """Attempt one delivery; returns True when the PRIMARY (temporal) write succeeded.

        Hindsight is best-effort: its failure is logged but never marks the
        task failed when the temporal write succeeded (deviation from legacy —
        see module docstring).
        """
        task.attempts += 1
        task.last_attempt_at = datetime.now(UTC).isoformat()

        temporal_success = False
        try:
            self.temporal_store.write_fact(
                content=task.content,
                occurred_at=_parse_occurred_at(task.occurred_at),
                tags=task.tags,
                status=task.status,
                source=task.source,
            )
            temporal_success = True
        except Exception as exc:
            task.last_error = f"TemporalStore: {exc}"
            logger.warning(
                "Write task %s temporal write failed (attempt %d): %s",
                task.task_id,
                task.attempts,
                exc,
            )

        if self.hindsight_writer is not None and not task.skip_hindsight:
            try:
                self.hindsight_writer.retain(
                    content=task.content,
                    context=task.context,
                    metadata=task.metadata,
                    tags=task.tags,
                    timestamp=_parse_occurred_at(task.occurred_at),
                    memory_id=task.memory_id,
                    correlation_id=task.correlation_id,
                )
            except Exception as exc:
                logger.warning(
                    "Write task %s hindsight retain failed (attempt %d): %s",
                    task.task_id,
                    task.attempts,
                    exc,
                )

        self._persist_outcome(task, processed=temporal_success)
        return temporal_success

    def _persist_outcome(self, task: WriteTask, processed: bool) -> None:
        """The table is the only durable answer to 'what is still unwritten'."""
        now = datetime.now(UTC).isoformat()
        with self._db_lock:
            if processed:
                self.db.execute(
                    "UPDATE write_queue SET status='processed', processed_at=?, "
                    "updated_at=?, attempts=?, last_error=NULL, last_attempt_at=? "
                    "WHERE task_id=?",
                    (now, now, task.attempts, now, task.task_id),
                )
            else:
                status = "dead_letter" if task.attempts >= task.max_attempts else "retrying"
                self.db.execute(
                    "UPDATE write_queue SET status=?, updated_at=?, attempts=?, "
                    "last_error=?, last_attempt_at=? WHERE task_id=?",
                    (status, now, task.attempts, task.last_error, now, task.task_id),
                )
            self.db.commit()

    def _handle_failure(self, task: WriteTask) -> None:
        if task.attempts >= task.max_attempts:
            self._move_to_dead_letter(task)
            return
        delay = min(
            self.base_retry_delay * (2 ** (task.attempts - 1)), self.max_retry_delay
        )
        with self._db_lock:
            self.stats["retried"] += 1
        threading.Timer(delay, lambda: self._safe_put(task)).start()

    def _safe_put(self, task: WriteTask) -> None:
        """Re-queue a retry; drop it (dead-letter) if the queue is saturated."""
        try:
            self.queue.put_nowait(task)
        except Full:
            logger.warning(
                "Write task %s retry dropped (queue full) — dead-lettering", task.task_id
            )
            self._move_to_dead_letter(task)

    def _move_to_dead_letter(self, task: WriteTask) -> None:
        with self._dl_lock:
            self.dead_letter.append(task)
            with self._db_lock:
                self.stats["dead_lettered"] += 1
                self.stats["failed"] += 1
            try:
                Path(self.dead_letter_path).parent.mkdir(parents=True, exist_ok=True)
                with open(self.dead_letter_path, "a", encoding="utf-8") as handle:
                    handle.write(
                        json.dumps(
                            {
                                "task_id": task.task_id,
                                "content": task.content,
                                "occurred_at": task.occurred_at,
                                "tags": task.tags,
                                "status": task.status,
                                "source": task.source,
                                "memory_id": task.memory_id,
                                "correlation_id": task.correlation_id,
                                "namespace": task.namespace,
                                "context": task.context,
                                "metadata": task.metadata,
                                "attempts": task.attempts,
                                "last_error": task.last_error,
                                "failed_at": datetime.now(UTC).isoformat(),
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except OSError as exc:
                logger.error("Failed to write dead-letter entry: %s", exc)
        logger.error(
            "Task %s moved to dead-letter after %d attempt(s)", task.task_id, task.attempts
        )

    # -- inspection / backfill --------------------------------------------------

    def get_stats(self) -> dict[str, Any]:
        return {
            **self.stats,
            "queue_size": self.queue.qsize(),
            "dead_letter_size": len(self.dead_letter),
            "workers": len(self.workers),
        }

    def get_dead_letter(self, limit: int = 100) -> list[dict[str, Any]]:
        """Read dead-letter entries (for inspection/replay tooling)."""
        path = Path(self.dead_letter_path)
        if not path.exists():
            return []
        entries: list[dict[str, Any]] = []
        with open(path, encoding="utf-8") as handle:
            for index, line in enumerate(handle):
                if index >= limit:
                    break
                try:
                    entries.append(json.loads(line.strip()))
                except json.JSONDecodeError:
                    continue
        return entries

    def backfill_dead_letter(self, max_retries: int = 3) -> int:
        """Reprocess dead-lettered tasks; returns the number reprocessed.

        Part of the cycle (T6.6): backfill is a scheduled duty, not a manual
        utility. Successfully reprocessed entries leave the file; failures
        stay for the next cycle.
        """
        path = Path(self.dead_letter_path)
        if not path.exists():
            return 0

        reprocessed = 0
        remaining: list[dict[str, Any]] = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    task = WriteTask(
                        task_id=entry["task_id"],
                        content=entry["content"],
                        occurred_at=entry["occurred_at"],
                        tags=entry.get("tags", []),
                        status=entry.get("status", "active"),
                        source=entry.get("source", "hindsight"),
                        memory_id=entry.get("memory_id"),
                        correlation_id=entry.get("correlation_id"),
                        namespace=entry.get("namespace"),
                        context=entry.get("context"),
                        metadata=entry.get("metadata"),
                        attempts=0,
                        max_attempts=max_retries,
                    )
                    if self._process_task(task):
                        reprocessed += 1
                    else:
                        remaining.append(entry)
                except (json.JSONDecodeError, KeyError) as exc:
                    logger.error("Backfill: skipping malformed dead-letter entry: %s", exc)

        with open(path, "w", encoding="utf-8") as handle:
            for entry in remaining:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

        if reprocessed:
            with self._db_lock:
                self.stats["processed"] += reprocessed
            logger.info("Backfill reprocessed %d dead-letter task(s)", reprocessed)
        return reprocessed


# -- module singleton -----------------------------------------------------------

_write_queue_instance: WriteQueue | None = None
_singleton_lock = threading.Lock()


def get_write_queue(temporal_store: Any, **kwargs: Any) -> WriteQueue:
    """Get or create the process-wide WriteQueue instance."""
    global _write_queue_instance
    with _singleton_lock:
        if _write_queue_instance is None:
            _write_queue_instance = WriteQueue(temporal_store, **kwargs)
        return _write_queue_instance


def reset_write_queue() -> None:
    """Reset the singleton (tests)."""
    global _write_queue_instance
    with _singleton_lock:
        _write_queue_instance = None


__all__ = [
    "DEFAULT_DB_PATH",
    "DEFAULT_DEAD_LETTER_PATH",
    "WriteQueue",
    "WriteTask",
    "default_db_path",
    "default_dead_letter_path",
    "get_write_queue",
    "reset_write_queue",
]