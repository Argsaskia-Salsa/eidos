# Runbook — autonomy-core (autonomy-core-runbook)

Supersedes `docs/runbooks/autonomy-core.md` (renamed to the Phase 8A `*-runbook.md` standard).

**Service:** `autonomy-core-simple.service` (systemd --user, active, pid 1898, port 9090)
**Running unit:** `/home/erika/.config/systemd/user/autonomy-core-simple.service`
**Repo unit (has ExecStartPre gate, NOT installed):** `services/autonomy-core/systemd/autonomy-core.service`
**Metrics/health:** `http://127.0.0.1:9090/metrics`, `http://127.0.0.1:9090/health`
**Logs:** `journalctl --user -u autonomy-core-simple -f`
**Config dir:** `services/autonomy-core/config/` (14 files)
**Validator:** `services/autonomy-core/scripts/config_validate.py` (LB-01: exit 0 OK / 1 hard error / 2 warnings)
**Alerts:** `platform/prometheus/alerts.yml` → `AutonomyCoreTickFailure`

## Start / Stop

```bash
# Start
systemctl --user start autonomy-core-simple

# Stop
systemctl --user stop autonomy-core-simple

# Restart (after config change)
systemctl --user restart autonomy-core-simple

# Status
systemctl --user status autonomy-core-simple
```

> **Operational gap (Honoka):** the running unit `autonomy-core-simple.service` has **no** `ExecStartPre=`. The validated unit `autonomy-core.service` (with `config_validate.py --gate`) exists in the repo but is **not installed** as a user unit — a corrupted config can reach the tick loop unchecked. Escalate to Erika to install the gated unit.

Validate config before restarting (the gate the service should run):
```bash
/home/erika/projects/eidos/.venv/bin/python \
  /home/erika/projects/eidos/services/autonomy-core/scripts/config_validate.py \
  --config-dir /home/erika/projects/eidos/services/autonomy-core/config --gate
# exit 0 = OK, exit 1 = hard error (do not start), exit 2 = warnings only
```

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:9090/health   # {"status":"healthy","service":"metrics"}
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep -E 'eidos_autonomy_tick_(total|stress)|eidos_process_memory_mb'
systemctl --user is-active autonomy-core-simple        # active
```

Expected: tick counter increasing, `eidos_autonomy_tick_stress` present, process memory > 0.
Honoka-validated 2026-12-19 (re-verified): `/health` healthy; `eidos_autonomy_tick_total{service="autonomy-core"} 25532.0` and rising ✅.

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Tick loop stall** | `eidos_autonomy_tick_total` stops increasing; tick_duration spikes | `journalctl --user -u autonomy-core-simple -f`; look for `tick_error`; confirm no tick for >2 intervals | Restart if wedged |
| **Bankruptcy gate trigger** | `critical: GOAL step suspended by bankruptcy gate`; `new_goals=[]` | Inspect `generative_fs.is_bankrupt` / `BankruptcyGate` state | Recover GenerativeFS, then restart |
| **GenerativeCore hang** | Tick hangs beyond interval; `TickFailure` counter increments | `run_tick` catch-all logs `tick_error` + continues; identify hanging step via journal | Restart service if still wedged |
| **Config validation failure (LB-01)** | Service won't start; `ExecStartPre` exit 1 (once gated unit installed) | `config_validate.py ... --gate` names the bad file (exit 1 = hard error) | Fix YAML/schema, re-validate, restart |
| **Port 9090 not listening** | `/metrics` connection refused | `ss -tlnp | grep 9090` | `systemctl --user restart autonomy-core-simple` |

## Recovery Steps

1. Read the journal: `journalctl --user -u autonomy-core-simple --since "1 hour ago" | tail -n 50`
2. Validate config: `config_validate.py --config-dir services/autonomy-core/config --gate` — exit 1: do not start until fixed
3. Confirm port free: `ss -tlnp | grep 9090` (nothing else bound)
4. Restart: `systemctl --user restart autonomy-core-simple`
5. Verify health: `/health` returns healthy, tick counter rising
6. If still failing: escalate (below), attach journal excerpt + config_validate output

## Escalation

- **Page Captain (on-call lead):** `AutonomyCoreTickFailure` alert firing; service not responding to health checks; restart does not recover; repeated failures within one tick interval. Attach: `journalctl --user -u autonomy-core-simple`, `config_validate.py --gate` output, `ss -tlnp | grep 9090`.
- **Escalate to Erika (system owner):** ExecStartPre gate gap (running unit ungated); any change to `autonomy-core.service` or alert rules; runbook/config drift.
- Related runbooks: `identity-runbook.md`, `prers-service-runbook.md`, `dream-cycle-runbook.md`
- Alert: `AutonomyCoreTickFailure` — `rate(eidos_autonomy_tick_failure_total[5m]) > 0.01` for 5m — `platform/prometheus/alerts.yml`

## Honoka Validation (2026-12-19, re-verified)

- `GET :9090/health` → healthy ✅
- `GET :9090/metrics` → tick counter serving and increasing ✅
- `config_validate.py --gate` → 14/14 files valid, exit 0 ✅
- **Injected failure:** appended invalid YAML to `services/autonomy-core/config/psychometric.yaml` → validation exit 1 with parse error (LB-01 gate catches it) ✅; file restored, exit 0 ✅

---
*One-page runbook. Verify quarterly and after any config-gate change.*