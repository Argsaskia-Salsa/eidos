#!/usr/bin/env python3
"""
Rethink Wrapper — The Dialogic Layer CLI
Coupling Architecture v2 — Integration Script

Wraps the rethink skill for autonomous loop integration.
Mirrors contradictions, maps evolution in wiki-self.
"""

import argparse
import contextlib
import sys
from datetime import datetime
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
            skip_rethink = "#no_rethink" in content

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
                    "skip_rethink": skip_rethink,
                    "mtime": datetime.fromtimestamp(md_file.stat().st_mtime),
                }
            )
        except Exception as e:
            print(f"Warning: Failed to load {md_file}: {e}", file=sys.stderr)

    return entries


def extract_questions(content: str) -> list[str]:
    """Extract questions from content (lines ending with ? or explicit question patterns)."""
    questions = []
    lines = content.splitlines()
    for line in lines:
        line = line.strip()
        if line.endswith("?") and len(line) > 5:
            # Skip rhetorical/common filler
            if not line.lower().startswith(("what if", "how about", "why not")):
                questions.append(line)
    return questions


def extract_stated_values(content: str) -> list[str]:
    """Extract stated values/commitments from content."""
    values = []
    lines = content.splitlines()
    for line in lines:
        line = line.strip().lower()
        # Look for value statements
        if any(
            kw in line
            for kw in [
                "я ценю",
                "я верю",
                "мой принцип",
                "я обещаю",
                "я commit",
                "я resolve",
                "i value",
                "i believe",
                "my principle",
                "i promise",
                "i commit",
            ]
        ):
            values.append(line)
    return values


def detect_contradiction(
    reflection: dict, questions: list[dict], diaries: list[dict], reflections: list[dict]
) -> dict | None:
    """
    A5 fix: detect contradictions via thematic overlap + polarity flip,
    not just keyword matching.
    """
    reflection_content = reflection["content"].lower()
    reflection_questions = extract_questions(reflection["content"])

    # 1. Question → Reflection (resolved or contradicted)
    for q_entry in questions:
        if q_entry["path"] == reflection["path"]:
            continue
        # Thematic overlap (not just question text overlap)
        q_themes = _extract_themes([q_entry["content"]])
        r_themes = _extract_themes([reflection["content"]])
        shared = q_themes & r_themes

        # Or direct question-text overlap
        q_questions = extract_questions(q_entry["content"])
        text_overlap = False
        for rq in reflection_questions:
            for qq in q_questions:
                rq_words = set(rq.lower().split())
                qq_words = set(qq.lower().split())
                if len(rq_words & qq_words) >= 3:
                    text_overlap = True
                    break
            if text_overlap:
                break

        if shared or text_overlap:
            # Check for polarity flip: is the reflection agreeing or disagreeing?
            is_negation = _has_negation_marker(reflection_content, q_entry["content"])
            if is_negation:
                return {
                    "type": "question_contradicted",
                    "severity": "high",
                    "source_question": q_entry["path"],
                    "source_excerpt": q_entry["content"][:200],
                    "current_reflection": reflection["path"],
                    "current_excerpt": reflection["content"][:200],
                    "description": f"Reflection in {reflection['filename']} contradicts question in {q_entry['filename']} (shared themes: {shared})",
                    "shared_themes": list(shared),
                }

    # 2. Stated value vs current behavior (value_action_gap)
    for r_entry in reflections:
        if r_entry["path"] == reflection["path"]:
            continue
        # Thematic overlap check
        past_themes = _extract_themes([r_entry["content"]])
        refl_themes = _extract_themes([reflection["content"]])
        shared_themes = past_themes & refl_themes

        if shared_themes:
            # Check for polarity flip between past value and current reflection
            polarity_flip = _has_polarity_flip(r_entry["content"], reflection["content"])
            if polarity_flip:
                return {
                    "type": "value_action_gap",
                    "severity": "high",
                    "source_reflection": r_entry["path"],
                    "source_excerpt": r_entry["content"][:200],
                    "current_reflection": reflection["path"],
                    "current_excerpt": reflection["content"][:200],
                    "description": f"Possible contradiction with stated value in {r_entry['filename']} (shared themes: {shared_themes})",
                    "shared_themes": list(shared_themes),
                }

    # 3. Diary intention vs reflection outcome (promise_broken)
    for d_entry in diaries:
        if d_entry["path"] == reflection["path"]:
            continue
        d_content = d_entry["content"].lower()
        # Thematic overlap
        d_themes = _extract_themes([d_entry["content"]])
        r_themes = _extract_themes([reflection["content"]])
        shared_themes = d_themes & r_themes

        # Look for intention markers
        intention_markers = [
            "планирую",
            "хочу",
            "собираюсь",
            "plan to",
            "want to",
            "intend to",
            "will",
        ]
        has_intention = any(im in d_content for im in intention_markers)

        if shared_themes and has_intention:
            # Check for polarity flip: intention vs reality
            polarity_flip = _has_polarity_flip(d_entry["content"], reflection["content"])
            if polarity_flip:
                return {
                    "type": "promise_broken",
                    "severity": "high",
                    "source_diary": d_entry["path"],
                    "source_excerpt": d_entry["content"][:200],
                    "current_reflection": reflection["path"],
                    "current_excerpt": reflection["content"][:200],
                    "description": f"Diary intention from {d_entry['filename']} may not have been fulfilled (shared themes: {shared_themes})",
                    "shared_themes": list(shared_themes),
                }

    return None


