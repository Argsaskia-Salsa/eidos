# ADR 007: Future-Letters Service - Teleological Delivery Scheduler

## Status
Accepted

## Context
The system needs scheduled delivery of teleological "future letters" to the agent at specific times (08:00, 14:00, 20:00 UTC) plus pre-session verification. This was previously in `coupling-architecture/future_letters_*.py`.

## Decision
Create `future-letters` as a scheduled service with:
- **TeleologicalDeliveryScheduler**: Slots letters into delivery windows based on goal specs, enforces cooldown per priority
- **Notes IO**: Parses/appends/compacts notes.md with portalocker for cross-platform file locking
- **DeliveryPipeline**: Generates content, writes to notes.md, updates cooldown
- **Systemd Timers**: Cron timer (08:00/14:00/20:00 UTC) + pre-session oneshot service
- **Pre-Session Verification**: Calls autonomy-core for stress/goal_specs, creates verification.md for notes_loader
- **Compaction**: Keeps ≤50 delivered letters, ≤8KB total size

## Consequences
- **Positive**: Reliable scheduled delivery, cross-platform file locking, pre-session context for sessions
- **Negative**: File-based notes.md could grow; mitigated by compaction
- **Risks**: Portalocker on Windows edge cases; tested cross-platform

## Alternatives Considered
- Database storage: Rejected - overkill for append-only notes, file is human-readable
- In-memory only: Rejected - no persistence across restarts
- Push notifications: Rejected - no external notification infrastructure

## Implementation Notes
- `scheduler.py`: schedule(), get_due_deliveries(), cooldown enforcement
- `notes.py`: parse_letters(), append_letter(), compact_notes() with portalocker
- `pipeline.py`: run() → content generation → notes write → cooldown update
- `mcp_server.py`: MCP tools for manual letter operations
- Systemd: `future-letters-cron.timer` (08:00/14:00/20:00), `future-letters-pre-session.service`
- Config: notes_path, scheduled_times, window_minutes, cooldown_hours, compaction limits