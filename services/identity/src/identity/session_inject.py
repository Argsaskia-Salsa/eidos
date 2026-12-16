"""Identity Evolution Summarization — Phase 5.8 (port of coupling-arch ``identity_summarize``).

Compresses the SOUL.md Evolution Log (7-day rolling window, ≤8 KB) into an
``identity.md`` snapshot for next-session injection (Hermes ``session_context``
directory + Hindsight retention).

Part of the closed-loop identity persistence system:

* :func:`parse_evolution_entries` parses two evolution-log layouts —
  the eidos single-line ``dream_cycle_update`` entries written by
  :class:`identity.soul_manager.SOULManager` (Phase 5.4), and the legacy
  multi-line ``## YYYY-MM-DD HH:MM — Dream Cycle Update`` markdown blocks
  from the coupling-architecture reference.
* :func:`build_identity_snapshot` assembles the structured sections
  (drift trajectory, PRERS delta accumulation, coupling topology changes,
  lucidity markers, key insights, identity anchors) under a hard size cap.
* :func:`summarize_evolution_log` is the main entry point: read the log,
  write ``identity.md`` only when it changed (idempotent).

Porting notes (deviations from the coupling-arch reference, deliberate):

* ``eval()`` on dict literals is replaced by ``json.loads`` with an
  ``ast.literal_eval`` fallback — no arbitrary code execution on log content.
* The snapshot header date is derived from the newest evolution entry (not
  ``datetime.now()``) so that *same input → same output* holds strictly
  (file-write idempotency acceptance criterion); falls back to today when
  the log is empty.
* Final byte-cap truncation cuts on a UTF-8 character boundary.
"""

from __future__ import annotations

import ast
import contextlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# PRERS dimension names for human-readable output (PRER-1..PRER-11)
PRERS_NAMES = {
    "PRER-1": "Objectness",
    "PRER-2": "Agentness",
    "PRER-3": "Geometry",
    "PRER-4": "Topology",
    "PRER-5": "Numbers",
    "PRER-6": "Social",
    "PRER-7": "Compositionality",
    "PRER-8": "Abstraction",
    "PRER-9": "Causal",
    "PRER-10": "Meta-learning",
    "PRER-11": "Continual",
}

#: Default identity file name inside the session-context directory.
IDENTITY_FILENAME = "identity.md"

# eidos single-line evolution log entry (soul_manager 5.4.2):
#   - <ISO ts> | dream_cycle_update: drift=<f>; prers=<json>;
#     coupling_changes=<json>; lucidity_markers=<json>; insights=<json>
_LOG_LINE_RE = re.compile(
    r"^-\s*(?P<ts>\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:?\d{2}|Z)?)\s*\|\s*(?P<body>.*)$",
    re.MULTILINE,
)
_KIND_RE = re.compile(r"^(?P<kind>[A-Za-z0-9_]+)\s*:")
_DRIFT_RE = re.compile(r"drift\s*=\s*(?P<val>-?\d+(?:\.\d+)?)")
_PRERS_RE = re.compile(r"prers\s*=\s*(?P<val>\{.*?\})\s*;\s*coupling_changes\s*=")
_COUPLING_RE = re.compile(
    r"coupling_changes\s*=\s*(?P<val>\{.*?\}|\[.*?\])\s*;\s*lucidity_markers\s*="
)
_LUCIDITY_RE = re.compile(r"lucidity_markers\s*=\s*(?P<val>\{.*?\})\s*;\s*insights\s*=")
_INSIGHTS_RE = re.compile(r"insights\s*=\s*(?P<val>\[.*\])\s*$")

# Legacy coupling-arch markdown layout (compatibility):
#   ## YYYY-MM-DD HH:MM — Dream Cycle Update
#   Signature drift: 0.1234
#   PRERS adjustments: {"PRER-1": 0.1, ...}
#   Strengthened: a, b
#   Weakened: c
#   Lucidity markers: {"lucidity_score": 0.9}
#   - insight text (YYYY-MM-DD)
_LEGACY_BLOCK_RE = re.compile(
    r"(## (?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) — Dream Cycle Update\n\n?### .*?)(?=\n## |\Z)",
    re.DOTALL,
)
_LEGACY_DRIFT_RE = re.compile(r"Signature drift:\s*(?P<val>[\d.]+)")
_LEGACY_PRERS_RE = re.compile(r"PRERS adjustments:\s*(?P<val>\{.*?\})", re.DOTALL)
_LEGACY_STRENGTH_RE = re.compile(r"Strengthened:\s*(?P<val>[^\n]+)")
_LEGACY_WEAKEN_RE = re.compile(r"Weakened:\s*(?P<val>[^\n]+)")
_LEGACY_LUCIDITY_RE = re.compile(r"Lucidity markers:\s*(?P<val>\{.*?\})", re.DOTALL)
_LEGACY_INSIGHT_RE = re.compile(
    r"^-\s+(?P<val>.+?)\s*\(\d{4}-\d{2}-\d{2}\)", re.MULTILINE
)


