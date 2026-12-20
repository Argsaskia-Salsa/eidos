#!/usr/bin/env python3
"""Hermes script deployment glue — sync eidos service scripts to ~/.hermes/scripts.

Phase 8B port (adapted) of coupling-architecture ``scripts/sync_hermes_scripts.py``.
The Hermes runtime and several cron jobs consume scripts from
``~/.hermes/scripts``; this tool keeps that directory aligned with the eidos
service scripts declared in :data:`DEFAULT_MANIFEST`.

Deliberate deviations from the legacy reference (Sheckley-1 porting review):

* ``--dry-run`` / ``--check`` actually work — the legacy version silently
  ignored ``--dry-run``, which made the daily cron sync-drift check vacuous.
* The manifest is eidos-specific (``services/*/scripts``), data-driven, and
  verifiable: ``test_default_manifest_exists_in_repo`` guards every entry.
* Deterministic report: synced / skipped (identical) / failed / drifted.

Usage::

    python hermes/scripts/sync_scripts.py [--dest ~/.hermes/scripts]
        [--repo-root DIR] [--manifest FILE.json] [--dry-run] [--check] [--list]

Exit codes: 0 success / in sync, 1 drift under --check or copy failures,
2 configuration error.
"""

from __future__ import annotations

import argparse
import filecmp
import json
import shutil
import sys
from pathlib import Path
from typing import Any

# (repo-relative source, deployed filename) — every entry must exist in-repo.
DEFAULT_MANIFEST: tuple[tuple[str, str], ...] = (
    ("services/autonomy-core/scripts/config_validate.py", "config_validate.py"),
    ("services/autonomy-core/scripts/approve_decision.py", "approve_decision.py"),
    ("services/autonomy-core/scripts/cron_health_monitor.py", "cron_health_monitor.py"),
    ("services/autonomy-core/scripts/eidos_backup.py", "eidos_backup.py"),
    ("services/autonomy-core/scripts/subjectivity_report.py", "subjectivity_report.py"),
    ("services/autonomy-core/scripts/validate_composition.py", "validate_composition.py"),
    ("services/prers-service/scripts/capture_baseline.py", "capture_baseline.py"),
    ("services/eidos-gateway/scripts/test_llm_endpoint.py", "test_llm_endpoint.py"),
    ("services/identity/scripts/pre_session_inject.py", "pre_session_inject.py"),
    ("services/identity/scripts/update_soul_md.py", "update_soul_md.py"),
    ("services/identity/scripts/reread.py", "reread.py"),
    ("services/identity/scripts/rethink.py", "rethink.py"),
    ("services/identity/scripts/run_crystallization.py", "run_crystallization.py"),
    ("services/identity/scripts/run_dream_cycle.py", "run_dream_cycle.py"),
    ("services/identity/scripts/apply_counterfactual.py", "apply_counterfactual.py"),
    ("services/prers-service/scripts/validate_psychometrics.py", "validate_psychometrics.py"),
    ("evals/smoke/smoke_b12.py", "smoke_b12.py"),
)


def resolve_repo_root(start: Path) -> Path:
    """Walk up from ``start`` until the eidos repo root is found."""
    candidate = Path(start).resolve()
    for parent in [candidate, *candidate.parents]:
        if (parent / "services").is_dir() and (parent / "pyproject.toml").exists():
            return parent
    raise FileNotFoundError(f"eidos repo root not found from {start}")


def load_manifest(
    repo_root: Path, manifest: list[tuple[str, str]] | None = None
) -> list[tuple[str, str]]:
    """Return manifest entries whose source exists under ``repo_root``."""
    entries = list(manifest) if manifest is not None else list(DEFAULT_MANIFEST)
    return [
        (src, dest) for src, dest in entries if (Path(repo_root) / src).exists()
    ]


