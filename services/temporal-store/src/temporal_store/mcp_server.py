"""MCP Server for Temporal Store Service.

Tools:
- store_fact: Store a temporal fact
- query_facts: Query temporal facts
- reconcile: Run reconciliation
- health_check: Health check endpoint
- store_stress: Persist one per-tick stress_history row (Phase 8C-2)
- query_stress_trend: Query stress_history trend rows (Phase 8C-2)
- prune_stress_history: Prune stress_history rows older than retention (Phase 8C-2)
"""

import logging
import os
import time
from typing import Any

from fastmcp import FastMCP
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from .config import TemporalStoreConfig
from .store import TemporalStore

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global store instance
_store: TemporalStore | None = None
_config: TemporalStoreConfig | None = None

# Event types for monitoring
EVENT_TYPES = [
    "store_fact",
    "query_facts",
    "reconcile",
    "health_check",
    "store_stress",
    "query_stress_trend",
    "prune_stress_history",
    "fact_stored",
    "facts_queried",
    "reconciliation_complete",
    "reconciliation_error",
]

# WebSocket clients for event streaming
_ws_clients: set[WebSocket] = set()


async def _broadcast_event(event_type: str, payload: dict, meta: dict | None = None):
    """Broadcast event to all connected WebSocket clients."""
    if not _ws_clients:
        return

    event = {
        "type": "event",
        "event_type": event_type,
        "payload": payload,
        "meta": meta or {"ts": time.time()}
    }

    for ws in list(_ws_clients):
        try:
            await ws.send_json(event)
        except Exception:
            _ws_clients.discard(ws)


def initialize_services(config: TemporalStoreConfig | None = None) -> None:
    """Initialize all service components."""
    global _store, _config
    _config = config or TemporalStoreConfig()
    _store = TemporalStore(_config.db_path)
    logger.info("Temporal Store services initialized")


mcp = FastMCP("temporal-store")


@mcp.tool()
async def store_fact(
    content: str,
    tags: list[str] | None = None,
    source: str = "user",
    occurred_at: str | None = None,
) -> dict[str, Any]:
    """Store a temporal fact."""
    if _store is None:
        initialize_services()
    assert _store is not None

    from datetime import UTC, datetime
    occurred = datetime.fromisoformat(occurred_at) if occurred_at else datetime.now(UTC)
    fact_id = _store.write_fact(content=content, occurred_at=occurred, tags=tags or [], source=source)
    response = {"fact_id": fact_id, "status": "stored"}

    # Broadcast event
    await _broadcast_event("store_fact", {"content_length": len(content), "tags": tags, "fact_id": fact_id})

    return response


@mcp.tool()
async def query_facts(
    query: str,
    limit: int = 10,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Query temporal facts."""
    if _store is None:
        initialize_services()
    assert _store is not None

    # Use query string as simple text search - for now just get recent facts
    results = _store.query(limit=limit)
    response = {"results": results, "count": len(results)}

    # Broadcast event
    await _broadcast_event("query_facts", {"query_length": len(query), "limit": limit, "results_count": len(results)})

    return response


@mcp.tool()
async def reconcile() -> dict[str, Any]:
    """Run reconciliation."""
    if _store is None:
        initialize_services()
    assert _store is not None

    report = await _store.reconcile()
    response = {
        "matched": report.matched,
        "unmatched": report.unmatched,
        "errors": report.errors,
    }

    # Broadcast event
    await _broadcast_event("reconcile", {"matched": report.matched, "unmatched": report.unmatched, "errors": len(report.errors)})

    return response


@mcp.tool()
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    response = {"status": "healthy", "service": "temporal-store"}
    # Broadcast event
    await _broadcast_event("health_check", response)
    return response


@mcp.tool()
async def store_stress(
    tick_id: int,
    timestamp: float,
    A_W: float,
    A_O: float,
    A_A: float,
    voice_attribution_json: str,
) -> dict[str, Any]:
    """Persist one per-tick stress_history row (Phase 8C-2).

    Fail-soft: a store problem returns ``{"stored": False}`` and never
    propagates an exception to the caller.
    """
    if _store is None:
        initialize_services()
    assert _store is not None

    stored = _store.write_stress_row(
        tick_id=tick_id,
        timestamp=timestamp,
        A_W=A_W,
        A_O=A_O,
        A_A=A_A,
        voice_attribution_json=voice_attribution_json,
    )

    await _broadcast_event(
        "store_stress",
        {"tick_id": tick_id, "stored": stored},
    )
    return {"stored": stored, "tick_id": tick_id}


@mcp.tool()
async def query_stress_trend(hours: int = 24) -> dict[str, Any]:
    """Query stress_history trend rows for the last ``hours`` (Phase 8C-2)."""
    if _store is None:
        initialize_services()
    assert _store is not None

    rows = _store.get_stress_trend(hours=int(hours))

    await _broadcast_event(
        "query_stress_trend", {"hours": int(hours), "rows_count": len(rows)}
    )
    return {"rows": rows, "count": len(rows), "hours": int(hours)}


@mcp.tool()
async def prune_stress_history(retention_days: int = 30) -> dict[str, Any]:
    """Prune stress_history rows older than ``retention_days`` (Phase 8C-2).

    Runs with the daily backup (``0 3 * * *``); temporal.db is snapshotted
    with 7-day rotation before prune.
    """
    if _store is None:
        initialize_services()
    assert _store is not None

    deleted = _store.prune_stress_history(retention_days=int(retention_days))

    await _broadcast_event(
        "prune_stress_history",
        {"retention_days": int(retention_days), "deleted": deleted},
    )
    return {"deleted": deleted, "retention_days": int(retention_days)}


# WebSocket endpoint for event streaming
async def events_stream(ws: WebSocket):
    await ws.accept()
    _ws_clients.add(ws)
    await ws.send_json({"type": "connected", "event_types": EVENT_TYPES})
    try:
        while True:
            await ws.receive_text()
    except Exception:
        pass
    finally:
        _ws_clients.discard(ws)


def create_app():
    """Create the HTTP app with custom routes."""
    app = mcp.http_app()

    # LB-03: service/version label on /metrics (fail-soft).
    try:
        from eidos_shared.mcp import set_build_info

        set_build_info("temporal-store")
    except Exception as _e:  # metrics must never break the MCP stack
        logger.warning("Could not set build info: %s", _e)

    # Add HTTP health check endpoint
    async def health_check(request):
        return JSONResponse({"status": "healthy", "service": "temporal-store"})

    app.router.add_route("/health", health_check, methods=["GET"])

    # Add metrics endpoint (LB-03: default process collectors + shared eidos
    # registry in ONE body — the bare default REGISTRY exposed no eidos_*
    # metrics before).
    async def metrics(request):
        try:
            from eidos_shared.mcp import combined_service_body

            body = combined_service_body()
        except Exception:
            body = generate_latest()
        return Response(
            content=body,
            media_type=CONTENT_TYPE_LATEST
        )

    app.router.add_route("/metrics", metrics, methods=["GET"])

    # Add WebSocket route
    app.router.add_websocket_route("/events/stream", events_stream)

    # Serve debug UI
    debug_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "tests", "debug")
    if os.path.exists(debug_path):
        app.router.mount("/tests/debug", StaticFiles(directory=debug_path, html=True), name="debug")

    return app


def main() -> None:
    """Run the MCP server."""
    logger.info("Starting Temporal Store MCP server on port 8782")
    import uvicorn
    uvicorn.run(create_app(), host="0.0.0.0", port=8782, log_level="info")


if __name__ == "__main__":
    main()
