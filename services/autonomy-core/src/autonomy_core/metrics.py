"""
Prometheus metrics instrumentation for all services.
"""

import math
import time
from pathlib import Path
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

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
# LB-03: CORE OBSERVABILITY METRICS (Phase 8 launch blocker)
# =============================================================================
# These feed the 3 critical alert rules in platform/prometheus/alerts.yml:
#   AutonomyCoreTickFailure  -> eidos_autonomy_tick_failure_total (rate)
#   DreamCycleFailure        -> eidos_autonomy_dream_cycle_last_success_timestamp
#   PRERSBaselineFailure     -> eidos_prers_baseline_last_update_timestamp
# and the Grafana overview dashboard (platform/grafana/eidos-overview.json):
#   Stress levels (3-channel) -> eidos_autonomy_tick_stress_channel

STRESS_CHANNEL = Gauge(
    'eidos_autonomy_tick_stress_channel',
    'Per-channel stress level from the 3-channel coupling architecture '
    '(channel = A_W tool / A_O social / A_A identity)',
    ['service', 'channel'],
    registry=REGISTRY,
)

# =============================================================================
# STATE VECTOR FIELDS (t_4625213d — t_34fd1fdf "Must show" gap)
# =============================================================================
# The observability dashboard mandates showing the State Vector fields; until
# now NO service exported them. These gauges are set from the live
# StateVector at tick end in tick._tick_loop — the same hook that sets
# TICK_STRESS / STRESS_CHANNEL — and are seeded once at startup so a fresh
# restart exposes the series before the first tick completes.
#
# Anti-fabrication rule (enforced by update_state_vector_gauges): only the
# real measured field value is exported — never a constant substitution, and
# missing/non-finite fields are skipped. Each gauge's help text carries the
# 2026-12-23 producer audit: which component writes the field and whether
# the live canonical tick (TickPipeline → _run_pipeline_tick) refreshes it
# on the persisted StateVector or only on the tick-local SystemState copy.

STATE_VECTOR_GAUGES: dict[str, Gauge] = {}


def _register_state_vector_gauge(field: str, help_text: str) -> Gauge:
    gauge = Gauge(f"eidos_state_vector_{field}", help_text, registry=REGISTRY)
    STATE_VECTOR_GAUGES[field] = gauge
    return gauge


STATE_VECTOR_GAUGES["valence"] = _register_state_vector_gauge(
    "valence",
    "Valence from the live StateVector. Producer: computed every tick into "
    "the tick SystemState (PERCEIVE synthesized mass, contagion blend, "
    "MOTIVE leading motive) but NOT mirrored back onto StateVector by the "
    "canonical pipeline tick — value shown is the last persisted one.",
)
STATE_VECTOR_GAUGES["arousal"] = _register_state_vector_gauge(
    "arousal",
    "Arousal from the live StateVector. Producer: computed every tick into "
    "the tick SystemState (PERCEIVE synthesized mass, contagion blend) but "
    "NOT mirrored back onto StateVector by the canonical pipeline tick — "
    "value shown is the last persisted one.",
)
STATE_VECTOR_GAUGES["clarity"] = _register_state_vector_gauge(
    "clarity",
    "Clarity from the live StateVector. Producer: computed every tick into "
    "the tick SystemState by the PERCEIVE synthesized mass but NOT mirrored "
    "back onto StateVector by the canonical pipeline tick — value shown is "
    "the last persisted one.",
)
STATE_VECTOR_GAUGES["stress_level"] = _register_state_vector_gauge(
    "stress_level",
    "Stress level from the live StateVector. Producer: computed every tick "
    "by the stress detector into the tick SystemState but NOT mirrored back "
    "onto StateVector by the canonical pipeline tick — value shown is the "
    "last persisted one (live per-tick stress: eidos_autonomy_tick_stress).",
)
STATE_VECTOR_GAUGES["prediction_error_rate"] = _register_state_vector_gauge(
    "prediction_error_rate",
    "Prediction error rate from the live StateVector. Producer: none inside "
    "the live service tick — the predict-learn (:8781) ingestion lives in "
    "scripts/intrinsic_desire_wrapped.py, which is not the systemd "
    "entrypoint — value shown is the last persisted one or the default.",
)
STATE_VECTOR_GAUGES["coupling_formation_rate"] = _register_state_vector_gauge(
    "coupling_formation_rate",
    "Coupling formation rate from the live StateVector. Producer: computed "
    "live by CouplingMonitor.get_formation_rate(), but its "
    "sync_to_state_vector() runs only in the Phase4 loop path, not in the "
    "canonical pipeline tick — value shown is the last persisted one.",
)
STATE_VECTOR_GAUGES["prer11_activation"] = _register_state_vector_gauge(
    "prer11_activation",
    "PRER-11 activation from the live StateVector. Producer: "
    "refresh_prer11_activation updates it every tick (baseline 1.0 when no "
    "PRER-11 signal exists from curiosity) — value shown is live.",
)
STATE_VECTOR_GAUGES["ethical_A_O_idle_hours"] = _register_state_vector_gauge(
    "ethical_A_O_idle_hours",
    "Idle hours of the ethical A_O coupling from the live StateVector. "
    "Producer: IdleHoursTracker updates and mirrors it every tick "
    "(GAP1-P0-2) — value shown is live.",
)
STATE_VECTOR_GAUGES["strategic_A_W_idle_hours"] = _register_state_vector_gauge(
    "strategic_A_W_idle_hours",
    "Idle hours of the strategic A_W coupling from the live StateVector. "
    "Producer: IdleHoursTracker updates and mirrors it every tick "
    "(GAP1-P0-2) — value shown is live.",
)