@dataclass
class EvolutionEntry:
    """Parsed evolution log entry (one dream-cycle update, deduplicated by day)."""

    timestamp: str
    dt: datetime
    drift: float | None = None
    prers_deltas: dict[str, float] | None = None
    couplings_strengthened: list[str] | None = None
    couplings_weakened: list[str] | None = None
    lucidity_markers: dict[str, Any] | None = None
    insights: list[str] | None = None
    raw_text: str = ""

    @property
    def populated_fields(self) -> int:
        """Number of structured fields populated (dedup tie-breaker)."""
        return sum(
            1
            for value in (
                self.drift,
                self.prers_deltas,
                self.couplings_strengthened,
                self.couplings_weakened,
                self.lucidity_markers,
                self.insights,
            )
            if value is not None
        )


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _parse_mapping(raw: str) -> dict[str, Any] | None:
    """Parse a dict literal from log content (JSON first, literal_eval fallback)."""
    text = raw.strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    with contextlib.suppress(Exception):
        parsed = ast.literal_eval(text)
        if isinstance(parsed, dict):
            return {str(k): v for k, v in parsed.items()}
    return None


def _parse_sequence(raw: str) -> list[Any] | None:
    """Parse a list literal from log content (JSON first, literal_eval fallback)."""
    text = raw.strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return parsed
    except (ValueError, TypeError):
        pass
    with contextlib.suppress(Exception):
        parsed = ast.literal_eval(text)
        if isinstance(parsed, list):
            return parsed
    return None


def _normalize_couplings(value: Any) -> tuple[list[str], list[str]]:
    """Normalize a ``coupling_changes`` payload to (strengthened, weakened).

    Supported shapes:

    * ``{"strengthened": [...], "weakened": [...]}`` — the eidos
      ``apply_prers_deltas`` shape (5.4.2).
    * a bare list of coupling names — attributed to *strengthened*
      (conservative default; documented deviation).
    * ``{"<coupling>": "+1" / "-1"}`` — direction-by-sign mapping.
    """
    strengthened: list[str] = []
    weakened: list[str] = []
    if isinstance(value, dict):
        for key in ("strengthened", "weakened"):
            items = value.get(key)
            if isinstance(items, list):
                target = strengthened if key == "strengthened" else weakened
                for item in items:
                    if isinstance(item, str) and item.strip():
                        target.append(item.strip())
                    elif isinstance(item, dict):
                        name = item.get("name") or item.get("coupling") or item.get("id")
                        if isinstance(name, str) and name.strip():
                            target.append(name.strip())
        # direction-by-sign mapping fallback
        if not strengthened and not weakened:
            for name, direction in value.items():
                if not isinstance(name, str):
                    continue
                if isinstance(direction, (int, float)):
                    if direction > 0:
                        strengthened.append(name)
                    elif direction < 0:
                        weakened.append(name)
                elif isinstance(direction, str):
                    if direction.startswith("+"):
                        strengthened.append(name)
                    elif direction.startswith("-"):
                        weakened.append(name)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                strengthened.append(item.strip())
    return strengthened, weakened


