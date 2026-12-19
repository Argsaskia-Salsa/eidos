"""Phase 8B follow-up (P2): subjectivity_report migration — tests.

Tests for ``services/autonomy-core/scripts/subjectivity_report.py`` — the
bi-weekly subjectivity metrics report migrated from coupling-architecture
(audit core_modules_audit.md #16, MIGRATE P2).

Consolidation decision (documented in the script docstring): the legacy
MODULE (``subjectivity_report.py``, metrics report) and the legacy SCRIPT
(``generate_subjectivity_report.py``, living-docs variant) are merged into
ONE CLI here. The script's SOULManager/Hindsight subjective sections are
NOT ported (those subsystems do not exist in eidos); ``decision_log`` is
deprecated (B6) so gate/conflict metrics source from the LB-02 durable
surfaces: the approval queue file + the in-process ThreeFilter gate cache.

Honesty contract (Sheckley-1 anti-Watchbird): every section carries an
explicit source status (ok/degraded/unavailable) — the report never
presents placeholder zeros as real data.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "subjectivity_report.py"


def _load_reporter():
    """Import scripts/subjectivity_report.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"subjectivity_report.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("subjectivity_report", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves string annotations via sys.modules[cls.__module__]
    sys.modules["subjectivity_report"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def reporter_mod():
    return _load_reporter()


def _fake_filter_result(overall: str, reason: str = "r") -> SimpleNamespace:
    """Duck-typed ThreeFilterResult stand-in (verdicts as plain strings)."""
    def fr(verdict: str, reason: str) -> SimpleNamespace:
        return SimpleNamespace(verdict=verdict, reason=reason)

    return SimpleNamespace(
        overall=overall,
        carroll=fr(overall, reason),
        sheckley1=fr("pass", "ok"),
        sheckley2=fr("pass", "ok"),
    )


def _fake_three_filter(cache: dict) -> SimpleNamespace:
    return SimpleNamespace(_gate_cache=cache)


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _approval_entry(requested_at: datetime, resolution: dict | None = None) -> dict:
    entry = {
        "grant_id": "g1",
        "tool_name": "shell",
        "reason": "high-risk effect",
        "requested_at": requested_at.isoformat(),
    }
    if resolution is not None:
        entry["resolution"] = resolution
    return entry


# ============================================================================
# Migration contract: no coupling_architecture imports
# ============================================================================


class TestMigrationContract:
    def test_no_coupling_architecture_imports(self):
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        offenders = [
            line
            for line in source.splitlines()
            if re.match(r"\s*(from|import)\s+coupling_architecture", line)
        ]
        assert offenders == [], f"coupling_architecture imports found: {offenders}"

    def test_eidos_imports_only(self):
        """All autonomy_core/eidos_shared imports must resolve in the venv."""
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        for match in re.finditer(
            r"^\s*from\s+(autonomy_core[\w.]*)\s+import", source, re.MULTILINE
        ):
            mod = match.group(1)
            __import__(mod)  # raises ImportError if absent


# ============================================================================
# Report dataclass: JSON + markdown rendering
# ============================================================================


class TestReportRendering:
    def _make_report(self, reporter_mod):
        now = datetime.now(UTC)
        return reporter_mod.SubjectivityReport(
            period_start=now - timedelta(days=14),
            period_end=now,
            generated_at=now,
            days_back=14,
            total_evaluations=10,
            ask_count=3,
            refusal_rate=0.3,
            refusal_by_reason={"carroll": 2, "sheckley1": 1},
            pending_approvals=2,
            conflicts_total=4,
            conflicts_synthesized=2,
            conflicts_escalated=1,
            conflicts_pending=1,
            conflict_resolution_rate=0.5,
            coupling_events=5,
            formations=3,
            stress_level=0.4,
            leading_coupling="c-1",
            prers_sample_count=7,
            prers_balance=0.8,
            goal_source_entropy=0.6,
            prers_latest_scores={"ethical_A_O": 0.7},
            viability_score=0.8,
            dream_cycles=2,
            section_statuses={
                "gate": {"status": "ok", "note": "gate cache + approvals file"},
                "prers": {"status": "degraded", "note": "no baseline state file"},
            },
        )

    def test_to_json_roundtrip(self, reporter_mod):
        report = self._make_report(reporter_mod)
        data = json.loads(report.to_json())
        assert data["refusal_rate"] == 0.3
        assert data["ask_count"] == 3
        assert data["section_statuses"]["prers"]["status"] == "degraded"
        assert "period_start" in data

    def test_markdown_contains_all_sections(self, reporter_mod):
        md = self._make_report(reporter_mod).to_markdown()
        for header in [
            "Subjectivity Report",
            "Refusal",
            "Conflict",
            "Coupling",
            "PRERS",
            "Viability",
            "Dream",
        ]:
            assert header in md, f"section '{header}' missing from markdown"

    def test_markdown_shows_source_status(self, reporter_mod):
        md = self._make_report(reporter_mod).to_markdown()
        # Honesty contract: degraded sources must be visible, not silent.
        assert "degraded" in md
        assert "no baseline state file" in md

    def test_markdown_refusal_rate_formatted(self, reporter_mod):
        md = self._make_report(reporter_mod).to_markdown()
        assert "30.0%" in md or "0.3" in md

    def test_markdown_unknown_viability_is_na(self, reporter_mod):
        now = datetime.now(UTC)
        report = reporter_mod.SubjectivityReport(
            period_start=now - timedelta(days=14),
            period_end=now,
            generated_at=now,
            days_back=14,
            viability_score=None,
            stress_level=None,
        )
        md = report.to_markdown()
        assert "n/a" in md.lower()


# ============================================================================
# Gate metrics: ThreeFilter cache + approval queue file
# ============================================================================


class TestGateMetrics:
    def test_cache_verdicts_counted(self, reporter_mod, tmp_path):
        cache = {
            "a1": (_fake_filter_result("pass"), datetime.now(UTC).timestamp() + 60),
            "a2": (_fake_filter_result("ask", "unclear goal"), datetime.now(UTC).timestamp() + 60),
            "a3": (_fake_filter_result("fail", "policy"), datetime.now(UTC).timestamp() + 60),
            "a4": (_fake_filter_result("defer"), datetime.now(UTC).timestamp() - 60),  # expired
        }
        reporter = reporter_mod.SubjectivityReporter(
            three_filter=_fake_three_filter(cache),
            approvals_path=tmp_path / "missing_approvals.json",
            prers_state_path=tmp_path / "missing_prers.json",
            dream_logs_dir=tmp_path / "missing_dreams",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_gate_metrics(
            datetime.now(UTC) - timedelta(days=14), datetime.now(UTC)
        )
        assert metrics["total_evaluations"] == 3  # expired entry excluded
        assert metrics["ask_count"] == 1
        assert metrics["refusal_by_reason"].get("unclear goal") == 1
        assert metrics["status"] == "ok"

    def test_approvals_file_pending_and_resolved(self, reporter_mod, tmp_path):
        now = datetime.now(UTC)
        approvals = {
            "p1": _approval_entry(now - timedelta(days=1)),
            "p2": _approval_entry(now - timedelta(days=2)),
            "r1": _approval_entry(
                now - timedelta(days=3),
                {"approved": True, "resolved_at": (now - timedelta(days=3)).isoformat(),
                 "note": "", "resolved_by": "cli"},
            ),
            "r2": _approval_entry(
                now - timedelta(days=4),
                {"approved": False, "resolved_at": (now - timedelta(days=4)).isoformat(),
                 "note": "too risky", "resolved_by": "cli"},
            ),
            # Outside the reporting period — must not count.
            "old": _approval_entry(now - timedelta(days=30)),
        }
        approvals_path = tmp_path / "approvals.json"
        _write_json(approvals_path, approvals)
        reporter = reporter_mod.SubjectivityReporter(
            three_filter=_fake_three_filter({}),
            approvals_path=approvals_path,
            prers_state_path=tmp_path / "missing_prers.json",
            dream_logs_dir=tmp_path / "missing_dreams",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_gate_metrics(
            now - timedelta(days=14), now
        )
        # 2 pending in-period entries count as evaluations + refusals.
        assert metrics["pending_approvals"] == 2
        assert metrics["ask_count"] == 2
        assert metrics["total_evaluations"] == 2
        assert metrics["status"] in ("ok", "degraded")

    def test_missing_sources_mark_unavailable(self, reporter_mod, tmp_path):
        reporter = reporter_mod.SubjectivityReporter(
            three_filter=_fake_three_filter({}),
            approvals_path=tmp_path / "missing.json",
            prers_state_path=tmp_path / "missing_prers.json",
            dream_logs_dir=tmp_path / "missing_dreams",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_gate_metrics(
            datetime.now(UTC) - timedelta(days=14), datetime.now(UTC)
        )
        assert metrics["status"] == "unavailable"
        assert metrics["total_evaluations"] == 0


# ============================================================================
# Conflict resolution metrics (approval queue outcomes)
# ============================================================================


class TestConflictMetrics:
    def test_synthesized_escalated_pending(self, reporter_mod, tmp_path):
        now = datetime.now(UTC)
        approvals = {
            "s1": _approval_entry(now - timedelta(days=1),
                                  {"approved": True, "resolved_at": now.isoformat()}),
            "s2": _approval_entry(now - timedelta(days=2),
                                  {"approved": True, "resolved_at": now.isoformat()}),
            "e1": _approval_entry(now - timedelta(days=3),
                                  {"approved": False, "resolved_at": now.isoformat()}),
            "p1": _approval_entry(now - timedelta(days=1)),
        }
        approvals_path = tmp_path / "approvals.json"
        _write_json(approvals_path, approvals)
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=approvals_path,
            prers_state_path=tmp_path / "m.json",
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_conflict_metrics(
            now - timedelta(days=14), now
        )
        assert metrics["conflicts_total"] == 4
        assert metrics["conflicts_synthesized"] == 2
        assert metrics["conflicts_escalated"] == 1
        assert metrics["conflicts_pending"] == 1
        assert abs(metrics["conflict_resolution_rate"] - 0.5) < 1e-9
        assert metrics["status"] == "ok"

    def test_corrupt_file_degrades_not_crashes(self, reporter_mod, tmp_path):
        approvals_path = tmp_path / "approvals.json"
        approvals_path.write_text("{not json", encoding="utf-8")
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=approvals_path,
            prers_state_path=tmp_path / "m.json",
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_conflict_metrics(
            datetime.now(UTC) - timedelta(days=14), datetime.now(UTC)
        )
        assert metrics["status"] in ("unavailable", "degraded")
        assert metrics["conflicts_total"] == 0


# ============================================================================
# PRERS metrics: baseline state file
# ============================================================================


class TestPrersMetrics:
    def test_balance_and_entropy_from_samples(self, reporter_mod, tmp_path):
        now = datetime.now(UTC)
        state = {
            "samples": [
                {
                    "timestamp": (now - timedelta(days=2)).isoformat(),
                    "prers_scores": {"a": 0.9, "b": 0.5, "c": 0.2},
                    "source": "self_report",
                },
                {
                    "timestamp": (now - timedelta(days=1)).isoformat(),
                    "prers_scores": {"a": 0.8, "b": 0.6, "c": 0.3},
                    "source": "dream_cycle",
                },
            ],
            "metadata": {},
            "stats": {"total_samples": 2},
        }
        state_path = tmp_path / "baseline_state.json"
        _write_json(state_path, state)
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=tmp_path / "m.json",
            prers_state_path=state_path,
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_prers_metrics(
            now - timedelta(days=14), now
        )
        assert metrics["status"] == "ok"
        assert metrics["sample_count"] == 2
        # balance = 1 - (max - min) of the LATEST sample's scores
        assert abs(metrics["prers_balance"] - (1.0 - (0.8 - 0.3))) < 1e-9
        # entropy = normalized Shannon over {self_report: 1, dream_cycle: 1} = 1.0
        assert abs(metrics["goal_source_entropy"] - 1.0) < 1e-9

    def test_missing_state_file_unavailable(self, reporter_mod, tmp_path):
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=tmp_path / "m.json",
            prers_state_path=tmp_path / "missing.json",
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_prers_metrics(
            datetime.now(UTC) - timedelta(days=14), datetime.now(UTC)
        )
        assert metrics["status"] == "unavailable"
        assert metrics["sample_count"] == 0


# ============================================================================
# Dream cycle scan
# ============================================================================


class TestDreamScan:
    def test_counts_dream_logs_in_period(self, reporter_mod, tmp_path):
        now = datetime.now(UTC)
        dreams = tmp_path / "dreams"
        dreams.mkdir()
        for i, ts in [(1, now - timedelta(days=1)), (2, now - timedelta(days=5))]:
            (dreams / f"dream_{i}.json").write_text(
                json.dumps({"timestamp": ts.isoformat()}), encoding="utf-8"
            )
        # Outside period + non-matching name: ignored.
        (dreams / "dream_old.json").write_text(
            json.dumps({"timestamp": (now - timedelta(days=40)).isoformat()}),
            encoding="utf-8",
        )
        (dreams / "other.json").write_text("{}", encoding="utf-8")
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=tmp_path / "m.json",
            prers_state_path=tmp_path / "p.json",
            dream_logs_dir=dreams,
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_dream_metrics(now - timedelta(days=14), now)
        assert metrics["dream_cycles"] == 2
        assert metrics["status"] in ("ok", "degraded")

    def test_missing_dir_zero(self, reporter_mod, tmp_path):
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=tmp_path / "m.json",
            prers_state_path=tmp_path / "p.json",
            dream_logs_dir=tmp_path / "nope",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_dream_metrics(
            datetime.now(UTC) - timedelta(days=14), datetime.now(UTC)
        )
        assert metrics["dream_cycles"] == 0


# ============================================================================
# Coupling topology (in-process monitor; degraded under one-shot runs)
# ============================================================================


class TestCouplingTopology:
    def _state(self, formation_count: int, stress: float) -> SimpleNamespace:
        return SimpleNamespace(formation_count=formation_count, stress=stress)

    def test_monitor_snapshot_aggregated(self, reporter_mod, tmp_path):
        monitor = SimpleNamespace(
            snapshot=lambda: {
                "couplings": {
                    "c1": self._state(3, 0.5),
                    "c2": self._state(2, 0.1),
                },
                "leading_coupling_id": "c1",
                "tracked_count": 2,
            }
        )
        reporter = reporter_mod.SubjectivityReporter(
            coupling_monitor=monitor,
            approvals_path=tmp_path / "m.json",
            prers_state_path=tmp_path / "p.json",
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_coupling_topology()
        assert metrics["formations"] == 5
        assert metrics["stress_level"] == 0.5
        assert metrics["leading_coupling"] == "c1"
        assert metrics["coupling_events"] == 2
        assert metrics["status"] == "ok"

    def test_no_monitor_degraded(self, reporter_mod, tmp_path):
        reporter = reporter_mod.SubjectivityReporter(
            coupling_monitor=None,
            approvals_path=tmp_path / "m.json",
            prers_state_path=tmp_path / "p.json",
            dream_logs_dir=tmp_path / "d",
            output_dir=tmp_path / "out",
        )
        metrics = reporter._collect_coupling_topology()
        assert metrics["status"] == "degraded"
        assert metrics["formations"] == 0


# ============================================================================
# End-to-end generate + save
# ============================================================================


class TestGenerateEndToEnd:
    def test_generate_with_injected_sources(self, reporter_mod, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        now = datetime.now(UTC)
        approvals_path = tmp_path / "approvals.json"
        _write_json(approvals_path, {"p1": _approval_entry(now - timedelta(days=1))})
        state_path = tmp_path / "baseline_state.json"
        _write_json(
            state_path,
            {
                "samples": [
                    {
                        "timestamp": now.isoformat(),
                        "prers_scores": {"a": 0.7, "b": 0.4},
                        "source": "self_report",
                    }
                ],
                "stats": {"total_samples": 1},
            },
        )
        dreams = tmp_path / "dreams"
        dreams.mkdir()
        (dreams / "dream_1.json").write_text(
            json.dumps({"timestamp": now.isoformat()}), encoding="utf-8"
        )
        reporter = reporter_mod.SubjectivityReporter(
            three_filter=_fake_three_filter(
                {"a1": (_fake_filter_result("ask", "unclear"), now.timestamp() + 60)}
            ),
            approvals_path=approvals_path,
            prers_state_path=state_path,
            dream_logs_dir=dreams,
            coupling_monitor=None,
            output_dir=tmp_path / "out",
        )
        report = reporter.generate()
        assert report.days_back == 14
        assert report.period_end - report.period_start >= timedelta(days=14)
        assert report.ask_count >= 1
        assert report.pending_approvals == 1
        assert report.prers_sample_count == 1
        assert report.dream_cycles == 1
        # Honesty contract: no coupling monitor => stress unknown => viability
        # must be None (never a fabricated 1.0), with a degraded status.
        assert report.viability_score is None
        assert report.section_statuses["viability"]["status"] == "degraded"
        # All sections carry a status entry (honesty contract).
        for section in ("gate", "conflicts", "coupling", "prers", "dream"):
            assert section in report.section_statuses, f"missing status for {section}"

    def test_generate_without_any_sources_still_produces_report(
        self, reporter_mod, tmp_path, monkeypatch
    ):
        """Empty system => honest degraded report, never a crash, never fake data."""
        monkeypatch.setenv("HOME", str(tmp_path))
        reporter = reporter_mod.SubjectivityReporter(
            three_filter=_fake_three_filter({}),
            approvals_path=tmp_path / "none.json",
            prers_state_path=tmp_path / "none.json",
            dream_logs_dir=tmp_path / "none",
            output_dir=tmp_path / "out",
        )
        report = reporter.generate()
        md = report.to_markdown()
        assert "Subjectivity Report" in md
        assert report.total_evaluations == 0
        assert report.prers_sample_count == 0
        assert "unavailable" in md or "degraded" in md

    def test_save_writes_json_and_markdown(self, reporter_mod, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        reporter = reporter_mod.SubjectivityReporter(
            approvals_path=tmp_path / "none.json",
            prers_state_path=tmp_path / "none.json",
            dream_logs_dir=tmp_path / "none",
            output_dir=tmp_path / "reports",
        )
        report = reporter.generate()
        json_path, md_path = reporter.save_report(report)
        assert json_path.exists() and md_path.exists()
        assert json.loads(json_path.read_text())["days_back"] == 14
        assert md_path.read_text().startswith("# Subjectivity Report")


# ============================================================================
# CLI
# ============================================================================


class TestCli:
    def test_main_saves_report(self, reporter_mod, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        out = tmp_path / "reports"
        rc = reporter_mod.main(
            ["--days-back", "14", "--output-dir", str(out), "--quiet"]
        )
        assert rc == 0
        files = list(out.glob("subjectivity_report_*.json"))
        assert len(files) == 1
        assert list(out.glob("subjectivity_report_*.md"))

    def test_main_stdout_mode(self, reporter_mod, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("HOME", str(tmp_path))
        rc = reporter_mod.main(["--stdout"])
        assert rc == 0
        captured = capsys.readouterr()
        assert "# Subjectivity Report" in captured.out
        # --stdout must not write files into the default output dir
        default_dir = tmp_path / ".local" / "share" / "eidos" / "subjectivity"
        assert not default_dir.exists() or not any(default_dir.iterdir())

    def test_main_custom_days_back(self, reporter_mod, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        out = tmp_path / "reports"
        rc = reporter_mod.main(["--days-back", "7", "--output-dir", str(out), "--quiet"])
        assert rc == 0
        data = json.loads(next(out.glob("subjectivity_report_*.json")).read_text())
        assert data["days_back"] == 7

    def test_run_convenience_function(self, reporter_mod, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        report = reporter_mod.run_subjectivity_report(
            days_back=14, output_dir=tmp_path / "reports"
        )
        assert report.days_back == 14
        assert (tmp_path / "reports").exists()