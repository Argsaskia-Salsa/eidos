"""CLI end-to-end tests (6.4.8 calibration / 6.5.9 reliability / 6.9.1 main).

Both psychometric CLIs consume the JSONL session format written by
:func:`prers_service.test_battery.save_session`; they are exercised
in-process via ``main(argv)`` plus one ``python -m`` entry-point check
each (verifies the ``__main__`` wiring). The Week 6.3 ``main`` CLI adds
assess/test/norms/dashboard/report/serve subcommands and the systemd
unit structure checks (6.9.2–6.9.4).
"""

from __future__ import annotations

import configparser
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from prers_service.calibration import load_calibration
from prers_service.calibration import main as calibration_main
from prers_service.main import main as cli_main
from prers_service.reliability import main as reliability_main
from prers_service.scoring import ScoredResponse
from prers_service.test_battery import TestSession, load_sessions, save_session

_T0 = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)

# Hand-computed reference matrix: α = 0.75 (see test_battery.py).
_REF_SCORES = [
    [1.0, 1.0, 1.0],
    [1.0, 1.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0],
]


def _resp(
    item_id: str,
    score: float,
    dimension: str = "PRER-1",
    agent_id: str = "a1",
) -> ScoredResponse:
    return ScoredResponse(
        item_id=item_id,
        agent_id=agent_id,
        dimension=dimension,
        raw_response=None,
        score=score,
        passed=score >= 0.5,
    )


def _session(
    session_id: str,
    agent_id: str,
    responses: list[ScoredResponse],
    metadata: dict | None = None,
) -> TestSession:
    return TestSession(
        session_id=session_id,
        agent_id=agent_id,
        start_time=_T0,
        end_time=_T0,
        items_administered=[r.item_id for r in responses],
        responses=responses,
        metadata=dict(metadata or {}),
    )


@pytest.fixture
def calib_corpus(tmp_path):
    """3 sessions × 4 items with varied binary scores."""
    path = tmp_path / "sessions.jsonl"
    items = ("c1", "c2", "c3", "c4")
    for s in range(3):
        responses = [
            _resp(iid, float((s + j) % 3 != 0), agent_id=f"agent-{s}")
            for j, iid in enumerate(items)
        ]
        save_session(_session(f"s{s}", f"agent-{s}", responses), path)
    return path


@pytest.fixture
def ref_corpus(tmp_path):
    """Reference 4-agent × 3-item matrix (α = 0.75) in one session."""
    path = tmp_path / "sessions.jsonl"
    responses = [
        _resp(f"p1r{j + 1}", _REF_SCORES[i][j], agent_id=f"a{i + 1}")
        for i in range(4)
        for j in range(3)
    ]
    save_session(_session("sref", "corpus", responses), path)
    return path


