#!/usr/bin/env python3
"""Future Letters Cron Delivery Script - runs scheduled deliveries."""

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from future_letters.config import FutureLettersConfig
from future_letters.scheduler import create_teleological_scheduler
from future_letters.mcp_server import _get_pipeline, DeliveryContext
from future_letters.pipeline import DeliveryPipeline
from autonomy_core.goal import create_goal_generator
from eidos_shared.types import DeliveryDecision, DeliveryPriority, GoalPriority, GoalSpec
from eidos_shared.llm_gateway_client import SharedLLMGateway


async def main() -> None:
    config = FutureLettersConfig()
    scheduler = create_teleological_scheduler(config)
    now = datetime.now(UTC)
    scheduled = scheduler.get_scheduled_deliveries()
    due = scheduler.get_due_deliveries(scheduled, now)

    if not due:
        print(f"No deliveries due at {now.isoformat()}")
        return

    # Create shared LLM gateway for in-process LLM calls
    llm_gateway = SharedLLMGateway(config.create_gateway_config())
    await llm_gateway.initialize()

    # Wire the real AutonomousGoalGenerator so deliveries create goals
    # (FL-002 Variant V: goal state transitions to DELIVERED via RecordDeliveryStep)
    pipe = DeliveryPipeline(
        config=config, scheduler=scheduler, goal_generator=create_goal_generator()
    )

    try:
        for d in due:
            decision = DeliveryDecision(
                should_deliver=True,
                priority=DeliveryPriority[d.priority.name],
                reason="Scheduled delivery",
                letter_type=d.letter_type,
                priority_override=GoalPriority.MEDIUM,
                letter_id="",
                trigger_hash=d.trigger_hash,
                state="PENDING",
                cooldown_remaining_hours=d.cooldown_remaining_hours,
                cooldown_hours=0.0,
                goal_to_create=GoalSpec(
                    id=d.goal_spec_id,
                    letter_type=d.letter_type,
                    description="",
                    motive="",
                    priority=GoalPriority.MEDIUM,
                    valence="",
                    prers_dimensions=[],
                    estimated_effort=1.0,
                    success_criteria="",
                    source="",
                    trigger_hash=d.trigger_hash,
                    created_at=datetime.now(UTC),
                ),
            )
            ctx = DeliveryContext(decision=decision, config=config, scheduler=scheduler, llm_gateway=llm_gateway)
            result = await pipe.run(ctx)
            print(f"Delivered: {result.letter_type} ({result.letter_id}) - success: {result.success}")
    finally:
        await llm_gateway.close()


if __name__ == "__main__":
    asyncio.run(main())
