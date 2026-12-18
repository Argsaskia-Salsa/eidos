# Runbook — prers-service

**Service:** `prers_service.main` (pid 1072556, port 8795) + `autonomy_core.prers_baseline_collector --daemon` (pid 1172223)
**Timer:** `prers-baseline.timer` (OnCalendar=hourly, AccuracySec=1m, RandomizedDelaySec=5m, Persistent=true) — **LAST FIRED 5 DAYS AGO (STALE)**
**Logs:** `journalctl --user -u prers_service.main -f`, `journalctl --user -u prers-baseline.service -f`
**Baseline state:** `~/.local/share/prers/baseline_state.json` (70,757 B)
**Backups target:** `~/.local/share/prers/backups/baseline_state.json.YYYYMMDD` (many historical backups present)
**Metrics port:** PRERS baseline collector exposes `:9091/metrics` (`eidos_prers_baseline_last_update_timestamp`)

---

## Start / Stop

```bash
systemctl --user start prers_service.main
systemctl --user stop prers_service.main
systemctl --user restart prers_service.main
systemctl --user status prers_service.main

# Baseline collector daemon + timer
systemctl --user start prers-baseline.timer prers-baseline.service
systemctl --user restart prers-baseline.timer
systemctl --user status prers-baseline.timer
```

---

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8795/health     # prers main service
curl -fsS --max-time 5 http://127.0.0.1:9091/metrics | grep eidos_prers_baseline_last_update_timestamp
systemctl --user is-active prers-baseline.timer
systemctl --user list-timers prers-baseline.timer        # next elapse should be <=1h
stat -c %y ~/.local/share/prers/baseline_state.json      # recently mtime'd
```

---

## Common Failures

| Failure | Symptom | First response |
|---|---|---|
| **Baseline collection failure** | `PRERSBaselineFailure` alert (no update >2h); timestamp gauge stale | `systemctl --user status prers-baseline.timer`; timer last fired 5 days ago = timer not running |
| **Calibration drift** | Voice profile staleness detection fails; stress-history trend flat | Compare `baseline_state.json` against 7-day backups; check calibration config |
| **Consumer down** | `prers_service.main` not listening on 8795; baseline collector can't publish | `systemctl --user restart prers_service.main`; `ss -tlnp \| grep 8795` |
| **Validation regression** | Baseline schema fails psychometric validation; collector errors in journal | `journalctl --user -u prers-baseline.service -f`; compare against last good backup |

> **Honoka finding:** `prers-baseline.timer` last triggered Sun Dec 13 (5 days ago) while `OnCalendar=hourly`. The timer is not firing — baseline collection is silent. This is the `PRERSBaselineFailure` condition in slow motion. Restart the timer immediately and confirm next elapse.

---

## Recovery Steps

1. `systemctl --user restart prers-baseline.timer` — re-arm the hourly timer
2. `systemctl --user list-timers prers-baseline.timer` — confirm `next` within ~1h
3. `systemctl --user restart prers_service.main` — restore the consumer if 8795 is down
4. Run a manual baseline collection: `python -m autonomy_core.prers_baseline_collector --daemon` (one shot) or trigger via timer `systemctl --user start prers-baseline.service`
5. Verify `baseline_state.json` mtime updates and `:9091/metrics` timestamp moves to now
6. Restore baseline from `~/.local/share/prers/backups/` if current state is corrupt

---

## Escalation

- Page PRERS/data owner + attach: `baseline_state.json`, timer status, collector journal, last good backup path
- Related runbooks: `identity.md` (voice staleness depends on baseline freshness)
- Alert: `PRERSBaselineFailure` (`platform/prometheus/alerts.yml`, 2h threshold)

---
*One-page runbook. Timer staleness (>1 interval) = page immediately; it is silent by design.*
