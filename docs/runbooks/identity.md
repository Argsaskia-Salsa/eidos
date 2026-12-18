# Runbook — identity

**Service:** `identity.service` + `identity.mcp_server` (pid 1470121, port 8785) + `identity.http_monitor` (pid 146780, port 8776)
**Logs:** `journalctl --user -u identity -f`, `journalctl --user -u identity.mcp_server -f`
**SOUL.md:** `/home/erika/.config/eidos/identity/SOUL.md` (571 B, last_updated 1797592567.9311707)
**Deliberation log:** `~/.config/eidos/identity/deliberation_history.jsonl`
**Dream history:** `~/.config/eidos/identity/dream_cycle_history.jsonl`
**Dream cycle timer:** `dream-cycle.timer` (OnCalendar=05:00, RandomizedDelaySec=15m, last fired ~17h ago)
**Backups target:** `~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD` (dir does not yet exist)

---

## Start / Stop

```bash
systemctl --user start identity
systemctl --user stop identity
systemctl --user restart identity
systemctl --user status identity
```

Identity also exposes an MCP server and HTTP monitor; restart those units separately if only the MCP/HTTP path is affected:
`systemctl --user restart identity.mcp_server identity.http_monitor`

---

## Health Check

```bash
curl -fsS --max-time 5 http://127.0.0.1:8785/health   # identity MCP server
systemctl --user is-active identity dream-cycle.timer
ls -l ~/.config/eidos/identity/SOUL.md                 # present, non-empty
tail -n 3 ~/.config/eidos/identity/dream_cycle_history.jsonl
```

---

## Common Failures

| Failure | Symptom | First response |
|---|---|---|
| **Dream cycle failure** | `DreamCycleFailure` alert (no heartbeat >26h); `dream_cycle_history.jsonl` not growing | `systemctl --user status dream-cycle.timer dream-cycle.service`; check `OnCalendar=05:00` next run; `journalctl --user -u dream-cycle` |
| **Voice spawn failure** | Bicameral voice not spawned; `VoiceStep` logs warning; no voice_attribution metric | Check `bicameral` config + voice profiles in `stress_detector.yaml`; `journalctl --user -u identity` |
| **SOUL.md corruption** | SOUL.md unparseable YAML; evolution_vector missing; identity anchors lost | Restore from `~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD` (7-day rotation); validate YAML |
| **PRERS baseline gap** | `eidos_prers_baseline_last_update_timestamp` stale (>2h); `PRERSBaselineFailure` | Check `prers-baseline.timer` (last fired 5 days ago = STALE); `prers-service.md` |

---

## Recovery Steps

1. `systemctl --user status identity dream-cycle.timer` — confirm which unit is down
2. `journalctl --user -u identity --since "2 hours ago" | tail -n 40` — find the error
3. For SOUL corruption: copy latest backup over `SOUL.md`, restart identity, confirm `last_updated` changes
4. `systemctl --user restart identity dream-cycle.service` (restart both together after a dream failure)
5. Re-verify: dream cycle history appends, SOUL.md parses, voice metric present

---

## Escalation

- Page identity owner + attach: identity journal, SOUL.md + latest backup, `dream-cycle.timer` status
- Related runbooks: `dream-cycle.md` (cron/phases), `prers-service.md` (baseline staleness affects voice profiling)
- Alerts: `DreamCycleFailure` (identity), `PRERSBaselineFailure` (prers-service)

---
*One-page runbook. SOUL.md is identity-critical — confirm the backup dir exists before relying on it.*
