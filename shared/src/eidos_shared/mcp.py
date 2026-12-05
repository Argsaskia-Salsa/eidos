from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
import time

import httpx
from prometheus_client import Counter, Histogram, Gauge, CollectorRegistry, generate_latest, CONTENT_TYPE_LATEST
from tenacity import retry, stop_after_attempt, wait_exponential
from aiohttp import web
from aiohttp.web_response import StreamResponse

# =============================================================================
# Prometheus Metrics Infrastructure
# =============================================================================

# Global registry for shared metrics
METRICS_REGISTRY = CollectorRegistry()

# Common metrics for all services
REQUEST_COUNT = Counter(
    'eidos_requests_total',
    'Total number of requests',
    ['service', 'method', 'endpoint', 'status'],
    registry=METRICS_REGISTRY
)

REQUEST_LATENCY = Histogram(
    'eidos_request_latency_seconds',
    'Request latency in seconds',
    ['service', 'method', 'endpoint'],
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
    registry=METRICS_REGISTRY
)

ERROR_COUNT = Counter(
    'eidos_errors_total',
    'Total number of errors',
    ['service', 'error_type', 'endpoint'],
    registry=METRICS_REGISTRY
)

ACTIVE_REQUESTS = Gauge(
    'eidos_active_requests',
    'Number of currently active requests',
    ['service', 'endpoint'],
    registry=METRICS_REGISTRY
)


def create_metrics_middleware(service_name: str):
    """Create aiohttp middleware for Prometheus metrics collection."""
    
    @web.middleware
    async def metrics_middleware(request: web.Request, handler: Callable) -> StreamResponse:
        start_time = time.time()
        endpoint = request.path
        method = request.method
        
        # Track active requests
        ACTIVE_REQUESTS.labels(service=service_name, endpoint=endpoint).inc()
        
        try:
            response = await handler(request)
            latency = time.time() - start_time
            
            # Record metrics
            REQUEST_COUNT.labels(
                service=service_name,
                method=method,
                endpoint=endpoint,
                status=response.status
            ).inc()
            
            REQUEST_LATENCY.labels(
                service=service_name,
                method=method,
                endpoint=endpoint
            ).observe(latency)
            
            return response
            
        except Exception as e:
            latency = time.time() - start_time
            ERROR_COUNT.labels(
                service=service_name,
                error_type=type(e).__name__,
                endpoint=endpoint
            ).inc()
            raise
        finally:
            ACTIVE_REQUESTS.labels(service=service_name, endpoint=endpoint).dec()
    
    return metrics_middleware


