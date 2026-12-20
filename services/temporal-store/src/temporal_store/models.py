from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Float, Index, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass


class StressHistoryRow(Base):
    """One row per autonomous tick — Phase 8C-2 Stress History Persistence.

    Schema (Honoka design, docs/runbooks/stress_history_persistence.md §2):

    * ``tick_id`` — monotonic tick counter (PK), natural join with other
      per-tick tables.
    * ``timestamp`` — UTC epoch seconds; ``get_stress_trend(hours)`` is a
      simple ``WHERE timestamp >= cutoff``.
    * ``A_W / A_O / A_A`` — the three coupling stress channels [0..1].
    * ``voice_attribution_json`` — ``{"voice_id", "dominant", "confidence"}``
      blob: which voice role was driving stress at time T. Role ids only
      (tatsuya / miyuki / erika / mikihiko / pixie) — no personal data;
      Miyuki's ethical review on voice attribution is "attribution stays
      minimal, operational, never surveillance".

    Created on first write via ``CREATE TABLE IF NOT EXISTS`` (handled by
    ``Base.metadata.create_all`` in ``TemporalStore.__init__``), alongside
    the existing temporal-store tables.
    """

    __tablename__ = "stress_history"

    tick_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    A_W: Mapped[float] = mapped_column(Float, nullable=False)
    A_O: Mapped[float] = mapped_column(Float, nullable=False)
    A_A: Mapped[float] = mapped_column(Float, nullable=False)
    voice_attribution_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


Index("idx_stress_history_timestamp", StressHistoryRow.timestamp)


class TemporalFact(Base):
    __tablename__ = "temporal_facts"

    fact_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    tags: Mapped[Any] = mapped_column(JSON, nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


Index("idx_temporal_occurred", TemporalFact.occurred_at)
Index("idx_temporal_status", TemporalFact.status)
Index("idx_temporal_hash", TemporalFact.content_hash)
Index("idx_temporal_source", TemporalFact.source)
