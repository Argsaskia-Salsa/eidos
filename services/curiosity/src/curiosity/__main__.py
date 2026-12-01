"""Main entry point for Curiosity Service."""

import argparse
import asyncio
import logging
import signal

from curiosity.config import load_config
from curiosity.mcp_server import create_mcp_server
from curiosity.monitor import CuriosityMonitorServer

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("curiosity")


async def run_services(config) -> None:
    """Run both MCP server and HTTP monitor concurrently."""
    logger.info("Starting Curiosity Service", extra={
        "mcp_host": config.mcp_host,
        "mcp_port": config.mcp_port,
        "monitor_port": config.monitor_port,
    })

    # Create services
    mcp_server = create_mcp_server()
    monitor = CuriosityMonitorServer(config, config.monitor_port)

    # Run MCP server in background
    mcp_task = asyncio.create_task(run_mcp_server(mcp_server))

    # Run HTTP monitor
    http_task = asyncio.create_task(monitor.start())
    # Keep monitor running
    await asyncio.sleep(0.1)

    # Wait for shutdown signal
    stop_event = asyncio.Event()

    def signal_handler():
        logger.info("Shutdown signal received")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, signal_handler)
        except NotImplementedError:
            pass

    try:
        await asyncio.gather(
            mcp_task,
            stop_event.wait(),
        )
    finally:
        logger.info("Curiosity Service shutting down")


async def run_mcp_server(mcp_server) -> None:
    """Run MCP server in stdio mode."""
    # FastMCP's run() is blocking, so we run it in executor
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, mcp_server.run)


def main() -> None:
    parser = argparse.ArgumentParser(description="Curiosity Service")
    parser.add_argument("--mode", choices=["all", "mcp", "monitor"], default="all", help="Run mode")
    args = parser.parse_args()

    config = load_config()

    if args.mode == "mcp":
        mcp_server = create_mcp_server()
        mcp_server.run()
    elif args.mode == "monitor":
        async def run_monitor():
            monitor = CuriosityMonitorServer(config, config.monitor_port)
            await monitor.start()
            try:
                await asyncio.Event().wait()
            except KeyboardInterrupt:
                pass
        asyncio.run(run_monitor())
    else:
        asyncio.run(run_services(config))


if __name__ == "__main__":
    main()