"""Phase 6.13.7 — MCP server integration tests (root level, G6 gate).

Per-tool structured contracts over the real FastMCP API on isolated
tmp_path configs: every one of the 8 psychometric tools plus ``health_check``
is called through ``mcp.call_tool`` and its structured payload verified —
assessment contract, corpus persistence, dashboard/norms flow, reliability
bootstrap CI + DIF groups, 2PL/3PL calibration, battery administration
(fail-closed, dimension narrowing, save semantics), report export, the
/health ASGI middleware, and config isolation between servers.

Complements ``services/prers-service/tests/integration/test_phase6_mcp.py``
(full lifecycle); this file pins each tool's contract individually.
No mocks: the real Week 6.1/6.2/6.3 psychometric stack runs throughout.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from eidos_shared.types import PRERS_DIMENSIONS
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService, NormativeDatabase
from prers_service.items import get_item_bank
from prers_service.mcp_server import HealthASGIMiddleware, create_mcp_server
from prers_service.test_battery import load_sessions

#: A state with known metric stems (absent metrics score 0 — fail-closed).
_STATE = {"objects": 8, "stability": 0.9, "response": True}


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
    """Constraint-satisfying (quality=1.0) or violating (0.0) bank response.

    Mirrors the service-level lifecycle helper: ``quality`` in (0, 1) mixes
    per item, so corpora get between-person variance (alpha needs it).
    """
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
            metrics[stem] = (
                ((lo + hi) / 2.0)
                if (lo is not None and hi is not None)
                else (lo if lo is not None else hi)
            )
        else:
            if lo is not None:
                metrics[stem] = lo - 1.0
            elif hi is not None:
                metrics[stem] = hi + 1.0
            else:  # unconstrained stem — degenerate, keep the neutral value
                metrics[stem] = 0.0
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
async def server(tmp_path):
    """Real FastMCP server on an isolated config + the config itself."""
    config = _config(tmp_path)
    mcp = create_mcp_server(config=config, dashboard=DashboardService(config))
    return config, mcp


async def _administer(mcp, config, agent_id: str, quality: float):
    """Administer the full bank for one agent; return (payload, items)."""
    battery = await _call(mcp, "generate_test_battery")
    items = battery["items"]
    responses = {str(item["id"]): _response_for(item, quality) for item in items}
    payload = await _call(
        mcp, "run_test_battery", agent_id=agent_id, responses=responses
    )
    assert "error" not in payload
    return payload, items


# ---------------------------------------------------------------------------
# run_prers_assessment — full profile contract
# ---------------------------------------------------------------------------


async def test_assessment_tool_full_contract(server):
    _, mcp = server
    profile = await _call(
        mcp,
        "run_prers_assessment",
        agent_id="agent-contract",
        system_state=_STATE,
    )
    assert profile["agent_id"] == "agent-contract"
    assert profile["session_id"]
    assert profile["timestamp"]
    assert set(profile["dimension_scores"]) == set(PRERS_DIMENSIONS)
    for dim, ds in profile["dimension_scores"].items():
        assert ds["dimension"] == dim
        assert 0.0 <= ds["raw_score"] <= 1.0
        assert isinstance(ds["theta"], float)
        assert ds["se_theta"] >= 0.0
        assert 0.0 <= ds["percentile"] <= 100.0
        assert isinstance(ds["passed"], bool)
        assert ds["flagged"] == (not ds["passed"])
    assert profile["composite_score"] is not None
    assert profile["liveness_index"] is not None
    assert isinstance(profile["validity_flags"], list)


async def test_assessment_persists_corpus_across_calls(server):
    config, mcp = server
    await _call(mcp, "run_prers_assessment", agent_id="agent-a", system_state=_STATE)
    await _call(mcp, "run_prers_assessment", agent_id="agent-b", system_state=_STATE)
    sessions = load_sessions(config.test_battery_path)
    assert [s.agent_id for s in sessions] == ["agent-a", "agent-b"]
    # The persisted corpus feeds the reliability tool without re-administration.
    records = [s.to_dict() for s in sessions]
    rel = await _call(mcp, "run_reliability_analysis", sessions=records)
    assert 0.0 <= rel["cronbach_alpha"] <= 1.0


# ---------------------------------------------------------------------------
# get_prers_dashboard — trends + norms flow
# ---------------------------------------------------------------------------


async def test_dashboard_unknown_agent_contract(server):
    _, mcp = server
    payload = await _call(mcp, "get_prers_dashboard", agent_id="nobody")
    assert payload == {"status": "no_assessment", "agent_id": "nobody"}


async def test_dashboard_reflects_assessment_and_norm_updates(server):
    _, mcp = server
    prof = await _call(
        mcp, "run_prers_assessment", agent_id="agent-dash", system_state=_STATE
    )
    upd = await _call(
        mcp, "update_norms", dimension="PRER-1", scores=[0.0, 0.1, 0.2]
    )
    assert upd["status"] == "updated"
    dash = await _call(mcp, "get_prers_dashboard", agent_id="agent-dash")
    assert dash["status"] == "ok"
    assert dash["latest"]["session_id"] == prof["session_id"]
    assert len(dash["trends"]) == 1
    # Norms summary reflects the batch just appended; all 11 dims present.
    assert set(dash["norms"]) == set(PRERS_DIMENSIONS)
    assert dash["norms"]["PRER-1"]["n_samples"] == 3
    assert dash["norms"]["PRER-1"]["mean"] == pytest.approx(0.1)
    # The updated norms flow into a fresh assessment's percentile (Decision 4).
    prof2 = await _call(
        mcp, "run_prers_assessment", agent_id="agent-dash2", system_state=_STATE
    )
    assert prof2["dimension_scores"]["PRER-1"]["percentile"] == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# run_reliability_analysis — bootstrap CI + DIF groups
# ---------------------------------------------------------------------------


async def test_reliability_tool_bootstrap_ci_is_seeded_and_deterministic(server):
    _, mcp = server
    battery = await _call(mcp, "generate_test_battery")
    items = battery["items"]
    records = []
    for idx, quality in enumerate((1.0, 0.75, 0.5, 0.25)):
        responses = {
            str(item["id"]): _response_for(item, quality) for item in items
        }
        payload = await _call(
            mcp,
            "run_test_battery",
            agent_id=f"agent-bs-{idx}",
            responses=responses,
            save=False,
        )
        records.append(payload["session"])
    rel1 = await _call(
        mcp,
        "run_reliability_analysis",
        sessions=records,
        bootstrap_samples=25,
        seed=42,
    )
    rel2 = await _call(
        mcp,
        "run_reliability_analysis",
        sessions=records,
        bootstrap_samples=25,
        seed=42,
    )
    assert rel1["alpha_ci"] is not None
    low, high = rel1["alpha_ci"]
    assert low <= high
    assert rel1 == rel2  # seeded bootstrap is reproducible
    # Disabled bootstrap stays null (null-tolerant, Decision 4 #3).
    rel0 = await _call(mcp, "run_reliability_analysis", sessions=records)
    assert rel0["alpha_ci"] is None


async def test_reliability_tool_dif_over_two_groups(server):
    _, mcp = server
    battery = await _call(mcp, "generate_test_battery")
    items = battery["items"]
    # Two groups with a quality gap → real Mantel-Haenszel/logistic DIF pass.
    qualities = {
        "ctrl-1": 1.0,
        "ctrl-2": 0.75,
        "ctrl-3": 0.5,
        "foc-1": 0.5,
        "foc-2": 0.25,
        "foc-3": 0.0,
    }
    groups = {
        agent: ("control" if agent.startswith("ctrl") else "focal")
        for agent in qualities
    }
    records = []
    for agent, quality in qualities.items():
        responses = {str(item["id"]): _response_for(item, quality) for item in items}
        payload = await _call(
            mcp,
            "run_test_battery",
            agent_id=agent,
            responses=responses,
            save=False,
        )
        records.append(payload["session"])
    rel = await _call(
        mcp,
        "run_reliability_analysis",
        sessions=records,
        groups=groups,
        bootstrap_samples=0,
    )
    dif = rel["dif_results"]
    assert dif, "DIF verdicts expected when two groups are provided"
    item_ids = {str(item["id"]) for item in items}
    assert set(dif) <= item_ids
    for verdict in dif.values():
        assert verdict["dif_type"] in {"uniform", "non-uniform", "none"}
        assert isinstance(verdict["effect_size"], float)
        assert 0.0 <= verdict["p_value"] <= 1.0
        assert isinstance(verdict["is_significant"], bool)


# ---------------------------------------------------------------------------
# run_irt_calibration — model selection + error contract
# ---------------------------------------------------------------------------


async def test_calibration_tool_2pl_and_3pl(server):
    _, mcp = server
    battery = await _call(mcp, "generate_test_battery")
    items = battery["items"]
    records = []
    for idx, quality in enumerate((1.0, 0.5, 0.0)):
        responses = {str(item["id"]): _response_for(item, quality) for item in items}
        payload = await _call(
            mcp,
            "run_test_battery",
            agent_id=f"agent-cal-{idx}",
            responses=responses,
            save=False,
        )
        records.append(payload["session"])
    for model in ("2PL", "3PL"):
        cal = await _call(
            mcp,
            "run_irt_calibration",
            sessions=records,
            model=model,
            max_iterations=10,
        )
        assert "error" not in cal
        assert cal["model"] == model
        assert cal["n_sessions"] == 3
        assert cal["n_items"] == len(items) == 34
        assert len(cal["item_parameters"]) == 34
        assert isinstance(cal["converged"], bool)
        assert isinstance(cal["log_likelihood"], float)
        for params in cal["item_parameters"].values():
            assert isinstance(params["a"], float) and params["a"] > 0.0
            assert isinstance(params["b"], float)


async def test_calibration_tool_unsupported_model_error(server):
    _, mcp = server
    cal = await _call(mcp, "run_irt_calibration", sessions=[], model="1PL")
    assert "error" in cal


# ---------------------------------------------------------------------------
# run_test_battery / generate_test_battery — narrowing + fail-closed + save
# ---------------------------------------------------------------------------


async def test_battery_tool_dimension_narrowing(server):
    _, mcp = server
    bank_counts: dict[str, int] = {}
    for item in get_item_bank():
        dim = str(item.dimension)
        bank_counts[dim] = bank_counts.get(dim, 0) + 1

    payload = await _call(mcp, "run_test_battery", agent_id="agent-dim", responses={}, dimension="PRER-5")
    assert "error" not in payload
    session = payload["session"]
    assert len(session["responses"]) == bank_counts["PRER-5"]
    assert all(
        r["dimension"] == "PRER-5" for r in session["responses"]
    )
    # Fail-closed: empty responses → every item an error response, none fabricated.
    assert all(r["error"] for r in session["responses"])

    bad = await _call(
        mcp, "run_test_battery", agent_id="x", responses={}, dimension="PRER-99"
    )
    assert "error" in bad


async def test_battery_tool_save_semantics(server):
    config, mcp = server
    battery = await _call(mcp, "generate_test_battery")
    responses = {
        str(item["id"]): _response_for(item, 1.0) for item in battery["items"]
    }
    payload = await _call(
        mcp,
        "run_test_battery",
        agent_id="agent-nosave",
        responses=responses,
        save=False,
    )
    assert "error" not in payload
    assert not config.test_battery_path.exists() or not load_sessions(
        config.test_battery_path
    )
    await _call(
        mcp, "run_test_battery", agent_id="agent-save", responses=responses
    )
    assert [s.agent_id for s in load_sessions(config.test_battery_path)] == [
        "agent-save"
    ]


async def test_generate_battery_full_and_filtered_contract(server):
    _, mcp = server
    full = await _call(mcp, "generate_test_battery")
    assert full["total_items"] == len(full["items"]) == 34
    assert all(item["id"] and item["dimension"] for item in full["items"])

    filtered = await _call(mcp, "generate_test_battery", dimension="PRER-7")
    assert filtered["total_items"] == len(filtered["items"])
    assert all(item["dimension"] == "PRER-7" for item in filtered["items"])
    assert filtered["total_items"] < full["total_items"]

    bad = await _call(mcp, "generate_test_battery", dimension="PRER-42")
    assert "error" in bad


# ---------------------------------------------------------------------------
# update_norms / export_prers_report — persistence + formats
# ---------------------------------------------------------------------------


async def test_norms_update_persists_across_service_instances(tmp_path):
    config = _config(tmp_path)
    mcp1 = create_mcp_server(config=config, dashboard=DashboardService(config))
    await _call(mcp1, "update_norms", dimension="PRER-3", scores=[0.2, 0.4])
    # A fresh NormativeDatabase reads the same persisted samples.
    norms2 = NormativeDatabase(config.normative_db_path)
    summary = norms2.summary("PRER-3")
    assert summary["n_samples"] == 2
    assert summary["mean"] == pytest.approx(0.3)
    # And a second server instance sees them through the dashboard payload.
    mcp2 = create_mcp_server(config=config, dashboard=DashboardService(config))
    await _call(mcp2, "run_prers_assessment", agent_id="agent-after", system_state=_STATE)
    dash = await _call(mcp2, "get_prers_dashboard", agent_id="agent-after")
    assert dash["norms"]["PRER-3"]["n_samples"] == 2


async def test_export_json_roundtrip_matches_assessment(server):
    _, mcp = server
    prof = await _call(
        mcp, "run_prers_assessment", agent_id="agent-export", system_state=_STATE
    )
    rep = await _call(
        mcp, "export_prers_report", agent_id="agent-export", format="json"
    )
    assert rep["agent_id"] == "agent-export"
    assert rep["format"] == "json"
    record = json.loads(rep["content"])
    assert record["agent_id"] == prof["agent_id"]
    assert record["session_id"] == prof["session_id"]
    assert set(record["dimension_scores"]) == set(PRERS_DIMENSIONS)


async def test_export_unknown_agent_and_format_errors(server):
    _, mcp = server
    missing = await _call(mcp, "export_prers_report", agent_id="ghost")
    assert "error" in missing
    await _call(
        mcp, "run_prers_assessment", agent_id="agent-fmt", system_state=_STATE
    )
    bad_format = await _call(
        mcp, "export_prers_report", agent_id="agent-fmt", format="pdf"
    )
    assert "error" in bad_format


# ---------------------------------------------------------------------------
# health middleware + isolation
# ---------------------------------------------------------------------------


async def test_health_asgi_middleware_serves_health_and_delegates():
    seen: list[str] = []

    async def stub_app(scope, receive, send):
        seen.append(scope.get("path", ""))

    wrapped = HealthASGIMiddleware(stub_app)
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        sent.append(message)

    await wrapped({"type": "http", "path": "/health"}, receive, send)
    assert sent[0]["status"] == 200
    assert sent[0]["headers"][0] == (b"content-type", b"application/json")
    assert json.loads(sent[1]["body"]) == {
        "status": "healthy",
        "service": "prers-service",
    }
    assert seen == []  # /health never touches the MCP stack

    await wrapped({"type": "http", "path": "/mcp"}, receive, send)
    assert seen == ["/mcp"]  # everything else delegates untouched


async def test_servers_with_isolated_configs_do_not_share_state(tmp_path):
    config_a = _config(tmp_path / "a")
    config_b = _config(tmp_path / "b")
    mcp_a = create_mcp_server(config=config_a, dashboard=DashboardService(config_a))
    mcp_b = create_mcp_server(config=config_b, dashboard=DashboardService(config_b))

    prof = await _call(
        mcp_a, "run_prers_assessment", agent_id="agent-iso", system_state=_STATE
    )
    dash_b = await _call(mcp_b, "get_prers_dashboard", agent_id="agent-iso")
    assert dash_b["status"] == "no_assessment"
    assert not config_b.test_battery_path.exists() or not load_sessions(
        config_b.test_battery_path
    )
    # Server A still sees its own assessment.
    dash_a = await _call(mcp_a, "get_prers_dashboard", agent_id="agent-iso")
    assert dash_a["status"] == "ok"
    assert dash_a["latest"]["session_id"] == prof["session_id"]