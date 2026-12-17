"""Hindsight integration with temporal store for dual-write."""

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_temporal_store: Any = None
_temporal_store_available: bool = False


def init_temporal_store(db_path: Path | None = None) -> bool:
    global _temporal_store, _temporal_store_available
    try:
        from temporal_store.config import TemporalStoreConfig
        from temporal_store.store import TemporalStore

        if db_path is None:
            config = TemporalStoreConfig()
            db_path = config.db_path

        _temporal_store = TemporalStore(db_path)
        _temporal_store_available = True
        logger.info(f"Temporal store initialized at {db_path}")
        return True
    except Exception as e:
        logger.warning(f"Failed to initialize temporal store: {e}")
        _temporal_store_available = False
        return False


def is_temporal_store_available() -> bool:
    return _temporal_store_available


def write_to_temporal_store(
    content: str,
    occurred_at: datetime,
    tags: list[str],
    status: str = "active",
    source: str = "hindsight",
) -> str | None:
    if not _temporal_store_available or _temporal_store is None:
        return None

    try:
        fact_id = _temporal_store.write_fact(
            content=content,
            occurred_at=occurred_at,
            tags=tags,
            status=status,
            source=source,
        )
        return fact_id
    except Exception as e:
        logger.warning(f"Temporal store dual-write failed: {e}")
        return None


async def retain_with_dual_write(
    hindsight_client: Any,
    bank_id: str,
    content: str,
    occurred_at: datetime,
    tags: list[str],
    status: str = "active",
    source: str = "hindsight",
    metadata: dict[str, str] | None = None,
    document_id: str | None = None,
) -> tuple[str | None, str | None]:
    """
    Retain to Hindsight and dual-write to temporal store.

    Returns:
        tuple: (hindsight_operation_id, temporal_fact_id)
    """
    hindsight_op_id = None
    temporal_fact_id = None

    # Retain to Hindsight
    try:
        item = {
            "content": content,
            "metadata": metadata or {},
            "timestamp": occurred_at.isoformat(),
            "tags": tags,
        }
        if document_id:
            item["document_id"] = document_id

        resp = await hindsight_client.aretain_batch(
            bank_id=bank_id,
            items=[item],
            retain_async=True,
        )
        hindsight_op_id = getattr(resp, "operation_id", None)
        logger.debug(f"Hindsight retain succeeded: op_id={hindsight_op_id}")
    except Exception as e:
        logger.warning(f"Hindsight retain failed: {e}")

    # Dual-write to temporal store (fire-and-forget)
    if _temporal_store_available and _temporal_store is not None and tags:
        try:
            temporal_fact_id = _temporal_store.write_fact(
                content=content,
                occurred_at=occurred_at,
                tags=tags,
                status=status,
                source=source,
            )
            logger.debug(f"Temporal store dual-write succeeded: fact_id={temporal_fact_id}")
        except Exception as e:
            logger.warning(f"Temporal store dual-write failed: {e}")

    return hindsight_op_id, temporal_fact_id


def get_temporal_store() -> Any:
    return _temporal_store