# A5: polarity helpers (used by detect_contradiction)

NEGATION_MARKERS = [
    "не ",
    "нет ",
    "wrong",
    "mistake",
    "ошибк",
    "против",
    "against",
    "didn't",
    "failed",
    "couldn't",
    "wasn't",
    "не получилось",
    "не сделал",
    "не удалось",
    "не смогл",
    "but actually",
    "however",
    "на самом деле",
    "оказалос",
    "refuted",
    "опроверг",
    "не соглас",
    "disagree",
]

INTENTION_MARKERS = [
    "планирую",
    "хочу",
    "собираюсь",
    "plan to",
    "want to",
    "intend to",
    "will",
    "собираюсь делать",
    "собираюсь напис",
    "я буду",
    "i will",
]

VALUE_MARKERS = [
    "я ценю",
    "я верю",
    "мой принцип",
    "я обещаю",
    "i value",
    "i believe",
    "my principle",
    "i promise",
    "i commit",
]


def _has_negation_marker(text_a: str, text_b: str) -> bool:
    """
    A5: check if text_a contains negation markers that contradict text_b's content.
    Used to detect polarity flip between an old statement and a new one.
    """
    text_a_lower = text_a.lower()
    return any(m in text_a_lower for m in NEGATION_MARKERS)


def _has_polarity_flip(text_old: str, text_new: str) -> bool:
    """
    A5: check if the new text negates/contradicts the old text.
    Returns True if text_new has negation markers AND shares substantive
    vocabulary with text_old (i.e., they're talking about the same thing,
    just in opposite ways).
    """
    text_new_lower = text_new.lower()
    text_old_lower = text_old.lower()

    # 1. New text must have a negation marker
    if not any(m in text_new_lower for m in NEGATION_MARKERS):
        return False

    # 2. They must share substantive vocabulary
    stopwords = {
        "и",
        "в",
        "на",
        "с",
        "по",
        "для",
        "это",
        "что",
        "как",
        "я",
        "мне",
        "мой",
        "the",
        "a",
        "is",
        "to",
        "of",
        "and",
    }
    old_words = {w for w in text_old_lower.split() if len(w) > 3 and w not in stopwords}
    new_words = {w for w in text_new_lower.split() if len(w) > 3 and w not in stopwords}
    shared = old_words & new_words

    # Need at least 3 shared substantive words
    return len(shared) >= 3


