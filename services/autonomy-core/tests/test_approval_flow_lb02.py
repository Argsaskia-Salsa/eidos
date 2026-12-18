"""LB-02: Approval Flow Completion — tests.

Covers the pieces the audit found missing around the existing
EffectGateway/ApprovalQueue:

- cross-process resolution (CLI writes a resolution; the daemon reconciles)
- full-fidelity action-plan serialization in the queue (re-execution needs
  tool_name + params, which ``ActionPlan.to_dict()`` drops)
- approval gate cache: single-use human grants with TTL
- quarantine: repeated failed approvals escalate with exponential backoff
- notifications: systemd journal + optional webhook
- in-process Hermes handler (``resolve_approval``) — approve without restart
- TTL expiry of pending requests (fail-closed)
- the ``approve_decision.py`` CLI itself
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from autonomy_core.effect_gateway import (
    ApprovalGateCache,
    ExecutionStatus,
    _approval_fingerprint,
    _plan_full_dict,
    action_plan_from_full_dict,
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

SERVICE_ROOT = Path(__file__).resolve().parents[1]
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"
CLI_PATH = SERVICE_ROOT / "scripts" / "approve_decision.py"


# ======================================================================
# TEST DOUBLES / HELPERS (mirror test_phase4_effect_governance_integration)
# ======================================================================


class FakeToolBackend:
    def __init__(self, available: bool = True):
        self.calls: list[tuple[str, dict]] = []
        self.available = available
        self.import_error = None

    def dispatch(self, name: str, args: dict):
        self.calls.append((name, dict(args)))
        return {"content": "fake", "total_lines": 1}


def make_config(tmp_path: Path, **overrides):
    from autonomy_core.effect_gateway import EffectGatewayConfig

    defaults = {
        "audit_log_path": tmp_path / "effect_audit.jsonl",
        "approval_queue_path": tmp_path / "approvals.json",
        "approval_blocking": False,
    }
    defaults.update(overrides)
    return EffectGatewayConfig(**defaults)


def make_gateway(
    tmp_path: Path,
    backend: FakeToolBackend | None = None,
    gate_cache: ApprovalGateCache | None = None,
    **config_overrides,
):
    from autonomy_core.effect_gateway import EffectGateway

    cfg = make_config(tmp_path, **config_overrides)
    registry = ToolRegistry(policy_path=TOOL_POLICY_PATH)
    executor = (
        HermesToolExecutor(backend=backend) if backend is not None else None
    )
    return EffectGateway(
        config=cfg,
        registry=registry,
        three_filter=ThreeFilter(registry),
        tool_executor=executor,
        gate_cache=gate_cache,
    )


def terminal_plan(action_id: str = "a-term", command: str = "echo hello", **overrides):
    defaults = {
        "action_id": action_id,
        "action_type": ActionType.TOOL_CALL,
        "coupling_type": "tactical_A_W",
        "tool_name": "terminal",
        "params": {"command": command},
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


def read_queue(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


class FakeClock:
    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# ======================================================================
# FINGERPRINT + FULL-FIDELITY SERIALIZATION
# ======================================================================


class TestFingerprintAndSerialization:
    def test_same_plan_same_fingerprint(self):
        assert _approval_fingerprint(terminal_plan()) == _approval_fingerprint(
            terminal_plan()
        )

    def test_different_params_different_fingerprint(self):
        fp1 = _approval_fingerprint(terminal_plan(command="echo a"))
        fp2 = _approval_fingerprint(terminal_plan(command="echo b"))
        assert fp1 != fp2

    def test_different_tool_different_fingerprint(self):
        fp1 = _approval_fingerprint(terminal_plan())
        plan2 = terminal_plan(tool_name="file_write")
        assert _approval_fingerprint(plan2) != fp1

    def test_full_dict_roundtrip(self):
        plan = terminal_plan()
        restored = action_plan_from_full_dict(_plan_full_dict(plan))
        assert restored.tool_name == plan.tool_name
        assert restored.params == plan.params
        assert restored.coupling_type == plan.coupling_type
        assert restored.reversibility.level == plan.reversibility.level
        assert restored.sandbox.require_approval == plan.sandbox.require_approval
        assert restored.sandbox.max_duration_seconds == plan.sandbox.max_duration_seconds
        assert len(restored.effects) == len(plan.effects)
        assert restored.effects[0].type == plan.effects[0].type
        assert restored.effects[0].magnitude == plan.effects[0].magnitude
        # fingerprint must survive the roundtrip (re-execution matches grants)
        assert _approval_fingerprint(restored) == _approval_fingerprint(plan)


# ======================================================================
# GATE CACHE (single-use grants + quarantine backoff)
# ======================================================================


class TestGateCache:
    def test_grant_is_single_use(self):
        cache = ApprovalGateCache(clock=FakeClock())
        cache.grant("fp1")
        assert cache.consume_grant("fp1") is True
        assert cache.consume_grant("fp1") is False

    def test_grant_expires_with_ttl(self):
        clock = FakeClock()
        cache = ApprovalGateCache(grant_ttl_seconds=900.0, clock=clock)
        cache.grant("fp1")
        clock.advance(901)
        assert cache.consume_grant("fp1") is False

    def test_no_quarantine_below_threshold(self):
        cache = ApprovalGateCache(quarantine_threshold=3, clock=FakeClock())
        cache.record_failure("fp1")
        cache.record_failure("fp1")
        quarantined, _ = cache.quarantine_state("fp1")
        assert quarantined is False

    def test_quarantine_at_threshold_with_base_backoff(self):
        cache = ApprovalGateCache(
            quarantine_threshold=3, base_backoff_seconds=60.0, clock=FakeClock()
        )
        for _ in range(3):
            cache.record_failure("fp1")
        quarantined, retry_after = cache.quarantine_state("fp1")
        assert quarantined is True
        assert retry_after == pytest.approx(60.0)

    def test_backoff_grows_exponentially(self):
        cache = ApprovalGateCache(
            quarantine_threshold=3,
            base_backoff_seconds=60.0,
            max_backoff_seconds=3600.0,
            clock=FakeClock(),
        )
        for _ in range(3):
            cache.record_failure("fp1")
        _, first = cache.quarantine_state("fp1")
        cache.record_failure("fp1")  # 4th failure
        _, second = cache.quarantine_state("fp1")
        assert second == pytest.approx(120.0)
        for _ in range(10):  # drive past the cap
            cache.record_failure("fp1")
        _, capped = cache.quarantine_state("fp1")
        assert capped == pytest.approx(3600.0)

    def test_quarantine_lapses_after_backoff(self):
        clock = FakeClock()
        cache = ApprovalGateCache(
            quarantine_threshold=1, base_backoff_seconds=60.0, clock=clock
        )
        cache.record_failure("fp1")
        assert cache.quarantine_state("fp1")[0] is True
        clock.advance(61)
        assert cache.quarantine_state("fp1")[0] is False

    def test_success_resets_failures(self):
        cache = ApprovalGateCache(quarantine_threshold=2, clock=FakeClock())
        cache.record_failure("fp1")
        cache.record_failure("fp1")
        cache.record_success("fp1")
        assert cache.failures("fp1") == 0
        assert cache.quarantine_state("fp1")[0] is False

    def test_grants_and_failures_are_independent(self):
        cache = ApprovalGateCache(quarantine_threshold=3, clock=FakeClock())
        cache.record_failure("fp1")
        cache.grant("fp2")
        assert cache.consume_grant("fp2") is True
        assert cache.failures("fp1") == 1


# ======================================================================
# CROSS-PROCESS FLOW: queue -> CLI resolution -> reconcile -> re-execute
# ======================================================================


class TestCrossProcessApprovalFlow:
    @pytest.mark.asyncio
    async def test_cli_approve_then_rerun_executes(self, tmp_path):
        backend = FakeToolBackend()
        gw1 = make_gateway(tmp_path, backend=backend)
        plan = terminal_plan()
        result = await gw1.execute(plan)
        assert result.status == ExecutionStatus.PENDING_APPROVAL
        assert backend.calls == []

        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        assert len(queue) == 1
        approval_id = next(iter(queue))
        entry = queue[approval_id]
        # full-fidelity data for re-execution is persisted
        assert entry["action_plan_full"]["tool_name"] == "terminal"
        assert entry["action_plan_full"]["params"] == {"command": "echo hello"}
        assert entry["fingerprint"]

        # --- "CLI" (separate process) writes a resolution ---
        entry["resolution"] = {
            "approved": True,
            "note": "ok by captain",
            "resolved_at": datetime.now(UTC).isoformat(),
            "resolved_by": "cli",
        }
        queue_path.write_text(json.dumps(queue))

        # --- daemon side: fresh gateway (restart-safe) reconciles ---
        gw2 = make_gateway(tmp_path, backend=backend)
        approved_plans = gw2.process_pending_approvals()
        assert len(approved_plans) == 1
        assert approved_plans[0].tool_name == "terminal"

        # the same action re-run now passes the approval gate via the grant
        result2 = await gw2.execute(approved_plans[0])
        assert result2.status == ExecutionStatus.GRANTED
        assert backend.calls == [("terminal", {"command": "echo hello"})]

    @pytest.mark.asyncio
    async def test_cli_deny_then_rerun_asks_again(self, tmp_path):
        backend = FakeToolBackend()
        gw1 = make_gateway(tmp_path, backend=backend)
        await gw1.execute(terminal_plan())

        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        approval_id = next(iter(queue))
        queue[approval_id]["resolution"] = {
            "approved": False,
            "note": "not now",
            "resolved_at": datetime.now(UTC).isoformat(),
            "resolved_by": "cli",
        }
        queue_path.write_text(json.dumps(queue))

        gw2 = make_gateway(tmp_path, backend=backend)
        approved_plans = gw2.process_pending_approvals()
        assert approved_plans == []

        # denial alone does not quarantine (threshold=3): a re-run asks again
        result2 = await gw2.execute(terminal_plan())
        assert result2.status == ExecutionStatus.PENDING_APPROVAL
        assert backend.calls == []

    @pytest.mark.asyncio
    async def test_fifo_order_preserved(self, tmp_path):
        backend = FakeToolBackend()
        gw = make_gateway(tmp_path, backend=backend)
        await gw.execute(terminal_plan("a-1", command="cmd-1"))
        await gw.execute(terminal_plan("a-2", command="cmd-2"))

        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        assert len(queue) == 2
        for entry in queue.values():
            entry["resolution"] = {
                "approved": True,
                "note": "",
                "resolved_at": datetime.now(UTC).isoformat(),
                "resolved_by": "cli",
            }
        queue_path.write_text(json.dumps(queue))

        gw2 = make_gateway(tmp_path, backend=backend)
        plans = gw2.process_pending_approvals()
        assert len(plans) == 2
        for plan in plans:
            result = await gw2.execute(plan)
            assert result.status == ExecutionStatus.GRANTED
        assert len(backend.calls) == 2


# ======================================================================
# QUARANTINE WIRING (repeated failed approvals -> exponential backoff)
# ======================================================================


class TestQuarantineWiring:
    @pytest.mark.asyncio
    async def test_third_denial_quarantines_fourth(self, tmp_path):
        backend = FakeToolBackend()
        clock = FakeClock()
        cache = ApprovalGateCache(
            quarantine_threshold=3,
            base_backoff_seconds=60.0,
            clock=clock,
        )
        gw = make_gateway(tmp_path, backend=backend, gate_cache=cache)

        queue_path = tmp_path / "approvals.json"
        for round_index in range(3):
            await gw.execute(terminal_plan(f"a-{round_index}"))
            queue = read_queue(queue_path)
            approval_id = next(iter(queue))
            queue[approval_id]["resolution"] = {
                "approved": False,
                "note": f"denial {round_index}",
                "resolved_at": datetime.now(UTC).isoformat(),
                "resolved_by": "cli",
            }
            queue_path.write_text(json.dumps(queue))
            gw.process_pending_approvals()

        assert cache.failures(_approval_fingerprint(terminal_plan())) == 3

        # 4th attempt: quarantined, never queued, never executed
        result = await gw.execute(terminal_plan("a-3"))
        assert result.status == ExecutionStatus.DENIED
        assert result.audit_entry.get("reason") == "approval_quarantined"
        assert backend.calls == []
        assert len(read_queue(queue_path)) == 0

    @pytest.mark.asyncio
    async def test_grant_cache_allows_rerun_without_new_request(
        self, tmp_path
    ):
        """Approved fingerprint => re-run consumes the grant, no new queue entry."""
        backend = FakeToolBackend()
        gw = make_gateway(tmp_path, backend=backend)
        plan = terminal_plan()
        await gw.execute(plan)

        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        approval_id = next(iter(queue))
        gw.resolve_approval(approval_id, True, note="in-process ok")

        result = await gw.execute(plan)
        assert result.status == ExecutionStatus.GRANTED
        assert backend.calls == [("terminal", {"command": "echo hello"})]
        # no second approval request was queued
        assert len(read_queue(queue_path)) == 0


# ======================================================================
# TTL EXPIRY (fail-closed) + failure recording
# ======================================================================


class TestExpiry:
    @pytest.mark.asyncio
    async def test_stale_request_expires_and_records_failure(self, tmp_path):
        backend = FakeToolBackend()
        gw = make_gateway(tmp_path, backend=backend)
        await gw.execute(terminal_plan())

        # age the request beyond the TTL
        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        approval_id = next(iter(queue))
        old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        queue[approval_id]["requested_at"] = old
        queue_path.write_text(json.dumps(queue))

        gw2 = make_gateway(tmp_path, backend=backend)
        gw2.process_pending_approvals()

        assert gw2.approval_queue.get_pending() == []
        fp = _approval_fingerprint(terminal_plan())
        assert gw2.gate_cache.failures(fp) == 1

    @pytest.mark.asyncio
    async def test_fresh_request_not_expired(self, tmp_path):
        backend = FakeToolBackend()
        gw = make_gateway(tmp_path, backend=backend)
        await gw.execute(terminal_plan())
        gw2 = make_gateway(tmp_path, backend=backend)
        gw2.process_pending_approvals()
        assert len(gw2.approval_queue.get_pending()) == 1


# ======================================================================
# IN-PROCESS HERMES HANDLER (blocking mode, no restart)
# ======================================================================


class TestInProcessHandler:
    @pytest.mark.asyncio
    async def test_resolve_approval_continues_execution(self, tmp_path):
        backend = FakeToolBackend()
        gw = make_gateway(tmp_path, backend=backend, approval_blocking=True)

        async def approve_soon():
            await asyncio.sleep(0.05)
            pending = gw.approval_queue.get_pending()
            assert pending, "no approval queued"
            ok = gw.resolve_approval(pending[0]["approval_id"], True, note="yes")
            assert ok is True

        task = asyncio.create_task(approve_soon())
        result = await gw.execute(terminal_plan())
        await task
        assert result.status == ExecutionStatus.GRANTED
        assert backend.calls == [("terminal", {"command": "echo hello"})]

    @pytest.mark.asyncio
    async def test_resolve_unknown_id_returns_false(self, tmp_path):
        gw = make_gateway(tmp_path, backend=FakeToolBackend())
        assert gw.resolve_approval("nope", True) is False

    @pytest.mark.asyncio
    async def test_module_level_handler_delegates_to_global_gateway(
        self, tmp_path, monkeypatch
    ):
        import autonomy_core.effect_gateway as eg

        sentinel = object()

        class FakeGlobal:
            def resolve_approval(self, approval_id, approved, note="", resolved_by=""):
                return sentinel

        monkeypatch.setattr(eg, "get_effect_gateway", lambda config=None: FakeGlobal())
        assert eg.resolve_approval("id-1", True) is sentinel


# ======================================================================
# NOTIFICATIONS (journal + webhook)
# ======================================================================


class TestNotifications:
    @pytest.mark.asyncio
    async def test_webhook_receives_request_and_resolution(self, tmp_path, monkeypatch):
        import autonomy_core.effect_gateway as eg

        captured: list[dict] = []

        class FakeResponse:
            status = 200

            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            captured.append(json.loads(request.data.decode()))
            return FakeResponse()

        monkeypatch.setattr(eg.urllib.request, "urlopen", fake_urlopen)

        backend = FakeToolBackend()
        gw = make_gateway(
            tmp_path,
            backend=backend,
            approval_webhook_url="http://example.invalid/hook",
        )
        await gw.execute(terminal_plan())
        assert any(e["event"] == "approval_requested" for e in captured)

        queue_path = tmp_path / "approvals.json"
        queue = read_queue(queue_path)
        gw.resolve_approval(next(iter(queue)), True, note="ok")
        assert any(e["event"] == "approval_resolved" for e in captured)

    @pytest.mark.asyncio
    async def test_webhook_failure_never_breaks_flow(self, tmp_path, monkeypatch):
        import autonomy_core.effect_gateway as eg

        def boom(request, timeout=None):
            raise OSError("webhook down")

        monkeypatch.setattr(eg.urllib.request, "urlopen", boom)
        gw = make_gateway(
            tmp_path,
            backend=FakeToolBackend(),
            approval_webhook_url="http://example.invalid/hook",
        )
        result = await gw.execute(terminal_plan())
        assert result.status == ExecutionStatus.PENDING_APPROVAL

    @pytest.mark.asyncio
    async def test_journal_log_emitted(self, tmp_path, caplog):
        import logging

        caplog.set_level(logging.INFO, logger="autonomy_core.effect_gateway")
        gw = make_gateway(tmp_path, backend=FakeToolBackend())
        await gw.execute(terminal_plan())
        assert any("approval_requested" in r.message for r in caplog.records)


# ======================================================================
# CLI: scripts/approve_decision.py
# ======================================================================


def _seed_queue(path: Path, count: int = 1) -> list[str]:
    queue = {}
    ids = []
    for i in range(count):
        approval_id = f"id{i:03d}"
        ids.append(approval_id)
        queue[approval_id] = {
            "grant_id": f"grant-{i}",
            "action_plan": {
                "action_id": f"a-{i}",
                "action_type": "tool_call",
                "requires_approval": True,
            },
            "action_plan_full": {
                "action_id": f"a-{i}",
                "action_type": "tool_call",
                "coupling_type": "tactical_A_W",
                "tool_name": "terminal",
                "params": {"command": f"cmd-{i}"},
                "effects": [],
                "reversibility_level": "irreversible",
                "resource_cost": {"cpu_seconds": 1.0, "memory_mb": 10.0},
                "sandbox": {"mode": "restricted", "require_approval": True},
            },
            "fingerprint": f"fp{i:03d}",
            "reason": f"Action a-{i} requires approval",
            "requested_at": datetime.now(UTC).isoformat(),
        }
    path.write_text(json.dumps(queue, indent=2))
    return ids


def run_cli(*args: str, queue_path: Path | None = None):
    cmd = [sys.executable, str(CLI_PATH)]
    if queue_path is not None:
        cmd += ["--queue-path", str(queue_path)]
    cmd += list(args)
    import subprocess

    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


class TestApprovalCLI:
    def test_list_shows_pending(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        ids = _seed_queue(queue_path, 2)
        proc = run_cli("list", queue_path=queue_path)
        assert proc.returncode == 0
        for approval_id in ids:
            assert approval_id in proc.stdout

    def test_list_empty_queue(self, tmp_path):
        proc = run_cli("list", queue_path=tmp_path / "missing.json")
        assert proc.returncode == 0
        assert "no pending" in proc.stdout.lower()

    def test_approve_writes_resolution(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        (approval_id,) = _seed_queue(queue_path, 1)
        proc = run_cli("approve", approval_id, "--note", "ok", queue_path=queue_path)
        assert proc.returncode == 0
        entry = read_queue(queue_path)[approval_id]
        assert entry["resolution"]["approved"] is True
        assert entry["resolution"]["note"] == "ok"
        assert entry["resolution"]["resolved_by"] == "cli"

    def test_deny_writes_resolution(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        (approval_id,) = _seed_queue(queue_path, 1)
        proc = run_cli("deny", approval_id, queue_path=queue_path)
        assert proc.returncode == 0
        entry = read_queue(queue_path)[approval_id]
        assert entry["resolution"]["approved"] is False

    def test_status_shows_entry_and_resolution(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        (approval_id,) = _seed_queue(queue_path, 1)
        run_cli("approve", approval_id, queue_path=queue_path)
        proc = run_cli("status", approval_id, queue_path=queue_path)
        assert proc.returncode == 0
        assert "terminal" in proc.stdout
        assert "approved" in proc.stdout.lower()

    def test_unknown_id_exits_one(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        _seed_queue(queue_path, 1)
        proc = run_cli("approve", "does-not-exist", queue_path=queue_path)
        assert proc.returncode == 1

    def test_corrupt_queue_file_exits_one(self, tmp_path):
        queue_path = tmp_path / "approvals.json"
        queue_path.write_text("{not json")
        proc = run_cli("list", queue_path=queue_path)
        assert proc.returncode == 1