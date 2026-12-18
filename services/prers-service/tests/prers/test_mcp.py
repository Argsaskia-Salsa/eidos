"""MCP server tests (Week 6.3 — 6.8).

Every tool is exercised through the FastMCP API (``list_tools`` /
``call_tool``) against real components on isolated tmp_path configs —
no mocks: the assessment, reliability, calibration and battery tools all
run the Week 6.1/6.2 psychometric stack end to end.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService
from prers_service.mcp_server import create_mcp_server
from prers_service.scoring import ScoredResponse
from prers_service.test_battery import TestSession, load_sessions

_T0 = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)

#: Hand-computed reference matrix: α = 0.75 (mirrors test_cli.py).
_REF_SCORES = [
    [1.0, 1.0, 1.0],
    [1.0, 1.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0],
]

#: Perfect responses for the three PRER-1 bank items.
_PRER1_PERFECT = {
    "PRER1_01": {"objects": 8, "stability": 0.9},
    "PRER1_02": {"precision": 0.9, "recall": 0.8},
    "PRER1_03": {"continuity": 0.7},
}


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _resp(item_id: str, score: float, dimension: str, agent_id: str) -> ScoredResponse:
    return ScoredResponse(
        item_id=item_id,
        agent_id=agent_id,
        dimension=dimension,
        raw_response=None,
        score=score,
        passed=score >= 0.5,
        timestamp=_T0,
    )


def _ref_sessions() -> list[dict]:
    """4 sessions (one per agent) carrying the α=0.75 reference matrix."""
    sessions = []
    for i, row in enumerate(_REF_SCORES):
        responses = [
            _resp(f"r{j + 1}", row[j], "PRER-1", f"a{i + 1}") for j in range(3)
        ]
        sessions.append(
            TestSession(
                session_id=f"s{i + 1}",
                agent_id=f"a{i + 1}",
                start_time=_T0,
                end_time=_T0,
                items_administered=["r1", "r2", "r3"],
                responses=responses,
            ).to_dict()
        )
    return sessions


def _calib_sessions() -> list[dict]:
    """3 sessions × 4 items with varied binary scores (calibration input)."""
    sessions = []
    for s in range(3):
        responses = [
            _resp(f"c{j + 1}", float((s + j) % 3 != 0), "PRER-1", f"agent-{s}")
            for j in range(4)
        ]
        sessions.append(
            TestSession(
                session_id=f"cs{s}",
                agent_id=f"agent-{s}",
                start_time=_T0,
                end_time=_T0,
                items_administered=[f"c{j + 1}" for j in range(4)],
                responses=responses,
            ).to_dict()
        )
    return sessions


@pytest.fixture
async def mcp(tmp_path):
    config = _config(tmp_path)
    service = DashboardService(config)
    return create_mcp_server(config=config, dashboard=service)


async def _call(mcp, tool: str, **args):
    result = await mcp.call_tool(tool, args)
    if isinstance(result, tuple):  # older FastMCP: (content, structured)
        _content, structured = result
    else:  # newer FastMCP: CallToolResult
        structured = result.structured_content
    assert structured is not None, f"{tool} returned no structured content"
    return structured


class TestToolRegistry:
    async def test_all_eight_tools_plus_health_registered(self, mcp):
        tools = {t.name for t in await mcp.list_tools()}
        expected = {
            "run_prers_assessment",
            "get_prers_dashboard",
            "run_reliability_analysis",
            "run_irt_calibration",
            "run_test_battery",
            "update_norms",
            "generate_test_battery",
            "export_prers_report",
            "health_check",
        }
        assert expected <= tools

    async def test_health_check(self, mcp):
        payload = await _call(mcp, "health_check")
        assert payload == {"status": "healthy", "service": "prers-service"}


class TestAssessmentTools:
    async def test_run_prers_assessment_state_driven(self, mcp, tmp_path):
        payload = await _call(
            mcp,
            "run_prers_assessment",
            agent_id="agent-mcp",
            system_state={"objects": 8, "stability": 0.9},
            coupling_state={},
        )
        assert payload["agent_id"] == "agent-mcp"
        assert len(payload["dimension_scores"]) == 11
        assert "theta" in payload["dimension_scores"]["PRER-1"]
        # The session was persisted into the corpus.
        assert len(load_sessions(_config(tmp_path).test_battery_path)) == 1

    async def test_get_prers_dashboard_before_and_after(self, mcp):
        before = await _call(mcp, "get_prers_dashboard", agent_id="ghost")
        assert before["status"] == "no_assessment"

        await _call(mcp, "run_prers_assessment", agent_id="agent-dash")
        after = await _call(mcp, "get_prers_dashboard", agent_id="agent-dash")
        assert after["status"] == "ok"
        assert len(after["trends"]) == 1
        assert after["norms"]["PRER-1"]["n_samples"] == 0


class TestAnalysisTools:
    async def test_run_reliability_analysis_reference_alpha(self, mcp):
        payload = await _call(
            mcp, "run_reliability_analysis", sessions=_ref_sessions()
        )
        assert payload["cronbach_alpha"] == pytest.approx(0.75, abs=1e-6)
        assert len(payload["item_total_correlations"]) == 3
        assert payload["standard_error_measurement"] >= 0.0

    async def test_run_reliability_analysis_with_dif_groups(self, mcp):
        sessions = _ref_sessions()
        sessions[0]["metadata"]["cohort"] = "control"
        sessions[2]["metadata"]["cohort"] = "treatment"
        # groups map agent_id -> label is passed explicitly
        payload = await _call(
            mcp,
            "run_reliability_analysis",
            sessions=sessions,
            groups={"a1": "control", "a3": "treatment"},
        )
        assert payload["dif_results"] is not None

    async def test_run_irt_calibration(self, mcp):
        payload = await _call(
            mcp, "run_irt_calibration", sessions=_calib_sessions(), model="2PL"
        )
        assert payload["model"] == "2PL"
        assert payload["n_sessions"] == 3
        assert payload["n_items"] == 4
        assert isinstance(payload["converged"], bool)
        assert len(payload["item_parameters"]) == 4

    async def test_run_irt_calibration_empty_sessions_errors(self, mcp):
        payload = await _call(mcp, "run_irt_calibration", sessions=[])
        assert "error" in payload  # graceful fail-closed contract


class TestBatteryTools:
    async def test_run_test_battery_perfect(self, mcp, tmp_path):
        payload = await _call(
            mcp,
            "run_test_battery",
            agent_id="agent-batt",
            responses=_PRER1_PERFECT,
            dimension="PRER-1",
        )
        session = payload["session"]
        assert len(session["responses"]) == 3
        assert all(r["error"] is None for r in session["responses"])
        assert payload["result"]["dimension_scores"]["PRER-1"]["raw_score"] == pytest.approx(1.0)
        # Persisted by default.
        assert len(load_sessions(_config(tmp_path).test_battery_path)) == 1

    async def test_run_test_battery_missing_responses_fail_closed(self, mcp):
        payload = await _call(
            mcp,
            "run_test_battery",
            agent_id="agent-batt2",
            responses={"PRER1_01": _PRER1_PERFECT["PRER1_01"]},
            dimension="PRER-1",
            save=False,
        )
        errors = [r for r in payload["session"]["responses"] if r["error"]]
        assert len(errors) == 2  # the two unanswered items recorded as errors
        # Errors are excluded from scoring: PRER-1 raw comes from PRER1_01 only.
        assert payload["result"]["dimension_scores"]["PRER-1"]["raw_score"] == pytest.approx(1.0)

    async def test_generate_test_battery(self, mcp):
        everything = await _call(mcp, "generate_test_battery")
        assert everything["total_items"] == 34

        one_dim = await _call(mcp, "generate_test_battery", dimension="PRER-1")
        assert one_dim["total_items"] == 3
        assert all(i["dimension"] == "PRER-1" for i in one_dim["items"])

        bad = await _call(mcp, "generate_test_battery", dimension="PRER-99")
        assert "error" in bad


class TestNormsAndReportTools:
    async def test_update_norms_roundtrip(self, mcp):
        payload = await _call(
            mcp, "update_norms", dimension="PRER-1", scores=[0.4, 0.6, 0.8]
        )
        assert payload["status"] == "updated"
        assert payload["summary"]["n_samples"] == 3

        bad = await _call(mcp, "update_norms", dimension="PRER-99", scores=[0.5])
        assert "error" in bad

        out_of_range = await _call(mcp, "update_norms", dimension="PRER-1", scores=[1.5])
        assert "error" in out_of_range

    async def test_export_prers_report(self, mcp):
        await _call(mcp, "run_prers_assessment", agent_id="agent-rep")
        payload = await _call(
            mcp, "export_prers_report", agent_id="agent-rep", format="json"
        )
        assert payload["agent_id"] == "agent-rep"
        parsed = json.loads(payload["content"])
        assert parsed["dimension_scores"]["PRER-1"]["theta"] is not None

        missing = await _call(mcp, "export_prers_report", agent_id="nobody")
        assert "error" in missing


class TestServeHealth:
    """6.9.5 — /health endpoint for the systemd watchdog."""

    async def test_health_middleware_answers_without_delegating(self):
        from prers_service.mcp_server import HealthASGIMiddleware

        async def dummy(*_args):
            raise AssertionError("must not delegate /health")

        middleware = HealthASGIMiddleware(dummy)
        sent: list = []

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            sent.append(message)

        await middleware(
            {"type": "http", "path": "/health", "method": "GET"}, receive, send
        )
        assert sent[0]["status"] == 200
        body = json.loads(sent[1]["body"])
        assert body == {"status": "healthy", "service": "prers-service"}

    async def test_other_paths_delegate_to_inner_app(self):
        from prers_service.mcp_server import HealthASGIMiddleware

        seen: dict = {}

        async def dummy(scope, *_rest):
            seen["path"] = scope["path"]

        middleware = HealthASGIMiddleware(dummy)
        await middleware({"type": "http", "path": "/mcp"}, None, None)
        assert seen["path"] == "/mcp"

    def test_serve_wraps_streamable_app_with_health(self, monkeypatch, tmp_path):
        import prers_service.mcp_server as mcp_server_mod

        recorded: dict = {}

        def fake_run(app, **kwargs):
            recorded["app"] = app
            recorded.update(kwargs)

        monkeypatch.setattr("uvicorn.run", fake_run)
        mcp_server_mod.serve(_config(tmp_path), host="127.0.0.1", port=9911)
        from eidos_shared.mcp import MetricsASGIMiddleware
        from prers_service.mcp_server import HealthASGIMiddleware

        # LB-03: serve() composes MetricsASGIMiddleware(HealthASGIMiddleware(...))
        # so /metrics (shared registry) and /health (watchdog) both answer.
        assert isinstance(recorded["app"], MetricsASGIMiddleware)
        assert isinstance(recorded["app"]._app, HealthASGIMiddleware)
        assert recorded["host"] == "127.0.0.1"
        assert recorded["port"] == 9911