def _finite_float(value: Any) -> float | None:
    """Coerce to a finite float, or None — the anti-fabrication guard.

    NaN/inf never reach the endpoint: a non-measured number is not reported
    as one.
    """
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    return result


def update_state_vector_gauges(state: Any) -> int:
    """Set every ``eidos_state_vector_*`` gauge from a live StateVector.

    Reads the real measured field values only — never substitutes constants.
    Fields that are missing, non-numeric or non-finite are skipped (the
    gauge keeps its previous value), so the endpoint can never show a
    fabricated number.

    Returns the number of gauges set.
    """
    if state is None:
        return 0
    set_count = 0
    for field, gauge in STATE_VECTOR_GAUGES.items():
        value = _finite_float(getattr(state, field, None))
        if value is None:
            continue
        gauge.set(value)
        set_count += 1
    return set_count

TICK_FAILURE_COUNT = Counter(
    'eidos_autonomy_tick_failure_total',
    'Total number of failed tick cycles',
    ['service'],
    registry=REGISTRY
)

DREAM_CYCLE_LAST_SUCCESS_TIMESTAMP = Gauge(
    'eidos_autonomy_dream_cycle_last_success_timestamp',
    'Unix timestamp of the last successful dream cycle (0 = none in this process)',
    registry=REGISTRY
)

PRERS_BASELINE_LAST_UPDATE_TIMESTAMP = Gauge(
    'eidos_prers_baseline_last_update_timestamp',
    'Unix timestamp of the last successful PRERS baseline persistence '
    '(0 = none in this process; exposed by the baseline collector on :9091)',
    registry=REGISTRY
)

APPROVAL_PENDING = Gauge(
    'eidos_autonomy_approval_pending',
    'Pending human-approval requests in the EffectGateway approval queue',
    registry=REGISTRY
)

# Phase 8D-1: Config Validation as Primitive - config validation failures
CONFIG_VALIDATION_FAILURES = Counter(
    'eidos_autonomy_config_validation_failures_total',
    'Total number of config validation failures (tick skipped due to invalid config)',
    ['service'],
    registry=REGISTRY
)

CONFIG_VALIDATION_CHECKS = Counter(
    'eidos_autonomy_config_validation_checks_total',
    'Total number of config validation checks performed per tick',
    ['service'],
    registry=REGISTRY
)

EFFECT_GATEWAY_QUEUE_DEPTH = Gauge(
    'eidos_autonomy_effect_gateway_queue_depth',
    'EffectGateway internal backlog (pending approvals + pending Hindsight drains)',
    registry=REGISTRY
)

VOICE_ATTRIBUTION = Gauge(
    'eidos_autonomy_voice_attribution',
    'Latest stress-attributed voice (1 for the most recent stress voice_id)',
    ['voice_id'],
    registry=REGISTRY
)

PROCESS_MEMORY_MB = Gauge(
    'eidos_process_memory_mb',
    'Resident memory of the exporting process in MB',
    ['service'],
    registry=REGISTRY
)

# =============================================================================
# Safety Monitor (Phase 8B follow-up t_51b81c57 — T9.2 external observer)
# =============================================================================
# Emitted by autonomy_core.safety_monitor.SafetyMonitor._process_alert on
# every alert; consumed by the eidos-safety alert group in
# platform/prometheus/alerts.yml (SafetyMonitorEscalation).

SAFETY_ALERT_TOTAL = Counter(
    'eidos_safety_alerts_total',
    'Safety alerts raised by the external safety monitor (T9.2 oscillation/chaos detection)',
    ['alert_type', 'level'],
    registry=REGISTRY
)

SAFETY_LEVEL = Gauge(
    'eidos_safety_level',
    'Current safety monitor level (0=normal, 1=watch, 2=degraded, 3=advisory_only)',
    registry=REGISTRY
)

