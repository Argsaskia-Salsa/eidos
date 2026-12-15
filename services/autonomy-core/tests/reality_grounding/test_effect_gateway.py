"""Phase 4.9 — EffectGateway tests (G3 gate: single execution path + fail-closed).

Covers the acceptance criteria of task t_ce3d8ebd:
- All effects route through EffectGateway (no bypass possible)
- ThreeFilter rejection -> effect NOT executed, logged, Hindsight persisted
- Approval queue works for REVERSIBLE_HARD / IRREVERSIBLE tools
- ResourceBudget enforces per-tick limits (CPU / memory / network / tokens)
- HermesToolExecutor executes tools in-process via the Hermes library (G1 §2)
- Execution logging + Hindsight persistence (correlation_id,
  confidence_boost_exclusion)
- Integration: EffectGateway + ThreeFilter + ToolRegistry (real tools.yaml)
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from autonomy_core.effect_gateway import (
    APPROVAL_REVERSIBILITY_CLASSES,
    ApprovalQueue,
    EffectGateway,
    EffectGatewayConfig,
    ExecutionResult,
    ExecutionStatus,
    GatewayToolExecutor,
    ResourceBudget,
    _reversibility_class_value,
    get_effect_gateway,
    reset_effect_gateway,
)
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.tool_registry import ToolRegistry
from autonomy_core.governance.types import (
    ActionPlan,
    ActionType,
    Effect,
    EffectType,
    FilterResult,
    FilterVerdict,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
    ThreeFilterResult,
)
from autonomy_core.hermes_tool_executor import (
    TOOL_NAME_MAP,
    HermesAgentToolBackend,
    HermesToolExecutor,
    map_handler,
)

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


@pytest.fixture
def registry() -> ToolRegistry:
    """Fresh ToolRegistry from the single-source tools.yaml policy."""
    return ToolRegistry(policy_path=TOOL_POLICY_PATH)


def make_config(tmp_path: Path, **overrides) -> EffectGatewayConfig:
    """Config with every persistence path inside tmp_path (no real FS writes)."""
    defaults = {
        "audit_log_path": tmp_path / "effect_audit.jsonl",
        "approval_queue_path": tmp_path / "approvals.json",
        "approval_blocking": False,
    }
    defaults.update(overrides)
    return EffectGatewayConfig(**defaults)


@pytest.fixture
def config(tmp_path: Path) -> EffectGatewayConfig:
    return make_config(tmp_path)


class FakeToolBackend:
    """Recording in-process backend stub (no Hermes import needed)."""

    def __init__(self, result=None, delay: float = 0.0, fail: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self._result = result if result is not None else {"content": "fake", "total_lines": 1}
        self._delay = delay
        self._fail = fail
        self.available = True
        self.import_error = None

    def dispatch(self, name: str, args: dict):
        self.calls.append((name, dict(args)))
        if self._delay:
            time.sleep(self._delay)
        if self._fail:
            return {"error": "fake executor failure"}
        return self._result


class UnavailableBackend:
    """Backend that cannot execute (simulated missing Hermes dependency)."""

    available = False
    import_error = "simulated: ModuleNotFoundError"

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def dispatch(self, name: str, args: dict):
        self.calls.append((name, args))
        return {"error": "executor_unavailable: simulated"}


class StubThreeFilter:
    """ThreeFilter stub producing a fixed overall verdict (unit isolation)."""

    def __init__(self, overall: FilterVerdict = FilterVerdict.PASS):
        self.overall = overall
        self.calls: list[str] = []

    def evaluate(self, action_plan: ActionPlan) -> ThreeFilterResult:
        self.calls.append(action_plan.action_id)

        def fr(name: str) -> FilterResult:
            return FilterResult(filter_name=name, verdict=self.overall, reason=f"stub {name}")

        return ThreeFilterResult(
            carroll=fr("Carroll"),
            sheckley1=fr("Sheckley-1"),
            sheckley2=fr("Sheckley-2"),
            overall=self.overall,
            action_id=action_plan.action_id,
        )


def make_gateway(
    tmp_path: Path,
    backend=None,
    three_filter=None,
    registry: ToolRegistry | None = None,
    **config_overrides,
) -> EffectGateway:
    cfg = make_config(tmp_path, **config_overrides)
    executor = HermesToolExecutor(backend=backend) if backend is not None else None
    return EffectGateway(
        config=cfg,
        registry=registry if registry is not None else ToolRegistry(policy_path=TOOL_POLICY_PATH),
        three_filter=three_filter,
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
                rollback_action="terminal",
                rollback_params={"cmd": "echo rollback"},
            )
        ],
        "reversibility": ReversibilitySpec(
            level=ReversibilityLevel.IRREVERSIBLE,
            rollback_plan="Cannot undo shell effects",
            compensation_plan="Verify output manually",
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


# ======================================================================
# 1. EXECUTION FLOW (deliverables 4.9.1 / 4.9.2)
# ======================================================================


class TestExecutionFlow:
    @pytest.mark.asyncio
    async def test_granted_full_flow(self, tmp_path, registry):
        backend = FakeToolBackend(result={"content": "data", "total_lines": 2})
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.GRANTED
        assert result.executed is True
        assert result.output == {"content": "data", "total_lines": 2}
        assert result.correlation_id
        assert backend.calls == [("read_file", {"path": "/tmp/x.txt"})]
        # budget consumed
        usage = gw.resource_budget.get_tick_usage()
        assert usage["cpu_seconds"] == pytest.approx(0.1)
        assert usage["memory_mb"] == pytest.approx(1.0)
        # audit + hindsight present
        assert result.audit_entry["status"] == "granted"
        assert result.hindsight["confidence_boost_exclusion"] is False

    @pytest.mark.asyncio
    async def test_unknown_tool_denied(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        plan = file_read_plan(tool_name="nonexistent_tool")
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.DENIED
        assert "policy_violation" in result.audit_entry.get("reason", "") + str(result.error)
        assert backend.calls == []  # executor never reached

    @pytest.mark.asyncio
    async def test_param_schema_violation_denied(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        plan = file_read_plan(params={})  # file_read requires "path"
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.DENIED
        assert "param_schema" in str(result.error)
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_blocked_coupling_denied(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        # terminal blocks ethical_A_O
        plan = terminal_plan(coupling_type="ethical_A_O")
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.DENIED
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_executor_failure_surfaces_as_error(self, tmp_path, registry):
        backend = FakeToolBackend(fail=True)
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.ERROR
        assert "fake executor failure" in str(result.error)
        # failed execution must NOT consume budget
        assert gw.resource_budget.get_tick_usage() == {}

    @pytest.mark.asyncio
    async def test_execution_timeout_kill_switch(self, tmp_path, registry):
        backend = FakeToolBackend(delay=0.4)
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(),
            registry=registry,
            max_timeout_seconds=0.05,
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.TIMEOUT
        assert "timeout" in str(result.error).lower()

    @pytest.mark.asyncio
    async def test_state_recorded_in_audit(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )

        result = await gw.execute(file_read_plan(), state=object())

        assert result.audit_entry["state_provided"] is True
        result2 = await gw.execute(file_read_plan(action_id="a2"))
        assert result2.audit_entry["state_provided"] is False

    @pytest.mark.asyncio
    async def test_effective_cost_falls_back_to_tool_spec(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        # plan declares zero cost -> tool spec cost (cpu 0.1) is used
        plan = file_read_plan(resource_cost=ResourceCost())
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.GRANTED
        assert gw.resource_budget.get_tick_usage()["cpu_seconds"] == pytest.approx(0.1)

    @pytest.mark.asyncio
    async def test_a12_actual_token_usage_override(self, tmp_path, registry):
        backend = FakeToolBackend(
            result={"content": "llm", "metadata": {"token_usage": {"total_tokens": 500}}}
        )
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        plan = file_read_plan(
            tool_name="file_read",  # has handler mapping
            coupling_type="tactical_A_W",  # tool requires this coupling
            params={"path": "/tmp/x.txt"},
            effects=[
                Effect(type=EffectType.RESOURCE_ALLOC, coupling_type="strategic_A_W", magnitude=0.5)
            ],
            reversibility=ReversibilitySpec(level=ReversibilityLevel.FULLY_REVERSIBLE),
            sandbox=SandboxSpec(mode=SandboxMode.READ_ONLY, require_approval=False),
            action_type=ActionType.TOOL_CALL,
        )
        # No approval needed (FULLY_REVERSIBLE + READ_ONLY); test focuses on token override
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.GRANTED
        # actual token count (500) consumed instead of the spec estimate (0)
        assert gw.resource_budget.get_tick_usage()["token_count"] == pytest.approx(500)


# ======================================================================
# 2. THREEFILTER FAIL-CLOSED (deliverable 4.9.6, G1 §3, acceptance #2)
# ======================================================================


class TestThreeFilterFailClosed:
    @pytest.mark.asyncio
    async def test_fail_rejected_not_executed(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(FilterVerdict.FAIL),
            registry=registry,
        )

        result = await gw.execute(file_read_plan())

        # effect NOT executed
        assert result.status == ExecutionStatus.REJECTED
        assert backend.calls == []
        # logged
        assert result.audit_entry["reason"] == "three_filter_rejected"
        assert result.three_filter["overall"] == "fail"
        # Hindsight persisted with boost exclusion
        assert result.hindsight is not None
        assert result.hindsight["confidence_boost_exclusion"] is True
        assert result.confidence_boost_exclusion is True

    @pytest.mark.asyncio
    async def test_defer_denied(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(FilterVerdict.DEFER),
            registry=registry,
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.DENIED
        assert result.audit_entry["reason"] == "three_filter_defer"
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_ask_routes_to_approval_queue(self, tmp_path, registry):
        backend = FakeToolBackend()
        # file_read is a soft tool, but the ASK verdict must still gate it
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(FilterVerdict.ASK),
            registry=registry,
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.PENDING_APPROVAL
        assert backend.calls == []
        assert len(gw.approval_queue.get_pending()) == 1
        assert "three_filter=ASK" in gw.approval_queue.get_pending()[0]["reason"]

    @pytest.mark.asyncio
    async def test_real_three_filter_fail_no_success_criteria(self, tmp_path, registry):
        """Real Carroll filter: no measurable criteria => FAIL => REJECTED."""
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=ThreeFilter(registry), registry=registry
        )

        plan = file_read_plan(metadata={"goal_id": "g"})  # no success_criteria
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.REJECTED
        assert backend.calls == []
        assert result.hindsight["confidence_boost_exclusion"] is True
        # the rejection reason names the failing filter
        assert "Carroll" in str(result.error)

    @pytest.mark.asyncio
    async def test_real_three_filter_pass_executes(self, tmp_path, registry):
        """Integration: real ThreeFilter PASS on a compliant plan => GRANTED."""
        backend = FakeToolBackend(result={"content": "real-path"})
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=ThreeFilter(registry), registry=registry
        )

        result = await gw.execute(file_read_plan())

        assert result.status == ExecutionStatus.GRANTED
        assert result.three_filter["overall"] == "pass"
        assert backend.calls  # executor reached with the mapped handler

    @pytest.mark.asyncio
    async def test_a07_gate_cache_quarantines_ask(self, tmp_path, registry):
        tf = ThreeFilter(registry)
        gw = make_gateway(tmp_path, backend=FakeToolBackend(), three_filter=tf, registry=registry)

        # Plan yielding ASK: measurable criteria + effects + coupling, but no goal link
        ask_plan = file_read_plan(
            action_id="ask-1",
            metadata={"success_criteria": "measurable score >= 1"},  # no goal_id/goal_source
        )
        r1 = await gw.execute(ask_plan)
        assert r1.status == ExecutionStatus.PENDING_APPROVAL  # ASK -> approval queue
        # A07: second evaluation served from the gate cache (same object)
        cached = tf.get_cached_result("ask-1")
        assert cached is not None
        assert cached.overall == FilterVerdict.ASK

    @pytest.mark.asyncio
    async def test_rejection_persisted_to_hindsight_pending(self, tmp_path, registry):
        """No retain hook wired => rejection payload queued for the tool system."""
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            three_filter=StubThreeFilter(FilterVerdict.FAIL),
            registry=registry,
        )

        await gw.execute(file_read_plan())

        pending = gw.get_pending_hindsight()
        assert len(pending) == 1
        assert pending[0]["confidence_boost_exclusion"] is True
        assert (
            "three_filter_rejected" in pending[0]["content"] or "rejected" in pending[0]["content"]
        )


# ======================================================================
# 3. APPROVAL QUEUE (deliverable 4.9.4, acceptance #3)
# ======================================================================


class TestApprovalQueue:
    @pytest.mark.asyncio
    async def test_irreversible_tool_pending_nonblocking(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        result = await gw.execute(terminal_plan())

        # IRREVERSIBLE + require_approval => queued, never executed this tick
        assert result.status == ExecutionStatus.PENDING_APPROVAL
        assert backend.calls == []
        pending = gw.approval_queue.get_pending()
        assert len(pending) == 1
        assert pending[0]["action_id"] == "a-term"
        assert "irreversible" in pending[0]["reason"]
        # persisted to disk
        assert make_config(tmp_path).approval_queue_path.exists()

    @pytest.mark.asyncio
    async def test_compensable_tool_is_reversible_hard_approval(self, tmp_path, registry):
        """4.10 taxonomy: COMPENSABLE => REVERSIBLE_HARD => approval required."""
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        plan = file_read_plan(
            tool_name="git_commit",
            coupling_type="strategic_A_W",
            params={"message": "checkpoint"},
            effects=[
                Effect(
                    type=EffectType.KNOWLEDGE_WRITE, coupling_type="strategic_A_W", magnitude=0.5
                )
            ],
            reversibility=ReversibilitySpec(level=ReversibilityLevel.COMPENSABLE),
            sandbox=SandboxSpec(mode=SandboxMode.RESTRICTED, require_approval=False),
        )
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.PENDING_APPROVAL
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_blocking_approval_granted(self, tmp_path, registry):
        backend = FakeToolBackend(result={"exit_code": 0})
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(),
            registry=registry,
            approval_blocking=True,
            approval_timeout_seconds=5.0,
        )

        task = asyncio.create_task(gw.execute(terminal_plan()))
        await asyncio.sleep(0.05)  # let the request reach the queue
        pending = gw.approval_queue.get_pending()
        assert len(pending) == 1
        gw.approval_queue.approve(pending[0]["approval_id"], True, "looks safe")
        result = await task

        assert result.status == ExecutionStatus.GRANTED
        assert backend.calls == [("terminal", {"command": "echo hello"})]
        assert result.audit_entry["approval_result"] == "approved"

    @pytest.mark.asyncio
    async def test_blocking_approval_denied(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path,
            backend=backend,
            three_filter=StubThreeFilter(),
            registry=registry,
            approval_blocking=True,
            approval_timeout_seconds=5.0,
        )

        task = asyncio.create_task(gw.execute(terminal_plan()))
        await asyncio.sleep(0.05)
        pending = gw.approval_queue.get_pending()
        gw.approval_queue.approve(pending[0]["approval_id"], False, "not now")
        result = await task

        assert result.status == ExecutionStatus.DENIED
        assert "approval_denied" in result.audit_entry["reason"]
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_blocking_approval_timeout(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            three_filter=StubThreeFilter(),
            registry=registry,
            approval_blocking=True,
            approval_timeout_seconds=0.1,
        )

        result = await gw.execute(terminal_plan())

        assert result.status == ExecutionStatus.TIMEOUT
        assert "approval" in result.audit_entry["reason"]

    @pytest.mark.asyncio
    async def test_queue_full_fail_closed(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            three_filter=StubThreeFilter(),
            registry=registry,
            max_pending_approvals=0,
        )

        result = await gw.execute(terminal_plan())

        assert result.status == ExecutionStatus.DENIED
        assert result.audit_entry["reason"] == "approval_queue_full"

    def test_orphan_resolution_after_restart(self, config):
        """FIX-021: entries loaded from disk resolve without live futures."""
        queue = ApprovalQueue(config)
        queue._pending["orphan1"] = {
            "grant_id": "g1",
            "action_plan": {"action_id": "a-orphan"},
            "reason": "test",
            "requested_at": datetime.now(UTC).isoformat(),
        }
        queue._save()

        reloaded = ApprovalQueue(config)
        assert reloaded.approve("orphan1", True) is True
        assert reloaded.get_pending() == []
        assert reloaded.approve("missing-id", True) is False

    def test_cleanup_expired_fail_closed(self, config):
        queue = ApprovalQueue(config)
        old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        queue._pending["old"] = {
            "grant_id": "g",
            "action_plan": {"action_id": "a"},
            "reason": "r",
            "requested_at": old,
        }
        queue._pending["junk"] = {
            "grant_id": "g",
            "action_plan": {"action_id": "a"},
            "reason": "r",
            "requested_at": "not-a-date",
        }

        assert queue.cleanup_expired(max_age_seconds=3600.0) == 2
        assert queue.get_pending() == []

    def test_approval_classes_constant(self):
        assert APPROVAL_REVERSIBILITY_CLASSES == {"reversible_hard", "irreversible"}


# ======================================================================
# 4. RESOURCE BUDGET (deliverable 4.9.5, acceptance #4)
# ======================================================================


class TestResourceBudget:
    def test_tick_cpu_budget_enforced(self):
        cfg = EffectGatewayConfig(tick_cpu_seconds=1.0)
        budget = ResourceBudget(cfg)
        budget.consume(ResourceCost(cpu_seconds=0.8))
        ok, err = budget.check_budget(ResourceCost(cpu_seconds=0.5))
        assert ok is False
        assert "tick cpu_seconds budget exceeded" in err

    def test_tick_token_budget_enforced(self):
        cfg = EffectGatewayConfig(tick_token_count=100)
        budget = ResourceBudget(cfg)
        ok, _ = budget.check_budget(ResourceCost(token_count=150))
        assert ok is False
        budget.consume(ResourceCost(token_count=150))
        ok2, err2 = budget.check_budget(ResourceCost(token_count=1))
        assert ok2 is False
        assert "token_count" in err2

    def test_tick_memory_and_network_enforced(self):
        cfg = EffectGatewayConfig(tick_memory_mb=10.0, tick_network_bytes=100)
        budget = ResourceBudget(cfg)
        ok_mem, _ = budget.check_budget(ResourceCost(memory_mb=20.0))
        assert ok_mem is False
        ok_net, _ = budget.check_budget(ResourceCost(network_bytes=500))
        assert ok_net is False

    def test_weighted_budget_from_tools_yaml(self, tmp_path, registry):
        """tools.yaml policies.tick_resource_budget is the single source (G1 §8)."""
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )
        policies = registry.get_policies()
        assert gw.resource_budget.tick_weighted_budget == float(policies["tick_resource_budget"])

    def test_weighted_tick_budget_exceeded(self):
        cfg = EffectGatewayConfig(tick_weighted_budget=5.0)
        budget = ResourceBudget(cfg)
        # weight = cpu*1.0 + mem*0.1 + ...
        budget.consume(ResourceCost(cpu_seconds=4.0, memory_mb=5.0))  # 4.0 + 0.5 = 4.5
        ok, err = budget.check_budget(ResourceCost(cpu_seconds=1.0))
        assert ok is False
        assert "weighted_total" in err

    def test_begin_tick_resets_counters(self):
        cfg = EffectGatewayConfig(tick_cpu_seconds=1.0)
        budget = ResourceBudget(cfg)
        budget.begin_tick()
        budget.consume(ResourceCost(cpu_seconds=0.9))
        assert budget.check_budget(ResourceCost(cpu_seconds=0.5))[0] is False
        budget.begin_tick()
        assert budget.check_budget(ResourceCost(cpu_seconds=0.5))[0] is True
        assert budget.get_tick_usage() == {}
        assert budget.tick_id == 2

    def test_daily_token_budget(self):
        cfg = EffectGatewayConfig(daily_token_budget=100)
        budget = ResourceBudget(cfg)
        budget.consume_tokens(80)
        ok, err = budget.check_budget(ResourceCost(token_count=50))
        assert ok is False
        assert "daily tokens" in err

    def test_daily_api_and_cpu_budgets(self):
        cfg = EffectGatewayConfig(daily_api_call_budget=2, daily_cpu_seconds_budget=5.0)
        budget = ResourceBudget(cfg)
        budget.consume(ResourceCost(api_calls=2))
        assert budget.check_budget(ResourceCost(api_calls=1))[0] is False
        budget2 = ResourceBudget(cfg)
        budget2.consume(ResourceCost(cpu_seconds=4.5))
        assert budget2.check_budget(ResourceCost(cpu_seconds=1.0))[0] is False

    @pytest.mark.asyncio
    async def test_gateway_denies_on_budget_exceeded(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            three_filter=StubThreeFilter(),
            registry=registry,
            tick_cpu_seconds=0.05,  # file_read spec cost is 0.1 cpu
        )
        result = await gw.execute(file_read_plan())
        assert result.status == ExecutionStatus.DENIED
        assert result.audit_entry["reason"] == "budget_exceeded"


# ======================================================================
# 5. HERMES BRIDGE (deliverable 4.9.7, G1 §2, acceptance #5)
# ======================================================================


class TestHermesBridge:
    def test_tool_name_map(self):
        assert map_handler("file_read") == "read_file"
        assert map_handler("file_write") == "write_file"
        assert map_handler("terminal") == "terminal"
        assert map_handler("git_push") is None  # no in-process handler
        assert TOOL_NAME_MAP["read_file"] == "read_file"

    @pytest.mark.asyncio
    async def test_fake_backend_dispatch_and_mapping(self):
        backend = FakeToolBackend(result={"content": "ok"})
        executor = HermesToolExecutor(backend=backend)
        out = await executor.execute_async("file_read", {"path": "/tmp/a"})
        assert out["success"] is True
        assert backend.calls == [("read_file", {"path": "/tmp/a"})]

    @pytest.mark.asyncio
    async def test_unmapped_tool_no_handler(self):
        executor = HermesToolExecutor(backend=FakeToolBackend())
        out = await executor.execute_async("git_push", {"branch": "main"})
        assert out["success"] is False
        assert "no_handler" in out["error"]

    @pytest.mark.asyncio
    async def test_unavailable_backend_fail_closed(self):
        executor = HermesToolExecutor(backend=UnavailableBackend())
        assert executor.available is False
        out = await executor.execute_async("file_read", {"path": "/x"})
        assert out["success"] is False
        assert "executor_unavailable" in out["error"]

    @pytest.mark.asyncio
    async def test_gateway_denies_when_executor_unavailable(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path,
            backend=UnavailableBackend(),
            three_filter=StubThreeFilter(),
            registry=registry,
        )
        result = await gw.execute(file_read_plan())
        assert result.status == ExecutionStatus.DENIED
        assert result.audit_entry["reason"] == "executor_unavailable"

    def test_backend_missing_root_reports_unavailable(self):
        backend = HermesAgentToolBackend(hermes_root="/nonexistent-hermes-root")
        assert backend.available is False
        assert "not found" in (backend.import_error or "")
        result = backend.dispatch("read_file", {"path": "/x"})
        assert "error" in result
        assert "executor_unavailable" in result["error"]

    def test_backend_env_root_resolution(self, monkeypatch):
        monkeypatch.setenv("HERMES_AGENT_HOME", "/tmp/fake-hermes-home")
        backend = HermesAgentToolBackend()
        assert str(backend.hermes_root) == "/tmp/fake-hermes-home"

    @pytest.mark.asyncio
    async def test_real_hermes_backend_in_process(self, tmp_path):
        """G1 §2 acceptance: real in-process execution via the Hermes library.

        When the Hermes tool library resolves in this runtime, a real tool
        (read_file) executes in-process and returns content. When it cannot
        resolve (missing deps / different interpreter), the bridge MUST fail
        closed — both branches assert governance behavior, never a silent ok.
        """
        backend = HermesAgentToolBackend()  # default resolution (~/.hermes/hermes-agent)
        # Use unique filename AND content to avoid Hermes deduplication cache
        import uuid

        unique_id = uuid.uuid4().hex[:8]
        target = tmp_path / f"real_{unique_id}.txt"
        target.write_text(f"hermes-in-process-{unique_id}\n", encoding="utf-8")

        if not backend.available:
            # fail-closed branch: dispatch must report the unavailability
            result = backend.dispatch("read_file", {"path": str(target)})
            assert isinstance(result, dict) and "error" in result
            return

        # Test the executor path (what the gateway uses) - single read to avoid dedup
        executor = HermesToolExecutor(backend=backend)
        out = await executor.execute_async("file_read", {"path": str(target)})
        assert out["success"] is True
        assert f"hermes-in-process-{unique_id}" in str(out["output"])

    def test_normalize_dispatch_results(self):
        from autonomy_core.hermes_tool_executor import _normalize_dispatch_result

        assert _normalize_dispatch_result("plain")["success"] is True
        err = _normalize_dispatch_result({"error": "boom"})
        assert err["success"] is False and "boom" in err["error"]
        ok = _normalize_dispatch_result(
            {"content": "x", "metadata": {"token_usage": {"total_tokens": 5}}}
        )
        assert ok["success"] is True and ok["metadata"]["token_usage"]["total_tokens"] == 5


# ======================================================================
# 6. LOGGING + HINDSIGHT PERSISTENCE (deliverable 4.9.8)
# ======================================================================


class TestLoggingAndHindsight:
    @pytest.mark.asyncio
    async def test_audit_jsonl_written(self, tmp_path, registry):
        cfg = make_config(tmp_path)
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )

        await gw.execute(file_read_plan())

        audit_file = cfg.audit_log_path
        assert audit_file.exists()
        lines = [json.loads(line) for line in audit_file.read_text().splitlines() if line.strip()]
        assert len(lines) == 1
        assert lines[0]["status"] == "granted"
        assert lines[0]["correlation_id"]
        assert lines[0]["action_id"] == "a-read"

    @pytest.mark.asyncio
    async def test_correlation_id_unique_and_propagated(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )

        r1 = await gw.execute(file_read_plan(action_id="a1"))
        r2 = await gw.execute(file_read_plan(action_id="a2"))

        assert r1.correlation_id != r2.correlation_id
        for r in (r1, r2):
            assert r.audit_entry["correlation_id"] == r.correlation_id
            assert r.hindsight["correlation_id"] == r.correlation_id

    @pytest.mark.asyncio
    async def test_hindsight_payload_structure(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )

        result = await gw.execute(file_read_plan())
        payload = result.hindsight

        assert payload["context"] == "effect_gateway"
        assert "effect_gateway" in payload["tags"]
        assert result.status.value in payload["tags"]
        assert "correlation_id" in payload["content"]
        assert "confidence_boost_exclusion: False" in payload["content"]

    @pytest.mark.asyncio
    async def test_hindsight_retain_hook_called(self, tmp_path, registry):
        retained: list[dict] = []
        cfg = make_config(tmp_path)
        gw = EffectGateway(
            config=cfg,
            registry=ToolRegistry(policy_path=TOOL_POLICY_PATH),
            three_filter=StubThreeFilter(),
            tool_executor=HermesToolExecutor(backend=FakeToolBackend()),
            hindsight_retain=retained.append,
        )

        result = await gw.execute(file_read_plan())

        assert len(retained) == 1
        assert retained[0]["correlation_id"] == result.correlation_id
        assert result.hindsight["retained"] is True
        assert gw.get_pending_hindsight() == []

    @pytest.mark.asyncio
    async def test_hindsight_retain_failure_queues_payload(self, tmp_path, registry):
        def broken_retain(payload):
            raise RuntimeError("hindsight down")

        cfg = make_config(tmp_path)
        gw = EffectGateway(
            config=cfg,
            registry=ToolRegistry(policy_path=TOOL_POLICY_PATH),
            three_filter=StubThreeFilter(),
            tool_executor=HermesToolExecutor(backend=FakeToolBackend()),
            hindsight_retain=broken_retain,
        )

        result = await gw.execute(file_read_plan())

        assert result.hindsight["retained"] is False
        assert len(gw.get_pending_hindsight()) == 1  # queued for later drain

    @pytest.mark.asyncio
    async def test_drain_hindsight_pending(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )
        await gw.execute(file_read_plan())

        drained = gw.get_pending_hindsight(drain=True)
        assert len(drained) == 1
        assert gw.get_pending_hindsight() == []

    @pytest.mark.asyncio
    async def test_metrics_surface(self, tmp_path, registry):
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )
        await gw.execute(file_read_plan())

        metrics = gw.get_metrics()
        assert metrics["audit_entries"] == 1
        assert metrics["hindsight_pending"] == 1
        assert metrics["pending_approvals"] == 0
        assert metrics["tick_usage"]["cpu_seconds"] == pytest.approx(0.1)

    def test_construction_does_not_touch_real_fs(self, tmp_path, registry):
        cfg = make_config(tmp_path)
        EffectGateway(config=cfg, registry=registry, three_filter=StubThreeFilter())
        # lazy mkdir: nothing written until the first execute
        assert not cfg.audit_log_path.exists()
        assert not cfg.approval_queue_path.exists()


# ======================================================================
# 7. NO-BYPASS ENFORCEMENT (acceptance #1)
# ======================================================================


class MockGateway:
    """Records plans; stands in for EffectGateway in adapter tests."""

    def __init__(self, registry: ToolRegistry):
        self.registry = registry
        self.plans: list[ActionPlan] = []
        self._result = ExecutionResult(
            correlation_id="mock-c",
            action_id="",
            status=ExecutionStatus.GRANTED,
            output={"output": "adapter-ok"},
        )

    async def execute(self, plan: ActionPlan, state=None) -> ExecutionResult:
        self.plans.append(plan)
        self._result.action_id = plan.action_id
        return self._result


class TestNoBypass:
    @pytest.mark.asyncio
    async def test_adapter_routes_through_gateway(self, registry):
        mock = MockGateway(registry)
        adapter = GatewayToolExecutor(gateway=mock)

        out = await adapter.execute_async("file_read", {"path": "/tmp/x"})

        assert out == {"success": True, "output": "adapter-ok", "error": None}
        assert len(mock.plans) == 1
        assert mock.plans[0].tool_name == "file_read"

    @pytest.mark.asyncio
    async def test_adapter_inherits_tool_spec(self, registry):
        """Spec is authoritative: reversibility/cost/sandbox inherited, not defaulted."""
        mock = MockGateway(registry)
        adapter = GatewayToolExecutor(gateway=mock)

        await adapter.execute_async("terminal", {"command": "ls"})

        plan = mock.plans[0]
        spec = registry.get("terminal")
        assert plan.reversibility.level == spec.reversibility.level
        assert plan.resource_cost.cpu_seconds == spec.resource_cost.cpu_seconds
        assert plan.sandbox.require_approval == spec.sandbox.require_approval
        assert plan.effects == spec.default_effects

    @pytest.mark.asyncio
    async def test_adapter_sync_wrapper(self, registry):
        mock = MockGateway(registry)
        adapter = GatewayToolExecutor(gateway=mock)

        out = adapter.execute("file_read", {"path": "/tmp/x"})  # no running loop
        assert out["success"] is True

        # inside a running loop: thread-based fallback
        out2 = await asyncio.to_thread(adapter.execute, "file_read", {"path": "/tmp/y"})
        assert out2["success"] is True
        assert len(mock.plans) == 2

    @pytest.mark.asyncio
    async def test_adapter_denied_status_surfaces_error(self, registry):
        mock = MockGateway(registry)
        mock._result = ExecutionResult(
            correlation_id="mock-c",
            action_id="a",
            status=ExecutionStatus.REJECTED,
            error="rejected by filters",
        )
        adapter = GatewayToolExecutor(gateway=mock)

        out = await adapter.execute_async("file_read", {"path": "/x"})
        assert out["success"] is False
        assert out["error"] == "rejected by filters"

    def test_no_public_raw_executor_getter(self):
        """The gateway module exposes no function handing out the raw executor."""
        import autonomy_core.effect_gateway as eg

        raw_getters = [n for n in dir(eg) if n.startswith("get_") and "executor" in n.lower()]
        assert raw_getters == []
        assert "GatewayToolExecutor" in eg.__all__
        assert "EffectGateway" in eg.__all__

    @pytest.mark.asyncio
    async def test_unvalidated_plan_never_reaches_executor(self, tmp_path, registry):
        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path, backend=backend, three_filter=StubThreeFilter(), registry=registry
        )

        # unknown tool: policy validation must stop it before the executor
        result = await gw.execute(file_read_plan(tool_name="rm_rf_everything"))
        assert result.status == ExecutionStatus.DENIED
        assert backend.calls == []

    def test_global_gateway_singleton(self):
        reset_effect_gateway()
        try:
            gw1 = get_effect_gateway()
            gw2 = get_effect_gateway()
            assert gw1 is gw2
        finally:
            reset_effect_gateway()


# ======================================================================
# 8. CLASSIFICATION BRIDGE (Phase 4.10 integration)
# ======================================================================


class TestReversibilityClassification:
    def test_legacy_levels_map_to_classes(self):
        assert _reversibility_class_value(ReversibilityLevel.FULLY_REVERSIBLE) == "reversible_soft"
        assert _reversibility_class_value(ReversibilityLevel.COMPENSABLE) == "reversible_hard"
        assert _reversibility_class_value(ReversibilityLevel.IRREVERSIBLE) == "irreversible"

    def test_unknown_level_fail_closed(self):
        assert _reversibility_class_value("nonsense-level") == "irreversible"
        assert _reversibility_class_value(None) == "irreversible"

    @pytest.mark.asyncio
    async def test_plan_escalation_triggers_approval(self, tmp_path, registry):
        """A soft tool executed with an escalated (IRREVERSIBLE) plan => approval.

        Uses file_write which has requires_approval=true in the tool spec,
        so the plan's IRREVERSIBLE escalation is valid and triggers the
        gateway's approval flow (StubThreeFilter PASSes, approval required).
        """
        gw = make_gateway(
            tmp_path, backend=FakeToolBackend(), three_filter=StubThreeFilter(), registry=registry
        )

        # file_write has requires_approval=true in policy; plan escalates to IRREVERSIBLE
        plan = ActionPlan(
            action_id="a-write",
            action_type=ActionType.TOOL_CALL,
            coupling_type="tactical_A_W",
            tool_name="file_write",
            params={"path": "/tmp/test.txt", "content": "hello"},
            effects=[Effect(type=EffectType.FILE_OP, coupling_type="tactical_A_W", magnitude=0.6)],
            reversibility=ReversibilitySpec(level=ReversibilityLevel.IRREVERSIBLE),
            sandbox=SandboxSpec(mode=SandboxMode.RESTRICTED, require_approval=True),
            resource_cost=ResourceCost(cpu_seconds=0.2, memory_mb=5.0),
        )
        result = await gw.execute(plan)

        assert result.status == ExecutionStatus.PENDING_APPROVAL


# ======================================================================
# 9. RESULT SERIALIZATION
# ======================================================================


class TestExecutionResult:
    def test_to_dict(self):
        result = ExecutionResult(
            correlation_id="c1",
            action_id="a1",
            status=ExecutionStatus.GRANTED,
            resource_used=ResourceCost(cpu_seconds=1.0),
        )
        d = result.to_dict()
        assert d["correlation_id"] == "c1"
        assert d["status"] == "granted"
        assert d["executed"] is True
        assert d["confidence_boost_exclusion"] is False
        assert d["resource_weight"] == pytest.approx(1.0)

    def test_denied_result_exclusion(self):
        result = ExecutionResult(correlation_id="c", action_id="a", status=ExecutionStatus.DENIED)
        assert result.confidence_boost_exclusion is True
        assert result.executed is False
