"""PRERS MCP server — Phase 6.3 (6.8).

Eight psychometric tools plus a health check, all built on the real Week
6.1/6.2 stack (item bank, scorer, IRT EAP, MML-EM calibration, CTT
reliability, normative database) and the Week 6.3 dashboard service:

- ``run_prers_assessment``    — full assessment (battery + scorer + IRT + norms)
- ``get_prers_dashboard``     — dashboard payload with persisted trends
- ``run_reliability_analysis``— CTT α/ω/SEM + DIF on provided session records
- ``run_irt_calibration``     — MML-EM calibration on provided sessions
- ``run_test_battery``        — administer the battery, return session + result
- ``update_norms``            — append a normative sample batch
- ``generate_test_battery``   — bank items for one/all dimensions
- ``export_prers_report``     — json/csv/report export of the latest profile
- ``health_check``            — liveness probe (systemd watchdog, 6.9.5)

Input-validation failures return ``{"error": ...}`` payloads (graceful MCP
contract); ``run_test_battery`` is fail-closed — items missing from the
``responses`` map are recorded as error responses, never fabricated.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import asdict
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS
from mcp.server.fastmcp import FastMCP

from prers_service.calibration import calibrate_from_sessions
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService
from prers_service.items import get_item_bank
from prers_service.reliability import ReliabilityAnalyzer
from prers_service.test_battery import (
    TestSession,
    TestSessionRunner,
    save_session,
)


def create_mcp_server(
    config: PRERSConfig | None = None,
    dashboard: DashboardService | None = None,
) -> FastMCP:
    """Build the PRERS FastMCP server bound to one dashboard service.

    ``config``/``dashboard`` exist for testability: tests inject an
    isolated ``DashboardService`` on tmp_path configs; production callers
    pass nothing and get the default config + service.
    """
    cfg = config if config is not None else PRERSConfig()
    service = dashboard if dashboard is not None else DashboardService(cfg)
    mcp = FastMCP("prers-service")

    # -- 6.8.1 assessment -------------------------------------------------------

    @mcp.tool()
    async def run_prers_assessment(
        agent_id: str,
        system_state: dict[str, Any] | None = None,
        coupling_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a full PRERS assessment for an agent (real battery + IRT).

        Without an explicit response provider, responses are derived from
        ``system_state``/``coupling_state`` deterministically (metrics absent
        from the state score 0 — never fabricated). The session is persisted
        to the corpus; the profile carries per-dimension θ, SE, reliability
        and empirical percentile.
        """
        profile = service.assess_agent(agent_id, system_state, coupling_state)
        return profile.to_dict()

    # -- 6.8.2 dashboard ----------------------------------------------------------

    @mcp.tool()
    async def get_prers_dashboard(
        agent_id: str = "autonomy_core", n_trends: int = 10
    ) -> dict[str, Any]:
        """Dashboard payload: latest profile, trend history and norm summaries."""
        return service.get_dashboard_data(agent_id, n_trends)

    # -- 6.8.3 reliability + DIF ---------------------------------------------------

    @mcp.tool()
    async def run_reliability_analysis(
        sessions: list[dict[str, Any]],
        dimension: str | None = None,
        groups: dict[str, str] | None = None,
        bootstrap_samples: int = 0,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """CTT reliability (α, ω, SEM, item-total) + DIF on session records.

        ``sessions`` are :meth:`prers_service.test_battery.TestSession.to_dict`
        payloads. ``groups`` maps agent_id → label (exactly two labels for
        DIF); ``bootstrap_samples`` > 0 adds an α confidence interval.
        """
        parsed = [TestSession.from_dict(s) for s in sessions]
        responses = [r for s in parsed for r in s.responses]
        analyzer = ReliabilityAnalyzer(
            bootstrap_samples=bootstrap_samples, seed=seed
        )
        result = analyzer.analyze(responses, dimension=dimension, groups=groups)
        return asdict(result)

    # -- 6.8.4 IRT calibration -----------------------------------------------------

    @mcp.tool()
    async def run_irt_calibration(
        sessions: list[dict[str, Any]],
        model: str = "3PL",
        max_iterations: int = 20,
        convergence_threshold: float = 1e-4,
    ) -> dict[str, Any]:
        """MML-EM IRT calibration on session records (2PL or 3PL).

        Returns the fit summary, per-item parameters (Decision 4 schema) and
        population norms. Empty/unusable input → ``{"error": ...}``.
        """
        try:
            parsed = [TestSession.from_dict(s) for s in sessions]
            result = calibrate_from_sessions(
                parsed,
                model=model,
                max_iterations=max_iterations,
                convergence_threshold=convergence_threshold,
            )
        except ValueError as exc:
            return {"error": str(exc)}
        return {
            "model": result.model,
            "n_sessions": result.n_sessions,
            "n_items": len(result.item_parameters),
            "iterations": result.iterations,
            "converged": result.converged,
            "log_likelihood": result.log_likelihood,
            "max_gradient": result.max_gradient,
            "item_parameters": result.item_parameters,
            "item_dimensions": result.item_dimensions,
            "dimension_coverage": result.dimension_coverage,
            "population_norms": asdict(result.population_norms),
        }

    # -- 6.8.5 battery administration ------------------------------------------------

    @mcp.tool()
    async def run_test_battery(
        agent_id: str,
        responses: dict[str, Any],
        dimension: str | None = None,
        save: bool = True,
    ) -> dict[str, Any]:
        """Administer the battery and return the session + computed result.

        ``responses`` maps item_id → raw response (fail-closed: items absent
        from the map are recorded as error responses and excluded from
        scoring, never fabricated). ``dimension`` narrows to one canonical
        PRER-n; ``save`` appends the session to the persisted corpus.
        """
        if dimension is not None and dimension not in PRERS_DIMENSIONS:
            return {
                "error": f"unknown dimension {dimension!r}; expected PRER-1..PRER-11"
            }
        try:
            def provider(item: Any) -> Any:
                if item.id not in responses:
                    raise KeyError(f"no response provided for {item.id}")
                return responses[item.id]

            runner = TestSessionRunner(thresholds=cfg.dimension_thresholds)
            session, result = runner.run(agent_id, provider, dimension=dimension)
            if save:
                save_session(session, cfg.test_battery_path)
        except ValueError as exc:
            return {"error": str(exc)}
        return {"session": session.to_dict(), "result": asdict(result)}

    # -- 6.8.6 normative updates ------------------------------------------------------

    @mcp.tool()
    async def update_norms(
        dimension: str, scores: list[float]
    ) -> dict[str, Any]:
        """Append a normative sample batch to the persistent norms store."""
        try:
            service.norms.update(dimension, [float(s) for s in scores])
        except ValueError as exc:
            return {"error": str(exc)}
        return {
            "status": "updated",
            "dimension": dimension,
            "summary": service.norms.summary(dimension),
        }

    # -- 6.8.7 battery generation --------------------------------------------------------

    @mcp.tool()
    async def generate_test_battery(
        dimension: str | None = None,
    ) -> dict[str, Any]:
        """Bank items for one canonical dimension (None = the full bank)."""
        if dimension is not None and dimension not in PRERS_DIMENSIONS:
            return {
                "error": f"unknown dimension {dimension!r}; expected PRER-1..PRER-11"
            }
        items = get_item_bank()
        if dimension is not None:
            items = [i for i in items if str(i.dimension) == dimension]
        return {
            "items": [i.to_dict() for i in items],
            "total_items": len(items),
        }

    # -- 6.8.8 report export ----------------------------------------------------------------

    @mcp.tool()
    async def export_prers_report(
        agent_id: str, format: str = "json"  # noqa: A002
    ) -> dict[str, Any]:
        """Export the latest assessment profile as ``json``, ``csv`` or ``report``."""
        try:
            content = service.export_profile(agent_id, format=format)
        except ValueError as exc:
            return {"error": str(exc)}
        return {"agent_id": agent_id, "format": format, "content": content}

    # -- 6.9.5 health ------------------------------------------------------------------------

    @mcp.tool()
    async def health_check() -> dict[str, str]:
        """Health check endpoint (systemd watchdog / liveness probes)."""
        return {"status": "healthy", "service": "prers-service"}

    return mcp


class HealthASGIMiddleware:
    """Pure-ASGI middleware answering ``GET /health`` for systemd watchdogs.

    Wraps the FastMCP streamable-HTTP Starlette app: ``/health`` returns
    ``{"status": "healthy", "service": …}`` without touching the MCP stack;
    every other request delegates untouched.
    """

    def __init__(self, app: Any, service: str = "prers-service") -> None:
        self._app = app
        self._body = json.dumps(
            {"status": "healthy", "service": service}
        ).encode("utf-8")

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope.get("path") == "/health":
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(self._body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": self._body})
            return
        await self._app(scope, receive, send)


class MCPProbeASGIMiddleware:
    """Pure-ASGI probe answering session-less ``GET /mcp`` with 200.

    The MCP streamable-HTTP transport treats GET only as an SSE stream open:
    without ``Accept: text/event-stream`` it answers 406, and without an
    ``mcp-session-id`` header 400 — so operational checks (``curl /mcp``,
    uptime panels) never see 200 on a healthy server. This middleware answers
    exactly those session-less, non-SSE GETs with a JSON description of the
    server and its tool surface. Every other request — POST JSON-RPC, SSE
    streams, session-bound GETs, all other paths — is delegated untouched, so
    MCP protocol semantics are unchanged.
    """

    def __init__(
        self,
        app: Any,
        server: Any = None,
        service: str = "prers-service",
        mount_path: str = "/mcp",
    ) -> None:
        self._app = app
        self._server = server
        self._service = service
        self._mount_path = mount_path

    @staticmethod
    def _header(scope: dict, name: bytes) -> bytes | None:
        """First value of ``name`` in the ASGI request headers (lowercase)."""
        for key, value in scope.get("headers", []):
            if key == name:
                return value
        return None

    def _is_probe_request(self, scope: dict) -> bool:
        """True for plain operational GETs of the MCP mount point."""
        if scope.get("type") != "http" or scope.get("method") != "GET":
            return False
        if scope.get("path") != self._mount_path:
            return False
        if self._header(scope, b"mcp-session-id") is not None:
            return False  # session-bound GET: the SDK transport owns it
        accept = self._header(scope, b"accept") or b""
        return b"text/event-stream" not in accept  # SSE opens: the SDK owns it

    async def _probe_body(self) -> bytes:
        payload: dict[str, Any] = {
            "service": self._service,
            "status": "ok",
            "transport": "streamable-http",
            "endpoint": self._mount_path,
        }
        if self._server is not None:
            # Fail-soft: a tool-surface error must never break the probe.
            with contextlib.suppress(Exception):
                payload["tools"] = sorted(
                    tool.name for tool in await self._server.list_tools()
                )
        return json.dumps(payload).encode("utf-8")

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if self._is_probe_request(scope):
            body = await self._probe_body()
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self._app(scope, receive, send)


def build_asgi_app(server: FastMCP) -> Any:
    """Compose the production ASGI stack around a built FastMCP server.

    Outermost first: ``MetricsASGIMiddleware`` (LB-03 /metrics from the
    shared registry, fail-soft) → ``HealthASGIMiddleware`` (watchdog /health)
    → ``MCPProbeASGIMiddleware`` (operational GET /mcp probe) → the FastMCP
    streamable-HTTP Starlette app (POST JSON-RPC + SSE streams at /mcp).
    Extracted from :func:`serve` so tests can compose and drive the exact
    production stack without a listener.
    """
    app: Any = MCPProbeASGIMiddleware(server.streamable_http_app(), server=server)
    app = HealthASGIMiddleware(app)

    # LB-03: /metrics from the shared registry (fail-soft composition — on any
    # error the health/probe-only app is kept untouched).
    try:
        from eidos_shared.mcp import MetricsASGIMiddleware, set_build_info  # noqa: PLC0415 — fail-soft local import

        app = MetricsASGIMiddleware(app)
        set_build_info("prers-service")
    except Exception:
        pass
    return app


def serve(
    config: PRERSConfig | None = None,
    host: str | None = None,
    port: int | None = None,
) -> None:
    """Run the MCP server (streamable HTTP) behind the operational stack.

    ``python -m prers_service serve`` — the entry point the systemd unit
    executes; host/port default to the config, CLI flags override. The
    composed ASGI stack (see :func:`build_asgi_app`) answers ``/health``
    (systemd watchdog, 6.9.5), ``/metrics`` (LB-03, fail-soft) and plain
    ``GET /mcp`` (operational probe) with 200, while the MCP JSON-RPC
    channel and SSE streams pass through untouched.
    """
    import uvicorn  # noqa: PLC0415 — heavy import, CLI/serve path only

    cfg = config if config is not None else PRERSConfig()
    server = create_mcp_server(cfg)

    uvicorn.run(
        build_asgi_app(server),
        host=host if host is not None else cfg.host,
        port=port if port is not None else cfg.port,
        log_level=cfg.log_level.lower(),
    )
