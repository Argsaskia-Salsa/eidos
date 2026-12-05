"""SSE Event Channel Server"""
import asyncio
import json
import logging
from aiohttp import web
from aiohttp.web_response import StreamResponse
from typing import Dict, Set

from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware
from .config import config

logger = logging.getLogger(__name__)

# SSE clients
_sse_clients: Set[StreamResponse] = set()

async def broadcast_event(event_type: str, payload: dict):
    """Broadcast event to all connected SSE clients."""
    if not _sse_clients:
        return
    
    event = {
        "type": "event",
        "event_type": event_type,
        "payload": payload,
        "meta": {"ts": __import__('time').time()}
    }
    
    for ws in list(_sse_clients):
        try:
            await ws.write(f"event: {event_type}\ndata: {json.dumps(payload)}\n\n".encode())
        except Exception:
            _sse_clients.discard(ws)

async def sse_handler(request):
    """SSE endpoint for event streaming"""
    response = StreamResponse(
        status=200,
        reason='OK',
        headers={
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
        }
    )
    await response.prepare(request)
    
    _sse_clients.add(response)
    try:
        await response.write(f"event: connected\ndata: {json.dumps({'status': 'connected'})}\n\n".encode())
        async for _ in request.content:
            pass  # Keep connection alive
    except Exception as e:
        logger.error(f"SSE client error: {e}")
    finally:
        _sse_clients.discard(response)
    return response

async def health_check(request):
    return web.json_response({"status": "healthy", "service": "agent-channel", "port": config.port})

async def create_app():
    app = web.Application(
        middlewares=[create_metrics_middleware("agent-channel")]
    )
    app.router.add_get("/health", health_check)
    app.router.add_get("/events/stream", sse_handler)
    # Add metrics routes
    add_metrics_routes(app, "agent-channel")
    return app

async def main():
    logging.basicConfig(level=logging.INFO)
    app = await create_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, config.host, config.port)
    await site.start()
    logger.info(f"Agent Channel started on port {config.port}")
    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
