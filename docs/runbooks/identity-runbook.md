# Runbook — identity (identity-runbook)

Supersedes `docs/runbooks/identity.md` (renamed to the Phase 8A `*-runbook.md` standard).

**Service:** `identity.service` (active, port 8785) + `identity.mcp_server` + `identity.http_monitor` (port 8776)
**Logs:** `journalctl --user -u identity -f`, `journalctl --user -u identity.mcp_server -f`
**SOUL.md:** `/home/erika/.config/eidos/identity/SOUL.md` (571 B, present, YAML-structured)
**Deliberation log:** `~/.config/eidos/identity/deliberation_history.jsonl`
**Dream history:** `~/.config/eidos/identity/dream_cycle_history.jsonl`
**Dream-cycle timer:** `dream-cycle.timer` (OnCalendar=05:00, RandomizedDelaySec=15m, Persistent=true; task spec references 06:00 — confirm intended schedule)
**Backups:** `~/.config/eidos/identity/backups/SOUL.md.YYYYM7D` (7-day rotation; SOUL.md.20261218 present)

## Start / Stop

```bash
systemctl --user start identity
systemctl --user stop identity
systemctl --user restart identity
systemctl --user status identity
```

Identity also exposes an MCP server and HTTP monitor; restart those units separately if only the MCP/HTTP path is affected:
```bash
systemctl --user restart identity.mcp_server identity.http_monitor
```

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8785/health   # {"status":"healthy","service":"identity","port":8785}
systemctl --user is-active identity dream-cycle.timer
ls -l ~/.config/eidos/identity/SOUL.md                 # present, non-empty
tail -n 3 ~/.config/eidos/identity/dream_cycle_history.jsonl
```

Honoka-validated 2026-12-19 (re-verified): `/health` healthy ✅; SOUL.md present ✅; backups dir present with SOUL.md.20261218 ✅.

## Common Failures

| Failure | Symptom | Diagnosis | First response |
|---|---|---|---|
| **Dream cycle failure** | `DreamCycleFailure` alert (no heartbeat >26h); `dream_cycle_history.jsonl` not growing | `systemctl --user status dream-cycle.timer dream-cycle.service`; `journalctl --user -u dream-cycle.service`; confirm `OnCalendar=05:00` next run | Re-arm timer; run `dream-cycle.service` on demand |
| **Voice spawn failure** | Bicameral voice not spawned; `VoiceStep` warning; no voice_attribution metric | Check `bicameral` config + voice profiles in `stress_detector.yaml`; `journalctl --user -u identity` | Restart identity after config fix |
| **SOUL.md corruption** | SOUL.md unparseable YAML; `evolution_vector` missing; identity anchors lost | `ls backups/`; validate YAML structure | Restore latest `SOUL.md.YYYYM7D`, restart identity |
| **PRERS baseline gap** | `PRERSBaselineFailure`; baseline timestamp stale (>2h) affecting voice profiling | Check `prers-baseline.timer` state; see `prers-service-runbook.md` | Restart prers baseline timer + service |

## Recovery Steps

1. `systemctl --user status identity dream-cycle.timer` — confirm which unit is down
2. `journalctl --user -u identity --since "2 hours ago" | tail -n 40` — find the error
3. For SOUL corruption: copy latest backup over `SOUL.md`, restart identity, confirm anchors parse
4. `systemctl --user restart identity dream-cycle.service` (restart both together after a dream failure)
5. Re-verify: dream history appends, SOUL.md parses, voice metric present

## Escalation

- **Page Captain (on-call lead):** identity not responding; voice not spawned after restart; `DreamCycleFailure` alert firing. Attach: identity journal, SOUL.md + latest backup, `dream-cycle.timer` status.
- **Escalate to Erika (system owner):** SOUL.md schema drift; backup rotation not running; dream-cycle schedule drift (05:00 deployed vs 06:00 spec).
- Related runbooks: `dream-cycle-runbook.md` (cron/phases), `prers-service-runbook.md` (baseline staleness affects voice profiling), `autonomy-core-runbook.md`
- Alerts: `DreamCycleFailure` (identity), `PRERSBaselineFailure` (prers-service) — `platform/prometheus/alerts.yml`

## Honoka Validation (2026-12-18)

- `GET :8785/health` → healthy ✅
- SOUL.md present (571 B) with `identity_anchors` / `irreducible_core` ✅
- `dream-cycle.service` last ran 2026-12-18 05:03, completed successfully, but with zero outputs (0 patterns, 0 hypotheses, 0 patches — empty stress/goals degradation path; see `dream-cycle-runbook.md`) ⚠️
- Backup dir exists with `SOUL.md.20261218` ✅

---
*One-page runbook. SOUL.md is identity-critical — confirm the backup dir exists before relying on it.*