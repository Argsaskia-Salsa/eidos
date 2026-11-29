from typing import Any

from eidos_shared.logging import setup_logging
from eidos_shared.types import StressSignal, StressSource
from fastmcp import FastMCP
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket
import os
import asyncio
import time

from .config import ApperceptionConfig
from .layer import ApperceptionLayer
from .types import ApperceptionResult, ApperceptiveMass

logger = setup_logging("apperception-mcp", log_level="INFO")

mcp = FastMCP("apperception")

_config = ApperceptionConfig()
_layer = ApperceptionLayer(config=_config)

# Event types for monitoring
EVENT_TYPES = [
    "apperceive", "health_check", "get_status", "reset_layer",
    "rumination_detected", "rumination_intervention", "crystallization",
    "synthesis_step", "self_awareness_check", "mode_change"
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


def _parse_stress(stress_dict: dict[str, Any] | None) -> StressSignal | None:
    if stress_dict is None:
        return None
    return StressSignal(
        level=stress_dict.get("level", 0.0),
        source=StressSource(stress_dict.get("source", "A_W")),
        coupling_type=stress_dict.get("coupling_type", "TACTICAL_A_W"),
        timestamp=__import__("datetime").datetime.now(),
    )


def _parse_mass(mass_dict: dict[str, Any]) -> ApperceptiveMass:
    """Parse mass dict to ApperceptiveMass dataclass."""
    return ApperceptiveMass(
        chosen_family=mass_dict.get("chosen_family", {}),
        soul_signature=mass_dict.get("soul_signature"),
        stress=_parse_stress(mass_dict.get("stress")),
        session_context=mass_dict.get("session_context", {}),
    )


@mcp.tool()
async def apperceive(mass: dict[str, Any]) -> dict[str, Any]:
    """Run 5-stage apperception synthesis. Accepts single mass dict with chosen_family, soul_signature, stress, session_context."""
    logger.info("MCP tool apperceive called")

    parsed_mass = _parse_mass(mass)

    prompt_embedding = mass.get("prompt_embedding", "stress analysis")
    context = mass.get("context", {})

    result: ApperceptionResult = _layer.apperceive(
        apperceptive_mass=parsed_mass.__dict__,
        prompt_embedding=prompt_embedding,
        context=context,
    )

    response = {
        "mode": result.mode.value,
        "coherence": result.coherence,
        "synthesized_mass": result.synthesized_mass,
        "stress_level": result.stress_level,
    }

    # Broadcast event
    await _broadcast_event("apperceive", {"mass_keys": list(mass.keys()), "result": response})

    return response


@mcp.tool()
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    response = {"status": "healthy", "service": "apperception"}
    await _broadcast_event("health_check", response)
    return response


@mcp.tool()
async def get_status() -> dict[str, Any]:
    """Get current apperception layer status."""
    response = _layer.get_status()
    await _broadcast_event("get_status", response)
    return response


@mcp.tool()
async def reset_layer() -> dict[str, str]:
    """Reset the apperception layer state."""
    _layer.reset()
    response = {"status": "reset", "service": "apperception"}
    await _broadcast_event("reset_layer", response)
    return response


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

    # Add WebSocket route
    app.router.add_websocket_route("/events/stream", events_stream)

    # Serve debug UI
    debug_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "tests", "debug")
    if os.path.exists(debug_path):
        app.router.mount("/tests/debug", StaticFiles(directory=debug_path, html=True), name="debug")

    return app


def main() -> None:
    """Run the MCP server."""
    logger.info("Starting Apperception MCP server on port 8780")
    import uvicorn
    uvicorn.run(create_app(), host="0.0.0.0", port=8780, log_level="info")


if __name__ == "__main__":
    main()