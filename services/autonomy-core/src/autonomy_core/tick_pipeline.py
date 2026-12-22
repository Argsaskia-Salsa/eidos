"""TickPipeline — 11-step autonomous tick orchestration (Epic 7.3).

Port of ``coupling_architecture.autonomous_v2.core.state_manager.TickPipeline``
and its ``ComponentRegistry``, adapted to eidos service boundaries
(dependency injection via the registry, fail-soft steps owned by 7.2,
governed execution paths untouched).

Execution order (data dependencies are authoritative — source pipeline
order)::

    SCAN → MOTIVE → PERCEIVE → PREDICT → [bankruptcy hard gate]
         → GOAL → PRIORITIZE → REALITY_TEST → ACTIVATE
         → LEARN → DREAM → VOICE

MOTIVE runs before PERCEIVE/PREDICT exactly as in the source pipeline: the
apperception context carries the leading motive, and ``PredictStep`` takes
``leading_motive`` as a hard input. (The ``steps`` package docstring listed
PerceiveStep before MotiveStep; that order is not executable — PredictStep
cannot run without MOTIVE's output — corrected in the same change and
flagged for the G3 review.)

Bankruptcy gate (source placement: after PREDICT, before GOAL):
:class:`~autonomy_core.steps.bankruptcy.BankruptcyGate` verdicts skip
GOAL / PRIORITIZE / REALITY_TEST / ACTIVATE fail-closed (G1 §3) while
LEARN / DREAM / VOICE still execute — learning and outcome recording
continue while goal formation is suspended. Defense in depth: a
GoalStep-internal gate verdict (``GoalStepResult.bankruptcy``, the 7.2
contract) forces the same downstream skips even when the pipeline-level
gate passed.

Stress metadata pass-through (acceptance 7.3.1):
- Input metadata is read through the :mod:`autonomy_core.steps.adapters`
  read-side views and forwarded (``prers_profile`` → REALITY_TEST) and
  surfaced on :attr:`TickOutcome.metadata`.
- The bankruptcy verdict is recorded on the outcome and, for source-shaped
  signals that already carry a mutable ``metadata`` dict, written back
  there (source parity for consumers reading ``stress.metadata``).
- The native ``eidos_shared.types.StressSignal`` is NEVER mutated or
  extended (interface-churn guard — Honoka's Epic 7.2 design note).

Source behaviors intentionally not ported (documented seams for 7.11):
- Rate-limited "reread/rethink" trigger (source step 2; no eidos
  rate-limiter/script-hook equivalent exists yet).
- PRER-11 ``continual_formation.tick()`` (owned by the Phase 4 loop /
  integration epic 7.11).
- Per-goal coupling-state snapshot collection (requires the source
  ``StateManager.collect_coupling_state_snapshot`` API; in eidos the
  GoalStep/teleological layer owns episode tracking and the pipeline
  bridges the step's episode registry into LEARN).
- OutcomeLedger ``process_due_validations`` each tick (7.11.3 owns the
  ledger attach; the pipeline stays ledger-agnostic).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from autonomy_core.steps import (
    ActivateResult,
    BankruptcyDecision,
    BankruptcyGate,
    GoalStepResult,
    stress_couplings,
    stress_metadata,
    stress_source_name,
    stress_voice_attribution,
)
from autonomy_core.stress import CHANNEL_A_A, CHANNEL_A_O, CHANNEL_A_W

logger = logging.getLogger(__name__)

#: Canonical execution order of the twelve steps (acceptance 7.3.1 + 8C-2).
#: Registry keys match step names one-to-one; stress_history is conditional
#: (only when temporal_store_client is provided) but occupies a fixed position
#: in the canonical order after SCAN and before MOTIVE.
TICK_STEP_ORDER: tuple[str, ...] = (
    "scan",
    "stress_history",
    "motive",
    "perceive",
    "predict",
    "goal",
    "prioritize",
    "reality_test",
    "activate",
    "learn",
    "dream",
    "voice",
)


class ComponentRegistry:
    """Simple dependency injection container (Epic 7.3.2).

    Port of the source ``ComponentRegistry`` (1:1 API: ``register`` /
    ``register_instance`` / ``get`` / ``has``) plus small conveniences.
    Two registration modes:

    - :meth:`register` — a zero-arg factory, instantiated lazily on first
      :meth:`get` and cached (singleton semantics, source parity).
    - :meth:`register_instance` — a ready-made instance.

    The pipeline holds NO hardcoded service dependencies: every step and
    optional support component (e.g. the bankruptcy gate) is resolved
    through a registry instance.
    """

    def __init__(self) -> None:
        self._components: dict[str, Any] = {}
        self._factories: dict[str, Callable[[], Any]] = {}

    def register(self, name: str, factory: Callable[[], Any]) -> None:
        """Register a component factory (lazily instantiated, cached)."""
        if not callable(factory):
            raise TypeError(f"Component '{name}' factory must be callable")
        self._factories[name] = factory
        self._components.pop(name, None)

    def register_instance(self, name: str, instance: Any) -> None:
        """Register a concrete instance (wins over any factory)."""
        self._components[name] = instance
        self._factories.pop(name, None)

    def get(self, name: str) -> Any:
        """Get the component, creating (and caching) it from the factory if needed."""
        if name in self._components:
            return self._components[name]
        if name in self._factories:
            instance = self._factories[name]()
            self._components[name] = instance
            return instance
        raise KeyError(f"Component '{name}' not registered")

    def has(self, name: str) -> bool:
        """True when an instance or factory is registered under ``name``."""
        return name in self._components or name in self._factories

    def names(self) -> list[str]:
        """Sorted list of all registered names (instances + factories)."""
        return sorted(set(self._components) | set(self._factories))

    def unregister(self, name: str) -> None:
        """Remove both the instance and any factory for ``name`` (no-op if absent)."""
        self._components.pop(name, None)
        self._factories.pop(name, None)

    def reset(self) -> None:
        """Drop cached instances but keep factories (re-create on next get)."""
        self._components.clear()

    def __contains__(self, name: str) -> bool:
        return self.has(name)

    def __len__(self) -> int:
        return len(self.names())


@dataclass
class TickOutcome:
    """Observability record for one executed tick (Epic 7.3).

    Exposed as :attr:`TickPipeline.last_outcome` after every
    :meth:`TickPipeline.execute_tick`; not part of the acceptance
    contract itself but the seam 7.11 uses to map pipeline results onto
    the legacy ``TickResult`` fields.
    """

    tick: int
    stress: Any
    """Final ``StressSignal`` (the value :meth:`execute_tick` returns)."""

    steps_executed: tuple[str, ...] = ()
    """Step names that actually ran, in execution order."""

    skipped_steps: tuple[str, ...] = ()
    """Steps skipped this tick (e.g. bankruptcy: goal/prioritize/.../activate)."""

    bankruptcy: BankruptcyDecision | None = None
    """Gate verdict for this tick (``None`` only if no gate could evaluate)."""

    leading_motive_id: str | None = None
    priority_coupling: str | None = None

    results: dict[str, Any] = field(default_factory=dict)
    """Step name → result object (skipped steps carry stand-ins or ``None``)."""

    metadata: dict[str, Any] = field(default_factory=dict)
    """Effective stress metadata: input pass-through + bankruptcy flags."""

    duration_ms: float = 0.0


class TickPipeline:
    """Executes the autonomous tick: eleven steps in sequence (Epic 7.3.1).

    All eleven step components are resolved from the :class:`ComponentRegistry`
    at construction time (fail-fast — a missing step is a wiring error, not
    a runtime surprise). Async boundaries: ACTIVATE (the source's
    ``await activate_step.execute(...)``) and — since EIDOS-PERCEIVE-A —
    PERCEIVE, awaited via ``perceive_step.aexecute(...)`` when the step
    exposes that boundary (the eidos ``ApperceptionClient`` is async, so
    every tick gets a real thought vector + measured coherence). Steps
    without ``aexecute`` (sync stubs/doubles) fall back to ``execute()``;
    every other step is synchronous.

    Cross-tick state mirrors the source: ``active_goals``, ``goal_episodes``
    and ``_last_predict_context``. Per-tick observability lands on
    :attr:`last_outcome`.

    Step failures are NOT swallowed: the steps are fail-soft by construction
    (7.2), and tick-level error handling belongs to the caller
    (``run_tick`` / 7.11 integration), matching the source behavior.
    """

    def __init__(
        self,
        registry: ComponentRegistry,
        config: Any | None = None,
        bankruptcy_gate: BankruptcyGate | None = None,
    ) -> None:
        """
        Args:
            registry: DI container holding all eleven step components under
                their :data:`TICK_STEP_ORDER` names, plus the optional
                ``"bankruptcy_gate"`` support component.
            config: optional duck-typed thresholds config, forwarded to a
                default-constructed :class:`BankruptcyGate` when no gate is
                injected or registered.
            bankruptcy_gate: explicit gate override (wins over the registry
                and the config-derived default).
        """
        if not isinstance(registry, ComponentRegistry):
            raise TypeError("TickPipeline requires a ComponentRegistry")
        self._registry = registry
        self.config = config
        self._bankruptcy_gate_override = bankruptcy_gate

        missing = [name for name in TICK_STEP_ORDER if not registry.has(name)]
        if missing:
            raise KeyError(
                "TickPipeline: missing step component(s) in registry: "
                f"{', '.join(missing)} (registered: {', '.join(registry.names()) or 'none'})"
            )
        self._steps: dict[str, Any] = {
            name: registry.get(name) for name in TICK_STEP_ORDER
        }

        # Cross-tick tracking (source parity: TickPipeline.__init__).
        self.active_goals: list[Any] = []
        self.goal_episodes: dict[str, Any] = {}
        self._last_predict_context: Any = None
        self.tick_count: int = 0
        self.last_outcome: TickOutcome | None = None

        # Phase 8C-2: stress history persistence (optional component).
        self._stress_history_writer: StressHistoryWriter | None = None
        if self._registry.has("stress_history_writer"):
            self._stress_history_writer = self._registry.get(
                "stress_history_writer"
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def execute_tick(
        self, stress: Any = None, context: Any = None
    ) -> Any:
        """Execute one complete autonomous tick; return the final ``StressSignal``.

        Args:
            stress: optional pre-computed ``StressSignal``. When ``None``
                (default), the pipeline runs SCAN itself (step 1 of 11) and
                uses the detected signal; when provided, SCAN is treated as
                already performed upstream (source parity: "SCAN already
                done, stress received") and the remaining ten steps run.
            context: optional system-state object forwarded to the steps
                that consume it (MOTIVE/GOAL/REALITY_TEST/ACTIVATE/LEARN/
                DREAM). When ``None`` and SCAN ran, the scan's detection
                context is used; otherwise ``None`` passes through (the
                steps are fail-soft on state fields).

        Returns:
            The final ``StressSignal`` — the signal from SCAN (detected or
            injected), unmutated for native eidos signals.
        """
        started = time.perf_counter()
        self.tick_count += 1

        steps_executed: list[str] = []
        skipped: list[str] = []
        results: dict[str, Any] = {}

        # === 1. SCAN (skipped when a stress signal was injected) ===
        scan_result = None
        if stress is None:
            scan_result = self._steps["scan"].execute(context)
            stress = scan_result.stress
            results["scan"] = scan_result
            steps_executed.append("scan")
            if context is None:
                context = scan_result.context
        if stress is None:  # a scan implementation returned no signal
            raise RuntimeError("TickPipeline: SCAN produced no stress signal")

        # === 1b. STRESS HISTORY PERSISTENCE (Phase 8C-2) ===
        # One row per tick at the SCAN boundary, before ACTIVATE.
        # Fail-soft: a store problem never fails the tick.
        if self._stress_history_writer is not None:
            try:
                await self._stress_history_writer.write_tick(
                    tick_id=self.tick_count,
                    stress=stress,
                    channel_levels=(
                        scan_result.channel_levels
                        if scan_result is not None
                        else None
                    ),
                )
                steps_executed.append("stress_history")
            except Exception as exc:
                logger.warning(
                    "StressHistoryWriter: tick %d write failed: %s",
                    self.tick_count,
                    exc,
                )

        # Metadata pass-through: read via the adapters, copy, never mutate
        # the caller's/native signal during the tick.
        metadata = dict(stress_metadata(stress))

        # === 2. MOTIVE (source order: before PERCEIVE/PREDICT) ===
        motive_result = self._steps["motive"].execute(stress, context)
        results["motive"] = motive_result
        steps_executed.append("motive")
        leading_motive_id = str(
            getattr(motive_result.leading, "id", motive_result.leading)
        )

        # === 3. PERCEIVE (apperception synthesis; context carries the motive) ===
        apperception_context: dict[str, Any] = {
            "stress_level": float(getattr(stress, "level", 0.0) or 0.0),
            "stress_source": stress_source_name(stress),
            "couplings_affected": stress_couplings(stress),
            "priority_coupling": None,
            "leading_motive": leading_motive_id,
            "motive_rationale": getattr(motive_result, "rationale", ""),
        }
        prompt_text = (
            f"Stress {apperception_context['stress_level']:.2f} on "
            f"{apperception_context['couplings_affected']}. "
            f"Leading: {leading_motive_id}."
        )
        perceive_step = self._steps["perceive"]
        if hasattr(perceive_step, "aexecute"):
            # EIDOS-PERCEIVE-A: PERCEIVE is the pipeline's second async
            # boundary — await the apperception client so every tick gets a
            # real thought vector and a measured coherence (the eidos
            # ApperceptionClient is async). Sync doubles that expose only
            # execute() keep the synchronous call below.
            perceive_result = await perceive_step.aexecute(
                stress, prompt_text, apperception_context
            )
        else:
            perceive_result = perceive_step.execute(
                stress, prompt_text, apperception_context
            )
        thought_vector = getattr(perceive_result, "pending_thought", None)
        results["perceive"] = perceive_result
        steps_executed.append("perceive")

        # === 4. PREDICT (forward model / predictive phase) ===
        predict_result = self._steps["predict"].execute(
            stress=stress,
            apperception_result=perceive_result,
            leading_motive=leading_motive_id,
            active_goals=self.active_goals,
            system_state=context,
        )
        self._last_predict_context = predict_result
        results["predict"] = predict_result
        steps_executed.append("predict")

        # === HARD GATE: architectural bankruptcy (source placement) ===
        decision = self._resolve_bankruptcy_gate().evaluate()
        bankrupt = bool(decision.bankrupt)
        if bankrupt:
            metadata["bankruptcy"] = True
            metadata["bankruptcy_reason"] = decision.reason
            logger.critical(
                "ARCHITECTURAL BANKRUPTCY (tick %d): %s — suspending "
                "GOAL/PRIORITIZE/REALITY_TEST/ACTIVATE",
                self.tick_count,
                decision.reason,
            )

        # === 5. GOAL (bankruptcy-gated, fail-closed) ===
        priority_coupling = leading_motive_id  # bankruptcy fallback (source)
        if not bankrupt:
            goal_result = self._steps["goal"].execute(
                leading_motive=motive_result.leading,
                system_state=context,
                stress_signal=stress,
                active_goals=self.active_goals,
            )
            self.active_goals = list(goal_result.active_goals or [])
            steps_executed.append("goal")
            results["goal"] = goal_result
            # Defense in depth (7.2 contract): a step-internal gate verdict
            # forces the same downstream skips for this tick.
            if goal_result.bankruptcy is not None and goal_result.bankruptcy.bankrupt:
                decision = goal_result.bankruptcy
                bankrupt = True
                metadata["bankruptcy"] = True
                metadata["bankruptcy_reason"] = decision.reason
            self._track_episode_starts(goal_result)
        else:
            skipped.append("goal")
            goal_result = GoalStepResult(
                active_goals=list(self.active_goals),
                new_goals=[],
                evaluations=[],
                decisions={},
                bankruptcy=decision,
            )
            results["goal"] = goal_result

        activate_result: ActivateResult
        if not bankrupt:
            # === 6. PRIORITIZE ===
            prioritize_result = self._steps["prioritize"].execute(
                stress_couplings=stress_couplings(stress),
                leading_motive_id=leading_motive_id,
                apperception_context=apperception_context,
            )
            priority_coupling = prioritize_result.priority_coupling
            # Source contract: the step updates the context in place; merge
            # the returned view for variants that only return it.
            if prioritize_result.updated_context:
                apperception_context.update(prioritize_result.updated_context)
            results["prioritize"] = prioritize_result
            steps_executed.append("prioritize")

            # === 7. REALITY TEST (7-factor viability gate) ===
            reality_result = self._steps["reality_test"].execute(
                coupling_type=priority_coupling,
                context=context,
                prers_profile=metadata.get("prers_profile"),
                stress_estimate=float(getattr(stress, "level", 0.0) or 0.0),
            )
            results["reality_test"] = reality_result
            steps_executed.append("reality_test")

            # === 8. ACTIVATE (the async boundary; G-minimized via EFE) ===
            activate_result = await self._steps["activate"].execute(
                priority_coupling=priority_coupling,
                viability_ok=bool(reality_result.should_activate),
                stress=stress,
                leading_motive_id=leading_motive_id,
                active_goals=self.active_goals,
                context=context,
                predictive_context=self._last_predict_context,
                system_state=context,
            )
            steps_executed.append("activate")
        else:
            skipped.extend(["prioritize", "reality_test", "activate"])
            # Source stand-ins: failed activation attributed to the leading
            # motive's coupling so LEARN/DREAM keep uniform wiring.
            activate_result = ActivateResult(
                success=False,
                primary_coupling=priority_coupling,
                blend_vector={},
                activated_couplings=[],
                internal_goal=None,
            )
            results["reality_test"] = None
        results["activate"] = activate_result

        # === 9. LEARN (acceptor comparison, mastery, meaning, SOUL seam) ===
        # eidos adaptation: GoalStepResult.decisions is already the
        # {"continue"/"modify"/"abandon"} bucket dict — passed through as-is
        # (the source's extra nesting was a source-side quirk).
        learn_result = self._steps["learn"].execute(
            evaluations=goal_result.evaluations,
            decisions=goal_result.decisions,
            goal_episodes=self._episode_registry(),
            predictive_context=self._last_predict_context,
            system_state=context,
        )
        results["learn"] = learn_result
        steps_executed.append("learn")

        # === 10. DREAM (activation-outcome recording) ===
        dream_result = self._steps["dream"].execute(
            coupling_type=priority_coupling,
            activation_result={
                "success": bool(activate_result.success),
                "blend_vector": dict(activate_result.blend_vector or {}),
                "primary_coupling": activate_result.primary_coupling,
            },
            stress=stress,
            context=context,
            thought_vector=thought_vector,
        )
        results["dream"] = dream_result
        steps_executed.append("dream")

        # === 11. VOICE (stress-triggered bicameral spawning) ===
        voice_result = self._steps["voice"].execute(stress)
        results["voice"] = voice_result
        steps_executed.append("voice")

        # Legacy-shaped signal metadata write-back (source parity): only for
        # signals that ALREADY carry a mutable metadata dict (caller-owned);
        # native eidos StressSignals are never mutated.
        native_metadata = getattr(stress, "metadata", None)
        if bankrupt and isinstance(native_metadata, dict):
            native_metadata["bankruptcy"] = True
            native_metadata["bankruptcy_reason"] = decision.reason

        self.last_outcome = TickOutcome(
            tick=self.tick_count,
            stress=stress,
            steps_executed=tuple(steps_executed),
            skipped_steps=tuple(skipped),
            bankruptcy=decision,
            leading_motive_id=leading_motive_id,
            priority_coupling=priority_coupling,
            results=results,
            metadata=metadata,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        return stress

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _resolve_bankruptcy_gate(self) -> BankruptcyGate:
        """Explicit ctor gate → registry gate → default gate (fail-safe).

        A default-constructed gate without providers always passes
        (formation stats empty → not architectural), so the fail-safe
        default is "never block a tick on a missing gate".
        """
        if self._bankruptcy_gate_override is not None:
            return self._bankruptcy_gate_override
        if self._registry.has("bankruptcy_gate"):
            gate = self._registry.get("bankruptcy_gate")
            if isinstance(gate, BankruptcyGate):
                return gate
            logger.warning(
                "registry 'bankruptcy_gate' is not a BankruptcyGate (%s); "
                "using default gate",
                type(gate).__name__,
            )
        return BankruptcyGate(self.config)

    def _episode_registry(self) -> dict[str, Any]:
        """Bridge to the GOAL step's episode registry (source of record).

        The GoalStep creates episode entries (``start_time=None``, set by
        the caller/pipeline per the 7.2 contract); LEARN finalizes them.
        Falls back to the pipeline-owned registry when the step does not
        expose one.
        """
        episodes = getattr(self._steps["goal"], "goal_episodes", None)
        if isinstance(episodes, dict):
            return episodes
        return self.goal_episodes

    def _track_episode_starts(self, goal_result: GoalStepResult) -> None:
        """Set ``start_time`` on episode entries for newly created goals."""
        episodes = self._episode_registry()
        now = datetime.now(UTC)
        for goal in goal_result.new_goals:
            goal_id = getattr(goal, "id", None)
            if goal_id is None:
                continue
            entry = episodes.get(goal_id)
            if isinstance(entry, dict) and entry.get("start_time") is None:
                entry["start_time"] = now
        self.goal_episodes = episodes


class StressHistoryWriter:
    """Persist one ``stress_history`` row per tick (Phase 8C-2).

    Writes through an injected store client (duck-typed
    ``store_stress_row(tick_id, timestamp, A_W, A_O, A_A,
    voice_attribution_json)``). The writer raises on failure so the
    pipeline boundary can log and continue — fail-soft: a store problem
    never fails the tick.
    """

    def __init__(self, store_client: Any, stress_detector: Any = None) -> None:
        self._store = store_client
        self._detector = stress_detector

    async def write_tick(
        self,
        tick_id: int,
        stress: Any,
        channel_levels: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Write one row for this tick; return the store client response."""
        if channel_levels is None:
            compute_levels = getattr(
                self._detector, "compute_channel_levels", None
            )
            if callable(compute_levels):
                try:
                    channel_levels = compute_levels() or {}
                except Exception:
                    channel_levels = {}
            else:
                channel_levels = {}

        a_w, a_o, a_a = self._channel_levels(channel_levels, stress)
        attribution = _voice_attribution_payload(stress)

        return await self._store.store_stress_row(
            tick_id=int(tick_id),
            timestamp=_epoch_seconds(stress),
            A_W=a_w,
            A_O=a_o,
            A_A=a_a,
            voice_attribution_json=json.dumps(attribution),
        )

    @staticmethod
    def _channel_levels(
        channel_levels: dict[str, float], stress: Any
    ) -> tuple[float, float, float]:
        levels = (
            _clamp01(float(channel_levels.get(CHANNEL_A_W, 0.0))),
            _clamp01(float(channel_levels.get(CHANNEL_A_O, 0.0))),
            _clamp01(float(channel_levels.get(CHANNEL_A_A, 0.0))),
        )
        if any(levels):
            return levels
        # No per-channel data: attribute the aggregate level to the
        # dominant channel only, keep the others at 0.0.
        level = _clamp01(float(getattr(stress, "level", 0.0) or 0.0))
        source = stress_source_name(stress)
        if source == CHANNEL_A_W:
            return level, 0.0, 0.0
        if source == CHANNEL_A_O:
            return 0.0, level, 0.0
        return 0.0, 0.0, level


def _epoch_seconds(stress: Any) -> float:
    ts = getattr(stress, "timestamp", None)
    if isinstance(ts, datetime):
        return ts.timestamp()
    if ts is None:
        return time.time()
    return float(ts)


def _voice_attribution_payload(stress: Any) -> dict[str, Any]:
    """Miyuki-reviewed attribution: voice role id + dominant channel only.

    Never personal data — ``voice_id`` is a role identifier
    (tatsuya / miyuki / erika / mikihiko / pixie).
    """
    attribution = stress_voice_attribution(stress) or {}
    voice_id = attribution.get("voice_id")
    return {
        "voice_id": str(voice_id) if voice_id else None,
        "dominant": stress_source_name(stress),
        "confidence": None,
    }


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


# ======================================================================
# Canonical wiring factory (used by 7.11 integration)
# ======================================================================


def build_default_registry(
    *,
    stress_detector: Any = None,
    coupling_monitor: Any = None,
    apperception: Any = None,
    forward_model: Any = None,
    motive_hierarchy: Any = None,
    goal_generator: Any = None,
    goal_monitor: Any = None,
    reality_test: Any = None,
    reality_testing: Any = None,
    social_model: Any = None,
    effect_gateway: Any = None,
    efe: Any = None,
    activate_fn: Any = None,
    coupling_factory: Any = None,
    maybe_spawn_voices_fn: Any = None,
    mayumi_meta_review_fn: Any = None,
    enable_action: bool = False,
    contract_validator: Any = None,
    meaning_engine: Any = None,
    mastery_detector: Any = None,
    soul_manager: Any = None,
    update_soul_fn: Any = None,
    outcome_ledger: Any = None,
    hindsight_recall_fn: Any = None,
    hindsight_retain_fn: Any = None,
    integrate_meaning_fn: Any = None,
    goal_episodes: dict | None = None,
    generative_fs: Any = None,
    voice_spawn_fn: Any = None,
    voice_spawn_threshold: float | None = None,
    voice_spawn_min_interval_s: float | None = None,
    rate_limiters: Any = None,
    dream_logs_dir: Any = None,
    dream_handler: Any = None,
    temporal_store_client: Any = None,
    config: Any = None,
) -> ComponentRegistry:
    """Build a :class:`ComponentRegistry` wiring all 11 steps (canonical factory).

    Every dependency is optional at registration time; steps with hard
    requirements (ScanStep's detector, PrioritizeStep's monitor) raise at
    first ``get()`` when their dependency is missing — fail-fast wiring
    errors, never silent degradation.

    The shared :class:`BankruptcyGate` is registered under
    ``"bankruptcy_gate"``; when ``coupling_monitor`` / ``meaning_engine``
    are provided, their formation-stats / meaning-count providers are
    wired into the gate (otherwise the gate defaults to pass — fail-safe).
    """
    from autonomy_core.steps import (
        ActivateStep,
        DreamStep,
        GoalStep,
        LearnStep,
        MotiveStep,
        PerceiveStep,
        PredictStep,
        PrioritizeStep,
        RealityTestStep,
        ScanStep,
        VoiceStep,
    )

    registry = ComponentRegistry()

    # --- Bankruptcy gate (shared; pipeline + GoalStep) ---
    formation_stats_fn = None
    if coupling_monitor is not None and callable(
        getattr(coupling_monitor, "get_formation_rate", None)
    ):
        formation_stats_fn = coupling_monitor.get_formation_rate
    meaning_count_fn = None
    if meaning_engine is not None and callable(
        getattr(meaning_engine, "get_meaning_stats", None)
    ):
        def meaning_count_fn() -> int:
            stats = meaning_engine.get_meaning_stats()
            return int((stats or {}).get("total_meanings", 0))

    registry.register_instance(
        "bankruptcy_gate",
        BankruptcyGate(
            config,
            formation_stats_fn=formation_stats_fn,
            meaning_count_fn=meaning_count_fn,
        ),
    )

    # --- 1. SCAN ---
    registry.register(
        "scan",
        lambda: ScanStep(
            stress_detector=stress_detector,
            coupling_monitor=coupling_monitor,
            contract_validator=contract_validator,
        ),
    )

    # --- 2. MOTIVE ---
    registry.register("motive", lambda: MotiveStep(motive_hierarchy=motive_hierarchy))

    # --- 3. PERCEIVE ---
    registry.register(
        "perceive",
        lambda: PerceiveStep(
            apperception=apperception,
            soul_manager=soul_manager,
            coupling_monitor=coupling_monitor,
            motive_hierarchy=motive_hierarchy,
        ),
    )

    # --- 4. PREDICT ---
    registry.register(
        "predict",
        lambda: PredictStep(
            coupling_monitor=coupling_monitor,
            forward_model=forward_model,
            hindsight_recall_fn=hindsight_recall_fn,
            hindsight_retain_fn=hindsight_retain_fn,
            outcome_ledger=outcome_ledger,
            config=config,
        ),
    )

    # --- 5. GOAL ---
    registry.register(
        "goal",
        lambda: GoalStep(
            goal_generator=goal_generator,
            goal_monitor=goal_monitor,
            bankruptcy_gate=registry.get("bankruptcy_gate"),
            generative_fs=generative_fs,
        ),
    )

    # --- 6. PRIORITIZE ---
    registry.register(
        "prioritize", lambda: PrioritizeStep(coupling_monitor=coupling_monitor)
    )

    # --- 7. REALITY TEST ---
    registry.register(
        "reality_test",
        lambda: RealityTestStep(
            reality_test=reality_test,
            reality_testing=reality_testing,
            social_model=social_model,
            soul_manager=soul_manager,
            stress_detector=stress_detector,
        ),
    )

    # --- 8. ACTIVATE ---
    registry.register(
        "activate",
        lambda: ActivateStep(
            effect_gateway=effect_gateway,
            coupling_monitor=coupling_monitor,
            efe=efe,
            activate_fn=activate_fn,
            coupling_factory=coupling_factory,
            maybe_spawn_voices_fn=maybe_spawn_voices_fn,
            mayumi_meta_review_fn=mayumi_meta_review_fn,
            enable_action=enable_action,
            config=config,
        ),
    )

    # --- 9. LEARN ---
    registry.register(
        "learn",
        lambda: LearnStep(
            meaning_engine=meaning_engine,
            goal_episodes=goal_episodes,
            integrate_meaning_fn=integrate_meaning_fn,
            hindsight_retain_fn=hindsight_retain_fn,
            mastery_detector=mastery_detector,
            outcome_ledger=outcome_ledger,
            forward_model=forward_model,
            update_soul_fn=update_soul_fn,
            soul_manager=soul_manager,
        ),
    )

    # --- 10. DREAM ---
    registry.register(
        "dream",
        lambda: DreamStep(logs_dir=dream_logs_dir, dream_handler=dream_handler),
    )

    # --- 11. VOICE ---
    registry.register(
        "voice",
        lambda: VoiceStep(
            voice_spawn_fn=voice_spawn_fn,
            voice_spawn_threshold=voice_spawn_threshold,
            voice_spawn_min_interval_s=voice_spawn_min_interval_s,
            rate_limiters=rate_limiters,
            config=config,
        ),
    )
    # --- Phase 8C-2: stress history persistence (optional) ---
    if temporal_store_client is not None:
        registry.register_instance(
            "stress_history_writer",
            StressHistoryWriter(
                store_client=temporal_store_client,
                stress_detector=stress_detector,
            ),
        )

    return registry


__all__ = [
    "TICK_STEP_ORDER",
    "ComponentRegistry",
    "StressHistoryWriter",
    "TickOutcome",
    "TickPipeline",
    "build_default_registry",
]
