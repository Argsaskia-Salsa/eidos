"""LB-03 (t_58c78e6b): per-service Prometheus exporter contract tests.

Covers the per-service exporter slice of LB-03 after the f5e0ea4 core
delivery (autonomy-core registry + /metrics routes + 3 critical alerts):

- shared registry additions that per-service exporters rely on:
  ``eidos_llm_provider_health``, ``eidos_build_info`` (service/version
  labels), ``combined_service_body()``, ``MetricsASGIMiddleware``,
  ``set_build_info()``
- eidos-gateway: /metrics exposition + LIVE LLM request/health/latency
  recording during operation (the "metrics update in real time" criterion)
- temporal-store: /metrics exposition
- curiosity monitor: /metrics on the aiohttp monitor app
- prers-service: /metrics via ASGI middleware composition (with /health
  preserved and non-metrics paths delegated untouched)
- static wiring contract: every instrumented entry point names its service
  (no service silently loses its exporter)
- platform/prometheus/prometheus.yml: parseable scrape config covering all
  instrumented jobs, rule_files pointing at alerts.yml
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

from eidos_shared import mcp as shared_mcp

# ============================================================================
# Helpers
# ============================================================================


def _all_samples(registry):
    samples = []
    for metric in registry.collect():
        samples.extend(metric.samples)
    return samples


def _family_names(registry):
    return {metric.name for metric in registry.collect()}


def _find_sample(registry, sample_name: str, labels: dict):
    """First sample matching name + the given label subset (extra labels ok)."""
    for metric in registry.collect():
        for s in metric.samples:
            if s.name == sample_name and all(
                s.labels.get(k) == v for k, v in labels.items()
            ):
                return s
    return None


def _sample_value(registry, sample_name: str, labels: dict):
    s = _find_sample(registry, sample_name, labels)
    return None if s is None else s.value


def _asgi_messages(app, path: str):
    """Drive one ASGI GET request synchronously; return sent messages."""

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    messages: list = []

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "path": path, "method": "GET", "headers": []}
    asyncio.run(app(scope, receive, send))
    return messages


def _response_body(messages) -> bytes:
    return b"".join(
        m.get("body", b"") for m in messages if m["type"] == "http.response.body"
    )


# ============================================================================
# SHARED EXPORTER SUPPORT (eidos_shared.mcp additions)
# ============================================================================


class TestSharedExporterSupport:
    def test_llm_provider_health_registered(self):
        # Materialize a zero child so collect() emits the series.
        shared_mcp.LLM_PROVIDER_HEALTH.labels(provider="lb03-probe")
        names = _family_names(shared_mcp.METRICS_REGISTRY)
        sample_names = {s.name for s in _all_samples(shared_mcp.METRICS_REGISTRY)}
        assert "eidos_llm_provider_health" in names | sample_names

    def test_set_build_info_exposes_service_and_version_labels(self):
        shared_mcp.set_build_info("lb03-build-probe")
        s = _find_sample(
            shared_mcp.METRICS_REGISTRY,
            "eidos_build_info",
            {"service": "lb03-build-probe"},
        )
        assert s is not None
        assert s.value == 1.0
        assert s.labels.get("version")  # non-empty version label

    def test_combined_service_body_merges_default_and_shared(self):
        body = shared_mcp.combined_service_body().decode("utf-8", "replace")
        assert "eidos_" in body  # shared registry present
        # default prometheus_client REGISTRY process collectors present
        assert "process_" in body or "python_" in body

    def test_metrics_asgi_middleware_serves_and_delegates(self):
        delegated: list = []

        async def sentinel(scope, receive, send):
            delegated.append(scope["path"])

        mw = shared_mcp.MetricsASGIMiddleware(sentinel)

        messages = _asgi_messages(mw, "/metrics")
        assert messages[0]["status"] == 200
        assert messages[0]["headers"][0][0] == b"content-type"
        assert b"text/plain" in messages[0]["headers"][0][1]
        assert b"eidos_" in _response_body(messages)
        assert delegated == []  # metrics never reaches the inner app

        _asgi_messages(mw, "/mcp")
        assert delegated == ["/mcp"]  # everything else delegates untouched

    def test_add_metrics_routes_sets_build_info(self):
        from aiohttp import web

        app = web.Application()
        shared_mcp.add_metrics_routes(app, "lb03-routes-probe")

        s = _find_sample(
            shared_mcp.METRICS_REGISTRY,
            "eidos_build_info",
            {"service": "lb03-routes-probe"},
        )
        assert s is not None and s.value == 1.0

        paths = {
            r.resource.canonical for r in app.router.routes() if hasattr(r, "resource")
        }
        assert "/metrics" in paths


# ============================================================================
# EIDOS-GATEWAY EXPORTER (+ LIVE LLM METRICS RECORDING)
# ============================================================================


def _gateway_config():
    from gateway.config import GatewayConfig

    return GatewayConfig(
        openrouter_api_key="***",
        litellm_api_key="***",
        local_llm_url="http://localhost:11434",
    )


class TestEidosGatewayExporter:
    def test_metrics_endpoint_serves_combined_exposition(self):
        import httpx
        from gateway.mcp_server import GatewayMCPServer

        app = GatewayMCPServer(_gateway_config()).get_app()
        paths = {getattr(r, "path", None) for r in app.router.routes}
        assert "/metrics" in paths

        async def _get():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://probe"
            ) as client:
                return await client.get("/metrics")

        resp = asyncio.run(_get())
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/plain")
        # build info registered for this service at construction
        assert "eidos_build_info" in resp.text
        # combined body: shared eidos registry + default process collectors
        assert "process_" in resp.text or "python_" in resp.text


class TestEidosGatewayMetricsRecording:
    """The card criterion "metrics update in real-time during operation"."""

    @pytest.fixture
    def gateway(self):
        from gateway.llm_gateway import CircuitBreaker, LLMGateway

        gw = LLMGateway(_gateway_config())
        names = ("openrouter", "litellm", "local")
        gw.providers = {n: AsyncMock() for n in names}
        gw.circuit_breakers = {
            n: CircuitBreaker(failure_threshold=5, recovery_timeout=60) for n in names
        }
        return gw

    async def test_success_records_request_health_latency_breaker(self, gateway):
        gateway.providers["openrouter"].call = AsyncMock(return_value="ok")
        req_labels = {
            "provider": "openrouter",
            "action_type": "reasoning",
            "status": "success",
        }
        before = (
            _sample_value(shared_mcp.METRICS_REGISTRY, "eidos_llm_requests_total", req_labels)
            or 0.0
        )

        result = await gateway.execute_action(
            {"action_type": "reasoning", "prompt": "probe"},
            {
                "valence": 0.0,
                "arousal": 0.0,
                "clarity": 0.5,
                "stress_level": 0.0,
                "leading_motive": "test",
            },
        )
        assert result.success is True

        after = _sample_value(shared_mcp.METRICS_REGISTRY, "eidos_llm_requests_total", req_labels)
        assert after is not None and after - before >= 1.0

        health = _sample_value(
            shared_mcp.METRICS_REGISTRY, "eidos_llm_provider_health", {"provider": "openrouter"}
        )
        assert health == 1.0

        lat_count = _sample_value(
            shared_mcp.METRICS_REGISTRY,
            "eidos_llm_latency_seconds_count",
            {"provider": "openrouter", "action_type": "reasoning"},
        )
        assert lat_count is not None and lat_count >= 1.0

        breaker_state = _sample_value(
            shared_mcp.METRICS_REGISTRY, "eidos_llm_circuit_breaker_state", {"provider": "openrouter"}
        )
        assert breaker_state == 0.0  # closed

    async def test_failure_records_error_status_and_health_zero(self, gateway):
        from gateway.llm_gateway import LLMError

        gateway.providers["openrouter"].call = AsyncMock(side_effect=LLMError("boom"))
        gateway.providers["litellm"].call = AsyncMock(side_effect=LLMError("boom2"))
        err_labels = {
            "provider": "openrouter",
            "action_type": "reasoning",
            "status": "error",
        }
        before = (
            _sample_value(shared_mcp.METRICS_REGISTRY, "eidos_llm_requests_total", err_labels)
            or 0.0
        )

        result = await gateway.execute_action(
            {"action_type": "reasoning", "prompt": "probe"},
            {
                "valence": 0.0,
                "arousal": 0.0,
                "clarity": 0.5,
                "stress_level": 0.0,
                "leading_motive": "test",
            },
        )
        assert result.success is False

        after = _sample_value(shared_mcp.METRICS_REGISTRY, "eidos_llm_requests_total", err_labels)
        assert after is not None and after - before >= 1.0

        health = _sample_value(
            shared_mcp.METRICS_REGISTRY, "eidos_llm_provider_health", {"provider": "openrouter"}
        )
        assert health == 0.0


# ============================================================================
# TEMPORAL-STORE EXPORTER
# ============================================================================


class TestTemporalStoreExporter:
    def test_create_app_serves_metrics(self):
        from temporal_store.mcp_server import create_app

        app = create_app()
        paths = {getattr(r, "path", None) for r in app.router.routes}
        assert "/metrics" in paths

        messages = _asgi_messages(app, "/metrics")
        assert messages[0]["status"] == 200
        body = _response_body(messages)
        assert b"eidos_build_info" in body
        assert b"eidos_" in body


# ============================================================================
# CURIOSITY MONITOR EXPORTER
# ============================================================================


class TestCuriosityMonitorExporter:
    async def test_monitor_serves_metrics(self):
        from aiohttp.test_utils import TestClient, TestServer
        from curiosity.monitor import CuriosityMonitorServer

        monitor = CuriosityMonitorServer()
        async with TestServer(monitor.app) as server, TestClient(server) as client:
            resp = await client.get("/metrics")
            assert resp.status == 200
            assert resp.headers["Content-Type"].startswith("text/plain")
            body = await resp.text()
            assert "eidos_build_info" in body


# ============================================================================
# PRERS-SERVICE EXPORTER (ASGI middleware composition)
# ============================================================================


class TestPrersServiceExporter:
    def _composed_app(self, delegated):
        from eidos_shared.mcp import MetricsASGIMiddleware
        from prers_service.mcp_server import HealthASGIMiddleware

        async def sentinel(scope, receive, send):
            delegated.append(scope["path"])

        return MetricsASGIMiddleware(HealthASGIMiddleware(sentinel))

    def test_metrics_served_and_inner_app_untouched(self):
        delegated: list = []
        app = self._composed_app(delegated)

        messages = _asgi_messages(app, "/metrics")
        assert messages[0]["status"] == 200
        assert b"eidos_" in _response_body(messages)
        assert delegated == []

    def test_health_endpoint_preserved(self):
        delegated: list = []
        app = self._composed_app(delegated)

        messages = _asgi_messages(app, "/health")
        assert messages[0]["status"] == 200
        assert b"healthy" in _response_body(messages)
        assert delegated == []

    def test_non_metrics_paths_delegate_untouched(self):
        delegated: list = []
        app = self._composed_app(delegated)

        _asgi_messages(app, "/mcp/")
        assert delegated == ["/mcp/"]


# ============================================================================
# STATIC WIRING CONTRACT — every instrumented entry point names its service
# ============================================================================

WIRING_CONTRACT = [
    # (repo-relative entry point, needle proving the /metrics wiring)
    ("services/autonomy-core/src/autonomy_core/tick.py", 'add_metrics_routes(app, "autonomy-core")'),
    ("services/autonomy-core/src/autonomy_core/prers_baseline_collector.py", "9091"),
    ("services/apperception/src/apperception/mcp_server.py", 'add_metrics_routes(app, "apperception")'),
    ("services/future-letters/src/future_letters/mcp_server.py", 'add_metrics_routes(app, "future-letters")'),
    ("services/future-letters/src/future_letters/http_monitor.py", 'add_metrics_routes(self.app, "future-letters")'),
    ("services/identity/src/identity/http_monitor.py", 'add_metrics_routes(self.app, "identity")'),
    ("services/curiosity/src/curiosity/mcp_server.py", 'add_metrics_routes(app, "curiosity")'),
    ("services/curiosity/src/curiosity/monitor.py", 'add_metrics_routes(self.app, "curiosity-monitor")'),
    ("services/curiosity/src/curiosity/daemon.py", "MetricsASGIMiddleware"),
    ("services/reflexd/reflexd/server.py", 'add_metrics_routes(app, "reflexd")'),
    ("services/predict-learn/src/predict_learn/mcp_server.py", 'add_metrics_routes(app, "predict-learn")'),
    ("services/agent-channel/src/agent_channel/server.py", 'add_metrics_routes(app, "agent-channel")'),
    ("services/eidos-gateway/src/gateway/mcp_server.py", "combined_service_body"),
    ("services/eidos-gateway/src/gateway/llm_gateway.py", "LLM_PROVIDER_HEALTH"),
    ("services/temporal-store/src/temporal_store/mcp_server.py", "combined_service_body"),
    ("services/prers-service/src/prers_service/mcp_server.py", "MetricsASGIMiddleware"),
]


class TestWiringContract:
    @pytest.mark.parametrize("relpath,needle", WIRING_CONTRACT)
    def test_service_wires_metrics(self, relpath, needle):
        text = (REPO_ROOT / relpath).read_text(encoding="utf-8")
        assert needle in text, f"{relpath} missing metrics wiring: {needle}"


# ============================================================================
# SCRAPE CONFIG — platform/prometheus/prometheus.yml
# ============================================================================

REQUIRED_JOBS = {
    "autonomy-core",
    "prers-baseline",
    "eidos-gateway",
    "apperception",
    "reflexd",
    "identity",
    "future-letters",
    "temporal-store",
    "predict-learn",
    "curiosity-daemon",
    "curiosity-monitor",
    "prers-service",
    "agent-channel",
}


class TestScrapeConfig:
    def test_prometheus_yml_parses_and_covers_services(self):
        path = REPO_ROOT / "platform" / "prometheus" / "prometheus.yml"
        assert path.exists(), "platform/prometheus/prometheus.yml missing"
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = {j["job_name"]: j for j in cfg["scrape_configs"]}
        assert REQUIRED_JOBS <= set(jobs), f"missing jobs: {REQUIRED_JOBS - set(jobs)}"

        target_re = re.compile(r"(localhost|127\.0\.0\.1|\[::1\]):\d{2,5}")
        for name, job in jobs.items():
            targets = [t for grp in job.get("static_configs", []) for t in grp["targets"]]
            assert targets, f"job {name} has no targets"
            for t in targets:
                assert target_re.fullmatch(t), f"job {name}: bad target {t}"

        # The 3 critical alerts stay wired through rule_files.
        rule_files = " ".join(str(r) for r in cfg.get("rule_files", []))
        assert "alerts.yml" in rule_files