# ADR 005: Temporal Store - SQLite Event Store with Reconciliation

## Status
Accepted

## Context
The system needs a durable, queryable event store for temporal facts with periodic reconciliation against Hindsight. This replaces the in-memory temporal store in coupling-architecture.

## Decision
Create `temporal-store` as a scheduled service (systemd timer, every 6h) with:
- **SQLite Backend**: `TemporalFact` table with content_hash, occurred_at, valid_to, status, tags, source
- **Idempotent Writes**: Upsert by content_hash prevents duplicates
- **Reconciliation**: Batch recall from Hindsight by TAG_BATCHES, dedup by hash, backfill missing, flag orphaned, alert on status mismatch
- **Hindsight Dual-Write**: Non-blocking fire-and-forget from Hindsight `retain()` to temporal store
- **Prediction Retention**: `retain_prediction()` / `recall_predictions()` for predict-learn integration

## Consequences
- **Positive**: Durable storage, SQL queryability, reconciliation catches drift, 0 data loss target
- **Negative**: SQLite write contention under high load; mitigated by WAL mode and batch writes
- **Risks**: Reconciliation could lag; mitigated by 6h interval and alert tags

## Alternatives Considered
- PostgreSQL: Rejected - overkill for single-node, adds operational complexity
- In-memory only: Rejected - no durability, no cross-restart query
- Event sourcing framework: Rejected - unnecessary complexity for current scale

## Implementation Notes
- `store.py`: TemporalStore with write_fact, query, all_hashes, all_facts, get_by_hash
- `models.py`: SQLAlchemy models with indexes on occurred_at, status, content_hash
- `reconcile.py`: Reconciliation logic ported from temporal_reconcile.py
- `integration.py`: Hindsight dual-write in `hermes/plugins/hindsight/integration.py`
- `prediction.py`: Hindsight prediction retain/recall in `hermes/plugins/hindsight/prediction.py`
- Systemd: `temporal-reconcile.timer` (OnCalendar=*:0/6)