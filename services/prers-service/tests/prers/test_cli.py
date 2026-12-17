"""CLI end-to-end tests (6.4.8 calibration / 6.5.9 reliability).

Both CLIs consume the JSONL session format written by
:func:`prers_service.test_battery.save_session`; they are exercised
in-process via ``main(argv)`` plus one ``python -m`` entry-point check
each (verifies the ``__main__`` wiring).
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime

import pytest

from prers_service.calibration import load_calibration
from prers_service.calibration import main as calibration_main
from prers_service.reliability import main as reliability_main
from prers_service.scoring import ScoredResponse
from prers_service.test_battery import TestSession, save_session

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
