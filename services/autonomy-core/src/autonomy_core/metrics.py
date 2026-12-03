"""
Prometheus metrics instrumentation for all services.
"""

from prometheus_client import Counter, Histogram, Gauge, CollectorRegistry, generate_latest
from typing import Optional
import time

# Global registry
REGISTRY = CollectorRegistry()

# =============================================================================
# Common Metrics (shared across all services)
# =============================================================================

# Request metrics
REQUEST_COUNT = Counter(
    'eidos_requests_total',
    'Total number of requests',
    ['service', 'method', 'endpoint', 'status'],
    registry=REGISTRY
)

REQUEST_LATENCY = Histogram(
    'eidos_request_latency_seconds',
    'Request latency in seconds',
    ['service', 'method', 'endpoint'],
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
    registry=REGISTRY
)

# Error metrics
ERROR_COUNT = Counter(
    'eidos_errors_total',
    'Total number of errors',
    ['service', 'error_type', 'endpoint'],
    registry=REGISTRY
)

# =============================================================================
# Service-specific Metrics
# =============================================================================

# Autonomy Core
TICK_COUNT = Counter(
    'eidos_autonomy_tick_total',
    'Total number of tick cycles completed',
    ['service'],
    registry=REGISTRY
)

TICK_DURATION = Histogram(
    'eidos_autonomy_tick_duration_seconds',
    'Tick cycle duration in seconds',
    ['service'],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
    registry=REGISTRY
)

TICK_STRESS = Gauge(
    'eidos_autonomy_tick_stress',
    'Current stress level from tick',
    ['service'],
    registry=REGISTRY
)

TICK_COHERENCE = Gauge(
    'eidos_autonomy_tick_coherence',
    'Current coherence level from tick',
    ['service'],
    registry=REGISTRY
)

ACTIVE_GOALS = Gauge(
    'eidos_autonomy_active_goals',
    'Number of active goals',
    ['service'],
    registry=REGISTRY
)

DESIRE_CYCLE_COUNT = Counter(
    'eidos_autonomy_desire_cycle_total',
    'Total number of desire cycles completed',
    ['service'],
    registry=REGISTRY
)

DREAM_CYCLE_COUNT = Counter(
    'eidos_autonomy_dream_cycle_total',
    'Total number of dream cycles completed',
    ['service', 'status'],
    registry=REGISTRY
)

# Identity Service
IDENTITY_DREAM_CYCLE_COUNT = Counter(
    'eidos_identity_dream_cycle_total',
    'Total number of identity dream cycles',
    ['status'],
    registry=REGISTRY
)

IDENTITY_MICE_EXPLORED = Counter(
    'eidos_identity_mice_explored_total',
    'Total MICE explored in dream cycles',
    registry=REGISTRY
)

IDENTITY_CONCEPTS_CRYSTALLIZED = Counter(
    'eidos_identity_concepts_crystallized_total',
    'Total concepts crystallized',
    registry=REGISTRY
)

SOUL_EVOLUTION_UPDATES = Counter(
    'eidos_identity_soul_evolution_updates_total',
    'Total SOUL.md evolution updates applied',
    ['dimension'],
    registry=REGISTRY
)

# Temporal Store
TEMPORAL_FACTS_STORED = Counter(
    'eidos_temporal_facts_stored_total',
    'Total facts stored in temporal store',
    ['source'],
    registry=REGISTRY
)

TEMPORAL_QUERIES = Counter(
    'eidos_temporal_queries_total',
    'Total temporal store queries',
    ['status'],
    registry=REGISTRY
)

TEMPORAL_RECONCILIATION_COUNT = Counter(
    'eidos_temporal_reconciliation_total',
    'Total reconciliation runs',
    ['status'],
    registry=REGISTRY
)

TEMPORAL_DB_SIZE = Gauge(
    'eidos_temporal_db_size_bytes',
    'Temporal store database size in bytes',
    registry=REGISTRY
)

# Future Letters
FUTURE_LETTERS_DELIVERED = Counter(
    'eidos_future_letters_delivered_total',
    'Total future letters delivered',
    ['slot'],
    registry=REGISTRY
)

FUTURE_LETTERS_PENDING = Gauge(
    'eidos_future_letters_pending',
    'Number of pending future letters',
    registry=REGISTRY
)

FUTURE_LETTERS_COMPACTION = Counter(
    'eidos_future_letters_compaction_total',
    'Total compaction runs',
    ['status'],
    registry=REGISTRY
)

# Apperception
APPERCEPTION_CYCLES = Counter(
    'eidos_apparception_cycles_total',
    'Total apperception cycles completed',
    ['status'],
    registry=REGISTRY
)

APPERCEPTION_COHERENCE = Gauge(
    'eidos_apparception_coherence',
    'Current apperception coherence',
    registry=REGISTRY
)

APPERCEPTION_RUMINATION_SCORE = Gauge(
    'eidos_apparception_rumination_score',
    'Current rumination score',
    registry=REGISTRY
)

# Predict-Learn
PREDICT_LEARN_PREDICTIONS = Counter(
    'eidos_predict_learn_predictions_total',
    'Total predictions made',
    ['status'],
    registry=REGISTRY
)

PREDICT_LEARN_LEARNING = Counter(
    'eidos_predict_learn_learning_total',
    'Total learning cycles completed',
    registry=REGISTRY
)

