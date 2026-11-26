import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.orm import Session

from temporal_store.models import Base, TemporalFact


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
