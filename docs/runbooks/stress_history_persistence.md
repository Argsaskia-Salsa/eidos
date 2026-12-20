# Stress History Persistence — Design (OP-09)

Owner: Honoka (tactical_A_W)
Status: Implemented (Phase 8C-2) — temporal_store models.py StressHistoryRow +
TemporalStore write_stress_row / get_stress_trend / prune_stress_history;
autonomy_core StressHistoryWriter + per-tick row at the SCAN boundary
(tick_pipeline.py); voice-profile staleness detector (stress.py).
Context: StressDetector emits a 3-channel stress signal (A_W, A_O, A_A) every
tick plus a `voice_id` attribution. Today this signal is consumed in-tick and
discarded — there is no trend store, so voice-profile staleness detection has no
historical basis. This design persists per-tick stress to the temporal store so
trends can be queried and staleness detected.

---

## 1. Data flow

```
each tick
  ├─ StressDetector.detect(state) -> StressSignal
  │      { level, A_W, A_O, A_A, dominant_channel, voice_id, ... }
  ├─ TickPipeline step boundary (after SCAN / before ACTIVATE)
  │      -> StressHistoryWriter records one row
  │
  └─ temporal store (SQLite, ~/.config/eidos/temporal.db)
         table: stress_history
```

The write happens once per tick, inside the tick's transaction boundary so a
failed write never fails the tick (fail-soft: log + continue). A single row per
tick keeps volume low (~2880 rows/day at a 30 s tick; ~100k/year).

---

## 2. Schema — `stress_history` table

Created in the temporal store (SQLite) on first write (`CREATE TABLE IF NOT
NULL`), alongside the existing temporal-store tables.

```sql
CREATE TABLE IF NOT EXISTS stress_history (
    tick_id          INTEGER PRIMARY KEY,   -- monotonic tick counter
    timestamp        REAL NOT NULL,         -- epoch seconds (UTC), float
    A_W              REAL NOT NULL,         -- world/channel-A_W stress level [0..1]
    A_O              REAL NOT NULL,         -- social/channel-A_O stress level [0..1]
    A_A              REAL NOT NULL,         -- identity/channel-A_A stress level [0..1]
    voice_attribution_json TEXT NOT NULL    -- {"voice_id": "erika|tatsuya|miyuki|...",
                                            --  "dominant": "...", "confidence": 0.x}
);
CREATE INDEX IF NOT EXISTS idx_stress_history_timestamp
    ON stress_history(timestamp);
```

Column rationale:
- `tick_id` PK = the tick counter (unique, monotonic, already tracked by
  TickPipeline). Natural join point with other per-tick tables.
- `timestamp` epoch seconds so `get_stress_trend(hours=24)` is a simple
  `WHERE timestamp > now - 24h`.
- `A_W/A_O/A_A` the three stress channels (VALID_CHANNELS in coupling_factory).
- `voice_attribution_json` JSON blob: the voice_id attributed to this tick's
  stress plus dominance/confidence — enables "which voice was driving stress at
  time T" queries for staleness detection.

---

## 3. Retention — 30 days rolling (configurable)

- Default retention: **30 days**, configurable via `stress_history_retention_days`
  in thresholds.yaml / AutonomyConfig.
- Retention job: a lightweight prune step (runs with the daily backup at
  `0 3 * * *`, or as part of the tick once/day) that deletes
  `timestamp < now - retention_days`.
- The backup script (`eidos_backup.py`) already snapshots `temporal.db` daily
  with 7-day rotation; stress_history is part of that snapshot.

Retention is enforced by `DELETE FROM stress_history WHERE timestamp < ?`,
VACUUM optional. No data older than the window is kept (privacy + size bound).

---

## 4. Query API — `get_stress_trend(hours=24)`

Exposed on the temporal-store side (Python), callable by the voice-profile
staleness detector and any dashboard:

```python
def get_stress_trend(hours: int = 24) -> list[dict]:
    """Return per-tick stress rows for the last `hours`, oldest first.
    Each row: {tick_id, timestamp, A_W, A_O, A_A, voice_attribution}
    """
    cutoff = time.time() - hours * 3600
    rows = SELECT tick_id, timestamp, A_W, A_O, A_A, voice_attribution_json
             FROM stress_history
             WHERE timestamp >= ?
             ORDER BY timestamp ASC
    return [ ...parsed with voice_attribution_json decoded... ]
```

Convenience aggregations (built on top, not separate tables):
- `mean_stress(hours)` — mean of (A_W + A_O + A_A) / 3 over the window
- `dominant_voice(hours)` — most frequent voice_id in voice_attribution over the
  window
- `stress_velocity(hours)` — (latest - earliest) mean stress over the window
  (rising = stress accumulating)

---

## 5. Integration — voice profile staleness detection

The voice-profile staleness detector (used by `stress_detector.yaml`'s
`voice_profiles` section) consults stress_history:

- **Stale** if no stress_history rows exist in the last `staleness_window_hours`
  (configurable, default 24 h) → the active voice profile has not been observed
  driving stress recently.
- **Stale** if `dominant_voice(staleness_window_hours)` != the voice currently
  configured as active → the active voice is no longer the dominant stress
  driver; recommend re-calibration.
- **Fresh** otherwise.

This gives staleness detection a data basis instead of the current
fail-soft-default (no voice_profiles → fallback defaults, logged as a warning
by config_validate.py).

---

## 6. Fail-soft guarantees (Honoka operational lens)

| Risk | Mitigation |
|---|---|
| Write fails (DB locked, corrupt) | Caught at the write boundary; logged warning; tick continues unchanged |
| voice_attribution_json malformed | Serialized with `json.dumps` at write; `get_stress_trend` tolerates parse errors per-row |
| Table missing on older DB | `CREATE TABLE IF NOT EXISTS` on first write + migration check at startup |
| Retention deletes too much | Configurable default 30 days; backup snapshot before prune |
| Query on empty table | Returns `[]`; callers treat as "no data → stalesafe" |

---

## 7. Acceptance (for Phase 8C)

- [ ] `stress_history` table created in temporal store on startup
- [ ] One row written per tick (verified via tick_count vs row count)
- [ ] `get_stress_trend(hours=24)` returns rows shaped as designed
- [ ] 30-day retention prunes rows older than the window
- [ ] Voice-profile staleness detection consults stress_history
- [ ] Fail-soft: corrupt DB / write error does not fail the tick
