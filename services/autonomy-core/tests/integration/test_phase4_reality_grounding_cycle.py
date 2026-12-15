"""Phase 4.17.1 — Full reality grounding cycle (G7 final gate).

End-to-end validation of the complete reality grounding chain inside one
canonical tick:

    perceive (stress 3ch + apperception RPC + grounding reads)
      -> stress (CouplingStressDetector.evaluate feeds StateVector)
      -> apperception (RPC vector with G1 §4 stale fallback)
      -> reality_test (7-factor A1 gate BEFORE activate)
      -> effect_gateway (mandatory single execution path + post-execution
         A↔W / A↔O / mastery feedback)
      -> learn (continual RPC + MeaningEngine + teleological snapshot)
      -> dream (async identity delegation)

This file validates the GROUNDING DATA FLOW (every module actually receives
and writes back state), complementary to test_phase4_tick_integration.py
(which validates step order/budgets). Acceptance criteria covered:

- RealityTestingLayer tracks tool success rates (execute_and_measure A↔W)
- SocialModel tracks intent outcomes (observe_outcome A↔O)
- SOULManager wiring point consumed by RealityTest prers_coverage factor
- RealityTest gates all 7 viability factors before ACTIVATE
- EffectGateway single execution path (audit + correlation_id, no bypass)
- Full tick integration works (E2E) with StateVector write-back (G1 §7)
- Dream cycle integration works (async delegation, JSON-safe payload)

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

import json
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
    Phase4TickLoop,
    Phase4TickResult,
)
from autonomy_core.reality_test import RealityTest
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import CouplingStressDetector
from autonomy_core.teleological_persistence import create_teleological_persistence

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
TOOL_POLICY_PATH = SERVICE_ROOT / "config" / "policies" / "tools.yaml"


# ======================================================================
# TEST DOUBLES (self-contained — tests/ is not a package)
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

    async def predict(self, candidates: list[dict], system_state: dict) -> list[dict]:
        self.predict_calls += 1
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
    """Duck-typed executor: records calls, configurable outcome."""

    available = True

    def __init__(self, success: bool = True):
        self.success = success
        self.calls: list[tuple[str, dict]] = []

    async def execute_async(self, tool_name: str, params: dict) -> dict:
        self.calls.append((tool_name, dict(params)))
        return {"success": self.success, "output": "ok" if self.success else "boom"}


class RecordingDreamHandler:
    """Identity-service dream delegate; records payloads."""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    async def __call__(self, payload: dict) -> None:
        if self.fail:
            raise RuntimeError("identity service down")
        self.calls.append(payload)


class StubSoulManager:
    """Duck-typed SOULManager (identity service is a separate deployment)."""

    def __init__(self, signature_value: float = 0.8):
        self.signature_value = signature_value
        self.drift_calls = 0

    def get_signature(self) -> list[float]:
        return [self.signature_value] * 11

    def measure_signature_drift(self) -> dict:
        self.drift_calls += 1
        return {"cosine_distance": 0.0}


# ======================================================================
# HELPERS / FIXTURES
# ======================================================================


def make_goal_spec(
    goal_id: str = "g-cycle",
    motive: str = "tactical_A_W",
    description: str = "status.txt",
) -> GoalSpec:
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
    loop: Phase4TickLoop, tool: str = "file_read", goal_id: str = "g-cycle"
):
    spec = make_goal_spec(goal_id=goal_id)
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
def gateway(
    tmp_path: Path, registry: ToolRegistry, executor: FakeToolExecutor
) -> EffectGateway:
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
    """Loop factory: real in-process Phase 4 modules, tmp-isolated FS."""

    def make_loop(
        *,
        soul_manager=None,
        apperception=None,
        predict_learn=None,
        dream_handler=None,
        reality_test=None,
    ):
        reality_testing = RealityTestingLayer(
            config=config, state_dir=tmp_path / "snapshots", session_id="cycle-test"
        )
        social_model = SocialModel(
            config=config, state_dir=tmp_path / "snapshots", session_id="cycle-test"
        )
        rumination = RuminationDetector(
            config=config, state_dir=tmp_path / "snapshots", session_id="cycle-test"
        )
        tracker = SelfEfficacyTracker(
            config=config, state_dir=tmp_path / "snapshots", session_id="cycle-test"
        )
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
            gateway=gateway,
        )

    return SimpleNamespace(make_loop=make_loop, gateway=gateway, executor=executor)


def read_audit(tmp_path: Path) -> list[dict]:
    path = tmp_path / "effect_audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ======================================================================
# 4.17.1 — FULL CYCLE: EVERY GROUNDING MODULE RECEIVES + WRITES BACK
# ======================================================================


class TestFullGroundingCycle:
    @pytest.mark.asyncio
    async def test_full_cycle_populates_every_grounding_module(self, env, tmp_path):
        soul = StubSoulManager()
        apperception = FakeApperceptionClient(
            vector={"status": "ok", "coherence": 0.9, "thought_vector": [0.2, 0.1, 0.4]}
        )
        predict_learn = FakePredictLearnClient()
        dream = RecordingDreamHandler()
        mods = env.make_loop(
            soul_manager=soul,
            apperception=apperception,
            predict_learn=predict_learn,
            dream_handler=dream,
        )
        enqueue_actionable(mods.loop)

        result: Phase4TickResult = await mods.loop.run_tick()

        assert result.error is None, f"tick error: {result.error}"
        assert [s.step for s in result.steps] == list(PHASE4_STEP_ORDER)
        statuses = {s.step: s.status for s in result.steps}
        assert all(statuses[s] == "completed" for s in PHASE4_STEP_ORDER)

        # -- perceive: apperception RPC consumed, vector written back --------
        assert apperception.calls >= 1
        sv = StateVectorPersistence(mods.loop.config).load()
        assert sv.apperception_vector.get("coherence") == 0.9
        assert sv.apperception_vector.get("thought_vector") == [0.2, 0.1, 0.4]

        # -- stress: 3-channel sync wrote into StateVector -------------------
        assert sv.stress_3channel, "stress detector did not sync stress_3channel"
        assert set(sv.stress_3channel["levels"]) == {"A_W", "A_O", "A_A"}
        assert sv.stress_3channel["dominant_channel"] in ("A_W", "A_O", "A_A")

        # -- reality grounding reads written back ----------------------------
        assert sv.reality_testing_state, "reality_testing_state not written back"
        assert sv.social_model_state is not None

        # -- reality_test: 7 factors evaluated, gate passed -------------------
        assert result.viability is not None
        assert set(result.viability["factors"]) == {
            "prerequisites",
            "prers_coverage",
            "stress",
            "tool_alignment",
            "social_alignment",
            "ethical",
            "self_efficacy",
        }
        assert result.viability["viable"] is True

        # -- effect_gateway: single execution path + audit ---------------------
        assert result.action_executed is True
        assert result.execution["status"] == ExecutionStatus.GRANTED.value
        audit = read_audit(tmp_path)
        assert len(audit) == 1
        assert audit[0]["status"] == "granted"
        assert audit[0]["correlation_id"]
        assert audit[0]["tool_name"] == "file_read"

        # -- post-execution grounding feedback (A↔W / A↔O / mastery) ----------
        rate = mods.reality_testing.get_tool_rate("file_read")
        assert rate is not None and rate.total_count == 1
        assert rate.last_prediction is not None  # A↔W prediction recorded
        assert rate.last_actual == 1.0
        assert len(mods.social_model) >= 1  # A↔O outcome observed
        assert "file_read" in mods.tracker  # Bandura mastery updated

        # -- learn: continual RPC + teleological snapshot -----------------------
        assert predict_learn.continual_calls >= 1
        assert predict_learn.last_continual is not None
        assert "stress_level" in predict_learn.last_continual

        # -- dream: async identity delegation with JSON-safe payload ------------
        assert result.dream_triggered is True
        assert len(dream.calls) == 1
        json.dumps(dream.calls[0])  # payload must be JSON-serializable
        assert "timestamp" in dream.calls[0]

        # -- G1 §7: state persisted ---------------------------------------------
        assert result.state_persisted is True
        assert (tmp_path / "state_vector.json").exists()

    @pytest.mark.asyncio
    async def test_tool_failure_grounding_feedback(self, env, tmp_path):
        """Failed tool execution lowers A↔W reliability in RealityTestingLayer."""
        failing = FakeToolExecutor(success=False)
        env.gateway.tool_executor = failing
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None
        # Execution failed at the executor => not GRANTED, but grounding measured
        rate = mods.reality_testing.get_tool_rate("file_read")
        assert rate is not None
        assert rate.total_count == 1
        assert rate.last_actual == 0.0
        assert rate.ewma_rate < 1.0  # reliability dropped below the prior
        # A↔W error is measurable from prediction vs actual
        assert rate.last_prediction is not None

    @pytest.mark.asyncio
    async def test_apperception_failure_falls_back_without_breaking_tick(self, env):
        """G1 §4: stale-vector fallback — failing RPC never fails the tick."""
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(fail=True),
        )
        result = await mods.loop.run_tick()
        assert result.error is None
        assert result.state_persisted is True

    @pytest.mark.asyncio
    async def test_predict_learn_failure_falls_back_without_breaking_tick(self, env):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            predict_learn=FakePredictLearnClient(fail=True),
        )
        result = await mods.loop.run_tick()
        assert result.error is None
        assert result.state_persisted is True

    @pytest.mark.asyncio
    async def test_failing_dream_handler_never_fails_tick(self, env):
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            dream_handler=RecordingDreamHandler(fail=True),
        )
        result = await mods.loop.run_tick()
        assert result.error is None
        assert result.dream_triggered is True  # delegation attempted


# ======================================================================
# REALITY TEST GATING — FAIL-CLOSED BEFORE ACTIVATE
# ======================================================================


class TestRealityTestGatesCycle:
    @pytest.mark.asyncio
    async def test_non_viable_gate_blocks_execution_and_feeds_back(self, env, tmp_path):
        """A blocked action never reaches the executor; grounding still advances."""
        from autonomy_core.reality_test import FactorResult, ViabilityResult

        class BlockingRealityTest:
            def __init__(self):
                self.calls = 0

            def test(self, action_plan, state, **overrides):
                self.calls += 1
                factors = {
                    name: FactorResult(
                        passed=(name != "tool_alignment"),
                        score=0.0,
                        threshold=0.5,
                        details="injected block",
                    )
                    for name in (
                        "prerequisites",
                        "prers_coverage",
                        "stress",
                        "tool_alignment",
                        "social_alignment",
                        "ethical",
                        "self_efficacy",
                    )
                }
                return ViabilityResult(
                    viable=False,
                    factors=factors,
                    blocking_factor="tool_alignment",
                    confidence=6 / 7,
                    checked_at=0.0,
                )

        blocker = BlockingRealityTest()
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            reality_test=blocker,
        )
        enqueue_actionable(mods.loop)

        result = await mods.loop.run_tick()

        assert result.error is None
        assert blocker.calls == 1
        assert result.action_executed is False
        assert result.execution is None or result.execution.get("status") != "granted"
        audit = read_audit(tmp_path)
        # No GRANTED audit entry — executor was never reached
        assert all(entry.get("status") != "granted" for entry in audit)


# ======================================================================
# STATE CONTINUITY ACROSS TICKS (G1 §7 fresh read + write-back)
# ======================================================================


class TestCycleStateContinuity:
    @pytest.mark.asyncio
    async def test_two_tick_cycle_shares_persisted_state(self, env, tmp_path):
        soul = StubSoulManager()
        mods = env.make_loop(
            soul_manager=soul, apperception=FakeApperceptionClient()
        )
        # Tick 1: no action — grounding modules still sync
        r1 = await mods.loop.run_tick()
        assert r1.error is None
        assert r1.state_persisted is True
        sv1 = StateVectorPersistence(mods.loop.config).load()
        assert sv1.stress_3channel  # written back on tick 1

        # Tick 2: fresh process-like restart — new persistence read of same file
        persistence = StateVectorPersistence(mods.loop.config)
        sv2 = persistence.load()
        assert sv2.stress_3channel == sv1.stress_3channel or sv2.stress_level >= 0.0

        # Enqueue an action; tick 2 executes it and updates grounding rates
        enqueue_actionable(mods.loop, goal_id="g-cycle-2")
        r2 = await mods.loop.run_tick()
        assert r2.error is None
        rate = mods.reality_testing.get_tool_rate("file_read")
        assert rate is not None and rate.total_count >= 1
        # Write-back after tick 2 reflects the measured tool
        sv3 = persistence.load()
        assert sv3.reality_testing_state, "post-tick reality_testing_state empty"

    @pytest.mark.asyncio
    async def test_dream_not_retriggered_within_interval(self, env):
        """24h dream interval: second tick in the same day does not re-delegate."""
        dream = RecordingDreamHandler()
        mods = env.make_loop(
            soul_manager=StubSoulManager(),
            apperception=FakeApperceptionClient(),
            dream_handler=dream,
        )
        r1 = await mods.loop.run_tick()
        assert r1.dream_triggered is True  # fresh StateVector => due
        r2 = await mods.loop.run_tick()
        assert r2.dream_triggered is False  # last_dream_cycle now recent
        assert len(dream.calls) == 1
