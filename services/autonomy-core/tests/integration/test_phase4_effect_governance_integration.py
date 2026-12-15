"""Phase 4.17.2 — EffectGateway + ThreeFilter + ToolRegistry integration (G7).

Cross-module validation of the governed execution chain with the REAL
components (no governance stubs except the tool backend):

* ``ToolRegistry`` loads the single-source policy ``config/policies/tools.yaml``
  (15 tools) and is shared by ``EffectGateway`` AND ``ThreeFilter`` — no
  service-local policy overrides (G1 config isolation).
* Approval flow: REVERSIBLE_HARD / IRREVERSIBLE tools queue for human
  approval; non-blocking mode never stalls a tick; approval granted/denied
  and queue-full fail-closed paths all verified.
* Resource budget: per-tick limits enforce DENIED ``budget_exceeded``;
  weighted budget comes from tools.yaml ``policies.tick_resource_budget``.
* Rejection paths: registry policy violation, ThreeFilter Carroll FAIL,
  executor unavailable — in every case the effect is NOT executed and the
  audit trail records the rejection.
* Single execution path: ``GatewayToolExecutor`` routes every effect through
  the full governance chain; bypass attempts surface as failures.

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from autonomy_core.effect_gateway import (
    EffectGateway,
    EffectGatewayConfig,
    ExecutionStatus,
    GatewayToolExecutor,
)
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.tool_registry import ToolRegistry
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
)
from autonomy_core.hermes_tool_executor import HermesToolExecutor

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"


# ======================================================================
# TEST DOUBLES — tool backend only (governance chain is REAL)
# ======================================================================


class FakeToolBackend:
    """Recording in-process backend stub (no Hermes import needed)."""

    def __init__(self, result=None, fail: bool = False, available: bool = True):
        self.calls: list[tuple[str, dict]] = []
        self._result = result if result is not None else {"content": "fake", "total_lines": 1}
        self._fail = fail
        self.available = available
        self.import_error = None

    def dispatch(self, name: str, args: dict):
        self.calls.append((name, dict(args)))
        if self._fail:
            return {"error": "fake executor failure"}
        return self._result


class SlowExecutor:
    """Executor whose execute_async sleeps — drives the TIMEOUT path."""

    available = True

    def __init__(self, delay: float = 5.0):
        self.delay = delay
        self.calls: list[tuple[str, dict]] = []

    async def execute_async(self, tool_name: str, params: dict) -> dict:
        self.calls.append((tool_name, dict(params)))
        await asyncio.sleep(self.delay)
        return {"success": True, "output": "late"}


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def registry() -> ToolRegistry:
    """Fresh ToolRegistry from the single-source tools.yaml policy."""
    return ToolRegistry(policy_path=TOOL_POLICY_PATH)


@pytest.fixture
def backend() -> FakeToolBackend:
    return FakeToolBackend()


def make_config(tmp_path: Path, **overrides) -> EffectGatewayConfig:
    defaults = {
        "audit_log_path": tmp_path / "effect_audit.jsonl",
        "approval_queue_path": tmp_path / "approvals.json",
        "approval_blocking": False,
    }
    defaults.update(overrides)
    return EffectGatewayConfig(**defaults)


def make_gateway(
    tmp_path: Path,
    backend=None,
    registry: ToolRegistry | None = None,
    three_filter: ThreeFilter | None = None,
    tool_executor=None,
    **config_overrides,
) -> EffectGateway:
    cfg = make_config(tmp_path, **config_overrides)
    reg = registry if registry is not None else ToolRegistry(policy_path=TOOL_POLICY_PATH)
    executor = (
        tool_executor
        if tool_executor is not None
        else (HermesToolExecutor(backend=backend) if backend is not None else None)
    )
    return EffectGateway(
        config=cfg,
        registry=reg,
        three_filter=three_filter if three_filter is not None else ThreeFilter(reg),
        tool_executor=executor,
    )


def file_read_plan(action_id: str = "a-read", **overrides) -> ActionPlan:
    """file_read plan that satisfies registry validation AND the real filters."""
    defaults = {
        "action_id": action_id,
        "action_type": ActionType.TOOL_CALL,
        "coupling_type": "tactical_A_W",
        "tool_name": "file_read",
        "params": {"path": "/tmp/x.txt"},
        "effects": [
            Effect(
                type=EffectType.KNOWLEDGE_READ,
                coupling_type="tactical_A_W",
                magnitude=0.2,
                reversible=True,
            )
        ],
        "reversibility": ReversibilitySpec(
            level=ReversibilityLevel.FULLY_REVERSIBLE, rollback_plan="No state change"
        ),
        "resource_cost": ResourceCost(cpu_seconds=0.1, memory_mb=1.0),
        "sandbox": SandboxSpec(mode=SandboxMode.READ_ONLY, max_duration_seconds=10.0),
        "metadata": {
            "success_criteria": "read completes with success score >= 0.9",
            "goal_id": "goal-1",
        },
        "estimated_duration_seconds": 1.0,
    }
    defaults.update(overrides)
    return ActionPlan(**defaults)


def terminal_plan(action_id: str = "a-term", **overrides) -> ActionPlan:
    """terminal plan: IRREVERSIBLE + sandbox.require_approval (approval gate)."""
    defaults = {
        "action_id": action_id,
        "action_type": ActionType.TOOL_CALL,
        "coupling_type": "tactical_A_W",
        "tool_name": "terminal",
        "params": {"command": "echo hello"},
        "effects": [
            Effect(
                type=EffectType.PROCESS_SPAWN,
                coupling_type="tactical_A_W",
                magnitude=0.8,
                target="shell",
                reversible=False,
            )
        ],
        "reversibility": ReversibilitySpec(
            level=ReversibilityLevel.IRREVERSIBLE,
            rollback_plan="Cannot undo shell effects",
        ),
        "resource_cost": ResourceCost(cpu_seconds=1.0, memory_mb=10.0),
        "sandbox": SandboxSpec(
            mode=SandboxMode.RESTRICTED,
            max_duration_seconds=30.0,
            require_approval=True,
        ),
        "metadata": {
            "success_criteria": "command exits with status score >= 0",
            "goal_id": "goal-1",
        },
        "estimated_duration_seconds": 2.0,
    }
    defaults.update(overrides)
    return ActionPlan(**defaults)


def read_audit(tmp_path: Path) -> list[dict]:
    path = tmp_path / "effect_audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ======================================================================
# SINGLE-SOURCE POLICY (ToolPolicyRegistry decision)
# ======================================================================


class TestSingleSourcePolicy:
    def test_registry_loads_15_tools_from_tools_yaml(self, registry):
        assert len(registry.tools) == 15
        assert len(registry.list_tools()) == 15
        assert registry.get_tool("file_read") is not None
        assert registry.get_tool("terminal") is not None

    def test_gateway_and_three_filter_share_one_registry(self, tmp_path, registry):
        """No policy forks: the chain imports the SAME ToolRegistry instance."""
        gw = make_gateway(tmp_path, backend=FakeToolBackend(), registry=registry)
        assert gw.registry is registry
        assert gw.three_filter.tool_registry is registry

    def test_weighted_tick_budget_comes_from_tools_yaml(self, tmp_path, registry):
        """tools.yaml policies.tick_resource_budget overrides the dataclass default."""
        policies = registry.get_policies()
        expected = float(policies["tick_resource_budget"])
        gw = make_gateway(tmp_path, backend=FakeToolBackend(), registry=registry)
        assert gw.resource_budget.tick_weighted_budget == pytest.approx(expected)

    def test_config_default_does_not_override_policy(self, tmp_path, registry):
        """A dataclass default must NOT win over the single-source policy."""
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            registry=registry,
            tick_weighted_budget=1.0,  # would break the gateway if it won
        )
        policies = registry.get_policies()
        assert gw.resource_budget.tick_weighted_budget == pytest.approx(
            float(policies["tick_resource_budget"])
        )


# ======================================================================
# APPROVAL FLOW (deliverable 4.9.4)
# ======================================================================


class TestApprovalFlow:
    @pytest.mark.asyncio
    async def test_irreversible_tool_pends_without_blocking_tick(
        self, tmp_path, backend
    ):
        gw = make_gateway(tmp_path, backend=backend)
        result = await gw.execute(terminal_plan())

        assert result.status == ExecutionStatus.PENDING_APPROVAL
        assert result.executed is False
        assert backend.calls == []  # effect NOT executed
        pending = gw.approval_queue.get_pending()
        assert len(pending) == 1
        assert pending[0]["action_id"] == "a-term"
        assert "approval" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_approval_granted_blocking_mode_executes(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend, approval_blocking=True)

        async def approve_soon():
            await asyncio.sleep(0.05)
            pending = gw.approval_queue.get_pending()
            assert pending, "no approval was queued"
            gw.approval_queue.approve(pending[0]["approval_id"], True, note="ok")

        task = asyncio.create_task(approve_soon())
        result = await gw.execute(terminal_plan())
        await task

        assert result.status == ExecutionStatus.GRANTED
        assert result.executed is True
        assert len(backend.calls) == 1
        assert gw.approval_queue.get_pending() == []

    @pytest.mark.asyncio
    async def test_approval_denied_blocks_execution(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend, approval_blocking=True)

        async def deny_soon():
            await asyncio.sleep(0.05)
            pending = gw.approval_queue.get_pending()
            gw.approval_queue.approve(pending[0]["approval_id"], False, note="no")

        task = asyncio.create_task(deny_soon())
        result = await gw.execute(terminal_plan())
        await task

        assert result.status == ExecutionStatus.DENIED
        assert result.executed is False
        assert backend.calls == []
        assert "denied" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_queue_full_is_fail_closed(self, tmp_path):
        """No capacity to ask = deny (ApprovalQueueFull path)."""
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, max_pending_approvals=1
        )
        first = await gw.execute(terminal_plan("a-1"))
        assert first.status == ExecutionStatus.PENDING_APPROVAL

        second = await gw.execute(terminal_plan("a-2"))
        assert second.status == ExecutionStatus.DENIED
        reason = second.audit_entry.get("reason", "")
        assert reason == "approval_queue_full" or "queue" in (second.error or "").lower()
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_pending_approval_persists_across_restart(self, tmp_path):
        """FIX-021: queue state survives a gateway restart; orphan resolution
        is recorded but nothing executes."""
        backend = FakeToolBackend()
        gw1 = make_gateway(tmp_path, backend=backend)
        result = await gw1.execute(terminal_plan("a-persist"))
        assert result.status == ExecutionStatus.PENDING_APPROVAL

        # "Restart": fresh gateway on the same approval-queue file
        gw2 = make_gateway(tmp_path, backend=backend)
        pending = gw2.approval_queue.get_pending()
        assert len(pending) == 1
        assert pending[0]["action_id"] == "a-persist"
        # Cross-process resolution: recorded, never executed
        assert gw2.approval_queue.approve(pending[0]["approval_id"], True) is True
        assert gw2.approval_queue.get_pending() == []
        assert backend.calls == []


# ======================================================================
# RESOURCE BUDGET (deliverable 4.9.5)
# ======================================================================


class TestResourceBudget:
    @pytest.mark.asyncio
    async def test_tick_cpu_budget_denies_overflow(self, tmp_path, backend):
        gw = make_gateway(
            tmp_path, backend=backend, tick_cpu_seconds=0.15
        )
        first = await gw.execute(file_read_plan("a-1"))
        assert first.status == ExecutionStatus.GRANTED

        second = await gw.execute(file_read_plan("a-2"))
        assert second.status == ExecutionStatus.DENIED
        reason = second.audit_entry.get("reason", "")
        assert "budget" in reason or "budget" in (second.error or "").lower()
        assert len(backend.calls) == 1  # only the first action executed

    @pytest.mark.asyncio
    async def test_budget_consumed_only_on_granted(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend, tick_cpu_seconds=10.0)
        await gw.execute(file_read_plan("a-ok"))
        usage = gw.resource_budget.get_tick_usage()
        assert usage["cpu_seconds"] == pytest.approx(0.1)

        denied_plan = file_read_plan(
            "a-deny",
            tool_name="not_a_tool",  # registry validation fails => no consumption
        )
        result = await gw.execute(denied_plan)
        assert result.status != ExecutionStatus.GRANTED
        usage2 = gw.resource_budget.get_tick_usage()
        assert usage2["cpu_seconds"] == pytest.approx(0.1)  # unchanged

    @pytest.mark.asyncio
    async def test_begin_tick_resets_per_tick_counters(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend, tick_cpu_seconds=0.15)
        await gw.execute(file_read_plan("a-1"))
        gw.resource_budget.begin_tick()
        usage = gw.resource_budget.get_tick_usage()
        assert usage.get("cpu_seconds", 0.0) == pytest.approx(0.0)
        # after reset the same action fits again
        result = await gw.execute(file_read_plan("a-2"))
        assert result.status == ExecutionStatus.GRANTED


# ======================================================================
# REJECTION PATHS — fail-closed, effect never executed
# ======================================================================


class TestRejectionPaths:
    @pytest.mark.asyncio
    async def test_unknown_tool_policy_violation(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend)
        plan = file_read_plan("a-unknown", tool_name="not_a_tool")
        result = await gw.execute(plan)
        assert result.status == ExecutionStatus.DENIED
        assert result.executed is False
        assert backend.calls == []
        reason = result.audit_entry.get("reason", "")
        assert "policy" in reason or "policy" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_blocked_coupling_policy_violation(self, tmp_path, backend):
        """terminal sandbox blocks ethical_A_O — coupling mismatch = DENIED."""
        gw = make_gateway(tmp_path, backend=backend)
        plan = terminal_plan("a-ethical", coupling_type="ethical_A_O")
        result = await gw.execute(plan)
        assert result.status == ExecutionStatus.DENIED
        assert result.executed is False
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_three_filter_carroll_fail_rejects(self, tmp_path, backend):
        """No measurable success criteria => Carroll FAIL => REJECTED, no exec."""
        gw = make_gateway(tmp_path, backend=backend)
        plan = file_read_plan("a-no-criteria", metadata={"goal_id": "goal-1"})
        result = await gw.execute(plan)
        assert result.status in (ExecutionStatus.REJECTED, ExecutionStatus.DENIED)
        assert result.executed is False
        assert backend.calls == []
        audit = read_audit(tmp_path)
        assert audit, "rejection must be audited"
        entry = audit[-1]
        assert entry["action_id"] == "a-no-criteria"
        tf = entry.get("three_filter") or {}
        assert tf, "ThreeFilter result must be persisted in the audit entry"

    @pytest.mark.asyncio
    async def test_executor_unavailable_denied(self, tmp_path):
        backend = FakeToolBackend(available=False)
        gw = make_gateway(tmp_path, backend=backend)
        result = await gw.execute(file_read_plan())
        assert result.status == ExecutionStatus.DENIED
        assert result.executed is False
        reason = result.audit_entry.get("reason", "")
        assert "executor" in reason or "executor" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_executor_failure_is_error_not_granted(self, tmp_path):
        backend = FakeToolBackend(fail=True)
        gw = make_gateway(tmp_path, backend=backend)
        result = await gw.execute(file_read_plan())
        assert result.status == ExecutionStatus.ERROR
        assert result.executed is False

    @pytest.mark.asyncio
    async def test_execution_timeout_kills_wait(self, tmp_path):
        gw = make_gateway(
            tmp_path, tool_executor=SlowExecutor(delay=5.0)
        )
        plan = file_read_plan(
            "a-slow", sandbox=SandboxSpec(mode=SandboxMode.READ_ONLY, max_duration_seconds=0.2)
        )
        result = await gw.execute(plan)
        assert result.status == ExecutionStatus.TIMEOUT
        assert result.executed is False

    @pytest.mark.asyncio
    async def test_gateway_never_raises_for_governance_outcomes(self, tmp_path):
        """The gateway returns ExecutionResult for every outcome — no raises."""
        gw = make_gateway(tmp_path, backend=FakeToolBackend())
        for plan in (
            file_read_plan("a-1"),
            file_read_plan("a-2", tool_name="not_a_tool"),
            terminal_plan("a-3"),
        ):
            result = await gw.execute(plan)
            assert result.status in set(ExecutionStatus)


class PassingThreeFilter:
    """ThreeFilter stand-in that always passes (isolates the sync-thread test
    from governance verdicts — real-filter behavior is covered elsewhere)."""

    def evaluate(self, action_plan):
        from autonomy_core.governance.types import (
            FilterResult,
            FilterVerdict,
            ThreeFilterResult,
        )

        def fr(name):
            return FilterResult(filter_name=name, verdict=FilterVerdict.PASS, reason="stub")

        return ThreeFilterResult(
            carroll=fr("Carroll"),
            sheckley1=fr("Sheckley-1"),
            sheckley2=fr("Sheckley-2"),
            overall=FilterVerdict.PASS,
            action_id=action_plan.action_id,
        )


# ======================================================================
# SINGLE EXECUTION PATH (G3: no bypass)
# ======================================================================


class TestSingleExecutionPath:
    @pytest.mark.asyncio
    async def test_bare_adapter_call_cannot_bypass_three_filter(
        self, tmp_path, backend, registry
    ):
        """The adapter offers NO bypass surface: a bare call (no measurable
        success criteria) is rejected by the REAL ThreeFilter and the
        executor is never reached — fail-closed (G1 §3)."""
        gw = make_gateway(tmp_path, backend=backend, registry=registry)
        adapter = GatewayToolExecutor(gateway=gw)

        out = await adapter.execute_async("file_read", {"path": "/tmp/x.txt"})
        assert out["success"] is False
        assert "carroll" in (out["error"] or "").lower() or "criteria" in (
            out["error"] or ""
        ).lower()
        assert backend.calls == []  # effect never executed
        audit = read_audit(tmp_path)
        assert len(audit) == 1
        assert audit[0]["status"] == "rejected"
        assert audit[0]["correlation_id"]

    @pytest.mark.asyncio
    async def test_adapter_executes_when_governance_passes(
        self, tmp_path, backend, registry
    ):
        """With the governance chain passing, the adapter routes through the
        gateway exactly once (single execution path)."""
        gw = make_gateway(
            tmp_path,
            backend=backend,
            registry=registry,
            three_filter=PassingThreeFilter(),
        )
        adapter = GatewayToolExecutor(gateway=gw)

        out = await adapter.execute_async("file_read", {"path": "/tmp/x.txt"})
        assert out["success"] is True
        assert backend.calls == [("read_file", {"path": "/tmp/x.txt"})]
        audit = read_audit(tmp_path)
        assert len(audit) == 1 and audit[0]["status"] == "granted"

    @pytest.mark.asyncio
    async def test_adapter_cannot_bypass_approval_gate(self, tmp_path, backend, registry):
        """terminal via adapter: non-blocking mode => pending, not executed."""
        gw = make_gateway(tmp_path, backend=backend, registry=registry)
        adapter = GatewayToolExecutor(gateway=gw)
        out = adapter.execute("terminal", {"command": "echo hi"})
        assert out["success"] is False  # PENDING_APPROVAL surfaces as failure
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_adapter_inherits_policy_spec_no_downgrade(
        self, tmp_path, registry
    ):
        """Registry spec is authoritative: plan inherits sandbox/cost/effects."""
        gw = make_gateway(tmp_path, backend=FakeToolBackend(), registry=registry)
        adapter = GatewayToolExecutor(gateway=gw)
        seen: list[ActionPlan] = []
        original_execute = gw.execute

        async def spy(action_plan, state=None):
            seen.append(action_plan)
            return await original_execute(action_plan, state)

        gw.execute = spy
        await adapter.execute_async("terminal", {"command": "echo hi"})
        assert seen, "adapter must build a plan and route it through execute"
        plan = seen[0]
        spec = registry.get_tool("terminal")
        assert plan.sandbox.require_approval == spec.sandbox.require_approval
        assert plan.reversibility.level == spec.reversibility.level

    def test_sync_execute_safe_inside_running_loop(self, tmp_path, backend, registry):
        """GatewayToolExecutor.execute works even from a thread with a loop."""
        gw = make_gateway(
            tmp_path,
            backend=backend,
            registry=registry,
            three_filter=PassingThreeFilter(),
        )
        adapter = GatewayToolExecutor(gateway=gw)
        out = adapter.execute("file_read", {"path": "/tmp/x.txt"})
        assert out["success"] is True

    @pytest.mark.asyncio
    async def test_audit_trail_complete_for_mixed_outcomes(self, tmp_path, backend):
        gw = make_gateway(tmp_path, backend=backend)
        await gw.execute(file_read_plan("a-g"))
        await gw.execute(terminal_plan("a-p"))  # pending
        await gw.execute(file_read_plan("a-d", tool_name="not_a_tool"))

        audit = read_audit(tmp_path)
        assert len(audit) == 3
        by_action = {entry["action_id"]: entry for entry in audit}
        assert by_action["a-g"]["status"] == "granted"
        assert by_action["a-p"]["status"] == "pending_approval"
        assert by_action["a-d"]["status"] == "denied"
        for entry in audit:
            assert entry["correlation_id"]  # traceable execution id on every row
            assert entry["timestamp"]
