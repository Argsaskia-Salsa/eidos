"""
MCP Server for Predict-Learn Service.

Tools:
- predict: Generate preventive plans for action candidates
- learn: Compare prediction vs actual, update forward model
- model_status: Return forward model statistics
"""

import logging
import os
import time

from eidos_shared.mcp import add_metrics_routes
from fastmcp import FastMCP
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from .acceptor import Acceptor
from .config import PredictLearnConfig
from .continual import ContinualCouplingFormation
from .forward_model import ForwardModel
from .hindsight_client import HindsightClient
from .learn_step import LearnStep
from .predict_step import PredictStep

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global service instances (initialized on startup)
_forward_model: ForwardModel | None = None
_acceptor: Acceptor | None = None
_predict_step: PredictStep | None = None
_learn_step: LearnStep | None = None
_continual: ContinualCouplingFormation | None = None
_hindsight_client: HindsightClient | None = None
_config: PredictLearnConfig | None = None

# Event types for monitoring
EVENT_TYPES = [
    "predict", "learn", "model_status", "continual_step", "health_check",
    "forward_model_update", "new_coupling_formed", "hindsight_query"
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


def initialize_services(config: PredictLearnConfig | None = None) -> None:
    """Initialize all service components."""
    global _forward_model, _acceptor, _predict_step, _learn_step, _continual, _hindsight_client, _config

    _config = config or PredictLearnConfig()
    _forward_model = ForwardModel(_config)
    _acceptor = Acceptor(_config)
    _hindsight_client = HindsightClient(
        base_url=_config.hindsight_url,
        bank=_config.hindsight_bank,
        config=_config,
    )
    _predict_step = PredictStep(
        forward_model=_forward_model,
        acceptor=_acceptor,
        hindsight_client=_hindsight_client,
        config=_config,
    )
    _learn_step = LearnStep(
        forward_model=_forward_model,
        hindsight_client=_hindsight_client,
        config=_config,
    )
    _continual = ContinualCouplingFormation(
        forward_model=_forward_model,
        meaning_engine=None,  # Would be injected in full implementation
        config=_config,
    )

    # Try to load existing model
    if _config.model_path.exists():
        try:
            _forward_model = ForwardModel.load(_config.model_path, _config)
            logger.info(f"Loaded forward model from {_config.model_path}")
        except Exception as e:
            logger.warning(f"Failed to load model: {e}")

    logger.info("Predict-Learn services initialized")


# Create MCP server
mcp = FastMCP("predict-learn")


@mcp.tool()
async def predict(candidates: list[dict], state: dict) -> list[dict]:
    """
    Generate preventive plans for action candidates.

    Args:
        candidates: List of action candidates with id, type, params, description
        state: Current system state with valence, arousal, clarity, stress_level, etc.

    Returns:
        List of preventive plans with predicted state, acceptor score, and confidence
    """
    if _predict_step is None:
        initialize_services()
    assert _predict_step is not None

    plans = _predict_step.preventive_branching(candidates, state)

    response = [
        {
            "action": plan.action,
            "predicted_state": plan.predicted_state,
            "acceptor_score": {
                "viability": plan.acceptor_score.viability,
                "valence": plan.acceptor_score.valence,
                "arousal": plan.acceptor_score.arousal,
                "clarity": plan.acceptor_score.clarity,
            },
            "confidence": plan.confidence,
            "hindsight_confidence_boost": plan.hindsight_confidence_boost,
        }
        for plan in plans
    ]

    # Broadcast event
    await _broadcast_event("predict", {"candidates_count": len(candidates), "plans_count": len(plans)})

    return response


@mcp.tool()
async def learn(prediction: dict, actual: dict) -> dict:
    """
    Compare prediction vs actual, update forward model.

    Args:
        prediction: Dict with predicted_valence, predicted_arousal, predicted_clarity
        actual: Dict with actual_valence, actual_arousal, actual_clarity, goal_id, motivation_index

    Returns:
        Dict with learning signal and update status
    """
    if _learn_step is None:
        initialize_services()
    assert _learn_step is not None

    training_features = actual.pop("training_features", None)
    if training_features is not None:
        import numpy as np
        training_features = np.array(training_features, dtype=np.float32)

    motivation_index = actual.pop("motivation_index", 0.5)

    signal = _learn_step.compare(
        prediction=prediction,
        actual=actual,
        motivation_index=motivation_index,
        training_features=training_features,
    )

    response = {
        "learning_signal": {
            "valence_error": signal.valence_error,
            "arousal_error": signal.arousal_error,
            "clarity_error": signal.clarity_error,
            "total_error": signal.total_error,
            "scaled_valence_error": signal.scaled_valence_error,
            "scaled_arousal_error": signal.scaled_arousal_error,
            "scaled_clarity_error": signal.scaled_clarity_error,
            "scaled_total_error": signal.scaled_total_error,
            "motivation_index": signal.motivation_index,
            "learning_rate_scale": signal.learning_rate_scale,
        },
        "forward_model_loss": signal.forward_model_loss,
        "forward_model_updated": signal.forward_model_updated,
    }

    # Broadcast event
    await _broadcast_event("learn", {"signal_keys": list(response["learning_signal"].keys())})

    return response


@mcp.tool()
async def model_status() -> dict:
    """
    Return forward model statistics.

    Returns:
        Dict with sample count, replay buffer size, loss stats
    """
    if _forward_model is None:
        initialize_services()
    assert _forward_model is not None

    stats = _forward_model.get_stats()

    # Add continual formation status
    continual_status = {}
    if _continual:
        continual_status = _continual.get_status()

    response = {
        "forward_model": stats,
        "continual_formation": continual_status,
        "model_path": str(_config.model_path) if _config else "",
        "is_trained_enough": _forward_model.is_trained_enough,
    }

    # Broadcast event
    await _broadcast_event("model_status", {"keys": list(response.keys())})

    return response


@mcp.tool()
async def continual_step(
    stress_level: float,
    prediction_errors: dict[str, float],
) -> dict:
    """
    Run continual coupling formation step.

    Args:
        stress_level: Current stress level (0-1)
        prediction_errors: Dict of coupling_type -> prediction error

    Returns:
        Dict with new couplings formed
    """
    if _continual is None:
        initialize_services()
    assert _continual is not None

    new_couplings = _continual.step(stress_level, prediction_errors)

    response = {
        "new_couplings": [
            {
                "coupling_type": c.coupling_type,
                "name": c.name,
                "viability_score": c.viability_score,
                "meaning_confidence": c.meaning_confidence,
                "committed_at": c.committed_at.isoformat() if c.committed_at else "",
            }
            for c in new_couplings
        ],
        "status": _continual.get_status(),
    }

    # Broadcast event
    await _broadcast_event("continual_step", {"new_couplings_count": len(new_couplings)})

    return response


@mcp.tool()
async def health_check() -> dict:
    """Health check endpoint."""
    hindsight_healthy = False
    if _hindsight_client:
        hindsight_healthy = await _hindsight_client.health_check()

    response = {
        "status": "healthy",
        "service": "predict-learn",
        "services": {
            "forward_model": _forward_model is not None,
            "acceptor": _acceptor is not None,
            "predict_step": _predict_step is not None,
            "learn_step": _learn_step is not None,
            "continual_formation": _continual is not None,
            "hindsight_client": hindsight_healthy,
        },
    }

    # Broadcast event
    await _broadcast_event("health_check", response)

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
    """Create the HTTP app with custom routes.

    FastMCP/Starlette pattern (same as apperception/temporal-store):
    ``mcp.http_app()`` yields a Starlette app where ``add_websocket_route``
    and ``StaticFiles`` are valid. The prior aiohttp-based app crashed here
    (AttributeError: 'UrlDispatcher' has no attribute 'add_websocket_route')
    before uvicorn could ever bind — see task t_37e950f8.
    """

    app = mcp.http_app()

    # LB-03: Prometheus /metrics + health endpoints (shared registry).
    # add_metrics_routes auto-detects the Starlette app type.
    try:
        add_metrics_routes(app, "predict-learn")
    except Exception as _e:  # fail-soft: metrics must never break the MCP stack
        logger.warning("Could not attach metrics routes: %s", _e)

    # Add WebSocket route
    app.router.add_websocket_route("/events/stream", events_stream)

    # Serve debug UI
    debug_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "tests", "debug")
    if os.path.exists(debug_path):
        app.router.mount("/tests/debug", StaticFiles(directory=debug_path, html=True), name="debug")

    return app


def main() -> None:
    """Entry point for running the MCP server."""
    # Initialize services
    initialize_services()

    # Run MCP server - HTTP mode for systemd service.
    # Key MCP_PORT matches .env (MCP_PORT=8781) and the mcp_port config
    # field; default 8781 per docs/port_audit.json.
    port = int(os.environ.get("MCP_PORT", "8781"))
    import uvicorn
    uvicorn.run(create_app(), host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
