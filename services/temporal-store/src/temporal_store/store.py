import hashlib
import json
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, delete, func, or_, select
from sqlalchemy.orm import Session

from temporal_store.models import Base, StressHistoryRow, TemporalFact

logger = logging.getLogger(__name__)


def _clamp01(value: float) -> float:
    """Clamp a float into [0.0, 1.0] (store-local; no autonomy_core import)."""
    return max(0.0, min(1.0, float(value)))


class TemporalStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{db_path}", echo=False)
        Base.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()

    def _compute_fact_id(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

    def _compute_content_hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def write_fact(
        self,
        content: str,
        occurred_at: datetime,
        tags: list[str],
        status: str = "active",
        source: str = "hindsight",
        valid_to: datetime | None = None,
    ) -> str:
        content_hash = self._compute_content_hash(content)
        fact_id = self._compute_fact_id(content)

        with Session(self.engine) as session:
            existing = session.execute(
                select(TemporalFact).where(TemporalFact.fact_id == fact_id)
            ).scalar_one_or_none()

            if existing:
                existing.content = content  # type: ignore[assignment]
                existing.occurred_at = occurred_at  # type: ignore[assignment]
                existing.valid_to = valid_to  # type: ignore[assignment]
                existing.status = status  # type: ignore[assignment]
                existing.tags = tags  # type: ignore[assignment]
                existing.source = source  # type: ignore[assignment]
                existing.updated_at = datetime.now(UTC)  # type: ignore[assignment]
            else:
                fact = TemporalFact(
                    fact_id=fact_id,
                    content_hash=content_hash,
                    content=content,
                    occurred_at=occurred_at,
                    valid_to=valid_to,
                    status=status,
                    tags=tags,
                    source=source,
                )
                session.add(fact)
            session.commit()

        return fact_id

    def query(
        self,
        occurred_after: datetime | None = None,
        occurred_before: datetime | None = None,
        statuses: list[str] | None = None,
        tags_any: list[str] | None = None,
        tags_all: list[str] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            stmt = select(TemporalFact).order_by(TemporalFact.occurred_at.desc()).limit(limit)

            if occurred_after:
                stmt = stmt.where(TemporalFact.occurred_at >= occurred_after)
            if occurred_before:
                stmt = stmt.where(TemporalFact.occurred_at <= occurred_before)
            if statuses:
                stmt = stmt.where(TemporalFact.status.in_(statuses))

            if tags_any:
                conditions = []
                for tag in tags_any:
                    conditions.append(
                        func.json_extract(TemporalFact.tags, "$").like(f'%"{tag}"%')
                    )
                if conditions:
                    stmt = stmt.where(or_(*conditions))

            if tags_all:
                for tag in tags_all:
                    stmt = stmt.where(
                        func.json_extract(TemporalFact.tags, "$").like(f'%"{tag}"%')
                    )

            results: Sequence[TemporalFact] = session.execute(stmt).scalars().all()
            return [
                {
                    "fact_id": r.fact_id,
                    "content_hash": r.content_hash,
                    "content": r.content,
                    "occurred_at": r.occurred_at.isoformat(),
                    "valid_to": r.valid_to.isoformat() if r.valid_to else None,
                    "status": r.status,
                    "tags": r.tags,
                    "source": r.source,
                    "created_at": r.created_at.isoformat(),
                    "updated_at": r.updated_at.isoformat(),
                }
                for r in results
            ]

    def all_hashes(self) -> set[str]:
        with Session(self.engine) as session:
            results = session.execute(select(TemporalFact.content_hash)).scalars().all()
            return set(results)

    def all_facts(self, limit: int = 1000) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            stmt = select(TemporalFact).order_by(TemporalFact.occurred_at.desc()).limit(limit)
            results: Sequence[TemporalFact] = session.execute(stmt).scalars().all()
            return [
                {
                    "fact_id": r.fact_id,
                    "content_hash": r.content_hash,
                    "content": r.content,
                    "occurred_at": r.occurred_at.isoformat(),
                    "valid_to": r.valid_to.isoformat() if r.valid_to else None,
                    "status": r.status,
                    "tags": r.tags,
                    "source": r.source,
                    "created_at": r.created_at.isoformat(),
                    "updated_at": r.updated_at.isoformat(),
                }
                for r in results
            ]

    def get_by_hash(self, content_hash: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            result = session.execute(
                select(TemporalFact).where(TemporalFact.content_hash == content_hash)
            ).scalar_one_or_none()

            if result:
                return {
                    "fact_id": result.fact_id,
                    "content_hash": result.content_hash,
                    "content": result.content,
                    "occurred_at": result.occurred_at.isoformat(),
                    "valid_to": result.valid_to.isoformat() if result.valid_to else None,
                    "status": result.status,
                    "tags": result.tags,
                    "source": result.source,
                    "created_at": result.created_at.isoformat(),
                    "updated_at": result.updated_at.isoformat(),
                }
            return None

    # ------------------------------------------------------------------
    # Phase 8C-2 — Stress History Persistence
    # ------------------------------------------------------------------

    def write_stress_row(
        self,
        tick_id: int,
        timestamp: float,
        A_W: float,
        A_O: float,
        A_A: float,
        voice_attribution_json: str,
    ) -> bool:
        """Insert-or-replace one ``stress_history`` row for ``tick_id``.

        Fail-soft by contract: any DB problem is caught, logged, and
        reported as ``False`` — the caller (the tick) must never fail
        because a stress write misbehaved.
        """
        try:
            row_data = {
                "timestamp": float(timestamp),
                "A_W": _clamp01(float(A_W)),
                "A_O": _clamp01(float(A_O)),
                "A_A": _clamp01(float(A_A)),
                "voice_attribution_json": str(voice_attribution_json),
            }
            with Session(self.engine) as session:
                existing = session.get(StressHistoryRow, int(tick_id))
                if existing is None:
                    session.add(
                        StressHistoryRow(tick_id=int(tick_id), **row_data)  # type: ignore[arg-type]
                    )
                else:
                    for column, value in row_data.items():
                        setattr(existing, column, value)  # type: ignore[assignment]
                session.commit()
            return True
        except Exception as exc:  # noqa: BLE001 — fail-soft by design
            logger.warning(
                "stress_history write failed (tick %s): %s", tick_id, exc
            )
            return False

    def get_stress_trend(self, hours: int = 24) -> list[dict[str, Any]]:
        """Per-tick stress rows for the last ``hours``, oldest first.

        Each row: ``{tick_id, timestamp, A_W, A_O, A_A, voice_attribution}``
        where ``voice_attribution`` is the parsed
        ``voice_attribution_json`` blob (``None`` when unparseable — parse
        errors are tolerated per-row, never fail the query).
        """
        cutoff = time.time() - float(hours) * 3600.0
        with Session(self.engine) as session:
            stmt = (
                select(StressHistoryRow)
                .where(StressHistoryRow.timestamp >= cutoff)
                .order_by(StressHistoryRow.timestamp.asc())
            )
            rows: Sequence[StressHistoryRow] = session.execute(stmt).scalars().all()

        trend: list[dict[str, Any]] = []
        for row in rows:
            attribution: dict[str, Any] | None = None
            try:
                attribution = json.loads(row.voice_attribution_json)
                if not isinstance(attribution, dict):
                    attribution = None
            except (ValueError, TypeError):
                logger.debug(
                    "stress_history row tick_id=%s has unparseable voice_attribution_json",
                    row.tick_id,
                )
            trend.append(
                {
                    "tick_id": row.tick_id,
                    "timestamp": row.timestamp,
                    "A_W": row.A_W,
                    "A_O": row.A_O,
                    "A_A": row.A_A,
                    "voice_attribution": attribution,
                }
            )
        return trend

    def mean_stress(self, hours: int = 24) -> float | None:
        """Mean of (A_W + A_O + A_A) / 3 over the window; ``None`` when empty."""
        rows = self.get_stress_trend(hours=hours)
        if not rows:
            return None
        return float(
            sum((r["A_W"] + r["A_O"] + r["A_A"]) / 3.0 for r in rows) / len(rows)
        )

    def dominant_voice(self, hours: int = 24) -> str | None:
        """Most frequent ``voice_id`` in ``voice_attribution`` over the window."""
        votes: dict[str, int] = {}
        for row in self.get_stress_trend(hours=hours):
            attribution = row.get("voice_attribution")
            voice_id = attribution.get("voice_id") if isinstance(attribution, dict) else None
            if isinstance(voice_id, str) and voice_id:
                votes[voice_id] = votes.get(voice_id, 0) + 1
        if not votes:
            return None
        return max(votes, key=lambda voice_id: votes[voice_id])

    def stress_velocity(self, hours: int = 24) -> float | None:
        """(latest - earliest) mean channel stress over the window.

        Rising = stress accumulating; None when the window holds fewer than
        two rows.
        """
        rows = self.get_stress_trend(hours=hours)
        if len(rows) < 2:
            return None
        earliest = (rows[0]["A_W"] + rows[0]["A_O"] + rows[0]["A_A"]) / 3.0
        latest = (rows[-1]["A_W"] + rows[-1]["A_O"] + rows[-1]["A_A"]) / 3.0
        return latest - earliest

    def prune_stress_history(self, retention_days: int = 30) -> int:
        """Delete rows older than ``retention_days``; return the deleted count.

        Runs with the daily backup (``0 3 * * *``); temporal.db snapshots
        with 7-day rotation before prune, so nothing older than the window
        is kept (privacy + size bound).
        """
        cutoff = time.time() - float(retention_days) * 86400.0
        with Session(self.engine) as session:
            stmt = delete(StressHistoryRow).where(StressHistoryRow.timestamp < cutoff)
            result = session.execute(stmt)
            session.commit()
        return int(result.rowcount)
