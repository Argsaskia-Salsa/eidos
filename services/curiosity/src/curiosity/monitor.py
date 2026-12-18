#!/usr/bin/env python3
"""
Curiosity Monitor HTTP Server — serves debug UI and REST endpoints.
Proxies MCP calls to curiosity daemon (port 8790).
"""

import asyncio
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | curiosity-monitor | %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)


class CuriosityMonitorServer:
    """HTTP server for Curiosity daemon monitoring and debug UI.
    
    Proxies MCP calls to curiosity daemon on port 8790.
    """

    def __init__(self, port: int = 8791, mcp_url: str = "http://localhost:8790/mcp"):
        self.port = port
        self.mcp_url = mcp_url
        self.app = web.Application()
        self._mcp_session_id: str | None = None
        self._start_time = time.time()
        self._setup_routes()

    def _setup_routes(self) -> None:
        # REST API endpoints
        self.app.router.add_get("/health", self.handle_health)
        self.app.router.add_get("/api/status", self.handle_status)
        self.app.router.add_get("/api/buffers", self.handle_buffers)
        self.app.router.add_get("/api/hypotheses", self.handle_hypotheses)
        self.app.router.add_get("/api/drive", self.handle_drive)
        self.app.router.add_post("/api/mcp", self.handle_mcp_proxy)

        # LB-03: Prometheus /metrics + health endpoints (shared registry),
        # fail-soft: monitoring must never break the debug UI.
        try:
            from eidos_shared.mcp import add_metrics_routes

            add_metrics_routes(self.app, "curiosity-monitor")
        except Exception as _e:
            logger.warning("Could not attach metrics routes: %s", _e)

        # Serve debug UI
        debug_path = Path(__file__).parent / "debug"
        if debug_path.exists():
            @web.middleware
            async def no_cache_middleware(request, handler):
                if request.path.startswith("/debug/"):
                    response = await handler(request)
                    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                    response.headers['Pragma'] = 'no-cache'
                    response.headers['Expires'] = '0'
                    return response
                return await handler(request)

            self.app.middlewares.append(no_cache_middleware)
            self.app.router.add_static("/debug/", path=debug_path, name="debug")
            self.app.router.add_get("/debug", lambda r: web.HTTPFound("/debug/curiosity.html"))

        # Root redirect to debug UI
        async def root_redirect(request: web.Request) -> web.StreamResponse:
            raise web.HTTPFound("/debug/curiosity.html")
        self.app.router.add_get("/", root_redirect)

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({
            "status": "healthy",
            "service": "curiosity-monitor",
            "port": self.port,
            "mcp_url": self.mcp_url
        })

    async def _call_mcp(self, method: str, params: dict = None) -> dict:
        """Call MCP tool on curiosity daemon (port 8790)."""
        import httpx

        # Initialize MCP session if needed
        if not getattr(self, '_mcp_session_id', None):
            await self._initialize_session()

        # Call tool with retry on session expiration
        for attempt in range(2):  # Try once, then re-init and retry once
            async with httpx.AsyncClient(timeout=30.0) as client:
                headers: dict[str, str] = {
                    "Content-Type": "application/json",
                    "Mcp-Session-Id": self._mcp_session_id or ""
                }
                resp = await client.post(
                    self.mcp_url,
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": method, "arguments": params or {}}
                    },
                    headers=headers,
                    timeout=30.0
                )

                if resp.status_code == 200:
                    # Parse SSE response
                    text = resp.text
                    for line in text.strip().split('\n'):
                        if line.startswith('data: '):
                            data = json.loads(line[6:])
                            if 'result' in data:
                                result = data['result']
                                if 'structuredContent' in result:
                                    return result['structuredContent']
                                if 'content' in result:
                                    for c in result['content']:
                                        if c.get('type') == 'text':
                                            try:
                                                return json.loads(c['text'])
                                            except json.JSONDecodeError:
                                                return {"raw": c['text']}
                            if 'error' in data:
                                return {"error": data['error']}
                    return {"error": "No valid response"}

                # Session expired or invalid - re-initialize and retry once
                if resp.status_code in (401, 404) and attempt == 0:
                    logger.warning(f"MCP session expired (HTTP {resp.status_code}), re-initializing...")
                    self._mcp_session_id = None
                    await self._initialize_session()
                    continue

                return {"error": f"HTTP {resp.status_code}: {resp.text}"}

        return {"error": "Max retries exceeded"}

    async def _initialize_session(self) -> None:
        """Initialize MCP session with curiosity daemon."""
        import httpx

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                self.mcp_url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "curiosity-monitor", "version": "1.0"}
                    }
                },
                timeout=5.0
            )
            if resp.status_code == 200:
                self._mcp_session_id = resp.headers.get("mcp-session-id")
                if not self._mcp_session_id:
                    match = re.search(r'mcp-session-id[:\\s]*([a-f0-9]+)', resp.text)
                    if match:
                        self._mcp_session_id = match.group(1)
                logger.info(f"MCP session initialized: {self._mcp_session_id}")
            else:
                logger.error(f"Failed to initialize MCP session: HTTP {resp.status_code}")

    async def handle_status(self, request: web.Request) -> web.Response:
        try:
            result = await self._call_mcp("status")
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_buffers(self, request: web.Request) -> web.Response:
        try:
            result = await self._call_mcp("status")
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_hypotheses(self, request: web.Request) -> web.Response:
        try:
            result = await self._call_mcp("status")
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_drive(self, request: web.Request) -> web.Response:
        try:
            result = await self._call_mcp("status")
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_mcp_proxy(self, request: web.Request) -> web.Response:
        """Proxy MCP tool calls from UI to curiosity daemon."""
        try:
            data = await request.json()
            method = data.get("method")
            params = data.get("params", {})

            if not method:
                return web.json_response({"error": "method required"}, status=400)

            result = await self._call_mcp(method, params)
            return web.json_response(result)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def start(self) -> None:
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        logger.info(f"Curiosity Monitor HTTP server started on port {self.port}")
        logger.info(f"  Debug UI: http://localhost:{self.port}/debug/curiosity.html")
        logger.info(f"  Health:   http://localhost:{self.port}/health")
        logger.info(f"  API:      http://localhost:{self.port}/api/status")

    async def stop(self) -> None:
        pass


async def run_monitor_server(port: int = 8791, mcp_url: str = "http://localhost:8790/mcp") -> None:
    """Entry point for running the monitor server standalone."""
    server = CuriosityMonitorServer(port, mcp_url)
    await server.start()
    # Keep running
    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(run_monitor_server())
