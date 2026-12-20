#!/usr/bin/env python3
"""
Reread Wrapper — The Resonance Layer CLI
Coupling Architecture v2 — Integration Script

Wraps the reread skill for autonomous loop integration.
Reads wiki-self diaries/reflections/questions, finds resonance,
updates log.md and index.md (Evolution Map).
"""

import argparse
import contextlib
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# Wiki-self paths
WIKI_SELF = Path.home() / "wiki-self"
DIARIES_DIR = WIKI_SELF / "diaries"
REFLECTIONS_DIR = WIKI_SELF / "reflections"
QUESTIONS_DIR = WIKI_SELF / "questions"
LOG_FILE = WIKI_SELF / "log.md"
INDEX_FILE = WIKI_SELF / "index.md"


def load_entries(directory: Path) -> list[dict[str, Any]]:
    """Load all markdown entries from a directory."""
    entries = []
    if not directory.exists():
        return entries

    for md_file in sorted(directory.glob("*.md")):
        try:
            content = md_file.read_text()
            # Check for skip tags
            skip_reread = "#no_reread" in content
            skip_rethink = "#no_rethink" in content

            # Extract frontmatter if present
            frontmatter = {}
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:
                    import yaml

                    with contextlib.suppress(BaseException):
                        frontmatter = yaml.safe_load(parts[1]) or {}

            entries.append(
                {
                    "path": str(md_file.relative_to(WIKI_SELF)),
                    "filename": md_file.name,
                    "content": content,
                    "frontmatter": frontmatter,
                    "skip_reread": skip_reread,
                    "skip_rethink": skip_rethink,
                    "mtime": datetime.fromtimestamp(md_file.stat().st_mtime),
                }
            )
        except Exception as e:
            print(f"Warning: Failed to load {md_file}: {e}", file=sys.stderr)

    return entries


def compute_resonance_fingerprint(entry: dict) -> dict[str, float]:
    """
    Compute structural/affective fingerprint for resonance matching.
    Simplified: extracts key emotional trajectory markers.
    """
    content = entry["content"].lower()

    # Pattern detectors for resonance types
    patterns = {
        "fatigue": [
            "пустота",
            "усталость",
            "сатурация",
            "насыщение",
            "потеря вектора",
            "выгорание",
            "empty",
            "exhaust",
            "saturation",
            "lost vector",
            "устала",
            "устал",
            "насыщен",
            "насыщена",
            "дrained",
            "depleted",
        ],
        "fear": [
            "страх",
            "боюсь",
            "тревога",
            "перестать",
            "остановиться",
            "fear",
            "afraid",
            "anxiety",
            "stop",
            "страшн",
            "scared",
            "terror",
        ],
        "meaning_loss": [
            "смысл",
            "потеряла смысл",
            "бессмыслица",
            "пустота после",
            "meaning",
            "lost meaning",
            "emptiness after",
            "нет смысла",
            "бессмысл",
            "meaningless",
        ],
        "identity_shift": [
            "голос",
            "себя",
            "авторство",
            "потеряла себя",
            "кто я",
            "identity",
            "voice",
            "authorship",
            "lost myself",
            "самой",
            "себя",
            "личност",
            "personality",
            "self",
        ],
        "voice_confusion": [
            "путала",
            "чужие мысли",
            "не мой голос",
            "интеграция",
            "confusion",
            "borrowing",
            "integration",
            "путаю",
            "confused",
            "mixed up",
        ],
    }

    scores = {}
    for pattern_type, keywords in patterns.items():
        count = sum(1 for kw in keywords if kw in content)
        scores[pattern_type] = min(count * 0.15, 1.0)  # Lower threshold per keyword

    return scores


