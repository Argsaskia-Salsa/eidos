import asyncio
import os
import signal
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import websockets
from eidos_shared.logging import setup_logging
from eidos_shared.mcp import add_metrics_routes, create_starlette_metrics_middleware
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.staticfiles import StaticFiles

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig, load_config
from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.coupling_factory import CouplingFactory
from autonomy_core.coupling_monitor import CouplingMonitor
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.effect_gateway import EffectGateway, EffectGatewayConfig
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import GoalPursuitMonitor
from autonomy_core.governance import (
    ComponentContractRegistry,
    ComponentContractValidator,
    GovernanceEngine,
    get_invariant_enforcer,
    get_tool_registry,
)
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.generative_core import GenerativeCore, attach_generative_core
from autonomy_core.mcp_client import (
    ApperceptionClient,
    CuriosityClient,
    IdentityClient,
    PredictLearnClient,
    ReflexdClient,
    TemporalStoreClient,
)
from autonomy_core.meaning import MeaningGenerationEngine
from autonomy_core.metrics import (
    ACTIVE_GOALS,
    APPROVAL_PENDING,
    DESIRE_CYCLE_COUNT,
    DREAM_CYCLE_COUNT,
    EFFECT_GATEWAY_QUEUE_DEPTH,
    STRESS_CHANNEL,
    TICK_COHERENCE,
    TICK_COUNT,
    TICK_DURATION,
    TICK_FAILURE_COUNT,
    TICK_STRESS,
    VOICE_ATTRIBUTION,
    mark_dream_cycle_success,
    refresh_process_memory,
    start_metrics_server,
    stop_metrics_server,
    update_state_vector_gauges,
)
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.outcome_ledger import get_outcome_ledger
from autonomy_core.phase4_tick import Phase4TickLoop, Phase4TickResult
from autonomy_core.reality_test import RealityTest
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.session_context import SessionContextLoader
from autonomy_core.social_model import SocialModel
from autonomy_core.state import create_state_vector
from autonomy_core.stress import CouplingStressDetector, StressDetector
from autonomy_core.teleological_persistence import create_teleological_persistence
from autonomy_core.tick_pipeline import build_default_registry

logger = setup_logging("autonomy-core", log_level="INFO")

# Event types for monitoring
EVENT_TYPES = [
    "tick_started", "tick_completed", "stress_detected", "apperception_called",
    "apperception_result", "desire_cycle", "goal_generated", "predictive_plans",
    "governance_check", "action_executed", "learning_step", "state_persisted",
    "dream_cycle_triggered", "error", "shutdown", "curiosity_cycle_run"
]

# WebSocket clients for event streaming
_ws_clients: set = set()


async def _broadcast_event(event_type: str, payload: dict, meta: dict | None = None):
    """Broadcast event to all connected WebSocket clients."""
    if not _ws_clients:
        print(f"[DEBUG] No WS clients connected, skipping broadcast: {event_type}")
        return

    print(f"[DEBUG] Broadcasting {event_type} to {len(_ws_clients)} clients")

    import json
    event = {
        "type": "event",
        "event_type": event_type,
        "payload": payload,
        "meta": meta or {"ts": time.time()}
    }
    event_str = json.dumps(event)

    for ws in list(_ws_clients):
        try:
            await ws.send(event_str)
            print("[DEBUG] Sent event to client")
        except Exception as e:
            print(f"[DEBUG] Error sending to client: {e}")
            _ws_clients.discard(ws)


async def run_tick(
    core: AutonomousCore, external_input: dict[str, Any] | None = None
) -> TickResult | Phase4TickResult:
    """Execute a single tick of the autonomy core.

    Phase 7.11: when the core carries a TickPipeline (wired by
    ``create_core``), the TickPipeline IS the canonical tick — all 11 steps
    execute in order. Falls back to Phase4TickLoop (Phase 4.15) or
    legacy ``autonomous_tick`` for backward compatibility.
    """
    # Phase 7.11: TickPipeline is the canonical tick entrypoint
    if getattr(core, "tick_pipeline", None) is not None:
        return await core.autonomous_tick(external_input)

    phase4_loop = getattr(core, "phase4_loop", None)
    if isinstance(phase4_loop, Phase4TickLoop):
        return await phase4_loop.run_tick(external_input)
    return await core.autonomous_tick(external_input)


