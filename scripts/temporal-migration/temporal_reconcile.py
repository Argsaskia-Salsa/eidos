#!/usr/bin/env python3
"""
Temporal Reconciliation Cron — Cron Entry Point (T1.5: Intent Event)
Enqueues a temporal reconciliation intent event for the daemon to process.
"""

import sys
import os

# Ensure coupling_architecture is on path
sys.path.insert(0, "/home/erika/projects/coupling-architecture/src")

from coupling_architecture.state_store import get_state_store
from datetime import UTC, datetime

def main() -> int:
    """Enqueue a temporal reconciliation intent event and exit."""
    store = get_state_store()
    
    # Use 6-hour window as window_key (matches the 6-hour cron interval)
    now = datetime.now(UTC)
    hour_bucket = (now.hour // 6) * 6  # 0, 6, 12, 18
    window_key = now.strftime(f"%Y-%m-%dT{hour_bucket:02d}:00")
    
    # Enqueue temporal reconciliation intent event (idempotent by window_key)
    event_id = store.enqueue_intent(
        kind="temporal_reconcile",
        window_key=window_key,
        payload={"tag_batches": 28, "since_hours": 24},
        lease_holder="cron",
    )
    
    print(f"Enqueued temporal reconcile intent: {event_id} (window: {window_key})")
    return 0

if __name__ == "__main__":
    import sys
    sys.exit(main())