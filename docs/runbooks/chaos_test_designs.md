# Chaos Test Designs — Phase 8C Readiness

Owner: Honoka (tactical_A_W)
Status: Designed (ready for Phase 8C implementation)
Context: These are *designs*, not live executions. Several inject faults into the
running stack and must be run in a staging window or with a rollback plan. The
one design already verified against the live code is **OP-08-config** (config
corruption → config_validate.py blocks startup), confirmed via LB-01.

Each design: objective, injection method, expected fail-soft behavior, how to
verify, automation status.

---

## OP-06 — AutonomyCore tick timeout

**Objective:** Verify the tick loop cannot be wedged by a single slow step.
**Injection:** Monkeypatch one tick step (e.g. PREDICT forward-model update) to
sleep 35 s, exceeding the configured tick interval guard.
**Expected:** A timeout guard fires, the step is aborted, `TICK_FAILURE_COUNT`
increments once, the tick continues (next tick not blocked), and
`AutonomyCoreTickFailure` does NOT page for a single timeout (rate > 1% over 5m).
**Verify:** `tick_duration_seconds` histogram shows the outlier; tick counter
keeps increasing; journal shows the timeout warning.
**Status:** Designed (not executed — wedging the live tick is disruptive).

---

## OP-07 — GenerativeCore hang (infinite loop in FS cycle)

**Objective:** Verify the GenerativeFS cycle circuit breaker prevents a hang from
starving the tick.
**Injection:** Inject an unbounded loop (no yield/await) into the GenerativeFS
cycle path used by GOAL/bankruptcy evaluation.
**Expected:** Circuit breaker trips after its timeout, GenerativeFS marked
bankrupt/unavailable, bankruptcy gate suspends GOAL fail-closed, tick continues.
**Verify:** `BankruptcyGate` returns bankrupt; GOAL step returns empty new_goals;
tick counter increases; circuit-breaker metric flips open then half-open.
**Status:** Designed.

---

## OP-08 — LLM Gateway cascade (all providers down)

**Objective:** Verify total provider outage falls back to local response without
cascading failures into autonomy-core.
**Injection:** Block / override all LLM provider endpoints (DNS/null route or
downstream mock returning connection refused).
**Expected:** `eidos_llm_circuit_breaker_state` = open for each provider; gateway
returns local fallback; `eidos_llm_requests_total` status=fallback; no 5xx
cascade into dependent services.
**Verify:** `curl :8768/v1/chat/completions` returns fallback (not connection
refused); circuit breakers recover when providers return.
**Status:** Designed (OP-08).

---

## OP-08-config — Config corruption blocks startup (LB-01)

**Objective:** Verify invalid YAML deployed to `config/` prevents service start
(ExecStartPre gate) rather than letting undefined behavior into the tick.
**Injection:** Deploy corrupted `thresholds.yaml` (missing required section /
YAML syntax error / wrong type) to the config dir.
**Expected:** `config_validate.py --gate` exits 1 with a clear error naming the
bad file/key; service fails to start; existing running instance unaffected.
**Verify:** VERIFIED — `config_validate.py` exits 1, error names the missing
key (`bankruptcy`, `ethics_gate`), YAML syntax error detected, missing config
dir exit 1, schema violation exit 1. Warnings-only → exit 2 (default), exit 1
(--strict), exit 0 (--gate). Validation pass avg ~84 ms (< 100 ms).
**Status:** VERIFIED (LB-01, 15/15 operational checks + 21 unit tests).

---

## Hindsight unavailable — ChromaDB down → PerceiveStep degraded

**Objective:** Verify PERCEIVE degrades to `apperception_mode='degraded'` when
Hindsight/ChromaDB is unreachable, without failing the tick.
**Injection:** Stop the ChromaDB / Hindsight service (or point its URL at a
dead host).
**Expected:** PERCEIVE logs warning, returns `apperception_mode='degraded'`,
no thought vector; PREDICT falls back to documented defaults (coherence 0.7);
tick continues.
**Verify:** `eidos_autonomy_tick_stress` still reported; tick counter increases;
journal shows Perceive degrade warning.
**Status:** Designed.

---

## Temporal Store corruption — SQLite corruption → reconciliation trigger