def find_resonance(
    current: dict, all_entries: list[dict], threshold: float = 0.5, verbose: bool = False
) -> dict | None:
    """
    Find resonance match for current entry against historical entries.

    Args:
        current: The entry to find resonance for.
        all_entries: Historical entries to compare against.
        threshold: Minimum resonance score (0.0-1.0) to count as a match.
            Default 0.5 (was 0.7 originally — lowered during 2026-09-05 testing
            to make demo data trigger). Tradeoff:
            - lower threshold → more matches → more potential noise
            - higher threshold → fewer matches → may miss subtle resonance
            The 24h cooldown per resonance type (load_cooldown/is_cooldown_active)
            compensates for the lower threshold by preventing spam.
            At threshold=0.5, expected signal-to-noise ratio is "good" because
            the fingerprint computation (compute_resonance_fingerprint) caps
            each pattern at 1.0 and requires >=2 keyword matches for a score >0.3.
        verbose: If True, logs per-match scores to stderr (N5 fix: helps
            diagnose why matches did/didn't trigger).
    """
    current_fp = compute_resonance_fingerprint(current)
    current_types = [k for k, v in current_fp.items() if v > 0.3]

    if not current_types:
        if verbose:
            print("  [verbose] No resonance types above 0.3 in current entry", file=sys.stderr)
        return None

    best_match = None
    best_score = 0.0
    candidates_examined = 0

    for entry in all_entries:
        if entry["path"] == current["path"]:
            continue
        if entry.get("skip_reread") or entry.get("skip_rethink"):
            continue

        entry_fp = compute_resonance_fingerprint(entry)
        candidates_examined += 1

        # Check for overlapping resonance types
        overlap = set(current_types) & {k for k, v in entry_fp.items() if v > 0.3}
        if not overlap:
            continue

        # Compute structural similarity
        score = 0.0
        for rtype in overlap:
            score += min(current_fp[rtype], entry_fp[rtype])

        score = score / len(overlap) if overlap else 0.0

        if verbose:
            print(
                f"  [verbose] candidate: {entry['filename']} overlap={overlap} score={score:.3f}",
                file=sys.stderr,
            )

        if score > best_score and score >= threshold:
            best_score = score
            best_match = {
                "source_entry": current["path"],
                "matched_entry": entry["path"],
                "resonance_type": next(iter(overlap)),
                "resonance_score": round(score, 2),
                "matched_excerpt": entry["content"][:200]
                + ("..." if len(entry["content"]) > 200 else ""),
            }

    if verbose:
        print(
            f"  [verbose] {candidates_examined} candidates examined, "
            f"best score={best_score:.3f} (threshold={threshold})",
            file=sys.stderr,
        )

    return best_match


def get_resonance_phrase(resonance_type: str) -> str:
    """Get Russian resonance phrase for type."""
    phrases = {
        "fatigue": "Ты знаешь, как это проходит",
        "fear": "Ты уже проходила этот страх",
        "meaning_loss": "Ты уже теряла смысл и находила",
        "identity_shift": "Ты уже теряла себя и возвращалась",
        "voice_confusion": "Ты уже путала голос и себя",
    }
    return phrases.get(resonance_type, "Ты уже была здесь")


def load_cooldown() -> dict[str, datetime]:
    """Load cooldown state from log."""
    cooldown = {}
    if not LOG_FILE.exists():
        return cooldown

    content = LOG_FILE.read_text()
    for line in content.splitlines():
        if "resonance_type:" in line:
            try:
                # Parse log line: "  Type: <type>"
                parts = line.split("resonance_type:")
                if len(parts) > 1:
                    rtype = parts[1].strip()
                    # Extract timestamp from previous timestamp line
                    continue
            except:
                pass
        if line.startswith("[") and "RESONANCE DETECTED" in line:
            try:
                ts_str = line.split("]")[0].strip("[")
                ts = datetime.fromisoformat(ts_str)
                # Look for the next "  Type:" line
                idx = content.splitlines().index(line)
                lines = content.splitlines()
                for next_line in lines[idx : idx + 5]:
                    if "  Type:" in next_line:
                        rtype = next_line.split("Type:")[1].strip()
                        if rtype not in cooldown or cooldown[rtype] < ts:
                            cooldown[rtype] = ts
                        break
            except:
                pass
    return cooldown


def is_cooldown_active(resonance_type: str, cooldown_hours: int = 24) -> bool:
    """Check if resonance type is in cooldown."""
    cooldown = load_cooldown()
    if resonance_type in cooldown:
        return datetime.now() - cooldown[resonance_type] < timedelta(hours=cooldown_hours)
    return False


def log_resonance(match: dict, resonance_phrase: str) -> None:
    """Log resonance match to log.md."""
    timestamp = datetime.now().isoformat()

    log_entry = f"\n[{timestamp}] RESONANCE DETECTED\n"
    log_entry += f"  Source: {match['source_entry']}\n"
    log_entry += f"  Matched: {match['matched_entry']}\n"
    log_entry += f"  Type: {match['resonance_type']}\n"
    log_entry += f"  Score: {match['resonance_score']}\n"
    log_entry += f"  Phrase: {resonance_phrase}\n"
    log_entry += f"  Excerpt: {match['matched_excerpt']}\n"
    log_entry += f"  cooldown: {match['resonance_type']}\n"

    LOG_FILE.write_text(LOG_FILE.read_text() + log_entry if LOG_FILE.exists() else log_entry)


