"""MCP Server wrapper for eidos-gateway LLMGateway."""

import asyncio
from typing import Any

from eidos_shared.mcp import combined_service_body, set_build_info
from fastmcp import FastMCP
from prometheus_client import CONTENT_TYPE_LATEST
from starlette.responses import JSONResponse, Response

from gateway import GatewayConfig, LLMGateway


class GatewayMCPServer:
    """MCP server exposing LLMGateway as tools."""

    def __init__(self, config: GatewayConfig | None = None):
        self.config = config or GatewayConfig()
        self.llm_gateway = LLMGateway(self.config)
        self.mcp = FastMCP("eidos-llm-gateway")
        # LB-03: service/version label on /metrics (fail-soft).
        set_build_info("eidos-gateway")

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

    def get_app(self):
        """Get the HTTP app with custom routes."""
        app = self.mcp.http_app()

        # Add HTTP health check endpoint
        async def health_check(request):
            return JSONResponse({"status": "healthy", "service": "eidos-llm-gateway"})

        app.router.add_route("/health", health_check, methods=["GET"])

        # Add metrics endpoint (LB-03: default process collectors + shared
        # eidos registry in ONE body — request/LLM metrics live in the shared
        # registry, the bare default REGISTRY exposed none of them before).
        async def metrics(request):
            return Response(
                content=combined_service_body(),
                media_type=CONTENT_TYPE_LATEST
            )

        app.router.add_route("/metrics", metrics, methods=["GET"])

        return app

    def get_mcp(self) -> FastMCP:
        return self.mcp


async def run_mcp_server(port: int = 8768, host: str = "0.0.0.0") -> None:
    """Run the MCP server."""
    config = GatewayConfig()
    server = GatewayMCPServer(config)
    server.register_tools()

    app = server.get_app()
    print(f"Eidos LLM Gateway MCP server starting on {host}:{port}")
    print(f"  Health: http://{host}:{port}/health")
    print(f"  Metrics: http://{host}:{port}/metrics")
    print("  Tools: execute_action, execute_simple, execute_reasoning, complete, health_check")

    import uvicorn
    config_uvicorn = uvicorn.Config(app, host=host, port=port, log_level="info")
    server_uvicorn = uvicorn.Server(config_uvicorn)
    await server_uvicorn.serve()


if __name__ == "__main__":
    asyncio.run(run_mcp_server())
