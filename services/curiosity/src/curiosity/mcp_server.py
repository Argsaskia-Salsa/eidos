"""
MCP Server for Curiosity Service using FastMCP.
"""

import argparse
import asyncio
import json
import logging
from typing import Any

from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware

from aiohttp import web

import numpy as np
from fastmcp import FastMCP

from curiosity.config import CuriosityConfig, load_config
from curiosity.engine import CuriosityEngine

logger = logging.getLogger("curiosity.mcp")


def create_mcp_server(engine: CuriosityEngine | None = None) -> FastMCP:
    """Create and configure the Curiosity MCP server."""
    config = load_config()
    mcp = FastMCP("curiosity")

    if engine is None:
        engine = CuriosityEngine(config)

    @mcp.tool()
    async def curiosity_tick(
        system_state: dict[str, Any],
        world_model_data: dict[str, Any] | None = None,
        relational_data: dict[str, Any] | None = None,
        competence_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a curiosity cycle tick with current system state."""
        drive = engine.tick(
            system_state=system_state,
            world_model_data=world_model_data,
            relational_data=relational_data,
            competence_data=competence_data,
        )
        return {
            "drive_value": drive.value,
            "baseline": drive.baseline,
            "components": drive.components,
            "safety_gate_open": drive.safety_gate_open,
            "timestamp": drive.timestamp.isoformat(),
            "modulations": {
                "llm_temperature": drive.modulate_llm_temperature(),
                "pixie_weight": drive.modulate_pixie_weight(),
                "goal_spawn_threshold": drive.goal_spawn_threshold(),
            },
        }

    @mcp.tool()
    async def curiosity_get_drive() -> dict[str, Any]:
        """Get current curiosity drive state."""
        drive = engine.get_drive()
        return {
            "drive_value": drive.value,
            "baseline": drive.baseline,
            "safety_gate_open": drive.safety_gate_open,
            "timestamp": drive.timestamp.isoformat(),
        }

    @mcp.tool()
    async def curiosity_generate_goals(max_goals: int = 3) -> dict[str, Any]:
        """Generate exploration goals from current state."""
        goals = engine.generate_exploration_goals(max_goals)
        return {
            "goals": [
                {
                    "id": g.id,
                    "type": g.goal_type.value,
                    "source": g.source.value,
                    "target": g.target,
                    "epistemic_value": g.epistemic_value,
                    "description": g.description,
                    "parameters": g.parameters,
                    "created_at": g.created_at.isoformat(),
                }
                for g in goals
            ],
            "count": len(goals),
        }

    @mcp.tool()
    async def curiosity_add_surprise(
        embedding: list[float],
        context: dict[str, Any],
        surprise_score: float,
    ) -> dict[str, Any]:
        """Add a surprise/novelty entry to the buffer."""
        entry = engine.novelty.add(np.array(embedding, dtype=np.float32), context, surprise_score)
        return {
            "id": entry.id,
            "surprise_score": entry.surprise_score,
            "timestamp": entry.timestamp.isoformat(),
        }

    @mcp.tool()
    async def curiosity_update_world_model(
        latent_vectors: list[list[float]],
        uncertainties: list[float],
        contexts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Update world model uncertainty frontier."""
        latent_arrays = [np.array(v, dtype=np.float32) for v in latent_vectors]
        engine.world_model.update_uncertainty(latent_arrays, uncertainties, contexts)
        return {"status": "updated", "frontier_size": len(engine.world_model.frontier)}

    @mcp.tool()
    async def curiosity_update_relational(
        agent_id: str,
        trust_uncertainty: float,
        intention_entropy: float,
        importance: float = 1.0,
        last_interaction: str | None = None,
    ) -> dict[str, Any]:
        """Update relational gap for an agent."""
        from datetime import datetime
        li = datetime.fromisoformat(last_interaction) if last_interaction else None
        engine.relational.update_agent_model(
            agent_id=agent_id,
            trust_uncertainty=trust_uncertainty,
            intention_entropy=intention_entropy,
            importance=importance,
            last_interaction=li,
        )
        return {"status": "updated", "agent_id": agent_id}

    @mcp.tool()
    async def curiosity_update_competence(
        skill_name: str,
        mastery: float,
        learning_velocity: float,
    ) -> dict[str, Any]:
        """Update skill competence progress."""
        engine.competence.update_skill(
            name=skill_name,
            mastery=mastery,
            learning_velocity=learning_velocity,
        )
        return {"status": "updated", "skill_name": skill_name}

    @mcp.tool()
    async def curiosity_mark_surprise_resolved(
        surprise_id: str,
        tick: int,
    ) -> dict[str, Any]:
        """Mark a surprise as resolved."""
        success = engine.novelty.mark_resolved(surprise_id, tick)
        return {"success": success}

    @mcp.tool()
    async def curiosity_get_status() -> dict[str, Any]:
        """Get curiosity service status and statistics."""
        return {
            "tick_count": engine.tick_count,
            "novelty_buffer_size": len(engine.novelty),
            "unresolved_surprises": len(engine.novelty.get_unresolved()),
            "world_model_frontier_size": len(engine.world_model.frontier),
            "active_relational_gaps": len(engine.relational.get_active_gaps()),
            "active_skills": len(engine.competence.get_active_skills()),
            "current_drive": engine.get_drive().value,
        }

    @mcp.tool()
    async def health_check() -> dict[str, str]:
        """Health check endpoint."""
        return {"status": "healthy", "service": "curiosity"}

    return mcp


def create_app() -> web.Application:
    """Create the HTTP app with custom routes."""
    from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware

    app = web.Application(
        middlewares=[create_metrics_middleware("curiosity")]
    )

    # Add metrics and health routes
    add_metrics_routes(app, "curiosity")

    return app


def main() -> None:
    """Main entry point for MCP server."""
    parser = argparse.ArgumentParser(description="Curiosity MCP Server")
    parser.add_argument("--tool", help="Run a specific tool and exit")
    args = parser.parse_args()

    mcp = create_mcp_server()

    if args.tool:
        async def run_tool() -> None:
            if args.tool == "health_check":
                result = await mcp.call_tool("health_check", {})
                print(result.structured_content)
            else:
                print(f"Unknown tool: {args.tool}")

        asyncio.run(run_tool())
    else:
        # MCP server mode
        mcp.run()


if __name__ == "__main__":
    main()