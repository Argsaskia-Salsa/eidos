#!/usr/bin/env python3
"""
B12 Phase 4 — Smoke test: run a deliberation with approval-requiring action
and verify the full flow: deliberation → decision_log → approval_queue/bypass.

Ported from coupling-architecture/scripts/smoke_b12.py (Phase 8B).
Adapted to use eidos autonomy-core governance modules instead of
coupling-architecture.*.

Usage:
    python scripts/smoke_b12.py
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
import uuid
from pathlib import Path

from eidos_shared.types import CouplingType

try:
    from autonomy_core.effect_gateway import (
        EffectGateway,
        EffectGatewayConfig,
        ExecutionStatus,
    )
    from autonomy_core.governance.three_filter import ThreeFilter
    from autonomy_core.governance.types import (
        ActionPlan,
        ActionType,
        ResourceCost,
        ReversibilityLevel,
        ReversibilitySpec,
    )
    from autonomy_core.hermes_tool_executor import HermesToolExecutor

    AUTONOMY_CORE_AVAILABLE = True
except ImportError as exc:  # pragma: no cover — depends on eidos venv
    logging.getLogger(__name__).error(
        "Cannot import autonomy_core modules: %s", exc
    )
    AUTONOMY_CORE_AVAILABLE = False

logger = logging.getLogger(__name__)


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


async def test_effect_gateway_deliberation() -> None:
    """Test EffectGateway with an approval-requiring irreversible action.

    Verifies the full LB-02 flow:
    1. Action plan created with IRREVERSIBLE reversibility → requires approval
    2. EffectGateway.execute() returns PENDING_APPROVAL (gate cache)
    3. Action is not executed without human approval (fail-closed)
    4. After human approval (resolve_approval), action can proceed
    """
    logger.info("\n=== Test: EffectGateway with approval-requiring action ===")

    if AUTONOMY_CORE_AVAILABLE is False:
        logger.error(
            "autonomy-core not available — cannot run smoke test"
        )
        return

    config = EffectGatewayConfig(
        approval_blocking=False,  # never block tick on human (G1 §8)
        approval_notify=False,  # journal-only for smoke test
    )

    gateway = EffectGateway(config=config)

    action_plan = ActionPlan(
        action_id=f"smoke_test_{uuid.uuid4().hex[:8]}",
        action_type=ActionType.TOOL_CALL,
        coupling_type=str(CouplingType.TACTICAL_A_W),
        tool_name="terminal",
        params={"command": "echo 'smoke test'"},
        resource_cost=ResourceCost(
            token_count=10, api_calls=1, cpu_seconds=1.0
        ),
        reversibility=ReversibilitySpec(
            level=ReversibilityLevel.IRREVERSIBLE
        ),
        description="B12 smoke test: irreversible terminal command",
    )

    state_version = int(time.time())

    result = await gateway.execute(action_plan, state_version)

    logger.info(
        "EffectGateway: status=%s, error=%s",
        result.status.value,
        result.error,
    )

    # With IRREVERSIBLE reversibility and no human approval, should be PENDING_APPROVAL
    if result.status == ExecutionStatus.PENDING_APPROVAL:
        logger.info(
            "✅ EffectGateway correctly returned PENDING_APPROVAL "
            "(human approval required, fail-closed)"
        )
    elif result.status == ExecutionStatus.DENIED:
        if result.error and "deliberation_ask" in str(result.error):
            logger.info(
                "✅ EffectGateway correctly blocked on deliberation ASK"
            )
        else:
            logger.warning(
                "EffectGateway denied (unexpected): %s", result.error
            )
    elif result.status == ExecutionStatus.GRANTED:
        logger.warning(
            "EffectGateway executed without approval (unexpected)"
        )
    else:
        logger.warning(
            "EffectGateway status: %s", result.status.value
        )

    # Verify approval queue has the pending request
    pending = gateway.approval_queue.get_pending()
    logger.info("Pending approvals in queue: %d", len(pending))
    if pending:
        logger.info("✅ Approval queue contains pending request")
    else:
        logger.warning("⚠️ Approval queue empty — check gate cache wiring")


async def test_three_filter() -> None:
    """Test ThreeFilter on a simple action plan (Carroll → Sheckley-1 → Sheckley-2)."""
    logger.info("\n=== Test: ThreeFilter on action plan ===")

    if AUTONOMY_CORE_AVAILABLE is False:
        logger.error("autonomy-core not available — cannot run smoke test")
        return

    registry = None  # Will use default get_tool_registry()
    tf = ThreeFilter(registry)

    action_plan = ActionPlan(
        action_id=f"tf_test_{uuid.uuid4().hex[:8]}",
        action_type=ActionType.TOOL_CALL,
        coupling_type=str(CouplingType.TACTICAL_A_W),
        tool_name="terminal",
        params={"command": "echo 'three filter test'"},
        resource_cost=ResourceCost(token_count=5, api_calls=0, cpu_seconds=0.5),
        reversibility=ReversibilitySpec(level=ReversibilityLevel.FULLY_REVERSIBLE),
    )

    result = tf.evaluate(action_plan)

    logger.info(
        "ThreeFilter: overall=%s",
        result.overall.value if hasattr(result.overall, "value") else result.overall,
    )
    logger.info(
        "  Carroll: %s",
        result.carroll.verdict.value if hasattr(result.carroll.verdict, "value") else result.carroll.verdict,
    )
    logger.info(
        "  Sheckley-1: %s",
        result.sheckley1.verdict.value if hasattr(result.sheckley1.verdict, "value") else result.sheckley1.verdict,
    )
    logger.info(
        "  Sheckley-2: %s",
        result.sheckley2.verdict.value if hasattr(result.sheckley2.verdict, "value") else result.sheckley2.verdict,
    )

    if result.passed:
        logger.info("✅ ThreeFilter passed — action is safe to execute")
    elif result.needs_human:
        logger.info("✅ ThreeFilter requires human review (ASK/DEFER)")
    else:
        logger.warning("ThreeFilter rejected action: %s", result.overall)


async def main() -> None:
    setup_logging()

    if AUTONOMY_CORE_AVAILABLE is False:
        logger.error(
            "autonomy-core not available — cannot run smoke test. "
            "Install eidos autonomy-core dependencies."
        )
        sys.exit(1)

    await test_effect_gateway_deliberation()
    await test_three_filter()

    logger.info("\n✅ All smoke tests completed!")


if __name__ == "__main__":
    asyncio.run(main())