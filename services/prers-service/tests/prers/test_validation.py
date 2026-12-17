"""Psychometric validation suite tests (Phase 6.12 — 6.12.1..6.12.6).

Every test runs the REAL pipeline (load_sessions → ReliabilityAnalyzer →
calibrate_from_sessions → DIF/ICC → gate) on an isolated tmp_path corpus.
No mocks: corpora are administered through the real TestSessionRunner with
constraint-satisfying/violating responses (same pattern as test_mcp.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from prers_service.config import PRERSConfig
from prers_service.items import get_item_bank
from prers_service.test_battery import TestSessionRunner, save_session


def _config(tmp_path: Path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _response_for(item: dict[str, Any], quality: float) -> Any:
    """Constraint-satisfying (quality>=0.5) or violating (0.0) response."""
    scoring_key = item["scoring_key"]
    rtype = item["expected_response_type"]
    satisfy = quality >= 0.5
    if rtype == "boolean":
        return True if satisfy else None
    if rtype == "categorical":
        if not satisfy:
            return None
        if "expected" in scoring_key:
            return scoring_key["expected"]
        options = scoring_key.get("valid_options") or []
        return options[0] if options else "yes"
    stems: dict[str, dict[str, float]] = {}
    for key, bound in scoring_key.items():
        if key.startswith("min_"):
            stems.setdefault(key[4:], {})["min"] = float(bound)
        elif key.startswith("max_"):
            stems.setdefault(key[4:], {})["max"] = float(bound)
        elif key.endswith("_range") and isinstance(bound, (list, tuple)):
            stem = "value" if key == "target_range" else key[: -len("_range")]
            entry = stems.setdefault(stem, {})
            entry["min"] = float(bound[0])
            entry["max"] = float(bound[1])
    metrics: dict[str, Any] = {}
    for stem, bounds in stems.items():
        lo, hi = bounds.get("min"), bounds.get("max")
        if satisfy:
            metrics[stem] = ((lo + hi) / 2.0) if (lo is not None and hi is not None) else (lo if lo is not None else hi)
        else:
            metrics[stem] = (lo - 1.0) if lo is not None else (hi + 1.0)
    return metrics


def _build_corpus(path: Path, qualities: dict[str, float]) -> None:
    """Administer the full bank for each agent at the given quality."""
    bank = get_item_bank()
    runner = TestSessionRunner()
    for agent, quality in qualities.items():
        def provider(item, _q=quality):  # noqa: B023
            return _response_for(item.to_dict(), _q)

        session, _result = runner.run(agent, provider)
        save_session(session, path)


# ---------------------------------------------------------------------------
# 6.12.1 / 6.12.2 — ValidationSuite.run_full_validation
# ---------------------------------------------------------------------------


def test_run_full_validation_returns_complete_report(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    _build_corpus(
        sessions_path,
        {"agent-1": 1.0, "agent-2": 0.6, "agent-3": 0.2},
    )

    suite = ValidationSuite(config=_config(tmp_path))
    report = suite.run_full_validation(sessions_path)

    assert report.n_sessions == 3
    assert report.n_responses == 3 * len(get_item_bank())
    assert report.n_agents == 3

    # Reliability section: real CTT metrics on the corpus.
    assert report.reliability is not None
    assert 0.0 <= report.reliability["cronbach_alpha"] <= 1.0
    assert report.reliability["mcdonald_omega"] >= 0.0
    assert report.reliability["sem"] >= 0.0

    # Calibration section: MML-EM ran on the same corpus.
    assert report.calibration is not None
    assert report.calibration["model"] in ("1PL", "2PL", "3PL")
    assert report.calibration["n_sessions"] == 3
    assert report.calibration["converged"] in (True, False)
    assert report.calibration["log_likelihood"] is not None

    # Norms section: population norms from the calibration.
    assert report.norms is not None
    assert "mean_theta" in report.norms
    assert "sd_theta" in report.norms

    # Per-dimension validation covers all 11 canonical dimensions.
    assert set(report.dimensions) == {f"PRER-{i}" for i in range(1, 12)}

    # Gate outcome is computed, not hardcoded.
    assert isinstance(report.violations, list)
    assert isinstance(report.passed, bool)


def test_run_full_validation_empty_corpus_raises(tmp_path):
    from prers_service.validation import ValidationSuite

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    suite = ValidationSuite(config=_config(tmp_path))
    with pytest.raises(ValueError, match="corpus"):
        suite.run_full_validation(empty)


# ---------------------------------------------------------------------------
# 6.12.4 — validation thresholds and the regression gate
# ---------------------------------------------------------------------------


def _administer(path: Path, satisfy_map: dict[str, Any]) -> None:
    """Administer the bank per agent; ``satisfy_map[agent](item_index)->bool``."""
    bank = get_item_bank()
    runner = TestSessionRunner()
    for agent, predicate in satisfy_map.items():
        def provider(item, _p=predicate):  # noqa: B023
            index = bank.index(item)
            if _p(index):
                return _response_for(item.to_dict(), 1.0)
            return _response_for(item.to_dict(), 0.0)

        session, _result = runner.run(agent, provider)
        save_session(session, path)


def _divergent_satisfy(n_agents: int = 3):
    """Agent ``i`` satisfies only items with ``index % n_agents == i`` —
    internally inconsistent responses drive Cronbach α toward its floor."""
    return {
        f"agent-{i}": (lambda idx, _i=i: idx % n_agents == _i)
        for i in range(n_agents)
    }


def _consistent_satisfy():
    """Graduated-severity corpus (verified α≈0.87, ω≈0.77 on the real bank):
    agent-0 perfect, later agents drop progressively more items. Between-agent
    variance stays structured, so the corpus is non-degenerate AND clears the
    α/ω gate floors — the positive control for the regression gate."""
    return {
        "agent-0": lambda i: True,
        "agent-1": lambda i: i % 11 != 0,
        "agent-2": lambda i: i % 11 != 0 and i % 7 != 0,
        "agent-3": lambda i: i % 11 != 0 and i % 7 != 0 and i % 5 != 0,
        "agent-4": lambda i: i % 5 != 0,
    }


def test_gate_flags_low_alpha_corpus(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _divergent_satisfy())

    suite = ValidationSuite(config=_config(tmp_path))
    report = suite.run_full_validation(sessions_path)

    assert report.passed is False
    assert any("cronbach_alpha" in v for v in report.violations), report.violations


def test_gate_thresholds_are_configurable(tmp_path):
    from prers_service.validation import ValidationSuite, ValidationThresholds

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())

    # An impossible alpha floor must flag even a consistent corpus.
    suite = ValidationSuite(
        config=_config(tmp_path),
        thresholds=ValidationThresholds(cronbach_alpha_min=1.5),
    )
    report = suite.run_full_validation(sessions_path)

    assert report.passed is False
    assert any("cronbach_alpha" in v for v in report.violations)


def test_gate_passes_on_consistent_corpus(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())

    suite = ValidationSuite(config=_config(tmp_path))
    report = suite.run_full_validation(sessions_path)

    assert report.violations == [], report.violations
    assert report.passed is True


# ---------------------------------------------------------------------------
# 6.12.2 — conditional DIF + ICC sections
# ---------------------------------------------------------------------------


def _build_dif_corpus(path: Path) -> None:
    """12 agents in two groups; item 0 satisfied by every g1 agent and
    violated by every g2 agent while total scores interleave (MH strata
    overlap) → significant uniform DIF on item 0 (verified: p≈1e-4,
    |D-DIF|≈27.7 logits on the committed bank)."""
    bank = get_item_bank()
    runner = TestSessionRunner()

    def administer(agent: str, violate: set[int], group: str) -> None:
        def provider(item):  # noqa: ANN001
            index = bank.index(item)
            quality = 0.0 if index in violate else 1.0
            return _response_for(item.to_dict(), quality)

        session, _result = runner.run(
            agent, provider, metadata={"group": group}
        )
        save_session(session, path)

    for i in range(6):
        administer(f"g1-{i}", set(range(2, 2 + i)), "g1")
        administer(f"g2-{i}", {0} | set(range(2, 2 + i)), "g2")


def test_dif_computed_when_group_labels_present(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    _build_dif_corpus(sessions_path)

    suite = ValidationSuite(config=_config(tmp_path), dif_group="group")
    report = suite.run_full_validation(sessions_path)

    assert report.dif is not None
    assert set(report.dif["groups"].values()) == {"g1", "g2"}
    assert report.dif["results"], "per-item DIF verdicts expected"
    assert report.dif["max_effect_size"] is not None
    # The corpus is designed with significant uniform DIF on item 0;
    # the gate must flag it (alongside the α violation).
    assert any("dif" in v.lower() for v in report.violations), report.violations


def test_dif_and_icc_absent_produce_warnings(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())

    # No dif_group requested, single session per agent → both unavailable,
    # reported as warnings (never fabricated, never gate violations).
    suite = ValidationSuite(config=_config(tmp_path))
    report = suite.run_full_validation(sessions_path)

    assert report.dif is None
    assert report.icc is None
    assert any("dif" in w.lower() for w in report.warnings), report.warnings
    assert any("icc" in w.lower() for w in report.warnings), report.warnings


def test_icc_computed_for_repeat_agents(tmp_path):
    from prers_service.validation import ValidationSuite

    sessions_path = tmp_path / "corpus.jsonl"
    runner = TestSessionRunner()
    bank = get_item_bank()

    def provider_satisfying(mod: int | None):  # noqa: ANN202
        def provider(item):  # noqa: ANN001, ANN202
            index = bank.index(item)
            quality = 1.0 if (mod is None or index % mod != 0) else 0.0
            return _response_for(item.to_dict(), quality)

        return provider

    # Two agents retest (t1/t2 with slightly different patterns), one solo.
    for agent, patterns in {
        "rep-1": [None, 11],
        "rep-2": [None, 7],
    }.items():
        for i, mod in enumerate(patterns):
            session, _ = runner.run(
                agent, provider_satisfying(mod), session_id=f"{agent}-t{i}"
            )
            save_session(session, sessions_path)
    solo, _ = runner.run("solo-1", provider_satisfying(None))
    save_session(solo, sessions_path)

    suite = ValidationSuite(config=_config(tmp_path))
    report = suite.run_full_validation(sessions_path)

    assert report.icc is not None
    assert 0.0 <= report.icc <= 1.0
    assert not any("icc" in w.lower() for w in report.warnings), report.warnings


# ---------------------------------------------------------------------------
# 6.12.3 — report generation (human-readable + machine-readable)
# ---------------------------------------------------------------------------


def test_generate_validation_report_writes_md_and_json(tmp_path):
    from prers_service.validation import (
        ValidationSuite,
        generate_validation_report,
    )

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())
    report = ValidationSuite(config=_config(tmp_path)).run_full_validation(
        sessions_path
    )

    out_base = tmp_path / "reports" / "validation"
    paths = generate_validation_report(report, out_base)

    md_path = Path(paths["markdown"])
    json_path = Path(paths["json"])
    assert md_path.exists() and json_path.exists()

    # Machine-readable JSON round-trips the report fields.
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["n_sessions"] == report.n_sessions
    assert data["passed"] == report.passed
    assert data["violations"] == report.violations
    assert set(data["dimensions"]) == {f"PRER-{i}" for i in range(1, 12)}

    # Human-readable markdown carries the verdict + dimension table.
    text = md_path.read_text(encoding="utf-8")
    assert ("PASSED" if report.passed else "FAILED") in text
    assert "PRER-1" in text
    assert "alpha" in text.lower()


# ---------------------------------------------------------------------------
# 6.12.5 — CI gate CLI
# ---------------------------------------------------------------------------


def test_cli_report_mode_exits_zero_even_on_gate_fail(tmp_path, capsys):
    from prers_service.validation import main

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _divergent_satisfy())

    rc = main(["--sessions", str(sessions_path)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False


def test_cli_fail_on_regression_exits_one(tmp_path):
    from prers_service.validation import main

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _divergent_satisfy())

    rc = main(["--sessions", str(sessions_path), "--fail-on-regression"])
    assert rc == 1


def test_cli_fail_on_regression_passes_consistent_corpus(tmp_path):
    from prers_service.validation import main

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())

    rc = main(["--sessions", str(sessions_path), "--fail-on-regression"])
    assert rc == 0


def test_cli_empty_corpus_exits_two(tmp_path):
    from prers_service.validation import main

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")

    rc = main(["--sessions", str(empty), "--fail-on-regression"])
    assert rc == 2


def test_cli_output_writes_report_files(tmp_path):
    from prers_service.validation import main

    sessions_path = tmp_path / "corpus.jsonl"
    _administer(sessions_path, _consistent_satisfy())
    out_base = tmp_path / "reports" / "gate"

    rc = main(
        [
            "--sessions", str(sessions_path),
            "--output", str(out_base),
            "--fail-on-regression",
        ]
    )
    assert rc == 0
    assert Path(f"{out_base}.json").exists()
    assert Path(f"{out_base}.md").exists()


# =============================================================================
# 6.13.8 — gate & corpus guard paths (Week 6.5 extension)
# =============================================================================


class TestValidationGuardPaths:
    @staticmethod
    def _report(**overrides):
        from prers_service.validation import ValidationReport

        payload = {
            "generated_at": "2026-12-17T00:00:00+00:00",
            "sessions_path": "corpus.jsonl",
            "n_sessions": 4,
            "n_responses": 136,
            "n_agents": 4,
        }
        payload.update(overrides)
        return ValidationReport(**payload)

    def test_gate_flags_missing_reliability(self):
        from prers_service.validation import check_gate

        violations = check_gate(self._report(reliability=None))
        assert "reliability: not computable from corpus" in violations

    def test_gate_flags_missing_sem_per_item(self):
        from prers_service.validation import check_gate

        report = self._report(
            reliability={
                "cronbach_alpha": 0.8,
                "mcdonald_omega": 0.8,
                "sem_per_item": None,
            }
        )
        violations = check_gate(report)
        assert any("sem_per_item" in v for v in violations)

    def test_header_only_corpus_raises_empty_corpus(self, tmp_path):
        from prers_service.validation import ValidationSuite

        path = tmp_path / "sessions.jsonl"
        path.write_text(
            json.dumps({"_version": 1, "created": "2026-12-17T00:00:00+00:00"}),
            encoding="utf-8",
        )
        suite = ValidationSuite(config=_config(tmp_path))
        with pytest.raises(ValueError, match="empty corpus"):
            suite.run_full_validation(path)

    def test_single_label_dif_group_disables_dif_with_warning(self, tmp_path):
        from prers_service.validation import ValidationSuite

        # All agents carry the SAME dif label → fewer than two distinct
        # labels → DIF disabled with an explicit warning (never fabricated).
        path = tmp_path / "sessions.jsonl"
        runner = TestSessionRunner()
        for agent in ("a1", "a2", "a3"):
            def provider(item):
                return _response_for(item.to_dict(), 1.0)

            session, _result = runner.run(agent, provider, metadata={"cohort": "same"})
            save_session(session, path)
        suite = ValidationSuite(config=_config(tmp_path), dif_group="cohort")
        report = suite.run_full_validation(path)
        assert report.dif is None
        assert any("two distinct" in w for w in report.warnings)

    def test_markdown_report_covers_dif_violations_and_empty_warnings(self, tmp_path):
        from prers_service.validation import generate_validation_report

        report = self._report(
            reliability={
                "cronbach_alpha": 0.4,
                "mcdonald_omega": 0.4,
                "sem_per_item": 0.2,
            },
            dif={"max_effect_size": 0.52, "results": [{"item_id": "x"}]},
            violations=["cronbach_alpha 0.4 < 0.7"],
            warnings=[],
        )
        out = generate_validation_report(report, tmp_path / "report")
        md = Path(out["markdown"]).read_text(encoding="utf-8")
        assert "max effect size" in md               # dif section populated
        assert "- cronbach_alpha 0.4 < 0.7" in md   # violations listed
        assert "- none" in md                       # warnings section empty