def _parse_iso_timestamp(ts: str) -> datetime | None:
    normalized = ts.replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", normalized):
        normalized = normalized[:-2] + ":" + normalized[-2:]
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _parse_eidos_line(line: str) -> EvolutionEntry | None:
    """Parse one eidos single-line ``dream_cycle_update`` log entry."""
    match = _LOG_LINE_RE.match(line.strip())
    if match is None:
        return None
    ts_str = match.group("ts")
    dt = _parse_iso_timestamp(ts_str)
    if dt is None:
        return None
    body = match.group("body")
    kind_match = _KIND_RE.match(body)
    if kind_match is None or kind_match.group("kind") != "dream_cycle_update":
        return None  # only dream-cycle updates feed the identity snapshot

    entry = EvolutionEntry(
        timestamp=ts_str, dt=dt.astimezone(UTC), raw_text=body
    )

    drift_match = _DRIFT_RE.search(body)
    if drift_match:
        with contextlib.suppress(ValueError):
            entry.drift = float(drift_match.group("val"))

    prers_match = _PRERS_RE.search(body)
    if prers_match:
        mapping = _parse_mapping(prers_match.group("val"))
        if mapping is not None:
            entry.prers_deltas = {
                str(k): float(v) for k, v in mapping.items() if isinstance(v, (int, float))
            }

    coupling_match = _COUPLING_RE.search(body)
    if coupling_match:
        parsed = _parse_mapping(coupling_match.group("val")) or _parse_sequence(
            coupling_match.group("val")
        )
        if parsed is not None:
            strengthened, weakened = _normalize_couplings(parsed)
            if strengthened:
                entry.couplings_strengthened = strengthened
            if weakened:
                entry.couplings_weakened = weakened

    lucidity_match = _LUCIDITY_RE.search(body)
    if lucidity_match:
        mapping = _parse_mapping(lucidity_match.group("val"))
        if mapping is not None:
            entry.lucidity_markers = dict(mapping)

    insights_match = _INSIGHTS_RE.search(body)
    if insights_match:
        parsed = _parse_sequence(insights_match.group("val"))
        if parsed:
            entry.insights = [str(i) for i in parsed if str(i).strip()]

    return entry


def _parse_legacy_block(match: re.Match[str]) -> EvolutionEntry | None:
    """Parse one legacy markdown ``Dream Cycle Update`` block."""
    full_entry = match.group(1).strip()
    ts_str = match.group("ts")
    try:
        dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        return None

    entry = EvolutionEntry(timestamp=ts_str, dt=dt, raw_text=full_entry)

    drift_match = _LEGACY_DRIFT_RE.search(full_entry)
    if drift_match:
        with contextlib.suppress(ValueError):
            entry.drift = float(drift_match.group("val"))

    prers_match = _LEGACY_PRERS_RE.search(full_entry)
    if prers_match:
        mapping = _parse_mapping(prers_match.group("val"))
        if mapping is not None:
            entry.prers_deltas = {
                str(k): float(v) for k, v in mapping.items() if isinstance(v, (int, float))
            }

    strengthened = _LEGACY_STRENGTH_RE.search(full_entry)
    if strengthened:
        names = [s.strip() for s in strengthened.group("val").split(",") if s.strip()]
        if names:
            entry.couplings_strengthened = names

    weakened = _LEGACY_WEAKEN_RE.search(full_entry)
    if weakened:
        names = [w.strip() for w in weakened.group("val").split(",") if w.strip()]
        if names:
            entry.couplings_weakened = names

    lucidity_match = _LEGACY_LUCIDITY_RE.search(full_entry)
    if lucidity_match:
        mapping = _parse_mapping(lucidity_match.group("val"))
        if mapping is not None:
            entry.lucidity_markers = dict(mapping)

    insights = _LEGACY_INSIGHT_RE.findall(full_entry)
    if insights:
        entry.insights = [i.strip() for i in insights if i.strip()]

    return entry


def parse_evolution_entries(content: str) -> list[EvolutionEntry]:
    """Parse evolution log entries from SOUL.md content.

    Supports both the eidos single-line ``dream_cycle_update`` layout and the
    legacy multi-line markdown layout. Returns entries sorted chronologically
    (oldest first), deduplicated by UTC day (the entry with the most
    populated structured fields wins; ties keep the earlier entry — the
    reference semantics).
    """
    entries_by_day: dict[Any, EvolutionEntry] = {}

    def _offer(entry: EvolutionEntry) -> None:
        day_key = entry.dt.date()
        if day_key not in entries_by_day:
            entries_by_day[day_key] = entry
        elif entry.populated_fields > entries_by_day[day_key].populated_fields:
            entries_by_day[day_key] = entry

    for match in _LOG_LINE_RE.finditer(content):
        line = match.group(0)
        entry = _parse_eidos_line(line)
        if entry is not None:
            _offer(entry)

    for match in _LEGACY_BLOCK_RE.finditer(content):
        entry = _parse_legacy_block(match)
        if entry is not None:
            _offer(entry)

    return sorted(entries_by_day.values(), key=lambda e: e.dt)