# LLM Gateway
LLM_REQUESTS = Counter(
    'eidos_llm_requests_total',
    'Total LLM gateway requests',
    ['provider', 'action_type', 'status'],
    registry=REGISTRY
)

LLM_LATENCY = Histogram(
    'eidos_llm_latency_seconds',
    'LLM request latency',
    ['provider', 'action_type'],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0],
    registry=REGISTRY
)

LLM_TOKENS = Counter(
    'eidos_llm_tokens_total',
    'Total tokens used',
    ['provider', 'type'],
    registry=REGISTRY
)

LLM_COST = Counter(
    'eidos_llm_cost_usd_total',
    'Total LLM cost in USD',
    ['provider'],
    registry=REGISTRY
)

LLM_CIRCUIT_BREAKER = Gauge(
    'eidos_llm_circuit_breaker_state',
    'Circuit breaker state (0=closed, 1=open, 2=half-open)',
    ['provider'],
    registry=REGISTRY
)

# Temporal Store MCP
TEMPORAL_MCP_REQUESTS = Counter(
    'eidos_temporal_mcp_requests_total',
    'Total MCP requests to temporal store',
    ['tool', 'status'],
    registry=REGISTRY
)

# PRERS Feedback
PRERS_FEEDBACK_UPDATES = Counter(
    'eidos_prers_feedback_updates_total',
    'Total PRERS feedback updates',
    ['dimension', 'trigger'],
    registry=REGISTRY
)

PRERS_FEEDBACK_SKIPPED = Counter(
    'eidos_prers_feedback_skipped_total',
    'Total PRERS feedback skipped',
    ['dimension', 'reason'],
    registry=REGISTRY
)

# Phi Monitor
PHI_COMPUTATION = Counter(
    'eidos_phi_computation_total',
    'Total phi computations',
    ['status'],
    registry=REGISTRY
)

PHI_LATENCY = Histogram(
    'eidos_phi_latency_seconds',
    'Phi computation latency',
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0],
    registry=REGISTRY
)

PHI_VALUE = Gauge(
    'eidos_phi_value',
    'Current phi value',
    registry=REGISTRY
)

# Shadow Simulator
SHADOW_SIM_RUNS = Counter(
    'eidos_shadow_sim_runs_total',
    'Total shadow simulator runs',
    ['status'],
    registry=REGISTRY
)

SHADOW_SIM_LATENCY = Histogram(
    'eidos_shadow_sim_latency_seconds',
    'Shadow simulator latency',
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
    registry=REGISTRY
)

# LLM Cost Tracker
LLM_COST_DAILY = Gauge(
    'eidos_llm_cost_daily_usd',
    'Current daily LLM cost in USD',
    registry=REGISTRY
)

LLM_COST_MONTHLY = Gauge(
    'eidos_llm_cost_monthly_usd',
    'Current monthly LLM cost in USD',
    registry=REGISTRY
)

LLM_BUDGET_STATUS = Gauge(
    'eidos_llm_budget_status',
    'Budget status (0=OK, 1=WARNING, 2=EXCEEDED)',
    ['period'],
    registry=REGISTRY
)

# System Health
SERVICE_UPTIME = Gauge(
    'eidos_service_uptime_seconds',
    'Service uptime in seconds',
    ['service'],
    registry=REGISTRY
)

SERVICE_MEMORY = Gauge(
    'eidos_service_memory_bytes',
    'Service memory usage in bytes',
    ['service', 'type'],
    registry=REGISTRY
)

SERVICE_CPU = Gauge(
    'eidos_service_cpu_percent',
    'Service CPU usage percent',
    ['service'],
    registry=REGISTRY
)

# Database connections
DB_CONNECTIONS = Gauge(
    'eidos_db_connections_active',
    'Active database connections',
    ['service', 'database'],
    registry=REGISTRY
)

# =============================================================================
# Metrics Server Helper
# =============================================================================

from aiohttp import web
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
import asyncio

class MetricsServer:
    """Simple metrics HTTP server for Prometheus scraping."""
    
    def __init__(self, port: int = 9090, host: str = '0.0.0.0'):
        self.port = port
        self.host = host
        self.app = web.Application()
        self.app.router.add_get('/metrics', self.metrics_handler)
        self.app.router.add_get('/health', self.health_handler)
        self.runner: Optional[web.AppRunner] = None
    
    async def metrics_handler(self, request: web.Request) -> web.Response:
        """Prometheus metrics endpoint."""
        body = generate_latest(REGISTRY)
        # CONTENT_TYPE_LATEST includes charset which aiohttp doesn't allow in content_type
        return web.Response(
            body=body,
            content_type="text/plain; version=0.0.4"
        )
    
    async def health_handler(self, request: web.Request) -> web.Response:
        """Health check endpoint."""
        return web.json_response({'status': 'healthy', 'service': 'metrics'})
    
    async def start(self) -> 'MetricsServer':
        """Start the metrics server."""
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, self.host, self.port)
        await site.start()
        return self
    
    async def stop(self):
        """Stop the metrics server."""
        if self.runner:
            await self.runner.cleanup()


# Global metrics server instance
_metrics_server: Optional[MetricsServer] = None


async def start_metrics_server(port: int = 9090) -> MetricsServer:
    """Start global metrics server."""
    global _metrics_server
    _metrics_server = MetricsServer(port)
    await _metrics_server.start()
    return _metrics_server


async def stop_metrics_server():
    """Stop global metrics server."""
    global _metrics_server
    if _metrics_server:
        await _metrics_server.stop()
        _metrics_server = None