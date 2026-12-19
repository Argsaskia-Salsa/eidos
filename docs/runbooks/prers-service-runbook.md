# Runbook — prers-service (prers-service-runbook)

Supersedes `docs/runbooks/prers-service.md` (renamed to the Phase 8A `*-runbook.md` standard).

**Service:** `prers-service.service` (port 8795) + `prers-baseline.timer`/`prers-baseline.service` (hourly baseline collection) + `autonomy_core.prers_baseline_collector --daemon`
**Logs:** `journalctl --user -u prers-service.service -f`, `journalctl --user -u prers-baseline.service -f`
**Baseline state:** `~/.local/share/prers/baseline_state.json`
**Backups:** `~/.local/share/prers/backups/baseline_state.json.YYYYM7D` (historical backups present)
**Metrics port:** baseline collector should expose `:9091/metrics` (`eidos_prers_baseline_last_update_timestamp`) — **NOT currently serving** (connection refused): see Honoka validation below.
**Consumers (6):** autonomy-core, identity, predict-learn, apperception, future-letters, reflexd
**Alerts:** `platform/prometheus/alerts.yml` → `PRERSBaselineFailure`

> **Honoka finding (live):** `prers-baseline.timer` last fired Sun 2026-12-13 (~5 days ago) and shows no next run — baseline collection is silent (`PRERSBaselineFailure` in slow motion). `prers-service.service` is running but `GET :8795/health` returns HTTP 500 (degraded consumer). `:9091/metrics` refuses connections, so the baseline timestamp gauge is not exported and `PRERSBaselineFailure` cannot fire.

## Start / Stop

```bash
systemctl --user start prers-service.service
systemctl --user stop prers-service.service
systemctl --user restart prers-service.service
systemctl --user status prers-service.service
```

Baseline collector daemon + timer:
```bash
systemctl --user start prers-baseline.timer prers-baseline.service
systemctl --user restart prers-baseline.timer
systemctl --user status prers-baseline.timer
```

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8795/health     # expect 200 {"status":"healthy"} (currently 500 — degraded)
curl -fsS --max-time 5 http://127.0.0.1:9091/metrics | grep eidos_prers_baseline_last_update_timestamp
systemctl --user is-active prers-baseline.timer
systemctl --user list-timers prers-baseline.timer        # next elapse <= 1h
stat -c %y ~/.local/share/prers/baseline_state.json      # recently mtime'd
```

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Baseline collection failure** | `PRERSBaselineFailure` alert (no update >2h); timestamp gauge stale | `systemctl --user status prers-baseline.timer`; last fired ~5 days ago = timer not armed | Restart timer; confirm next run <= 1h |
| **Calibration drift** | Voice profile staleness detection fails; stress-history trend flat | Diff `baseline_state.json` against 7-day backups; check `psychometric.yaml`/`thresholds.yaml` | Restore baseline from backups; recalibrate |
| **Consumer down** | `prers-service.service` not listening on 8795; baseline collector can't publish; all 6 consumers affected (autonomy-core, identity, predict-learn, apperception, future-letters, reflexd) | `ss -tlnp | grep 8795`; `journalctl --user -u prers-service.service -f` | `systemctl --user restart prers-service.service` |
| **Validation regression** | Baseline schema fails psychometric validation; collector errors in journal | `journalctl --user -u prers-baseline.service -f`; compare against last good backup | Restore last good `baseline_state.json` backup |

## Recovery Steps

1. `systemctl --user restart prers-baseline.timer` — re-arm the hourly timer
2. `systemctl --user list-timers prers-baseline.timer` — confirm `next` within ~1h
3. `systemctl --user restart prers-service.service` — restore the consumer on 8795
4. Run a manual baseline collection: `systemctl --user start prers-baseline.service` (one shot)
5. Verify `baseline_state.json` mtime updates and `:9091/metrics` timestamp moves to now (once metric export fixed)
6. Restore baseline from `~/.local/share/prers/backups/` if current state is corrupt

## Escalation

- **Page Captain (on-call lead):** baseline stale >2h; all 6 consumers affected; health endpoint 500 persisting after restart. Attach: `baseline_state.json`, timer status, collector journal, last good backup path.
- **Escalate to Erika (system owner):** `:9091/metrics` not exporting (alert can't fire); timer not arming; any change to baseline schema or collector code.
- Related runbooks: `identity-runbook.md` (voice staleness depends on baseline freshness)
- Alert: `PRERSBaselineFailure` (`platform/prometheus/alerts.yml`, 2h threshold, for: 10m)

## Honoka Validation (2026-12-19, re-verified)

- `GET :8795/health` → HTTP 500 (live degraded consumer — matches "consumer down" symptom) ⚠️
- `prers-baseline.timer` last fired 5 days ago, no next run scheduled (silent) ⚠️
- `GET :9091/metrics` → connection refused (baseline gauge not exported; `PRERSBaselineFailure` cannot fire) ⚠️

---
*One-page runbook. Timer staleness (>1 interval) = page immediately; it is silent by design.*