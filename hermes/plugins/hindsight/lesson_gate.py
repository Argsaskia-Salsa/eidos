"""Lesson quality gate for Hindsight memory writes.

Prevents noise injection / model collapse (BotHub: "If criteria are garbage —
system optimizes garbage with delightful efficiency").

Validation criteria (5 checks):

1. Grounded citations — claims backed by verifiable sources
2. Falsifiability — lesson makes testable predictions
3. Non-triviality — not obvious/tautological
4. Consistency — aligns with the evolution vector (when a provider is supplied)
5. Actionability — implies a concrete next step or decision rule

Ported from coupling-architecture ``skill_validate_lesson.py`` (audit #13,
MIGRATE P2). Adaptations vs. the legacy module:

- ``SOULManager`` does not exist in eidos; the consistency check takes an
  optional ``evolution_provider`` callable (``dict[str, float]`` dimension →
  delta). Without a provider the consistency check passes trivially.
- Relative citations resolve against an injectable ``base_dir`` (default: the
  process cwd) instead of a hard-coded project root.
- The rejected-lessons audit log path is injectable; resolution order is
  explicit path > ``$HINDSIGHT_REJECTED_LESSONS_LOG`` > the legacy location
  ``~/.hermes/logs/rejected_lessons.jsonl``.
- The gate is standalone and synchronous: no Hermes runtime imports, no
  Hindsight client. Wire it in front of lesson-style retains (see
  ``tools.py``: the ``hindsight_validate_lesson`` tool and the opt-in
  ``validate`` flag on ``hindsight_retain``).
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_REJECTED_LOG = Path.home() / ".hermes" / "logs" / "rejected_lessons.jsonl"
REJECTED_LOG_ENV = "HINDSIGHT_REJECTED_LESSONS_LOG"

# Trivial patterns (tautologies, obvious statements)
_TRIVIAL_PATTERNS = [
    r"^(always|never|everything|nothing|all|none)\b",
    r"\b(is|are|was|were)\s+(good|bad|true|false|right|wrong)\s*$",
    r"^(code|tests|system|architecture)\s+(works|passes|fails)\s*$",
    r"\bshould\s+(always|never)\b",
]

_FALSIFIABLE_INDICATORS = [
    r"\b(if|when)\b.*\b(then|will|should|expect)\b",
    r"\b(expect|predict|hypothesis|test|verify|measure)\b",
    r"\b(increase|decrease|improve|degrade|regress|target|reach)\b.*\d+(\.\d+)?[%+]?",
    r"\bthreshold\b.*\d+(\.\d+)?",
    r"\bbefore.*after\b",
    r"\bcompare.*baseline\b",
    r"\bA/B\s+test\b",
    r"\b(should|must|need to)\b.*\b(implement|add|change|update|modify|target|reach)\b",
]

_UNFALSIFIABLE_INDICATORS = [
    r"\b(feel|believe|think|seems|appears)\b",
    r"\b(subjective|qualitative|intuitive)\b",
    r"\b(always|never|universally|fundamentally)\b",
    r"\bessence|nature|true self|soul\b",
]

_TECHNICAL_INDICATORS = [
    r"\d+(\.\d+)?",  # Numbers
    r"\b(function|method|class|module|API|endpoint)\b",
    r"\b(PRER|PRERS|coupling|valence|drift|formation)\b",
    r"\b(pytest|test|benchmark|metric)\b",
    r"\b(refactor|optimize|fix|implement)\b",
]

_ACTION_INDICATORS = [
    r"\b(next|then|after|following)\b.*\b(step|action|do|implement|add|remove|fix|refactor)\b",
    r"\b(should|must|need to|have to)\b.*\b(implement|add|change|update|modify|"
    r"test|target|reach)\b",
    r"\b(propose|recommend|suggest)\b.*\b(change|improvement|refactor|pattern)\b",
    r"\b(rule|policy|guard|check|validate|assert)\b",
    r"\b(decision|choose|select|prioritize)\b",
]

_NON_ACTIONABLE = [
    r"^(note|observation|thought|feeling|impression):",
    r"\b(interesting|curious|surprising|unexpected)\b\s*[.!]",
]

_CHECK_WEIGHTS = {
    "citations": 0.25,
    "falsifiability": 0.20,
    "non_triviality": 0.20,
    "consistency": 0.15,
    "actionability": 0.20,
}


@dataclass
class ValidationResult:
    """Result of lesson validation."""

    passed: bool
    score: float  # 0.0-1.0
    checks: dict[str, bool]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)


@dataclass
class Lesson:
    """Structured lesson for validation."""

    content: str
    context: str  # e.g., "task_failure", "architectural_decision", "pattern_discovery"
    tags: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)  # File paths, URLs, line refs
    source_session: str | None = None


class LessonValidator:
    """Validates lessons before Hindsight persistence.

    Chernavsky principle: "Code determines reproducibility" — the validation
    code determines what knowledge reproduces.
    """

    def __init__(
        self,
        *,
        evolution_provider: Callable[[], dict[str, float]] | None = None,
        rejected_log_path: Path | None = None,
        base_dir: Path | None = None,
        min_score: float = 0.6,
        min_citations: int = 1,
        max_trivial_score: float = 0.3,
    ) -> None:
        self._evolution_provider = evolution_provider
        # Resolution order: explicit path > $HINDSIGHT_REJECTED_LESSONS_LOG > legacy default.
        self.rejected_log = Path(
            rejected_log_path
            or os.environ.get(REJECTED_LOG_ENV)
            or DEFAULT_REJECTED_LOG
        )
        self._base_dir = Path(base_dir) if base_dir else Path.cwd()

        # Thresholds
        self.min_score = min_score
        self.min_citations = min_citations
        self.max_trivial_score = max_trivial_score

        # Trivial patterns (tautologies, obvious statements)
        self.trivial_patterns = list(_TRIVIAL_PATTERNS)

    # =====================================================================
    # CHECK 1: GROUNDED CITATIONS
    # =====================================================================

    def check_citations(self, lesson: Lesson) -> tuple[bool, float, list[str]]:
        """Verify claims have verifiable citations."""
        issues: list[str] = []

        if not lesson.citations:
            return False, 0.0, ["No citations provided"]

        valid_citations = 0.0
        for cite in lesson.citations:
            if cite.startswith(("http://", "https://")):
                # External URL - can't verify locally, count as weak
                valid_citations += 0.5
            elif cite.startswith("file://") or Path(cite).exists():
                valid_citations += 1.0
            elif cite.startswith(("src/", "tests/", "wiki/", "docs/")):
                # Relative to the configured project base dir. A ``:line`` suffix
                # is stripped before the existence check (the legacy module
                # resolved "src/foo.py:45" as a literal path and always scored
                # it 0.25; this port matches the legacy docstring's own usage
                # example and the PLAN_/CHANGES_ branch semantics below).
                rel = cite.split(":")[0]
                full = self._base_dir / rel
                if full.exists():
                    # A file:line reference is one notch weaker than a plain path.
                    valid_citations += 0.75 if ":" in cite else 1.0
                else:
                    issues.append(f"Citation not found: {cite}")
                    valid_citations += 0.25
            # Might be a reference like "PLAN_PRERS_EVOLUTION.md:45"
            elif ":" in cite and any(
                cite.startswith(p)
                for p in ["wiki/", "src/", "tests/", "docs/", "PLAN_", "CHANGES_"]
            ):
                full = self._base_dir / cite.split(":")[0]
                if full.exists():
                    valid_citations += 0.75
                else:
                    issues.append(f"Citation not found: {cite}")
            else:
                issues.append(f"Unrecognized citation format: {cite}")
                valid_citations += 0.1

        score = min(1.0, valid_citations / max(1, len(lesson.citations)))
        passed = score >= 0.5 and len(lesson.citations) >= self.min_citations

        return passed, score, issues

    # =====================================================================
    # CHECK 2: FALSIFIABILITY
    # =====================================================================

    def check_falsifiability(self, lesson: Lesson) -> tuple[bool, float, list[str]]:
        """Check if lesson makes testable predictions."""
        issues: list[str] = []
        content = lesson.content.lower()

        falsifiable_count = sum(1 for p in _FALSIFIABLE_INDICATORS if re.search(p, content))
        unfalsifiable_count = sum(
            1 for p in _UNFALSIFIABLE_INDICATORS if re.search(p, content)
        )

        # Score based on ratio
        total = falsifiable_count + unfalsifiable_count + 1
        score = falsifiable_count / total

        passed = falsifiable_count > unfalsifiable_count and falsifiable_count > 0

        if not passed:
            issues.append("Lesson lacks testable predictions")
        if unfalsifiable_count > falsifiable_count:
            issues.append("Contains unfalsifiable language")

        return passed, score, issues

    # =====================================================================
    # CHECK 3: NON-TRIVIALITY
    # =====================================================================

    def check_triviality(self, lesson: Lesson) -> tuple[bool, float, list[str]]:
        """Check if lesson is non-obvious."""
        issues: list[str] = []
        content = lesson.content.strip().lower()

        # Check against trivial patterns
        trivial_matches = 0
        for pattern in self.trivial_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                trivial_matches += 1
                issues.append(f"Trivial pattern matched: {pattern}")

        # Check length (too short = likely trivial)
        if len(content) < 50:
            trivial_matches += 1
            issues.append("Content too short (< 50 chars)")

        technical_count = sum(1 for p in _TECHNICAL_INDICATORS if re.search(p, content))

        # Score: inverse of triviality
        score = 1.0 - min(1.0, trivial_matches * 0.3) + min(0.3, technical_count * 0.1)
        score = max(0.0, min(1.0, score))

        passed = score > self.max_trivial_score and technical_count > 0

        if not passed:
            issues.append("Lesson appears trivial or lacks technical specificity")

        return passed, score, issues

    # =====================================================================
    # CHECK 4: CONSISTENCY
    # =====================================================================

    def check_consistency(self, lesson: Lesson) -> tuple[bool, float, list[str]]:
        """Check alignment with the evolution vector (when a provider is set).

        A lesson that contradicts a significant evolution trend is suspect.
        Without an evolution provider this check passes trivially — eidos has
        no SOULManager, so callers may inject a provider callback.
        """
        issues: list[str] = []
        contradictions = 0

        if self._evolution_provider is not None:
            evolution = self._evolution_provider() or {}
            content_lower = lesson.content.lower()
            for dim, delta in evolution.items():
                if abs(delta) > 0.1:  # Significant trend
                    if "increase" in content_lower and delta < -0.1:
                        contradictions += 1
                        issues.append(
                            f"Contradicts evolution: {dim} trending down but lesson says increase"
                        )
                    elif "decrease" in content_lower and delta > 0.1:
                        contradictions += 1
                        issues.append(
                            f"Contradicts evolution: {dim} trending up but lesson says decrease"
                        )

        score = 1.0 - min(1.0, contradictions * 0.3)
        passed = contradictions == 0

        if not passed:
            issues.append(f"Contradicts evolution vector in {contradictions} dimensions")

        return passed, score, issues

    # =====================================================================
    # CHECK 5: ACTIONABILITY
    # =====================================================================

    def check_actionability(self, lesson: Lesson) -> tuple[bool, float, list[str]]:
        """Check if lesson implies concrete action."""
        issues: list[str] = []
        content = lesson.content.lower()

        action_count = sum(1 for p in _ACTION_INDICATORS if re.search(p, content))
        non_action_count = sum(1 for p in _NON_ACTIONABLE if re.search(p, content))

        score = min(1.0, action_count * 0.3 - non_action_count * 0.2 + 0.3)
        score = max(0.0, min(1.0, score))

        passed = action_count > 0 and action_count >= non_action_count

        if not passed:
            issues.append("Lesson lacks actionable next step")

        return passed, score, issues

    # =====================================================================
    # MAIN VALIDATION
    # =====================================================================

    def validate(self, lesson: Lesson) -> ValidationResult:
        """Run all 5 validation checks."""
        all_warnings: list[str] = []
        all_errors: list[str] = []
        checks: dict[str, bool] = {}
        scores: dict[str, float] = {}

        for name, checker in (
            ("citations", self.check_citations),
            ("falsifiability", self.check_falsifiability),
            ("non_triviality", self.check_triviality),
            ("consistency", self.check_consistency),
            ("actionability", self.check_actionability),
        ):
            passed, score, issues = checker(lesson)
            checks[name] = passed
            scores[name] = score
            if not passed:
                all_errors.extend(issues)
            else:
                all_warnings.extend(issues)

        # Overall score (weighted average)
        overall_score = sum(scores[k] * _CHECK_WEIGHTS[k] for k in _CHECK_WEIGHTS)
        overall_passed = overall_score >= self.min_score and all(checks.values())

        result = ValidationResult(
            passed=overall_passed,
            score=overall_score,
            checks=checks,
            warnings=all_warnings,
            errors=all_errors,
            details={"scores": scores, "weights": dict(_CHECK_WEIGHTS)},
        )

        # Log if rejected
        if not overall_passed:
            self._log_rejected(lesson, result)

        return result

    def _log_rejected(self, lesson: Lesson, result: ValidationResult) -> None:
        """Log rejected lesson for audit trail."""
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "lesson": {
                "content": lesson.content,
                "context": lesson.context,
                "tags": lesson.tags,
                "citations": lesson.citations,
            },
            "validation": {
                "passed": result.passed,
                "score": result.score,
                "checks": result.checks,
                "warnings": result.warnings,
                "errors": result.errors,
            },
        }

        try:
            self.rejected_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.rejected_log, "a") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError as exc:
            # Audit logging must never break the gate verdict itself.
            logger.warning("Failed to append rejected-lesson audit log: %s", exc)


def validate_lesson(
    content: str,
    context: str = "general",
    tags: list[str] | None = None,
    citations: list[str] | None = None,
    *,
    evolution_provider: Callable[[], dict[str, float]] | None = None,
    rejected_log_path: Path | None = None,
    base_dir: Path | None = None,
    source_session: str | None = None,
) -> ValidationResult:
    """Convenience function to validate a lesson.

    Usage:
        result = validate_lesson(
            content="PRER-5 boost should target tactical_A_W via dream cycle modulation",
            context="architectural_decision",
            tags=["PRER-5", "dream_cycle"],
            citations=["src/coupling_architecture/dream_cycle.py:450"],
        )
        if result.passed:
            hindsight_retain(content, context, tags)
        else:
            # rejection is already logged to the audit trail
            report(result)
    """
    lesson = Lesson(
        content=content,
        context=context,
        tags=tags or [],
        citations=citations or [],
        source_session=source_session,
    )
    validator = LessonValidator(
        evolution_provider=evolution_provider,
        rejected_log_path=rejected_log_path,
        base_dir=base_dir,
    )
    return validator.validate(lesson)


def validation_summary(result: ValidationResult) -> str:
    """Render a human-readable verdict for tool output."""
    verdict = "PASS" if result.passed else "FAIL"
    lines = [f"Lesson validation: {verdict} (score {result.score:.2f})"]
    for name, ok in result.checks.items():
        lines.append(f"  [{'x' if ok else ' '}] {name}")
    if result.errors:
        lines.append("Errors:")
        lines.extend(f"  - {e}" for e in result.errors)
    if result.warnings:
        lines.append("Warnings:")
        lines.extend(f"  - {w}" for w in result.warnings)
    return "\n".join(lines)


def format_validation_result(result: ValidationResult) -> dict[str, Any]:
    """Serialize a validation result for JSON tool responses."""
    return {
        "passed": result.passed,
        "score": result.score,
        "checks": result.checks,
        "scores": result.details.get("scores", {}),
        "warnings": result.warnings,
        "errors": result.errors,
    }