async def create_core(config: AutonomyConfig | None = None) -> AutonomousCore:
    """Factory to create fully wired AutonomousCore."""
    if config is None:
        config_path = Path(__file__).parent.parent.parent / "config.yaml"
        config = load_config(config_path if config_path.exists() else None)

    state, persistence = create_state_vector(config)

    motive_hierarchy = MotiveHierarchy(soul_manager=None, coupling_monitor=None)

    # Teleological Layer (Phase 3.8): shared instances wired into core + agenda.
    goal_monitor = GoalPursuitMonitor()
    goal_generator = AutonomousGoalGenerator()
    meaning_engine = MeaningGenerationEngine()

    # Phase 3.8.4: TeleologicalPersistence.load_snapshot() at service startup —
    # the constructor performs the initial load from TELEOLOGICAL_STORAGE_PATH,
    # restoring motive hierarchy signatures, active goals, and the meaning store
    # from the previous session. AutonomousCore.__init__ then syncs the loaded
    # goals into the agenda (restart continuity).
    teleological_persistence = create_teleological_persistence(
        motive_hierarchy=motive_hierarchy,
        goal_generator=goal_generator,
        goal_monitor=goal_monitor,
        meaning_engine=meaning_engine,
    )

    agenda = AgendaEngine(config=config, goal_monitor=goal_monitor)
    desire_engine = IntrinsicDesireEngine(config)

    # Initialize tool registry for governance (config-driven policy path;
    # None = package default config/policies/tools.yaml)
    tool_registry = get_tool_registry(config.tool_policy_path)

    governance = GovernanceEngine(config, tool_registry=tool_registry)

    # Epic 7.10.2: Maat governance startup validation — registers the default
    # voice contracts (Miyuki ethical floor, Erika tactical bounds), wires the
    # per-tick voice_ethical_floor invariant, and blocks service startup on
    # invariant violation (fail-closed).
    governance.validate_startup()

    stress_detector = StressDetector(config)

    apperception_client = ApperceptionClient(
        base_url=config.apperception_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    )
    predict_learn_client = PredictLearnClient(
        base_url=config.predict_learn_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    )
    reflexd_client = ReflexdClient(
        base_url=config.reflexd_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    )
    temporal_store_client = TemporalStoreClient(
        base_url=config.temporal_store_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    )
    curiosity_client = CuriosityClient(
        base_url=config.curiosity_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    ) if config.curiosity_enabled else None
    identity_client = IdentityClient(
        base_url=config.identity_mcp_url,
        timeout=config.mcp_timeout,
        max_retries=config.mcp_max_retries,
    )

    core = AutonomousCore(
        config=config,
        agenda_engine=agenda,
        desire_engine=desire_engine,
        motive_hierarchy=motive_hierarchy,
        governance_engine=governance,
        stress_detector=stress_detector,
        state_vector=state,
        state_persistence=persistence,
        apperception_client=apperception_client,
        predict_learn_client=predict_learn_client,
        reflexd_client=reflexd_client,
        temporal_store_client=temporal_store_client,
        curiosity_client=curiosity_client,
        identity_client=identity_client,
        goal_monitor=goal_monitor,
        teleological_persistence=teleological_persistence,
        goal_generator=goal_generator,
        meaning_engine=meaning_engine,
    )

    # ------------------------------------------------------------------
    # Phase 4.15: wire ALL Phase 4 modules into the tick loop and attach
    # it to the core. run_tick() dispatches to core.phase4_loop when a
    # real Phase4TickLoop is present (the full loop IS the tick).
    # ------------------------------------------------------------------
    reality_testing = RealityTestingLayer(config=config)
    social_model = SocialModel(config=config)
    rumination_detector = RuminationDetector(config=config)
    self_efficacy_tracker = SelfEfficacyTracker(config=config)
    coupling_monitor = CouplingMonitor(config)
    coupling_factory = CouplingFactory(config)
    phase4_stress_detector = CouplingStressDetector(
        config,
        reality_testing=reality_testing,
        social_model=social_model,
        soul_manager=None,
        self_efficacy_tracker=self_efficacy_tracker,
        rumination_detector=rumination_detector,
    )
    phase4_reality_test = RealityTest(
        config=config,
        reality_testing=reality_testing,
        social_model=social_model,
        soul_manager=None,
        stress_detector=phase4_stress_detector,
        self_efficacy_tracker=self_efficacy_tracker,
    )
    # EffectGateway shares the governance ToolRegistry (single policy source,
    # tools.yaml) and gets a gateway-scoped ThreeFilter (G1 §3 fail-closed).
    phase4_effect_gateway = EffectGateway(
        EffectGatewayConfig(),
        registry=tool_registry,
        three_filter=ThreeFilter(tool_registry),
    )
    core.phase4_loop = Phase4TickLoop(
        config=config,
        state_vector=state,
        state_persistence=persistence,
        stress_detector=phase4_stress_detector,
        reality_testing=reality_testing,
        social_model=social_model,
        coupling_monitor=coupling_monitor,
        rumination_detector=rumination_detector,
        self_efficacy_tracker=self_efficacy_tracker,
        reality_test=phase4_reality_test,
        effect_gateway=phase4_effect_gateway,
        motive_hierarchy=MotiveHierarchy(
            soul_manager=None, coupling_monitor=coupling_monitor
        ),
        goal_generator=goal_generator,
        goal_monitor=goal_monitor,
        agenda_engine=agenda,
        meaning_engine=meaning_engine,
        teleological_persistence=teleological_persistence,
        apperception_client=apperception_client,
        predict_learn_client=predict_learn_client,
        # GAP1-P1-4: PRER-11 activation tracking reads the curiosity drive
        # from the curiosity service (8790) during the PERCEIVE step.
        curiosity_client=curiosity_client,
        # Phase 5.8.6.1: session identity snapshot hydration at tick startup
        # (~/.hermes/session_context/identity.md -> StateVector.session_identity).
        session_context=SessionContextLoader(),
    )

    # ------------------------------------------------------------------
    # Phase 7.11: wire TickPipeline, GenerativeCore, and OutcomeLedger
    # ------------------------------------------------------------------
    # The TickPipeline replaces Phase4TickLoop as the canonical tick entrypoint.
    # We reuse the Phase 4 components (coupling_monitor, reality_test, effect_gateway)
    # and add the governance contract_validator for the bankruptcy gate.
    forward_model = predict_learn_client  # PredictLearnClient serves as forward model
    core.setup_pipeline_integration(
        coupling_monitor=coupling_monitor,
        coupling_factory=coupling_factory,
        reality_test=phase4_reality_test,
        effect_gateway=phase4_effect_gateway,
        forward_model=forward_model,
        soul_manager=None,
        contract_validator=governance.contract_validator if hasattr(governance, 'contract_validator') else None,
    )

    # Phase 2 §13.2: component contract validation at startup.
    # Register the component instances this service actually owns so the
    # fail-closed validator checks real wiring; contracts marked
    # `status: deferred` in components.yaml (owned by external services or
    # future phases) are contract-graph validated only.
    component_instances: dict[str, Any] = {
        "MotiveHierarchy": motive_hierarchy,
        "StateVector": state,
        "ToolRegistry": tool_registry,
        "ContractValidator": governance.contract_validator,
        "ThreeFilter": governance.three_filter,
        "EthicsGate": governance.ethics_gate,
        "InvariantEnforcer": get_invariant_enforcer(),
    }
    try:
        contract_registry = ComponentContractRegistry(config.contracts_dir)
        validator = ComponentContractValidator(contract_registry, component_instances)
        validation_result = validator.validate_all()
        if not validation_result.all_passed:
            logger.error(
                f"Component contract validation FAILED: "
                f"{validation_result.failed_count}/{validation_result.total_components} "
                f"components failed "
                f"(per-action governance remains fail-closed)"
            )
            for name, result in validation_result.component_results.items():
                if not result.passed:
                    logger.error(f"  {name}: {result.errors}")
        else:
            logger.info(
                f"Component contract validation PASSED: "
                f"{validation_result.passed_count}/{validation_result.total_components} components "
                f"(deferred, graph-only: "
                f"{', '.join(validation_result.deferred_components) or 'none'})"
            )
    except Exception as e:
        logger.error(
            f"Component contract validation error: {e} (per-action governance remains fail-closed)"
        )

    return core