**Objective:** Verify a corrupt `temporal.db` triggers the temporal-reconcile
repair path rather than silent data loss.
**Injection:** Corrupt a copy of `~/.config/eidos/temporal.db` (flip bytes /
partial overwrite) and point the store at it, or run `PRAGMA integrity_check`
failure simulation.
**Expected:** Integrity check fails; `temporal-reconcile.timer`/service runs
reconciliation; `eidos_temporal_reconciliation_total{status=repair}` increments;
store restored from last good backup or rebuilt empty.
**Verify:** `.backup` restores from `~/.config/eidos/backups/temporal.db.YYYYMMDD`;
queries succeed after repair.
**Status:** Designed (backup exists via eidos_backup.py; restore tested manually).

---

## PRERS baseline failure — timer stops → alert + voice staleness detection

**Objective:** Verify baseline collection stopping triggers `PRERSBaselineFailure`
within 2 h and voice-profile staleness is detected.
**Injection:** Stop/disable `prers-baseline.timer` (or the baseline collector
daemon).
**Expected:** `eidos_prers_baseline_last_update_timestamp` gauge stops advancing;
after > 2 h (7200 s) + 10 m `for:` window, `PRERSBaselineFailure` fires;
voice-profile staleness detection flags the baseline as stale.
**Verify:** Alert fires in Alertmanager; `prers-service.md` recovery steps
restart the timer; baseline timestamp resumes.
**Status:** Designed. **Live observation:** `prers-baseline.timer` last elapsed
5 days ago per `systemctl list-timers` — a real silent-failure candidate the
cron health monitor now watches.

---

## Systemd crash loop — service crashes 5×/min → backoff + alert

**Objective:** Verify systemd Restart= backoff engages and an alert fires for a
crash-looping service.
**Injection:** Make a service's ExecStart exit non-zero repeatedly (e.g. point it
at a failing command), 5 times within 1 min.
**Expected:** systemd applies `RestartSec` backoff (start burst limited);
`StartRequest` rate throttled; journal shows repeated `Started`/`failed` cycles;
an alert (or cron-health / log-based) fires on the crash loop.
**Verify:** `systemctl --user status <svc>` shows `activating auto-restart` /
`failed` with backoff; journal backoff messages.
**Status:** Designed. **Live observation:** `predict-learn.service` is in
`activating auto-restart` (failing) — a live instance of this condition.

---

## Disk full — fill disk → disk space monitor + graceful degradation

**Objective:** Verify the system degrades gracefully (no hard crash) when disk is
full and a monitor alerts.
**Injection:** Fill the filesystem holding `~/.config/eidos` / `temporal.db` to
near capacity (write a large file, then remove).
**Expected:** Writes to temporal.db / SOUL.md backups fail-soft (logged, not
fatal); backup script continues for remaining targets; disk-space alert fires;
service stays up.
**Verify:** `df -h` near 100%; journal shows write errors logged as warnings;
service `is-active` remains `active`; disk freed after test.
**Status:** Designed (destructive — run in staging, restore disk after).

---

## Clock skew — NTP offset > 1 s → OutcomeLedger horizon handling

**Objective:** Verify the OutcomeLedger / deferred validation tolerates bounded
clock skew without invalidating predictions.
**Injection:** Skew the system clock (or the ledger's time source) by > 1 s.
**Expected:** OutcomeLedger horizon comparison uses monotonic/robust time;
predictions not spuriously marked stale/failed; no cascade of tick failures.
**Verify:** `eidos_autonomy_tick_failure_total` does not spike; ledger horizon
checks pass within tolerance; clock resync restores normal.
**Status:** Designed.

---

## Summary table

| # | Design | Linked OP / LB | Verified? | Primary signal |
|---|---|---|---|---|
| 1 | Tick timeout (35 s step) | OP-06 | Designed | TICK_FAILURE_COUNT, tick continues |
| 2 | GenerativeCore hang | OP-07 | Designed | Bankruptcy gate, GOAL empty |
| 3 | LLM cascade (all providers down) | OP-08 | Designed | circuit breaker, fallback |
| 4 | Config corruption → startup blocked | LB-01 / OP-08-config | ✅ VERIFIED | config_validate.py exit 1 |
| 5 | Hindsight/ChromaDB down | — | Designed | PerceiveStep degraded |
| 6 | Temporal Store corruption | — | Designed | reconcile trigger, .backup restore |
| 7 | PRERS baseline timer stops | — | Designed | PRERSBaselineFailure, staleness |
| 8 | Systemd crash loop 5×/min | — | Designed | RestartSec backoff, journal |
| 9 | Disk full | — | Designed | graceful degradation, disk alert |
| 10 | Clock skew > 1 s | — | Designed | OutcomeLedger horizon |

Next: Phase 8C implements these as automated chaos tests against a staging
stack, with rollback and a "harmful-in-production" guard on designs 2, 6, 9, 10.
