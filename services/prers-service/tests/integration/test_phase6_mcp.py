"""Phase 6 integration tests — the full PRERS MCP lifecycle (6.8.9).

One end-to-end pipeline through the FastMCP API on an isolated tmp_path
config: battery generation → multi-agent administration (varied scores) →
persisted corpus → reliability → MML-EM calibration → assessment →
dashboard trends → norms → report export. No mocks: every tool runs the
real Week 6.1/6.2/6.3 psychometric stack.
"""

from __future__ import annotations

from typing import Any

import pytest

from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService
from prers_service.mcp_server import create_mcp_server
from prers_service.test_battery import load_sessions


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _response_for(item: dict[str, Any], quality: float) -> Any:
    """Constraint-satisfying (quality=1.0) or constraint-violating (0.0)
    response for one bank item dict; ``quality`` in (0, 1) mixes per item."""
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


async def _call(mcp, tool: str, **args):
    result = await mcp.call_tool(tool, args)
    if isinstance(result, tuple):  # older FastMCP: (content, structured)
        _content, structured = result
    else:
        structured = result.structured_content
    assert structured is not None, f"{tool} returned no structured content"
    return structured


@pytest.fixture
async def lifecycle(tmp_path):
    config = _config(tmp_path)
    service = DashboardService(config)
    mcp = create_mcp_server(config=config, dashboard=service)
    battery = await _call(mcp, "generate_test_battery")
    assert battery["total_items"] == 34
    return config, mcp, battery["items"]


class TestPhase6MCPIntegration:
    async def test_full_assessment_lifecycle(self, lifecycle):
        config, mcp, items = lifecycle

        # 1. health probe.
        health = await _call(mcp, "health_check")
        assert health["status"] == "healthy"

        # 2. three agents administered with varied quality (alpha needs
        #    between-person variance; all-perfect corpora are degenerate).
        qualities = {"agent-1": 1.0, "agent-2": 0.5, "agent-3": 0.0}
        for agent, quality in qualities.items():
            responses = {
                str(item["id"]): _response_for(item, quality) for item in items
            }
            payload = await _call(
                mcp, "run_test_battery", agent_id=agent, responses=responses
            )
            assert "error" not in payload
            assert len(payload["session"]["responses"]) == 34

        # 3. reliability over the persisted corpus (real CTT suite).
        sessions = [s.to_dict() for s in load_sessions(config.test_battery_path)]
        assert len(sessions) == 3
        rel = await _call(
            mcp, "run_reliability_analysis", sessions=sessions, bootstrap_samples=0
        )
        assert 0.0 <= rel["cronbach_alpha"] <= 1.0
        assert rel["mcdonald_omega"] >= 0.0
        assert rel["standard_error_measurement"] >= 0.0

        # 4. MML-EM calibration on the same corpus.
        cal = await _call(
            mcp, "run_irt_calibration", sessions=sessions, model="2PL", max_iterations=10
        )
        assert "error" not in cal
        assert cal["n_sessions"] == 3
        assert cal["n_items"] == 34
        assert len(cal["item_parameters"]) == 34

        # 5. full assessment (state-driven) through the dashboard service.
        prof = await _call(
            mcp,
            "run_prers_assessment",
            agent_id="agent-main",
            system_state={"objects": 8, "stability": 0.9},
            coupling_state={},
        )
        assert prof["agent_id"] == "agent-main"
        assert len(prof["dimension_scores"]) == 11
        ds1 = prof["dimension_scores"]["PRER-1"]
        assert "theta" in ds1 and "se_theta" in ds1 and "percentile" in ds1
        assert ds1["raw_score"] == pytest.approx(1.0 / 3.0)

        # 6. dashboard trends include the assessment just recorded.
        dash = await _call(mcp, "get_prers_dashboard", agent_id="agent-main")
        assert dash["status"] == "ok"
        assert len(dash["trends"]) == 1
        assert dash["latest"]["session_id"] == prof["session_id"]

        # 7. norms update then flows into the next assessment's percentile.
        upd = await _call(
            mcp, "update_norms", dimension="PRER-1", scores=[0.0, 0.1, 0.2]
        )
        assert upd["status"] == "updated"
        prof2 = await _call(
            mcp,
            "run_prers_assessment",
            agent_id="agent-main2",
            system_state={"objects": 8, "stability": 0.9},
        )
        assert prof2["dimension_scores"]["PRER-1"]["percentile"] == pytest.approx(100.0)

        # 8. report export in every format.
        for fmt, marker in (
            ("json", '"agent_id"'),
            ("csv", "dimension,raw_score"),
            ("report", "PRERS PSYCHOMETRIC REPORT"),
        ):
            rep = await _call(
                mcp, "export_prers_report", agent_id="agent-main2", format=fmt
            )
            assert "error" not in rep
            assert marker in rep["content"]

    async def test_fail_closed_batteries_and_errors(self, lifecycle):
        _config_, mcp, items = lifecycle

        # Missing responses → per-item error responses, scoring excludes them.
        partial = await _call(
            mcp,
            "run_test_battery",
            agent_id="agent-partial",
            responses={str(items[0]["id"]): _response_for(items[0], 1.0)},
            save=False,
        )
        errors = [r for r in partial["session"]["responses"] if r["error"]]
        assert len(errors) == 33

        # Invalid dimension → graceful error payloads.
        bad_dim = await _call(
            mcp, "run_test_battery", agent_id="x", responses={}, dimension="PRER-99"
        )
        assert "error" in bad_dim
        bad_norms = await _call(mcp, "update_norms", dimension="PRER-99", scores=[0.5])
        assert "error" in bad_norms
        bad_cal = await _call(mcp, "run_irt_calibration", sessions=[])
        assert "error" in bad_cal
        bad_report = await _call(mcp, "export_prers_report", agent_id="nobody")
        assert "error" in bad_report

    async def test_tool_surface_complete(self, lifecycle):
        _config_, mcp, _items = lifecycle
        tools = {t.name for t in await mcp.list_tools()}
        assert {
            "run_prers_assessment",
            "get_prers_dashboard",
            "run_reliability_analysis",
            "run_irt_calibration",
            "run_test_battery",
            "update_norms",
            "generate_test_battery",
            "export_prers_report",
            "health_check",
        } <= tools