class TestCalibrationCLI:
    def test_end_to_end(self, calib_corpus, tmp_path, capsys):
        out = tmp_path / "calibration.json"
        rc = calibration_main(
            [
                "--sessions", str(calib_corpus),
                "--output", str(out),
                "--model", "2PL",
                "--max-iter", "20",
                "--tolerance", "1e-3",
            ]
        )
        assert rc == 0
        result = load_calibration(out)
        assert result.n_sessions == 3
        assert result.model == "2PL"
        summary = json.loads(capsys.readouterr().out)
        assert summary["n_items"] == 4
        assert isinstance(summary["converged"], bool)

    def test_missing_required_args_exits_2(self, tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            calibration_main(["--output", str(tmp_path / "out.json")])
        assert excinfo.value.code == 2

    def test_bad_session_version_returns_1(self, tmp_path, capsys):
        bad = tmp_path / "bad.jsonl"
        bad.write_text(
            json.dumps({"_version": 999, "created": "2026-01-01T00:00:00+00:00"}) + "\n",
            encoding="utf-8",
        )
        rc = calibration_main(["--sessions", str(bad), "--output", str(tmp_path / "out.json")])
        assert rc == 1
        assert "version" in capsys.readouterr().err

    def test_module_help_entry_point(self):
        proc = subprocess.run(
            [sys.executable, "-m", "prers_service.calibration", "--help"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0
        assert "--sessions" in proc.stdout


class TestReliabilityCLI:
    def test_end_to_end_reference_alpha(self, ref_corpus, capsys):
        rc = reliability_main(["--sessions", str(ref_corpus), "--bootstrap", "0"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["cronbach_alpha"] == pytest.approx(0.75, abs=1e-9)
        assert payload["alpha_ci"] is None  # bootstrap disabled
        assert payload["mcdonald_omega"] > 0.0

    def test_dimension_filter(self, tmp_path, capsys):
        path = tmp_path / "sessions.jsonl"
        responses = [
            _resp(f"p1r{j + 1}", _REF_SCORES[i][j], agent_id=f"a{i + 1}")
            for i in range(4)
            for j in range(3)
        ] + [
            # PRER-2 noise for the same agents — excluded by the filter.
            _resp(f"p2r{j + 1}", float((i + j) % 2), dimension="PRER-2", agent_id=f"a{i + 1}")
            for i in range(4)
            for j in range(3)
        ]
        save_session(_session("smix", "corpus", responses), path)
        rc = reliability_main(["--sessions", str(path), "--dimension", "PRER-1", "--bootstrap", "0"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["cronbach_alpha"] == pytest.approx(0.75, abs=1e-9)

    def test_dif_group_two_labels(self, tmp_path, capsys):
        path = tmp_path / "sessions.jsonl"
        items = ("d1", "d2", "d3", "d4")
        sessions = []
        for g_i, cohort in enumerate(("ref", "focal")):
            for k in range(2):  # two agents per group
                agent = f"{cohort}_{k}"
                responses = [
                    _resp(iid, float((g_i + k + j) % 3 != 0), agent_id=agent)
                    for j, iid in enumerate(items)
                ]
                sessions.append(
                    _session(f"s_{agent}", agent, responses, metadata={"cohort": cohort})
                )
        for s in sessions:
            save_session(s, path)
        rc = reliability_main(
            ["--sessions", str(path), "--dif-group", "cohort", "--bootstrap", "0"]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["dif_results"] is not None
        assert set(payload["dif_results"]) == set(items)

    def test_dif_group_single_label_returns_1(self, tmp_path, capsys):
        path = tmp_path / "sessions.jsonl"
        items = ("d1", "d2")
        for k in range(3):
            agent = f"only_{k}"
            responses = [
                _resp(iid, float((k + j) % 2), agent_id=agent) for j, iid in enumerate(items)
            ]
            save_session(
                _session(f"s_{agent}", agent, responses, metadata={"cohort": "ref"}), path
            )
        rc = reliability_main(
            ["--sessions", str(path), "--dif-group", "cohort", "--bootstrap", "0"]
        )
        assert rc == 1
        assert "two groups" in capsys.readouterr().err

    def test_dif_group_missing_key_returns_1(self, tmp_path, capsys):
        path = tmp_path / "sessions.jsonl"
        responses = [_resp("d1", 1.0, agent_id="a1"), _resp("d2", 0.0, agent_id="a1")]
        save_session(_session("s1", "a1", responses), path)
        rc = reliability_main(
            ["--sessions", str(path), "--dif-group", "absent", "--bootstrap", "0"]
        )
        assert rc == 1
        assert "absent" in capsys.readouterr().err

    def test_module_help_entry_point(self):
        proc = subprocess.run(
            [sys.executable, "-m", "prers_service.reliability", "--help"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0
        assert "--dif-group" in proc.stdout


# =============================================================================
# 6.9.1 — prers_service.main CLI: assess / test / norms / dashboard / report
#          (+ calibrate / reliability delegation, serve)
# =============================================================================

#: Perfect responses for the three PRER-1 bank items.
_PRER1_RESPONSES = {
    "PRER1_01": {"objects": 8, "stability": 0.9},
    "PRER1_02": {"precision": 0.9, "recall": 0.8},
    "PRER1_03": {"continuity": 0.7},
}


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    """Isolate every PRERS artifact path under tmp_path via PRERS_* env."""
    data = tmp_path / "data"
    monkeypatch.setenv("PRERS_DATA_DIR", str(data))
    monkeypatch.setenv("PRERS_ITEM_BANK_PATH", str(data / "items.jsonl"))
    monkeypatch.setenv("PRERS_CALIBRATION_PATH", str(data / "calibration.json"))
    monkeypatch.setenv("PRERS_RELIABILITY_PATH", str(data / "reliability.json"))
    monkeypatch.setenv("PRERS_NORMATIVE_DB_PATH", str(data / "norms.jsonl"))
    monkeypatch.setenv("PRERS_TEST_BATTERY_PATH", str(data / "sessions.jsonl"))
    return data


class TestMainCLI:
    def test_help_lists_all_subcommands(self, capsys):
        with pytest.raises(SystemExit) as excinfo:
            cli_main(["--help"])
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        for sub in (
            "assess", "calibrate", "reliability", "dashboard",
            "test", "norms", "report", "serve",
        ):
            assert sub in out

    def test_assess_with_responses_file(self, cli_env, tmp_path, capsys):
        resp_file = tmp_path / "responses.json"
        resp_file.write_text(json.dumps(_PRER1_RESPONSES), encoding="utf-8")
        rc = cli_main([
            "assess", "--agent-id", "cli-a",
            "--responses", str(resp_file), "--dimension", "PRER-1",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["agent_id"] == "cli-a"
        ds = payload["dimension_scores"]["PRER-1"]
        assert ds["raw_score"] == pytest.approx(1.0)
        assert "theta" in ds and "se_theta" in ds and "percentile" in ds
        # The session was persisted into the corpus.
        assert len(load_sessions(cli_env / "sessions.jsonl")) == 1

    def test_assess_with_system_state_file(self, cli_env, tmp_path, capsys):
        state = tmp_path / "system_state.json"
        state.write_text(json.dumps({"objects": 8, "stability": 0.9}), encoding="utf-8")
        rc = cli_main(["assess", "--agent-id", "cli-s", "--system-state", str(state)])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        # Only PRER1_01's metrics are in the state -> mean of (1, 0, 0).
        assert payload["dimension_scores"]["PRER-1"]["raw_score"] == pytest.approx(1.0 / 3.0)
        assert (cli_env / "sessions.jsonl").exists()

    def test_assess_without_input_fails(self, cli_env, capsys):
        rc = cli_main(["assess", "--agent-id", "cli-x"])
        assert rc == 1
        assert "responses" in capsys.readouterr().err
        assert not (cli_env / "sessions.jsonl").exists()

    def test_test_subcommand_saves_session(self, cli_env, tmp_path, capsys):
        resp_file = tmp_path / "responses.json"
        resp_file.write_text(json.dumps(_PRER1_RESPONSES), encoding="utf-8")
        rc = cli_main([
            "test", "--agent-id", "cli-t",
            "--responses", str(resp_file), "--dimension", "PRER-1",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert len(payload["session"]["responses"]) == 3
        assert payload["result"]["dimension_scores"]["PRER-1"]["raw_score"] == pytest.approx(1.0)
        assert (cli_env / "sessions.jsonl").exists()

    def test_test_no_save(self, cli_env, tmp_path):
        resp_file = tmp_path / "responses.json"
        resp_file.write_text(json.dumps(_PRER1_RESPONSES), encoding="utf-8")
        rc = cli_main([
            "test", "--agent-id", "cli-t2", "--responses", str(resp_file),
            "--dimension", "PRER-1", "--no-save",
        ])
        assert rc == 0
        assert not (cli_env / "sessions.jsonl").exists()

    def test_norms_show_and_update(self, cli_env, tmp_path, capsys):
        rc = cli_main(["norms", "--dimension", "PRER-1"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"]["n_samples"] == 0

        scores = tmp_path / "scores.json"
        scores.write_text(json.dumps([0.4, 0.6, 0.8]), encoding="utf-8")
        rc = cli_main(["norms", "--dimension", "PRER-1", "--scores", str(scores)])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"]["n_samples"] == 3
        assert (cli_env / "norms.jsonl").exists()

    def test_norms_invalid_dimension_returns_1(self, cli_env):
        rc = cli_main(["norms", "--dimension", "PRER-99"])
        assert rc == 1
        assert not (cli_env / "norms.jsonl").exists()

    def test_dashboard_and_report_flow(self, cli_env, tmp_path, capsys):
        resp_file = tmp_path / "responses.json"
        resp_file.write_text(json.dumps(_PRER1_RESPONSES), encoding="utf-8")
        assert cli_main([
            "assess", "--agent-id", "cli-d",
            "--responses", str(resp_file), "--dimension", "PRER-1",
        ]) == 0
        capsys.readouterr()
        assert (cli_env / "sessions.jsonl").exists()

        assert cli_main(["dashboard", "--agent-id", "cli-d"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "ok"
        assert len(payload["trends"]) == 1

        assert cli_main(["report", "--agent-id", "cli-d", "--format", "csv"]) == 0
        assert capsys.readouterr().out.startswith("dimension,")

        report_file = tmp_path / "report.txt"
        assert cli_main([
            "report", "--agent-id", "cli-d", "--format", "report",
            "--output", str(report_file),
        ]) == 0
        assert "PRERS PSYCHOMETRIC REPORT" in report_file.read_text(encoding="utf-8")

    def test_report_unknown_agent_returns_1(self, cli_env, capsys):
        rc = cli_main(["report", "--agent-id", "ghost", "--format", "json"])
        assert rc == 1
        assert "no assessment" in capsys.readouterr().err
        assert not (cli_env / "assessments.jsonl").exists()

    def test_calibrate_delegates_to_calibration_cli(self, calib_corpus, tmp_path, capsys):
        out = tmp_path / "cal.json"
        rc = cli_main([
            "calibrate", "--sessions", str(calib_corpus),
            "--output", str(out), "--model", "2PL",
        ])
        assert rc == 0
        assert out.exists()
        summary = json.loads(capsys.readouterr().out)
        assert summary["n_items"] == 4

    def test_reliability_delegates_to_reliability_cli(self, ref_corpus, capsys):
        rc = cli_main(["reliability", "--sessions", str(ref_corpus), "--bootstrap", "0"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["cronbach_alpha"] == pytest.approx(0.75, abs=1e-9)

    def test_module_entry_point_help(self):
        for args in (["--help"], ["assess", "--help"]):
            proc = subprocess.run(
                [sys.executable, "-m", "prers_service", *args],
                capture_output=True, text=True, timeout=120, check=False,
            )
            assert proc.returncode == 0, proc.stderr
        proc = subprocess.run(
            [sys.executable, "-m", "prers_service", "assess", "--help"],
            capture_output=True, text=True, timeout=120, check=False,
        )
        assert "--responses" in proc.stdout


# =============================================================================
# 6.9.2–6.9.4 — systemd unit structure (user services, %h paths, timer)
# =============================================================================


class TestSystemdUnits:
    SYSTEMD_DIR = Path(__file__).resolve().parents[2] / "systemd"

    def _parse(self, name: str) -> configparser.ConfigParser:
        # strict=False: systemd units legitimately repeat Environment= keys.
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read(self.SYSTEMD_DIR / name, encoding="utf-8")
        return cp

    def test_service_unit_runs_serve_subcommand(self):
        cp = self._parse("prers-service.service")
        exec_start = cp["Service"]["ExecStart"]
        assert ".venv/bin/python" in exec_start
        assert "-m prers_service serve" in exec_start
        assert "%h" in cp["Service"]["WorkingDirectory"]
        assert cp["Install"]["WantedBy"] == "default.target"
        assert "Restart=always" in (self.SYSTEMD_DIR / "prers-service.service").read_text(encoding="utf-8")

    def test_baseline_service_is_oneshot_collector(self):
        cp = self._parse("prers-baseline.service")
        assert cp["Service"]["Type"] == "oneshot"
        exec_start = cp["Service"]["ExecStart"]
        assert "prers_baseline_collector" in exec_start
        assert "--once" in exec_start
        assert ".venv/bin/python" in exec_start
        assert cp["Install"]["WantedBy"] == "default.target"

    def test_baseline_timer_hourly_with_randomization(self):
        cp = self._parse("prers-baseline.timer")
        assert cp["Timer"]["OnCalendar"] == "hourly"
        assert int(cp["Timer"]["RandomizedDelaySec"]) == 300  # 5 min jitter
        assert cp["Timer"]["Persistent"] == "true"
        assert cp["Install"]["WantedBy"] == "timers.target"


# =============================================================================
# 6.13.8 — fail-closed provider, flag forwarding, serve delegation (Week 6.5)
# =============================================================================


class TestMainCLIErrorPaths:
    def test_test_subcommand_records_error_responses_fail_closed(
        self, cli_env, tmp_path, capsys
    ):
        # Answer only the first PRER-1 item; the rest must be recorded as
        # error responses (never fabricated) and the CLI still exits 0.
        resp_file = tmp_path / "partial_responses.json"
        resp_file.write_text(
            json.dumps({"PRER1_01": {"objects": 8, "stability": 0.9}}),
            encoding="utf-8",
        )
        rc = cli_main([
            "test", "--agent-id", "cli-partial",
            "--responses", str(resp_file), "--dimension", "PRER-1",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        responses = payload["session"]["responses"]
        assert len(responses) == 3
        errored = [r for r in responses if r.get("error")]
        assert len(errored) == 2  # PRER1_02/03 unanswered → fail-closed errors

    def test_reliability_subcommand_forwards_optional_flags(self, tmp_path, capsys):
        # 2-group corpus with dif-group metadata → all optional flags forwarded.
        path = tmp_path / "sessions.jsonl"
        for i, group in enumerate(("A", "B", "A", "B")):
            responses = [
                _resp(f"p{j + 1}", float((i + j) % 2 == 0), agent_id=f"a{i + 1}")
                for j in range(3)
            ]
            save_session(
                _session(f"s{i}", f"a{i + 1}", responses, metadata={"cohort": group}),
                path,
            )
        rc = cli_main([
            "reliability", "--sessions", str(path),
            "--dimension", "PRER-1", "--bootstrap", "5", "--seed", "42",
            "--dif-group", "cohort",
        ])
        assert rc == 0
        out = capsys.readouterr().out
        assert "cronbach_alpha" in out

    def test_serve_subcommand_delegates_to_mcp_serve(self, monkeypatch):
        import prers_service.mcp_server as mcp_server_mod

        captured: dict = {}

        def fake_serve(config, host=None, port=None):
            captured["host"] = host
            captured["port"] = port

        monkeypatch.setattr(mcp_server_mod, "serve", fake_serve)
        rc = cli_main(["serve", "--host", "127.0.0.1", "--port", "9999"])
        assert rc == 0
        assert captured == {"host": "127.0.0.1", "port": 9999}

    def test_module_main_entry_point_runs_in_process(self, monkeypatch, capsys):
        # runpy keeps __main__.py inside the coverage-tracked process
        # (subprocess `python -m` invocations are invisible to coverage).
        import runpy

        monkeypatch.setattr(sys, "argv", ["prers_service", "--help"])
        with pytest.raises(SystemExit) as excinfo:
            runpy.run_module("prers_service.__main__", run_name="__main__")
        assert excinfo.value.code == 0
        assert "usage" in capsys.readouterr().out.lower()
