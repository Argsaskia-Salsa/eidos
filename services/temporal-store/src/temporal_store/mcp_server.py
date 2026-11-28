"""MCP Server for Temporal Store Service.

Tools:
- store_fact: Store a temporal fact
- query_facts: Query temporal facts
- reconcile: Run reconciliation
- health_check: Health check endpoint
"""

import logging
from typing import Any

from fastmcp import FastMCP

from .config import TemporalStoreConfig
from .store import TemporalStore

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global store instance
_store: TemporalStore | None = None
_config: TemporalStoreConfig | None = None


def initialize_services(config: TemporalStoreConfig | None = None) -> None:
    """Initialize all service components."""
    global _store, _config
    _config = config or TemporalStoreConfig()
    _store = TemporalStore(_config)
    logger.info("Temporal Store services initialized")


mcp = FastMCP("temporal-store")


@mcp.tool()
async def store_fact(
    content: str,
    tags: list[str] | None = None,
    source: str = "user",
    occurred_at: str | None = None,
) -> dict[str, Any]:
    """Store a temporal fact."""
    if _store is None:
        initialize_services()
    assert _store is not None

    fact_id = await _store.store(content, tags=tags, source=source, occurred_at=occurred_at)
    return {"fact_id": fact_id, "status": "stored"}


@mcp.tool()
async def query_facts(
    query: str,
    limit: int = 10,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Query temporal facts."""
    if _store is None:
        initialize_services()
    assert _store is not None

    results = await _store.query(query, limit=limit, tags=tags)
    return {"results": results, "count": len(results)}


@mcp.tool()
async def reconcile() -> dict[str, Any]:
    """Run reconciliation."""
    if _store is None:
        initialize_services()
    assert _store is not None

    report = await _store.reconcile()
    return {
        "matched": report.matched,
        "unmatched": report.unmatched,
        "errors": report.errors,
    }


@mcp.tool()
async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "healthy", "service": "temporal-store"}


def main() -> None:
    """Run the MCP server."""
    logger.info("Starting Temporal Store MCP server on port 8782")
    mcp.run(transport="http", host="0.0.0.0", port=8782)


if __name__ == "__main__":
    main()
