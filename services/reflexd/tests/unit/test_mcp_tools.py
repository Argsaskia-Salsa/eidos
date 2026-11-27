import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web
from reflexd.gateway_client import GatewayClient
from reflexd.registry import clear, on_event
from reflexd.server import _create_session, _running, handle_jsonrpc


@pytest.fixture(autouse=True)
def reset_state():
    clear()
    _running.clear()
    yield
    clear()
    _running.clear()


class TestMCPTools:
    @pytest.mark.asyncio
    async def test_cancel_reflex_tool_success(self):
        mock_client = AsyncMock(spec=GatewayClient)

        cancelled = False

        async def handler(data):
            nonlocal cancelled
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled = True
                raise

        on_event("test_event")(handler)

        request = MagicMock(spec=web.Request)
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {
                    "name": "cancel_reflex",
                    "arguments": {"name": "test_event"},
                },
                "id": 1,
            }
        )
        session_id = await _create_session()
        request.headers = {"Mcp-Session-Id": session_id}

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            task = asyncio.create_task(handle_inject_event("test_event", {}))
            await asyncio.sleep(0.01)

            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            assert data["result"]["cancelled"] is True

            try:
                await task
            except Exception:  # noqa: BLE001,S110 - ignore cleanup errors in test
                pass

    @pytest.mark.asyncio
    async def test_cancel_reflex_tool_not_found(self):
        mock_client = AsyncMock(spec=GatewayClient)

        request = MagicMock(spec=web.Request)
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {
                    "name": "cancel_reflex",
                    "arguments": {"name": "nonexistent"},
                },
                "id": 1,
            }
        )
        session_id = await _create_session()
        request.headers = {"Mcp-Session-Id": session_id}

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            assert data["result"]["cancelled"] is False

    @pytest.mark.asyncio
    async def test_cancel_reflex_tool_missing_name(self):
        mock_client = AsyncMock(spec=GatewayClient)

        request = MagicMock(spec=web.Request)
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "cancel_reflex", "arguments": {}},
                "id": 1,
            }
        )
        session_id = await _create_session()
        request.headers = {"Mcp-Session-Id": session_id}

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 400
            data = json.loads(resp.text)
            assert data["error"]["code"] == -32602
            assert "Missing reflex name" in data["error"]["message"]

    @pytest.mark.asyncio
    async def test_list_running_reflexes_tool(self):
        mock_client = AsyncMock(spec=GatewayClient)

        async def handler1(data):
            await asyncio.sleep(10)

        async def handler2(data):
            await asyncio.sleep(10)

        on_event("event1")(handler1)
        on_event("event2")(handler2)

        request = MagicMock(spec=web.Request)
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "list_running_reflexes", "arguments": {}},
                "id": 1,
            }
        )
        session_id = await _create_session()
        request.headers = {"Mcp-Session-Id": session_id}

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            task1 = asyncio.create_task(handle_inject_event("event1", {}))
            task2 = asyncio.create_task(handle_inject_event("event2", {}))
            await asyncio.sleep(0.01)

            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert set(data["result"]["running"]) == {"event1", "event2"}

            for task in [task1, task2]:
                try:
                    await task
                except Exception:  # noqa: BLE001,S110 - ignore cleanup errors in test
                    pass


class TestGatewayTools:
    """Tests for the new EffectGateway MCP tools."""

    @pytest.fixture
    def mock_client(self):
        return AsyncMock(spec=GatewayClient)

    @pytest.fixture
    def session_id(self):
        return "test-session-id"

    def _make_request(self, tool_name: str, arguments: dict, session_id: str):
        request = MagicMock(spec=web.Request)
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
    async def test_move_head_angles_tool_valid(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "move_head_angles",
            {"angles": {"yaw": 0.5, "pitch": 0.3, "roll": 0.1}},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "move_head_angles", {"angles": {"yaw": 0.5, "pitch": 0.3, "roll": 0.1}}
            )

    @pytest.mark.asyncio
    async def test_move_head_angles_tool_invalid_yaw(self, mock_client, session_id):
        request = self._make_request(
            "move_head_angles",
            {"angles": {"yaw": 4.0, "pitch": 0.3}},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            # JSON-RPC returns 200 with error in body for validation errors
            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["error"]["code"] == -32602

    @pytest.mark.asyncio
    async def test_set_face_tool_valid(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_face",
            {"avatar": "happy", "intensity": 0.8},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "set_face", {"avatar": "happy", "intensity": 0.8}
            )

    @pytest.mark.asyncio
    async def test_set_face_tool_default_intensity(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_face",
            {"avatar": "neutral"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "set_face", {"avatar": "neutral"}
            )

    @pytest.mark.asyncio
    async def test_set_face_tool_invalid_avatar(self, mock_client, session_id):
        request = self._make_request(
            "set_face",
            {"avatar": "invalid_avatar"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            # JSON-RPC returns 200 with error in body for validation errors
            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["error"]["code"] == -32602

    @pytest.mark.asyncio
    async def test_set_led_pattern_tool_valid(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_led_pattern",
            {"pattern": "pulse", "color": "#FF0000", "duration": 2.0},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "set_led_pattern",
                {"pattern": "pulse", "color": "#FF0000", "duration": 2.0},
            )

    @pytest.mark.asyncio
    async def test_set_led_pattern_tool_default_duration(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "set_led_pattern",
            {"pattern": "solid", "color": "#00FF00"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "set_led_pattern", {"pattern": "solid", "color": "#00FF00"}
            )

    @pytest.mark.asyncio
    async def test_set_led_pattern_tool_invalid_pattern(self, mock_client, session_id):
        request = self._make_request(
            "set_led_pattern",
            {"pattern": "invalid", "color": "#FF0000"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            # JSON-RPC returns 200 with error in body for validation errors
            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["error"]["code"] == -32602

    @pytest.mark.asyncio
    async def test_speak_tool_valid(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "speak",
            {"text": "Hello world", "voice": "default"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "speak", {"text": "Hello world", "voice": "default"}
            )

    @pytest.mark.asyncio
    async def test_speak_tool_default_voice(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request(
            "speak",
            {"text": "Hello world"},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with(
                "speak", {"text": "Hello world"}
            )

    @pytest.mark.asyncio
    async def test_speak_tool_missing_text(self, mock_client, session_id):
        request = self._make_request(
            "speak",
            {},
            session_id,
        )

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            # JSON-RPC returns 200 with error in body for validation errors
            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["error"]["code"] == -32602

    @pytest.mark.asyncio
    async def test_get_robot_state_tool_valid(self, mock_client, session_id):
        mock_client.call.return_value = {"status": "ok"}

        request = self._make_request("get_robot_state", {}, session_id)

        with patch("reflexd.server.get_gateway_client", return_value=mock_client), patch(
            "reflexd.server._get_session", return_value={"created": 0, "data": {}}
        ):
            resp = await handle_jsonrpc(request)

            assert resp.status == 200
            data = json.loads(resp.text)
            assert data["result"]["status"] == "ok"
            mock_client.call.assert_called_once_with("get_robot_state", {})


# Import handle_inject_event for the tests above
from reflexd.server import handle_inject_event