# Runbook — Eidos state backup & 7-day rotation (Phase 8A)

**Script:** `/home/erika/projects/eidos/scripts/backup_state.sh` (thin wrapper → `backup_state.py`)
**Cron:** `0 3 * * *` (user crontab, daily at 03:00)
**Logs:** `~/.local/share/eidos/backup/backup-state.log` (JSON lines) + cron output
`~/.local/share/eidos/backup/backup-cron.log`
**Retention:** 7 days per target (adjustable with `--keep-days`)
**Alerts on failure:** systemd journal (tag `eidos-backup`) + webhook (`BACKUP_WEBHOOK_URL`)

## Why (three-filter validation)
- **Carroll:** Data loss is real — SOUL.md (identity) and PRERS baseline (voice/memory profiling) are single points of failure.
- **Sheckley-1 (Watchbird):** No backup = irreversible data loss.
- **Sheckley-2 (Memory consolidation):** Backup = offline crystallization of identity/memory state.

## State files backed up

| # | State file | Source | Backup destination | Mode |
|---|------------|--------|-------------------|------|
| 1 | SOUL.md | `~/.config/eidos/identity/SOUL.md` | `~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD` | plain copy (`cp`) |
| 2 | PRERS baseline | `~/.local/share/prers/baseline_state.json` | `~/.local/share/prers/backups/baseline_state.json.YYYYMMDD` | plain copy (`cp`) |
| 3 | Temporal store (SQLite) | `~/.local/share/temporal-store/*.db` | `~/.local/share/temporal-store/backups/temporal-store.YYYYMMDD.db` | SQLite online backup (== `.backup`) |
| 4 | Hindsight / ChromaDB | `~/.local/share/hindsight/` | `~/.local/share/hindsight/backups/hindsight.YYYYMMDD/` | ChromaDB collection export, else directory copy |

A source that does not exist yet (service has not created its state) is logged and
skipped — it is not a fatal error. Only a *present* source that fails to back up
triggers an alert.

## Rotation
Inside each `backups/` directory, entries older than 7 days (dated `YYYYMMDD`)
are removed every run. Retention is adjustable: `backup_state.sh --keep-days 14`.
Only dated backups are touched; other files in the directory are left alone.

## Run the backup
```bash
# Manual run (what cron does every day at 03:00)
/home/erika/projects/eidos/scripts/backup_state.sh

# JSON report
/home/erika/projects/eidos/scripts/backup_state.sh --json

# Dry run (report what would happen, write nothing)
/home/erika/projects/eidos/scripts/backup_state.sh --dry-run

# Different retention
/home/erika/projects/eidos/scripts/backup_state.sh --keep-days 14
```

Crontab entry (verify with `crontab -l`):
```
0 3 * * * /home/erika/projects/eidos/scripts/backup_state.sh >> /home/erika/.local/share/eidos/backup/backup-cron.log 2>&1
```

## Restore test (monthly, documented and tested)

**Procedure:**
1. Identify the latest dated backup for the target, e.g.
   `~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD`.
2. Copy it to a recovery location: `cp backups/SOUL.md.YYYYMMDD /tmp/restore/SOUL.md.restored`.
3. Verify byte-for-byte against the source: `cmp SOUL.md /tmp/restore/SOUL.md.restored`.
4. For SQLite: open the `.db` backup and run a query (it is a consistent online snapshot, == `.backup`).
5. For Hindsight: confirm the exported directory contains the collections/files.
6. Record date, target, and result below.

**Test result (2026-12-18):**
- SOUL.md restored from `~/.config/eidos/identity/backups/SOUL.md.20261218` → `cmp` identical to source ✅
- PRERS baseline restored from `~/.local/share/prers/backups/baseline_state.json.20261218` → `cmp` identical to source ✅
- Temporal-store SQLite `.backup` fixture → backup opens and returns the original rows ✅
- Hindsight directory-copy fixture → files + subdirectories copied ✅
- Rotation fixture → 8-day-old backups removed, 3-day-old kept, non-dated files untouched ✅

Restore the full set monthly (or after any incident) and note the result here.

## Common failures & recovery

| Failure | Symptom | First response |
|---|---|---|
| **Source missing** | `SKIPPED (source not found)` for temporal store / hindsight | Expected until the service creates its state; no action needed |
| **Backup target fails** | `FAIL (...)` + exit code 1; journal + webhook alert sent | `journalctl --user -t eidos-backup -f`; check `backup-state.log`; confirm disk space + permissions |
| **Rotation not trimming** | Backups older than 7 days still present | Confirm backup filenames end in `.YYYYMMDD`; run `--dry-run` to inspect |
| **Webhook silent** | `BACKUP_WEBHOOK_URL not set` in log | Set `BACKUP_WEBHOOK_URL` in the cron environment or the service unit; journal alert still fires |

## Escalation
- Page the on-call owner and attach: backup journal (`journalctl --user -t eidos-backup`), `backup-state.log`, the latest dated backup(s), and `crontab -l`.
- Related runbooks: `identity.md` (SOUL.md restore), `prers-service.md` (baseline staleness).

*One-page runbook. SOUL.md and the PRERS baseline are identity-critical — confirm the backup dirs exist before relying on them.*
