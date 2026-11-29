#!/usr/bin/env python3
"""
Migration script: Migrate temporal facts from old DB (~/.hermes/temporal.db) to new DB (~/.config/eidos/temporal.db)

Usage: python3 migrate_temporal.py [--dry-run]
"""

import sys
import sqlite3
import json
import hashlib
from datetime import datetime, UTC
from pathlib import Path

# Add temporal-store to path
sys.path.insert(0, '/home/erika/projects/eidos/services/temporal-store/src')

from temporal_store.store import TemporalStore
from temporal_store.config import TemporalStoreConfig


OLD_DB = Path.home() / ".hermes" / "temporal.db"
NEW_DB = Path.home() / ".config" / "eidos" / "temporal.db"


def parse_datetime(dt_str: str) -> datetime:
    """Parse datetime string to UTC datetime."""
    if not dt_str:
        return datetime.now(UTC)
    # Handle various formats
    for fmt in [
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
    ]:
        try:
            return datetime.strptime(dt_str, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    # Fallback
    return datetime.now(UTC)


def migrate(dry_run: bool = False):
    """Migrate facts from old DB to new DB."""
    
    # Initialize new TemporalStore
    new_db = NEW_DB
    new_db.parent.mkdir(parents=True, exist_ok=True)
    from sqlalchemy import create_engine, select
    from temporal_store.models import Base, TemporalFact
    from sqlalchemy.orm import Session
    import hashlib
    
    engine = create_engine(f"sqlite:///{NEW_DB}", echo=False)
    Base.metadata.create_all(engine)
    
    def _compute_fact_id(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    
    def _compute_content_hash(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
    
    def write_fact(content: str, occurred_at: datetime, tags: list[str], status: str = "active", source: str = "hindsight", valid_to: datetime | None = None) -> str:
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        fact_id = _compute_fact_id(content)
        
        with Session(engine) as session:
            existing = session.execute(
                select(TemporalFact).where(TemporalFact.fact_id == fact_id)
            ).scalar_one_or_none()
            
            if existing:
                existing.content = content
                existing.occurred_at = occurred_at
                existing.valid_to = valid_to
                existing.status = status
                existing.tags = tags
                existing.source = source
                existing.updated_at = datetime.now(UTC)
            else:
                fact = TemporalFact(
                    fact_id=fact_id,
                    content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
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
    
    def all_hashes() -> set[str]:
        with Session(engine) as session:
            results = session.execute(select(TemporalFact.content_hash)).scalars().all()
            return set(results)
    
    # Connect to old DB
    old_conn = sqlite3.connect(str(OLD_DB))
    old_conn.row_factory = sqlite3.Row
    
    # Get existing hashes in new DB to skip duplicates
    existing_hashes = all_hashes()
    print(f"Existing facts in new DB: {len(existing_hashes)}")
    
    # Read all facts from old DB
    old_cursor = old_conn.cursor()
    old_cursor.execute("""
        SELECT fact_id, content_hash, correlation_id, content, occurred_at, valid_to,
               status, tags, source, created_at, updated_at,
               closed_by, closed_reason, superseded_by, supersede_reason,
               expired_by, expire_reason, last_confirmed_at
        FROM temporal_facts
        ORDER BY occurred_at
    """)
    
    rows = old_cursor.fetchall()
    print(f"Total facts in old DB: {len(rows)}")
    
    stats = {
        'total_read': len(rows),
        'total_written': 0,
        'skipped_duplicates': 0,
        'errors': 0,
    }
    
    for row in rows:
        content_hash = row['content_hash']
        
        # Skip if already in new DB
        if content_hash in existing_hashes:
            stats['skipped_duplicates'] += 1
            continue
        
        content = row['content']
        if not content:
            stats['errors'] += 1
            continue
        
        # Parse tags (stored as JSON string in old DB)
        try:
            tags = json.loads(row['tags']) if row['tags'] else []
        except (json.JSONDecodeError, TypeError):
            tags = []
        
        # Parse timestamps
        occurred_at = parse_datetime(row['occurred_at'])
        valid_to = parse_datetime(row['valid_to']) if row['valid_to'] else None
        
        status = row['status'] or 'active'
        source = row['source'] or 'hindsight_backfill'
        
        if dry_run:
            print(f"[DRY RUN] Would write: {row['fact_id'][:8]}... tags={tags}")
            stats['total_written'] += 1
            continue
        
        try:
            fact_id = write_fact(
                content=content,
                occurred_at=occurred_at,
                tags=tags,
                status=status,
                source=source,
                valid_to=valid_to,
            )
            existing_hashes.add(content_hash)
            stats['total_written'] += 1
            
            if stats['total_written'] % 1000 == 0:
                print(f"  Written {stats['total_written']} facts...")
                
        except Exception as e:
            print(f"Error writing fact {content_hash[:8]}: {e}")
            stats['errors'] += 1
    
    old_conn.close()
    
    # Verify
    print(f"\n=== Migration Complete ===")
    print(f"Total read from old DB: {stats['total_read']}")
    print(f"Written to new DB: {stats['total_written']}")
    print(f"Skipped duplicates: {stats['skipped_duplicates']}")
    print(f"Errors: {stats['errors']}")
    print(f"Total facts in new DB: {len(existing_hashes)}")
    
    return stats


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='Show what would be done without writing')
    args = parser.parse_args()
    
    print("=== Temporal DB Migration ===")
    print(f"Old DB: {OLD_DB}")
    print(f"New DB: {NEW_DB}")
    print(f"Dry run: {args.dry_run}\n")
    
    migrate(dry_run=args.dry_run)