# Runbook — autonomy-core

**Service:** `autonomy-core-simple.service` (systemd --user, running since Dec 10, pid 1898, port 9090)
**Unit file:** `/home/erika/.config/systemd/user/autonomy-core-simple.service`
**Repo unit (has ExecStartPre gate, NOT installed):** `services/autonomy-core/systemd/autonomy-core.service`
**Metrics/health:** `http://127.0.0.1:9090/metrics` and `/health`
**Logs:** `journalctl --user -u autonomy-core-simple -f`
**Config dir:** `services/autonomy-core/config/` (+ `config.yaml`)
**Validator:** `services/autonomy-core/scripts/config_validate.py` (LB-01, exit 0/1/2)

---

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

> **Operational gap (Honoka):** the running unit is `autonomy-core-simple.service`, which has **no** `ExecStartPre=`. The validated unit `autonomy-core.service` (with `config_validate.py --gate`) exists in the repo but is **not installed** as a user unit. Until it is installed, a corrupted config can reach the tick loop. See LB-01 rollback note below.

Validate config before restarting (the gate the service should run):
```bash
/home/erika/projects/eidos/.venv/bin/python \
  /home/erika/projects/eidos/services/autonomy-core/scripts/config_validate.py \
  --config-dir /home/erika/projects/eidos/services/autonomy-core/config --gate
# exit 0 = OK, exit 1 = hard error (do not start), exit 2 = warnings only
```

---

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:9090/health   # {"status":"healthy",...}
curl -s --max-time 5 http://127.0.0.1:9090/metrics | grep -E 'eidos_autonomy_tick_(total|stress)|eidos_process_memory_mb'
systemctl --user is-active autonomy-core-simple        # active
```

Expected: tick counter increasing, `eidos_autonomy_tick_stress` present, process memory > 0.

---

## Common Failures

| Failure | Symptom | First response |
|---|---|---|
| **Tick loop stall** | `eidos_autonomy_tick_total` stops increasing; tick_duration spikes | `journalctl --user -u autonomy-core-simple -f`; look for `tick_error`; restart if no tick for >2 intervals |
| **Bankruptcy gate trigger** | `critical: GOAL step suspended by bankruptcy gate`; `new_goals=[]` | Inspect `generative_fs.is_bankrupt` / `BankruptcyGate`; recover GenerativeFS then restart |
| **GenerativeCore hang** | Tick hangs beyond interval; `TickFailure` counter increments | `run_tick` catch-all logs `tick_error` + continues; identify hanging step via logs; restart service if wedged |
| **Config validation failure** | `ExecStartPre` exit 1 (once wired); service won't start | `config_validate.py ... --gate` shows the bad file; fix YAML/schema, re-validate, restart |
| **Port 9090 not listening** | `/metrics` connection refused | `systemctl --user restart autonomy-core-simple`; check `ss -tlnp \| grep 9090` |

---

## Recovery Steps

1. Read the journal: `journalctl --user -u autonomy-core-simple --since "1 hour ago" | tail -n 50`
2. Validate config: run `config_validate.py --gate` (exit 1 = do not start until fixed)
3. Confirm port free: `ss -tlnp \| grep 9090` (nothing else bound)
4. Restart: `systemctl --user restart autonomy-core-simple`
5. Verify health: `/health` returns healthy, tick counter rising
6. If still failing: escalate (see below), attach journal excerpt + config_validate output

---

## Escalation

- Page on-call autonomy engineer + attach: `journalctl --user -u autonomy-core-simple`, `config_validate.py --gate` output, `ss -tlnp \| grep 9090`
- Related runbooks: `identity.md` (dream/SOUL), `prers-service.md` (baseline), `dream-cycle.md` (SOUL patches)
- Tick failure alert: `AutonomyCoreTickFailure` (Prometheus rule `platform/prometheus/alerts.yml`)

---
*One-page runbook. Keep updated with the service; verify quarterly.*