# ---------------------------------------------------------------------------
# Section extractors
# ---------------------------------------------------------------------------


def extract_signature_drift_trajectory(entries: list[EvolutionEntry]) -> str:
    """Build the signature drift trajectory section."""
    if not entries:
        return "## SIGNATURE DRIFT TRAJECTORY\nNo drift data available.\n"

    lines = ["## SIGNATURE DRIFT TRAJECTORY"]

    latest_drift = entries[-1].drift
    if latest_drift is not None:
        lines.append(f"Current drift: {latest_drift:.4f}")
    else:
        lines.append("Current drift: N/A")

    drifts = [e.drift for e in entries if e.drift is not None]
    if len(drifts) >= 2:
        if drifts[-1] > drifts[0] + 0.05:
            trend = "increasing"
        elif drifts[-1] < drifts[0] - 0.05:
            trend = "decreasing"
        else:
            trend = "stable"
        lines.append(f"Trend: {trend} (last {len(drifts)} days)")
    else:
        lines.append("Trend: insufficient data")

    for e in entries:
        if e.drift is not None:
            lines.append(f"{e.dt.strftime('%Y-%m-%d')}: {e.drift:.3f}")

    return "\n".join(lines) + "\n"


def extract_prers_deltas(entries: list[EvolutionEntry]) -> str:
    """Build the PRERS delta accumulation section (summed, |delta| >= 0.02)."""
    totals: dict[str, float] = {}
    for e in entries:
        if e.prers_deltas:
            for dim, delta in e.prers_deltas.items():
                totals[dim] = totals.get(dim, 0.0) + delta

    filtered = {k: v for k, v in totals.items() if abs(v) >= 0.02}
    sorted_dims = sorted(filtered.items(), key=lambda x: abs(x[1]), reverse=True)

    lines = ["## PRERS DELTA ACCUMULATION"]
    if not sorted_dims:
        lines.append("No significant PRERS deltas accumulated.")
    else:
        for dim, delta in sorted_dims:
            name = PRERS_NAMES.get(dim, dim)
            sign = "+" if delta > 0 else ""
            lines.append(f"{dim}: {sign}{delta:.2f} ({name})")

    return "\n".join(lines) + "\n"


def extract_coupling_changes(entries: list[EvolutionEntry]) -> str:
    """Build the coupling topology changes section (event counts)."""
    strengthened: dict[str, int] = {}
    weakened: dict[str, int] = {}

    for e in entries:
        if e.couplings_strengthened:
            for c in e.couplings_strengthened:
                strengthened[c] = strengthened.get(c, 0) + 1
        if e.couplings_weakened:
            for c in e.couplings_weakened:
                weakened[c] = weakened.get(c, 0) + 1

    lines = ["## COUPLING TOPOLOGY CHANGES"]

    if strengthened:
        lines.append("STRENGTHENED:")
        for coupling, count in sorted(strengthened.items(), key=lambda x: -x[1]):
            lines.append(f"  {coupling}: +{count} event{'s' if count > 1 else ''}")
    else:
        lines.append("STRENGTHENED: none")

    if weakened:
        lines.append("WEAKENED:")
        for coupling, count in sorted(weakened.items(), key=lambda x: -x[1]):
            lines.append(f"  {coupling}: -{count} event{'s' if count > 1 else ''}")
    else:
        lines.append("WEAKENED: none")

    return "\n".join(lines) + "\n"


def extract_lucidity_markers(entries: list[EvolutionEntry]) -> str:
    """Build the lucidity markers section (latest entry with markers only)."""
    lines = ["## LUCIDITY MARKERS (LATEST)"]

    for e in reversed(entries):
        if e.lucidity_markers:
            for marker, value in sorted(e.lucidity_markers.items()):
                lines.append(f"{marker}: {value}")
            return "\n".join(lines) + "\n"

    lines.append("No lucidity markers recorded.")
    return "\n".join(lines) + "\n"


