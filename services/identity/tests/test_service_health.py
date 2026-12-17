"""Integration tests for service health checks.

These tests probe LIVE services on localhost. Tests that require an external
service are marked ``@pytest.mark.integration`` and skipped when the service
port is not accepting connections at collection time (audit 2026-12-17 §3.2:
hindsight :8888 ConnectError).
"""

import os
import socket
import subprocess

import pytest


def _service_port_open(port: int, host: str = "localhost", timeout: float = 0.5) -> bool:
    """True if something accepts TCP connections on host:port (collection-time probe)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


HINDSIGHT_PORT = int(os.environ.get("HINDSIGHT_HEALTH_PORT", "8888"))
IDENTITY_MONITOR_PORT = int(os.environ.get("IDENTITY_MONITOR_PORT", "8776"))

needs_hindsight = pytest.mark.skipif(
    not _service_port_open(HINDSIGHT_PORT),
    reason=f"hindsight service not running on :{HINDSIGHT_PORT}",
)
needs_identity_monitor = pytest.mark.skipif(
    not _service_port_open(IDENTITY_MONITOR_PORT),
    reason=f"identity-monitor service not running on :{IDENTITY_MONITOR_PORT}",
)


class TestSystemdServices:
    """Test that required systemd services are active."""

    @pytest.mark.parametrize("service", [
        "identity-monitor",
        "eidos-gateway",
        "future-letters",
        "curiosity-daemon",
        "curiosity-monitor",
    ])
    def test_required_service_active(self, service: str):
        """Test that required systemd service is active."""
        result = subprocess.run(
            ["systemctl", "--user", "is-active", service],
            capture_output=True,
            text=True,
            timeout=10
        )
        assert result.returncode == 0, f"Service {service} is not active: {result.stdout.strip()}"
        assert result.stdout.strip() == "active", f"Service {service} status: {result.stdout.strip()}"


class TestHTTPEndpoints:
    """Test that HTTP endpoints respond correctly."""

    @pytest.mark.integration
    @needs_identity_monitor
    @pytest.mark.asyncio
    async def test_identity_monitor_health(self):
        """Test identity-monitor /health endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8776/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("status") == "healthy"

    @pytest.mark.integration
    @needs_identity_monitor
    @pytest.mark.asyncio
    async def test_identity_monitor_api(self):
        """Test identity-monitor /api/identity endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8776/api/identity")
            assert resp.status_code == 200
            data = resp.json()
            assert "evolution_vector" in data
            assert "identity_anchors" in data

    @pytest.mark.asyncio
    async def test_eidos_gateway_health(self):
        """Test eidos-gateway /health endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8768/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("status") == "healthy"

    @pytest.mark.asyncio
    async def test_future_letters_mcp(self):
        """Test future-letters MCP initialize (SSE format)."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "http://localhost:8786/mcp",
                json={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
                headers={"Accept": "application/json, text/event-stream"}
            )
            assert resp.status_code == 200
            content = resp.text
            assert "event: message" in content or "jsonrpc" in content

    @pytest.mark.integration
    @needs_hindsight
    @pytest.mark.asyncio
    async def test_hindsight_health(self):
        """Test hindsight /health endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8888/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("status") == "healthy"

    @pytest.mark.integration
    @needs_hindsight
    @pytest.mark.asyncio
    async def test_hindsight_banks(self):
        """Test hindsight /v1/default/banks endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8888/v1/default/banks")
            assert resp.status_code == 200
            data = resp.json()
            assert "banks" in data
            assert len(data["banks"]) >= 1

    @pytest.mark.asyncio
    async def test_curiosity_daemon_mcp(self):
        """Test curiosity-daemon MCP initialize (SSE format)."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "http://localhost:8790/mcp",
                json={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
                headers={"Accept": "application/json, text/event-stream"}
            )
            assert resp.status_code == 200
            content = resp.text
            assert "event: message" in content or "jsonrpc" in content

    @pytest.mark.asyncio
    async def test_curiosity_monitor_health(self):
        """Test curiosity-monitor /health endpoint."""
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("http://localhost:8791/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("status") == "healthy"


class TestServiceIntegration:
    """Integration tests across services."""

    @pytest.mark.integration
    @needs_hindsight
    @pytest.mark.asyncio
    async def test_hindsight_recall(self):
        """Test hindsight recall works."""
        import httpx
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "http://localhost:8888/v1/default/banks/hermes/memories/recall",
                json={"query": "test", "limit": 5, "types": ["world"]}
            )
            assert resp.status_code == 200
            data = resp.json()
            assert "results" in data

    @pytest.mark.integration
    @needs_hindsight
    @pytest.mark.asyncio
    async def test_hindsight_retain(self):
        """Test hindsight retain works."""
        import httpx
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "http://localhost:8888/v1/default/banks/hermes/memories",
                json={
                    "items": [{
                        "content": "health_check_test",
                        "context": "integration_test",
                        "document_id": "health_check_001"
                    }],
                    "async": False
                }
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data.get("success") is True
            assert data.get("items_count") == 1

    @pytest.mark.asyncio
    async def test_identity_dream_cycle_tool(self):
        """Test identity-monitor dream cycle tool."""
        import httpx
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "http://localhost:8776/api/deliberate",
                json={
                    "directions": ["structure"],
                    "context": {"test": "health_check"}
                }
            )
            assert resp.status_code == 200
            data = resp.json()
            assert "consensus" in data
            assert "evolution_updates" in data
