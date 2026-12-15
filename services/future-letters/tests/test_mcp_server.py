"""Tests for Future-Letters MCP Server.

Rewritten against the actual mcp_server API (post 8ba6a7d refactor):
tools are schedule / get_due_deliveries / deliver_now / compact_notes,
plus the aiohttp app (create_app) exposing /health, /ready, /live, /metrics.
The legacy health_check / pre_session_check / deliver / compact_notes_tool
tools no longer exist.
"""

from datetime import UTC, datetime, timedelta

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from future_letters.config import FutureLettersConfig
from future_letters.notes import _rebuild_notes_content, parse_letters, write_notes
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    """Import mcp_server with isolated config/scheduler/pipeline (tmp paths).

    The module creates config + scheduler at import time against real home
    paths; every test gets function-scoped replacements so nothing touches
    the real notes.md, session_context or metrics files.
    """
    import future_letters.mcp_server as ms

    cfg = FutureLettersConfig(
        notes_path=tmp_path / "notes.md",
        session_context_dir=tmp_path / "session_context",
        metrics_enabled=False,
        metrics_path=tmp_path / "metrics.jsonl",
    )
    monkeypatch.setattr(ms, "config", cfg)
    monkeypatch.setattr(ms, "scheduler", create_teleological_scheduler(cfg))
    monkeypatch.setattr(ms, "pipeline", None)
    return ms


def _spec_dict(goal_id: str = "goal-1", letter_type: str = "verification_report",
               priority: str = "HIGH", trigger_hash: str = "abc123") -> dict:
    return {
        "id": goal_id,
        "letter_type": letter_type,
        "description": "Test goal",
        "motive": "test",
        "priority": priority,
        "valence": "growth",
        "prers_dimensions": ["PRER-2"],
        "estimated_effort": 1.0,
        "success_criteria": "Test",
        "source": "test",
        "trigger_hash": trigger_hash,
    }


# --------------------------------------------------------------------------
# Module surface
# --------------------------------------------------------------------------

def test_module_exports_expected_tools():
    """The post-refactor module exposes exactly the current tool set."""
    import future_letters.mcp_server as ms

    for name in ("schedule", "get_due_deliveries", "deliver_now",
                 "compact_notes", "create_app", "main"):
        assert callable(getattr(ms, name, None)), f"missing tool: {name}"

    # Legacy pre-refactor tools must NOT come back
    for removed in ("health_check", "pre_session_check", "compact_notes_tool", "deliver"):
        assert not hasattr(ms, removed), f"stale tool re-appeared: {removed}"


def test_create_app_returns_aiohttp_app(mcp):
    app = mcp.create_app()
    assert isinstance(app, web.Application)


# --------------------------------------------------------------------------
# Health endpoints (8ba6a7d)
# --------------------------------------------------------------------------

async def test_health_ready_live_endpoints(mcp):
    app = mcp.create_app()
    async with TestClient(TestServer(app)) as client:
        for path, expected_status in (("/health", "healthy"),
                                      ("/ready", "ready"),
                                      ("/live", "alive")):
            resp = await client.get(path)
            assert resp.status == 200, path
            data = await resp.json()
            assert data["status"] == expected_status
            assert data["service"] == "future-letters"
            assert "timestamp" in data


async def test_metrics_endpoint(mcp):
    app = mcp.create_app()
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/metrics")
        assert resp.status == 200
        assert "text/plain" in resp.headers.get("Content-Type", "")


# --------------------------------------------------------------------------
# schedule / get_due_deliveries
# --------------------------------------------------------------------------

async def test_schedule_tool(mcp):
    now = datetime.now(UTC).isoformat()
    result = await mcp.schedule(goal_specs=[_spec_dict()], now=now)

    assert isinstance(result, list)
    assert len(result) == 1
    assert result[0]["goal_spec_id"] == "goal-1"
    assert result[0]["letter_type"] == "verification_report"
    assert result[0]["priority"] == "HIGH"
    assert "delivery_time" in result[0]
    assert "slot" in result[0]
    assert result[0]["trigger_hash"] == "abc123"

    # Persisted to the isolated session_context dir
    assert (mcp.config.session_context_dir / "scheduled_deliveries.json").exists()


async def test_get_due_deliveries_empty(mcp):
    now = datetime.now(UTC).isoformat()
    result = await mcp.get_due_deliveries(now=now)
    assert result == []


async def test_get_due_deliveries_after_schedule(mcp):
    now_dt = datetime.now(UTC)
    now = now_dt.isoformat()
    await mcp.schedule(goal_specs=[_spec_dict()], now=now)

    # HIGH priority -> delivery_time = now + 5min, inside the 30min window
    due = await mcp.get_due_deliveries(now=now)
    assert len(due) == 1
    assert due[0]["goal_spec_id"] == "goal-1"
    assert due[0]["letter_type"] == "verification_report"


