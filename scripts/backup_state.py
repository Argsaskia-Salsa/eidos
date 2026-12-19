#!/usr/bin/env python3
"""Eidos daily state backup with 7-day rotation (Honoka — Phase 8A).

Backs up the four identity / memory-critical state files:

  1. SOUL.md
     ~/.config/eidos/identity/SOUL.md
     -> ~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD          (plain copy)
  2. PRERS baseline state
     ~/.local/share/prers/baseline_state.json
     -> ~/.local/share/prers/backups/baseline_state.json.YYYYMMDD   (plain copy)
  3. Temporal store (SQLite)
     ~/.local/share/temporal-store/*.db
     -> ~/.local/share/temporal-store/backups/temporal-store.YYYYMMDD.db
                                                    (SQLite online backup == `.backup`)
  4. Hindsight / ChromaDB
     ~/.local/share/hindsight/
     -> ~/.local/share/hindsight/backups/hindsight.YYYYMMDD/        (ChromaDB export, else dir copy)

Rotation: inside each backup directory, entries dated older than ROTATION_DAYS
(default 7) are removed.  A source that does not exist yet is logged and
skipped — it is not a fatal error, since services create their state lazily.

Designed to run from cron at ``0 3 * * *`` (see backup_state.sh).

Exit codes:
  0  every *present* source was backed up (missing sources are skipped)
  1  configuration/usage error, or at least one present source failed
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import run

HOME = Path.home()
ROTATION_DAYS = 7
DATE_RE = re.compile(r"(\d{8})")

LOG_DIR = HOME / ".local" / "share" / "eidos" / "backup"
LOG_FILE = LOG_DIR / "backup-state.log"

WEBHOOK_URL_ENV = "BACKUP_WEBHOOK_URL"
JOURNAL_TAG = "eidos-backup"

# One entry per state file from the task table.
# ``dest`` uses {date} = YYYYMMDD; for multi-file glob targets {stem} is also
# available.  ``glob`` is set when the source is a directory of files to match.
DEFAULT_TARGETS = [
    {
        "label": "SOUL.md",
        "src": HOME / ".config" / "eidos" / "identity" / "SOUL.md",
        "backup_dir": HOME / ".config" / "eidos" / "identity" / "backups",
        "dest": "SOUL.md.{date}",
        "mode": "copy",
    },
    {
        "label": "PRERS baseline",
        "src": HOME / ".local" / "share" / "prers" / "baseline_state.json",
        "backup_dir": HOME / ".local" / "share" / "prers" / "backups",
        "dest": "baseline_state.json.{date}",
        "mode": "copy",
    },
    {
        "label": "Temporal store",
        "src": HOME / ".local" / "share" / "temporal-store",
        "backup_dir": HOME / ".local" / "share" / "temporal-store" / "backups",
        "dest": "temporal-store.{date}.db",
        "mode": "sqlite_backup",
        "glob": "*.db",
    },
    {
        "label": "Hindsight / ChromaDB",
        "src": HOME / ".local" / "share" / "hindsight",
        "backup_dir": HOME / ".local" / "share" / "hindsight" / "backups",
        "dest": "hindsight.{date}",
        "mode": "directory_copy",
    },
]


# -------------------------------------------------------------------------- #
# Logging
# -------------------------------------------------------------------------- #
def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def today_str() -> str:
    return now_utc().strftime("%Y%m%d")


def _ensure_log_dir() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def log(message: str, level: str = "INFO") -> None:
    """Append a JSON line to the log file and echo to stdout/stderr."""
    _ensure_log_dir()
    line = json.dumps(
        {"ts": now_utc().isoformat(), "level": level, "msg": message},
        ensure_ascii=False,
    )
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    out = sys.stderr if level in ("ERROR", "WARN") else sys.stdout
    print(line, file=out)


# -------------------------------------------------------------------------- #
# Alerting: journal + webhook (best-effort, never fails the backup run)
# -------------------------------------------------------------------------- #
def _journal(message: str, priority: str = "err") -> None:
    """Deliver a message to the systemd journal (systemd-cat -> logger)."""
    payload = message.encode("utf-8")
    for cmd in (
        ["systemd-cat", "-t", JOURNAL_TAG, "-p", priority],
        ["logger", "-t", JOURNAL_TAG, "-p", f"user.{priority}"],
    ):
        try:
            run(cmd, input=payload, timeout=10, check=False)
            return
        except FileNotFoundError:
            continue
        except Exception as exc:  # pragma: no cover - best effort
            log(f"journal delivery via {cmd[0]} failed: {exc}", "WARN")
    log("journal unavailable; alert recorded in log only", "WARN")


def _webhook(payload: dict) -> None:
    url = os.environ.get(WEBHOOK_URL_ENV)
    if not url:
        log("BACKUP_WEBHOOK_URL not set; skipping webhook alert", "INFO")
        return
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "eidos-backup/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
        log("webhook alert delivered", "INFO")
    except Exception as exc:
        log(f"webhook delivery failed: {exc}", "WARN")


def _host() -> str:
    try:
        return os.uname().nodename  # type: ignore[attr-defined]
    except Exception:
        return "unknown"


# -------------------------------------------------------------------------- #
# Backup modes
# -------------------------------------------------------------------------- #
def _copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _sqlite_backup(src: Path, dest: Path) -> None:
    """Consistent snapshot via the SQLite online backup API (== `.backup`)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    source = sqlite3.connect(str(src))
    try:
        dest_conn = sqlite3.connect(str(tmp))
        try:
            source.backup(dest_conn)  # online, consistent snapshot
        finally:
            dest_conn.close()
    finally:
        source.close()
    tmp.replace(dest)


