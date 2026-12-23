"""MCP Server for Identity Service."""

import argparse
import asyncio
from typing import Any

from fastmcp import FastMCP
from starlette.responses import JSONResponse
from starlette.routing import Route

from identity.bicameral import BicameralOrchestrator
from identity.config import IdentityConfig
from identity.dream import DreamCycle
from identity.offline_crystallization import (
    DEFAULT_MAX_CONCEPTS,
    OfflineCrystallizer,
)
from identity.soul import SoulManager


async def create_mcp_server() -> FastMCP:
    """Create and configure the Identity MCP server."""
    config = IdentityConfig()
    mcp = FastMCP("identity")

    # Create shared LLM gateway for in-process LLM calls (lazy init on first use)
    from eidos_shared.llm_gateway_client import SharedLLMGateway
    llm_gateway = SharedLLMGateway(config.create_gateway_config())

    soul_manager = SoulManager(config)
    dream_cycle = DreamCycle(config)
    bicameral = BicameralOrchestrator(config, llm_gateway)

    @mcp.tool()
    async def run_dream_cycle() -> dict[str, Any]:
        """Execute full nightly dream cycle."""
        result = await dream_cycle.run_dream_cycle()
        return {
            "logs_processed": result.logs_processed,
            "patterns_found": result.patterns_found,
            "hypotheses_generated": result.hypotheses_generated,
            "soul_patches": result.soul_patches,
            "identity_md": result.identity_md,
            "consensus": result.synthesis.consensus,
            "conflicts_resolved": result.synthesis.conflicts_resolved,
        }

    @mcp.tool()
    async def get_identity() -> dict[str, Any]:
        """Return current SOUL.md evolution_vector + identity_anchors."""
        soul_manager.load()
        return {
            "evolution_vector": soul_manager.get_evolution_vector(),
            "identity_anchors": soul_manager.get_identity_anchors(),
        }

    @mcp.tool()
    async def deliberate(directions: list[str], context: dict[str, Any]) -> dict[str, Any]:
        """Manual bicameral deliberation on specific directions."""
        synthesis = await bicameral.run_deliberation(context, directions)
        return {
            "consensus": synthesis.consensus,
            "evolution_updates": synthesis.evolution_updates,
            "conflicts_resolved": synthesis.conflicts_resolved,
            "voice_contributions": {
                vid: {
                    "perspective": d.perspective,
                    "recommendations": d.recommendations,
                    "confidence": d.confidence,
                    "evolution_updates": d.evolution_updates,
                }
                for vid, d in synthesis.voice_contributions.items()
            },
        }

    @mcp.tool()
    async def crystallize_identity(
        max_concepts: int = DEFAULT_MAX_CONCEPTS, apply: bool = True
    ) -> dict[str, Any]:
        """Run offline crystallization (WhiteNoiseField synthesis) — Phase 5.7.

        Processes the SOUL.md evolution log through stochastic-resonance
        consolidation: crystallizes irreducible core concepts with
        persistence scores, detects atrophy (7-day grace + exponential decay
        → archived), and reinforces the PRERS signature from top concepts.

        On-demand alternative to the daily 06:30 ``identity-crystallization``
        timer (5.7.5). ``apply=False`` performs a dry run (result only, no
        SOUL.md writes).
        """
        crystallizer = OfflineCrystallizer(max_concepts=max_concepts)
        result = crystallizer.run(
            manager=soul_manager, apply=apply, max_concepts=max_concepts
        )
        return result.to_dict()

    @mcp.tool()
    async def health_check() -> dict[str, str]:
        """Health check endpoint."""
        return {"status": "healthy", "service": "identity"}

    @mcp.tool()
    async def prers_metrics() -> dict[str, Any]:
        """PRERS item-bank metrics from the SOULManager (PRER11_01 self_model_coherence)."""
        soul_manager.load()
        return soul_manager.manager.prers_metrics()

    # Store gateway for cleanup
    mcp._llm_gateway = llm_gateway

    return mcp


async def create_app():
    """Create the full HTTP app with MCP + custom health endpoint."""
    mcp = await create_mcp_server()
    app = mcp.http_app()

    # Add custom health endpoint
    async def health_endpoint(request):
        return JSONResponse({"status": "healthy", "service": "identity", "port": 8785})

    app.router.routes.append(Route("/health", health_endpoint, methods=["GET"]))
    return app


def main() -> None:
    """Entry point for running the MCP server."""
    parser = argparse.ArgumentParser(description="Identity MCP Server")
    parser.add_argument("--tool", help="Run a specific tool and exit")
    args = parser.parse_args()

    if args.tool:
        async def run_tool() -> None:
            mcp = await create_mcp_server()
            if args.tool == "run_dream_cycle":
                result = await mcp.call_tool("run_dream_cycle", {})
                print(result.structured_content)
            elif args.tool == "get_identity":
                result = await mcp.call_tool("get_identity", {})
                print(result.structured_content)
            elif args.tool == "crystallize_identity":
                result = await mcp.call_tool("crystallize_identity", {})
                print(result.structured_content)
            elif args.tool == "health_check":
                result = await mcp.call_tool("health_check", {})
                print(result.structured_content)
            else:
                print(f"Unknown tool: {args.tool}")
        asyncio.run(run_tool())
    else:
        # Run full HTTP server with health endpoint + metrics
        import uvicorn
        # uvicorn.run manages its own event loop
        async def create_app_async():
            return await create_app()
        app = asyncio.run(create_app_async())
        uvicorn.run(app, host="0.0.0.0", port=8785, log_level="info")


if __name__ == "__main__":
    main()
