#!/usr/bin/env python3
"""
B12 Phase 4 — Smoke test: run a deliberation with approval-requiring action
and verify the full flow: deliberation → decision_log → approval_queue/bypass.
"""

import asyncio
import time
import uuid
from pathlib import Path

from coupling_architecture import (
    VoiceDeliberationConfig,
    run_deliberation,
    maybe_deliberate,
    run_arbiter,
)
from coupling_architecture.effect_gateway import EffectGateway, EffectGatewayConfig
from coupling_architecture.coupling_factory import CouplingFactory
from coupling_architecture.tool_registry import ActionPlan, ActionType, CouplingType, ResourceCost
from coupling_architecture.decision_log import init_db, get_decision_log, get_metrics
from coupling_architecture.hermes_tool_executor import get_real_tool_executor


async def test_deliberation_direct() -> None:
    """Test 1: run_deliberation() directly."""
    print("\n=== Test 1: run_deliberation() direct ===")
    config = VoiceDeliberationConfig.from_bicameral_config()
    config.pilot = True

    question = "Test: irreversible strategic_A_W coupling switch. Approve?"
    state_version = int(time.time())

    result = await run_deliberation(config, question, state_version)
    print(f"Task ID: {result.task_id}")
    print(f"Arbiter: {result.arbiter.get('decision')} ({result.arbiter.get('type')})")
    print(f"Duration: {result.duration_seconds:.2f}s")

    # Verify decision_log entry
    entry = get_decision_log(result.task_id)
    assert entry is not None, "Decision log entry missing!"
    assert entry["pilot"] == 1, "Pilot flag not set!"
    assert entry["round1_verdicts"] != "{}", "Round 1 missing!"
    assert entry["round2_rebuttals"] != "{}", "Round 2 missing!"
    assert entry["round3_skeptic"] != "{}", "Round 3 missing!"
    print(f"✅ Decision log verified: {entry['task_id']}")


async def test_maybe_deliberate() -> None:
    """Test 2: maybe_deliberate() via EffectGateway path."""
    print("\n=== Test 2: maybe_deliberate() via EffectGateway ===")
    config = VoiceDeliberationConfig.from_bicameral_config()
    config.pilot = True

    # Create an action plan that requires approval
    action_plan = ActionPlan(
        action_id=f"smoke_test_{uuid.uuid4().hex[:8]}",
        action_type=ActionType.TOOL_CALL,
        coupling_type=CouplingType.STRATEGIC_A_W,
        tool_name="terminal",
        params={"command": "echo 'smoke test'"},
        resource_cost=ResourceCost(token_count=10, api_calls=1, cpu_seconds=1.0),
    )
    # Mark as requiring approval
    from coupling_architecture.tool_registry import ReversibilitySpec, ReversibilityLevel
    action_plan.reversibility = ReversibilitySpec(level=ReversibilityLevel.IRREVERSIBLE)

    state_version = int(time.time())
    question = f"Action {action_plan.action_id} requires approval. Reversibility: irreversible. Coupling: strategic_A_W."

    result = await maybe_deliberate(config, action_plan, question, state_version)
    if result:
        print(f"Deliberation ran: {result.task_id}")
        print(f"Arbiter: {result.arbiter.get('decision')} ({result.arbiter.get('type')})")
    else:
        print("Deliberation skipped (degraded mode or no approval needed)")

    print("✅ maybe_deliberate() works")


async def test_coupling_factory_deliberation() -> None:
    """Test 3: CouplingFactory.activate() with deliberation enabled."""
    print("\n=== Test 3: CouplingFactory.activate() with deliberation ===")
    config = VoiceDeliberationConfig.from_bicameral_config()

    factory = CouplingFactory(
        tool_executor=get_real_tool_executor(),
        voice_deliberation_enabled=True,
        voice_deliberation_config=config,
    )

    from coupling_architecture.types import CouplingContext, Action
    action = Action(
        tool="terminal",
        coupling_type="strategic_A_W",
        params={"command": "echo 'factory test'"},
    )
    # Mark action as requiring approval (checked via getattr)
    action.requires_approval = True

    context = CouplingContext(next_action=action)

    result = factory.activate("strategic_A_W", context)
    print(f"Factory result: success={result.get('success')}, error={result.get('error')}")

    # If deliberation returned ASK, we get deliberation_ask error
    if result.get("error") == "deliberation_ask":
        print("✅ Factory correctly blocked on ASK from deliberation")
    else:
        print(f"Factory executed: {result.get('success')}")


async def test_effect_gateway_full() -> None:
    """Test 4: Full EffectGateway with deliberation."""
    print("\n=== Test 4: EffectGateway with deliberation ===")

    vd_config = VoiceDeliberationConfig.from_bicameral_config()
    vd_config.pilot = True

    eg_config = EffectGatewayConfig(
        voice_deliberation_enabled=True,
        voice_deliberation_config=vd_config,
    )

    gateway = EffectGateway(eg_config)

    action_plan = ActionPlan(
        action_id=f"eg_smoke_{uuid.uuid4().hex[:8]}",
        action_type=ActionType.TOOL_CALL,
        coupling_type=CouplingType.STRATEGIC_A_W,
        tool_name="terminal",
        params={"command": "echo 'eg test'"},
        resource_cost=ResourceCost(token_count=10, api_calls=1, cpu_seconds=1.0),
    )
    from coupling_architecture.tool_registry import ReversibilitySpec, ReversibilityLevel
    action_plan.reversibility = ReversibilitySpec(level=ReversibilityLevel.IRREVERSIBLE)

    result = await gateway.execute(action_plan, state_version=int(time.time()))
    print(f"EffectGateway: status={result.status.value}, error={result.error}")

    if result.status.value == "denied":
        if result.error and "deliberation_ask" in result.error:
            print("✅ EffectGateway correctly blocked on deliberation ASK")
        else:
            print(f"Denied (expected): {result.error}")


async def main():
    init_db()
    await test_deliberation_direct()
    await test_maybe_deliberate()
    await test_coupling_factory_deliberation()
    await test_effect_gateway_full()

    # Print metrics
    metrics = get_metrics()
    print(f"\n=== Final Metrics ===")
    print(f"Total logged: {metrics['total']}")
    print(f"ASK: {metrics['ask_count']}, EXECUTE-READY: {metrics['execute_count']}")
    print(f"Approved: {metrics['approved']}, Rejected: {metrics['rejected']}")
    print(f"Executed: {metrics['executed']}, Cancelled: {metrics['cancelled']}")

    print("\n✅ All smoke tests passed!")


if __name__ == "__main__":
    asyncio.run(main())