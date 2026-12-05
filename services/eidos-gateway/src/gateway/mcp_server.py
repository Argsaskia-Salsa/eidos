"""
MCP Server wrapper for eidos-gateway LLMGateway.
"""

import asyncio
import json
from typing import Any

from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware

from fastmcp import FastMCP

from aiohttp import web
from aiohttp.web_ws import WebSocketResponse as WebSocket

from gateway import GatewayConfig, LLMGateway


class GatewayMCPServer:
    """MCP server exposing LLMGateway as tools."""

    def __init__(self, config: GatewayConfig | None = None):
        self.config = config or GatewayConfig()
        self.llm_gateway = LLMGateway(self.config)
        self.mcp = FastMCP("eidos-llm-gateway")

    def register_tools(self) -> None:
        @self.mcp.tool()
        async def execute_action(
            action_type: str,
            prompt: str,
            valence: float = 0.0,
            arousal: float = 0.0,
            clarity: float = 0.5,
            stress_level: float = 0.0,
            leading_motive: str = "unknown",
        ) -> dict[str, Any]:
            """Execute LLM action with routing and circuit breaker."""
            if not self.llm_gateway._initialized:
                await self.llm_gateway.initialize()

            state = {
                "valence": valence,
                "arousal": arousal,
                "clarity": clarity,
                "stress_level": stress_level,
                "leading_motive": leading_motive,
            }

            result = await self.llm_gateway.execute_action(
                {"action_type": action_type, "prompt": prompt},
                state,
            )

            return {
                "success": result.success,
                "content": result.content,
                "error": result.error,
                "provider_used": result.provider_used,
            }

        @self.mcp.tool()
        async def execute_simple(prompt: str, model_type: str = "simple") -> dict[str, Any]:
            """Execute simple completion (local Ollama by default)."""
            if not self.llm_gateway._initialized:
                await self.llm_gateway.initialize()

            result = await self.llm_gateway.execute_action(
                {"action_type": "simple", "prompt": prompt},
                {"valence": 0.0, "arousal": 0.0, "clarity": 0.5, "stress_level": 0.0, "leading_motive": "simple"},
            )

            return {
                "success": result.success,
                "content": result.content,
                "error": result.error,
                "provider_used": result.provider_used,
            }

        @self.mcp.tool()
        async def execute_reasoning(prompt: str) -> dict[str, Any]:
            """Execute reasoning action (OpenRouter by default)."""
            if not self.llm_gateway._initialized:
                await self.llm_gateway.initialize()

            result = await self.llm_gateway.execute_action(
                {"action_type": "reasoning", "prompt": prompt},
                {"valence": 0.0, "arousal": 0.0, "clarity": 0.5, "stress_level": 0.0, "leading_motive": "reasoning"},
            )

            return {
                "success": result.success,
                "content": result.content,
                "error": result.error,
                "provider_used": result.provider_used,
            }

        @self.mcp.tool()
        async def health_check() -> dict[str, Any]:
            """Health check endpoint."""
            return {
                "status": "healthy",
                "service": "eidos-llm-gateway",
                "circuit_breakers": {
                    name: {
                        "state": cb.state.name,
                        "failure_count": cb._failure_count,
                    }
                    for name, cb in self.llm_gateway.circuit_breakers.items()
                } if self.llm_gateway._initialized else {},
            }

        @self.mcp.tool()
        async def complete(
            prompt: str,
            model: str = "reasoning",
            temperature: float = 0.3,
            max_tokens: int = 2048,
        ) -> dict[str, Any]:
            """Direct completion endpoint (compatible with identity voices)."""
            if not self.llm_gateway._initialized:
                await self.llm_gateway.initialize()

            # Use the underlying provider directly
            # Map model name to action type
            if model in ("reasoning", "openrouter"):
                action_type = "reasoning"
            elif model in ("litellm",):
                action_type = "litellm"
            else:
                action_type = "simple"

            result = await self.llm_gateway.execute_action(
                {"action_type": action_type, "prompt": prompt},
                {"valence": 0.0, "arousal": 0.0, "clarity": 0.5, "stress_level": 0.0, "leading_motive": "completion"},
            )

            return {
                "completion": result.content or "",
                "success": result.success,
                "error": result.error,
                "provider": result.provider_used,
            }

    def get_mcp(self) -> FastMCP:
        return self.mcp


def create_app() -> web.Application:
    """Create the HTTP app with custom routes."""
    from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware

    app = web.Application(
        middlewares=[create_metrics_middleware("eidos-llm-gateway")]
    )

    # Add metrics and health routes
    add_metrics_routes(app, "eidos-llm-gateway")

    return app


async def run_mcp_server(port: int = 8768, host: str = "0.0.0.0") -> None:
    """Run the MCP server."""
    config = GatewayConfig()
    server = GatewayMCPServer(config)
    server.register_tools()

    mcp = server.get_mcp()
    print(f"Eidos LLM Gateway MCP server starting on {host}:{port}")
    print(f"  Health: http://{host}:{port}/health (via MCP)")
    print(f"  Tools: execute_action, execute_simple, execute_reasoning, complete, health_check")

    await mcp.run_http_async(host=host, port=port)


if __name__ == "__main__":
    asyncio.run(run_mcp_server())