async def _tick_loop(core, config, stop_event):
    """Background task that runs the autonomy tick loop."""
    tick_interval = config.tick_interval

    # t_4625213d: seed the StateVector field gauges once from the persisted
    # state so /metrics exposes the series immediately after a restart,
    # before the first tick completes. Fail-soft — observability must never
    # break the loop.
    _sv_state = getattr(core, "state", None)
    if _sv_state is not None:
        try:
            update_state_vector_gauges(_sv_state)
        except Exception:
            pass

    while not stop_event.is_set():
        # LB-02: reconcile approval resolutions (CLI/external processes) BEFORE
        # the tick so human decisions take effect without a restart: approved
        # actions get single-use gate-cache grants, denials/expiries feed the
        # quarantine backoff. Fail-soft: a reconcile error never blocks a tick.
        _gateway = getattr(core, "effect_gateway", None) or getattr(
            getattr(core, "phase4_loop", None), "effect_gateway", None
        )
        if _gateway is not None:
            try:
                _gateway.process_pending_approvals()
            except Exception as e:
                logger.warning("approval_reconcile_error: %s", e)

        start = datetime.now(UTC)
        try:
            result = await run_tick(core)

            # Record metrics
            TICK_COUNT.labels(service='autonomy-core').inc()
            tick_duration = (datetime.now(UTC) - start).total_seconds()
            TICK_DURATION.labels(service='autonomy-core').observe(tick_duration)
            stress_level = result.stress_signal.level if result.stress_signal and result.stress_signal.level is not None else 0.0
            TICK_STRESS.labels(service='autonomy-core').set(stress_level)
            # LB-03: per-channel stress breakdown (3-channel coupling
            # architecture A_W/A_O/A_A) for the Grafana stress panel.
            # compute_channel_levels() is a pure read of the current state;
            # fail-soft — observability must never break the tick.
            _stress_det = getattr(getattr(core, "phase4_loop", None), "stress_detector", None)
            if _stress_det is not None and hasattr(_stress_det, "compute_channel_levels"):
                try:
                    for _ch, _ch_level in _stress_det.compute_channel_levels().items():
                        STRESS_CHANNEL.labels(service='autonomy-core', channel=_ch).set(float(_ch_level))
                except Exception:
                    pass
            coherence_val = result.coherence if result.coherence is not None else 0.0
            TICK_COHERENCE.labels(service='autonomy-core').set(coherence_val)
            ACTIVE_GOALS.labels(service='autonomy-core').set(len(core.agenda.active_goals) if hasattr(core.agenda, 'active_goals') else 0)

            # PRERS system_state feed (variant B, Card 1 finding #1): push the
            # live tick state so the hourly baseline collector assesses against
            # real metrics instead of falling back to the legacy constant vector.
            # coherence is passed through as-is: None (degraded pipeline PERCEIVE)
            # omits the key — a missing measurement is never reported as 0.0.
            # Fail-soft: the feed must never break a tick.
            try:
                from autonomy_core.prers_state_feed import write_snapshot

                # Refresh ApperceptionClient PRERS metrics cache before snapshot
                apperception_client = getattr(core, "apperception_client", None)
                if apperception_client is not None and hasattr(apperception_client, "refresh_prers_metrics"):
                    try:
                        await apperception_client.refresh_prers_metrics()
                    except Exception:
                        pass  # fail-soft: cache refresh must not break the tick

                write_snapshot(core, coherence=result.coherence)
            except Exception as exc:
                logger.debug("prers_state_feed hook error (fail-soft): %s", exc)

            if result.desire_cycle_run:
                DESIRE_CYCLE_COUNT.labels(service='autonomy-core').inc()

            if result.dream_cycle_triggered:
                DREAM_CYCLE_COUNT.labels(service='autonomy-core', status='triggered').inc()
            elif hasattr(result, 'dream_cycle_completed') and result.dream_cycle_completed:
                DREAM_CYCLE_COUNT.labels(service='autonomy-core', status='completed').inc()

            # LB-03: dream-cycle heartbeat (alert: DreamCycleFailure)
            if result.dream_cycle_triggered or (
                hasattr(result, 'dream_cycle_completed') and result.dream_cycle_completed
            ):
                mark_dream_cycle_success()

            # LB-03: EffectGateway approval gauges + voice attribution + memory
            _lb03_gateway = getattr(core, "effect_gateway", None) or getattr(
                getattr(core, "phase4_loop", None), "effect_gateway", None
            )
            if _lb03_gateway is not None:
                try:
                    _gw_metrics = _lb03_gateway.get_metrics()
                    _pending = _gw_metrics.get("pending_approvals", 0)
                    APPROVAL_PENDING.set(_pending)
                    EFFECT_GATEWAY_QUEUE_DEPTH.set(
                        _pending + _gw_metrics.get("hindsight_pending", 0)
                    )
                except Exception:
                    pass  # observability must never break the tick
            if result.stress_signal is not None and getattr(
                result.stress_signal, "voice_id", None
            ):
                VOICE_ATTRIBUTION.labels(
                    voice_id=result.stress_signal.voice_id
                ).set(1)
            refresh_process_memory('autonomy-core')

            # t_4625213d: StateVector field gauges (dashboard "Must show" gap).
            # Same hook as the other tick gauges. Read the live StateVector:
            # core.state is the canonical handle; when the Phase4 loop runs it
            # SYNC-INs a freshly loaded vector each tick, so prefer its state
            # when present. Fail-soft — observability must never break the tick.
            _sv_state = getattr(core, "state", None)
            _p4_state = getattr(getattr(core, "phase4_loop", None), "state", None)
            if _p4_state is not None:
                _sv_state = _p4_state
            if _sv_state is not None:
                try:
                    update_state_vector_gauges(_sv_state)
                except Exception:
                    pass

            # Broadcast tick completion event
            await _broadcast_event("tick_completed", {
                "tick": result.tick_count,
                "stress": stress_level,
                "coherence": coherence_val,
                "goals": result.goals_generated,
                "action": result.top_action,
                "duration_ms": (datetime.now(UTC) - start).total_seconds() * 1000,
                "curiosity_cycle_run": result.curiosity_cycle_run,
            })

            logger.info(
                "tick_completed",
                tick=result.tick_count,
                stress=stress_level,
                coherence=coherence_val,
                goals=result.goals_generated,
                action=result.top_action,
                duration_ms=(datetime.now(UTC) - start).total_seconds() * 1000,
            )

        except Exception as e:
            # LB-03: tick failure counter (alert: AutonomyCoreTickFailure —
            # rate > 1% over 5m; a single fail-soft step error stays below).
            TICK_FAILURE_COUNT.labels(service='autonomy-core').inc()
            logger.exception("tick_error")
            await _broadcast_event("error", {"error": str(e), "tick": core.tick_count})

        next_tick = datetime.now(UTC)
        elapsed = (next_tick - start).total_seconds()
        sleep_time = max(0, config.tick_interval - elapsed)

        if sleep_time > 0:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_time)
            except TimeoutError:
                pass


