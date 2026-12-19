"""Tests for the generative-fs ASGI app wiring (create_app).

Covers t_e185f13f acceptance: GET /health and GET /metrics return 200,
wired via eidos_shared.mcp.add_metrics_routes on the same Starlette app
that serves /mcp (FastMCP streamable HTTP).
"""

from http import HTTPStatus

from starlette.testclient import TestClient

from generative_fs.main import create_app


class TestHealthMetricsRoutes:
    """Health/metrics endpoints attached by add_metrics_routes."""

    def test_create_app_returns_callable_asgi_app(self):
        """create_app() must yield a callable ASGI object (uvicorn requirement)."""
        app = create_app()
        assert callable(app)

    def test_route_table_contains_metrics_and_mcp_routes(self):
        """All LB-03 routes plus the /mcp endpoint live on the same app."""
        app = create_app()
        paths = {getattr(r, "path", None) for r in app.router.routes}
        for needed in ("/health", "/metrics", "/ready", "/live", "/mcp"):
            assert needed in paths, f"missing route: {needed}"

    def test_health_endpoint_returns_200(self):
        client = TestClient(create_app())
        response = client.get("/health")
        assert response.status_code == HTTPStatus.OK
        body = response.json()
        assert body["status"] == "healthy"
        assert body["service"] == "generative-fs"

    def test_metrics_endpoint_returns_200(self):
        client = TestClient(create_app())
        response = client.get("/metrics")
        assert response.status_code == HTTPStatus.OK
        assert response.headers["content-type"].startswith("text/plain")
        assert response.text.strip() != ""
