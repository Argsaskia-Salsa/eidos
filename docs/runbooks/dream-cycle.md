# Runbook — dream-cycle

**Timer/Service:** `dream-cycle.timer` → `dream-cycle.service` (OnCalendar=05:00, AccuracySec=1m, RandomizedDelaySec=15m, Persistent=true)
**Unit files:** `services/identity/systemd/dream-cycle.timer` (symlinked into `~/.config/systemd/user/`)
**Logs:** `journalctl --user -u dream-cycle.timer -f`, `journalctl --user -u dream-cycle.service -f`
**Heartbeat metric:** `eidos_autonomy_dream_cycle_last_success_timestamp` (autonomy-core `:9090/metrics`, set by `mark_dream_cycle_success()`)
**Dream history:** `~/.config/eidos/identity/dream_cycle_history.jsonl`
**SOUL.md:** `~/.config/eidos/identity/SOUL.md` (dream patches may edit this)
**Alert:** `DreamCycleFailure` — fires if heartbeat >26h (24h cycle + 2h slack), `for: 10m`

---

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

---

## Health Check

```bash
systemctl --user is-active dream-cycle.timer            # active
systemctl --user list-timers dream-cycle.timer          # 'next' within ~24h
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep eidos_autonomy_dream_cycle_last_success_timestamp
# value > 0 and age < 26h; value == 0 means never succeeded in this process
tail -n 5 ~/.config/eidos/identity/dream_cycle_history.jsonl
```

---

## Common Failures

| Failure | Symptom | First response |
|---|---|---|
| **Cron not firing** | `dream-cycle.timer` inactive or `next` far in future; heartbeat stale | `systemctl --user start dream-cycle.timer`; confirm `Persistent=true` catches missed runs |
| **NREM phase failure** | Dream cycle starts, NREM consolidation errors, cycle aborts | `journalctl --user -u dream-cycle.service -f`; look for NREM/percept errors |
| **REM phase failure** | REM synthesis fails; no thought-vector output | Check apperception client (MCP) reachability; `journalctl --user -u dream-cycle` |
| **Postmortem phase failure** | Postmortem analysis fails to write results | Check `~/.config/eidos/identity/` write permissions + disk space |
| **Voice safety failure** | Bicameral voice flagged unsafe; voice not spawned | `journalctl --user -u identity`; review voice safety gate config |
| **SOUL patch rejection** | Dream-cycle SOUL patch rejected; `SOUL.md` unchanged after cycle | Validate SOUL.md YAML; check patch permissions; restore from backup if corrupted |

---

## Recovery Steps

1. `systemctl --user status dream-cycle.timer dream-cycle.service` — identify failed unit
2. `journalctl --user -u dream-cycle.service --since "24 hours ago" | tail -n 60` — phase that failed
3. `systemctl --user start dream-cycle.timer` — re-arm (Persistent catches missed nightly runs)
4. `systemctl --user start dream-cycle.service` — run one cycle on demand to confirm
5. Verify heartbeat moves (`:9090/metrics` dream timestamp) and dream history appends
6. If SOUL.md was touched by a failed patch, restore from `~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD`

---

## Escalation

- Page identity/dream owner + attach: dream-cycle journal, SOUL.md + backup, `:9090/metrics` heartbeat value
- Related runbooks: `identity.md` (voice safety, SOUL.md), `autonomy-core.md` (DreamStep fail-soft keeps tick alive)
- Alert: `DreamCycleFailure` (26h threshold, `for: 10m`)

---
*One-page runbook. Dream cycle is nightly — a missed run compounds; check the timer daily.*