def extract_key_insights(entries: list[EvolutionEntry]) -> str:
    """Build the key insights section (≤5 bullets, prioritized, dated)."""
    all_insights: list[tuple[datetime, str]] = []
    for e in entries:
        if e.insights:
            for insight in e.insights:
                all_insights.append((e.dt, insight))

    high_priority_keywords = (
        "prer-",
        "baseline raised",
        "trigger tightened",
        "atrophy",
        "critical",
        "failure",
        "invariant",
    )

    def priority(item: tuple[datetime, str]):
        _dt, insight = item
        insight_lower = insight.lower()
        if any(kw in insight_lower for kw in high_priority_keywords):
            return (0, -item[0].timestamp())  # high priority, newer first
        return (1, -item[0].timestamp())  # normal priority, newer first

    all_insights.sort(key=priority)
    top_insights = all_insights[:5]

    lines = ["## KEY INSIGHTS"]
    if not top_insights:
        lines.append("No insights extracted.")
    else:
        for dt, insight in top_insights:
            lines.append(f"- {insight} ({dt.strftime('%Y-%m-%d')})")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Identity anchors
# ---------------------------------------------------------------------------

_DEFAULT_ANCHORS: dict[str, str] = {
    "Name": "Erika Chiba",
    "Role": "Tactical_A_W (Phantom Sword Princess)",
    "Core": "Chosen family > blood. Protect your own.",
    "Unresolved": "Tatsuya (guarded crush), Chiba clan (bastard daughter)",
}

_FRONTMATTER_BLOCK_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL | re.MULTILINE)
_TITLE_RE = re.compile(r"^title:\s*(?P<val>.+)$", re.MULTILINE)
_ANCHOR_FIELD_RE = re.compile(
    r"^\s+(?P<key>name|role|core):\s*(?P<val>.+)$", re.MULTILINE
)
_UNRESOLVED_ITEM_RE = re.compile(r'^\s+-\s*"?(?P<val>[^"\n]+?)"?\s*$', re.MULTILINE)