def _chromadb_export(src: Path, dest: Path) -> bool:
    """Best-effort ChromaDB collection export. Returns False when unavailable."""
    try:
        import chromadb  # type: ignore
    except Exception:
        return False
    try:
        client = chromadb.PersistentClient(path=str(src))
        collections = client.list_collections()
        dest.mkdir(parents=True, exist_ok=True)
        export = {
            "exported_at": now_utc().isoformat(),
            "source": str(src),
            "collections": [],
        }
        for col in collections:
            try:
                data = col.get()
            except Exception:
                data = None
            export["collections"].append(
                {
                    "name": col.name,
                    "id": getattr(col, "id", None),
                    "count": len(data.get("ids", [])) if data else 0,
                }
            )
        (dest / "chromadb_export.json").write_text(
            json.dumps(export, indent=2), encoding="utf-8"
        )
        return True
    except Exception:
        return False


def _directory_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Never back up the backup directory itself (avoid recursion).
    shutil.copytree(
        src,
        dest,
        symlinks=False,
        ignore=shutil.ignore_patterns("backups", "__pycache__", "*.tmp"),
    )


_MODES = {
    "copy": _copy,
    "sqlite_backup": _sqlite_backup,
    "directory_copy": _directory_copy,
}


# -------------------------------------------------------------------------- #
# Rotation
# -------------------------------------------------------------------------- #
def _date_from_name(name: str):
    m = DATE_RE.search(name)
    if not m:
        return None
    try:
        return dt.datetime.strptime(m.group(1), "%Y%m%d").date()
    except ValueError:
        return None


def rotate(backup_dir: Path, keep_days: int) -> int:
    """Remove backups older than keep_days in backup_dir. Returns count removed."""
    if not backup_dir.exists():
        return 0
    cutoff = now_utc().date() - dt.timedelta(days=keep_days)
    removed = 0
    for entry in list(backup_dir.iterdir()):
        file_date = _date_from_name(entry.name)
        if file_date is None:
            continue
        if file_date <= cutoff:  # older than the retention window
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try:
                    entry.unlink()
                except FileNotFoundError:
                    pass
            removed += 1
    return removed


