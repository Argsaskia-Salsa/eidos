"""
Future-Letters MCP Server
"""

import argparse
import asyncio
from datetime import UTC, datetime
from typing import Any

from aiohttp import web
from eidos_shared.mcp import add_metrics_routes, create_metrics_middleware
from fastmcp import FastMCP

from .config import FutureLettersConfig
from .notes import compact_notes as _compact_notes_impl
from .pipeline import DeliveryContext
from .scheduler import create_teleological_scheduler

try:
    # autonomy-core is optional at runtime: the delivery pipeline degrades
    # gracefully (skips goal creation) when it is not installed.
    from autonomy_core.goal import create_goal_generator
except ImportError:  # pragma: no cover
    create_goal_generator = None

config = FutureLettersConfig()
scheduler = create_teleological_scheduler(config)
pipeline = None

mcp = FastMCP("future-letters")


def _get_pipeline() -> Any:
    global pipeline
    if pipeline is None:
        from .pipeline import create_delivery_pipeline
        goal_generator = create_goal_generator() if create_goal_generator else None
        pipeline = create_delivery_pipeline(config, scheduler, goal_generator=goal_generator)
    return pipeline


def _parse_goal_specs(goal_specs: list[dict], current_time: datetime) -> list:
    """Parse raw goal-spec dicts into GoalSpec objects (shared by tools)."""
    from eidos_shared.types import GoalPriority, GoalSpec

    specs = []
    for gs in goal_specs:
        specs.append(GoalSpec(
            id=gs["id"],
            letter_type=gs["letter_type"],
            description=gs.get("description", ""),
            motive=gs.get("motive", ""),
            priority=GoalPriority[gs.get("priority", "MEDIUM")],
            valence=gs.get("valence", ""),
            prers_dimensions=gs.get("prers_dimensions", []),
            estimated_effort=gs.get("estimated_effort", 1.0),
            success_criteria=gs.get("success_criteria", ""),
            source=gs.get("source", ""),
            trigger_hash=gs.get("trigger_hash", ""),
            created_at=(
                datetime.fromisoformat(gs["created_at"].replace("Z", "+00:00"))
                if "created_at" in gs else current_time
            ),
        ))
    return specs


@mcp.tool()
async def schedule(goal_specs: list[dict], now: str) -> list[dict]:
    """Schedule deliveries for goal specs."""
    current_time = datetime.fromisoformat(now.replace("Z", "+00:00"))

    specs = _parse_goal_specs(goal_specs, current_time)

    scheduled = scheduler.schedule(specs, current_time)

    return [
        {
            "goal_spec_id": d.goal_spec_id,
            "letter_type": d.letter_type,
            "delivery_time": d.delivery_time.isoformat(),
            "slot": d.slot,
            "trigger_hash": d.trigger_hash,
            "priority": d.priority.name,
            "cooldown_remaining_hours": d.cooldown_remaining_hours,
        }
        for d in scheduled
    ]


@mcp.tool()
async def get_due_deliveries(now: str) -> list[dict]:
    """Get deliveries due in current window from persisted schedule."""
    current_time = datetime.fromisoformat(now.replace("Z", "+00:00"))
    scheduled = scheduler.get_scheduled_deliveries()
    due = scheduler.get_due_deliveries(scheduled, current_time)

    return [
        {
            "goal_spec_id": d.goal_spec_id,
            "letter_type": d.letter_type,
            "delivery_time": d.delivery_time.isoformat(),
            "slot": d.slot,
            "trigger_hash": d.trigger_hash,
            "priority": d.priority.name,
            "cooldown_remaining_hours": d.cooldown_remaining_hours,
        }
        for d in due
    ]


@mcp.tool()
async def deliver_now(goal_specs: list[dict]) -> list[dict]:
    """Deliver letters immediately for given goal specs.

    Each spec is turned into an explicit DeliveryDecision and run through the
    delivery pipeline (CreateGoal -> GenerateContent -> WriteNotes ->
    RecordDelivery). Content generation falls back to letter templates when no
    LLM gateway response is available.
    """
    pipe = _get_pipeline()
    current_time = datetime.now(UTC)

    from eidos_shared.types import DeliveryDecision, DeliveryPriority

    specs = _parse_goal_specs(goal_specs, current_time)

    results = []
    for spec in specs:
        decision = DeliveryDecision(
            should_deliver=True,
            priority=DeliveryPriority[spec.priority.name],
            reason="Immediate delivery requested via deliver_now MCP tool",
            letter_type=spec.letter_type,
            priority_override=spec.priority,
            letter_id="",
            trigger_hash=spec.trigger_hash,
            state="PENDING",
            cooldown_remaining_hours=0.0,
            cooldown_hours=0.0,
            goal_to_create=spec,
        )
        ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler)
        result = await pipe.run(ctx)
        results.append({
            "goal_spec_id": spec.id,
            "delivered": result.success,
            "letter_id": result.letter_id,
            "letter_type": result.letter_type,
            "error": result.error,
        })
    return results


@mcp.tool()
async def compact_notes() -> dict:
    """Compact notes.md by summarizing old entries."""
    result = _compact_notes_impl(config)
    return {"compacted": result}


def create_app() -> web.Application:
    """Create the HTTP app with custom routes."""
    app = web.Application(
        middlewares=[create_metrics_middleware("future-letters")]
    )

    # Add metrics and health routes
    add_metrics_routes(app, "future-letters")

    return app


def main() -> None:
    """Main entry point for MCP server."""
    parser = argparse.ArgumentParser(description="Future-Letters MCP Server")
    parser.add_argument("--tool", action="append", help="Tool to call (for CLI testing)")
    parser.add_argument(
        "--transport", default="stdio", choices=["stdio", "sse", "streamable-http"],
        help="Transport type",
    )
    parser.add_argument("--port", type=int, default=8783, help="Port for SSE/HTTP transport")

    args = parser.parse_args()

    if args.tool:
        # CLI mode for testing
        asyncio.run(_cli_mode(args.tool))
    else:
        # MCP server mode
        if args.transport == "sse":
            mcp.run(transport="sse", port=args.port)
        elif args.transport == "streamable-http":
            mcp.run(transport="streamable-http", port=args.port)
        else:
            mcp.run(transport="stdio")


async def _cli_mode(tools: list[str]) -> None:
    """CLI mode for testing individual tools."""


if __name__ == "__main__":
    main()