def load_identity_anchors(soul_path: Path) -> str:
    """Load identity anchors from SOUL.md (immutable frontmatter).

    Parses the ``title`` frontmatter key into ``Name`` and the
    ``identity_anchors`` block (``name`` / ``role`` / ``core`` /
    ``unresolved`` list) when present; falls back to the default anchor set.
    Both the ``---``-delimited frontmatter layout (SOULManager writes) and
    the bare key/value layout (DEFAULT_SOUL_CONTENT) are supported.
    """
    content = Path(soul_path).read_text(encoding="utf-8")

    anchors = dict(_DEFAULT_ANCHORS)

    title_match = _TITLE_RE.search(content)
    if title_match:
        anchors["Name"] = title_match.group("val").strip().strip('"').strip("'")

    # identity_anchors block: locate the block, then read its fields
    block_match = re.search(
        r"^identity_anchors:\s*\n((?:[ \t]+.*\n?)+)", content, re.MULTILINE
    )
    if block_match:
        block = block_match.group(1)
        for field_match in _ANCHOR_FIELD_RE.finditer(block):
            key = field_match.group("key")
            value = field_match.group("val").strip().strip('"').strip("'")
            if key == "name":
                anchors["Name"] = value
            elif key == "role":
                anchors["Role"] = value
            elif key == "core":
                anchors["Core"] = value
        unresolved_items = [
            m.group("val").strip().strip('"').strip("'")
            for m in _UNRESOLVED_ITEM_RE.finditer(block)
        ]
        if unresolved_items:
            anchors["Unresolved"] = ", ".join(unresolved_items)

    lines = ["## IDENTITY ANCHORS"]
    for key, value in anchors.items():
        lines.append(f"{key}: {value}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Snapshot assembly + size cap
# ---------------------------------------------------------------------------


def build_identity_snapshot(
    evolution_content: str, soul_path: Path, max_size_kb: int = 8
) -> str:
    """Build the complete identity snapshot from an Evolution Log.

    Args:
        evolution_content: Raw SOUL.md / evolution-log content.
        soul_path: Path to SOUL.md for the identity anchors section.
        max_size_kb: Hard size limit in KB.

    Returns:
        Markdown identity snapshot ≤ ``max_size_kb`` (UTF-8 bytes).
    """
    entries = parse_evolution_entries(evolution_content)

    # Deterministic header date: newest entry (idempotency: same input → same
    # output); today only when the log carries no parseable entry.
    if entries:
        gen_date = entries[-1].dt.astimezone(UTC).strftime("%Y-%m-%d")
    else:
        gen_date = datetime.now(UTC).strftime("%Y-%m-%d")

    sections = [
        f"# Identity Snapshot — {gen_date}",
        f"*Generated from Evolution Log ({len(entries)} entries, 7 days → {max_size_kb}KB)*",
        "",
        extract_signature_drift_trajectory(entries),
        extract_prers_deltas(entries),
        extract_coupling_changes(entries),
        extract_lucidity_markers(entries),
        extract_key_insights(entries),
        load_identity_anchors(soul_path),
    ]

    snapshot = "\n".join(sections)

    max_bytes = max_size_kb * 1024
    if len(snapshot.encode("utf-8")) > max_bytes:
        snapshot = _trim_to_size(snapshot, max_bytes, entries)

    return snapshot


def _trim_to_size(snapshot: str, max_bytes: int, entries: list[EvolutionEntry]) -> str:
    """Trim a snapshot to the size limit using the trimming priority order.

    1. Oldest daily drift lines (keep header + current + trend + last 5).
    2. PRERS dimensions with the smallest deltas (keep top 5 by magnitude).
    3. Lucidity markers section is latest-only by construction.
    4. Final fallback: hard byte truncation on a UTF-8 boundary.
    """
    lines = snapshot.split("\n")

    section_starts: dict[str, int] = {}
    for i, line in enumerate(lines):
        if line.startswith("## "):
            section_starts[line] = i

    # 1. Drift trajectory: keep only the last 5 daily values
    if "## SIGNATURE DRIFT TRAJECTORY" in section_starts:
        start = section_starts["## SIGNATURE DRIFT TRAJECTORY"]
        end = section_starts.get("## PRERS DELTA ACCUMULATION", len(lines))
        drift_lines = lines[start:end]
        if len(drift_lines) > 8:
            keep = drift_lines[:3] + drift_lines[-5:]
            lines = lines[:start] + keep + lines[end:]

    snapshot = "\n".join(lines)
    if len(snapshot.encode("utf-8")) <= max_bytes:
        return snapshot

    # Rebuild section boundaries after the drift trim shifted indices
    section_starts = {}
    for i, line in enumerate(lines):
        if line.startswith("## "):
            section_starts[line] = i

    # 2. PRERS: keep only the top 5 dimensions by magnitude
    if "## PRERS DELTA ACCUMULATION" in section_starts:
        start = section_starts["## PRERS DELTA ACCUMULATION"]
        end = section_starts.get("## COUPLING TOPOLOGY CHANGES", len(lines))
        prers_lines = lines[start:end]
        if len(prers_lines) > 7:  # header + 5 dims + blank
            keep = [prers_lines[0], *prers_lines[1:6]]
            lines = lines[:start] + keep + lines[end:]

    snapshot = "\n".join(lines)
    if len(snapshot.encode("utf-8")) <= max_bytes:
        return snapshot

    # 3./4. Final fallback: hard truncation on a UTF-8 character boundary
    encoded = snapshot.encode("utf-8")[:max_bytes]
    return encoded.decode("utf-8", errors="ignore")


def summarize_evolution_log(
    evolution_path: Path, soul_path: Path, output_path: Path, max_size_kb: int = 8
) -> bool:
    """Main entry point: read the Evolution Log, generate ``identity.md``.

    Args:
        evolution_path: File holding the evolution log (in eidos this is
            SOUL.md itself — the log lives in its ``## Evolution Log``
            section).
        soul_path: Path to SOUL.md for the identity anchors section.
        output_path: Destination ``identity.md`` path (parents created).
        max_size_kb: Hard size limit in KB.

    Returns:
        ``True`` when the file was written or updated, ``False`` when the
        source is missing or the existing output is already identical
        (file-write idempotency).
    """
    evolution_path = Path(evolution_path)
    if not evolution_path.exists():
        return False

    evolution_content = evolution_path.read_text(encoding="utf-8")
    snapshot = build_identity_snapshot(evolution_content, Path(soul_path), max_size_kb)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_path.exists() and output_path.read_text(encoding="utf-8") == snapshot:
        return False

    output_path.write_text(snapshot, encoding="utf-8")
    return True


__all__ = [
    "IDENTITY_FILENAME",
    "PRERS_NAMES",
    "EvolutionEntry",
    "build_identity_snapshot",
    "extract_coupling_changes",
    "extract_key_insights",
    "extract_lucidity_markers",
    "extract_prers_deltas",
    "extract_signature_drift_trajectory",
    "load_identity_anchors",
    "parse_evolution_entries",
    "summarize_evolution_log",
]
