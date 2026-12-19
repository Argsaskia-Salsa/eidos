# Runbook — dream-cycle (dream-cycle-runbook)

Supersedes `docs/runbooks/dream-cycle.md` (renamed to the Phase 8A `*-runbook.md` standard).

**Timer/Service:** `dream-cycle.timer` → `dream-cycle.service` (OnCalendar=05:00, AccuracySec=1m, RandomizedDelaySec=15m, Persistent=true; task spec references 06:00 — confirm intended schedule)
**Unit files:** `services/identity/systemd/dream-cycle.timer` (symlinked into `~/.config/systemd/user/`)
**Logs:** `journalctl --user -u dream-cycle.timer -f`, `journalctl --user -u dream-cycle.service -f`
**Heartbeat metric:** `eidos_autonomy_dream_cycle_last_success_timestamp` on autonomy-core `:9090/metrics` — **NOT currently exported** (see Honoka validation); `DreamCycleFailure` alert cannot fire without it.
**Dream history:** `~/.config/eidos/identity/dream_cycle_history.jsonl`
**SOUL.md:** `~/.config/eidos/identity/SOUL.md` (dream patches may edit this)
**Alert:** `DreamCycleFailure` — fires if heartbeat >26h (24h cycle + 2h slack), for: 10m — `platform/prometheus/alerts.yml`

## Start / Stop

```bash
# Re-arm / start the nightly dream-cycle timer
systemctl --user start dream-cycle.timer
systemctl --user enable dream-cycle.timer

# Run one dream cycle on demand (outside schedule)
systemctl --user start dream-cycle.service

# Status / next run
systemctl --user status dream-cycle.timer
systemctl --user list-timers dream-cycle.timer
systemctl --user is-enabled dream-cycle.timer
```

## Health Check

```bash
systemctl --user is-active dream-cycle.timer            # active
systemctl --user list-timers dream-cycle.timer          # next within ~24h
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep eidos_autonomy_dream_cycle_last_success_timestamp
# value > 0 and age < 26h; value == 0 means never succeeded in this process
tail -n 5 ~/.config/eidos/identity/dream_cycle_history.jsonl
```

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Cron not firing (06:00 spec / 05:00 deployed)** | Timer inactive or `next` far in future; heartbeat stale | `systemctl --user status dream-cycle.timer`; `Persistent=true` catches missed runs | `systemctl --user start dream-cycle.timer` |
| **NREM phase failure** | Dream cycle starts, NREM consolidation errors, cycle aborts | `journalctl --user -u dream-cycle.service -f`; look for NREM/percept errors | Fix percept input; rerun cycle |
| **REM phase failure** | REM synthesis fails; no thought-vector output | Check apperception MCP reachability; `journalctl --user -u dream-cycle` | Restore apperception; rerun cycle |
| **Postmortem phase failure** | Postmortem analysis fails to write results | Check `~/.config/eidos/identity/` write permissions + disk space | Free disk / fix permissions; rerun |
| **Voice safety failure (lucidity check)** | Bicameral voice flagged unsafe; voice not spawned | `journalctl --user -u identity`; review voice safety gate config | Adjust safety gate; restart identity |
| **SOUL patch rejection** | Dream-cycle SOUL patch rejected; `SOUL.md` unchanged after cycle | Validate SOUL.md YAML; check patch permissions | Restore SOUL.md from backup; rerun cycle |

## Recovery Steps

1. `systemctl --user status dream-cycle.timer dream-cycle.service` — identify failed unit
2. `journalctl --user -u dream-cycle.service --since "24 hours ago" | tail -n 60` — phase that failed
3. `systemctl --user start dream-cycle.timer` — re-arm (Persistent catches missed nightly runs)
4. `systemctl --user start dream-cycle.service` — run one cycle on demand to confirm
5. Verify heartbeat moves (`:9090/metrics` dream timestamp) and dream history appends
6. If SOUL.md was touched by a failed patch, restore from `~/.config/eidos/identity/backups/SOUL.md.YYYYM7D`

## Escalation

- **Page Captain (on-call lead):** `DreamCycleFailure` alert firing (>26h no heartbeat); SOUL.md rejected repeatedly; voice unsafe after safety-gate adjustment. Attach: dream-cycle journal, SOUL.md + backup, `:9090/metrics` heartbeat value.
- **Escalate to Erika (system owner):** heartbeat gauge missing from `:9090/metrics` (alert blind spot); 05:00 vs 06:00 schedule drift; `run_dream_cycle.py` producing empty outputs (zero patterns/hypotheses/patches).
- Related runbooks: `identity-runbook.md` (voice safety, SOUL.md), `autonomy-core-runbook.md` (DreamStep fail-soft keeps the tick alive)
- Alert: `DreamCycleFailure` (service: identity, >26h threshold, for: 10m) — `platform/prometheus/alerts.yml`

## Honoka Validation (2026-12-19, re-verified)

- Timer last fired 2026-12-18 05:03; next 2026-12-19 05:03 (within 26h window, not yet alerting) ✅
- Journal: last cycle "completed successfully" but all outputs zero (0 patterns, 0 hypotheses, 0 patches, 0 mice) — empty stress/goals degradation path ⚠️
- `:9090/metrics` has no `eidos_autonomy_dream_cycle_last_success_timestamp` gauge → `DreamCycleFailure` alert cannot fire ⚠️

---
*One-page runbook. Dream cycle is nightly — a missed run compounds; check the timer daily.*