# --------------------------------------------------------------------------
# deliver_now (end-to-end through the real DeliveryPipeline)
# --------------------------------------------------------------------------

async def test_deliver_now_end_to_end(mcp, recording_goal_generator,
                                      template_content_generator, monkeypatch):
    """deliver_now: spec -> DeliveryDecision -> pipeline.run -> result.

    Uses the REAL pipeline, notes writer, scheduler and a REAL
    AutonomousGoalGenerator (recording subclass); only the LLM content
    generator is swapped for the hermetic template generator.
    """
    import future_letters.pipeline as pipeline_mod

    monkeypatch.setattr(mcp, "create_goal_generator", lambda: recording_goal_generator)
    # GenerateContentStep binds its default at construction time; patch the
    # module attribute BEFORE the lazy pipeline is built.
    monkeypatch.setattr(pipeline_mod, "generate_letter_content_llm",
                        template_content_generator)

    result = await mcp.deliver_now(goal_specs=[_spec_dict(goal_id="goal-dn-1")])

    assert isinstance(result, list)
    assert len(result) == 1
    entry = result[0]
    assert entry["goal_spec_id"] == "goal-dn-1"
    assert entry["delivered"] is True
    assert entry["error"] is None
    assert entry["letter_type"] == "verification_report"
    assert entry["letter_id"]

    # Goal was created from the spec and transitioned to DELIVERED
    assert len(recording_goal_generator.created_goals) == 1
    goal = recording_goal_generator.created_goals[0]
    assert (goal.id, "DELIVERED") in recording_goal_generator.state_updates

    # Letter written to the isolated notes.md
    parsed = parse_letters(config=mcp.config)
    assert len(parsed) == 1
    assert parsed[0]["letter_id"] == entry["letter_id"]
    assert parsed[0]["letter_type"] == "verification_report"
    assert parsed[0]["state"] == "DELIVERED"

    # Scheduler recorded the delivery
    assert mcp.scheduler.get_metrics_summary()["delivery_count"] == 1


async def test_deliver_now_multiple_specs(mcp, recording_goal_generator,
                                          template_content_generator, monkeypatch):
    import future_letters.pipeline as pipeline_mod

    monkeypatch.setattr(mcp, "create_goal_generator", lambda: recording_goal_generator)
    monkeypatch.setattr(pipeline_mod, "generate_letter_content_llm",
                        template_content_generator)

    specs = [
        _spec_dict(goal_id="goal-a", letter_type="verification_report"),
        _spec_dict(goal_id="goal-b", letter_type="meaning_sharing", priority="MEDIUM"),
    ]
    result = await mcp.deliver_now(goal_specs=specs)

    assert len(result) == 2
    assert all(r["delivered"] for r in result)
    assert {r["goal_spec_id"] for r in result} == {"goal-a", "goal-b"}
    assert len(recording_goal_generator.created_goals) == 2
    assert mcp.scheduler.get_metrics_summary()["delivery_count"] == 2


async def test_deliver_now_pipeline_wired_with_goal_generator(mcp, monkeypatch):
    """_get_pipeline must pass a goal_generator (Phase 3.7 precedent)."""
    from conftest import RecordingGoalGenerator

    created = []
    monkeypatch.setattr(
        mcp, "create_goal_generator",
        lambda: (created.append(True), RecordingGoalGenerator())[1],
    )
    pipe = mcp._get_pipeline()
    assert created == [True]
    assert any(step.goal_generator is not None for step in pipe.steps
               if hasattr(step, "goal_generator"))


# --------------------------------------------------------------------------
# compact_notes
# --------------------------------------------------------------------------

async def test_compact_notes_tool(mcp):
    """Old DELIVERED letters are removed; PENDING letters are kept."""
    old_iso = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    new_iso = datetime.now(UTC).isoformat()

    old_letter = {
        "letter_id": "old-1",
        "state": "DELIVERED",
        "letter_type": "verification_report",
        "created": old_iso,
        "title": "Old Letter",
        "content": "Ancient delivered content.",
    }
    pending_letter = {
        "letter_id": "new-1",
        "state": "PENDING",
        "letter_type": "verification_report",
        "created": new_iso,
        "title": "Pending Letter",
        "content": "Active pending content.",
    }

    content = _rebuild_notes_content([old_letter, pending_letter])
    write_notes(mcp.config, content)

    result = await mcp.compact_notes()

    assert "compacted" in result
    ids = {letter["letter_id"] for letter in parse_letters(config=mcp.config)}
    assert "old-1" not in ids  # > compact_max_age_days (30), non-pending
    assert "new-1" in ids      # PENDING letters are never compacted


async def test_compact_notes_tool_empty(mcp):
    """No notes.md yet -> compaction is a no-op, not an error."""
    result = await mcp.compact_notes()
    assert "compacted" in result
