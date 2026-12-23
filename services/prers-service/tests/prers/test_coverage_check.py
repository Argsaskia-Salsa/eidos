"""OP-04 regression-guard tests: coverage script, CI Standard 7, dashboard card.

Covers three deliverables of commit d124129 (OP-04: Coverage Dashboard &
Regression Guard):

1. ``scripts/prers_coverage_check.py`` — stem extraction, item-bank and
   system-state loading, coverage math, and the 60% CI gate exit codes.
2. ``scripts/validate_psychometrics.py`` — the ``coverage`` standard
   (Standard 7): runs without sessions, propagates the gate exit code,
   writes the JSON artifact.
3. ``prers_service.dashboard.DashboardService._compute_coverage`` — the
   dashboard coverage card: payload presence, agreement with the reference
   script on live data, and the graceful error branch.

Every gate direction is exercised with mock data (pass AND fail), so the
tests cannot pass vacuously: a coverage script that always exited 0, or
always reported 100%, would fail at least one test here.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService

SERVICE_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SERVICE_ROOT / "scripts"
REAL_ITEMS = SERVICE_ROOT / "config" / "items.jsonl"
LIVE_STATE = Path("/home/erika/.local/share/eidos/prers_system_state.json")


def _load_script(name: str):
    """Import a module from scripts/ (not a package) by file path."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cov = _load_script("prers_coverage_check")
validate = _load_script("validate_psychometrics")


# =============================================================================
# Mock-data helpers
# =============================================================================


def _write_items(path: Path, entries: list[dict[str, Any]]) -> Path:
    """Write an items.jsonl with the version header the loader skips."""
    header = {"_version": 1, "created": "2026-12-17T09:51:50+00:00", "n_items": len(entries)}
    lines = [json.dumps(header)] + [json.dumps(e) for e in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_state(path: Path, metrics: dict[str, Any]) -> Path:
    path.write_text(
        json.dumps({"built_at": "2026-12-22T00:00:00+00:00", "source": "test", "metrics": metrics}),
        encoding="utf-8",
    )
    return path


def _item(item_id: str, **scoring_key: Any) -> dict[str, Any]:
    return {"id": item_id, "dimension": "PRER-1", "scoring_key": scoring_key}


def _run_script(items: Path | None, state: Path | None) -> subprocess.CompletedProcess[str]:
    """Run the coverage script as a subprocess with mock-data path overrides."""
    env = dict(os.environ)
    if items is not None:
        env["PRERS_ITEMS_PATH"] = str(items)
    if state is not None:
        env["PRERS_SYSTEM_STATE_PATH"] = str(state)
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "prers_coverage_check.py")],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


# =============================================================================
# 1a. Stem extraction — same rules as StateResponseAdapter._stem
# =============================================================================


class TestStemExtraction:
    def test_min_max_prefixes_become_stems(self):
        stems = cov.extract_stems_from_scoring_key({"min_objects": 5, "max_stability": 0.9})
        assert stems == {"objects", "stability"}

    def test_range_suffix_becomes_stem(self):
        stems = cov.extract_stems_from_scoring_key({"coherence_range": [0.0, 1.0]})
        assert stems == {"coherence"}

    def test_target_range_maps_to_value_stem(self):
        stems = cov.extract_stems_from_scoring_key({"target_range": [0.5, 1.0]})
        assert stems == {"value"}

    def test_non_constraint_keys_are_skipped(self):
        stems = cov.extract_stems_from_scoring_key(
            {"expected": 3, "valid_options": ["a", "b"], "note": "x"}
        )
        assert stems == set()

    def test_empty_scoring_key_yields_no_stems(self):
        assert cov.extract_stems_from_scoring_key({}) == set()

    def test_mixed_scoring_key(self):
        stems = cov.extract_stems_from_scoring_key(
            {"min_precision": 0.8, "target_range": [0, 1], "expected": "ok"}
        )
        assert stems == {"precision", "value"}


# =============================================================================
# 1b. Item-bank loading
# =============================================================================