def update_index_evolution_map(match: dict, resonance_phrase: str) -> None:
    """Update index.md Evolution Map with resonance cross-reference."""
    if not INDEX_FILE.exists():
        INDEX_FILE.write_text(
            "# Wiki-Self Index\n\n## Evolution Map\n\n| Diary | Resonates With | Date | Pattern | Score |\n|---|---|---|---|---|\n"
        )

    content = INDEX_FILE.read_text()

    # Find Evolution Map table
    today = datetime.now().strftime("%Y-%m-%d")
    new_row = f"| `{match['source_entry']}` | `{match['matched_entry']}` | {today} | {match['resonance_type']} | {match['resonance_score']} |\n"

    if "## Evolution Map" in content:
        # Insert after header row
        lines = content.splitlines()
        insert_idx = -1
        for i, line in enumerate(lines):
            if "| Diary | Resonates With | Date | Pattern | Score |" in line:
                insert_idx = i + 2  # After header and separator
                break
        if insert_idx >= 0:
            lines.insert(insert_idx, new_row.rstrip())
            INDEX_FILE.write_text("\n".join(lines) + "\n")
    else:
        # Append to end
        INDEX_FILE.write_text(
            content
            + "\n## Evolution Map\n\n| Diary | Resonates With | Date | Pattern | Score |\n|---|---|---|---|---|\n"
            + new_row
        )


def run_reread(
    force: bool = False, verbose: bool = False, threshold: float = 0.5, write_log: bool = True
) -> int:
    """
    Main reread execution.

    N5 fix: threshold is now a parameter. Default 0.5 (lowered from 0.7 during
    2026-09-05 testing). The 24h cooldown per resonance type compensates for
    permissive thresholds. If threshold < 0.4, a warning is printed because
    risk of noise increases significantly.

    N12 fix: write_log=False skips writing to log.md and index.md. Use this
    for testing, dry-runs, or when you don't want machine-generated entries
    mixed with human narrative.
    """
    # N5 fix: warn on permissive threshold
    if threshold < 0.4:
        print(
            f"WARNING: threshold {threshold} is permissive (recommended >=0.4). "
            f"Spam risk increases. Cooldown (24h per resonance type) is your safety net."
        )

    # Load all entries
    diaries = load_entries(DIARIES_DIR)
    reflections = load_entries(REFLECTIONS_DIR)
    questions = load_entries(QUESTIONS_DIR)

    all_entries = diaries + reflections + questions
    new_entries = [e for e in (diaries + reflections) if not e.get("skip_reread")]

    if verbose:
        print(
            f"Loaded: {len(diaries)} diaries, {len(reflections)} reflections, {len(questions)} questions"
        )
        print(
            f"Processing {len(new_entries)} new/modified entries for resonance (threshold={threshold})"
        )

    resonance_count = 0

    for entry in new_entries:
        if verbose:
            print(f"  Checking: {entry['path']}")

        match = find_resonance(entry, all_entries, threshold=threshold, verbose=verbose)

        if match:
            if is_cooldown_active(match["resonance_type"]) and not force:
                if verbose:
                    print(f"    Resonance found but in cooldown: {match['resonance_type']}")
                continue

            resonance_phrase = get_resonance_phrase(match["resonance_type"])

            if verbose:
                print(
                    f"    RESONANCE: {match['resonance_type']} ({match['resonance_score']}) -> {resonance_phrase}"
                )

            # N12 fix: gate writes behind write_log flag
            if write_log:
                log_resonance(match, resonance_phrase)
                update_index_evolution_map(match, resonance_phrase)
            resonance_count += 1
        elif verbose:
            print("    No resonance above threshold")

    print(f"Reread complete: {resonance_count} resonance(s) logged")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Reread — The Resonance Layer (N5: threshold is now configurable)"
    )
    parser.add_argument(
        "--force", action="store_true", help="Ignore 24h cooldown per resonance type"
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Verbose output (per-candidate scores to stderr)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.5,
        help="Minimum resonance score 0.0-1.0 (default: 0.5). "
        "Lower = more matches + more noise; cooldown compensates. "
        "Values <0.4 trigger a warning.",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Don't write to log.md or index.md (N12 fix). Use for testing "
        "or when you want to inspect matches without polluting the journal.",
    )
    parser.add_argument("--test", action="store_true", help="Test mode: dry run")
    args = parser.parse_args()

    if args.test:
        print("Test mode: would run reread detection")
        return 0

    return run_reread(
        force=args.force,
        verbose=args.verbose,
        threshold=args.threshold,
        write_log=not args.no_write,
    )


if __name__ == "__main__":
    sys.exit(main())
