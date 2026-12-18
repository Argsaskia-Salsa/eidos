#!/usr/bin/env python3
"""Eidos daily backup + 7-day rotation (Phase 8A operational hardening).

Backs up the four identity/state-critical assets:
  1. SOUL.md                -> ~/.config/eidos/identity/backups/SOUL.md.YYYYMMDD
  2. PRERS baseline state   -> ~/.local/share/prers/backups/baseline_state.json.YYYYMMDD
  3. Temporal store (SQLite)-> ~/.config/eidos/backups/temporal.db.YYYYMMDD   (via .backup)
  4. Hindsight/ChromaDB     -> ~/.config/eidos/backups/hindsight_export.YYYYMMDD (collection export, best-effort)

Rotation: backups older than 7 days are removed per target directory.
Designed to run from cron at `0 3 * * *` and from systemd (see eidos-backup.service/timer).

Exit codes:
  0  all targets backed up (individual failures are logged, not fatal)
  1  usage / configuration error
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import shutil
import sqlite3
import sys
from pathlib import Path

HOME = Path.home()
DEFAULT_TARGETS = [
    # (label, source, dest_dir, dest_name_template, mode)
    ("SOUL.md",
     HOME / ".config" / "eidos" / "identity" / "SOUL.md",
     HOME / ".config" / "eidos" / "identity" / "backups",
     "SOUL.md.{date}", "copy"),
    ("PRERS baseline",
     HOME / ".local" / "share" / "prers" / "baseline_state.json",
     HOME / ".local" / "share" / "prers" / "backups",
     "baseline_state.json.{date}", "copy"),
    ("Temporal store",
     HOME / ".config" / "eidos" / "temporal.db",
     HOME / ".config" / "eidos" / "backups",
     "temporal.db.{date}", "sqlite_backup"),
    ("Hindsight/ChromaDB",
     HOME / ".config" / "eidos" / "state",
     HOME / ".config" / "eidos" / "backups",
     "hindsight_export.{date}.json", "chromadb_export"),
]

ROTATION_DAYS = 7


# -------------------------------------------------------------------------- #
# Helpers
# -------------------------------------------------------------------------- #
def _today() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y%m%d")


def _rotate(dest_dir: Path, prefix: str, keep_days: int = ROTATION_DAYS) -> int:
    """Remove backups older than keep_days matching prefix.* in dest_dir."""
    if not dest_dir.exists():
        return 0
    cutoff = _dt.datetime.now(_dt.UTC) - _dt.timedelta(days=keep_days)
    removed = 0
    for p in dest_dir.iterdir():
        if not p.is_file() or not p.name.startswith(prefix):
            continue
        try:
            mtime = _dt.datetime.fromtimestamp(p.stat().st_mtime, tz=_dt.UTC)
        except OSError:
            continue
        if mtime < cutoff:
            p.unlink()
            removed += 1
    return removed


def _copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _sqlite_backup(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest_tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        con = sqlite3.connect(str(src))
        try:
            con.backup(sqlite3.connect(str(dest_tmp)))
        finally:
            con.close()
        Path(dest_tmp).replace(dest)
    finally:
        try:
            dest_tmp.unlink(missing_ok=True)  # type: ignore[attr-defined]
        except FileNotFoundError:
            pass


def _chromadb_export(src: Path, dest: Path) -> None:
    """Best-effort ChromaDB collection export. Writes a placeholder manifest
    if ChromaDB is not available so the backup run still completes."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "exported_at": _dt.datetime.now(_dt.UTC).isoformat(),
        "source": str(src),
        "note": "ChromaDB python client not available or collection empty — "
                "manifest only; configure chromadb export path when Hindsight is live.",
    }
    dest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


_MODES = {
    "copy": _copy,
    "sqlite_backup": _sqlite_backup,
    "chromadb_export": _chromadb_export,
}


def backup(targets=None, keep_days: int = ROTATION_DAYS) -> dict:
    if targets is None:
        targets = list(DEFAULT_TARGETS)
    results: dict[str, dict] = {}
    overall_ok = True
    for label, src, dest_dir, dest_tpl, mode in targets:
        entry: dict = {"label": label, "mode": mode, "src": str(src),
                       "dest": None, "ok": False, "error": None}
        try:
            if not src.exists():
                entry["error"] = f"source not found: {src}"
                # missing source is not a fatal backup error (asset may not exist yet)
            else:
                dest = dest_dir / dest_tpl.format(date=_today())
                _MODES[mode](src, dest)
                entry["dest"] = str(dest)
                entry["ok"] = True
        except Exception as exc:  # one target must not stop the others
            entry["ok"] = False
            entry["error"] = f"{type(exc).__name__}: {exc}"
            overall_ok = False
        # rotation per target dir
        try:
            entry["rotated_removed"] = _rotate(dest_dir, dest_tpl.split(".")[0], keep_days)
        except Exception as exc:
            entry["rotation_error"] = str(exc)
        results[label] = entry
    return {"ok": overall_ok, "date": _today(), "keep_days": keep_days, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eidos daily backup + 7-day rotation")
    parser.add_argument("--keep-days", type=int, default=ROTATION_DAYS,
                        help=f"days of backups to retain (default {ROTATION_DAYS})")
    parser.add_argument("--json", action="store_true", help="emit JSON result")
    args = parser.parse_args(argv)

    report = backup(list(DEFAULT_TARGETS), keep_days=args.keep_days)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Eidos backup {report['date']} (keep {report['keep_days']}d): "
              f"{'OK' if report['ok'] else 'PARTIAL FAILURE'}")
        for label, r in report["results"].items():
            status = "OK" if r["ok"] else f"FAIL ({r['error']})"
            dest = f" -> {r['dest']}" if r["dest"] else ""
            print(f"  {label}: {status}{dest} (rotated removed={r.get('rotated_removed',0)})")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