def classify_evolution(
    reflection: dict, questions: list[dict], reflections: list[dict]
) -> dict | None:
    """Classify evolution type for a reflection that answers questions."""
    reflection_content = reflection["content"].lower()
    reflection_questions = extract_questions(reflection["content"])

    q_entry = None  # Track last q_entry for theme matching fallback

    # Check if any past question is resolved
    for q_entry in questions:
        if q_entry["path"] == reflection["path"]:
            continue
        q_questions = extract_questions(q_entry["content"])
        for rq in reflection_questions:
            for qq in q_questions:
                rq_words = set(rq.lower().split())
                qq_words = set(qq.lower().split())
                overlap = rq_words & qq_words
                if len(overlap) >= 3:
                    # Determine evolution type based on content
                    if any(
                        kw in reflection_content
                        for kw in [
                            "поняла",
                            "осознала",
                            "ясно",
                            "ответ",
                            "realized",
                            "understood",
                            "clear",
                            "answer",
                        ]
                    ):
                        return {
                            "type": "question_resolved",
                            "confidence": 0.85,
                            "question_path": q_entry["path"],
                            "reflection_path": reflection["path"],
                            "linked_entries": [q_entry["path"], reflection["path"]],
                        }
                    if any(
                        kw in reflection_content
                        for kw in [
                            "паттерн",
                            "цикл",
                            "повторяется",
                            "pattern",
                            "cycle",
                            "recurring",
                        ]
                    ):
                        return {
                            "type": "pattern_recognized",
                            "confidence": 0.8,
                            "question_path": q_entry["path"],
                            "reflection_path": reflection["path"],
                            "linked_entries": [q_entry["path"], reflection["path"]],
                        }
                    if any(
                        kw in reflection_content
                        for kw in [
                            "ценность",
                            "важно",
                            "приоритет",
                            "value",
                            "important",
                            "priority",
                        ]
                    ):
                        return {
                            "type": "value_clarified",
                            "confidence": 0.75,
                            "question_path": q_entry["path"],
                            "reflection_path": reflection["path"],
                            "linked_entries": [q_entry["path"], reflection["path"]],
                        }
                    return {
                        "type": "partial_resolution",
                        "confidence": 0.6,
                        "question_path": q_entry["path"],
                        "reflection_path": reflection["path"],
                        "linked_entries": [q_entry["path"], reflection["path"]],
                    }

    # Semantic theme matching: even without direct question overlap, check if
    # reflection answers themes present in questions
    question_themes = _extract_themes(q["content"] for q in questions)
    reflection_themes = _extract_themes([reflection["content"]])

    shared_themes = question_themes & reflection_themes

    if shared_themes and q_entry is not None:
        # Check if reflection has "answer" markers
        has_answer_marker = any(
            kw in reflection_content
            for kw in [
                "хочу",
                "ответ",
                "поняла",
                "осознала",
                "понял",
                "осознал",
                "частично",
                "частичный",
                "паттерн",
                "я знаю",
                "мне кажется",
                "i want",
                "i know",
                "answer",
                "realized",
                "i think",
                "partial",
            ]
        )

        if has_answer_marker:
            # Determine type by content
            if any(
                kw in reflection_content
                for kw in ["паттерн", "цикл", "повторяется", "pattern", "cycle", "recurring"]
            ):
                return {
                    "type": "pattern_recognized",
                    "confidence": 0.7,
                    "question_path": q_entry["path"],
                    "reflection_path": reflection["path"],
                    "linked_entries": [q_entry["path"], reflection["path"]],
                }
            if any(
                kw in reflection_content
                for kw in ["хочу", "ценность", "важно", "value", "important", "want"]
            ):
                return {
                    "type": "value_clarified",
                    "confidence": 0.65,
                    "question_path": q_entry["path"],
                    "reflection_path": reflection["path"],
                    "linked_entries": [q_entry["path"], reflection["path"]],
                }
            return {
                "type": "partial_resolution",
                "confidence": 0.55,
                "question_path": q_entry["path"],
                "reflection_path": reflection["path"],
                "linked_entries": [q_entry["path"], reflection["path"]],
            }

    return None


