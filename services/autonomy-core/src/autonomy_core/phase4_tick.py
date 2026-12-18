"""Phase 4.15 — Tick Integration: the full autonomy-core loop.

Wires ALL Phase 4 modules into a single tick loop with the canonical step
order (PHASE4_KANBAN.md §15, G1 §8 budgets):

    PERCEIVE (5000ms)  — CouplingStressDetector (3-channel, 4.15.5),
                         apperception vector via RPC (4.15.6 / G1 §4),
                         RealityTestingLayer read (4.2), SocialModel read
                         (4.3), RuminationDetector observe+detect (4.15.9),
                         SelfEfficacyTracker physiological update (4.12)
    PREDICT  (8000ms)  — predict-learn service PredictStep (horizon=5
                         service-side default, 4.8), ForwardModel +
                         PrecisionWeighting live in the service
    MOTIVE   (2000ms)  — CouplingMonitor.get_leading_coupling() (4.15.8,
                         G1 §4) + MotiveHierarchy.select_leading()
    GOAL     (3000ms)  — AutonomousGoalGenerator + GoalPursuitMonitor +
                         AgendaEngine (reprioritize / evaluate_and_decide)
    REALITY_TEST (3000ms) — RealityTest 7-factor A1 gate (4.15.3) BEFORE
                         ACTIVATE; fail = no effect execution (G1 §3)
    ACTIVATE (10000ms) — EffectGateway.execute() as the MANDATORY single
                         execution path (4.15.4); post-execution wiring:
                         RealityTestingLayer.execute_and_measure (4.15.1),
                         SocialModel.observe_outcome (4.15.2),
                         SelfEfficacyTracker.update_mastery (4.12)
    LEARN    (5000ms)  — ContinualLearning via predict-learn continual_step
                         RPC (4.8), MeaningEngine episode processing,
                         TeleologicalPersistence tick-end snapshot (G1 §7)
    DREAM    (async)   — delegated to the identity service (4.15.10);
                         deep dream integration is Phase 4.16 scope

StateVector contract (G1 §4): autonomy-core owns the StateVector. Every tick
starts with a FRESH read (``state_persistence.load()``) and ends with a
write-back (module ``sync_to_state_vector`` calls + atomic persistence save).
Fields written each tick: ``stress_3channel``, ``apperception_vector``,
``reality_testing_state``, ``social_model_state``, ``rumination_status``,
``self_efficacy_scores``, plus coupling/motive/teleological state.

Fail-closed governance (G1 §3): effects execute ONLY through
``EffectGateway.execute()`` (ToolRegistry policy → ThreeFilter → Resource
Budget → approval gate → Hermes bridge). There is no reflexd/direct-exec
path in this loop. RealityTest failure blocks ACTIVATE before the gateway.

Fail-soft periphery: RPC clients (apperception, predict-learn) and the
identity dream handler degrade without breaking the tick — apperception
falls back to the last vector (G1 §4 stale-vector rule), predict/continual
steps record their errors, and a failing dream handler never fails the tick.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from eidos_shared.types import StressSignal, SystemState

from autonomy_core.agenda import AgendaEngine, AgendaGoal
from autonomy_core.config import AutonomyConfig
from autonomy_core.coupling_monitor import CouplingMonitor, CouplingState
from autonomy_core.effect_gateway import EffectGateway, EffectGatewayConfig, ExecutionStatus
from autonomy_core.goal import AutonomousGoalGenerator
from autonomy_core.goal_monitor import GoalPursuitMonitor, system_state_to_coupling_state
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.types import (
    ActionPlan,
    Effect,
    EffectType,
    ResourceCost,
    ReversibilityLevel,
    ReversibilitySpec,
    SandboxMode,
    SandboxSpec,
)
from autonomy_core.idle_tracking import IdleHoursTracker
from autonomy_core.mastery_adapter import MasteryAdapter
from autonomy_core.meaning import (
    MeaningGenerationEngine,
    create_episode,
    integrate_meaning_into_hierarchy,
)
from autonomy_core.motive import Context, MotiveHierarchy
from autonomy_core.prers_activation import PRERS11Tracker
from autonomy_core.reality_test import RealityTest, ViabilityResult
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import CouplingStressDetector
from autonomy_core.system_state_population import (
    apply_idle_hours,
    record_acceptor_actuals,
    refresh_prer11_activation,
)
from autonomy_core.teleological_persistence import (
    TeleologicalPersistence,
    serialize_active_goals,
)

logger = logging.getLogger("autonomy-core.phase4_tick")


# ============================================================================
# BUDGETS (G1 §8 — Tick Latency Budget)
# ============================================================================

#: Canonical step order of the Phase 4 tick. DREAM is async/delegated and
#: carries no wall-clock budget of its own (it must not block the tick).
PHASE4_STEP_ORDER: tuple[str, ...] = (
    "perceive",
    "predict",
    "motive",
    "goal",
    "reality_test",
    "activate",
    "learn",
    "dream",
)

#: G1 §8: full tick completes < 36s (30s working budget + 6s margin).
PHASE4_TOTAL_TICK_BUDGET_MS = 36_000


@dataclass(frozen=True)
class Phase4Budgets:
    """Per-step wall-clock budgets in milliseconds (G1 §8).

    Every step additionally shares the total tick budget: a step's effective
    timeout is ``min(step_budget, total_budget - elapsed)``. When the total
    budget is exhausted, remaining steps are recorded ``aborted`` (the tick
    still performs its SYNC-OUT write-back).
    """

    perceive_ms: int = 5_000
    predict_ms: int = 8_000
    motive_ms: int = 2_000
    goal_ms: int = 3_000
    reality_test_ms: int = 3_000
    activate_ms: int = 10_000
    learn_ms: int = 5_000
    total_ms: int = PHASE4_TOTAL_TICK_BUDGET_MS

    def budget_ms(self, step: str) -> int:
        return int(getattr(self, f"{step}_ms", 5_000))


# ============================================================================
# RESULT TYPES
# ============================================================================


@dataclass
class Phase4StepOutcome:
    """Outcome of one tick step.

    ``status`` is one of:
    - ``completed``        — step ran to completion
    - ``skipped``          — nothing to do this tick (see ``detail``)
    - ``blocked``          — gated by design (e.g. RealityTest fail => ACTIVATE)
    - ``budget_exceeded``  — step exceeded its per-step budget (G1 §8)
    - ``aborted``          — total tick budget exhausted before the step
    - ``failed``           — step raised (fail-soft: tick continues)
    """

    step: str
    status: str
    duration_ms: float
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "status": self.status,
            "duration_ms": round(self.duration_ms, 3),
            "detail": self.detail,
        }


@dataclass
class Phase4TickResult:
    """Result of one full Phase 4 tick.

    Carries the per-step outcomes plus the legacy ``TickResult``-compatible
    fields consumed by ``tick.py::_tick_loop`` metrics/broadcasting.
    """

    tick_count: int
    timestamp: datetime
    steps: list[Phase4StepOutcome] = field(default_factory=list)
    # Legacy TickResult compatibility (consumed by _tick_loop)
    stress_signal: StressSignal | None = None
    apperception_mode: str | None = None
    coherence: float | None = None
    desire_cycle_run: bool = False
    curiosity_cycle_run: bool = False
    goals_generated: int = 0
    goals_evaluated: int = 0
    preventive_plans: int = 0
    top_action: str | None = None
    governance_passed: bool = True
    governance_reason: str | None = None
    action_executed: bool = False
    state_persisted: bool = False
    # Phase 4 specifics
    viability: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    learn: dict[str, Any] | None = None
    dream_triggered: bool = False
    total_duration_ms: float = 0.0
    error: str | None = None

    @property
    def dream_cycle_triggered(self) -> bool:
        """Legacy TickResult field name (consumed by _tick_loop)."""
        return self.dream_triggered

    def step_outcome(self, step: str) -> Phase4StepOutcome | None:
        for outcome in self.steps:
            if outcome.step == step:
                return outcome
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tick_count": self.tick_count,
            "timestamp": self.timestamp.isoformat(),
            "steps": [s.to_dict() for s in self.steps],
            "goals_generated": self.goals_generated,
            "goals_evaluated": self.goals_evaluated,
            "top_action": self.top_action,
            "action_executed": self.action_executed,
            "governance_passed": self.governance_passed,
            "governance_reason": self.governance_reason,
            "dream_triggered": self.dream_triggered,
            "state_persisted": self.state_persisted,
            "viability": self.viability,
            "execution": self.execution,
            "total_duration_ms": round(self.total_duration_ms, 3),
            "error": self.error,
        }


@dataclass
class _TickContext:
    """Mutable per-tick state shared across steps."""

    sv: StateVector
    system_state: SystemState
    external_input: dict[str, Any] | None
    # PERCEIVE
    stress_report: dict[str, Any] | None = None
    stress_signal: StressSignal | None = None
    apperception_vector: dict[str, Any] = field(default_factory=dict)
    apperception_source: str = "none"  # rpc | stale | none
    # PREDICT
    plans: list[dict[str, Any]] = field(default_factory=list)
    # MOTIVE
    leading_coupling: CouplingState | None = None
    motive_result: Any = None
    # GOAL
    new_goal_ids: list[str] = field(default_factory=list)
    goals_evaluated: int = 0
    # REALITY_TEST / ACTIVATE
    intent: Any = None
    action_plan: ActionPlan | None = None
    viability: ViabilityResult | None = None
    execution: Any = None
    executed_success: bool = False
    coupling_snapshots: list[dict[str, Any]] = field(default_factory=list)
    completed_episode: Any = None  # (intent, outcome) pending LEARN processing
    # LEARN
    learn_detail: dict[str, Any] = field(default_factory=dict)
    # DREAM
    dream_triggered: bool = False


# ============================================================================
# HELPERS
# ============================================================================

#: Goal-spec valence strings -> numeric valence for CouplingMonitor ([-1, 1]).
_VALENCE_MAP = {"positive": 0.5, "negative": -0.5, "neutral": 0.0}


def _goal_valence(valence: Any) -> float:
    if isinstance(valence, (int, float)) and not isinstance(valence, bool):
        return max(-1.0, min(1.0, float(valence)))
    return _VALENCE_MAP.get(str(valence).lower(), 0.0)


def _tool_params(tool: str, description: str) -> dict[str, Any]:
    """Build minimal schema-shaped params for a registry tool.

    The goal description carries the payload: file paths for read/write
    tools, the command line for terminal, free text otherwise. Parameter
    *shape* validation stays with the ToolRegistry (fail-closed); this only
    guarantees the plan is structurally well-formed.
    """
    text = description or ""
    if tool in ("file_read", "read_file"):
        return {"path": text or "/dev/null"}
    if tool in ("file_write", "write_file"):
        return {"path": text or "output.txt", "content": text}
    if tool == "terminal":
        return {"command": text}
    return {"text": text}


# ============================================================================
# THE LOOP
# ============================================================================


class Phase4TickLoop:
    """Full Phase 4 tick loop over the autonomy-core modules.

    All collaborator kwargs are optional: missing in-process modules are
    constructed with fail-soft defaults (standalone construction works), and
    missing RPC clients degrade their sub-steps without breaking the tick.
    Inject explicit instances to control wiring (service startup, tests).
    """

    def __init__(
        self,
        config: AutonomyConfig | None = None,
        state_vector: StateVector | None = None,
        state_persistence: StateVectorPersistence | None = None,
        *,
        stress_detector: Any | None = None,
        reality_testing: RealityTestingLayer | None = None,
        social_model: SocialModel | None = None,
        soul_manager: Any | None = None,
        coupling_monitor: CouplingMonitor | None = None,
        rumination_detector: RuminationDetector | None = None,
        self_efficacy_tracker: SelfEfficacyTracker | None = None,
        mastery_adapter: MasteryAdapter | None = None,
        reality_test: RealityTest | None = None,
        effect_gateway: EffectGateway | None = None,
        motive_hierarchy: MotiveHierarchy | None = None,
        goal_generator: AutonomousGoalGenerator | None = None,
        goal_monitor: GoalPursuitMonitor | None = None,
        agenda_engine: AgendaEngine | None = None,
        meaning_engine: MeaningGenerationEngine | None = None,
        teleological_persistence: TeleologicalPersistence | None = None,
        apperception_client: Any | None = None,
        predict_learn_client: Any | None = None,
        curiosity_client: Any | None = None,
        prers_tracker: PRERS11Tracker | None = None,
        dream_handler: Callable[[dict[str, Any]], Any] | None = None,
        budgets: Phase4Budgets | None = None,
        clock: Callable[[], float] | None = None,
        session_context: Any | None = None,
    ) -> None:
        self.config = config or AutonomyConfig()
        self.state = state_vector
        self.state_persistence = state_persistence
        self.clock = clock or time.monotonic
        self.budgets = budgets or Phase4Budgets()
        # Phase 5.8.6.1: session identity context loader (duck-typed; None =
        # disabled). Hydrates StateVector.session_identity at tick start and
        # saves the snapshot at tick end when SOUL.md's mtime changed.
        self.session_context = session_context

        self.soul_manager = soul_manager
        self.apperception_client = apperception_client
        self.predict_learn_client = predict_learn_client
        # GAP1-P1-4: PRER-11 activation tracking (baseline 1.0; EXPLORATION
        # fires above 0.5). The curiosity drive RPC (service 8790) is the
        # in-tick signal source here; the PRER-11 *score* path
        # (prers_scores["PRER-11"] → direct assignment) is owned by
        # system_state_population.refresh_prer11_activation (GAP1-P0-2,
        # MOTIVE step) — see the PERCEIVE sub-step for the composition.
        self.curiosity_client = curiosity_client
        self.prers_tracker = (
            prers_tracker if prers_tracker is not None else PRERS11Tracker()
        )
        self.dream_handler = dream_handler

        # --- Grounding layers (4.2 / 4.3 / 4.12 / 4.13) — fail-soft defaults
        self.reality_testing = self._safe(
            "reality_testing",
            lambda: reality_testing
            if reality_testing is not None
            else RealityTestingLayer(config=self.config),
        )
        self.social_model = self._safe(
            "social_model",
            lambda: social_model if social_model is not None else SocialModel(config=self.config),
        )
        self.rumination_detector = self._safe(
            "rumination_detector",
            lambda: rumination_detector
            if rumination_detector is not None
            else RuminationDetector(config=self.config),
        )
        self.self_efficacy_tracker = self._safe(
            "self_efficacy_tracker",
            lambda: self_efficacy_tracker
            if self_efficacy_tracker is not None
            else SelfEfficacyTracker(config=self.config),
        )
        self.coupling_monitor = self._safe(
            "coupling_monitor",
            lambda: coupling_monitor
            if coupling_monitor is not None
            else CouplingMonitor(config=self.config),
        )

        # --- MasteryAdapter (Epic 7.9): thin bridge from goal evaluations to
        # the EXISTING SelfEfficacyTracker (adapter pattern — no duplicate
        # tracker). Default-on: the GOAL step feeds completed/abandoned goal
        # outcomes into the tracker, applies efficacy decay, and modulates
        # agenda priorities by coupling-specific efficacy. Inject a custom
        # adapter to control the wiring.
        if mastery_adapter is not None:
            self.mastery_adapter: MasteryAdapter | None = mastery_adapter
        else:
            self.mastery_adapter = self._safe(
                "mastery_adapter",
                lambda: MasteryAdapter(self.self_efficacy_tracker),
            )

        # --- 3-channel stress (4.6 / 4.15.5) — wired with all upstreams
        self.stress_detector = self._safe(
            "stress_detector",
            lambda: stress_detector
            if stress_detector is not None
            else CouplingStressDetector(
                self.config,
                reality_testing=self.reality_testing,
                social_model=self.social_model,
                soul_manager=self.soul_manager,
                self_efficacy_tracker=self.self_efficacy_tracker,
                rumination_detector=self.rumination_detector,
            ),
        )

        # --- RealityTest A1 gate (4.5 / 4.15.3)
        self.reality_test = self._safe(
            "reality_test",
            lambda: reality_test
            if reality_test is not None
            else RealityTest(
                config=self.config,
                reality_testing=self.reality_testing,
                social_model=self.social_model,
                soul_manager=self.soul_manager,
                stress_detector=self.stress_detector,
                self_efficacy_tracker=self.self_efficacy_tracker,
            ),
        )

        # --- EffectGateway single execution path (4.9 / 4.10 / 4.15.4)
        self.effect_gateway = self._safe("effect_gateway", lambda: self._default_gateway())
        if effect_gateway is not None:
            self.effect_gateway = effect_gateway

        # --- Teleological layer (Phase 3.8) + motive selection
        self.goal_monitor = goal_monitor or GoalPursuitMonitor()
        self.goal_generator = goal_generator or AutonomousGoalGenerator()
        self.meaning_engine = meaning_engine or MeaningGenerationEngine()
        self.agenda = agenda_engine or AgendaEngine(
            config=self.config, goal_monitor=self.goal_monitor
        )
        self.motive_hierarchy = motive_hierarchy or MotiveHierarchy(
            soul_manager=self.soul_manager, coupling_monitor=self.coupling_monitor
        )
        # GAP1-P0-2: idle-hours tracking for ethical_A_O / strategic_A_W
        # (gap report §8). Seeded from the first loaded StateVector on the
        # first motive step so a process restart does not clobber persisted
        # idle hours (sv is re-loaded from disk every tick).
        self.idle_tracker = IdleHoursTracker()
        self._idle_seeded = False
        self.teleological_persistence = self._safe(
            "teleological_persistence",
            lambda: teleological_persistence
            if teleological_persistence is not None
            else self._default_teleological_persistence(),
        )

        self._tick_count = 0
        self._tick_started = 0.0
        #: Warnings accumulated from fail-soft default construction.
        self.config_warnings: list[str] = []

    # ------------------------------------------------------------ construction

    def _safe(self, name: str, factory: Callable[[], Any]) -> Any:
        """Construct a collaborator fail-soft; log + record on failure."""
        try:
            return factory()
        except Exception as e:  # pragma: no cover — defensive
            message = f"{name} default construction failed: {type(e).__name__}: {e}"
            self.config_warnings.append(message)
            logger.warning(message)
            return None

    def _default_gateway(self) -> EffectGateway | None:
        from autonomy_core.governance import get_tool_registry

        registry = get_tool_registry(self.config.tool_policy_path)
        return EffectGateway(
            EffectGatewayConfig(),
            registry=registry,
            three_filter=ThreeFilter(registry),
        )

    def _default_teleological_persistence(self) -> TeleologicalPersistence | None:
        from autonomy_core.teleological_persistence import create_teleological_persistence

        return create_teleological_persistence(
            motive_hierarchy=self.motive_hierarchy,
            goal_generator=self.goal_generator,
            goal_monitor=self.goal_monitor,
            meaning_engine=self.meaning_engine,
        )

    # ------------------------------------------------------------------- tick

    async def run_tick(
        self, external_input: dict[str, Any] | None = None
    ) -> Phase4TickResult:
        """Execute one full Phase 4 tick (all steps, G1 §8 budgets)."""
        self._tick_count += 1
        self._tick_started = self.clock()
        result = Phase4TickResult(
            tick_count=self._tick_count, timestamp=datetime.now(UTC)
        )

        sv: StateVector | None = None
        ctx: _TickContext | None = None
        try:
            # SYNC-IN (G1 §4): fresh StateVector read every tick.
            if self.state_persistence is None:
                raise RuntimeError("state_persistence not configured")
            sv = self.state_persistence.load()
            self.state = sv
            # Phase 5.8.6.1: hydrate the session identity snapshot from
            # ~/.hermes/session_context/identity.md (tick startup; fail-soft).
            if self.session_context is not None:
                try:
                    self.session_context.hydrate_state_vector(sv)
                except Exception:
                    logger.exception("session_context_hydration_error")
            ctx = _TickContext(
                sv=sv,
                system_state=sv.to_system_state(),
                external_input=external_input,
            )
            ctx.system_state.active_goals = [
                g.to_legacy_goal() for g in self.agenda.get_active_goals()
            ]
            ctx.system_state.meaning_stats = dict(
                self.meaning_engine.get_meaning_stats()
            )
            # GAP1-P1-4: the tracker adopts the persisted activation (G1 §4 —
            # StateVector is the single source of truth; a restart restores
            # the last tracked value instead of jumping to the 1.0 baseline).
            self.prers_tracker.sync_from(ctx.system_state.prer11_activation)

            # Per-tick resource budget reset (4.9 downstream note).
            if self.effect_gateway is not None:
                self.effect_gateway.resource_budget.begin_tick()

            # --- The eight steps, in canonical order -------------------------
            await self._run_step(result, "perceive", lambda: self._step_perceive(ctx))
            await self._run_step(result, "predict", lambda: self._step_predict(ctx))
            await self._run_step(result, "motive", lambda: self._step_motive(ctx))
            await self._run_step(result, "goal", lambda: self._step_goal(ctx))
            await self._run_step(
                result, "reality_test", lambda: self._step_reality_test(ctx)
            )
            await self._run_step(result, "activate", lambda: self._step_activate(ctx))
            await self._run_step(result, "learn", lambda: self._step_learn(ctx))
            await self._run_step(result, "dream", lambda: self._step_dream(ctx))

            self._fill_result(result, ctx)
        except Exception as e:
            result.error = f"{type(e).__name__}: {e}"
            logger.exception("phase4_tick_error")
        finally:
            # SYNC-OUT (G1 §4 / §7): always write back, even after a failure.
            if ctx is not None and sv is not None:
                # Phase 5.8.6.1: tick-end session identity save — regenerate
                # identity.md when SOUL.md's mtime changed since tick start
                # (fail-soft), then refresh sv.session_identity so the fresh
                # snapshot persists with this tick's SYNC-OUT.
                if self.session_context is not None:
                    try:
                        self.session_context.on_tick_end(sv)
                    except Exception:
                        logger.exception("session_context_tick_end_error")
                try:
                    self._sync_out(ctx, result)
                except Exception:
                    logger.exception("phase4_sync_out_error")
            result.total_duration_ms = (self.clock() - self._tick_started) * 1000.0
        return result

    # ------------------------------------------------------------ step runner

    async def _run_step(
        self, result: Phase4TickResult, name: str, step_factory: Callable[[], Any]
    ) -> Phase4StepOutcome | None:
        """Run one step under its G1 §8 budget; never raises.

        ``step_factory`` is a zero-arg callable producing the step coroutine;
        the coroutine is only created when the step actually runs (an aborted
        step must not leave an un-awaited coroutine behind).
        """
        budget_s = self.budgets.budget_ms(name) / 1000.0
        elapsed = self.clock() - self._tick_started
        remaining = self.budgets.total_ms / 1000.0 - elapsed
        if remaining <= 0:
            outcome = Phase4StepOutcome(
                name, "aborted", 0.0, {"reason": "total_budget_exhausted"}
            )
            result.steps.append(outcome)
            return outcome
        timeout = min(budget_s, remaining)
        t0 = self.clock()
        try:
            status, detail = await asyncio.wait_for(step_factory(), timeout=timeout)
        except TimeoutError:
            outcome = Phase4StepOutcome(
                name,
                "budget_exceeded",
                (self.clock() - t0) * 1000.0,
                {"budget_ms": self.budgets.budget_ms(name)},
            )
            result.steps.append(outcome)
            logger.warning("Phase 4 step %s exceeded budget", name)
            return outcome
        except Exception as e:
            outcome = Phase4StepOutcome(
                name,
                "failed",
                (self.clock() - t0) * 1000.0,
                {"error": f"{type(e).__name__}: {e}"},
            )
            result.steps.append(outcome)
            logger.exception("Phase 4 step %s failed", name)
            return outcome
        outcome = Phase4StepOutcome(name, status, (self.clock() - t0) * 1000.0, detail)
        result.steps.append(outcome)
        return outcome

    # -------------------------------------------------------------- PERCEIVE

    async def _step_perceive(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """PERCEIVE (4.15.5/.6/.9): stress 3ch, apperception RPC, grounding reads."""
        detail: dict[str, Any] = {}

        # 1. 3-channel stress (CouplingStressDetector; legacy fallback)
        detector = self.stress_detector
        if detector is None:
            detail["stress"] = "detector unavailable"
        elif hasattr(detector, "evaluate"):
            report = detector.evaluate(ctx.system_state)
            ctx.stress_report = report
            ctx.stress_signal = report.get("signal")
            detail["stress_levels"] = report.get("levels")
            detail["dominant_channel"] = report.get("dominant_channel")
            detail["aggregate_level"] = report.get("aggregate_level")
            detail["stress_events_emitted"] = len(report.get("events", []))
        else:  # legacy StressDetector compatibility
            ctx.stress_signal = detector.detect(ctx.system_state)
            detail["stress"] = {
                "level": ctx.stress_signal.level,
                "source": str(ctx.stress_signal.source),
            }
        if detector is not None and hasattr(detector, "sync_to_state_vector"):
            detector.sync_to_state_vector(ctx.sv)
            detail["stress_statevector_synced"] = True

        # 2. Apperception vector via RPC (G1 §4; stale-vector fallback)
        if self.apperception_client is not None:
            try:
                vector = await self.apperception_client.get_apperception_vector()
                if isinstance(vector, dict) and vector.get("status") == "ok":
                    ctx.sv.apperception_vector = dict(vector)
                    ctx.apperception_source = "rpc"
                else:
                    ctx.apperception_source = "stale"
            except Exception as e:
                ctx.apperception_source = "stale"
                detail["apperception_rpc_error"] = str(e)
        else:
            ctx.apperception_source = "stale"
        ctx.apperception_vector = dict(ctx.sv.apperception_vector)
        detail["apperception_source"] = ctx.apperception_source

        # 3. RealityTestingLayer read (A↔W grounding state)
        if self.reality_testing is not None:
            try:
                ctx.sv.reality_testing_state = (
                    self.reality_testing.get_coupling_quality_report()
                )
                detail["reality_testing_tools_tracked"] = ctx.sv.reality_testing_state.get(
                    "tools_tracked", 0
                )
            except Exception as e:
                detail["reality_testing_error"] = str(e)

        # 4. SocialModel read (A↔O grounding state)
        if self.social_model is not None:
            try:
                ctx.sv.social_model_state = self.social_model.get_social_coupling_report()
                detail["social_model_intents_tracked"] = ctx.sv.social_model_state.get(
                    "intent_types_tracked", 0
                )
            except Exception as e:
                detail["social_model_error"] = str(e)

        # 5. Rumination: observe the latest thought, detect stuck loops
        if self.rumination_detector is not None:
            thought = ctx.apperception_vector.get("thought_vector")
            if thought is not None:
                # The RPC payload may carry a bare direction vector; the
                # detector requires an object/mapping record.
                if isinstance(thought, (list, tuple)):
                    thought = {"direction": list(thought)}
                try:
                    self.rumination_detector.observe(thought, ctx.system_state)
                except (TypeError, ValueError) as e:
                    detail["rumination_observe_error"] = str(e)
            rumination = self.rumination_detector.detect(ctx.system_state)
            self.rumination_detector.sync_to_state_vector(ctx.sv)
            detail["rumination_detected"] = rumination.detected
            detail["rumination_severity"] = rumination.severity

        # 6. Self-efficacy: physiological source from live state (4.12)
        if self.self_efficacy_tracker is not None:
            self.self_efficacy_tracker.update_physiological(
                arousal=ctx.system_state.arousal,
                stress=ctx.stress_signal.level if ctx.stress_signal else 0.0,
            )
            self.self_efficacy_tracker.sync_to_state_vector(ctx.sv)

        # 7. Feed per-channel stress into the coupling monitor (4.13)
        if (
            self.coupling_monitor is not None
            and ctx.stress_report is not None
            and ctx.sv.active_couplings
        ):
            levels = ctx.stress_report.get("levels", {})
            for coupling_id in list(ctx.sv.active_couplings.keys()):
                for channel, level in levels.items():
                    try:
                        self.coupling_monitor.record_stress(coupling_id, channel, level)
                    except (ValueError, TypeError):
                        continue

        # 8. PRER-11 activation tracking (GAP1-P1-4): curiosity drive via the
        #    curiosity service (8790, fail-soft) + EWMA update of the tracker.
        #    Composition with GAP1-P0-2: the PRER-11 *score* path
        #    (prers_scores["PRER-11"] → direct assignment) is owned by
        #    system_state_population.refresh_prer11_activation in the MOTIVE
        #    step, so this sub-step feeds the curiosity signal only — the
        #    same evidence is never applied twice within one tick.
        if self.prers_tracker is not None:
            drive_payload: Any = None
            if self.curiosity_client is not None and hasattr(
                self.curiosity_client, "get_drive"
            ):
                try:
                    drive_payload = await self.curiosity_client.get_drive()
                except Exception as e:
                    detail["curiosity_drive_error"] = str(e)
            activation = self.prers_tracker.observe(curiosity_drive=drive_payload)
            ctx.system_state.prer11_activation = activation
            detail["prer11_activation"] = activation
            detail["prer11_exploration_ready"] = self.prers_tracker.exploration_ready()

        return "completed", detail

    # --------------------------------------------------------------- PREDICT

    async def _step_predict(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """PREDICT (4.15.7): predict-learn service PredictStep (horizon=5)."""
        detail: dict[str, Any] = {}
        candidates = self._build_predict_candidates(ctx)
        detail["candidates"] = len(candidates)
        if self.predict_learn_client is None or not candidates:
            detail["plans"] = 0
            return "completed", detail
        try:
            response = await self.predict_learn_client.predict(
                candidates, self._system_state_dict(ctx)
            )
            ctx.plans = self._extract_plans(response)
            detail["plans"] = len(ctx.plans)
            if ctx.plans:
                detail["top_confidence"] = ctx.plans[0].get("confidence", 0.0)
        except Exception as e:
            detail["predict_error"] = str(e)
        return "completed", detail

    def _build_predict_candidates(self, ctx: _TickContext) -> list[dict[str, Any]]:
        """JSON-safe action candidates from the agenda's pending intents."""
        candidates: list[dict[str, Any]] = []
        for intent in self.agenda.get_pending()[:5]:
            candidates.append(
                {
                    "tool": intent.assigned_t1_tool or "speak",
                    "description": intent.goal_spec.description,
                    "parameters": {"text": intent.goal_spec.description},
                    "intent_id": intent.id,
                }
            )
        return candidates

    @staticmethod
    def _extract_plans(response: Any) -> list[dict[str, Any]]:
        """Normalize predict responses (dict | list of plans | PreventivePlan)."""
        if isinstance(response, dict):
            response = response.get("plans", [])
        plans: list[dict[str, Any]] = []
        for plan in response or []:
            if isinstance(plan, dict):
                plans.append(
                    {
                        "action": plan.get("action", {}),
                        "predicted_state": plan.get("predicted_state", {}),
                        "confidence": plan.get("confidence", 0.0),
                    }
                )
            else:
                plans.append(
                    {
                        "action": getattr(plan, "action", {}),
                        "predicted_state": getattr(plan, "predicted_state", {}),
                        "confidence": getattr(plan, "confidence", 0.0),
                    }
                )
        return plans

    def _system_state_dict(self, ctx: _TickContext) -> dict[str, Any]:
        ss = ctx.system_state
        return {
            "valence": ss.valence,
            "arousal": ss.arousal,
            "clarity": ss.clarity,
            "stress_level": ss.stress_level,
            "stress_source": getattr(ss.stress_source, "value", str(ss.stress_source)),
            "leading_motive": ss.leading_motive,
            "coupling_formation_rate": ss.coupling_formation_rate,
            "prediction_error_rate": ss.prediction_error_rate,
            "active_couplings": {str(k): v for k, v in ss.active_couplings.items()},
        }

    # ---------------------------------------------------------------- MOTIVE

    async def _step_motive(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """MOTIVE (4.15.8): leading coupling + MotiveHierarchy selection."""
        detail: dict[str, Any] = {}
        formation: dict[str, Any] = {}
        if self.coupling_monitor is not None:
            formation = self.coupling_monitor.get_formation_rate()
            ctx.leading_coupling = self.coupling_monitor.get_leading_coupling()
        detail["leading_coupling_id"] = (
            ctx.leading_coupling.coupling_id if ctx.leading_coupling else None
        )
        detail["formation_rate_per_hour"] = formation.get("rate_per_hour", 0.0)

        formation_rate = formation.get("rate_per_hour")
        if not formation_rate:
            formation_rate = ctx.system_state.coupling_formation_rate
        context = Context(
            prediction_error_rate=ctx.system_state.prediction_error_rate,
            coupling_formation_rate=formation_rate,
            requires_immediate_action=(
                ctx.stress_signal.level > 0.7 if ctx.stress_signal else False
            ),
            requires_long_horizon=formation_rate < 0.5,
        )
        motive_result = self.motive_hierarchy.select_leading(context)
        ctx.motive_result = motive_result
        ctx.system_state.leading_motive = motive_result.leading.id
        ctx.system_state.valence = motive_result.leading.valence
        ctx.sv.leading_motive = motive_result.leading.id
        ctx.sv.valence_gradients = {
            sig_id: sig.valence
            for sig_id, sig in self.motive_hierarchy.signatures.items()
        }

        # GAP1-P0-2: Acceptor actuals (measured affect at motive-step time),
        # PRER-11 refresh (fail-soft) and idle-hours tracking (gap report §8).
        record_acceptor_actuals(ctx.system_state)
        prer11 = refresh_prer11_activation(ctx.system_state)
        if prer11 is not None:
            ctx.sv.prer11_activation = prer11
        if not self._idle_seeded:
            self.idle_tracker.seed(
                {
                    "ethical_A_O": ctx.sv.ethical_A_O_idle_hours,
                    "strategic_A_W": ctx.sv.strategic_A_W_idle_hours,
                }
            )
            self._idle_seeded = True
        idle_hours = self.idle_tracker.update(fired={motive_result.leading.id})
        apply_idle_hours(ctx.system_state, idle_hours)
        ctx.sv.ethical_A_O_idle_hours = idle_hours["ethical_A_O"]
        ctx.sv.strategic_A_W_idle_hours = idle_hours["strategic_A_W"]

        detail["leading_motive"] = motive_result.leading.id
        detail["idle_hours"] = dict(idle_hours)
        detail["motive_shift"] = (
            motive_result.shift_event.reason if motive_result.shift_event else None
        )
        return "completed", detail

    # ------------------------------------------------------------------ GOAL

    async def _step_goal(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """GOAL: GoalGenerator + GoalMonitor + AgendaEngine decisions."""
        detail: dict[str, Any] = {}

        # 1. AutonomousGoalGenerator — teleological goal generation
        new_ids: list[str] = []
        if self.goal_generator is not None:
            for goal in self.goal_generator.generate_goals(ctx.system_state):
                if goal.id in self.agenda.goals:
                    continue
                self.agenda.add_goal(AgendaGoal.from_goal(goal))
                new_ids.append(goal.id)
                if self.coupling_monitor is not None:
                    try:
                        self.coupling_monitor.record_formation(
                            goal.id, _goal_valence(goal.valence)
                        )
                    except (ValueError, TypeError):
                        continue
        ctx.new_goal_ids = new_ids
        detail["goals_generated"] = len(new_ids)

        # 2. AgendaEngine.reprioritize — recompute priorities every tick
        self.agenda.reprioritize(ctx.system_state)

        # 3. GoalPursuitMonitor.evaluate_all — progress for every active goal
        coupling_state = system_state_to_coupling_state(ctx.system_state)
        active_legacy_goals = [
            g.to_legacy_goal() for g in self.agenda.get_active_goals()
        ]
        evaluations = self.goal_monitor.evaluate_all(active_legacy_goals, coupling_state)
        ctx.goals_evaluated = len(evaluations)
        detail["goals_evaluated"] = ctx.goals_evaluated

        # 4. AgendaEngine.evaluate_and_decide — continue / modify / abandon
        monitor_result = self.agenda.evaluate_and_decide(coupling_state)
        for item in monitor_result.get("abandon", []):
            goal_id = item["goal_id"]
            self.agenda.update_goal(goal_id, status="abandoned")
            if self.teleological_persistence is not None:
                self.teleological_persistence.active_goals = [
                    g for g in self.teleological_persistence.active_goals if g.id != goal_id
                ]
            logger.info("Goal abandoned: %s", goal_id)
        for item in monitor_result.get("modify", []):
            goal_id = item["goal_id"]
            self.agenda.update_goal(goal_id, status="blocked")
            logger.info("Goal modified: %s", goal_id)
        detail["abandoned"] = len(monitor_result.get("abandon", []))
        detail["modified"] = len(monitor_result.get("modify", []))

        # 5. MasteryAdapter (Epic 7.9): decay stale efficacy beliefs, feed
        #    completed/abandoned goal outcomes into the EXISTING
        #    SelfEfficacyTracker, and modulate agenda priorities by
        #    coupling-specific efficacy (decayed beliefs fade toward the
        #    neutral 1.0 multiplier — Epic 7.9.2/7.9.3).
        if self.mastery_adapter is not None:
            try:
                detail["decay"] = self.mastery_adapter.apply_decay()
                motive_by_goal_id = {g.id: g.motive for g in active_legacy_goals}
                detail["mastery_feedback"] = (
                    self.mastery_adapter.feed_goal_evaluations(
                        evaluations, motive_by_goal_id
                    )
                )
                modulated = 0
                for agenda_goal in self.agenda.get_active_goals():
                    motive = getattr(agenda_goal, "motive", "") or ""
                    if not motive:
                        continue
                    multiplier = self.mastery_adapter.goal_priority_multiplier(motive)
                    agenda_goal.computed_priority = min(
                        1.0, max(0.0, agenda_goal.computed_priority * multiplier)
                    )
                    modulated += 1
                detail["priority_modulated"] = modulated
            except Exception as exc:  # fail-soft: mastery wiring never breaks GOAL
                logger.warning("MasteryAdapter GOAL wiring failed: %s", exc)
                detail["mastery_error"] = f"{type(exc).__name__}: {exc}"
        return "completed", detail

    # ---------------------------------------------------------- REALITY_TEST

    async def _step_reality_test(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """REALITY_TEST (4.15.3): 7-factor A1 gate BEFORE ACTIVATE (G1 §3)."""
        detail: dict[str, Any] = {}
        pending = self.agenda.get_pending()
        if not pending:
            return "skipped", {"reason": "no_pending_action"}

        # Gate the intent the ACTIVATE step will actually pop (highest
        # priority pending; pop_next_action() pops the same one single-
        # threaded within a tick — ACTIVATE re-verifies defensively).
        intent = max(pending, key=lambda i: i.priority)
        ctx.intent = intent
        tool = intent.assigned_t1_tool
        if not tool:
            detail["reason"] = "no_assigned_tool"
            detail["goal_id"] = intent.goal_spec.id
            return "skipped", detail

        ctx.action_plan = self._build_action_plan(intent, ctx)
        viability = self.reality_test.test(ctx.action_plan, ctx.system_state)
        ctx.viability = viability
        detail["tool"] = ctx.action_plan.tool_name
        detail["viable"] = viability.viable
        detail["blocking_factor"] = viability.blocking_factor
        detail["confidence"] = viability.confidence
        if not viability.viable:
            logger.warning(
                "RealityTest blocked action %s: factor=%s confidence=%.2f",
                ctx.action_plan.action_id,
                viability.blocking_factor,
                viability.confidence,
            )
        return "completed", detail

    def _build_action_plan(self, intent: Any, ctx: _TickContext) -> ActionPlan:
        """Build a governance ActionPlan from a pending agenda intent.

        Mirrors ``AgendaEngine.to_action_plan`` semantics (measurable
        success criteria + non-empty effects contract for Carroll), with the
        tool name taken from the intent's assigned T1 tool and effects seeded
        from the ToolRegistry spec when available (single policy source).
        """
        goal_spec = intent.goal_spec
        tool = intent.assigned_t1_tool or "speak"
        coupling_type = (
            goal_spec.motive
            if goal_spec.motive
            in ("tactical_A_W", "strategic_A_W", "ethical_A_O", "pattern_A_W", "exploratory_A_W")
            else "strategic_A_W"
        )
        params = _tool_params(tool, goal_spec.description)

        effects: list[Effect] = []
        registry = self.effect_gateway.registry if self.effect_gateway else None
        tool_spec = registry.get_tool_spec(tool) if registry is not None else None
        if tool_spec is not None and tool_spec.default_effects:
            effects = [replace(eff) for eff in tool_spec.default_effects]
        elif params.get("content"):
            effects.append(
                Effect(
                    type=EffectType.FILE_OP,
                    target=params.get("path", ""),
                    magnitude=0.3,
                    reversible=True,
                    coupling_type=coupling_type,
                )
            )

        is_read = "read" in tool.lower()
        return ActionPlan(
            action_id=f"p4-{intent.id}",
            action_type="tool_call",
            coupling_type=coupling_type,
            tool_name=tool,
            params=params,
            effects=effects,
            reversibility=ReversibilitySpec(
                level=ReversibilityLevel.FULLY_REVERSIBLE,
                rollback_plan="Action can be reverted by undoing file changes",
            ),
            sandbox=SandboxSpec(
                mode=SandboxMode.READ_ONLY if is_read else SandboxMode.RESTRICTED,
                require_approval=coupling_type == "ethical_A_O",
            ),
            resource_cost=ResourceCost(cpu_seconds=0.1, memory_mb=10.0, token_count=100),
            estimated_duration_seconds=goal_spec.estimated_effort,
            description=goal_spec.description,
            metadata={
                "goal_id": goal_spec.id,
                "goal_source": goal_spec.source,
                "success_criteria": goal_spec.success_criteria,
                "tick": self._tick_count,
            },
        )

    # ------------------------------------------------------------- ACTIVATE

    async def _step_activate(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """ACTIVATE (4.15.4): EffectGateway as the MANDATORY execution path."""
        detail: dict[str, Any] = {}
        if ctx.action_plan is None or ctx.viability is None:
            return "skipped", {"reason": "no_gated_action"}

        # G1 §3 / acceptance: RealityTest fail = NO effect execution.
        if not ctx.viability.viable:
            return "blocked", {
                "reason": "reality_test_failed",
                "blocking_factor": ctx.viability.blocking_factor,
                "confidence": ctx.viability.confidence,
            }

        if self.effect_gateway is None:
            # Fail-closed: no gateway, no execution — never fall back to a
            # direct/reflexd path (single execution path, G1 §2).
            return "failed", {"reason": "effect_gateway_unavailable"}

        # Pop the intent; re-gate defensively if it is not the peeked one.
        intent = self.agenda.pop_next_action()
        if intent is None:
            return "skipped", {"reason": "no_pending_intent"}
        if ctx.intent is None or intent.id != ctx.intent.id:
            ctx.intent = intent
            ctx.action_plan = self._build_action_plan(intent, ctx)
            ctx.viability = self.reality_test.test(ctx.action_plan, ctx.system_state)
            detail["regated"] = True
            if not ctx.viability.viable:
                return "blocked", {
                    "reason": "reality_test_failed",
                    "blocking_factor": ctx.viability.blocking_factor,
                    "confidence": ctx.viability.confidence,
                }

        # Pre-execution coupling snapshot (meaning extraction needs a trajectory)
        ctx.coupling_snapshots.append(self._coupling_snapshot(ctx))

        result = await self.effect_gateway.execute(ctx.action_plan, ctx.system_state)
        ctx.execution = result
        # Post-execution snapshot: every episode carries a pre/post trajectory
        # (meaning extraction requires >= 2 coupling snapshots, Phase 7.2).
        ctx.coupling_snapshots.append(self._coupling_snapshot(ctx))
        detail["status"] = (
            result.status.value if hasattr(result.status, "value") else str(result.status)
        )
        detail["correlation_id"] = result.correlation_id
        detail["tool"] = ctx.action_plan.tool_name

        granted = result.status == ExecutionStatus.GRANTED
        ctx.executed_success = granted
        if granted:
            self.agenda.complete_intent(intent)
            ctx.completed_episode = (intent, "completed")
        else:
            self.agenda.fail_intent(intent)
            ctx.completed_episode = (intent, "failed")

        # Post-execution grounding wiring (outcome was measured either way)
        self._record_outcome(ctx, granted)
        return "completed", detail

    def _record_outcome(self, ctx: _TickContext, success: bool) -> None:
        """Feed the measured outcome back into the grounding layers.

        - RealityTestingLayer.execute_and_measure (4.15.1, A↔W)
        - SocialModel.observe_outcome (4.15.2, A↔O)
        - SelfEfficacyTracker.update_mastery (4.12, Bandura source 1)
        - CouplingMonitor formation for the executed tool coupling (4.13)
        - ARC-AGI-3 action accounting (4.6)
        """
        tool = ctx.action_plan.tool_name if ctx.action_plan else "unknown"
        if self.reality_testing is not None:
            try:
                self.reality_testing.execute_and_measure(tool, actual_outcome=success)
            except Exception as e:
                logger.warning("execute_and_measure failed: %s", e)
        if self.social_model is not None:
            try:
                intent_type = self.social_model.classify_intent(ctx.action_plan)
                self.social_model.observe_outcome(
                    intent_type,
                    success,
                    metadata={"tool": tool, "tick": self._tick_count},
                )
            except Exception as e:
                logger.warning("observe_outcome failed: %s", e)
        if self.self_efficacy_tracker is not None:
            try:
                self.self_efficacy_tracker.update_mastery(success, domain=tool)
            except Exception as e:
                logger.warning("update_mastery failed: %s", e)
        if self.coupling_monitor is not None:
            try:
                self.coupling_monitor.record_formation(
                    f"tool:{tool}", 0.5 if success else -0.3
                )
            except (ValueError, TypeError):
                pass
        detector = self.stress_detector
        if detector is not None and hasattr(detector, "record_action"):
            try:
                detector.record_action(1)
                detector.record_valence(ctx.system_state.valence)
            except Exception:
                pass

    def _coupling_snapshot(self, ctx: _TickContext) -> dict[str, Any]:
        """One coupling-state snapshot for meaning-extraction trajectories."""
        snapshot: dict[str, Any] = {
            "formation_rate": ctx.system_state.coupling_formation_rate,
            "A_W_prediction_error": ctx.system_state.prediction_error_rate,
            "A_A_signature_drift": 0.0,
            "leading_motive": ctx.system_state.leading_motive,
        }
        for motive in (
            "strategic_A_W",
            "ethical_A_O",
            "adaptive_A_A",
            "pattern_A_W",
            "exploratory_A_W",
        ):
            snapshot[f"{motive}_valence"] = ctx.system_state.valence_gradients.get(
                motive, 0.0
            )
        return snapshot

    # ---------------------------------------------------------------- LEARN

    async def _step_learn(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """LEARN: ContinualLearning RPC + MeaningEngine + teleological snapshot."""
        detail: dict[str, Any] = dict(ctx.learn_detail)

        # 1. ContinualLearning via the predict-learn service (4.8, fail-soft)
        if self.predict_learn_client is not None:
            stress_level = (
                ctx.stress_signal.level
                if ctx.stress_signal
                else ctx.system_state.stress_level
            )
            try:
                response = await self.predict_learn_client.continual_step(
                    stress_level, self._prediction_errors(ctx)
                )
                detail["continual_step"] = {
                    "new_couplings": len(response.get("new_couplings", []))
                }
            except Exception as e:
                detail["continual_step_error"] = str(e)

        # 2. Predicted-vs-actual learning RPC (fail-soft)
        if (
            self.predict_learn_client is not None
            and ctx.plans
            and ctx.execution is not None
        ):
            predicted = ctx.plans[0].get("predicted_state", {})
            actual = {
                "valence": ctx.system_state.valence,
                "arousal": ctx.system_state.arousal,
                "clarity": ctx.system_state.clarity,
            }
            try:
                await self.predict_learn_client.learn(predicted, actual)
                detail["learn_rpc"] = True
            except Exception as e:
                detail["learn_rpc_error"] = str(e)

        # 3. MeaningEngine — process the episode of the executed intent
        if ctx.completed_episode is not None and self.meaning_engine is not None:
            intent, outcome = ctx.completed_episode
            ctx.completed_episode = None
            goal_id = intent.goal_spec.id
            end_time = datetime.now(UTC)
            episode = create_episode(
                goal_id=goal_id,
                goal_source=intent.goal_spec.source,
                motive=intent.goal_spec.motive,
                start_time=intent.created_at,
                end_time=end_time,
                coupling_states=list(ctx.coupling_snapshots)
                or [self._coupling_snapshot(ctx)],
                outcome=outcome,
                final_progress=1.0 if outcome == "completed" else 0.0,
                success_criteria_met=outcome == "completed",
            )
            meaning = self.meaning_engine.process_episode(episode)
            if meaning is not None:
                integrate_meaning_into_hierarchy(self.motive_hierarchy, meaning)
            detail["meaning_processed"] = meaning is not None

        # 4. TeleologicalPersistence tick-end snapshot (G1 §7)
        if self.teleological_persistence is not None:
            try:
                self.teleological_persistence.active_goals = [
                    g.to_legacy_goal() for g in self.agenda.get_active_goals()
                ]
                self.teleological_persistence.motive_hierarchy = self.motive_hierarchy
                self.teleological_persistence.save_snapshot()
                detail["teleological_snapshot"] = True
            except Exception as e:
                detail["teleological_snapshot_error"] = str(e)

        detail["meaning_stats"] = dict(self.meaning_engine.get_meaning_stats())
        return "completed", detail

    def _prediction_errors(self, ctx: _TickContext) -> dict[str, float]:
        """Per-channel prediction errors for the continual_step RPC."""
        errors: dict[str, float] = {}
        rt = ctx.sv.reality_testing_state or {}
        if isinstance(rt.get("mean_aw_error"), (int, float)):
            errors["A_W"] = float(rt["mean_aw_error"])
        sm = ctx.sv.social_model_state or {}
        if isinstance(sm.get("mean_ao_error"), (int, float)):
            errors["A_O"] = float(sm["mean_ao_error"])
        return errors

    # ---------------------------------------------------------------- DREAM

    async def _step_dream(self, ctx: _TickContext) -> tuple[str, dict[str, Any]]:
        """DREAM (async): trigger when due, delegate to the identity service.

        Deep dream-cycle integration (SOULManager postmortem, MICE phases) is
        Phase 4.16 scope; this step owns the trigger + delegation contract
        (4.15.10) and never blocks the tick on a failing handler.
        """
        detail: dict[str, Any] = {}
        if not ctx.sv.dream_cycle_due(self.config.dream_cycle_interval_hours):
            return "completed", {"triggered": False, "reason": "not_due"}

        ctx.sv.last_dream_cycle = datetime.now(UTC)
        ctx.dream_triggered = True
        detail["triggered"] = True
        payload = {
            "tick": self._tick_count,
            "stress_level": ctx.stress_signal.level if ctx.stress_signal else 0.0,
            "leading_motive": ctx.system_state.leading_motive,
            "timestamp": ctx.sv.last_dream_cycle.isoformat(),
        }
        if self.dream_handler is None:
            detail["identity_delegated"] = False
            detail["note"] = "no identity dream handler; Phase 4.16 wires SOULManager updates"
            return "completed", detail
        try:
            outcome = self.dream_handler(payload)
            if inspect.isawaitable(outcome):
                await outcome
            detail["identity_delegated"] = True
        except Exception as e:
            # Fail-soft: a failing identity service never fails the tick.
            detail["identity_delegated"] = False
            detail["identity_error"] = str(e)
            logger.warning("dream handler failed: %s", e)
        return "completed", detail

    # ------------------------------------------------------------- SYNC-OUT

    def _fill_result(self, result: Phase4TickResult, ctx: _TickContext) -> None:
        result.stress_signal = ctx.stress_signal
        vector = ctx.apperception_vector
        coherence = vector.get("coherence")
        if isinstance(coherence, (int, float)) and not isinstance(coherence, bool):
            result.coherence = float(coherence)
        result.goals_generated = len(ctx.new_goal_ids)
        result.goals_evaluated = ctx.goals_evaluated
        result.preventive_plans = len(ctx.plans)
        result.viability = ctx.viability.to_dict() if ctx.viability else None
        result.execution = ctx.execution.to_dict() if ctx.execution else None
        result.learn = dict(ctx.learn_detail)
        result.dream_triggered = ctx.dream_triggered
        if ctx.execution is not None and ctx.executed_success and ctx.action_plan:
            result.top_action = ctx.action_plan.tool_name
            result.action_executed = True
        if ctx.viability is not None and not ctx.viability.viable:
            result.governance_passed = False
            result.governance_reason = (
                f"reality_test_blocked:{ctx.viability.blocking_factor}"
            )

    def _sync_out(self, ctx: _TickContext, result: Phase4TickResult) -> None:
        """Write the tick's state back (G1 §4) + atomic persistence (G1 §7)."""
        if self.state_persistence is None:  # pragma: no cover — guarded in run_tick
            return
        sv = ctx.sv
        now = datetime.now(UTC)
        sv.timestamp = now
        sv.last_tick = now
        sv.tick_count = self._tick_count
        if ctx.stress_signal is not None:
            sv.stress_level = ctx.stress_signal.level
            sv.stress_source = ctx.stress_signal.source
        if self.stress_detector is not None and hasattr(
            self.stress_detector, "sync_to_state_vector"
        ):
            self.stress_detector.sync_to_state_vector(sv)
        if self.coupling_monitor is not None:
            self.coupling_monitor.sync_to_state_vector(sv)
        if self.rumination_detector is not None and hasattr(
            self.rumination_detector, "sync_to_state_vector"
        ):
            self.rumination_detector.sync_to_state_vector(sv)
        if self.self_efficacy_tracker is not None and hasattr(
            self.self_efficacy_tracker, "sync_to_state_vector"
        ):
            self.self_efficacy_tracker.sync_to_state_vector(sv)
        sv.valence = ctx.system_state.valence
        sv.arousal = ctx.system_state.arousal
        sv.clarity = ctx.system_state.clarity
        # GAP1-P1-4: persist the tracked PRER-11 activation. The MOTIVE-step
        # refresh_prer11_activation (GAP1-P0-2) may have written a fresher
        # value onto ctx.system_state; re-adopting keeps the tracker aligned
        # for the next tick's SYNC-IN (single source of truth: StateVector).
        self.prers_tracker.sync_from(ctx.system_state.prer11_activation)
        sv.prer11_activation = ctx.system_state.prer11_activation
        sv.leading_motive = ctx.system_state.leading_motive
        sv.active_goals = serialize_active_goals(
            [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
        )
        if self.meaning_engine is not None:
            sv.meaning_stats = dict(self.meaning_engine.get_meaning_stats())
        self.state_persistence.save(sv)
        result.state_persisted = True
