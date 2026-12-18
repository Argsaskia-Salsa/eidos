"""Phase 4.15 — End-to-end tick integration (G5 gate).

Exercises the FULL autonomy-core tick loop with every Phase 4 module wired:

    tick -> perceive (stress 3ch, apperception RPC, social)
         -> predict (predict-learn RPC)
         -> motive (CouplingMonitor.get_leading_coupling + MotiveHierarchy)
         -> goal (GoalGenerator + GoalMonitor + AgendaEngine)
         -> reality_test (7-factor A1 gate BEFORE activate)
         -> activate (EffectGateway single execution path)
         -> learn (ContinualLearning RPC + MeaningEngine + teleological snapshot)
         -> dream (async delegation to the identity service)

Acceptance criteria covered (task t_92857870):
- Full tick completes < 36s (G1 §8: 30s + 6s margin)
- All steps execute in correct order with correct data flow
- StateVector sync: fresh reads, writes back each tick (G1 §4)
- RealityTest gates ACTIVATE (fail = no effect execution, G1 §3)
- EffectGateway single execution path enforced (no bypass surface)
- Stress 3-channel feeds PERCEIVE -> REALITY_TEST
- Apperception vector via RPC from the apperception service (G1 §4)
- Integration test passes

Run under plain pytest (no pytest-cov: numpy+coverage are incompatible on
this toolchain; coverage is measured separately with `coverage run`).
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from eidos_shared.types import GoalPriority, GoalSpec

from autonomy_core.agenda import AgendaEngine
from autonomy_core.config import AutonomyConfig
from autonomy_core.coupling_monitor import CouplingMonitor
from autonomy_core.effect_gateway import (
    EffectGateway,
    EffectGatewayConfig,
    ExecutionStatus,
)
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import GoalPursuitMonitor
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.tool_registry import ToolRegistry
from autonomy_core.meaning import MeaningGenerationEngine
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.phase4_tick import (
    PHASE4_STEP_ORDER,
    Phase4Budgets,
    Phase4TickLoop,
    Phase4TickResult,
)
from autonomy_core.reality_test import FactorResult, RealityTest, ViabilityResult
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.core import TickResult
from autonomy_core.stress import CouplingStressDetector
from autonomy_core.teleological_persistence import create_teleological_persistence

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"


# ======================================================================
# TEST DOUBLES
# ======================================================================


class FakeApperceptionClient:
    """Stand-in for the apperception service RPC read (G1 §4 contract)."""

    def __init__(self, vector: dict | None = None, fail: bool = False):
        self.vector = vector if vector is not None else {
            "status": "ok",
            "coherence": 0.8,
            "thought_vector": [0.1, 0.2, 0.3],
        }
        self.fail = fail
        self.calls = 0

    async def get_apperception_vector(self) -> dict:
        self.calls += 1
        if self.fail:
            raise ConnectionError("apperception service unreachable")
        return dict(self.vector)


class FakePredictLearnClient:
    """Stand-in for the predict-learn service (predict / learn / continual)."""

    def __init__(self, plans: list[dict] | None = None, fail: bool = False):
        self.plans = plans if plans is not None else [{
            "action": {"tool": "file_read"},
            "predicted_state": {"valence": 0.3},
            "confidence": 0.7,
        }]
        self.fail = fail
        self.predict_calls = 0
        self.learn_calls = 0
        self.continual_calls = 0
        self.last_continual: dict | None = None
        self.last_predict_state: dict | None = None

    async def predict(self, candidates: list[dict], system_state: dict) -> list[dict]:
        self.predict_calls += 1
        self.last_predict_state = system_state
        if self.fail:
            raise ConnectionError("predict-learn unreachable")
        return [dict(p) for p in self.plans]

    async def learn(self, prediction: dict, actual: dict) -> dict:
        self.learn_calls += 1
        return {"status": "ok"}

    async def continual_step(self, stress_level: float, prediction_errors: dict) -> dict:
        self.continual_calls += 1
        self.last_continual = {
            "stress_level": stress_level,
            "prediction_errors": prediction_errors,
        }
        return {"new_couplings": [], "status": {}}


class FakeToolExecutor:
    """Duck-typed HermesToolExecutor: records calls, configurable outcome."""

    available = True

    def __init__(self, success: bool = True):
        self.success = success
        self.calls: list[tuple[str, dict]] = []

    async def execute_async(self, tool_name: str, params: dict) -> dict:
        self.calls.append((tool_name, dict(params)))
        return {"success": self.success, "output": "ok" if self.success else "boom"}


class RecordingDreamHandler:
    """Identity-service dream delegate (4.15.10); records payloads."""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    async def __call__(self, payload: dict) -> None:
        if self.fail:
            raise RuntimeError("identity service down")
        self.calls.append(payload)


class StubSoulManager:
    """Duck-typed SOULManager (the identity service is a separate deployment;
    no hard cross-service import per ADR 003)."""

    def __init__(self, signature_value: float = 0.8):
        self.signature_value = signature_value

    def get_signature(self) -> list[float]:
        return [self.signature_value] * 11


class JumpingClock:
    """Clock that advances far beyond the total budget per call — drives the
    G1 §8 total-budget abort path deterministically."""

    def __init__(self, step_seconds: float = 100.0):
        self.t = 0.0
        self.step = step_seconds

    def __call__(self) -> float:
        self.t += self.step
        return self.t


# ======================================================================
# FIXTURES / HELPERS
# ======================================================================


def make_goal_spec(
    goal_id: str = "g-e2e",
    motive: str = "tactical_A_W",
    description: str = "status.txt",
) -> GoalSpec:
    # Carroll requires measurable success criteria (>=10 chars + indicator)
    return GoalSpec(
        id=goal_id,
        letter_type="T1",
        description=description,
        motive=motive,
        priority=GoalPriority.HIGH,
        valence="positive",
        prers_dimensions=[],
        estimated_effort=1.0,
        success_criteria="file contents returned with success rate >= 90%",
        source="test",
        trigger_hash=f"h-{goal_id}",
        created_at=datetime.now(UTC),
    )


def enqueue_actionable(
    loop: Phase4TickLoop,
    tool: str = "file_read",
    motive: str = "tactical_A_W",
    description: str = "status.txt",
    goal_id: str = "g-e2e",
):
    """Enqueue a legacy intent with an assigned T1 tool (the ACTIVATE path
    requires an assigned tool — fail-closed without one)."""
    spec = make_goal_spec(goal_id=goal_id, motive=motive, description=description)
    intent = loop.agenda.enqueue(spec)
    intent.assigned_t1_tool = tool
    return intent


@pytest.fixture
def config(tmp_path: Path) -> AutonomyConfig:
    return AutonomyConfig(state_vector_path=tmp_path / "state_vector.json")


@pytest.fixture
def executor() -> FakeToolExecutor:
    return FakeToolExecutor()


@pytest.fixture
def registry() -> ToolRegistry:
    return ToolRegistry(policy_path=TOOL_POLICY_PATH)


@pytest.fixture
def gateway(tmp_path: Path, registry: ToolRegistry, executor: FakeToolExecutor) -> EffectGateway:
    return EffectGateway(
        EffectGatewayConfig(
            audit_log_path=tmp_path / "effect_audit.jsonl",
            approval_queue_path=tmp_path / "approvals.json",
        ),
        registry=registry,
        three_filter=ThreeFilter(registry),
        tool_executor=executor,
    )


@pytest.fixture
def env(config: AutonomyConfig, tmp_path: Path, gateway: EffectGateway):
    """Loop factory: real in-process Phase 4 modules, tmp-isolated FS surfaces,
    injected RPC doubles. Returns SimpleNamespace with every module for
    assertions."""

    def make_loop(
        *,
        soul_manager=None,
        reality_test=None,
        budgets: Phase4Budgets | None = None,
        apperception=None,
        predict_learn=None,
        dream_handler=None,
        clock=None,
    ):
        reality_testing = RealityTestingLayer(config=config)
        social_model = SocialModel(config=config)
        rumination = RuminationDetector(config=config)
        tracker = SelfEfficacyTracker(config=config)
        monitor = CouplingMonitor(config)
        stress = CouplingStressDetector(
            config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=soul_manager,
            self_efficacy_tracker=tracker,
            rumination_detector=rumination,
            events_path=tmp_path / "stress_events.jsonl",
        )
        rt = reality_test if reality_test is not None else RealityTest(
            config=config,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=soul_manager,
            stress_detector=stress,
            self_efficacy_tracker=tracker,
        )
        goal_monitor = GoalPursuitMonitor()
        meaning_engine = MeaningGenerationEngine()
        teleological = create_teleological_persistence(
            motive_hierarchy=MotiveHierarchy(),
            goal_generator=AutonomousGoalGenerator(),
            goal_monitor=goal_monitor,
            meaning_engine=meaning_engine,
            storage_path=tmp_path / "teleological_state.json",
        )
        loop = Phase4TickLoop(
            config=config,
            state_vector=StateVector(),
            state_persistence=StateVectorPersistence(config),
            stress_detector=stress,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=soul_manager,
            coupling_monitor=monitor,
            rumination_detector=rumination,
            self_efficacy_tracker=tracker,
            reality_test=rt,
            effect_gateway=gateway,
            motive_hierarchy=MotiveHierarchy(
                soul_manager=soul_manager, coupling_monitor=monitor
            ),
            goal_generator=AutonomousGoalGenerator(),
            goal_monitor=goal_monitor,
            agenda_engine=AgendaEngine(config=config, goal_monitor=goal_monitor),
            meaning_engine=meaning_engine,
            teleological_persistence=teleological,
            apperception_client=apperception,
            predict_learn_client=predict_learn,
            dream_handler=dream_handler,
            budgets=budgets,
            clock=clock,
        )
        return SimpleNamespace(
            loop=loop,
            reality_testing=reality_testing,
            social_model=social_model,
            rumination=rumination,
            tracker=tracker,
            monitor=monitor,
            stress=stress,
            reality_test=rt,
            teleological=teleological,
        )

    return SimpleNamespace(make_loop=make_loop)


# ======================================================================
# FULL TICK — ORDER, BUDGET, DATA FLOW
# ======================================================================


class TestFullTickE2E:
    @pytest.mark.asyncio
    async def test_full_tick_runs_all_steps_in_order(self, env):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            predict_learn=FakePredictLearnClient(),
            dream_handler=RecordingDreamHandler(),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None, f"tick error: {result.error}"
        assert isinstance(result, Phase4TickResult)
        # Canonical step order (PHASE4_KANBAN.md §15)
        assert [s.step for s in result.steps] == list(PHASE4_STEP_ORDER)
        statuses = {s.step: s.status for s in result.steps}
        for step in PHASE4_STEP_ORDER:
            assert statuses[step] == "completed", f"{step}: {statuses[step]}"
        # G5: full tick < 36s (30s + 6s margin, G1 §8)
        assert result.total_duration_ms < 36_000
        # Data flow: the gated action executed through the gateway
        assert result.viability is not None
        assert result.viability["viable"] is True
        assert result.execution is not None
        assert result.execution["status"] == ExecutionStatus.GRANTED.value
        assert result.action_executed is True
        assert result.top_action == "file_read"
        assert result.state_persisted is True
        assert result.dream_triggered is True  # fresh StateVector => dream due

    @pytest.mark.asyncio
    async def test_tick_without_action_skips_gate_and_activate(self, env):
        mods = env.make_loop(apperception=FakeApperceptionClient())

        result = await mods.loop.run_tick()

        assert result.error is None
        statuses = {s.step: s.status for s in result.steps}
        assert statuses["reality_test"] == "skipped"
        assert statuses["activate"] == "skipped"
        assert result.step_outcome("reality_test").detail["reason"] == "no_pending_action"
        assert result.action_executed is False
        assert result.state_persisted is True

    @pytest.mark.asyncio
    async def test_intent_without_tool_is_fail_closed(self, env):
        # No assigned T1 tool => no executable plan; gateway never invoked.
        mods = env.make_loop(apperception=FakeApperceptionClient())
        spec = make_goal_spec(goal_id="g-no-tool")
        mods.loop.agenda.enqueue(spec)  # assigned_t1_tool stays None

        result = await mods.loop.run_tick()

        statuses = {s.step: s.status for s in result.steps}
        assert statuses["reality_test"] == "skipped"
        assert result.step_outcome("reality_test").detail["reason"] == "no_assigned_tool"
        assert statuses["activate"] == "skipped"
        assert result.action_executed is False


# ======================================================================
# STATEVECTOR SYNC (G1 §4 / §7)
# ======================================================================


class TestStateVectorSync:
    @pytest.mark.asyncio
    async def test_fresh_read_and_writeback_each_tick(self, env, tmp_path: Path):
        mods = env.make_loop(apperception=FakeApperceptionClient())
        enqueue_actionable(mods.loop)

        result1 = await mods.loop.run_tick()
        assert result1.state_persisted is True

        # Write-back landed on disk with all Phase 4 fields (G1 §4)
        data = json.loads((tmp_path / "state_vector.json").read_text())
        for key in (
            "stress_3channel",
            "apperception_vector",
            "reality_testing_state",
            "social_model_state",
            "rumination_status",
            "self_efficacy_scores",
        ):
            assert key in data, f"StateVector missing {key}"
        assert data["apperception_vector"]["status"] == "ok"
        assert data["last_tick"] is not None
        assert data["tick_count"] == 1

        # Fresh read: tick 2 loads a NEW StateVector object from disk
        first_state = mods.loop.state
        result2 = await mods.loop.run_tick()
        assert mods.loop.state is not first_state
        assert result2.state_persisted is True
        data2 = json.loads((tmp_path / "state_vector.json").read_text())
        assert data2["tick_count"] == 2
        # Grounding reads persisted across ticks
        assert data2["reality_testing_state"]
        assert data2["social_model_state"]

    @pytest.mark.asyncio
    async def test_stress_and_motive_state_written_back(self, env, tmp_path: Path):
        mods = env.make_loop()
        mods.monitor.record_formation("tool:file_read", 0.6)

        await mods.loop.run_tick()

        data = json.loads((tmp_path / "state_vector.json").read_text())
        # CouplingMonitor sync (4.13 contract)
        assert data["coupling_formation_rate"] > 0.0
        assert "tool:file_read" in data["active_couplings"]
        # 3-channel stress synced (4.6 contract)
        assert "levels" in data["stress_3channel"] or data["stress_3channel"]

    def test_new_statevector_fields_roundtrip(self):
        sv = StateVector(
            reality_testing_state={"tools_tracked": 2},
            social_model_state={"intent_types_tracked": 1},
            apperception_vector={"status": "ok", "coherence": 0.9},
        )
        restored = StateVector.from_dict(sv.to_dict())
        assert restored.reality_testing_state == {"tools_tracked": 2}
        assert restored.social_model_state == {"intent_types_tracked": 1}
        assert restored.apperception_vector["coherence"] == 0.9

    def test_old_snapshots_load_with_empty_new_fields(self):
        old = {
            "timestamp": datetime.now(UTC).isoformat(),
            "stress_source": "A_W",
        }
        restored = StateVector.from_dict(old)
        assert restored.reality_testing_state == {}
        assert restored.social_model_state == {}
        assert restored.apperception_vector == {}


# ======================================================================
# REALITY TEST GATES ACTIVATE (G1 §3)
# ======================================================================


class TestRealityTestGate:
    @pytest.mark.asyncio
    async def test_nonviable_gate_blocks_activation_no_execution(self, env, gateway, executor):
        class BlockingRealityTest:
            def test(self, action_plan, state, **kwargs):
                return ViabilityResult(
                    viable=False,
                    factors={
                        "stress": FactorResult(
                            passed=False, score=0.2, threshold=0.8, details="critical"
                        )
                    },
                    blocking_factor="stress",
                    confidence=6 / 7,
                    checked_at=time.time(),
                )

        mods = env.make_loop(reality_test=BlockingRealityTest())
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None
        activate = result.step_outcome("activate")
        assert activate.status == "blocked"
        assert activate.detail["blocking_factor"] == "stress"
        # G1 §3: fail = NO effect execution — gateway never invoked at all
        assert executor.calls == []
        assert gateway.get_audit_log() == []
        assert result.governance_passed is False
        assert result.governance_reason == "reality_test_blocked:stress"
        assert result.action_executed is False

    @pytest.mark.asyncio
    async def test_real_factor7_blocks_on_sustained_low_mastery(self, env, executor):
        # Real RealityTest + real tracker: sustained mastery failures drive
        # factor 7 (self_efficacy) below the 0.3 threshold (4.12 semantics).
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        for _ in range(30):
            mods.tracker.update_mastery(False, domain="file_read")
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None
        assert result.viability["viable"] is False
        assert result.viability["blocking_factor"] == "self_efficacy"
        assert result.viability["confidence"] == pytest.approx(6 / 7)
        assert result.step_outcome("activate").status == "blocked"
        assert executor.calls == []

    @pytest.mark.asyncio
    async def test_missing_soul_manager_fails_closed(self, env, executor):
        # G1 §3: prers_coverage factor fails without a SOULManager — actions
        # are non-viable until identity wiring lands (Phase 4.16).
        mods = env.make_loop(soul_manager=None, apperception=FakeApperceptionClient())
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.viability["viable"] is False
        assert result.viability["blocking_factor"] == "prers_coverage"
        assert executor.calls == []

    @pytest.mark.asyncio
    async def test_viable_gate_executes_full_seven_factors(self, env):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.viability["viable"] is True
        assert len(result.viability["factors"]) == 7
        assert all(f["passed"] for f in result.viability["factors"].values())
        assert result.viability["confidence"] == pytest.approx(1.0)
        assert result.execution["status"] == ExecutionStatus.GRANTED.value


# ======================================================================
# EFFECT GATEWAY — SINGLE EXECUTION PATH
# ======================================================================


class TestEffectGatewaySinglePath:
    @pytest.mark.asyncio
    async def test_execution_routes_through_gateway_only(self, env, gateway, executor):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        # The fake executor (the only execution surface) saw exactly one call
        assert executor.calls == [("file_read", {"path": "status.txt"})]
        # Gateway audit recorded the granted execution with correlation id
        audit = gateway.get_audit_log()
        assert len(audit) == 1
        assert audit[0]["status"] == ExecutionStatus.GRANTED.value
        assert audit[0]["tool_name"] == "file_read"
        assert audit[0]["correlation_id"] == result.execution["correlation_id"]
        # No bypass surface exists on the loop (no reflexd/direct executor)
        assert not hasattr(mods.loop, "reflexd_client")
        assert result.action_executed is True

    @pytest.mark.asyncio
    async def test_outcome_feedback_wiring_after_execution(self, env):
        # 4.15.1 execute_and_measure, 4.15.2 observe_outcome, 4.12 mastery
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()
        assert result.execution["status"] == ExecutionStatus.GRANTED.value

        # A↔W: tool success rate tracked
        rate = mods.reality_testing.get_tool_rate("file_read")
        assert rate is not None
        assert rate.total_count == 1
        # A↔O: intent outcome observed
        report = mods.social_model.get_social_coupling_report()
        assert report["total_observations"] >= 1
        # Bandura mastery: positive outcome raised the tool domain above prior
        assert mods.tracker.get_mastery("file_read") > 0.5

    @pytest.mark.asyncio
    async def test_failed_execution_still_records_outcome(self, env, tmp_path: Path):
        failing_executor = FakeToolExecutor(success=False)
        registry = ToolRegistry(policy_path=TOOL_POLICY_PATH)
        gateway = EffectGateway(
            EffectGatewayConfig(
                audit_log_path=tmp_path / "audit2.jsonl",
                approval_queue_path=tmp_path / "approvals2.json",
            ),
            registry=registry,
            three_filter=ThreeFilter(registry),
            tool_executor=failing_executor,
        )
        # Rebuild the loop against the failing gateway by reusing env's
        # modules but swapping the gateway on a fresh loop.
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        mods.loop.effect_gateway = gateway
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.execution["status"] == ExecutionStatus.ERROR.value
        assert len(failing_executor.calls) == 1
        # Outcome measured even on failure (A↔W / A↔O / mastery)
        rate = mods.reality_testing.get_tool_rate("file_read")
        assert rate is not None and rate.total_count == 1
        assert mods.tracker.get_mastery("file_read") < 0.5


# ======================================================================
# PERCEIVE WIRING — STRESS 3CH, APPERCEPTION RPC, GROUNDING READS
# ======================================================================


class TestPerceiveWiring:
    @pytest.mark.asyncio
    async def test_stress_3channel_feeds_perceive_and_reality_test(self, env):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        # Degrade tool reliability -> A_W channel responds (4.6 contract)
        for _ in range(10):
            mods.reality_testing.execute_and_measure("file_read", actual_outcome=False)
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        perceive = result.step_outcome("perceive")
        levels = perceive.detail["stress_levels"]
        assert set(levels) == {"A_W", "A_O", "A_A"}
        assert levels["A_W"] > 0.0  # 3-channel stress fed from RealityTestingLayer
        # The RealityTest stress factor consumed the channel breakdown
        stress_factor = result.viability["factors"]["stress"]
        assert "channels" in stress_factor["details"]

    @pytest.mark.asyncio
    async def test_apperception_vector_via_rpc(self, env):
        client = FakeApperceptionClient()
        mods = env.make_loop(apperception=client)

        result = await mods.loop.run_tick()

        assert client.calls == 1  # exactly one RPC read per tick (G1 §4)
        perceive = result.step_outcome("perceive")
        assert perceive.detail["apperception_source"] == "rpc"
        assert result.coherence == pytest.approx(0.8)
        # Vector payload carried into the state sync
        assert mods.loop.state.apperception_vector["status"] == "ok"

    @pytest.mark.asyncio
    async def test_apperception_stale_vector_fallback(self, env):
        # Tick 1 succeeds via RPC and persists the vector.
        mods1 = env.make_loop(apperception=FakeApperceptionClient())
        await mods1.loop.run_tick()
        vector_after_tick1 = dict(mods1.loop.state.apperception_vector)
        assert vector_after_tick1["status"] == "ok"

        # Tick 2 with a failing RPC keeps the stale vector (G1 §4 fallback).
        mods2 = env.make_loop(apperception=FakeApperceptionClient(fail=True))
        result2 = await mods2.loop.run_tick()
        perceive = result2.step_outcome("perceive")
        assert perceive.detail["apperception_source"] == "stale"
        assert "apperception_rpc_error" in perceive.detail
        # Fresh read picked up tick 1's persisted vector; fallback kept it
        assert mods2.loop.state.apperception_vector == vector_after_tick1

    @pytest.mark.asyncio
    async def test_grounding_reads_and_rumination_sync(self, env):
        mods = env.make_loop(apperception=FakeApperceptionClient())

        result = await mods.loop.run_tick()

        perceive = result.step_outcome("perceive")
        assert perceive.detail["reality_testing_tools_tracked"] == 0  # fresh layer
        assert perceive.detail["social_model_intents_tracked"] == 0
        assert "rumination_detected" in perceive.detail
        # rumination + self-efficacy synced into the state vector
        assert mods.loop.state.rumination_status
        assert mods.loop.state.self_efficacy_scores


# ======================================================================
# MOTIVE / GOAL / PREDICT / LEARN / DREAM DATA FLOW
# ======================================================================


class TestMotiveGoalFlow:
    @pytest.mark.asyncio
    async def test_motive_uses_coupling_monitor_leading_coupling(self, env):
        mods = env.make_loop(apperception=FakeApperceptionClient())
        mods.monitor.record_formation("tool:file_read", 0.6)

        result = await mods.loop.run_tick()

        motive = result.step_outcome("motive")
        assert motive.detail["leading_coupling_id"] == "tool:file_read"
        assert motive.detail["formation_rate_per_hour"] > 0.0
        assert motive.detail["leading_motive"]  # MotiveHierarchy selected one
        # Motive state landed on the StateVector
        assert mods.loop.state.leading_motive == motive.detail["leading_motive"]

    @pytest.mark.asyncio
    async def test_goal_generation_and_monitor_run(self, env):
        mods = env.make_loop(apperception=FakeApperceptionClient())

        result = await mods.loop.run_tick()

        goal = result.step_outcome("goal")
        # Fresh state (formation_rate 0.0) triggers atrophy-rescue generation
        assert goal.detail["goals_generated"] >= 1
        assert goal.detail["goals_evaluated"] >= 1
        assert result.goals_evaluated >= 1
        # Generated goals are tracked by the agenda + teleological persistence
        assert len(mods.loop.agenda.goals) >= 1


class TestPredictLearnFlow:
    @pytest.mark.asyncio
    async def test_predict_rpc_with_json_safe_payload(self, env):
        client = FakePredictLearnClient()
        mods = env.make_loop(predict_learn=client)
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert client.predict_calls == 1
        predict = result.step_outcome("predict")
        assert predict.detail["candidates"] == 1
        assert predict.detail["plans"] == 1
        # JSON-safe system state payload (no dataclasses/enums leaked)
        assert client.last_predict_state is not None
        json.dumps(client.last_predict_state)
        assert "stress_source" in client.last_predict_state

    @pytest.mark.asyncio
    async def test_learn_continual_meaning_and_snapshot(self, env):
        client = FakePredictLearnClient()
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            predict_learn=client,
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        # ContinualLearning RPC (4.8) with stress + prediction errors
        assert client.continual_calls == 1
        assert isinstance(client.last_continual["stress_level"], float)
        assert isinstance(client.last_continual["prediction_errors"], dict)
        # Predicted-vs-actual learn RPC (plans + execution present)
        assert client.learn_calls == 1
        learn = result.step_outcome("learn")
        assert "continual_step" in learn.detail
        assert learn.detail["teleological_snapshot"] is True
        assert "meaning_processed" in learn.detail
        assert "meaning_stats" in learn.detail

    @pytest.mark.asyncio
    async def test_failing_predict_rpc_is_fail_soft(self, env):
        client = FakePredictLearnClient(fail=True)
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            predict_learn=client,
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None
        predict = result.step_outcome("predict")
        assert predict.status == "completed"
        assert "predict_error" in predict.detail
        # The tick still gated and executed
        assert result.execution["status"] == ExecutionStatus.GRANTED.value


class TestDreamDelegation:
    @pytest.mark.asyncio
    async def test_dream_triggered_and_delegated_to_identity(self, env):
        handler = RecordingDreamHandler()
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            dream_handler=handler,
        )

        result = await mods.loop.run_tick()

        assert result.dream_triggered is True
        assert result.dream_cycle_triggered is True  # legacy alias
        dream = result.step_outcome("dream")
        assert dream.detail["triggered"] is True
        assert dream.detail["identity_delegated"] is True
        assert len(handler.calls) == 1
        assert handler.calls[0]["tick"] == 1
        assert "leading_motive" in handler.calls[0]
        assert "stress_level" in handler.calls[0]

        # Second tick: dream no longer due (24h interval)
        result2 = await mods.loop.run_tick()
        assert result2.dream_triggered is False
        assert result2.step_outcome("dream").detail["reason"] == "not_due"

    @pytest.mark.asyncio
    async def test_failing_dream_handler_never_fails_the_tick(self, env):
        handler = RecordingDreamHandler(fail=True)
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            dream_handler=handler,
        )

        result = await mods.loop.run_tick()

        assert result.error is None
        assert result.dream_triggered is True
        dream = result.step_outcome("dream")
        assert dream.status == "completed"
        assert dream.detail["identity_delegated"] is False
        assert "identity_error" in dream.detail

    @pytest.mark.asyncio
    async def test_no_handler_records_delegation_note(self, env):
        mods = env.make_loop(apperception=FakeApperceptionClient())

        result = await mods.loop.run_tick()

        dream = result.step_outcome("dream")
        assert dream.detail["triggered"] is True
        assert dream.detail["identity_delegated"] is False
        assert "note" in dream.detail


# ======================================================================
# G1 §8 BUDGET ENFORCEMENT
# ======================================================================


class TestBudgetEnforcement:
    @pytest.mark.asyncio
    async def test_step_budget_exceeded_is_contained(self, env):
        class SlowPredictClient(FakePredictLearnClient):
            async def predict(self, candidates, system_state):
                await asyncio.sleep(0.3)
                return await super().predict(candidates, system_state)

        mods = env.make_loop(
            predict_learn=SlowPredictClient(),
            budgets=Phase4Budgets(predict_ms=50),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        predict = result.step_outcome("predict")
        assert predict.status == "budget_exceeded"
        # The tick continues after a budget-exceeded step
        assert result.step_outcome("motive").status == "completed"
        assert result.step_outcome("goal").status == "completed"
        assert result.state_persisted is True
        assert result.error is None

    @pytest.mark.asyncio
    async def test_total_budget_abort_still_persists_state(self, env):
        mods = env.make_loop(clock=JumpingClock())

        result = await mods.loop.run_tick()

        # Total budget exhausted before any step could run
        assert all(s.status == "aborted" for s in result.steps)
        assert all(
            s.detail.get("reason") == "total_budget_exhausted" for s in result.steps
        )
        # SYNC-OUT still ran (G1 §4/§7): state persisted despite the abort
        assert result.state_persisted is True
        assert result.error is None


# ======================================================================
# PRODUCTION WIRING (tick.py create_core + run_tick dispatch)
# ======================================================================


class TestProductionWiring:
    @pytest.mark.asyncio
    async def test_create_core_wires_loop_and_run_tick_dispatches(self, tmp_path: Path):
        from autonomy_core.tick import create_core, run_tick

        config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
        core = await create_core(config)

        assert isinstance(core.phase4_loop, Phase4TickLoop)
        # All Phase 4 modules wired on the production loop
        loop = core.phase4_loop
        assert loop.stress_detector is not None
        assert loop.reality_test is not None
        assert loop.effect_gateway is not None
        assert loop.coupling_monitor is not None
        assert loop.reality_testing is not None
        assert loop.social_model is not None

        result = await run_tick(core)
        # Phase 7.11: TickPipeline is the canonical tick entrypoint, returns TickResult
        assert isinstance(result, TickResult)
        assert result.tick_count == 1
        assert result.stress_signal is not None
        assert result.pipeline_outcome is not None
        # GenerativeCore metrics should be present
        assert result.generative_metrics is not None
        # OutcomeLedger processing
        assert result.outcome_ledger_processed >= 0
        # State should be persisted
        assert result.state_persisted is True
        assert result.error is None