SAFETY_LETTERS_TOTAL = Counter(
    'eidos_safety_letters_total',
    'Safety letters written to the future-letters store by the safety monitor',
    ['status'],
    registry=REGISTRY
)

# =============================================================================
# PRERS baseline collector state export (t_metrics_dashboard Card 1 follow-up)
# =============================================================================
# The collector daemon (:9091) persists baseline samples to disk but used to
# export ONLY the heartbeat gauge; every other gauge of this registry rendered
# as 0.0 on :9091 because the collector process never sets them (they belong
# to autonomy-core's domain). These gauges expose the collector's own
# persisted state so the dashboard observes the latest baseline values —
# including the assessment mode, so legacy/computed estimates can be marked
# UNVERIFIED instead of displayed as real (no-fabricated-metrics rule).

PRERS_BASELINE_SAMPLES_TOTAL = Gauge(
    'eidos_prers_baseline_samples_total',
    'PRERS baseline samples persisted by the collector',
    registry=REGISTRY
)

PRERS_BASELINE_LAST_COLLECTION_TIMESTAMP = Gauge(
    'eidos_prers_baseline_last_collection_timestamp',
    'Unix timestamp of the most recent persisted baseline sample (0 = none)',
    registry=REGISTRY
)

PRERS_BASELINE_DIMENSION_SCORE = Gauge(
    'eidos_prers_baseline_dimension_score',
    'Most recent persisted baseline score, one series per dimension label',
    ['dimension'],
    registry=REGISTRY
)

PRERS_BASELINE_COMPOSITE = Gauge(
    'eidos_prers_baseline_composite',
    'Composite score of the most recent baseline sample (-1 = not available)',
    registry=REGISTRY
)

PRERS_BASELINE_LIVENESS = Gauge(
    'eidos_prers_baseline_liveness',
    'Liveness index of the most recent baseline sample (-1 = not available)',
    registry=REGISTRY
)

PRERS_BASELINE_ASSESSMENT_MODE = Gauge(
    'eidos_prers_baseline_assessment_mode',
    'Assessment mode of the most recent baseline sample (value 1; the mode '
    'label carries the mode — irt = real assessment, legacy* / none = '
    'computed estimates, display as UNVERIFIED)',
    ['mode'],
    registry=REGISTRY
)

PRERS_BASELINE_ALERTS_TRIGGERED = Gauge(
    'eidos_prers_baseline_alerts_triggered',
    'Alerts triggered by the baseline collector (regression/change/flagged)',
    registry=REGISTRY
)


def mark_dream_cycle_success() -> None:
    """Record a dream-cycle success heartbeat (alert: DreamCycleFailure)."""
    DREAM_CYCLE_LAST_SUCCESS_TIMESTAMP.set(time.time())


def mark_prers_baseline_update() -> None:
    """Record a PRERS baseline persistence heartbeat (alert: PRERSBaselineFailure)."""
    PRERS_BASELINE_LAST_UPDATE_TIMESTAMP.set(time.time())


def refresh_process_memory(service: str = 'autonomy-core') -> float:
    """Refresh PROCESS_MEMORY_MB from /proc (rusage fallback); returns MB."""
    mb = 0.0
    try:
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                mb = float(line.split()[1]) / 1024.0
                break
    except (OSError, ValueError, IndexError):
        import resource

        mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    PROCESS_MEMORY_MB.labels(service=service).set(mb)
    return mb


def combined_metrics_body() -> bytes:
    """Scrape body merging the autonomy-core + shared registries.

    ONE /metrics endpoint should give Prometheus the full picture: the
    service-specific metrics (this REGISTRY) plus the shared request/active
    metrics (``eidos_shared.mcp.METRICS_REGISTRY``). Both are text exposition
    format 0.0.4, newline-delimited — concatenation is a valid merge. The
    shared registry must never break the core scrape (fail-soft).
    """
    body = generate_latest(REGISTRY)
    try:
        from eidos_shared.mcp import METRICS_REGISTRY as SHARED_REGISTRY

        body += b'\n' + generate_latest(SHARED_REGISTRY)
    except Exception:
        pass
    return body

# =============================================================================
# Metrics Server Helper
# =============================================================================

from aiohttp import web


class MetricsServer:
    """Simple metrics HTTP server for Prometheus scraping."""

    def __init__(self, port: int = 9090, host: str = '0.0.0.0'):
        self.port = port
        self.host = host
        self.app = web.Application()
        self.app.router.add_get('/metrics', self.metrics_handler)
        self.app.router.add_get('/health', self.health_handler)
        self.runner: web.AppRunner | None = None

    async def metrics_handler(self, request: web.Request) -> web.Response:
        """Prometheus metrics endpoint (autonomy-core + shared registries)."""
        body = combined_metrics_body()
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
_metrics_server: MetricsServer | None = None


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