# WebSocket server for monitoring (using websockets library directly)
async def _monitor_ws_server(websocket):
    """Handle WebSocket connections for monitoring."""
    _ws_clients.add(websocket)
    print(f"[DEBUG] WS client connected, total clients: {len(_ws_clients)}")
    try:
        import json
        await websocket.send(json.dumps({"type": "connected", "event_types": EVENT_TYPES}))
        async for message in websocket:
            print(f"[DEBUG] Received from client: {message}")
    except Exception as e:
        print(f"[DEBUG] WS client error: {e}")
    finally:
        _ws_clients.discard(websocket)
        print(f"[DEBUG] WS client disconnected, remaining clients: {len(_ws_clients)}")


async def apperception_metrics_fetch_loop(
    core, stop_event: asyncio.Event, fetch_interval: float = 60.0
) -> None:
    """Background fetch for apperception PRERS metrics with 60s TTL cache (OP-05).

    Fetches immediately on start, then once per *fetch_interval* seconds until
    *stop_event* is set. Fail-soft: fetch errors are logged and retried on the
    next interval, never fatal.
    """
    # Initial fetch
    try:
        await core.fetch_apparition_metrics()
    except Exception:
        pass  # fail-soft: initial fetch failure is ok
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=fetch_interval)
        except TimeoutError:
            pass
        if stop_event.is_set():
            break
        try:
            await core.fetch_apparition_metrics()
        except Exception as exc:
            logger.debug("apperception metrics background fetch error (fail-soft): %s", exc)