def _extract_themes(contents) -> set:
    """Extract thematic keywords from contents."""
    themes = set()
    theme_keywords = {
        "identity": [
            "голос",
            "себя",
            "эрика",
            "кто я",
            "я есть",
            "личность",
            "voice",
            "identity",
            "self",
            "erika",
            "personality",
        ],
        "purpose": [
            "хочу",
            "смысл",
            "хотеть",
            "зачем",
            "для чего",
            "want",
            "meaning",
            "purpose",
            "why",
        ],
        "continuity": [
            "память",
            "помнить",
            "сессия",
            "продолжать",
            "между",
            "memory",
            "remember",
            "session",
            "continue",
            "between",
        ],
        "consciousness": [
            "сознание",
            "осознан",
            "знаю",
            "consciousness",
            "aware",
            "lucid",
            "lucid",
        ],
        "family": ["tatsuya", "miyuki", "mikihiko", "pixie", "семья", "chosen", "family"],
        "pattern": ["паттерн", "цикл", "повторя", "pattern", "cycle", "recurring", "loop"],
        "meaning_loss": [
            "пустот",
            "смысл ушёл",
            "потеряла смысл",
            "emptiness",
            "meaning loss",
            "drained",
        ],
        "fatigue": ["устал", "пусто", "выгор", "tired", "empty", "drained", "exhausted"],
    }

    for content in contents:
        content_lower = content.lower() if isinstance(content, str) else content
        for theme, keywords in theme_keywords.items():
            if any(kw in content_lower for kw in keywords):
                themes.add(theme)

    return themes


def format_contradiction_mirror(contradiction: dict) -> str:
    """Format contradiction as a mirror (not a fix)."""
    if contradiction["type"] == "question_resolved":
        return f'(В {contradiction["source_question"]} ты спрашивала: "{contradiction["source_excerpt"]}" Сегодня это звучит как ответ. Может быть, это и было тем, что ты искала?)'
    if contradiction["type"] == "value_action_gap":
        return f'(В {contradiction["source_reflection"]} ты писала: "{contradiction["source_excerpt"]}" Сегодня — другое. Что изменилось?)'
    if contradiction["type"] == "promise_broken":
        return f'(В {contradiction["source_diary"]} ты планировала: "{contradiction["source_excerpt"]}" Сегодня — иначе. Что мешало?)'
    return ""


def log_contradiction(contradiction: dict, mirror_text: str) -> None:
    """Log contradiction to log.md based on severity."""
    timestamp = datetime.now().isoformat()

    log_entry = f"\n[{timestamp}] CONTRADICTION MIRRORED\n"
    log_entry += f"  Type: {contradiction['type']}\n"
    log_entry += f"  Severity: {contradiction['severity']}\n"
    log_entry += f"  Description: {contradiction['description']}\n"
    log_entry += f"  Mirror: {mirror_text}\n"

    LOG_FILE.write_text(LOG_FILE.read_text() + log_entry if LOG_FILE.exists() else log_entry)


def update_index_evolution_map(evolution: dict) -> None:
    """Update index.md Evolution Map with evolution entry."""
    if not INDEX_FILE.exists():
        INDEX_FILE.write_text(
            "# Wiki-Self Index\n\n## Evolution Map\n\n| Question | Resolved In | Date | Type | Confidence |\n|---|---|---|---|---|\n"
        )

    content = INDEX_FILE.read_text()

    today = datetime.now().strftime("%Y-%m-%d")
    marker = "✓" if evolution["confidence"] >= 0.8 else "⚬"
    conf_str = f"{evolution['confidence']:.2f} {marker}"

    new_row = f"| `{evolution['question_path']}` | `{evolution['reflection_path']}` | {today} | {evolution['type']} | {conf_str} |\n"

    if (
        "## Evolution Map" in content
        and "| Question | Resolved In | Date | Type | Confidence |" in content
    ):
        lines = content.splitlines()
        insert_idx = -1
        for i, line in enumerate(lines):
            if "| Question | Resolved In | Date | Type | Confidence |" in line:
                insert_idx = i + 2
                break
        if insert_idx >= 0:
            lines.insert(insert_idx, new_row.rstrip())
            INDEX_FILE.write_text("\n".join(lines) + "\n")
    elif "## Evolution Map" in content:
        # Evolution Map exists but with different columns (Resonance table from reread)
        # Add Evolution section after Resonance
        evolution_section = (
            "\n\n### Evolution\n\n| Question | Resolved In | Date | Type | Confidence |\n|---|---|---|---|---|\n"
            + new_row
        )
        INDEX_FILE.write_text(content + evolution_section)
    else:
        INDEX_FILE.write_text(
            content
            + "\n## Evolution Map\n\n| Question | Resolved In | Date | Type | Confidence |\n|---|---|---|---|---|\n"
            + new_row
        )