def create_starlette_metrics_middleware(service_name: str):
    """Create Starlette middleware for Prometheus metrics collection."""
    
    class MetricsMiddleware:
        def __init__(self, app):
            self.app = app
        
        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            
            start_time = time.time()
            endpoint = scope.get("path", "/")
            method = scope.get("method", "GET")
            
            # Track active requests
            ACTIVE_REQUESTS.labels(service=service_name, endpoint=endpoint).inc()
            
            status_code = 200
            
            async def send_wrapper(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    latency = time.time() - start_time
                    status_code = message.get("status", 200)
                    
                    # Record metrics
                    REQUEST_COUNT.labels(
                        service=service_name,
                        method=method,
                        endpoint=endpoint,
                        status=status_code
                    ).inc()
                    
                    REQUEST_LATENCY.labels(
                        service=service_name,
                        method=method,
                        endpoint=endpoint
                    ).observe(time.time() - start_time)
                
                await send(message)
            
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception as e:
                latency = time.time() - start_time
                ERROR_COUNT.labels(
                    service=service_name,
                    error_type=type(e).__name__,
                    endpoint=endpoint
                ).inc()
                raise
            finally:
                ACTIVE_REQUESTS.labels(service=service_name, endpoint=endpoint).dec()
    
    return MetricsMiddleware


def add_metrics_routes(app: web.Application, service_name: str, registry=None):
    """Add /metrics and /health endpoints to an aiohttp or Starlette application."""
    if registry is None:
        registry = METRICS_REGISTRY
    
    # Detect app type
    is_starlette = not hasattr(app.router, 'add_get')
    
    if is_starlette:
        from starlette.responses import Response, JSONResponse
        from starlette.routing import Route
        
        async def metrics_handler(request):
            """Prometheus metrics endpoint."""
            body = generate_latest(registry)
            return Response(
                content=body,
                media_type="text/plain; version=0.0.4",
            )
        
        async def health_handler(request):
            return JSONResponse({
                'status': 'healthy',
                'service': service_name,
                'timestamp': time.time()
            })
        
        async def ready_handler(request):
            return JSONResponse({
                'status': 'ready',
                'service': service_name,
                'timestamp': time.time()
            })
        
        async def live_handler(request):
            return JSONResponse({
                'status': 'alive',
                'service': service_name,
                'timestamp': time.time()
            })
        
        from starlette.routing import Route
        app.router.routes.extend([
            Route('/metrics', metrics_handler, methods=['GET']),
            Route('/health', health_handler, methods=['GET']),
            Route('/ready', ready_handler, methods=['GET']),
            Route('/live', live_handler, methods=['GET']),
        ])
    else:
        # aiohttp
        async def metrics_handler(request: web.Request) -> web.Response:
            """Prometheus metrics endpoint."""
            body = generate_latest(registry)
            return web.Response(
                body=body,
                content_type="text/plain; version=0.0.4",
                charset="utf-8"
            )
        
        async def health_handler(request: web.Request) -> web.Response:
            return web.json_response({
                'status': 'healthy',
                'service': service_name,
                'timestamp': time.time()
            })
        
        async def ready_handler(request: web.Request) -> web.Response:
            return web.json_response({
                'status': 'ready',
                'service': service_name,
                'timestamp': time.time()
            })
        
        async def live_handler(request: web.Request) -> web.Response:
            return web.json_response({
                'status': 'alive',
                'service': service_name,
                'timestamp': time.time()
            })
        
        app.router.add_get('/metrics', metrics_handler)
        app.router.add_get('/health', health_handler)
        app.router.add_get('/ready', ready_handler)
        app.router.add_get('/live', live_handler)


@dataclass
class MCPClient:
    base_url: str
    timeout: float = 30.0
    max_retries: int = 3

    def __post_init__(self) -> None:
        self._client = httpx.AsyncClient(timeout=self.timeout)

    @retry(wait=wait_exponential(multiplier=1, min=1, max=10), stop=stop_after_attempt(3))
    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        start_time = time.time()
        try:
            resp = await self._client.post(
                f"{self.base_url}/tools/{tool_name}",
                json={"arguments": arguments}
            )
            resp.raise_for_status()
            latency = time.time() - start_time
            
            # Record client-side metrics
            LLM_REQUESTS.labels(
                provider=self.base_url,
                action_type="tool_call",
                status="success"
            ).inc()
            LLM_LATENCY.labels(
                provider=self.base_url,
                action_type="tool_call"
            ).observe(latency)
            
            return resp.json()  # type: ignore[no-any-return]
        except Exception as e:
            latency = time.time() - start_time
            LLM_REQUESTS.labels(
                provider=self.base_url,
                action_type="tool_call",
                status="error"
            ).inc()
            raise

    async def health_check(self) -> bool:
        try:
            resp = await self._client.get(f"{self.base_url}/health")
            return resp.status_code == 200
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()


# LLM Gateway specific metrics
LLM_REQUESTS = Counter(
    'eidos_llm_requests_total',
    'Total LLM gateway requests',
    ['provider', 'action_type', 'status'],
    registry=METRICS_REGISTRY
)

LLM_LATENCY = Histogram(
    'eidos_llm_latency_seconds',
    'LLM request latency',
    ['provider', 'action_type'],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0],
    registry=METRICS_REGISTRY
)

LLM_TOKENS = Counter(
    'eidos_llm_tokens_total',
    'Total tokens used',
    ['provider', 'type'],
    registry=METRICS_REGISTRY
)

LLM_COST = Counter(
    'eidos_llm_cost_usd_total',
    'Total LLM cost in USD',
    ['provider'],
    registry=METRICS_REGISTRY
)

LLM_CIRCUIT_BREAKER = Gauge(
    'eidos_llm_circuit_breaker_state',
    'Circuit breaker state (0=closed, 1=open, 2=half-open)',
    ['provider'],
    registry=METRICS_REGISTRY
)

# System Health metrics
SERVICE_UPTIME = Gauge(
    'eidos_service_uptime_seconds',
    'Service uptime in seconds',
    ['service'],
    registry=METRICS_REGISTRY
)

SERVICE_MEMORY = Gauge(
    'eidos_service_memory_bytes',
    'Service memory usage in bytes',
    ['service', 'type'],
    registry=METRICS_REGISTRY
)

SERVICE_CPU = Gauge(
    'eidos_service_cpu_percent',
    'Service CPU usage percent',
    ['service'],
    registry=METRICS_REGISTRY
)

# Database connections
DB_CONNECTIONS = Gauge(
    'eidos_db_connections_active',
    'Active database connections',
    ['service', 'database'],
    registry=METRICS_REGISTRY
)


def create_mcp_server(name: str, tools: dict[str, Callable]) -> Any:
    """Creates MCP server with registered tools.
    
    Uses fastmcp library. Implementation depends on fastmcp API.
    """
    try:
        from fastmcp import FastMCP
    except ImportError:
        raise RuntimeError(
            "fastmcp is required for create_mcp_server. "
            "Install with: pip install fastmcp"
        )

    mcp = FastMCP(name)

    for tool_name, tool_func in tools.items():
        mcp.tool(tool_func)

    return mcp