# -------------------------------------------------------------------------- #
# Core backup routine
# -------------------------------------------------------------------------- #
def backup(targets=None, keep_days: int = ROTATION_DAYS, dry_run: bool = False) -> dict:
    if targets is None:
        targets = list(DEFAULT_TARGETS)
    today = today_str()
    results: dict = {}
    any_failure = False
    any_present = False

    for t in targets:
        label = t["label"]
        src: Path = t["src"]
        backup_dir: Path = t["backup_dir"]
        mode = t["mode"]
        glob_pat = t.get("glob")
        dest_tpl = t["dest"]

        entry: dict = {
            "label": label,
            "mode": mode,
            "src": str(src),
            "dest": None,
            "ok": False,
            "skipped": False,
            "error": None,
        }

        try:
            # Resolve the concrete source(s) to back up.
            if glob_pat:
                if not src.exists():
                    log(
                        f"[{label}] source directory not found: {src}; skipping "
                        "(service may not have created state yet)",
                        "WARN",
                    )
                    entry["skipped"] = True
                    entry["error"] = "source directory not found"
                    results[label] = entry
                    continue
                sources = sorted(src.glob(glob_pat))
                if not sources:
                    log(
                        f"[{label}] no {glob_pat} files in {src}; nothing to back up",
                        "WARN",
                    )
                    entry["skipped"] = True
                    entry["error"] = f"no {glob_pat} files found"
                    results[label] = entry
                    continue
            else:
                if not src.exists():
                    log(
                        f"[{label}] source not found: {src}; skipping "
                        "(service may not have created state yet)",
                        "WARN",
                    )
                    entry["skipped"] = True
                    entry["error"] = "source not found"
                    results[label] = entry
                    continue
                sources = [src]

            any_present = True

            if dry_run:
                for s in sources:
                    if glob_pat and len(sources) > 1:
                        dest_name = f"{s.stem}.{today}.db"
                    elif glob_pat:
                        dest_name = dest_tpl.format(date=today)
                    else:
                        dest_name = dest_tpl.format(date=today)
                    log(
                        f"[dry-run] [{label}] would back up {s} -> "
                        f"{backup_dir / dest_name}",
                        "INFO",
                    )
                entry["ok"] = True
                results[label] = entry
                continue

            # Perform each source backup.
            last_dest = None
            for s in sources:
                if glob_pat and len(sources) > 1:
                    dest_name = f"{s.stem}.{today}.db"
                elif glob_pat:
                    dest_name = dest_tpl.format(date=today)
                else:
                    dest_name = dest_tpl.format(date=today)
                dest = backup_dir / dest_name
                if mode == "sqlite_backup":
                    _sqlite_backup(s, dest)
                elif mode == "directory_copy":
                    # Try ChromaDB export first; fall back to directory copy.
                    if not _chromadb_export(s, dest):
                        _directory_copy(s, dest)
                else:
                    _MODES[mode](s, dest)
                last_dest = dest
                log(f"[{label}] backed up {s} -> {dest}", "INFO")

            entry["dest"] = str(last_dest)
            entry["ok"] = True
        except Exception as exc:  # one target must not stop the others
            any_failure = True
            entry["ok"] = False
            entry["error"] = f"{type(exc).__name__}: {exc}"
            log(f"[{label}] backup FAILED: {entry['error']}", "ERROR")

        # Rotation per backup directory.
        try:
            entry["rotated_removed"] = rotate(backup_dir, keep_days)
        except Exception as exc:
            entry["rotation_error"] = str(exc)
            log(f"[{label}] rotation failed: {exc}", "WARN")

        results[label] = entry

    # Alerting: any present source that failed -> journal + webhook.
    if any_failure:
        summary = {
            "event": "eidos_backup_failure",
            "date": today,
            "host": _host(),
            "keep_days": keep_days,
            "results": results,
        }
        failed = [
            l
            for l, r in results.items()
            if not r["ok"] and not r["skipped"]
        ]
        msg = f"eidos-backup: {today} — backup failure detected. Failed targets: {failed}"
        _journal(msg, "err")
        _webhook(summary)

    return {
        "ok": (not any_failure),
        "date": today,
        "keep_days": keep_days,
        "dry_run": dry_run,
        "any_present": any_present,
        "results": results,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Eidos daily state backup with 7-day rotation (Honoka)"
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=ROTATION_DAYS,
        help=f"days of backups to retain (default {ROTATION_DAYS})",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit JSON result to stdout"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be done without writing",
    )
    args = parser.parse_args(argv)

    report = backup(keep_days=args.keep_days, dry_run=args.dry_run)
    if args.json or args.dry_run:
        print(json.dumps(report, indent=2))
    else:
        status = "OK" if report["ok"] else "PARTIAL FAILURE"
        print(
            f"Eidos backup {report['date']} (keep {report['keep_days']}d): {status}"
        )
        for label, r in report["results"].items():
            if r["skipped"]:
                print(f"  {label}: SKIPPED ({r['error']})")
            else:
                state = "OK" if r["ok"] else f"FAIL ({r['error']})"
                dest = f" -> {r['dest']}" if r["dest"] else ""
                print(
                    f"  {label}: {state}{dest} "
                    f"(rotated removed={r.get('rotated_removed', 0)})"
                )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
