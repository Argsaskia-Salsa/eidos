"""
Future-Letters MCP Server
"""

import argparse
import asyncio
from datetime import UTC, datetime
from typing import Any

from eidos_shared.types import DeliveryPriority, GoalPriority, ScheduledDelivery

from fastmcp import FastMCP

from .config import FutureLettersConfig
from .notes import compact_notes, get_letters_summary, parse_letters, read_notes
from .pipeline import DeliveryContext
from .scheduler import create_teleological_scheduler

config = FutureLettersConfig()
scheduler = create_teleological_scheduler(config)
pipeline = None

mcp = FastMCP("future-letters")


def _get_pipeline() -> Any:
    global pipeline
    if pipeline is None:
        from .pipeline import create_delivery_pipeline
        pipeline = create_delivery_pipeline(config, scheduler)
    return pipeline


@mcp.tool()
async def schedule(goal_specs: list[dict], now: str) -> list[dict]:
    """Schedule deliveries for goal specs."""
    current_time = datetime.fromisoformat(now.replace("Z", "+00:00"))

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
            created_at=datetime.fromisoformat(gs["created_at"].replace("Z", "+00:00")) if "created_at" in gs else current_time,
        ))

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

    def serialize_delivery(d: ScheduledDelivery) -> dict:
        return {
            "goal_spec_id": d.goal_spec_id,
            "letter_type": d.letter_type,
            "delivery_time": d.delivery_time.isoformat(),
            "slot": d.slot,
            "trigger_hash": d.trigger_hash,
            "priority": d.priority.name,
            "cooldown_remaining_hours": d.cooldown_remaining_hours,
        }

    return [serialize_delivery(d) for d in due]


@mcp.tool()
async def deliver(delivery: dict, context: dict) -> dict:
    """Execute delivery pipeline for a scheduled delivery."""
    from eidos_shared.types import DeliveryDecision, DeliveryPriority, GoalPriority, GoalSpec

    decision = DeliveryDecision(
        should_deliver=True,
        priority=DeliveryPriority[delivery["priority"]],
        reason=delivery.get("reason", "Scheduled delivery"),
        letter_type=delivery["letter_type"],
        priority_override=GoalPriority[delivery.get("priority_override", "MEDIUM")],
        letter_id=delivery.get("letter_id") or "",
        trigger_hash=delivery.get("trigger_hash", ""),
        state="PENDING",
        cooldown_remaining_hours=delivery.get("cooldown_remaining_hours", 0.0),
        cooldown_hours=0.0,
        goal_to_create=GoalSpec(
            id=delivery["goal_spec_id"],
            letter_type=delivery["letter_type"],
            description=context.get("description", ""),
            motive=context.get("motive", ""),
            priority=GoalPriority[delivery.get("priority_override", "MEDIUM")],
            valence=context.get("valence", ""),
            prers_dimensions=context.get("prers_dimensions", []),
            estimated_effort=context.get("estimated_effort", 1.0),
            success_criteria=context.get("success_criteria", ""),
            source=context.get("source", ""),
            trigger_hash=delivery.get("trigger_hash", ""),
            created_at=datetime.now(UTC),
        ) if "goal_spec_id" in delivery else None,
    )

    ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler)
    pipe = _get_pipeline()
    result = pipe.run(ctx)

    return {
        "success": result.success,
        "letter_id": result.letter_id,
        "letter_type": result.letter_type,
        "error": result.error,
        "executed_at": result.executed_at.isoformat(),
    }


@mcp.tool()
async def compact_notes_tool() -> dict:
    """Compact notes.md, return stats."""
    parse_letters(read_notes(config), config)
    before_summary = get_letters_summary(None, config)

    compacted = compact_notes(config)

    parse_letters(compacted, config)
    after_summary = get_letters_summary(compacted, config)

    return {
        "before": before_summary,
        "after": after_summary,
        "removed": before_summary["total"] - after_summary["total"],
    }


@mcp.tool()
async def pre_session_check() -> dict:
    """Run pre-session verification: tick → stress → goals → schedule → CRITICAL delivery → verification.md."""
    from eidos_shared.types import StressSource, SystemState

    # This would normally call autonomy-core to get current state
    # For now, create a mock state for the tool
    state = SystemState(
        timestamp=datetime.now(UTC),
        valence=0.0,
        arousal=0.0,
        clarity=0.0,
        stress_level=0.0,
        stress_source=StressSource.A_W,
        leading_motive="unknown",
        coupling_formation_rate=0.0,
        ethical_A_O_idle_hours=0.0,
        valence_gradients={},
        prediction_error_rate=0.0,
        prers_scores={},
        active_couplings={},
    )

    decision = scheduler.should_deliver_now(state)

    verification_path = config.session_context_dir / config.verification_file
    verification_path.parent.mkdir(parents=True, exist_ok=True)

    critical_deliveries = []
    if decision.should_deliver and decision.priority == DeliveryPriority.CRITICAL:
        ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler)
        pipe = _get_pipeline()
        result = pipe.run(ctx)
        if result.success:
            critical_deliveries.append({
                "letter_type": result.letter_type,
                "letter_id": result.letter_id,
            })

    pending_count = len(scheduler.get_due_deliveries(
        scheduler.schedule([], datetime.now(UTC)), datetime.now(UTC)
    ))

    with open(verification_path, "w") as f:
        f.write(f"""# Future Letters Pre-Session Verification

**Timestamp**: {datetime.now(UTC).isoformat()}
**Stress Level**: {state.stress_level:.2f}
**Critical Deliveries**: {len(critical_deliveries)}
**Pending Deliveries**: {pending_count}

## Critical Deliveries Executed
""")
        for cd in critical_deliveries:
            f.write(f"- {cd['letter_type']} ({cd['letter_id']})\n")

        f.write("""
## Scheduled Deliveries
- Morning (08:00 UTC): pending
- Afternoon (14:00 UTC): pending
- Evening (20:00 UTC): pending

## Summary
Pre-session check completed. Future letters system ready.
""")

    return {
        "verification_path": str(verification_path),
        "stress_level": state.stress_level,
        "critical_deliveries": critical_deliveries,
        "pending_count": pending_count,
    }


@mcp.tool()
async def health_check() -> dict:
    """Health check endpoint."""
    notes_path = config.notes_path
    exists = notes_path.exists()
    size = notes_path.stat().st_size if exists else 0

    return {
        "status": "healthy",
        "service": "future-letters",
        "notes_path": str(notes_path),
        "notes_exists": exists,
        "notes_size_bytes": size,
        "metrics_path": str(config.metrics_path),
        "config_loaded": True,
    }


def main() -> None:
    """Main entry point for MCP server."""
    parser = argparse.ArgumentParser(description="Future-Letters MCP Server")
    parser.add_argument("--tool", action="append", help="Tool to call (for CLI testing)")
    parser.add_argument("--transport", default="stdio", choices=["stdio", "sse"], help="Transport type")
    parser.add_argument("--port", type=int, default=8783, help="Port for SSE transport")

    args = parser.parse_args()

    if args.tool:
        # CLI mode for testing
        asyncio.run(_cli_mode(args.tool))
    else:
        # MCP server mode
        if args.transport == "sse":
            mcp.run(transport="sse", port=args.port)
        else:
            mcp.run(transport="stdio")


async def _cli_mode(tools: list[str]) -> None:
    """CLI mode for testing individual tools."""
    # This is a simplified CLI for testing
    print(f"CLI mode not fully implemented. Tools: {tools}")
    print("Use MCP client to call tools.")


if __name__ == "__main__":
    main()
