import asyncio
import signal
from datetime import UTC, datetime
from typing import Any

from eidos_shared.logging import setup_logging

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig, load_config
from autonomy_core.core import AutonomousCore, TickResult
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy
from autonomy_core.governance import GovernanceEngine
from autonomy_core.mcp_client import ApperceptionClient, PredictLearnClient, ReflexdClient, TemporalStoreClient
from autonomy_core.state import create_state_vector
from autonomy_core.stress import StressDetector

logger = setup_logging("autonomy-core", log_level="INFO")


async def run_tick(
    core: AutonomousCore, external_input: dict[str, Any] | None = None
) -> TickResult:
    """Execute a single tick of the autonomy core."""
    return await core.autonomous_tick(external_input)


async def create_core(config: AutonomyConfig | None = None) -> AutonomousCore:
    """Factory to create fully wired AutonomousCore."""
    if config is None:
        config = load_config()

    state, persistence = create_state_vector(config)

    agenda = AgendaEngine(config)
    desire_engine = IntrinsicDesireEngine(config)
    motive_hierarchy = MotiveHierarchy()
    governance = GovernanceEngine(config)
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
    )

    return core


async def run_service(config: AutonomyConfig | None = None) -> None:
    """Run the autonomy core as a service."""
    if config is None:
        config = load_config()

    logger.info("autonomy_core_starting", tick_interval=config.tick_interval)

    core = await create_core(config)

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def signal_handler():
        logger.info("shutdown_signal_received")
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, signal_handler)
        except NotImplementedError:
            pass

    tick_interval = config.tick_interval
    next_tick = datetime.now(UTC)

    while not stop_event.is_set():
        try:
            start = datetime.now(UTC)
            result = await run_tick(core)

            logger.info(
                "tick_completed",
                tick=result.tick_count,
                stress=result.stress_signal.level,
                coherence=result.coherence,
                goals=result.goals_generated,
                action=result.top_action,
                duration_ms=(datetime.now(UTC) - start).total_seconds() * 1000,
            )

        except Exception as e:
            logger.error("tick_error", error=str(e), exc_info=True)

        next_tick = datetime.now(UTC)
        elapsed = (next_tick - start).total_seconds()
        sleep_time = max(0, tick_interval - elapsed)

        if sleep_time > 0:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_time)
            except TimeoutError:
                pass

    logger.info("autonomy_core_shutdown", total_ticks=core.tick_count)
    core.shutdown()

    await core.apperception_client.close()
    await core.predict_learn_client.close()
    await core.reflexd_client.close()


def main() -> None:
    """Entry point for systemd service."""
    config = load_config()
    logger.info("autonomy_core_main", config=config.model_dump())
    asyncio.run(run_service(config))


if __name__ == "__main__":
    main()
