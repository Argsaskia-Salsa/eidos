#!/usr/bin/env python3
"""SOUL.md nightly refresh CLI — operational evolution-log refresh.

Phase 8B port (adapted) of coupling-architecture ``scripts/update_soul_md.py``
(``SOULUpdater``). In eidos the dream cycle already applies evolution updates
via :meth:`identity.soul_manager.SOULManager.save` (``identity/dream.py``);
this CLI provides the standalone operational refresh path (runbook: SOUL.md
recovery / manual nightly refresh): for each voice, load the SOULManager,
record a dated ``soul_refresh`` entry in the evolution log (dedup-by-day,
latest wins), re-record signature drift fail-soft, and persist atomically.

Deliberate deviations from the legacy reference (Sheckley-1 porting review):

* **No Hindsight recall in the log content** — the entry is day-stable
  (``voice`` + UTC day + optional note) so same-day re-runs dedup cleanly;
  drift/modulation details are reported in the result payload and journal,
  not baked into the dedup key.
* **Dry-run is strictly read-only** — no SOUL file is created or written.
* **Voice set = eidos_shared Voice enum** (six voices, Mayumi included).

Usage::

    python scripts/update_soul_md.py --voice pixie [--soul-dir DIR]
    python scripts/update_soul_md.py --all [--dry-run] [--note TEXT]

Exit codes: 0 success, 2 invalid voice argument.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import Voice

from identity.soul_manager import SOULManager

VALID_VOICES: tuple[str, ...] = tuple(voice.value for voice in Voice)

ENTRY_KIND = "soul_refresh"


def soul_filename(voice: str) -> str:
    """SOUL.md filename for a voice in the wiki entities layout."""
    return f"{voice}-shiba-soul.md"


def _resolve_soul_path(voice: str, soul_path: Path | None, soul_dir: Path | None) -> Path:
    if soul_path is not None:
        return Path(soul_path)
    directory = soul_dir if soul_dir is not None else Path.cwd()
    return Path(directory) / soul_filename(voice)


def _build_entry_content(voice: str, day_key: str, note: str | None) -> str:
    content = f"{ENTRY_KIND}: voice={voice} day={day_key}"
    if note:
        content += f" note={note}"
    return content


def refresh_voice(
    voice: str,
    soul_path: Path | None = None,
    soul_dir: Path | None = None,
    dry_run: bool = False,
    note: str | None = None,
    timestamp: float | None = None,
) -> dict[str, Any]:
    """Refresh one voice's SOUL.md evolution log.

    Returns a result dict: ``status`` is ``refreshed`` (entry appended or
    day-deduped), ``dry_run`` (read-only preview), or ``error``.
    """
    if voice not in VALID_VOICES:
        return {
            "voice": voice,
            "status": "error",
            "error": f"unknown voice: {voice} (valid: {', '.join(VALID_VOICES)})",
        }

    resolved = _resolve_soul_path(voice, soul_path, soul_dir)
    ts = timestamp if timestamp is not None else datetime.now(UTC).timestamp()
    day_key = datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d")
    content = _build_entry_content(voice, day_key, note)

    if dry_run:
        return {
            "voice": voice,
            "status": "dry_run",
            "appended": False,
            "soul_path": str(resolved),
            "entry": content,
        }

    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        manager = SOULManager(voice_id=voice, soul_path=resolved)
        manager.load()

        # Fail-soft drift reporting (never blocks the refresh).
        drift: dict[str, Any] = {}
        try:
            drift = manager.get_signature_drift() or {}
        except Exception as exc:  # pragma: no cover - fail-soft path
            drift = {"error": str(exc)}

        appended = manager.log_evolution(content, timestamp=ts, dedup_by_day=True)
        if appended:
            # Persist: save() with no vector updates writes the file (and the
            # evolution log) atomically without adding a second entry.
            manager.save({})
        return {
            "voice": voice,
            "status": "refreshed",
            "appended": appended,
            "soul_path": str(resolved),
            "entry": content,
            "drift": drift,
        }
    except Exception as exc:
        return {"voice": voice, "status": "error", "error": str(exc)}


def refresh_all(
    voices: list[str],
    soul_dir: Path | None = None,
    dry_run: bool = False,
    note: str | None = None,
    timestamp: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Refresh every voice; invalid voices yield per-voice error entries."""
    return {
        voice: refresh_voice(
            voice,
            soul_dir=soul_dir,
            dry_run=dry_run,
            note=note,
            timestamp=timestamp,
        )
        for voice in voices
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="SOUL.md nightly evolution-log refresh (operational CLI)",
    )
    parser.add_argument(
        "--voice",
        action="append",
        default=None,
        help=f"Voice to refresh (repeatable). Valid: {', '.join(VALID_VOICES)}",
    )
    parser.add_argument("--all", action="store_true", help="Refresh all six voices")
    parser.add_argument(
        "--soul-dir",
        type=Path,
        default=None,
        help="Directory holding <voice>-shiba-soul.md files",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing")
    parser.add_argument("--note", type=str, default=None, help="Free-form note for the entry")
    parser.add_argument(
        "--timestamp", type=float, default=None, help="Override epoch timestamp (tests)"
    )
    args = parser.parse_args(argv)

    voices: list[str] = list(args.voice or [])
    if args.all:
        voices = list(VALID_VOICES)
    if not voices:
        parser.error("provide --voice and/or --all")

    invalid = [v for v in voices if v not in VALID_VOICES]
    if invalid:
        print(f"error: unknown voices: {', '.join(invalid)}", file=sys.stderr)
        return 2

    results = refresh_all(
        voices,
        soul_dir=args.soul_dir,
        dry_run=args.dry_run,
        note=args.note,
        timestamp=args.timestamp,
    )
    for voice, result in results.items():
        status = result["status"]
        detail = result.get("entry", result.get("error", ""))
        print(f"{voice}: {status} — {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ENTRY_KIND",
    "VALID_VOICES",
    "main",
    "refresh_all",
    "refresh_voice",
    "soul_filename",
]