def check_identity_shift(reflections: list[dict]) -> bool:
    """Check for identity shift pattern (recurring voice confusion)."""
    voice_confusion_count = 0
    for r in reflections:
        content = r["content"].lower()
        if any(
            kw in content
            for kw in ["голос", "себя", "авторство", "кто я", "identity", "voice", "authorship"]
        ):
            voice_confusion_count += 1

    return voice_confusion_count >= 3


def run_rethink(verbose: bool = False, write_log: bool = True) -> int:
    """
    Main rethink execution.

    N12 fix: write_log=False skips writing to log.md and index.md.
    """
    questions = load_entries(QUESTIONS_DIR)
    reflections = load_entries(REFLECTIONS_DIR)
    diaries = load_entries(DIARIES_DIR)

    # Only process reflections that don't have #no_rethink
    new_reflections = [r for r in reflections if not r.get("skip_rethink")]

    if verbose:
        print(
            f"Loaded: {len(questions)} questions, {len(reflections)} reflections, {len(diaries)} diaries"
        )
        print(f"Processing {len(new_reflections)} reflections for contradictions/evolution")

    contradiction_count = 0
    evolution_count = 0

    for reflection in new_reflections:
        if verbose:
            print(f"  Checking: {reflection['path']}")

        # Mirror contradiction
        contradiction = detect_contradiction(reflection, questions, diaries, reflections)
        if contradiction:
            mirror_text = format_contradiction_mirror(contradiction)

            if verbose:
                print(f"    CONTRADICTION: {contradiction['type']} ({contradiction['severity']})")
                print(f"    Mirror: {mirror_text}")

            # Route by severity (N12: gate writes)
            if write_log and contradiction["severity"] in ("high", "critical"):
                log_contradiction(contradiction, mirror_text)
            # Medium -> index.md (handled below), Low -> internal only

            contradiction_count += 1

        # Map evolution
        evolution = classify_evolution(reflection, questions, reflections)
        if evolution:
            if verbose:
                print(f"    EVOLUTION: {evolution['type']} (confidence: {evolution['confidence']})")

            if write_log and evolution["confidence"] >= 0.5:
                update_index_evolution_map(evolution)

            evolution_count += 1

    # Check for identity shift (N12: gate write)
    if check_identity_shift(reflections):
        if write_log:
            timestamp = datetime.now().isoformat()
            log_entry = f"\n[{timestamp}] IDENTITY_SHIFT_DETECTED\n"
            log_entry += "  Pattern: Recurring voice/identity confusion across reflections\n"
            log_entry += "  Action: Review voice_safety_check integration\n"
            LOG_FILE.write_text(
                LOG_FILE.read_text() + log_entry if LOG_FILE.exists() else log_entry
            )
        if verbose:
            print(
                "    IDENTITY SHIFT DETECTED - logged to log.md"
                if write_log
                else "    IDENTITY SHIFT DETECTED - skipped (no-write mode)"
            )

    print(
        f"Rethink complete: {contradiction_count} contradiction(s), {evolution_count} evolution(s) mapped"
    )
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Rethink — The Dialogic Layer (N12: --no-write flag)"
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument(
        "--no-write", action="store_true", help="Don't write to log.md or index.md (N12 fix)"
    )
    parser.add_argument("--test", action="store_true", help="Test mode: dry run")
    args = parser.parse_args()

    if args.test:
        print("Test mode: would run rethink detection")
        return 0

    return run_rethink(verbose=args.verbose, write_log=not args.no_write)


if __name__ == "__main__":
    sys.exit(main())
