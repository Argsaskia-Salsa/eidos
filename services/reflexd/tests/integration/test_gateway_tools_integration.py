import json
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import web
from reflexd.gateway_client import GatewayClient
from reflexd.registry import clear
from reflexd.server import handle_jsonrpc


@pytest.fixture(autouse=True)
def reset_state():
    clear()
    yield
    clear()


class TestGatewayToolsIntegration:
    """Integration tests for EffectGateway MCP tools via reflexd."""

    @pytest.fixture
    def mock_gateway_client(self):
        return AsyncMock(spec=GatewayClient)

    @pytest.fixture
    def session_id(self):
        return "test-session-id"

    def _make_request(self, tool_name: str, arguments: dict, session_id: str):
        request = Mock(spec=web.Request)
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "call", "arguments": {"tool": tool_name, "arguments": arguments}},
                "id": 1,
            }
        )
        request.headers = {"Mcp-Session-Id": session_id}
        return request

    @pytest.mark.asyncio
    async def test_move_head_angles_integration(self, mock_gateway_client, session_id):
        """Test move_head_angles tool through full MCP chain."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "move_head_angles",
            {"angles": {"yaw": 0.5, "pitch": 0.3, "roll": 0.1}},
            session_id,
        )

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_gateway_client.call.assert_called_once_with(
                "move_head_angles", {"angles": {"yaw": 0.5, "pitch": 0.3, "roll": 0.1}}
            )

    @pytest.mark.asyncio
    async def test_set_face_integration(self, mock_gateway_client, session_id):
        """Test set_face tool through full MCP chain."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_face",
            {"avatar": "happy", "intensity": 0.8},
            session_id,
        )

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_gateway_client.call.assert_called_once_with(
                "set_face", {"avatar": "happy", "intensity": 0.8}
            )

    @pytest.mark.asyncio
    async def test_set_led_pattern_integration(self, mock_gateway_client, session_id):
        """Test set_led_pattern tool through full MCP chain."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_led_pattern",
            {"pattern": "pulse", "color": "#FF0000", "duration": 2.0},
            session_id,
        )

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_gateway_client.call.assert_called_once_with(
                "set_led_pattern",
                {"pattern": "pulse", "color": "#FF0000", "duration": 2.0},
            )

    @pytest.mark.asyncio
    async def test_speak_integration(self, mock_gateway_client, session_id):
        """Test speak tool through full MCP chain."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "speak",
            {"text": "Hello world", "voice": "default"},
            session_id,
        )

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_gateway_client.call.assert_called_once_with(
                "speak", {"text": "Hello world", "voice": "default"}
            )

    @pytest.mark.asyncio
    async def test_get_robot_state_integration(self, mock_gateway_client, session_id):
        """Test get_robot_state tool through full MCP chain."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        request = self._make_request("get_robot_state", {}, session_id)

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_gateway_client.call.assert_called_once_with("get_robot_state", {})

    @pytest.mark.asyncio
    async def test_multiple_tools_sequence(self, mock_gateway_client, session_id):
        """Test calling multiple tools in sequence."""
        mock_gateway_client.call.return_value = {"status": "ok"}

        tools_and_args = [
            ("move_head_angles", {"angles": {"yaw": 0.1, "pitch": 0.2}}),
            ("set_face", {"avatar": "thinking"}),
            ("set_led_pattern", {"pattern": "breathe", "color": "#00FF00"}),
            ("speak", {"text": "Processing complete"}),
        ]

        with (
            patch("reflexd.server.get_gateway_client", return_value=mock_gateway_client),
            patch("reflexd.server._get_session", return_value={"created": 0, "data": {}}),
        ):
            for tool_name, args in tools_and_args:
                request = self._make_request(tool_name, args, session_id)
                resp = await handle_jsonrpc(request)
                assert resp.status == 200
                data = json.loads(resp.text)
                assert data["result"]["status"] == "ok"

        assert mock_gateway_client.call.call_count == len(tools_and_args)
        for i, (tool_name, args) in enumerate(tools_and_args):
            call_args = mock_gateway_client.call.call_args_list[i]
            assert call_args[0][0] == tool_name
            assert call_args[0][1] == args