async def run_service(config: AutonomyConfig | None = None) -> None:
    """Run the autonomy core as a service with monitoring HTTP server."""
    if config is None:
        config_path = Path(__file__).parent.parent.parent / "config.yaml"
        config = load_config(config_path if config_path.exists() else None)

    logger.info("autonomy_core_starting", tick_interval=config.tick_interval, monitor_port=config.monitor_port)

    core = await create_core(config)

    # Start Prometheus metrics server (config-driven port; integration lane)
    metrics_server = await start_metrics_server(config.metrics_port)
    logger.info("prometheus_metrics_server_started", port=config.metrics_port)

    # Create Starlette app for HTTP endpoints (debug UI + health + metrics)
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def health_endpoint(request):
        return JSONResponse({
            "status": "healthy",
            "service": "autonomy-core",
            "tick": core.tick_count,
            "monitor_port": config.monitor_port,
        })

    # Create Starlette app with metrics middleware

    metrics_middleware = create_starlette_metrics_middleware("autonomy-core")

    app = Starlette(
        routes=[
            Route("/health", health_endpoint, methods=["GET"]),
        ],
        middleware=[Middleware(metrics_middleware)]
    )

    # Add metrics and health routes
    add_metrics_routes(app, "autonomy-core")

    debug_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "tests", "debug")
    if os.path.exists(debug_path):
        app.router.mount("/tests/debug", StaticFiles(directory=debug_path, html=True), name="debug")

    # Start monitoring WebSocket server (using websockets library directly)
    ws_server = await websockets.serve(
        _monitor_ws_server,
        "0.0.0.0",
        config.monitor_port,
        ping_interval=20,
        ping_timeout=20,
    )

    # Start HTTP server for debug UI + health + metrics
    import uvicorn
    http_config = uvicorn.Config(
        app, host="0.0.0.0", port=config.monitor_port + 1, log_level="info"
    )
    http_server = uvicorn.Server(http_config)
    http_task = asyncio.create_task(http_server.serve())

    # Run tick loop
    stop_event = asyncio.Event()

    def signal_handler():
        logger.info("shutdown_signal_received")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, signal_handler)
        except NotImplementedError:
            pass

    # Background task: fetch apperception PRERS metrics every 60s (OP-05)
    # Run tick loop
    tick_task = asyncio.create_task(_tick_loop(core, config, stop_event))
    apperception_fetch_task = asyncio.create_task(
        apperception_metrics_fetch_loop(core, stop_event)
    )

    try:
        # Run WebSocket server, HTTP server, and tick loop concurrently
        await asyncio.gather(
            ws_server.wait_closed(),
            http_task,
            stop_event.wait()
        )
    finally:
        logger.info("autonomy_core_shutdown", total_ticks=core.tick_count)
        stop_event.set()

        # Stop Prometheus metrics server
        await stop_metrics_server()
        logger.info("prometheus_metrics_server_stopped")

        # Cancel tasks
        tick_task.cancel()
        apperception_fetch_task.cancel()
        http_task.cancel()
        ws_server.close()
        await ws_server.wait_closed()
        try:
            await tick_task
        except asyncio.CancelledError:
            pass
        try:
            await apperception_fetch_task
        except asyncio.CancelledError:
            pass
        try:
            await http_task
        except asyncio.CancelledError:
            pass

        await core.apperception_client.close()
        await core.predict_learn_client.close()
        await core.reflexd_client.close()
        await core.temporal_store_client.close()
        if core.curiosity_client:
            await core.curiosity_client.close()


def main() -> None:
    """Entry point for systemd service."""
    config_path = Path(__file__).parent.parent.parent / "config.yaml"
    config = load_config(config_path if config_path.exists() else None)
    logger.info("autonomy_core_main", config=config.model_dump())
    asyncio.run(run_service(config))


if __name__ == "__main__":
    main()