class TestLoadItemBank:
    def test_parses_header_and_items(self, tmp_path):
        path = _write_items(
            tmp_path / "items.jsonl",
            [
                _item("A", min_foo=1),
                _item("B", bar_range=[0, 1], min_baz=2),
                {"id": "C", "dimension": "PRER-2"},  # no scoring_key -> excluded
            ],
        )
        result = cov.load_item_bank_stems(path)
        assert result == {"A": {"foo"}, "B": {"bar", "baz"}}

    def test_empty_file_raises(self, tmp_path):
        path = tmp_path / "empty.jsonl"
        path.write_text("", encoding="utf-8")
        with pytest.raises(ValueError, match="empty"):
            cov.load_item_bank_stems(path)

    def test_header_only_yields_empty_mapping(self, tmp_path):
        path = tmp_path / "header.jsonl"
        path.write_text('{"_version": 1, "n_items": 0}\n', encoding="utf-8")
        assert cov.load_item_bank_stems(path) == {}

    def test_blank_lines_ignored(self, tmp_path):
        path = tmp_path / "items.jsonl"
        path.write_text(
            '{"_version": 1}\n\n' + json.dumps(_item("A", min_x=1)) + "\n\n",
            encoding="utf-8",
        )
        assert cov.load_item_bank_stems(path) == {"A": {"x"}}


# =============================================================================
# 1c. Available-stem loading
# =============================================================================


