import asyncio
import random
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.logging import setup_logging
from eidos_shared.types import (
    CouplingType,
    SystemState,
)

from autonomy_core.governance.types import InvariantStatus, SystemSnapshot

logger = setup_logging("autonomy-core", log_level="INFO")

from autonomy_core.affect import (
    AllostasisSystem,
    CareSystem,
    CareTrigger,
    FearSystem,
    FearTrigger,
    HomeostaticVariable,
    InteroceptionSystem,
    LustSystem,
    LustTrigger,
    PanicGriefSystem,
    PlaySystem,
    PlayType,
    RageSystem,
    RageTrigger,
    SeekingMode,
    SeekingSystem,
)
from autonomy_core.agenda import AgendaEngine, AgendaGoal
from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.goal import AutonomousGoalGenerator, Goal
from autonomy_core.goal_monitor import GoalPursuitMonitor, system_state_to_coupling_state
from autonomy_core.governance import GovernanceEngine
from autonomy_core.idle_tracking import IdleHoursTracker
from autonomy_core.mcp_client import (
    ApperceptionClient,
    CuriosityClient,
    IdentityClient,
    PredictLearnClient,
    ReflexdClient,
    TemporalStoreClient,
)
from autonomy_core.metrics import (
    CONFIG_VALIDATION_FAILURES,
    CONFIG_VALIDATION_CHECKS,
)
from autonomy_core.meaning import (
    MeaningGenerationEngine,
    check_meaning_extraction_invariant,
    create_episode,
    integrate_meaning_into_hierarchy,
)
from autonomy_core.meta import (
    AgencyModule,
    ErrorMonitor,
    ErrorSeverity,
    ErrorType,
    FeelingOfKnowing,
    MetacognitiveMonitor,
    MonitoringTarget,
)
from autonomy_core.motive import Context, LeadingMotiveResult, MotiveHierarchy
from autonomy_core.social import (
    AttentionTarget,
    AttentionTargetType,
    CulturalEvolution,
    EmpathyEngine,
    EmpathyTrigger,
    GazeDirection,
    JointAttention,
    MirrorNeuronSystem,
    TheoryOfMind,
)
from autonomy_core.state import StateVector, StateVectorPersistence
from autonomy_core.stress import StressDetector, StressSignal
from autonomy_core.system_state_population import (
    apply_idle_hours,
    record_acceptor_actuals,
    refresh_prer11_activation,
)
from autonomy_core.teleological_persistence import (
    TeleologicalPersistence,
    create_teleological_persistence,
    serialize_active_goals,
)
from autonomy_core.tick_pipeline import TickPipeline, TickOutcome, build_default_registry
from autonomy_core.generative_core import GenerativeCore, attach_generative_core
from autonomy_core.outcome_ledger import OutcomeLedger, get_outcome_ledger


@dataclass
class TickResult:
    """Result of a single autonomy tick cycle."""

    tick_count: int
    timestamp: datetime
    stress_signal: StressSignal
    apperception_mode: str | None = None
    coherence: float | None = None
    desire_cycle_run: bool = False
    curiosity_cycle_run: bool = False
    goals_generated: int = 0
    preventive_plans: int = 0
    top_action: str | None = None
    governance_passed: bool = True
    governance_reason: str | None = None
    action_executed: bool = False
    learn_signal: dict[str, Any] | None = None
    state_persisted: bool = False
    dream_cycle_triggered: bool = False
    error: str | None = None
    social_cognition: dict[str, Any] | None = None
    metacognition: dict[str, Any] | None = None
    affect: dict[str, Any] | None = None
    leading_motive: str | None = None
    motive_shift: str | None = None
    motive_rationale: str | None = None
    motive_scores: dict[str, float] | None = None
    # Teleological Layer (Phase 3.8)
    autonomous_goals_generated: int = 0  # goals from AutonomousGoalGenerator (DESIRE SYNC)
    goals_evaluated: int = 0             # goals evaluated by GoalPursuitMonitor (MONITOR step)
    teleological_snapshot_saved: bool = False
    # Phase 7.11: pipeline/outcome ledger/generative metrics
    pipeline_outcome: TickOutcome | None = None
    generative_metrics: dict | None = None
    outcome_ledger_processed: int = 0


