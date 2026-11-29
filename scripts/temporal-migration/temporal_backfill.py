#!/usr/bin/env python3
"""
One-time migration: Backfill existing ~10k Hindsight facts to Temporal store.

Run once after temporal store is deployed.
"""

import logging
import sys
from datetime import datetime
sys.path.insert(0, '/home/erika/projects/coupling-architecture/src')

from coupling_architecture.temporal_store import get_store as get_temporal_store
from coupling_architecture.hindsight_integration import get_hindsight_integration

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Tags to batch-recall from Hindsight (comprehensive list)
TAG_BATCHES = [
    'clan', 'leo', 'speech', 'training', 'meeting', 'deadline',
    'future-letter', 'bicameral', 'dream', 'user', 'agent',
    'prediction', 'forward_model', 'autonomous_tick', 'error',
    'decision', 'commitment', 'promise', 'schedule',
    'memory', 'lesson', 'rule', 'constraint', 'pattern',
    'insight', 'observation', 'preference', 'goal', 'plan'
]


def estimate_occurred_at(fact: dict) -> str:
    """Estimate occurred_at from fact metadata or fallback to now."""
    metadata = fact.get('metadata', {})
    if 'occurred_at' in metadata:
        return metadata['occurred_at']
    if 'timestamp' in metadata:
        return metadata['timestamp']
    # Could also check created_at from Hindsight response
    return fact.get('created_at', '') or datetime.utcnow().isoformat() + 'Z'


def backfill():
    """Migrate existing Hindsight facts to Temporal store."""
    import hashlib
    from datetime import datetime
    
    temporal = get_temporal_store()
    hindsight = get_hindsight_integration()
    
    stats = {
        'total_recalled': 0,
        'total_written': 0,
        'skipped_duplicates': 0,
        'errors': 0
    }
    
    # Get existing temporal hashes to skip duplicates
    existing_hashes = temporal.all_hashes()
    logger.info(f"Existing temporal facts: {len(existing_hashes)}")
    
    for tag in TAG_BATCHES:
        try:
            batch = hindsight.recall(query=f"tag:{tag}")
            facts = batch.get('results', [])
            stats['total_recalled'] += len(facts)
            
            for fact in facts:
                content = fact.get('content', fact.get('text', ''))
                if not content:
                    continue
                
                h = hashlib.sha256(content.encode()).hexdigest()
                if h in existing_hashes:
                    stats['skipped_duplicates'] += 1
                    continue
                
                tags = fact.get('tags', [])
                occurred_at = estimate_occurred_at(fact)
                
                try:
                    temporal.write_fact(
                        content=content,
                        occurred_at=occurred_at,
                        tags=tags,
                        status='active',
                        source='hindsight_backfill'
                    )
                    existing_hashes.add(h)
                    stats['total_written'] += 1
                except Exception as e:
                    logger.error(f"Write failed for {h[:8]}: {e}")
                    stats['errors'] += 1
                    
        except Exception as e:
            logger.error(f"Recall failed for tag {tag}: {e}")
            stats['errors'] += 1
    
    logger.info(f"Backfill complete: {stats}")
    return stats


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    stats = backfill()
    print(f"Backfill stats: {stats}")