class TestLoadAvailableStems:
    def test_returns_metric_keys(self, tmp_path):
        path = _write_state(tmp_path / "state.json", {"foo": 1.0, "bar": 2.0})
        assert cov.load_available_stems(path) == {"foo", "bar"}

    def test_missing_metrics_key_yields_empty_set(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(json.dumps({"built_at": "x"}), encoding="utf-8")
        assert cov.load_available_stems(path) == set()


# =============================================================================
# 1d. Coverage math — hand-computed values and the 60% gate boundary
# =============================================================================


class TestComputeCoverage:
    def test_hand_computed_mixed_coverage(self):
        item_stems = {"A": {"x", "y"}, "B": {"z"}}
        result = cov.compute_coverage(item_stems, {"x", "z"})
        assert result["total_items"] == 2
        assert result["items_with_stems"] == 2
        assert result["item_coverage_pct"] == 100.0
        assert result["total_required_stems"] == 3
        assert result["stems_covered"] == 2
        assert result["stem_coverage_pct"] == 66.67
        assert result["uncovered_stems"] == ["y"]
        assert result["passed"] is True

    def test_item_with_no_covered_stem_counted_uncovered(self):
        item_stems = {"A": {"x"}, "B": {"missing"}}
        result = cov.compute_coverage(item_stems, {"x"})
        assert result["items_with_stems"] == 1
        assert result["item_coverage_pct"] == 50.0
        assert result["uncovered_stems"] == ["missing"]

    def test_exactly_sixty_percent_passes_gate(self):
        # Boundary: 6/10 stems = 60.0% -> passed (gate is >= 60).
        item_stems = {f"i{k}": {f"s{k}"} for k in range(10)}
        result = cov.compute_coverage(item_stems, {f"s{k}" for k in range(6)})
        assert result["stem_coverage_pct"] == 60.0
        assert result["passed"] is True

    def test_below_sixty_percent_fails_gate(self):
        item_stems = {f"i{k}": {f"s{k}"} for k in range(10)}
        result = cov.compute_coverage(item_stems, {f"s{k}" for k in range(5)})
        assert result["stem_coverage_pct"] == 50.0
        assert result["passed"] is False

    def test_full_coverage(self):
        item_stems = {"A": {"x", "y"}}
        result = cov.compute_coverage(item_stems, {"x", "y", "extra_unrelated"})
        assert result["stem_coverage_pct"] == 100.0
        assert result["uncovered_stems"] == []
        assert result["passed"] is True

    def test_empty_item_bank_fails_closed(self):
        result = cov.compute_coverage({}, {"x"})
        assert result["total_items"] == 0
        assert result["stem_coverage_pct"] == 0.0
        assert result["passed"] is False

    def test_uncovered_stems_sorted(self):
        item_stems = {"A": {"zeta", "alpha", "mid"}}
        result = cov.compute_coverage(item_stems, set())
        assert result["uncovered_stems"] == ["alpha", "mid", "zeta"]


# =============================================================================
# 1e. Script exit codes (subprocess, mock data via env overrides)
# =============================================================================


class TestScriptExitCodes:
    def test_high_coverage_exits_zero(self, tmp_path):
        items = _write_items(
            tmp_path / "items.jsonl",
            [_item("A", min_foo=1, max_foo=2), _item("B", min_bar=1)],
        )
        state = _write_state(tmp_path / "state.json", {"foo": 1.5, "bar": 2.0})
        proc = _run_script(items, state)
        assert proc.returncode == 0
        assert "PASS" in proc.stdout
        assert "100.00%" in proc.stdout

    def test_low_coverage_exits_one(self, tmp_path):
        items = _write_items(
            tmp_path / "items.jsonl",
            [_item("A", min_foo=1), _item("B", min_bar=1)],
        )
        state = _write_state(tmp_path / "state.json", {"foo": 1.5})
        proc = _run_script(items, state)
        assert proc.returncode == 1
        assert "FAIL" in proc.stdout
        assert "50.00%" in proc.stdout
        assert "bar" in proc.stdout  # uncovered stem listed

    def test_missing_item_bank_exits_one(self, tmp_path):
        state = _write_state(tmp_path / "state.json", {"foo": 1.0})
        proc = _run_script(tmp_path / "nonexistent.jsonl", state)
        assert proc.returncode == 1
        assert "not found" in proc.stderr

    def test_missing_system_state_exits_one(self, tmp_path):
        items = _write_items(tmp_path / "items.jsonl", [_item("A", min_foo=1)])
        proc = _run_script(items, tmp_path / "nonexistent_state.json")
        assert proc.returncode == 1
        assert "not found" in proc.stderr


# =============================================================================
# 2. CI integration — validate_psychometrics.py Standard 7
# =============================================================================


class TestCIStandardCoverage:
    def test_coverage_standard_runs_without_sessions(self, tmp_path, monkeypatch):
        # 'coverage' is exempt from the sessions requirement: with a fully
        # covered mock bank and no --data, it must return 0 (not the
        # "No sessions loaded" error).
        items = _write_items(tmp_path / "items.jsonl", [_item("A", min_foo=1)])
        state = _write_state(tmp_path / "state.json", {"foo": 1.0})
        monkeypatch.setenv("PRERS_ITEMS_PATH", str(items))
        monkeypatch.setenv("PRERS_SYSTEM_STATE_PATH", str(state))
        out = tmp_path / "coverage.json"
        rc = validate.main(["--standard", "coverage", "--output", str(out)])
        assert rc == 0
        assert json.loads(out.read_text(encoding="utf-8"))["passed"] is True

    def test_coverage_drop_simulated_fails_ci(self, tmp_path, monkeypatch):
        # Regression scenario: producers stop emitting a required stem ->
        # coverage drops below 60% -> CI must fail (exit 1).
        items = _write_items(
            tmp_path / "items.jsonl",
            [
                _item("A", min_foo=1),
                _item("B", min_bar=1),
                _item("C", min_baz=1),
                _item("D", min_qux=1),
                _item("E", min_quux=1),
                _item("F", min_zzz=1),  # 6 stems, only 2 available -> 33.3%
            ],
        )
        state = _write_state(tmp_path / "state.json", {"foo": 1.0, "bar": 2.0})
        monkeypatch.setenv("PRERS_ITEMS_PATH", str(items))
        monkeypatch.setenv("PRERS_SYSTEM_STATE_PATH", str(state))
        out = tmp_path / "coverage.json"
        rc = validate.main(["--standard", "coverage", "--output", str(out)])
        assert rc == 1
        artifact = json.loads(out.read_text(encoding="utf-8"))
        assert artifact["passed"] is False
        assert artifact["exit_code"] == 1

    def test_coverage_listed_in_cli_help(self, capsys):
        # Guard against silent removal of the standard from the CLI menu.
        with pytest.raises(SystemExit):
            validate.main(["--help"])
        assert "coverage" in capsys.readouterr().out


# =============================================================================
# 3. Dashboard card — DashboardService coverage payload
# =============================================================================


def _satisfying_response(item):
    """Minimal response provider that satisfies every constraint (numeric/
    boolean/categorical), mirroring tests/prers/test_dashboard.py::_perfect."""
    rtype = item.expected_response_type
    if rtype == "boolean":
        return bool(item.scoring_key.get("expected", True))
    if rtype == "categorical":
        if "expected" in item.scoring_key:
            return item.scoring_key["expected"]
        options = item.scoring_key.get("valid_options") or []
        return options[0] if options else "yes"
    metrics: dict[str, float] = {}
    for key, bound in item.scoring_key.items():
        if key.startswith(("min_", "max_")):
            stem = key[4:]
            metrics[stem] = float(bound) if key.startswith("min_") else float(bound)
        elif key.endswith("_range") and isinstance(bound, (list, tuple)):
            stem = "value" if key == "target_range" else key[: -len("_range")]
            metrics[stem] = (float(bound[0]) + float(bound[1])) / 2.0
    return metrics


LIVE_DATA_AVAILABLE = REAL_ITEMS.exists() and LIVE_STATE.exists()


class TestDashboardCoverageCard:
    def test_payload_includes_coverage_for_assessed_agent(self, tmp_path):
        """Coverage card appears in get_dashboard_data() once an agent has
        an assessment on record (the dashboard payload contract, 6.7.5+OP-04)."""
        if not LIVE_DATA_AVAILABLE:
            pytest.skip("live item bank or system state not present")
        config = PRERSConfig(
            data_dir=tmp_path / "data",
            item_bank_path=REAL_ITEMS,
            calibration_path=tmp_path / "data" / "calibration.json",
            reliability_path=tmp_path / "data" / "reliability.json",
            normative_db_path=tmp_path / "data" / "norms.jsonl",
            test_battery_path=tmp_path / "data" / "sessions.jsonl",
        )
        service = DashboardService(config)
        service.assess_agent("agent-cov", response_provider=_satisfying_response)
        data = service.get_dashboard_data("agent-cov")
        assert data["status"] == "ok"
        assert "coverage" in data
        coverage = data["coverage"]
        for key in (
            "total_items",
            "items_with_stems",
            "item_coverage_pct",
            "total_required_stems",
            "stems_covered",
            "stem_coverage_pct",
            "uncovered_stems",
            "passed",
        ):
            assert key in coverage
        assert coverage["total_items"] > 0

    def test_dashboard_matches_reference_script_on_live_data(self):
        """The dashboard card and the CI script must agree exactly — the
        dashboard is a display of the same computation, not a second guess."""
        if not LIVE_DATA_AVAILABLE:
            pytest.skip("live item bank or system state not present")
        reference = cov.compute_coverage(
            cov.load_item_bank_stems(REAL_ITEMS),
            cov.load_available_stems(LIVE_STATE),
        )
        service = DashboardService(PRERSConfig(item_bank_path=REAL_ITEMS))
        assert service._compute_coverage() == reference

    def test_falls_back_to_repo_item_bank_when_config_path_missing(self):
        """Live-default regression (found during OP-04 verification): the
        PRERSConfig() default item_bank_path (~/.config/eidos/prers/items.jsonl)
        is not deployed on this host; the card must fall back to the
        repo-committed bank — the same resolution order get_item_bank()
        uses — instead of permanently showing the error branch."""
        if not LIVE_DATA_AVAILABLE:
            pytest.skip("live item bank or system state not present")
        config = PRERSConfig(item_bank_path=Path("/nonexistent/items.jsonl"))
        service = DashboardService(config)
        result = service._compute_coverage()
        assert "error" not in result
        assert result["total_items"] > 0

    def test_error_branch_when_state_file_missing(self):
        """Missing system state degrades gracefully: zeroed coverage plus an
        explicit error key, never an exception (dashboard must stay up)."""
        if not LIVE_DATA_AVAILABLE:
            pytest.skip("live item bank or system state not present")
        service = DashboardService(PRERSConfig(item_bank_path=REAL_ITEMS))
        real_exists = Path.exists

        def fake_exists(p: Path) -> bool:
            if str(p) == str(LIVE_STATE):
                return False
            return real_exists(p)

        with mock.patch.object(Path, "exists", fake_exists):
            result = service._compute_coverage()
        assert result["error"] == "Missing item bank or system state file"
        assert result["passed"] is False
        assert result["stem_coverage_pct"] == 0.0


# =============================================================================
# 4. Integration — script against the live snapshot
# =============================================================================


@pytest.mark.skipif(not LIVE_DATA_AVAILABLE, reason="live item bank or system state not present")
class TestLiveSnapshotIntegration:
    def test_script_runs_against_live_snapshot_and_gates_correctly(self):
        reference = cov.compute_coverage(
            cov.load_item_bank_stems(REAL_ITEMS),
            cov.load_available_stems(LIVE_STATE),
        )
        proc = _run_script(REAL_ITEMS, LIVE_STATE)
        # Exit code must match the gate on live data (currently ~31.6% -> 1,
        # but the test stays valid if producers close the gap).
        assert proc.returncode == (0 if reference["passed"] else 1)
        # The printed report must carry the live numbers verbatim.
        assert f"{reference['stem_coverage_pct']:.2f}%" in proc.stdout
        assert str(reference["total_required_stems"]) in proc.stdout
        assert str(reference["stems_covered"]) in proc.stdout

    def test_coverage_standard_runs_against_live_snapshot(self, tmp_path):
        out = tmp_path / "coverage.json"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "validate_psychometrics.py"),
                "--standard",
                "coverage",
                "--output",
                str(out),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        reference = cov.compute_coverage(
            cov.load_item_bank_stems(REAL_ITEMS),
            cov.load_available_stems(LIVE_STATE),
        )
        assert proc.returncode == (0 if reference["passed"] else 1)
        artifact = json.loads(out.read_text(encoding="utf-8"))
        assert artifact["passed"] == reference["passed"]
