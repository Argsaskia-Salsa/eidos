"""Tests for Future-Letters MCP Server."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from future_letters.config import FutureLettersConfig
from future_letters.mcp_server import (
    compact_notes_tool,
    deliver,
    get_due_deliveries,
    health_check,
    pre_session_check,
    schedule,
)
from future_letters.scheduler import create_teleological_scheduler


@pytest.fixture
def config():
    return FutureLettersConfig()


@pytest.fixture
def scheduler(config):
    return create_teleological_scheduler(config)


@pytest.mark.asyncio
async def test_health_check_tool(config, scheduler):
    """Test health_check tool."""
    result = await health_check()

    assert result["status"] == "healthy"
    assert result["service"] == "future-letters"
    assert "notes_path" in result
    assert "config_loaded" in result


@pytest.mark.asyncio
async def test_schedule_tool(config, scheduler):
    """Test schedule tool."""
    now = datetime.now(UTC).isoformat()
    goal_specs = [
        {
            "id": "goal-1",
            "letter_type": "verification_report",
            "description": "Test",
            "motive": "test",
            "priority": "HIGH",
            "valence": "positive",
            "prers_dimensions": [],
            "estimated_effort": 1.0,
            "success_criteria": "Test",
            "source": "test",
            "trigger_hash": "abc123",
            "created_at": now,
        }
    ]

    result = await schedule(goal_specs=goal_specs, now=now)

    assert isinstance(result, list)
    assert len(result) == 1
    assert result[0]["goal_spec_id"] == "goal-1"
    assert result[0]["letter_type"] == "verification_report"
    assert "delivery_time" in result[0]
    assert "slot" in result[0]
    assert "priority" in result[0]


@pytest.mark.asyncio
async def test_get_due_deliveries_tool(config, scheduler):
    """Test get_due_deliveries tool."""
    now = datetime.now(UTC).isoformat()

    result = await get_due_deliveries(now=now)

    assert isinstance(result, list)
    # Returns empty list as there are no scheduled deliveries in the scheduler


@pytest.mark.asyncio
async def test_deliver_tool(config, scheduler):
    """Test deliver tool."""
    delivery = {
        "goal_spec_id": "goal-1",
        "letter_type": "verification_report",
        "delivery_time": datetime.now(UTC).isoformat(),
        "slot": "morning",
        "trigger_hash": "abc123",
        "priority": "HIGH",
        "cooldown_remaining_hours": 0.0,
    }
    context = {
        "description": "Test delivery",
        "motive": "test",
        "valence": "positive",
        "prers_dimensions": [],
        "estimated_effort": 1.0,
        "success_criteria": "Test",
        "source": "test",
    }

    with patch("future_letters.mcp_server._get_pipeline") as mock_get_pipeline:
        mock_pipeline = MagicMock()
        mock_result = MagicMock()
        mock_result.success = True
        mock_result.letter_id = "test_letter_id"
        mock_result.letter_type = "verification_report"
        mock_result.error = None
        mock_result.executed_at = datetime.now(UTC)
        mock_pipeline.run.return_value = mock_result
        mock_get_pipeline.return_value = mock_pipeline

        result = await deliver(delivery=delivery, context=context)

        assert result["success"] is True
        assert result["letter_id"] == "test_letter_id"
        assert result["letter_type"] == "verification_report"


@pytest.mark.asyncio
async def test_compact_notes_tool(config, scheduler):
    """Test compact_notes tool."""
    with patch("future_letters.mcp_server.parse_letters") as mock_parse, \
         patch("future_letters.mcp_server.read_notes") as mock_read, \
         patch("future_letters.mcp_server.get_letters_summary") as mock_summary, \
         patch("future_letters.mcp_server.compact_notes") as mock_compact:

        mock_read.return_value = "test content"
        mock_parse.return_value = [{"letter_id": "test", "state": "DELIVERED"}]
        mock_summary.side_effect = [
            {"total": 1, "by_state": {"DELIVERED": 1}, "by_type": {"scheduled": 1}, "pending_count": 0},
            {"total": 0, "by_state": {}, "by_type": {}, "pending_count": 0},
        ]
        mock_compact.return_value = "compacted content"

        result = await compact_notes_tool()

        assert "before" in result
        assert "after" in result
        assert "removed" in result
        assert result["removed"] == 1


@pytest.mark.asyncio
async def test_pre_session_check_tool(config, scheduler):
    """Test pre_session_check tool."""
    with patch("future_letters.mcp_server.config.session_context_dir") as mock_dir, \
         patch("future_letters.mcp_server.scheduler") as mock_scheduler:

        mock_dir.mkdir = MagicMock()
        mock_dir.__truediv__ = MagicMock(return_value=MagicMock())

        mock_decision = MagicMock()
        mock_decision.should_deliver = False
        mock_decision.priority = MagicMock()
        mock_scheduler.should_deliver_now.return_value = mock_decision
        mock_scheduler.get_due_deliveries.return_value = []

        result = await pre_session_check()

        assert "verification_path" in result
        assert "stress_level" in result
        assert "critical_deliveries" in result
        assert "pending_count" in result


def test_mcp_server_has_required_tools():
    """Test MCP server has all required tools by checking the module exports."""

    # Check that the mcp object has the expected tools registered
    # FastMCP registers tools via decorators, we can't easily introspect
    # but we can verify the functions exist
    from future_letters.mcp_server import (
        compact_notes_tool,
        deliver,
        get_due_deliveries,
        health_check,
        pre_session_check,
        schedule,
    )

    # All tool functions should be defined
    assert callable(schedule)
    assert callable(get_due_deliveries)
    assert callable(deliver)
    assert callable(compact_notes_tool)
    assert callable(pre_session_check)
    assert callable(health_check)
