"""Lesson quality gate for Hindsight memory writes.

Ported from coupling-architecture skill_validate_lesson.py (audit #13, MIGRATE P2).
The gate is standalone/sync: no Hermes runtime imports, no client required.
"""

import json

import pytest

from lesson_gate import (
    Lesson,
    LessonValidator,
    ValidationResult,
    validate_lesson,
    validation_summary,
)

GOOD_CONTENT = (
    "If the retain batch size increases above 32 items then p95 latency will "
    "degrade by more than 15%; measure the threshold at 32 and compare against "
    "the baseline run before changing the writer; we should implement a batch "
    "cap in retain.py and add a pytest metric assertion."
)


@pytest.fixture
def rejected_log(tmp_path):
    return tmp_path / "rejected_lessons.jsonl"


@pytest.fixture
def validator(rejected_log):
    return LessonValidator(rejected_log_path=rejected_log)


def _read_rejected(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


class TestDataclasses:
    def test_lesson_defaults(self):
        lesson = Lesson(content="x", context="general")
        assert lesson.tags == []
        assert lesson.citations == []
        assert lesson.source_session is None

    def test_validation_result_shape(self):
        result = ValidationResult(passed=True, score=0.9, checks={"citations": True})
        assert result.warnings == []
        assert result.errors == []
        assert result.details == {}


class TestCitations:
    def test_no_citations_fails(self, validator):
        passed, score, issues = validator.check_citations(
            Lesson(content=GOOD_CONTENT, context="general")
        )
        assert passed is False
        assert score == 0.0
        assert "No citations provided" in issues

    def test_existing_file_citation_counts_full(self, validator, tmp_path):
        f = tmp_path / "note.md"
        f.write_text("evidence")
        passed, score, issues = validator.check_citations(
            Lesson(content=GOOD_CONTENT, context="general", citations=[str(f)])
        )
        assert passed is True
        assert score == 1.0
        assert issues == []

    def test_url_citation_counts_half(self, validator):
        passed, score, _ = validator.check_citations(
            Lesson(
                content=GOOD_CONTENT,
                context="general",
                citations=["https://example.com/report"],
            )
        )
        # A URL is unverifiable locally: counts 0.5, exactly at the pass threshold.
        assert passed is True
        assert score == 0.5

    def test_relative_citation_resolved_against_base_dir(self, validator, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "plan.md").write_text("plan")
        validator._base_dir = tmp_path
        passed, score, issues = validator.check_citations(
            Lesson(
                content=GOOD_CONTENT,
                context="general",
                citations=["docs/plan.md"],
            )
        )
        assert passed is True
        assert score == 1.0
        assert issues == []

    def test_missing_relative_citation_records_issue(self, validator, tmp_path):
        validator._base_dir = tmp_path
        passed, score, issues = validator.check_citations(
            Lesson(
                content=GOOD_CONTENT,
                context="general",
                citations=["docs/missing.md"],
            )
        )
        assert passed is False
        assert any("Citation not found" in i for i in issues)

    def test_line_reference_citation(self, validator, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "writer.py").write_text("code")
        validator._base_dir = tmp_path
        passed, score, _ = validator.check_citations(
            Lesson(
                content=GOOD_CONTENT,
                context="general",
                citations=["src/writer.py:450"],
            )
        )
        assert passed is True
        assert score == pytest.approx(0.75)


class TestFalsifiability:
    def test_testable_prediction_passes(self, validator):
        passed, score, _ = validator.check_falsifiability(
            Lesson(content=GOOD_CONTENT, context="general")
        )
        assert passed is True
        assert score > 0

    def test_subjective_content_fails(self, validator):
        passed, _, issues = validator.check_falsifiability(
            Lesson(
                content="I feel the architecture seems intuitive and beautiful.",
                context="general",
            )
        )
        assert passed is False
        assert "Lesson lacks testable predictions" in issues


class TestTriviality:
    def test_short_content_fails(self, validator):
        passed, _, issues = validator.check_triviality(
            Lesson(content="tests pass", context="general")
        )
        assert passed is False
        assert any("too short" in i.lower() for i in issues)

    def test_tautology_patterns_fail(self, validator):
        passed, _, issues = validator.check_triviality(
            Lesson(
                content="Always never everything nothing all none is good.",
                context="general",
            )
        )
        assert passed is False
        assert issues  # trivial patterns recorded

    def test_technical_content_passes(self, validator):
        passed, score, _ = validator.check_triviality(
            Lesson(content=GOOD_CONTENT, context="general")
        )
        assert passed is True
        assert score > 0.3


class TestConsistency:
    def test_no_provider_passes(self, validator):
        passed, score, _ = validator.check_consistency(
            Lesson(content=GOOD_CONTENT, context="general")
        )
        assert passed is True
        assert score == 1.0

    def test_contradicting_evolution_trend_fails(self, rejected_log):
        validator = LessonValidator(
            rejected_log_path=rejected_log,
            evolution_provider=lambda: {"curiosity": -0.5},
        )
        passed, _, issues = validator.check_consistency(
            Lesson(
                content="We should increase curiosity driven exploration throughput.",
                context="general",
            )
        )
        assert passed is False
        assert any("Contradicts evolution" in i for i in issues)

    def test_aligned_evolution_trend_passes(self, rejected_log):
        validator = LessonValidator(
            rejected_log_path=rejected_log,
            evolution_provider=lambda: {"curiosity": -0.5},
        )
        passed, _, _ = validator.check_consistency(
            Lesson(
                content="We should decrease curiosity driven exploration frequency.",
                context="general",
            )
        )
        assert passed is True


class TestActionability:
    def test_actionable_content_passes(self, validator):
        passed, score, _ = validator.check_actionability(
            Lesson(content=GOOD_CONTENT, context="general")
        )
        assert passed is True
        assert score > 0

    def test_observation_only_fails(self, validator):
        passed, _, issues = validator.check_actionability(
            Lesson(
                content="note: interesting. curious. surprising!",
                context="general",
            )
        )
        assert passed is False
        assert "Lesson lacks actionable next step" in issues


class TestValidateOverall:
    def _good_lesson(self, tmp_path, rejected_log):
        f = tmp_path / "evidence.md"
        f.write_text("evidence")
        return Lesson(
            content=GOOD_CONTENT,
            context="pattern_discovery",
            tags=["retain", "batch"],
            citations=[str(f)],
        )

    def test_full_pass(self, validator, tmp_path, rejected_log):
        result = validator.validate(self._good_lesson(tmp_path, rejected_log))
        assert result.passed is True
        assert result.score >= 0.6
        assert all(result.checks.values())
        assert not rejected_log.exists()  # no rejection logged on pass

    def test_fail_logs_rejection_jsonl(self, validator, rejected_log):
        result = validator.validate(
            Lesson(content="always is good", context="general")
        )
        assert result.passed is False
        entries = _read_rejected(rejected_log)
        assert len(entries) == 1
        entry = entries[0]
        assert entry["lesson"]["content"] == "always is good"
        assert entry["validation"]["passed"] is False
        assert "timestamp" in entry

    def test_custom_thresholds(self, rejected_log):
        validator = LessonValidator(
            rejected_log_path=rejected_log, min_score=0.95
        )
        f_result = validator.validate(
            Lesson(
                content=GOOD_CONTENT,
                context="general",
                citations=["https://example.com/x"],
            )
        )
        # weak citations (0.5) drag the weighted score below a strict threshold
        assert f_result.passed is False

    def test_validate_lesson_convenience(self, tmp_path, rejected_log):
        f = tmp_path / "evidence.md"
        f.write_text("evidence")
        result = validate_lesson(
            content=GOOD_CONTENT,
            context="architectural_decision",
            tags=["PRER-5"],
            citations=[str(f)],
            rejected_log_path=rejected_log,
        )
        assert isinstance(result, ValidationResult)
        assert result.passed is True

    def test_validation_summary_is_human_readable(self, validator, tmp_path):
        f = tmp_path / "evidence.md"
        f.write_text("evidence")
        result = validator.validate(
            Lesson(content=GOOD_CONTENT, context="general", citations=[str(f)])
        )
        text = validation_summary(result)
        assert "PASS" in text
        assert "citations" in text
