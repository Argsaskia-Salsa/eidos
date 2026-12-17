"""Main entry point for Curiosity Service."""

import argparse
import asyncio
import logging
import signal

from curiosity.config import load_config
from curiosity.engine import CuriosityEngine
from curiosity.mcp_server import create_mcp_server
from curiosity.monitor import CuriosityMonitorServer

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("curiosity")


async def run_services(config) -> None:
    """Run both MCP HTTP server and HTTP monitor concurrently."""
    logger.info("Starting Curiosity Service", extra={
        "mcp_host": config.mcp_host,
        "mcp_port": config.mcp_port,
        "monitor_port": config.monitor_port,
    })

    # Create shared engine
    engine = CuriosityEngine(config)

    # Create services with shared engine
    mcp_server = create_mcp_server(engine)
    monitor = CuriosityMonitorServer(config, config.monitor_port, engine)

    # Run MCP server as HTTP (FastMCP streamable-http)
    mcp_task = asyncio.create_task(run_mcp_http_server(mcp_server, config.mcp_host, config.mcp_port))

    # Run HTTP monitor
    http_task = asyncio.create_task(monitor.start())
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
            http_task,
            stop_event.wait(),
        )
    finally:
        logger.info("Curiosity Service shutting down")


async def run_mcp_http_server(mcp_server, host: str, port: int) -> None:
    """Run MCP server as HTTP (streamable-http transport)."""
    # FastMCP's run() with transport="streamable-http" runs HTTP server
    # We run it in executor since it's blocking
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        lambda: mcp_server.run(transport="streamable-http", host=host, port=port)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Curiosity Service")
    parser.add_argument("--mode", choices=["all", "mcp", "monitor"], default="all", help="Run mode")
    args = parser.parse_args()

    config = load_config()

    if args.mode == "mcp":
        mcp_server = create_mcp_server()
        mcp_server.run(transport="streamable-http", host=config.mcp_host, port=config.mcp_port)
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