def sync(
    repo_root: Path,
    manifest: list[tuple[str, str]],
    dest: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy manifest scripts into ``dest``; identical files are skipped.

    Returns a report dict with ``synced`` / ``skipped`` / ``failed`` lists.
    Dry-run plans the work without touching the filesystem.
    """
    repo_root = Path(repo_root)
    dest = Path(dest)
    synced: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    for src_rel, dest_name in manifest:
        src = repo_root / src_rel
        target = dest / dest_name
        try:
            if not src.exists():
                failed.append(f"{src_rel} (source missing)")
                continue
            if target.exists() and filecmp.cmp(src, target, shallow=False):
                skipped.append(dest_name)
                continue
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
            synced.append(dest_name)
        except OSError as exc:
            failed.append(f"{dest_name}: {exc}")

    return {
        "synced": len(synced),
        "skipped": len(skipped),
        "failed": failed,
        "synced_files": synced,
        "skipped_files": skipped,
        "dry_run": dry_run,
    }


def check(
    repo_root: Path, manifest: list[tuple[str, str]], dest: Path
) -> dict[str, Any]:
    """Report drift between manifest sources and the deployed copies."""
    repo_root = Path(repo_root)
    dest = Path(dest)
    drifted: list[str] = []
    missing_sources: list[str] = []

    for src_rel, dest_name in manifest:
        src = repo_root / src_rel
        target = dest / dest_name
        if not src.exists():
            missing_sources.append(src_rel)
            continue
        if not target.exists() or not filecmp.cmp(src, target, shallow=False):
            drifted.append(dest_name)

    return {
        "drifted": sorted(drifted),
        "missing_sources": sorted(missing_sources),
        "in_sync": not drifted and not missing_sources,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync eidos service scripts to the Hermes scripts directory"
    )
    parser.add_argument(
        "--repo-root", type=Path, default=None, help="Eidos repo root (auto-detected)"
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path.home() / ".hermes" / "scripts",
        help="Destination directory (default: ~/.hermes/scripts)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="JSON manifest file [[src, dest], ...] (default: built-in manifest)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Plan without writing")
    parser.add_argument(
        "--check", action="store_true", help="Exit 1 on drift instead of syncing"
    )
    parser.add_argument("--list", action="store_true", help="List the manifest and exit")
    args = parser.parse_args(argv)

    try:
        repo_root = args.repo_root or resolve_repo_root(Path(__file__).resolve().parent)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    repo_root = Path(repo_root)

    if args.list:
        entries = (
            json.loads(args.manifest.read_text(encoding="utf-8"))
            if args.manifest
            else list(DEFAULT_MANIFEST)
        )
        for src, dest_name in entries:
            print(f"{src} -> {dest_name}")
        return 0

    try:
        manifest_entries = (
            [(str(src), str(dest_name)) for src, dest_name in json.loads(
                args.manifest.read_text(encoding="utf-8")
            )]
            if args.manifest
            else None
        )
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(f"error: cannot read manifest {args.manifest}: {exc}", file=sys.stderr)
        return 2

    manifest = load_manifest(repo_root, manifest_entries)
    if not manifest:
        print("error: manifest empty after filtering (no sources exist)", file=sys.stderr)
        return 2

    if args.check:
        report = check(repo_root, manifest, args.dest)
        if report["in_sync"]:
            print(f"in sync: {len(manifest)} file(s) at {args.dest}")
            return 0
        print(f"DRIFT at {args.dest}:")
        for name in report["drifted"]:
            print(f"  - {name}")
        for src_rel in report["missing_sources"]:
            print(f"  - (source missing) {src_rel}")
        return 1

    report = sync(repo_root, manifest, args.dest, dry_run=args.dry_run)
    verb = "would sync" if args.dry_run else "synced"
    print(
        f"{verb}: {report['synced']}, skipped (identical): {report['skipped']}, "
        f"failed: {len(report['failed'])} -> {args.dest}"
    )
    for failure in report["failed"]:
        print(f"  FAILED: {failure}", file=sys.stderr)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_MANIFEST",
    "check",
    "load_manifest",
    "main",
    "resolve_repo_root",
    "sync",
]