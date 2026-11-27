from typing import Any

from eidos_shared.logging import setup_logging
from eidos_shared.types import StressSignal, StressSource
from fastmcp import FastMCP

from .config import ApperceptionConfig
from .layer import ApperceptionLayer
from .types import ApperceptionResult, ApperceptiveMass

logger = setup_logging("apperception-mcp", log_level="INFO")

mcp = FastMCP("apperception")

_config = ApperceptionConfig()
_layer = ApperceptionLayer(config=_config)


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

    return {
        "mode": result.mode.value,
        "coherence": result.coherence,
        "synthesized_mass": result.synthesized_mass,
        "stress_level": result.stress_level,
    }


@mcp.tool()
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "healthy", "service": "apperception"}


@mcp.tool()
async def get_status() -> dict[str, Any]:
    """Get current apperception layer status."""
    return _layer.get_status()


@mcp.tool()
async def reset_layer() -> dict[str, str]:
    """Reset the apperception layer state."""
    _layer.reset()
    return {"status": "reset", "service": "apperception"}


def main() -> None:
    """Run the MCP server."""
    logger.info("Starting Apperception MCP server on port 8780")
    mcp.run(transport="http", host="0.0.0.0", port=8780)


if __name__ == "__main__":
    main()
