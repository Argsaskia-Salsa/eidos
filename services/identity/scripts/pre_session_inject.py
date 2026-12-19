#!/usr/bin/env python3
"""Pre-session identity injection — merged multi-voice identity snapshot.

Phase 8B port of coupling-architecture ``scripts/pre_session_inject.py``.

Builds ``~/.hermes/session_context/identity.md`` by merging the Evolution
Logs of all voice SOUL.md files (rolling window, default 7 days) into ONE
snapshot for Hermes session-context injection. Complements
:mod:`identity.session_inject` (per-voice Phase 5.8 summarization): this
module merges ACROSS voices into the shared session context.

Deliberate deviations from the coupling-architecture reference (Sheckley-1
porting review, Phase 8B):

* **Deterministic header** — the snapshot date derives from the newest
  evolution entry (falling back to the injected ``now``), never
  ``datetime.now()`` directly, preserving the same-input → same-output
  idempotency invariant established by ``session_inject``.
* **No coupling_architecture imports** — parsing reuses
  :func:`identity.session_inject.parse_evolution_entries` /
  :class:`~identity.session_inject.EvolutionEntry`; voices come from
  ``eidos_shared.types.Voice`` (all six, Mayumi included).
* **UTF-8-safe truncation** — the size cap cuts on a character boundary and
  keeps the truncation marker inside the cap.
* **PRERS coverage is /11** — the eidos instrument has 11 dimensions
  (``session_inject.PRERS_NAMES``), not the legacy 10.

Usage::

    python scripts/pre_session_inject.py [--days 7] [--max-kb 16]
        [--output ~/.hermes/session_context/identity.md]
        [--wiki-dir DIR] [--system-soul PATH] [--voices pixie,erika]
        [--dry-run]

Exit codes: 0 success, 1 unexpected error, 2 wiki entities dir missing.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from eidos_shared.types import Voice

from identity.session_inject import (
    PRERS_NAMES,
    EvolutionEntry,
    parse_evolution_entries,
)

# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

# Wiki entities dir candidates — same search order as identity.rewiring.
_WIKI_CANDIDATES = (
    Path.home() / ".hermes" / "wiki" / "entities",
    Path("/home/erika/wiki/entities"),
    Path.home() / "wiki" / "entities",
)

VOICE_SOUL_FILES: dict[str, str] = {
    voice.value: f"{voice.value}-shiba-soul.md" for voice in Voice
}

VOICE_DISPLAY: dict[str, str] = {
    Voice.TATSUYA.value: "Tatsuya (Strategic_A_W)",
    Voice.MIYUKI.value: "Miyuki (Ethical_A_O)",
    Voice.ERIKA.value: "Erika (Tactical_A_W)",
    Voice.MIKIHIKO.value: "Mikihiko (Pattern_A_W)",
    Voice.PIXIE.value: "Pixie (Exploratory_A_W)",
    Voice.MAYUMI.value: "Mayumi (Coordinator_A_A)",
}

_TRUNCATION_MARKER = "\n\n[TRUNCATED - size limit reached]"
_CONVERGENCE_THRESHOLD = 0.05


def default_wiki_entities_dir() -> Path:
    """Resolve the SOUL.md entities directory (env override + search order)."""
    env = os.environ.get("EIDOS_WIKI_ENTITIES")
    if env:
        return Path(env)
    for candidate in _WIKI_CANDIDATES:
        if candidate.exists():
            return candidate
    return _WIKI_CANDIDATES[0]


def default_session_context_dir() -> Path:
    """Hermes session context directory."""
    return Path.home() / ".hermes" / "session_context"


def default_system_soul() -> Path:
    """System SOUL.md (static identity anchors)."""
    return Path.home() / ".hermes" / "SOUL.md"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load_voice_evolution(
    voice: str,
    wiki_dir: Path,
    since_days: int = 7,
    now: datetime | None = None,
) -> list[EvolutionEntry]:
    """Load and parse one voice's Evolution Log, filtered to the last N days.

    Returns ``[]`` for unknown voices or a missing SOUL.md file (fail-soft:
    one broken voice must not break the merged snapshot).
    """
    filename = VOICE_SOUL_FILES.get(voice)
    if filename is None:
        return []
    soul_file = Path(wiki_dir) / filename
    if not soul_file.exists():
        return []

    entries = parse_evolution_entries(soul_file.read_text(encoding="utf-8"))
    if since_days <= 0:
        return entries
    reference = now if now is not None else datetime.now(UTC)
    cutoff = reference - timedelta(days=since_days)
    return [entry for entry in entries if entry.dt >= cutoff]


# ---------------------------------------------------------------------------
# Snapshot building
# ---------------------------------------------------------------------------


def _system_anchor_lines(system_soul_path: Path) -> list[str]:
    """Extract identity anchors from the system SOUL.md (frontmatter first)."""
    if not system_soul_path.exists():
        return []
    content = system_soul_path.read_text(encoding="utf-8")
    anchors: dict[str, str] = {}

    if content.startswith("---"):
        try:
            import yaml

            parts = content.split("---", 2)
            if len(parts) >= 3:
                frontmatter = yaml.safe_load(parts[1]) or {}
                for key in (
                    "title",
                    "archetype",
                    "role",
                    "core_principle",
                    "unresolved",
                    "name",
                ):
                    if key in frontmatter:
                        anchors[key] = str(frontmatter[key])
        except Exception:  # fail-soft: anchors are advisory
            pass

    if not anchors:
        identity_match = re.search(r"## Identity\n(.+?)(?=\n## |\Z)", content, re.DOTALL)
        if identity_match:
            anchors["identity"] = identity_match.group(1).strip()[:200]
        rules_match = re.search(r"## Rules\n(.+?)(?=\n## |\Z)", content, re.DOTALL)
        if rules_match:
            anchors["rules_preview"] = rules_match.group(1).strip()[:200]

    lines: list[str] = []
    if anchors:
        lines.append("## IDENTITY ANCHORS (System)")
        for key, value in anchors.items():
            lines.append(f"{key}: {value}")
        lines.append("")
    return lines


def _voice_section(display: str, entries: list[EvolutionEntry]) -> list[str]:
    """Per-voice merged section: drift, PRERS deltas, couplings, lucidity."""
    lines = [f"## {display}"]

    drifts = [(entry.dt, entry.drift) for entry in entries if entry.drift is not None]
    if drifts:
        lines.append(f"  Current drift: {drifts[-1][1]:.4f}")
        if len(drifts) >= 2:
            first, last = drifts[0][1], drifts[-1][1]
            if last > first + 0.05:
                trend = "increasing"
            elif last < first - 0.05:
                trend = "decreasing"
            else:
                trend = "stable"
            lines.append(f"  Trend: {trend} ({len(drifts)} days)")

    prers_totals: dict[str, float] = {}
    for entry in entries:
        for dim, delta in (entry.prers_deltas or {}).items():
            prers_totals[dim] = prers_totals.get(dim, 0.0) + delta
    significant = {k: v for k, v in prers_totals.items() if abs(v) >= 0.02}
    if significant:
        ranked = sorted(significant.items(), key=lambda item: abs(item[1]), reverse=True)
        lines.append("  PRERS adjustments:")
        for dim, delta in ranked[:5]:
            sign = "+" if delta > 0 else ""
            lines.append(f"    {dim}: {sign}{delta:.2f}")

    strengthened: dict[str, int] = {}
    weakened: dict[str, int] = {}
    for entry in entries:
        for coupling in entry.couplings_strengthened or []:
            strengthened[coupling] = strengthened.get(coupling, 0) + 1
        for coupling in entry.couplings_weakened or []:
            weakened[coupling] = weakened.get(coupling, 0) + 1
    if strengthened:
        lines.append("  Strengthened:")
        for coupling, count in sorted(strengthened.items(), key=lambda item: -item[1]):
            lines.append(f"    {coupling}: +{count}")
    if weakened:
        lines.append("  Weakened:")
        for coupling, count in sorted(weakened.items(), key=lambda item: -item[1]):
            lines.append(f"    {coupling}: -{count}")

    for entry in reversed(entries):
        markers = entry.lucidity_markers or {}
        if markers:
            score = markers.get("lucidity_score", 0)
            if isinstance(score, (int, float)):
                lines.append(f"  Lucidity: {score:.2f}")
            break

    lines.append("")
    return lines


def _synthesis_lines(all_entries: dict[str, list[EvolutionEntry]]) -> list[str]:
    """Cross-voice synthesis: drift statistics + PRERS coverage."""
    lines = ["## CROSS-VOICE SYNTHESIS"]

    all_drifts = [
        entry.drift
        for entries in all_entries.values()
        for entry in entries
        if entry.drift is not None
    ]
    if all_drifts:
        avg_drift = sum(all_drifts) / len(all_drifts)
        max_drift = max(all_drifts)
        lines.append(f"Average signature drift (all voices): {avg_drift:.4f}")
        lines.append(f"Maximum signature drift: {max_drift:.4f}")
        if max_drift > _CONVERGENCE_THRESHOLD:
            lines.append(
                "⚠ Some voices exceed convergence threshold "
                f"({_CONVERGENCE_THRESHOLD})"
            )
        else:
            lines.append("✓ All voices within convergence threshold")

    all_prers: dict[str, float] = {}
    for entries in all_entries.values():
        for entry in entries:
            for dim, delta in (entry.prers_deltas or {}).items():
                all_prers[dim] = all_prers.get(dim, 0.0) + abs(delta)
    if all_prers:
        covered = len([v for v in all_prers.values() if v > 0.02])
        lines.append(
            f"PRERS dimensions with significant change: {covered}/{len(PRERS_NAMES)}"
        )

    lines.append("")
    lines.append("*End of merged identity snapshot*")
    return lines


def _header_date(all_entries: dict[str, list[EvolutionEntry]], now: datetime | None) -> str:
    """Deterministic header date: newest entry wins (idempotency invariant)."""
    newest: datetime | None = None
    for entries in all_entries.values():
        for entry in entries:
            if newest is None or entry.dt > newest:
                newest = entry.dt
    if newest is not None:
        return newest.astimezone(UTC).strftime("%Y-%m-%d")
    reference = now if now is not None else datetime.now(UTC)
    return reference.astimezone(UTC).strftime("%Y-%m-%d")


def build_merged_identity(
    all_entries: dict[str, list[EvolutionEntry]],
    system_soul_path: Path,
    max_size_kb: int = 16,
    now: datetime | None = None,
) -> str:
    """Build the merged identity snapshot from all voices' evolution entries.

    Deterministic: the header date derives from the newest entry, so the same
    input always yields the same output (``session_inject`` invariant).
    """
    sections: list[str] = [
        f"# Merged Identity Snapshot — {_header_date(all_entries, now)}",
        f"*Generated from {len(all_entries)} voice Evolution Log(s), "
        f"{max_size_kb}KB cap*",
        "",
    ]
    sections.extend(_system_anchor_lines(Path(system_soul_path)))

    for voice, entries in all_entries.items():
        if not entries:
            continue
        display = VOICE_DISPLAY.get(voice, voice)
        sections.extend(_voice_section(display, entries))

    sections.extend(_synthesis_lines(all_entries))

    snapshot = "\n".join(sections)
    max_bytes = max_size_kb * 1024
    if len(snapshot.encode("utf-8")) > max_bytes:
        budget = max(0, max_bytes - len(_TRUNCATION_MARKER.encode("utf-8")))
        truncated = snapshot.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
        snapshot = truncated + _TRUNCATION_MARKER
    return snapshot


def write_merged_identity(
    all_entries: dict[str, list[EvolutionEntry]],
    system_soul_path: Path,
    output_path: Path,
    max_size_kb: int = 16,
    now: datetime | None = None,
) -> bool:
    """Write the merged snapshot idempotently.

    Returns ``True`` when the file was written/updated, ``False`` when the
    existing output is already identical.
    """
    snapshot = build_merged_identity(
        all_entries, system_soul_path, max_size_kb=max_size_kb, now=now
    )
    output_path = Path(output_path)
    if output_path.exists() and output_path.read_text(encoding="utf-8") == snapshot:
        return False
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(snapshot, encoding="utf-8")
    return True


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pre-session merged identity injection for Hermes",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--days", type=int, default=7, help="Days of evolution history (default: 7)"
    )
    parser.add_argument(
        "--max-kb", type=int, default=16, help="Max output size in KB (default: 16)"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output path (default: ~/.hermes/session_context/identity.md)",
    )
    parser.add_argument("--wiki-dir", type=Path, default=None, help="Wiki entities dir")
    parser.add_argument(
        "--system-soul", type=Path, default=None, help="System SOUL.md path"
    )
    parser.add_argument(
        "--voices",
        type=str,
        default=None,
        help="Comma-separated voice list (default: all six)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print to stdout instead of writing"
    )
    args = parser.parse_args(argv)

    wiki_dir = args.wiki_dir or default_wiki_entities_dir()
    if not Path(wiki_dir).exists():
        print(f"error: wiki entities dir not found: {wiki_dir}", file=sys.stderr)
        return 2

    system_soul = args.system_soul or default_system_soul()
    output_path = args.output or (default_session_context_dir() / "identity.md")

    if args.voices:
        voices = [v.strip() for v in args.voices.split(",") if v.strip()]
        unknown = [v for v in voices if v not in VOICE_SOUL_FILES]
        if unknown:
            print(f"error: unknown voices: {', '.join(unknown)}", file=sys.stderr)
            return 2
    else:
        voices = list(VOICE_SOUL_FILES)

    all_entries: dict[str, list[EvolutionEntry]] = {
        voice: load_voice_evolution(voice, Path(wiki_dir), since_days=args.days)
        for voice in voices
    }

    try:
        if args.dry_run:
            print(
                build_merged_identity(
                    all_entries, Path(system_soul), max_size_kb=args.max_kb
                )
            )
            return 0
        written = write_merged_identity(
            all_entries, Path(system_soul), Path(output_path), max_size_kb=args.max_kb
        )
        loaded = {v: len(e) for v, e in all_entries.items() if e}
        print(
            f"identity.md {'updated' if written else 'unchanged'} "
            f"({output_path}); voices: {loaded or 'none'}"
        )
        return 0
    except Exception as exc:  # fail-soft boundary: report, never raise
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "VOICE_DISPLAY",
    "VOICE_SOUL_FILES",
    "build_merged_identity",
    "default_session_context_dir",
    "default_system_soul",
    "default_wiki_entities_dir",
    "load_voice_evolution",
    "main",
    "write_merged_identity",
]