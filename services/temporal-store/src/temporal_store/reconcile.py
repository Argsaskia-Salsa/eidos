import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from temporal_store.config import TemporalStoreConfig
from temporal_store.store import TemporalStore

logger = logging.getLogger(__name__)


@dataclass
class ReconciliationReport:
    timestamp: datetime
    missing_in_temporal: int = 0
    orphaned_in_temporal: int = 0
    status_mismatch: int = 0
    hash_collision: int = 0
    fixed: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "missing_in_temporal": self.missing_in_temporal,
            "orphaned_in_temporal": self.orphaned_in_temporal,
            "status_mismatch": self.status_mismatch,
            "hash_collision": self.hash_collision,
            "fixed": self.fixed,
            "errors": self.errors,
        }


def _compute_content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


async def _recall_hindsight_by_tags(
    hindsight_url: str,
    hindsight_bank: str,
    tags: list[str],
) -> list[dict[str, Any]]:
    import httpx

    all_results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0) as client:
        for tag in tags:
            try:
                resp = await client.post(
                    f"{hindsight_url}/recall",
                    json={
                        "bank_id": hindsight_bank,
                        "query": "",
                        "budget": "medium",
                        "max_tokens": 1000,
                        "tags": [tag],
                        "tags_match": "any",
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                for result in data.get("results", []):
                    occurred = (
                        result.get("occurred_start")
                        or result.get("occurred_end")
                        or result.get("mentioned_at")
                    )
                    all_results.append({
                        "content": result.get("text", ""),
                        "occurred_at": occurred,
                        "tags": result.get("tags", []),
                        "metadata": result.get("metadata", {}),
                    })
            except Exception as e:
                logger.warning(f"Hindsight recall failed for tag '{tag}': {e}")

    return all_results


async def reconcile(config: TemporalStoreConfig | None = None) -> ReconciliationReport:
    if config is None:
        config = TemporalStoreConfig()  # type: ignore[call-arg]

    report = ReconciliationReport(timestamp=datetime.now(UTC))

    try:
        store = TemporalStore(config.db_path)

        temporal_hashes = store.all_hashes()

        hindsight_facts: dict[str, dict[str, Any]] = {}

        hindsight_results = await _recall_hindsight_by_tags(
            config.hindsight_url,
            config.hindsight_bank,
            config.tag_batches,
        )

        for fact in hindsight_results:
            content = fact.get("content", "")
            if not content:
                continue
            content_hash = _compute_content_hash(content)
            if content_hash not in hindsight_facts:
                hindsight_facts[content_hash] = fact

        hindsight_hashes = set(hindsight_facts.keys())

        missing_in_temporal = hindsight_hashes - temporal_hashes
        for content_hash in missing_in_temporal:
            fact = hindsight_facts[content_hash]
            try:
                occurred_at_str = fact.get("occurred_at")
                if occurred_at_str:
                    try:
                        occurred_at = datetime.fromisoformat(
                            occurred_at_str.replace("Z", "+00:00")
                        )
                    except Exception:
                        occurred_at = datetime.now(UTC)
                else:
                    occurred_at = datetime.now(UTC)

                store.write_fact(
                    content=fact["content"],
                    occurred_at=occurred_at,
                    tags=fact.get("tags", []),
                    status="active",
                    source="hindsight_reconcile",
                )
                report.missing_in_temporal += 1
                report.fixed += 1
            except Exception as e:
                report.errors.append(f"Failed to backfill {content_hash}: {e}")

        orphaned_in_temporal = temporal_hashes - hindsight_hashes
        report.orphaned_in_temporal = len(orphaned_in_temporal)

        for content_hash in temporal_hashes & hindsight_hashes:
            temporal_fact = store.get_by_hash(content_hash)
            hindsight_fact = hindsight_facts[content_hash]

            if temporal_fact and hindsight_fact:
                temporal_status = temporal_fact.get("status", "active")
                hindsight_metadata = hindsight_fact.get("metadata", {})
                hindsight_status = hindsight_metadata.get("status", "active")

                if temporal_status != hindsight_status:
                    if any(tag in config.alert_tags for tag in temporal_fact.get("tags", [])):
                        report.status_mismatch += 1

        report.hash_collision = 0

    except Exception as e:
        logger.exception("Reconciliation failed")
        report.errors.append(f"Reconciliation error: {e}")
    finally:
        store.close()

    log_report(report, config)
    return report


def log_report(report: ReconciliationReport, config: TemporalStoreConfig) -> None:
    logger.info(
        "Temporal reconciliation report: "
        f"missing={report.missing_in_temporal}, "
        f"orphaned={report.orphaned_in_temporal}, "
        f"status_mismatch={report.status_mismatch}, "
        f"hash_collision={report.hash_collision}, "
        f"fixed={report.fixed}, "
        f"errors={len(report.errors)}"
    )

    if report.missing_in_temporal > 0 or report.status_mismatch > 0:
        alert_entry = {
            "timestamp": report.timestamp.isoformat(),
            "type": "temporal_reconciliation_alert",
            "missing_in_temporal": report.missing_in_temporal,
            "orphaned_in_temporal": report.orphaned_in_temporal,
            "status_mismatch": report.status_mismatch,
            "alert_tags": config.alert_tags,
        }
        coupling_log_path = config.data_dir / "coupling_log.jsonl"
        try:
            coupling_log_path.parent.mkdir(parents=True, exist_ok=True)
            with coupling_log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(alert_entry) + "\n")
        except Exception as e:
            logger.warning(f"Failed to write coupling_log.jsonl: {e}")


if __name__ == "__main__":
    import asyncio
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    try:
        report = asyncio.run(reconcile())
        print(f"Reconciliation completed: {report.to_dict()}")
        sys.exit(0 if not report.errors else 1)
    except Exception:
        logger.exception("Reconciliation failed")
        sys.exit(1)
