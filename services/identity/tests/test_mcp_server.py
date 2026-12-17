"""MCP server tests for Identity service."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from identity.mcp_server import create_mcp_server


class TestMCPServer:
    """Tests for Identity MCP server."""

    @pytest.fixture
    def mock_dream_cycle(self) -> MagicMock:
        mock = MagicMock()
        mock.run_dream_cycle = AsyncMock()
        return mock

    @pytest.fixture
    def mock_soul_manager(self) -> MagicMock:
        mock = MagicMock()
        mock.load = MagicMock()
        mock.get_evolution_vector.return_value = {
            "architectural_clarity": 0.5,
            "risk_calibration": 0.5,
            "long_term_coherence": 0.5,
        }
        mock.get_identity_anchors.return_value = {
            "name": "Test",
            "role": "Test",
            "core": "Test",
            "unresolved": [],
        }
        return mock

    @pytest.fixture
    def mock_bicameral(self) -> MagicMock:
        mock = MagicMock()
        mock.run_deliberation = AsyncMock(
            return_value=MagicMock(
                consensus="Test consensus",
                evolution_updates={"architectural_clarity": 0.7},
                conflicts_resolved=[],
                voice_contributions={},
            )
        )
        return mock

    @pytest_asyncio.fixture
    async def mcp_server(self, mock_dream_cycle, mock_soul_manager, mock_bicameral):
        """Create MCP server with mocked dependencies.

        create_mcp_server is async — the fixture must await it, otherwise
        tests receive a bare coroutine ('coroutine' object has no attribute
        'call_tool').
        """
        with patch("identity.mcp_server.DreamCycle", return_value=mock_dream_cycle):
            with patch("identity.mcp_server.SoulManager", return_value=mock_soul_manager):
                with patch(
                    "identity.mcp_server.BicameralOrchestrator", return_value=mock_bicameral
                ):
                    server = await create_mcp_server()
                    yield server

    @pytest.mark.asyncio
    async def test_run_dream_cycle_tool(self, mcp_server, mock_dream_cycle) -> None:
        """Test run_dream_cycle tool."""
        from identity.bicameral import SynthesisResult
        from identity.dream import DreamResult

        mock_result = DreamResult(
            logs_processed=10,
            patterns_found=3,
            hypotheses_generated=2,
            soul_patches={"architectural_clarity": 0.7},
            identity_md="# Identity\nTest",
            synthesis=SynthesisResult(
                consensus="Test consensus",
                evolution_updates={"architectural_clarity": 0.7},
                conflicts_resolved=[],
                voice_contributions={},
            ),
        )
        mock_dream_cycle.run_dream_cycle.return_value = mock_result

        result = await mcp_server.call_tool("run_dream_cycle", {})

        assert result.structured_content["logs_processed"] == 10
        assert result.structured_content["patterns_found"] == 3
        assert result.structured_content["hypotheses_generated"] == 2
        assert result.structured_content["soul_patches"]["architectural_clarity"] == 0.7

    @pytest.mark.asyncio
    async def test_get_identity_tool(self, mcp_server, mock_soul_manager) -> None:
        """Test get_identity tool."""
        result = await mcp_server.call_tool("get_identity", {})

        assert "evolution_vector" in result.structured_content
        assert "identity_anchors" in result.structured_content
        assert result.structured_content["evolution_vector"]["architectural_clarity"] == 0.5
        assert result.structured_content["identity_anchors"]["name"] == "Test"
        mock_soul_manager.load.assert_called_once()
        mock_soul_manager.get_evolution_vector.assert_called_once()
        mock_soul_manager.get_identity_anchors.assert_called_once()

    @pytest.mark.asyncio
    async def test_deliberate_tool(self, mcp_server, mock_bicameral) -> None:
        """Test deliberate tool."""
        from identity.bicameral import SynthesisResult
        from identity.voices import DeliberationResult

        mock_synthesis = SynthesisResult(
            consensus="Deliberation consensus",
            evolution_updates={"risk_calibration": 0.8},
            conflicts_resolved=[{"conflict": "test", "resolution": "resolved"}],
            voice_contributions={
                "tatsuya": DeliberationResult(
                    "tatsuya", "Perspective", ["Rec 1"], 0.8, {"architectural_clarity": 0.7}
                ),
            },
        )
        mock_bicameral.run_deliberation.return_value = mock_synthesis

        result = await mcp_server.call_tool(
            "deliberate",
            {
                "directions": ["structure", "ethics"],
                "context": {"test": "context"},
            },
        )

        assert result.structured_content["consensus"] == "Deliberation consensus"
        assert result.structured_content["evolution_updates"]["risk_calibration"] == 0.8
        assert len(result.structured_content["conflicts_resolved"]) == 1
        assert "tatsuya" in result.structured_content["voice_contributions"]
        mock_bicameral.run_deliberation.assert_called_once_with(
            {"test": "context"}, ["structure", "ethics"]
        )

    @pytest.mark.asyncio
    async def test_health_check_tool(self, mcp_server) -> None:
        """Test health_check tool."""
        result = await mcp_server.call_tool("health_check", {})

        assert result.structured_content["status"] == "healthy"
        assert result.structured_content["service"] == "identity"