class AutonomousCore:
    """Main autonomous agent core with dependency injection."""

    def __init__(
        self,
        config: AutonomyConfig,
        agenda_engine: AgendaEngine,
        desire_engine: IntrinsicDesireEngine,
        motive_hierarchy: MotiveHierarchy,
        governance_engine: GovernanceEngine,
        stress_detector: StressDetector,
        state_vector: StateVector,
        state_persistence: StateVectorPersistence,
        apperception_client: ApperceptionClient,
        predict_learn_client: PredictLearnClient,
        reflexd_client: ReflexdClient,
        temporal_store_client: TemporalStoreClient,
        curiosity_client: CuriosityClient | None = None,
        identity_client: IdentityClient | None = None,
        goal_monitor: GoalPursuitMonitor | None = None,
        teleological_persistence: TeleologicalPersistence | None = None,
        goal_generator: AutonomousGoalGenerator | None = None,
        meaning_engine: MeaningGenerationEngine | None = None,
        phase4_loop: Any = None,
    ):
        self.config = config
        self.agenda = agenda_engine
        self.desire_engine = desire_engine
        self.motive_hierarchy = motive_hierarchy
        self.governance = governance_engine
        self.stress_detector = stress_detector
        self.state = state_vector
        self.state_persistence = state_persistence
        # GAP1-P0-2: idle-hours tracking for ethical_A_O / strategic_A_W
        # (gap report §8). Seeded from the persisted StateVector so a process
        # restart does not clobber accumulated idle hours.
        self.idle_tracker = IdleHoursTracker()
        self.idle_tracker.seed(
            {
                "ethical_A_O": getattr(state_vector, "ethical_A_O_idle_hours", 0.0),
                "strategic_A_W": getattr(state_vector, "strategic_A_W_idle_hours", 0.0),
            }
        )
        self.apperception_client = apperception_client
        self.predict_learn_client = predict_learn_client
        self.reflexd_client = reflexd_client
        self.temporal_store_client = temporal_store_client
        self.curiosity_client = curiosity_client
        self.identity_client = identity_client

        # Apperception PRERS metrics cache (OP-05): background fetch with 60s TTL
        self._apperception_metrics_cache: dict[str, Any] | None = None
        self._apperception_metrics_cache_ts: float = 0.0
        self._apperception_cache_ttl_s: float = 60.0

        # Teleological Layer P3 (Phase 3.8 wiring): single shared instances so
        # the tick loop, the agenda engine, and persistence all operate on the
        # same goal generator / monitor / meaning engine / motive hierarchy.
        self.goal_monitor = goal_monitor or GoalPursuitMonitor()
        self.goal_generator = goal_generator or AutonomousGoalGenerator()
        self.meaning_engine = meaning_engine or MeaningGenerationEngine()
        # Phase 4.15: the full Phase 4 tick loop (all Phase 4 modules wired).
        # Instance attribute only (deliberately NOT a class attribute) so
        # spec'd test doubles keep exercising the legacy autonomous_tick path;
        # tick.run_tick() dispatches to it when a real Phase4TickLoop is set.
        self.phase4_loop = phase4_loop
        self.teleological_persistence = teleological_persistence or create_teleological_persistence(
            motive_hierarchy=motive_hierarchy,
            goal_generator=self.goal_generator,
            goal_monitor=self.goal_monitor,
            meaning_engine=self.meaning_engine,
        )
        # Track coupling state snapshots for active intents (goal_id -> list of snapshots)
        self._intent_coupling_history: dict[str, list[dict]] = {}
        # Track intent start times (goal_id -> start_time)
        self._intent_start_times: dict[str, datetime] = {}

        # Load teleological state from persistence (Phase 3.8.4 — startup load;
        # TeleologicalPersistence also loads in its constructor, this refreshes
        # after any DI-provided instance was built)
        self.teleological_persistence.start_of_session_load()
        # Meaning-store continuity (Phase 3.8): adopt the deserialized meaning
        # engine so extraction this session appends to the loaded store and
        # tick-end snapshots carry meanings across restarts.
        self.meaning_engine = self.teleological_persistence.meaning_engine
        # Sync loaded goals to agenda
        for goal in self.teleological_persistence.active_goals:
            if goal.id in self.agenda.goals:
                continue
            agenda_goal = AgendaGoal.from_goal(goal)
            self.agenda.add_goal(agenda_goal)

        # Phase 2A: Social Cognition modules
        self.theory_of_mind = TheoryOfMind(self_agent_id="autonomy_core")
        self.mirror_neurons = MirrorNeuronSystem(self_agent_id="autonomy_core")
        self.empathy_engine = EmpathyEngine(self_agent_id="autonomy_core")
        self.joint_attention = JointAttention(self_agent_id="autonomy_core")
        self.cultural_evolution = CulturalEvolution(self_agent_id="autonomy_core")

        # Register self in cultural evolution
        self.cultural_evolution.register_agent("autonomy_core", innovation_tendency=0.4, conformity_tendency=0.6)

        # Initialize social bonds from config
        for agent_id, bond_strength in config.social_bonds.items():
            self.empathy_engine.set_social_bond(agent_id, bond_strength)

        # Phase 2B: Metacognition modules
        self.metacognitive_monitor = MetacognitiveMonitor(self_agent_id="autonomy_core")
        self.feeling_of_knowing = FeelingOfKnowing(self_agent_id="autonomy_core")
        self.agency_module = AgencyModule(self_agent_id="autonomy_core")
        self.error_monitor = ErrorMonitor(self_agent_id="autonomy_core")

        # Phase 2C: Affective Neuroscience modules (Panksepp's 7 + Interoception + Allostasis)
        self.seeking_system = SeekingSystem(self_agent_id="autonomy_core")
        self.rage_system = RageSystem(self_agent_id="autonomy_core")
        self.fear_system = FearSystem(self_agent_id="autonomy_core")
        self.lust_system = LustSystem(self_agent_id="autonomy_core")
        self.care_system = CareSystem(self_agent_id="autonomy_core")
        self.panic_grief_system = PanicGriefSystem(self_agent_id="autonomy_core")
        self.play_system = PlaySystem(self_agent_id="autonomy_core")
        self.interoception_system = InteroceptionSystem(self_agent_id="autonomy_core")
        self.allostasis_system = AllostasisSystem(self_agent_id="autonomy_core")

        self._tick_count = 0
        self._running = False
        self._curiosity_tick_counter = 0
        self._cultural_evolution_counter = 0
        # Phase 8D-4: backup rate-limiter (was never initialized — latent
        # AttributeError, masked while every tick skipped at config validation;
        # t_metrics_dashboard follow-up)
        self._last_backup_time: float | None = None

        # Phase 7.11: TickPipeline + GenerativeCore + OutcomeLedger integration
        self.tick_pipeline: TickPipeline | None = None
        self.generative_core: GenerativeCore | None = None
        self.outcome_ledger: OutcomeLedger | None = None
        self._use_tick_pipeline = True  # Feature flag for migration
        # Phase 8D-2: approval-flow target. Wired by
        # setup_pipeline_integration()/create_core; cores built directly
        # (legacy mode, test fixtures) have no approval queue — the tick
        # guards on None (was AttributeError once config validation started
        # passing; t_metrics_dashboard follow-up).
        self.effect_gateway: Any | None = None

    def setup_pipeline_integration(
        self,
        coupling_monitor,
        reality_test,
        effect_gateway,
        forward_model,
        soul_manager=None,
        contract_validator=None,
        hindsight_recall_fn=None,
        hindsight_retain_fn=None,
        coupling_factory=None,
    ) -> None:
        """Set up TickPipeline, GenerativeCore, and OutcomeLedger for Epic 7.11.

        This constructs the TickPipeline via the canonical build_default_registry,
        attaches GenerativeCore in sequential mode, and initializes OutcomeLedger.
        """
        if self.tick_pipeline is not None:
            return  # Already set up

        # Store coupling_monitor on self for attach_generative_core
        self.coupling_monitor = coupling_monitor
        # Store coupling_factory on self for PRERS producer access
        self.coupling_factory = coupling_factory

        # Build the component registry with all dependencies
        registry = build_default_registry(
            stress_detector=self.stress_detector,
            coupling_monitor=coupling_monitor,
            apperception=self.apperception_client,
            forward_model=forward_model,
            motive_hierarchy=self.motive_hierarchy,
            goal_generator=self.goal_generator,
            goal_monitor=self.goal_monitor,
            reality_test=reality_test,
            effect_gateway=effect_gateway,
            efe=None,  # Will use default ExpectedFreeEnergy
            coupling_factory=coupling_factory,
            dream_handler=None,
            voice_spawn_fn=None,
            contract_validator=contract_validator,
            maybe_spawn_voices_fn=None,
            mayumi_meta_review_fn=None,
            enable_action=False,
            config=self.config,
            outcome_ledger=None,  # Will create below
            mastery_detector=None,
            soul_manager=soul_manager,
            temporal_store_client=self.temporal_store_client,
        )

        # Create OutcomeLedger (singleton pattern via get_outcome_ledger)
        self.outcome_ledger = get_outcome_ledger()
        registry.register_instance("outcome_ledger", self.outcome_ledger)
        self.effect_gateway = effect_gateway

        # Create TickPipeline with the registry
        bankruptcy_gate = registry.get("bankruptcy_gate")
        self.tick_pipeline = TickPipeline(
            registry=registry,
            bankruptcy_gate=bankruptcy_gate,
        )

        # Attach GenerativeCore in sequential mode (parallel = follow-up phase)
        self.generative_core = attach_generative_core(
            self,
            hindsight_recall_fn=hindsight_recall_fn,
            hindsight_retain_fn=hindsight_retain_fn,
            outcome_ledger=self.outcome_ledger,
            store_stress_fn=lambda tick_id, timestamp, A_W, A_O, A_A, voice_attribution_json: (
                asyncio.get_event_loop().create_task(
                    self.temporal_store_client.store_stress_row(
                        tick_id=int(tick_id),
                        timestamp=float(timestamp),
                        A_W=float(A_W),
                        A_O=float(A_O),
                        A_A=float(A_A),
                        voice_attribution_json=str(voice_attribution_json),
                    )
                )
                or True
            ),
        )

        logger.info("TickPipeline, GenerativeCore, and OutcomeLedger initialized")

    async def autonomous_tick(self, external_input: dict[str, Any] | None = None) -> TickResult:
        """Execute one autonomous tick cycle.

        Phase 7.11: delegates to TickPipeline when available, with
        GenerativeCore and OutcomeLedger integration. Falls back to
        legacy monolithic implementation for backward compatibility.
        """
        # Phase 8D-1: Config Validation as Primitive - validate config on every tick
        # (fail-closed: invalid config blocks startup AND every subsequent tick)
        config_ok = self._validate_config_in_tick()
        if not config_ok:
            self._tick_count += 1
            return TickResult(
                tick_count=self._tick_count,
                timestamp=datetime.now(UTC),
                stress_signal=StressSignal(
                    level=0.0,
                    source="A_W",
                    coupling_type=CouplingType.TACTICAL_A_W,
                    timestamp=datetime.now(UTC),
                ),
                error="config validation failed - tick skipped",
            )

        # Phase 8D-2: Approval Flow as Primitive - reconcile human approvals
        # (LB-02) on every tick. Human decisions made through CLI are picked up
        # without restart; approved actions become single-use gate-cache grants.
        # Cores without a wired gateway (legacy/direct construction) have no
        # approval queue — skip reconciliation instead of crashing.
        approved_plans = (
            self.effect_gateway.process_pending_approvals()
            if self.effect_gateway is not None
            else []
        )
        if approved_plans:
            logger.info(
                "Phase 8D-2: %d approval(s) reconciled at tick %d",
                len(approved_plans),
                self._tick_count,
            )

        # Phase 8D-4: Backup/Restore as Memory Consolidation - persist state
        # snapshot on every tick (fail-soft: never blocks the tick)
        self._backup_state_in_tick()

        # OP-05: Refresh Apperception PRERS metrics cache (60s TTL)
        # Fail-soft: errors logged, stale cache returned if within TTL
        if self.apperception_client is not None:
            await self.fetch_apparition_metrics()

        if self._use_tick_pipeline and self.tick_pipeline is not None:
            return await self._run_pipeline_tick(external_input)

        # Legacy monolithic implementation (for backward compatibility with tests)
        return await self._legacy_autonomous_tick(external_input)

    async def fetch_apparition_metrics(self) -> dict[str, Any] | None:
        """Fetch PRERS metrics from apperception service and update cache.

        OP-05: Background fetch with 60s TTL. Fail-soft: returns cached value
        on failure, or None if no cache exists.
        """
        import time
        try:
            metrics = await self.apperception_client.prers_metrics()
            # The MCP tool returns the metrics dict directly
            self._apperception_metrics_cache = metrics
            self._apperception_metrics_cache_ts = time.monotonic()
            return metrics
        except Exception as exc:
            logger.debug("apperception prers_metrics fetch failed (fail-soft): %s", exc)
            # Return stale cache if within TTL
            if self._apperception_metrics_cache is not None:
                age = time.monotonic() - self._apperception_metrics_cache_ts
                if age <= self._apperception_cache_ttl_s:
                    return self._apperception_metrics_cache
            return None

    def get_cached_apparition_metrics(self) -> dict[str, Any] | None:
        """Get cached apperception metrics if fresh (within 60s TTL).

        Returns None if cache is stale or empty — caller must handle
        absent measurement (fail-soft, never fabricate 0.0).
        """
        import time
        if self._apperception_metrics_cache is None:
            return None
        age = time.monotonic() - self._apperception_metrics_cache_ts
        if age > self._apperception_cache_ttl_s:
            return None
        return self._apperception_metrics_cache

    def _service_sibling(self, rel: str) -> Path | None:
        """Resolve a service-tree sibling (``scripts/…``, ``config/…``).

        Phase 8D-1 wired ``Path(__file__).parents[1]``, which is the package
        ``src/`` dir in the repo layout — the sibling scripts/config live one
        level up (``services/autonomy-core/``). Every tick then hit
        ``OSError: src/scripts/config_validate.py`` and skipped (fail-closed),
        so the cognitive pipeline never ran and all state gauges stayed 0.0
        (t_metrics_dashboard finding). Candidate order: repo src layout
        (parents[2]), flat/installed layout (parents[1]), process CWD (the
        systemd unit sets WorkingDirectory to the service root).
        """
        here = Path(__file__).resolve()
        seen: set[Path] = set()
        for root in (here.parents[2], here.parents[1], Path.cwd()):
            if root in seen:
                continue
            seen.add(root)
            candidate = root / rel
            if candidate.exists():
                return candidate
        return None

    def _validate_config_in_tick(self) -> bool:
        """Validate all eidos config files on every tick (Phase 8D-1).

        Runs config_validate.py as subprocess (same as systemd ExecStartPre)
        on every tick. If config is invalid, tick is skipped (fail-closed)
        to prevent acting on undefined behavior.

        Returns True if config is valid, False otherwise.
        """
        script = self._service_sibling("scripts/config_validate.py")
        config_dir = self._service_sibling("config")
        if script is None or config_dir is None:
            CONFIG_VALIDATION_FAILURES.labels(service="autonomy-core").inc()
            CONFIG_VALIDATION_CHECKS.labels(service="autonomy-core").inc()
            logger.error(
                "Config validation assets not found on tick %d - tick skipped "
                "(scripts/config_validate.py: %s, config/: %s)",
                self._tick_count,
                script,
                config_dir,
            )
            return False
        try:
            result = subprocess.run(
                [
                    # Via the interpreter: the script is mode 644 in the repo
                    # (systemd ExecStartPre invokes it the same way), so a
                    # direct exec hits Permission denied (t_metrics_dashboard).
                    sys.executable,
                    str(script),
                    "--config-dir",
                    str(config_dir),
                    "--gate",
                ],
                capture_output=True,
                text=True,
                timeout=10.0,
            )
            CONFIG_VALIDATION_CHECKS.labels(service="autonomy-core").inc()
            if result.returncode != 0:
                CONFIG_VALIDATION_FAILURES.labels(service="autonomy-core").inc()
                logger.warning(
                    "Config validation failed on tick %d - tick skipped: %s",
                    self._tick_count,
                    result.stderr.strip()[:200] if result.stderr else result.stdout.strip()[:200],
                )
                return False
            return True
        except (subprocess.TimeoutExpired, OSError) as exc:
            CONFIG_VALIDATION_FAILURES.labels(service="autonomy-core").inc()
            CONFIG_VALIDATION_CHECKS.labels(service="autonomy-core").inc()
            logger.error(
                "Config validation script error on tick %d - tick skipped: %s",
                self._tick_count,
                exc,
            )
            return False

    def _backup_state_in_tick(self) -> None:
        """Persist state snapshot as memory consolidation primitive (Phase 8D-4).

        Calls eidos_backup.py via subprocess (fail-soft: never blocks the tick).
        Rate-limited: backs up at most once per 60 seconds to avoid I/O thrashing.
        """
        now = time.time()
        if self._last_backup_time is not None and (now - self._last_backup_time) < 60.0:
            return  # Rate-limited: backup already done recently

        backup_script = self._service_sibling("scripts/eidos_backup.py")
        if backup_script is None:
            logger.debug(
                "Phase 8D-4: backup script not found - backup skipped on tick %d",
                self._tick_count,
            )
            return
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(backup_script),
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=30.0,
            )
            if result.returncode == 0:
                self._last_backup_time = now
                logger.debug(
                    "Phase 8D-4: Memory consolidation backup completed at tick %d",
                    self._tick_count,
                )
            else:
                logger.warning(
                    "Backup script returned non-zero exit code %d on tick %d",
                    result.returncode,
                    self._tick_count,
                )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning(
                "Backup script error on tick %d - backup skipped: %s",
                self._tick_count,
                exc,
            )

    async def _run_pipeline_tick(self, external_input: dict[str, Any] | None = None) -> TickResult:
        """Execute tick via TickPipeline with GenerativeCore and OutcomeLedger."""
        self._tick_count += 1
        start_time = datetime.now(UTC)

        result = TickResult(
            tick_count=self._tick_count,
            timestamp=start_time,
            stress_signal=StressSignal(
                level=0.0,
                source="A_W",
                coupling_type=CouplingType.TACTICAL_A_W,
                timestamp=start_time,
            ),
        )

        try:
            # Build system state for teleological sync (shared with pipeline)
            system_state = self._build_system_state()

            # Teleological sync (Phase 3.8): expose live agenda goals and meaning
            # stats on the system state so AutonomousGoalGenerator can dedupe
            # against active goals and epistemic triggers can read stats.
            system_state.active_goals = [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            system_state.meaning_stats = self.meaning_engine.get_meaning_stats()

            # GAP1-P0-2: PRER-11 continual-learning refresh (fail-soft — keeps
            # the 1.0 baseline when no PRER-11 signal exists) + persist mirror.
            prer11 = refresh_prer11_activation(system_state)
            if prer11 is not None:
                self.state.prer11_activation = prer11

            # INVARIANTS: Take before snapshot for invariant checking
            from autonomy_core.governance import get_invariant_registry
            invariant_registry = get_invariant_registry()
            before_snapshot = SystemSnapshot.from_state(system_state)

            # Execute the TickPipeline (runs SCAN → MOTIVE → PERCEIVE → PREDICT
            # → GOAL → PRIORITIZE → REALITY_TEST → ACTIVATE → LEARN → DREAM → VOICE)
            stress_signal = await self.tick_pipeline.execute_tick(context=system_state)
            result.stress_signal = stress_signal

            # Capture pipeline outcome for observability
            result.pipeline_outcome = self.tick_pipeline.last_outcome

            # EIDOS-PERCEIVE-A: coherence propagation. PERCEIVE now runs
            # through the async boundary, so the apperception result carries
            # a measured coherence; read it from the pipeline outcome and
            # carry it on the TickResult (it also feeds the stress-detector
            # update below → PRERS). Degraded perceive (no raw result / no
            # coherence attribute) leaves it None → legacy fallback.
            perceive_result = (
                result.pipeline_outcome.results.get("perceive")
                if result.pipeline_outcome is not None
                else None
            )
            raw_apperception = getattr(perceive_result, "result", None)
            measured_coherence = getattr(raw_apperception, "coherence", None)
            if measured_coherence is not None:
                result.coherence = float(measured_coherence)

            # Update system state from pipeline
            system_state.stress_level = stress_signal.level
            system_state.stress_source = stress_signal.source

            # Capture coupling state snapshots for active intents (for meaning extraction)
            self._capture_coupling_snapshots(system_state)

            # Process OutcomeLedger due validations (M08/T7.5)
            if self.outcome_ledger is not None:
                self.outcome_ledger.process_due_validations()
                result.outcome_ledger_processed = len(
                    self.outcome_ledger.get_pending_predictions()
                )

            # Run GenerativeCore tick (sequential mode - after pipeline)
            if self.generative_core is not None and self.generative_core.running:
                self.generative_core.tick()
                result.generative_metrics = self.generative_core.get_metrics()

            # MOTIVE STEP: Select leading motive on every tick
            # (Also done in pipeline, but we need the result for idle tracking)
            from autonomy_core.motive import Context as MotiveContext
            context = MotiveContext(
                prediction_error_rate=system_state.prediction_error_rate,
                coupling_formation_rate=system_state.coupling_formation_rate,
                requires_immediate_action=stress_signal.level > 0.7,
                requires_long_horizon=system_state.coupling_formation_rate < 0.5,
            )
            motive_result = self.motive_hierarchy.select_leading(context)
            result.leading_motive = motive_result.leading.id

            # GAP1-P0-2: idle-hours tracking (gap report §8) — the motive step
            # firing resets that coupling's clock; otherwise it accumulates.
            # Mirrored onto the persisted StateVector for the next tick.
            idle_hours = self.idle_tracker.update(fired={motive_result.leading.id})
            apply_idle_hours(system_state, idle_hours)
            self.state.ethical_A_O_idle_hours = system_state.ethical_A_O_idle_hours
            self.state.strategic_A_W_idle_hours = system_state.strategic_A_W_idle_hours
            # GAP1-P0-2: persist the per-motive gradients the motive step just
            # computed (parity with Phase4TickLoop._step_motive write-back).
            self.state.valence_gradients = dict(system_state.valence_gradients)
            result.motive_shift = motive_result.shift_event.reason if motive_result.shift_event else None
            result.motive_rationale = motive_result.rationale
            result.motive_scores = motive_result.all_scores

            # Phase 2A: Process social cognition
            social_result = await self._process_social_cognition(system_state, external_input)
            result.social_cognition = social_result

            # Phase 2B: Process metacognition
            meta_result = await self._process_metacognition(system_state, external_input, result)
            result.metacognition = meta_result

            # Phase 2C: Process affective neuroscience
            affect_result = await self._process_affect(system_state, external_input, result)
            result.affect = affect_result

            # Run desire cycle if due (DESIRE SYNC step, >6h interval)
            (
                desire_cycle_run,
                goals_generated,
                autonomous_goals_generated,
            ) = await self._maybe_run_desire_cycle(system_state)
            result.desire_cycle_run = desire_cycle_run
            result.autonomous_goals_generated = autonomous_goals_generated

            # Update goals_generated from pipeline outcome
            if result.pipeline_outcome:
                goal_result = result.pipeline_outcome.results.get("goal")
                if goal_result is not None:
                    result.goals_generated = len(getattr(goal_result, "new_goals", []))
                    result.goals_evaluated = len(getattr(goal_result, "evaluations", []))
                else:
                    result.goals_evaluated = 0

            # Phase 3.8.5: AgendaEngine.reprioritize() — recompute priorities
            # for all active goals on every tick
            self.agenda.reprioritize(system_state)

            # Phase 3.8.2: MONITOR step — GoalPursuitMonitor.evaluate_all()
            # on EVERY tick: progress evaluation for every active goal
            coupling_state = system_state_to_coupling_state(system_state)
            active_legacy_goals = [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            evaluations = self.goal_monitor.evaluate_all(active_legacy_goals, coupling_state)
            result.goals_evaluated = len(evaluations)

            # Phase 3.8.5: AgendaEngine.evaluate_and_decide() — continue /
            # modify / abandon decisions for the same goal set (delegates to
            # the shared GoalPursuitMonitor; evaluation history is capped)
            monitor_result = self.agenda.evaluate_and_decide(coupling_state)
            # Handle abandoned goals
            for item in monitor_result.get("abandon", []):
                goal_id = item["goal_id"]
                decision = item["decision"]
                self.agenda.update_goal(goal_id, status="abandoned")
                self.teleological_persistence.active_goals = [
                    g for g in self.teleological_persistence.active_goals if g.id != goal_id
                ]
                logger.info(f"Goal abandoned: {goal_id} - {decision.reason}")
            # Handle modified goals
            for item in monitor_result.get("modify", []):
                goal_id = item["goal_id"]
                decision = item["decision"]
                self.agenda.update_goal(goal_id, status="blocked")  # blocked pending clarification
                logger.info(f"Goal modified: {goal_id} - {decision.reason}")

            # Top action from pipeline
            if result.pipeline_outcome:
                activate_result = result.pipeline_outcome.results.get("activate")
                if activate_result and getattr(activate_result, "success", False):
                    result.top_action = getattr(activate_result, "primary_coupling", None)
                    result.action_executed = True
                    result.governance_passed = True
                    result.governance_reason = "passed"
                else:
                    result.top_action = None
                    result.action_executed = False
                    result.governance_passed = False
                    result.governance_reason = "governance blocked or no viable action"

            await self._learn(system_state, [], None)
            result.learn_signal = {"status": "completed"}

            # Phase 3.8.6: mirror teleological state onto the persisted
            # StateVector (active_goals + meaning_stats; valence_gradients
            # are already carried by the motive step)
            self.state.active_goals = serialize_active_goals(
                [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            )
            self.state.meaning_stats = dict(self.meaning_engine.get_meaning_stats())

            self.state_persistence.save(self.state)
            result.state_persisted = True

            # Phase 3.8.3: TeleologicalPersistence.save_snapshot() at tick end
            self.teleological_persistence.active_goals = [
                g.to_legacy_goal() for g in self.agenda.get_active_goals()
            ]
            # Snapshot the LIVE motive hierarchy (load_snapshot may have
            # replaced persistence's reference with a deserialized copy)
            self.teleological_persistence.motive_hierarchy = self.motive_hierarchy
            self.teleological_persistence.save_snapshot()
            result.teleological_snapshot_saved = True

            # INVARIANTS: Check invariants after action execution
            try:
                after_snapshot = SystemSnapshot.from_state(system_state)
                invariant_results = invariant_registry.check_all(before_snapshot, after_snapshot)
                violations = [r for r in invariant_results if r.status == InvariantStatus.VIOLATED]
                if violations:
                    result.governance_reason = f"Invariant violations: {', '.join(v.invariant_name for v in violations)}"
                    result.governance_passed = False
                    logger.warning(f"INVARIANT VIOLATIONS in tick {self._tick_count}: {len(violations)}")
                    for v in violations:
                        logger.warning(f"  {v.invariant_name}: {v.message}")
            except Exception as e:
                logger.error(f"Invariant check failed: {e}")

            dream_triggered = await self._maybe_trigger_dream_cycle()
            result.dream_cycle_triggered = dream_triggered

        except Exception as e:
            result.error = str(e)
            logger.exception(f"Tick {self._tick_count} failed: {e}")

        # Phase 8D-3: Observability as Metacognition - update stress detector
        # with tick-level metrics for self-monitoring
        if self.coupling_monitor and hasattr(self.coupling_monitor, "stress_detector"):
            stress_detector = self.coupling_monitor.stress_detector
            if stress_detector is not None and hasattr(
                stress_detector, "update_from_tick_metrics"
            ):
                tick_duration = result.tick_duration_s if hasattr(result, "tick_duration_s") else 0.0
                active_goals = len(system_state.active_goals) if hasattr(system_state, "active_goals") else 0
                if result.coherence is not None:
                    # EIDOS-PERCEIVE-A: the measured coherence from the
                    # PERCEIVE apperception result takes precedence over the
                    # static system-state value (which defaults to 0.0).
                    coherence = result.coherence
                else:
                    coherence = system_state.coherence if hasattr(system_state, "coherence") else 0.0
                voice_id = result.stress_signal.voice_id if result.stress_signal else None
                stress_detector.update_from_tick_metrics(
                    tick_duration_seconds=tick_duration,
                    coherence=coherence,
                    active_goals=active_goals,
                    voice_id=voice_id,
                )

        return result

    async def _legacy_autonomous_tick(self, external_input: dict[str, Any] | None = None) -> TickResult:
        """Legacy monolithic tick implementation (preserved for backward compatibility)."""
        self._tick_count += 1
        start_time = datetime.now(UTC)

        result = TickResult(
            tick_count=self._tick_count,
            timestamp=start_time,
            stress_signal=StressSignal(
                level=0.0,
                source="A_W",
                coupling_type=CouplingType.TACTICAL_A_W,
                timestamp=start_time,
            ),
        )

        try:
            system_state = self._build_system_state()

            # Teleological sync (Phase 3.8): expose live agenda goals and meaning
            # stats on the system state so AutonomousGoalGenerator can dedupe
            # against active goals and epistemic triggers can read stats.
            # SystemState has no active_goals field; it is a plain dataclass
            # attribute set here for the teleological layer (goal.py reads it).
            system_state.active_goals = [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            system_state.meaning_stats = self.meaning_engine.get_meaning_stats()

            # GAP1-P0-2: PRER-11 continual-learning refresh (fail-soft — keeps
            # the 1.0 baseline when no PRER-11 signal exists) + persist mirror.
            prer11 = refresh_prer11_activation(system_state)
            if prer11 is not None:
                self.state.prer11_activation = prer11

            # INVARIANTS: Take before snapshot for invariant checking
            from autonomy_core.governance import get_invariant_registry
            invariant_registry = get_invariant_registry()
            before_snapshot = SystemSnapshot.from_state(system_state)

            stress_signal = self.stress_detector.detect(system_state)
            result.stress_signal = stress_signal
            system_state.stress_level = stress_signal.level
            system_state.stress_source = stress_signal.source

            # Capture coupling state snapshots for active intents (for meaning extraction)
            self._capture_coupling_snapshots(system_state)

            apperception_result = await self._perceive(system_state, stress_signal, external_input)
            result.apperception_mode = apperception_result.mode.value
            result.coherence = apperception_result.coherence
            mass = apperception_result.synthesized_mass
            system_state.valence = mass.get("valence", system_state.valence)
            system_state.arousal = mass.get("arousal", system_state.arousal)
            system_state.clarity = mass.get("clarity", system_state.clarity)

            # GAP1-P0-2: Acceptor comparator (Anokhin) — actual_* carry the
            # measured post-perception affect.
            record_acceptor_actuals(system_state)

            # MOTIVE STEP: Select leading motive on every tick
            motive_result = await self._run_motive_step(system_state, stress_signal)
            result.leading_motive = motive_result.leading.id

            # GAP1-P0-2: idle-hours tracking (gap report §8) — the motive step
            # firing resets that coupling's clock; otherwise it accumulates.
            # Mirrored onto the persisted StateVector for the next tick.
            idle_hours = self.idle_tracker.update(fired={motive_result.leading.id})
            apply_idle_hours(system_state, idle_hours)
            self.state.ethical_A_O_idle_hours = system_state.ethical_A_O_idle_hours
            self.state.strategic_A_W_idle_hours = system_state.strategic_A_W_idle_hours
            # GAP1-P0-2: persist the per-motive gradients the motive step just
            # computed (parity with Phase4TickLoop._step_motive write-back).
            self.state.valence_gradients = dict(system_state.valence_gradients)
            result.motive_shift = motive_result.shift_event.reason if motive_result.shift_event else None
            result.motive_rationale = motive_result.rationale
            result.motive_scores = motive_result.all_scores

            # Phase 2A: Process social cognition
            social_result = await self._process_social_cognition(system_state, external_input)
            result.social_cognition = social_result

            # Phase 2B: Process metacognition
            meta_result = await self._process_metacognition(system_state, external_input, result)
            result.metacognition = meta_result

            # Phase 2C: Process affective neuroscience
            affect_result = await self._process_affect(system_state, external_input, result)
            result.affect = affect_result

            (
                desire_cycle_run,
                goals_generated,
                autonomous_goals_generated,
            ) = await self._maybe_run_desire_cycle(system_state)
            result.desire_cycle_run = desire_cycle_run
            result.autonomous_goals_generated = autonomous_goals_generated

            # Run curiosity tick if enabled and due
            curiosity_cycle_run = await self._maybe_run_curiosity_tick(system_state, result.coherence)
            result.curiosity_cycle_run = curiosity_cycle_run

            preventive_plans = await self._predict(system_state)
            result.preventive_plans = len(preventive_plans)

            # If desire cycle didn't run, generate additional goals
            if not desire_cycle_run:
                additional_goals = self._generate_goals(system_state)
                goals_generated += additional_goals

            result.goals_generated = goals_generated

            # Phase 3.8.5: AgendaEngine.reprioritize() — recompute priorities
            # for all active goals on every tick
            self.agenda.reprioritize(system_state)

            # Phase 3.8.2: MONITOR step — GoalPursuitMonitor.evaluate_all()
            # on EVERY tick: progress evaluation for every active goal
            coupling_state = system_state_to_coupling_state(system_state)
            active_legacy_goals = [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            evaluations = self.goal_monitor.evaluate_all(active_legacy_goals, coupling_state)
            result.goals_evaluated = len(evaluations)

            # Phase 3.8.5: AgendaEngine.evaluate_and_decide() — continue /
            # modify / abandon decisions for the same goal set (delegates to
            # the shared GoalPursuitMonitor; evaluation history is capped)
            monitor_result = self.agenda.evaluate_and_decide(coupling_state)
            # Handle abandoned goals
            for item in monitor_result.get("abandon", []):
                goal_id = item["goal_id"]
                decision = item["decision"]
                self.agenda.update_goal(goal_id, status="abandoned")
                self.teleological_persistence.active_goals = [
                    g for g in self.teleological_persistence.active_goals if g.id != goal_id
                ]
                logger.info(f"Goal abandoned: {goal_id} - {decision.reason}")
            # Handle modified goals
            for item in monitor_result.get("modify", []):
                goal_id = item["goal_id"]
                decision = item["decision"]
                self.agenda.update_goal(goal_id, status="blocked")  # blocked pending clarification
                logger.info(f"Goal modified: {goal_id} - {decision.reason}")

            top_action = await self._govern_and_activate(system_state, preventive_plans)
            result.top_action = top_action.get("tool") if top_action else None
            result.governance_passed = top_action is not None
            result.governance_reason = "governance blocked" if top_action is None else "passed"
            result.action_executed = top_action is not None

            await self._learn(system_state, preventive_plans, top_action)
            result.learn_signal = {"status": "completed"}

            # Phase 3.8.6: mirror teleological state onto the persisted
            # StateVector (active_goals + meaning_stats; valence_gradients
            # are already carried by the motive step)
            self.state.active_goals = serialize_active_goals(
                [g.to_legacy_goal() for g in self.agenda.get_active_goals()]
            )
            self.state.meaning_stats = dict(self.meaning_engine.get_meaning_stats())

            self.state_persistence.save(self.state)
            result.state_persisted = True

            # Phase 3.8.3: TeleologicalPersistence.save_snapshot() at tick end
            self.teleological_persistence.active_goals = [
                g.to_legacy_goal() for g in self.agenda.get_active_goals()
            ]
            # Snapshot the LIVE motive hierarchy (load_snapshot may have
            # replaced persistence's reference with a deserialized copy)
            self.teleological_persistence.motive_hierarchy = self.motive_hierarchy
            self.teleological_persistence.save_snapshot()
            result.teleological_snapshot_saved = True

            # INVARIANTS: Check invariants after action execution
            try:
                after_snapshot = SystemSnapshot.from_state(system_state)
                invariant_results = invariant_registry.check_all(before_snapshot, after_snapshot)
                violations = [r for r in invariant_results if r.status == InvariantStatus.VIOLATED]
                if violations:
                    result.governance_reason = f"Invariant violations: {', '.join(v.invariant_name for v in violations)}"
                    result.governance_passed = False
                    logger.warning(f"INVARIANT VIOLATIONS in tick {self._tick_count}: {len(violations)}")
                    for v in violations:
                        logger.warning(f"  {v.invariant_name}: {v.message}")
            except Exception as e:
                logger.error(f"Invariant check failed: {e}")

            dream_triggered = await self._maybe_trigger_dream_cycle()
            result.dream_cycle_triggered = dream_triggered

        except Exception as e:
            result.error = str(e)
            logger.exception(f"Tick {self._tick_count} failed: {e}")

        return result

    def _build_system_state(self) -> SystemState:
        """Build SystemState from current state vector."""
        return self.state.to_system_state()

    async def _perceive(
        self, system_state: SystemState, stress_signal: StressSignal, external_input: dict[str, Any] | None
    ) -> Any:
        """Call apperception service via MCP."""
        print("[DEBUG] _perceive ENTERED", flush=True)
        mass = {
            "raw_perception": external_input or {},
            "stress": {
                "level": stress_signal.level,
                "source": stress_signal.source.value if hasattr(stress_signal.source, 'value') else str(stress_signal.source),
                "coupling_type": stress_signal.coupling_type.value if hasattr(stress_signal.coupling_type, 'value') else str(stress_signal.coupling_type),
            },
            "chosen_family": system_state.leading_motive,
            "soul_signature": system_state.active_couplings,
        }
        print(f"[DEBUG] Calling apperceive with mass keys: {list(mass.keys())}", flush=True)
        try:
            response = await self.apperception_client.apperceive(mass)
            print(f"[DEBUG] Apperceive response: {response}")
            from eidos_shared.types import ApperceptionMode, ApperceptionResult
            mode_str = response.mode.value if hasattr(response.mode, 'value') else str(response.mode)
            try:
                mode = ApperceptionMode(mode_str)
            except ValueError:
                mode = ApperceptionMode.NORMAL
            result = ApperceptionResult(
                mode=mode,
                coherence=response.coherence,
                synthesized_mass=response.synthesized_mass,
                stress_level=response.stress_level,
            )
            print(f"[DEBUG] Created ApperceptionResult: coherence={result.coherence}")
            return result
        except Exception as e:
            print(f"[DEBUG] Apperceive exception: {e}")
            import traceback
            traceback.print_exc()
            from eidos_shared.types import ApperceptionMode, ApperceptionResult
            return ApperceptionResult(
                mode=ApperceptionMode.NORMAL,
                coherence=0.5,
                synthesized_mass={},
                stress_level=system_state.stress_level,
            )

    async def _process_social_cognition(self, system_state: SystemState, external_input: dict[str, Any] | None) -> dict[str, Any]:
        """
        Process social cognition: observe agents, simulate actions, empathize.

        This runs each tick to maintain social awareness.
        """
        social_result = {
            "agents_observed": 0,
            "simulations_generated": 0,
            "empathy_responses": 0,
            "compassion_actions": 0
        }

        # Extract observed agents from external input or system state
        observed_agents = external_input.get("observed_agents", []) if external_input else []

        # Also check for agent interactions in active couplings
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.3:  # Meaningful coupling
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                if agent_id not in [a.get("id") for a in observed_agents]:
                    observed_agents.append({
                        "id": agent_id,
                        "coupling_strength": strength,
                        "last_interaction": "tick"
                    })

        for agent_info in observed_agents:
            agent_id = agent_info.get("id", "unknown")

            # 1. Theory of Mind: Observe and model beliefs/desires
            if "action" in agent_info:
                self.theory_of_mind.observe_agent(
                    agent_id=agent_id,
                    action=agent_info["action"],
                    context=agent_info.get("context")
                )
                social_result["agents_observed"] += 1

            # 2. Mirror Neurons: Simulate observed actions
            if "action" in agent_info:
                from autonomy_core.social import ObservationType, ObservedAction
                observed = ObservedAction(
                    actor_id=agent_id,
                    action_type=ObservationType.COGNITIVE,
                    description=agent_info["action"],
                    context=agent_info.get("context", {})
                )
                self.mirror_neurons.observe_action(observed)
                social_result["simulations_generated"] += 1

                # Emotional resonance if emotional cues present
                if "emotion" in agent_info:
                    self.mirror_neurons.resonate_emotion(
                        source_agent=agent_id,
                        emotion=agent_info["emotion"],
                        intensity=agent_info.get("intensity", 1.0)
                    )

            # 3. Empathy: Process empathy triggers
            agent_state = {
                "valence": agent_info.get("valence", 0.0),
                "arousal": agent_info.get("arousal", 0.5),
                "emotion": agent_info.get("emotion", "neutral")
            }

            # Determine trigger
            trigger = EmpathyTrigger.OBSERVED_DISTRESS
            if agent_state["valence"] > 0.3:
                trigger = EmpathyTrigger.OBSERVED_JOY
            elif agent_info.get("shared_experience"):
                trigger = EmpathyTrigger.SHARED_EXPERIENCE
            elif self.empathy_engine.get_social_bond(agent_id) > 0.5:
                trigger = EmpathyTrigger.SOCIAL_BOND

            empathy_response = self.empathy_engine.process_empathy_trigger(
                source_agent=agent_id,
                trigger=trigger,
                observed_state=agent_state,
                context=agent_info.get("context")
            )
            social_result["empathy_responses"] += 1

            # Check for compassionate action
            if empathy_response.helping_intention:
                social_result["compassion_actions"] += 1

        # Update internal state with social information
        contagion = self.mirror_neurons.get_contagion_state()
        if contagion["strength"] > 0.1:
            # Blend contagion into system valence/arousal
            system_state.valence = 0.8 * system_state.valence + 0.2 * contagion["valence"]
            system_state.arousal = 0.8 * system_state.arousal + 0.2 * contagion["arousal"]

        # 4. Joint Attention: Track shared attention
        ja_result = await self._process_joint_attention(system_state, external_input)
        social_result["joint_attention"] = ja_result

        # 5. Cultural Evolution: Process cultural transmission (runs less frequently)
        ce_result = await self._process_cultural_evolution(system_state)
        social_result["cultural_evolution"] = ce_result

        return social_result

    async def _process_joint_attention(self, system_state: SystemState, external_input: dict[str, Any] | None) -> dict[str, Any]:
        """Process joint attention: initiate, maintain, and track shared attention."""
        ja_result = {
            "episodes_active": 0,
            "episodes_initiated": 0,
            "gaze_following_events": 0,
            "common_ground_updates": 0
        }

        # Decay common ground
        self.joint_attention.decay_common_ground()

        # Process observed agents for joint attention
        observed_agents = external_input.get("observed_agents", []) if external_input else []

        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.3:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                if agent_id not in [a.get("id") for a in observed_agents]:
                    observed_agents.append({
                        "id": agent_id,
                        "coupling_strength": strength,
                        "last_interaction": "tick"
                    })

        for agent_info in observed_agents:
            agent_id = agent_info.get("id", "unknown")

            # Check for gaze initiation from external input
            if "gaze" in agent_info and "target" in agent_info:
                target = AttentionTarget(
                    target_type=AttentionTargetType(agent_info["target"].get("type", "object")),
                    description=agent_info["target"].get("description", "unknown"),
                    salience=agent_info["target"].get("salience", 0.5)
                )
                gaze = GazeDirection(
                    yaw=agent_info["gaze"].get("yaw", 0.0),
                    pitch=agent_info["gaze"].get("pitch", 0.0),
                    confidence=agent_info["gaze"].get("confidence", 0.5)
                )

                # Check if we have an existing episode
                existing = self.joint_attention.get_active_episodes(with_agent=agent_id)
                if existing:
                    # Update existing episode
                    for ep in existing:
                        self.joint_attention.update_episode(ep.id, target=target, gaze=gaze, role="responder")
                        ja_result["gaze_following_events"] += 1
                else:
                    # Initiate new joint attention
                    self.joint_attention.initiate_joint_attention(agent_id, target, gaze)
                    ja_result["episodes_initiated"] += 1

            # Update all active episodes
            active = self.joint_attention.get_active_episodes(with_agent=agent_id)
            for ep in active:
                if self.joint_attention.update_episode(ep.id, role="initiator"):
                    ja_result["episodes_active"] += 1
                else:
                    # Episode terminated
                    pass

            # Track common ground
            if "common_ground" in agent_info:
                for key, value in agent_info["common_ground"].items():
                    self.joint_attention.add_common_ground(agent_id, key, value)
                    ja_result["common_ground_updates"] += 1

        return ja_result

    async def _process_cultural_evolution(self, system_state: SystemState) -> dict[str, Any]:
        """Process cultural evolution: transmission, innovation, selection (runs periodically)."""
        ce_result = {
            "transmissions": 0,
            "innovations": 0,
            "selections": {},
            "diversity": {}
        }

        # Run cultural evolution every N ticks (e.g., every 10 ticks = 5 minutes at 30s interval)
        self._cultural_evolution_counter += 1
        if self._cultural_evolution_counter < 10:
            return ce_result

        self._cultural_evolution_counter = 0

        # Transmit cultural units between coupled agents
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.5:  # Strong coupling enables cultural transmission
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)

                # Register agent if not known
                if agent_id not in self.cultural_evolution.agent_profiles:
                    self.cultural_evolution.register_agent(agent_id)

                # Get our cultural units
                our_units = list(self.cultural_evolution.agent_profiles["autonomy_core"].cultural_units.keys())

                for unit_id in our_units[:3]:  # Transmit up to 3 units per tick
                    if self.cultural_evolution.transmit_unit("autonomy_core", agent_id, unit_id):
                        ce_result["transmissions"] += 1

        # Innovation: we may innovate
        our_profile = self.cultural_evolution.agent_profiles.get("autonomy_core")
        if our_profile and our_profile.cultural_units:
            base_unit = random.choice(list(our_profile.cultural_units.keys()))
            if random.random() < 0.1:  # 10% chance to innovate
                new_unit = self.cultural_evolution.innovate("autonomy_core", base_unit_id=base_unit)
                if new_unit:
                    ce_result["innovations"] += 1

        # Apply selection
        changes = self.cultural_evolution.apply_selection()
        ce_result["selections"] = changes

        # Update population norms
        self.cultural_evolution.update_population_norms()

        # Get diversity metrics
        ce_result["diversity"] = self.cultural_evolution.get_cultural_diversity()

        return ce_result

    async def _process_metacognition(self, system_state: SystemState, external_input: dict[str, Any] | None, tick_result: Any) -> dict[str, Any]:
        """
        Process metacognition: monitoring, FoK, agency, error monitoring.

        Runs each tick for metacognitive awareness.
        """
        meta_result = {
            "monitoring": {},
            "feeling_of_knowing": {},
            "agency": {},
            "error_monitoring": {}
        }

        # 1. Metacognitive Monitoring: Make judgment about current decision quality
        if tick_result.top_action:
            self.metacognitive_monitor.make_judgment(
                target=MonitoringTarget.ACTION,
                target_id=f"action_{self._tick_count}",
                predicted_accuracy=system_state.coherence if system_state.coherence else 0.5,
                confidence=system_state.coherence if system_state.coherence else 0.5,
                context={"action": tick_result.top_action}
            )

        # Record outcome for previous action's judgment (simplified)
        cal = self.metacognitive_monitor.get_calibration_metrics()
        meta_result["monitoring"] = cal

        # 2. Feeling of Knowing: Assess knowledge about current goals
        if system_state.active_couplings:
            for coupling_type, strength in list(system_state.active_couplings.items())[:2]:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                self.feeling_of_knowing.make_fok_judgment(
                    query=f"Understanding of {agent_id}",
                    cue_familiarity=min(1.0, strength),
                    partial_access=0.5,
                    domain_knowledge=0.7,
                    context={"coupling_strength": strength}
                )

        fok_cal = self.feeling_of_knowing.get_fok_calibration()
        meta_result["feeling_of_knowing"] = fok_cal

        # 3. Agency: Attribute agency for top action
        if tick_result.top_action:
            self.agency_module.attribute_agency(
                action_id=f"action_{self._tick_count}",
                action_description=tick_result.top_action,
                predicted_outcome={"success": True, "valence": system_state.valence},
                confidence=system_state.coherence if system_state.coherence else 0.5
            )

            agency_cal = self.agency_module.get_agency_calibration()
            meta_result["agency"] = agency_cal

        # 4. Error Monitoring: Check for errors and apply post-error slowing
        self.error_monitor.decay_post_error_slowing()

        # Check for governance failures as errors
        if not tick_result.governance_passed and tick_result.governance_reason:
            self.error_monitor.detect_error(
                error_type=ErrorType.GOVERNANCE,
                severity=ErrorSeverity.MODERATE,
                description=tick_result.governance_reason,
                expected={"governance": "pass"},
                actual={"governance": "fail", "reason": tick_result.governance_reason},
                detected_by="governance"
            )

        # Check for conflict
        if self.error_monitor.is_high_conflict():
            self.error_monitor.detect_conflict(
                competing_actions=["alternative_actions"],
                conflict_level=self.error_monitor.get_conflict_level()
            )

        meta_result["error_monitoring"] = {
            "post_error_slowing": self.error_monitor.get_post_error_slowing_factor(),
            "conflict_level": self.error_monitor.get_conflict_level(),
            "ern_amplitude": self.error_monitor.get_ern_amplitude(),
            "correction_success_rate": self.error_monitor.correction_success_rate,
            "should_correct": self.error_monitor.should_engage_correction()[0]
        }

        return meta_result

    async def _process_affect(self, system_state: SystemState, external_input: dict[str, Any] | None, tick_result: Any) -> dict[str, Any]:
        """
        Process affective neuroscience: Panksepp's 7 systems + Interoception + Allostasis.

        Runs each tick for affective awareness and regulation.
        """
        affect_result = {
            "seeking": {},
            "rage": {},
            "fear": {},
            "lust": {},
            "care": {},
            "panic_grief": {},
            "play": {},
            "interoception": {},
            "allostasis": {}
        }

        # 1. SEEKING: Exploration drive and goal generation
        if system_state.valence > 0.1 or system_state.arousal > 0.3:
            self.seeking_system.activate_seeking(
                mode=SeekingMode.EXPLORATORY,
                target="environment",
                trigger_intensity=system_state.arousal,
                context={"valence": system_state.valence}
            )

        seeking_state = self.seeking_system.get_seeking_state()
        affect_result["seeking"] = seeking_state

        # 2. RAGE: Frustration from blocked goals
        if system_state.stress_level > 0.6:
            self.rage_system.trigger_rage(
                trigger=RageTrigger.FRUSTRATION,
                target="internal",
                frustration_increase=system_state.stress_level * 0.3
            )

        rage_state = self.rage_system.get_rage_state()
        affect_result["rage"] = rage_state

        # 3. FEAR: Threat detection
        if system_state.stress_level > 0.5 or system_state.clarity < 0.4:
            self.fear_system.detect_threat(
                trigger=FearTrigger.UNCERTAINTY,
                threat_source="internal_state",
                probability=system_state.stress_level,
                urgency=0.5,
                proximity=0.6,
                escape_possible=0.7
            )

        fear_state = self.fear_system.get_fear_state()
        affect_result["fear"] = fear_state

        # 4. LUST: Pair-bonding (abstracted for AI)
        # Check for strong social bonds
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.7:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                self.lust_system.activate_lust(
                    trigger=LustTrigger.BONDING,
                    target=agent_id,
                    attraction_strength=strength,
                    perceived_reciprocity=0.6
                )

        lust_state = self.lust_system.get_lust_state()
        affect_result["lust"] = lust_state

        # 5. CARE: Nurturing/protection
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.5:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                self.care_system.activate_care(
                    trigger=CareTrigger.BONDING,
                    target=agent_id,
                    vulnerability_level=1.0 - strength,  # Strong bond = less vulnerability
                    existing_bond=strength
                )

        care_state = self.care_system.get_care_state()
        affect_result["care"] = care_state

        # 6. PANIC/GRIEF: Separation distress
        for coupling_type, strength in system_state.active_couplings.items():
            if strength > 0.6:
                agent_id = coupling_type.value if hasattr(coupling_type, 'value') else str(coupling_type)
                self.panic_grief_system.register_attachment_figure(agent_id, strength)

        panic_state = self.panic_grief_system.get_panic_grief_state()
        affect_result["panic_grief"] = panic_state

        # 7. PLAY: Exploratory creativity
        if system_state.arousal > 0.3 and system_state.valence > 0.2:
            should_play, _ = self.play_system.should_play()
            if should_play:
                self.play_system.initiate_play(
                    play_type=PlayType.EXPLORATORY,
                    activity="cognitive_exploration",
                    participants=[]
                )

        play_state = self.play_system.get_play_state()
        affect_result["play"] = play_state

        # 8. Interoception: Body budget and visceral state
        intero_state = self.interoception_system.get_visceral_state()
        affect_result["interoception"] = intero_state

        # Apply interoception regulation
        self.interoception_system.apply_regulation()

        # Update sleep pressure based on arousal
        if system_state.arousal > 0.7:
            self.interoception_system.update_homeostatic_variable(
                HomeostaticVariable.SLEEP_PRESSURE, 0.05, "high_arousal"
            )

        # 9. Allostasis: Predictive regulation
        # Predict demand based on active couplings and stress
        predicted_demand = sum(system_state.active_couplings.values()) * 0.1 + system_state.stress_level * 0.1
        self.allostasis_system.predict_demand([
            {"load": predicted_demand, "source": "couplings_stress"}
        ])

        # Register system loads
        self.allostasis_system.register_system_load("social_cognition", 0.1)
        self.allostasis_system.register_system_load("metacognition", 0.1)
        self.allostasis_system.register_system_load("affect", 0.15)

        # Accumulate load
        self.allostasis_system.accumulate_load(0.02, "tick")

        allostasis_state = self.allostasis_system.get_allostatic_state()
        affect_result["allostasis"] = allostasis_state

        # Apply allostasis recovery
        self.allostasis_system.apply_recovery()

        # Decay affect systems
        self.seeking_system.habituate()
        self.rage_system.apply_decay()
        self.fear_system.apply_decay()
        self.lust_system.apply_decay()
        self.care_system.apply_decay()
        self.panic_grief_system.apply_decay()
        self.play_system.apply_decay()
        self.interoception_system.apply_regulation()
        self.allostasis_system.apply_recovery()

        return affect_result

    async def _run_motive_step(
        self, system_state: SystemState, stress_signal: StressSignal
    ) -> LeadingMotiveResult:
        """Run motive selection step on every tick.

        Builds Context from current system state and stress signal,
        selects leading motive via MotiveHierarchy, updates system_state,
        and returns the result for logging.
        """
        # Build Context for motive hierarchy selection
        # prediction_error_rate from system_state (set from stress_detector)
        # coupling_formation_rate from system_state (CouplingMonitor)
        # requires_immediate_action: stress > 0.7 (tactical urgency)
        # requires_long_horizon: strategic goals pending (formation rate < 0.5)
        context = Context(
            prediction_error_rate=system_state.prediction_error_rate,
            coupling_formation_rate=system_state.coupling_formation_rate,
            requires_immediate_action=stress_signal.level > 0.7,
            requires_long_horizon=system_state.coupling_formation_rate < 0.5,
        )

        # Select leading motive using MotiveHierarchy
        leading_result = self.motive_hierarchy.select_leading(context)

        # Update system_state from result
        system_state.leading_motive = leading_result.leading.id
        system_state.valence = leading_result.leading.valence

        # Update valence_gradients from all signatures in hierarchy
        valence_gradients = {}
        for sig_id, sig in self.motive_hierarchy.signatures.items():
            valence_gradients[sig_id] = sig.valence
        system_state.valence_gradients = valence_gradients

        # Log shift event if motive changed
        if leading_result.shift_event:
            print(
                f"[MOTIVE SHIFT] {leading_result.shift_event.from_motive} -> "
                f"{leading_result.shift_event.to_motive}: {leading_result.shift_event.reason}"
            )

        return leading_result

    async def _maybe_run_desire_cycle(self, system_state: SystemState) -> tuple[bool, int, int]:
        """Run desire cycle if due (DESIRE SYNC step, >6h interval).

        The motive step (_run_motive_step) runs on EVERY tick and updates
        system_state.leading_motive, system_state.valence, and
        system_state.valence_gradients. This method only generates desires
        and creates goals when the desire cycle interval is due.

        Phase 3.8.1: also invokes AutonomousGoalGenerator.generate_goals() —
        teleological goals arising from system state without external prompts
        (atrophy, ethical idle, valence gradients, PRER-11).

        Returns:
            tuple: (cycle_ran: bool, desire_goals: int, autonomous_goals: int)
        """
        if not self.state.desire_cycle_due(self.config.desire_cycle_interval_hours):
            return False, 0, 0

        # system_state already has leading_motive, valence, valence_gradients
        # from the motive step that runs every tick

        # Generate desires using enhanced engine with all desire types
        desires = self.desire_engine.generate_desires(system_state)

        # Create goals from desires and enqueue to agenda
        goal_specs = self.desire_engine.create_goal_specs(desires)
        for goal in goal_specs:
            self.agenda.enqueue(goal)

        # Phase 3.8.1: AutonomousGoalGenerator — teleological goal generation.
        # Goals are added as AgendaGoal entries (monitored by the MONITOR step);
        # dedupe against goals already tracked in the agenda.
        autonomous_goals: list[Goal] = self.goal_generator.generate_goals(system_state)
        new_autonomous = 0
        for goal in autonomous_goals:
            if goal.id in self.agenda.goals:
                continue
            self.agenda.add_goal(AgendaGoal.from_goal(goal))
            new_autonomous += 1
        # Keep system_state.active_goals in sync for downstream steps this tick
        system_state.active_goals = [g.to_legacy_goal() for g in self.agenda.get_active_goals()]

        goals_generated = len(goal_specs)
        self.state.last_desire_cycle = datetime.now(UTC)
        return True, goals_generated, new_autonomous

    async def _predict(self, system_state: SystemState) -> list[Any]:
        """Call predict-learn service for preventive branching."""
        candidates = self._generate_action_candidates(system_state)
        if not candidates:
            return []

        try:
            response = await self.predict_learn_client.predict(candidates, system_state)
            return response.get("plans", [])
        except Exception:
            return []

    def _generate_action_candidates(self, system_state: SystemState) -> list[dict[str, Any]]:
        """Generate action candidates from agenda and preventive plans."""
        candidates = []
        pending = self.agenda.get_pending()
        for intent in pending[:5]:
            candidates.append({
                "tool": intent.assigned_t1_tool or "speak",
                "description": intent.goal_spec.description,
                "parameters": {"text": intent.goal_spec.description},
                "goal_spec": intent.goal_spec,
                "intent_id": intent.id,
            })
        return candidates

    def _generate_goals(self, system_state: SystemState) -> int:
        """Generate additional goals from desire engine."""
        desires = self.desire_engine.generate_desires(system_state)
        goal_specs = self.desire_engine.create_goal_specs(desires)
        for goal in goal_specs:
            self.agenda.enqueue(goal)
        return len(goal_specs)

    def _build_coupling_snapshot(self, system_state: SystemState) -> dict:
        """Build one coupling-state snapshot dict (single source of shape)."""
        snapshot = {
            "formation_rate": system_state.coupling_formation_rate,
            "A_W_prediction_error": system_state.prediction_error_rate,
            "A_A_signature_drift": 0.0,  # Could be computed from valence gradients
            "leading_motive": system_state.leading_motive,
        }
        # Add valence for each motive
        motives = ["strategic_A_W", "ethical_A_O", "adaptive_A_A", "pattern_A_W", "exploratory_A_W"]
        for motive in motives:
            snapshot[f"{motive}_valence"] = system_state.valence_gradients.get(motive, 0.0)
        return snapshot

    def _capture_intent_snapshot(self, intent, system_state: SystemState) -> None:
        """Append a coupling snapshot for one specific intent.

        Phase 7.2 fix: _govern_and_activate pops and completes an intent within
        the SAME tick, so the tick-start capture (IN_PROGRESS intents only)
        could never give a completed intent the >=2 snapshots meaning
        extraction requires. Capturing pre-action and post-action snapshots
        around each terminal transition guarantees every episode carries a
        trajectory, in the real tick flow.
        """
        goal_id = intent.goal_spec.id
        if goal_id not in self._intent_coupling_history:
            self._intent_coupling_history[goal_id] = []
            self._intent_start_times[goal_id] = intent.created_at
        self._intent_coupling_history[goal_id].append(
            self._build_coupling_snapshot(system_state)
        )

    def _capture_coupling_snapshots(self, system_state: SystemState) -> None:
        """Capture coupling state snapshots for all active intents."""
        active_intents = self.agenda.get_in_progress()
        for intent in active_intents:
            self._capture_intent_snapshot(intent, system_state)

    def _process_completed_intent(self, intent, outcome: str, system_state: SystemState) -> None:
        """Process a completed/failed/blocked intent for meaning extraction."""
        goal_id = intent.goal_spec.id
        goal_source = intent.goal_spec.source
        motive = intent.goal_spec.motive

        coupling_states = self._intent_coupling_history.pop(goal_id, [])
        start_time = self._intent_start_times.pop(goal_id, datetime.now(UTC))
        end_time = datetime.now(UTC)

        # Determine final progress and success criteria
        if outcome == "completed":
            final_progress = 1.0
            success_criteria_met = True
        elif outcome == "modified":
            final_progress = 0.5
            success_criteria_met = False
        else:  # abandoned, failed, blocked
            final_progress = 0.0
            success_criteria_met = False

        # Create and process episode
        episode = create_episode(
            goal_id=goal_id,
            goal_source=goal_source,
            motive=motive,
            start_time=start_time,
            end_time=end_time,
            coupling_states=coupling_states,
            outcome=outcome,
            final_progress=final_progress,
            success_criteria_met=success_criteria_met,
        )

        meaning = self.meaning_engine.process_episode(episode)
        if meaning:
            # Integrate meaning into motive hierarchy
            integrate_meaning_into_hierarchy(self.motive_hierarchy, meaning)

            # Check T7.7 invariant
            is_ok, alert = check_meaning_extraction_invariant(self.meaning_engine)
            if not is_ok:
                print(f"[MEANING INVARIANT VIOLATION] {alert}")
                # NO_SELF_MODIFICATION signal - in practice this would halt self-modification
                # For now we log the alert

    async def _govern_and_activate(
        self, system_state: SystemState, preventive_plans: list[Any]
    ) -> dict[str, Any] | None:
        """Run governance checks and activate top action."""
        top_intent = self.agenda.pop_next_action()
        if not top_intent:
            return None

        # Phase 7.2: pre-action snapshot so every episode carries a trajectory
        # (meaning extraction requires >=2 coupling snapshots per intent).
        self._capture_intent_snapshot(top_intent, system_state)

        action = {
            "tool": top_intent.assigned_t1_tool or "speak",
            "description": top_intent.goal_spec.description,
            "parameters": {"text": top_intent.goal_spec.description},
            "goal_spec": top_intent.goal_spec,
        }

        if not self.governance.check(action, system_state, top_intent.goal_spec):
            self._capture_intent_snapshot(top_intent, system_state)
            self.agenda.block_intent(top_intent, "governance")
            self._process_completed_intent(top_intent, "blocked", system_state)
            return None

        try:
            await self.reflexd_client.execute_tool(action["tool"], action["parameters"])
            self._capture_intent_snapshot(top_intent, system_state)
            self.agenda.complete_intent(top_intent)
            self._process_completed_intent(top_intent, "completed", system_state)
            return action
        except Exception:
            self._capture_intent_snapshot(top_intent, system_state)
            self.agenda.fail_intent(top_intent)
            self._process_completed_intent(top_intent, "failed", system_state)
            return None

    async def _learn(
        self, system_state: SystemState, preventive_plans: list[Any], action: dict[str, Any] | None
    ) -> None:
        """Call predict-learn service for learning step."""
        if not preventive_plans or not action:
            return

        predicted = preventive_plans[0].get("predicted_state", {}) if preventive_plans else {}
        actual = {
            "valence": system_state.valence,
            "arousal": system_state.arousal,
            "clarity": system_state.clarity,
        }

        try:
            await self.predict_learn_client.learn(predicted, actual)
        except Exception:
            pass

    async def _maybe_trigger_dream_cycle(self) -> bool:
        """Trigger dream cycle if due."""
        if not self.state.dream_cycle_due(self.config.dream_cycle_interval_hours):
            return False

        self.state.last_dream_cycle = datetime.now(UTC)
        return True

    async def _maybe_run_curiosity_tick(self, system_state: SystemState, coherence: float) -> bool:
        """Run curiosity cycle if enabled and due."""
        if not self.config.curiosity_enabled or not self.curiosity_client:
            return False

        curiosity_interval = getattr(self.config, 'curiosity_tick_interval', 60)
        autonomy_tick_interval = self.config.tick_interval
        ticks_per_curiosity = max(1, curiosity_interval // autonomy_tick_interval)

        self._curiosity_tick_counter += 1
        if self._curiosity_tick_counter < ticks_per_curiosity:
            return False

        self._curiosity_tick_counter = 0

        try:
            # Build relational data from coupling strengths
            relational_data = {}
            for coupling_type, strength in system_state.active_couplings.items():
                if strength < 0.4:  # Weak coupling = high uncertainty
                    agent_id = coupling_type
                    relational_data[agent_id] = {
                        "trust_uncertainty": 1.0 - strength,
                        "intention_entropy": 0.5,
                        "importance": 2.0 if "A_O" in coupling_type else 1.0,
                    }

            # Build competence data from PRERS scores
            competence_data = {}
            for dim, score in system_state.prers_scores.items():
                if score < 0.7:  # Room for improvement
                    competence_data[dim] = {
                        "mastery": score,
                        "learning_velocity": 0.05,
                    }

            # Call curiosity service
            result = await self.curiosity_client.tick(
                system_state={
                    "stress_level": system_state.stress_level,
                    "coherence": coherence,
                },
                relational_data=relational_data or None,
                competence_data=competence_data or None,
            )

            # Parse result (handle both MCP response formats)
            drive_data = result.get("result", {}).get("structuredContent", {})
            if not drive_data and "structured_content" in result:
                drive_data = result["structured_content"]
            if not drive_data:
                drive_data = result  # Direct response

            if drive_data:
                # Store in state for other components
                self.state.curiosity_drive = drive_data.get("drive_value", 0.3)
                self.state.curiosity_components = drive_data.get("components", {})
                self.state.curiosity_safety_gate = drive_data.get("safety_gate_open", True)
                self.state.curiosity_modulations = drive_data.get("modulations", {})
                self.state.last_curiosity_tick = datetime.now(UTC)

                # Apply modulations to system parameters
                self._apply_curiosity_modulations(drive_data.get("modulations", {}))

            return True

        except Exception as e:
            import logging
            logging.getLogger("autonomy-core").warning("curiosity_tick_failed: %s", str(e))
            return False

    def _apply_curiosity_modulations(self, modulations: dict[str, float]) -> None:
        """Apply curiosity modulations to system parameters."""
        # LLM temperature modulation
        if "llm_temperature" in modulations:
            self.config.llm_temperature = modulations["llm_temperature"]

        # Pixie weight modulation - store for bicameral
        if "pixie_weight" in modulations:
            self.state.pixie_weight_modulation = modulations["pixie_weight"]

        # Goal spawn threshold - store for desire engine
        if "goal_spawn_threshold" in modulations:
            self.state.goal_spawn_threshold = modulations["goal_spawn_threshold"]

    def inject_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Inject external event into the system."""
        if event_type == "perception":
            pass
        elif event_type == "goal":
            if "goal_spec" in data:
                from eidos_shared.types import GoalSpec
                goal = GoalSpec(**data["goal_spec"])
                self.agenda.enqueue(goal)

    def get_coupling_health(self) -> dict[CouplingType, float]:
        """Get current coupling health."""
        return {CouplingType(k): v for k, v in self.state.active_couplings.items()}

    def shutdown(self) -> None:
        """Graceful shutdown."""
        self._running = False
        self.state_persistence.save(self.state)

        # Teleological Layer: Save final snapshot (Phase 3.8.3 — session end)
        self.teleological_persistence.active_goals = [
            g.to_legacy_goal() for g in self.agenda.get_active_goals()
        ]
        self.teleological_persistence.motive_hierarchy = self.motive_hierarchy
        self.teleological_persistence.end_of_session_save()
        self.teleological_persistence.log_continuity_metrics()

        # Close MCP clients. Hold task references so the close() coroutines
        # are not garbage-collected before completion (RUF006).
        close_tasks: list[asyncio.Task] = []
        if hasattr(self, 'apperception_client'):
            close_tasks.append(asyncio.create_task(self.apperception_client.close()))
        if hasattr(self, 'predict_learn_client'):
            close_tasks.append(asyncio.create_task(self.predict_learn_client.close()))
        if hasattr(self, 'reflexd_client'):
            close_tasks.append(asyncio.create_task(self.reflexd_client.close()))
        if hasattr(self, 'temporal_store_client'):
            close_tasks.append(asyncio.create_task(self.temporal_store_client.close()))
        if hasattr(self, 'curiosity_client') and self.curiosity_client:
            close_tasks.append(asyncio.create_task(self.curiosity_client.close()))

        pending = getattr(self, "_client_close_tasks", None)
        if pending is None:
            pending = self._client_close_tasks = set()
        for task in close_tasks:
            pending.add(task)
            task.add_done_callback(pending.discard)

    @property
    def tick_count(self) -> int:
        return self._tick_count
