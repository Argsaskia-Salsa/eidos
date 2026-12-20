"""
GenerativeCore — 4-Phase FS Cycle (GENERATE → ENTAIN → PROJECT → CONSOLIDATE)

Autonomous Core v2 — Epic 7.4 (ported from coupling_architecture.autonomous_v2.core.generative_core)

Runs ALONGSIDE the existing tick pipeline in **sequential** mode (Phase 7 scope).
Does NOT replace it — competes with it. One FS for PoC:
``fs_inner_circle_connection`` ("maintain connection with inner circle").

Four phases per FS cycle:
1. GENERATE    — select/continue FS, build affordance space from three memories
2. ENTAIN      — phase-lock to internal rhythm (advance phase, build coherence)
3. PROJECT     — run PredictStep with FS-horizon + affordance candidates
4. CONSOLIDATE — write episode to three memories, update cognitome

Design decisions (recorded for G4/G4.5 review, per Honoka's design notes):

* **Sequential-only** — ``tick()`` is synchronous, single-threaded, called from
  the tick loop. No internal threads, no background loops. Parallel execution
  is a follow-up phase.
* **Per-tick immutable snapshot** — each ``tick()`` captures one frozen
  ``TickSnapshot`` (stress, SystemState, phase, coherence, horizon) and all
  four phases read from it. This makes read/write order deterministic and is
  the seed for the post-Phase 7 parallel race analysis: parallelisation becomes
  a configuration flip (snapshot + rw-lock), not a rewrite.
* **Clock injection** — ``now_fn`` makes phase/beat/horizon computation
  deterministic under test (mirrors OutcomeLedger's ``now_fn`` contract, 7.6.2).
* **Valence floor (fail-closed)** — when no viable affordance has positive
  valence potential, PROJECT skips prediction for that cycle, logs a marked
  warning (``VALENCE_FLOOR``), and increments ``no_positive_affordance_cycles``.
  The fallback path is observable, never silent, and never an unhandled assert.
* **Graceful Hindsight degradation** — recall/retain failures degrade the
  affected phase with a warning (GENERATE falls back to seeded affordances,
  CONSOLIDATE skips memory writes); the tick is never aborted.
* **Seams for in-flight epics** — ``predict_step`` (Epic 7.2) and
  ``outcome_ledger`` (Epic 7.6) are injected; when absent, the core degrades
  gracefully instead of crashing, so 7.4 lands independently of those cards.
"""

from __future__ import annotations

import logging
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from eidos_shared.types import (
    CouplingType,
    StressSignal,
    StressSource,
    SystemState,
)

from autonomy_core.generative_types import (
    AffordanceVector,
    CognitomeMap,
    FSState,
    GenerativeFS,
    OutcomeRecord,
    create_combat_fs,
    create_inner_circle_fs,
    create_learning_fs,
)
from autonomy_core.motive import Context as MotiveContext
from autonomy_core.neuromodulator import (
    estimate_neuromodulator_state,
    measure_actual_arousal,
    measure_actual_clarity,
    measure_actual_valence,
)
from autonomy_core.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitBreakerOpenError,
    CircuitBreakerTimeoutError,
    CircuitState,
)
from autonomy_core.stress import (
    CHANNEL_A_A,
    CHANNEL_A_O,
    CHANNEL_A_W,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_FS_ID",
    "FS_FACTORIES",
    "GenerativeCore",
    "GenerativeMetrics",
    "TickSnapshot",
    "attach_generative_core",
    "build_fs",
]

DEFAULT_FS_ID = "fs_inner_circle_connection"

# Minimum prediction horizon enforced at FS start (M08/T7.5 mirror of
# OutcomeLedger's 0.5h floor — the ledger itself rejects shorter horizons).
MIN_PREDICTION_HORIZON_HOURS = 0.5

# FS factory registry — thin config table (Honoka: adding a 4th FS becomes a
# config entry, not new GenerativeCore code). The factories themselves live in
# generative_types.py (Epic 7.5); this registry only maps ids to them.
FS_FACTORIES: dict[str, Callable[[], GenerativeFS]] = {
    "fs_inner_circle_connection": create_inner_circle_fs,
    "fs_combat_engagement": create_combat_fs,
    "fs_exploratory_learning": create_learning_fs,
}


def build_fs(fs_id: str) -> GenerativeFS:
    """Build an FS from the registry. Raises KeyError for unknown ids."""
    factory = FS_FACTORIES.get(fs_id)
    if factory is None:
        raise KeyError(f"Unknown FS id {fs_id!r}; known: {sorted(FS_FACTORIES)}")
    return factory()


@dataclass(frozen=True)
class TickSnapshot:
    """Immutable per-tick read of everything the four phases need.

    Captured ONCE at tick start; no phase re-reads shared mutable state
    mid-cycle. This is the deterministic read/write ordering Honoka flagged
    for the post-Phase 7 parallel race analysis.
    """

    now: float
    stress: StressSignal
    system_state: SystemState
    phase: float
    is_beat: bool
    coherence: float
    effective_horizon_hours: float


@dataclass
class GenerativeMetrics:
    """Metrics for comparing generative vs autonomous loops (Epic 7.4.2)."""

    cycles_completed: int = 0
    predictions_made: int = 0
    affordances_generated: int = 0
    preventive_plans_created: int = 0
    hindsight_consolidations: int = 0
    avg_prediction_confidence: float = 0.0
    avg_affordance_net_value: float = 0.0
    fs_survival_score: float = 1.0
    last_cycle_duration_s: float = 0.0
    rhythm_coherence_history: list[float] = field(default_factory=list)
    phase_durations: dict[str, list[float]] = field(default_factory=dict)
    # Observability for fail-closed / degraded paths (Honoka: observable,
    # not silent):
    no_positive_affordance_cycles: int = 0
    degraded_phases: dict[str, int] = field(default_factory=dict)
    # Circuit breaker observability (Phase 8C-1):
    circuit_breaker_state: str = CircuitState.CLOSED.value
    circuit_breaker_open_cycles: int = 0
    circuit_breaker_skipped_cycles: int = 0
    circuit_breaker_timeout_cycles: int = 0


class GenerativeCore:
    """
    Generative Functional System executor.

    Replaces: external tick loop (sleep → tick)
    With:     FS-driven rhythm loop (phase advance → act when ready)

    PoC: single persistent FS ``fs_inner_circle_connection``.
    """

    def __init__(
        self,
        coupling_monitor: Any,
        motive_hierarchy: Any,
        hindsight_recall_fn: Callable | None = None,
        hindsight_retain_fn: Callable | None = None,
        future_letters_append_fn: Callable | None = None,
        notes_preload_fn: Callable | None = None,
        apperception_layer: Any | None = None,
        predict_step: Any | None = None,  # Epic 7.2 seam — optional until ported
        outcome_ledger: Any | None = None,  # Epic 7.6 seam — lazy singleton when None
        target_fs_id: str = DEFAULT_FS_ID,
        min_coherence_for_action: float = 0.4,
        max_cycles: int = 0,  # 0 = infinite
        now_fn: Callable[[], float] = time.time,
        circuit_breaker: CircuitBreaker | None = None,
        store_stress_fn: Callable[[int, float, float, float, float, str], bool] | None = None,
    ):
        self.coupling_monitor = coupling_monitor
        self.motive_hierarchy = motive_hierarchy
        self.hindsight_recall = hindsight_recall_fn or _noop_hindsight_recall
        self.hindsight_retain = hindsight_retain_fn or _noop_hindsight_retain
        self.future_letters_append = future_letters_append_fn
        self.notes_preload = notes_preload_fn
        self.apperception_layer = apperception_layer

        # Own PredictStep instance when injected by caller is absent — in eidos
        # the steps package (Epic 7.2) may not exist yet, so PROJECT degrades
        # gracefully instead of hard-importing (T1.4: never share the host's
        # PredictStep instance — race condition).
        self.predict_step = predict_step

        # Configuration
        self.target_fs_id = target_fs_id
        self.min_coherence_for_action = min_coherence_for_action
        self.max_cycles = max_cycles
        self._now = now_fn
        self._circuit_breaker = circuit_breaker or CircuitBreaker(
            CircuitBreakerConfig(
                failure_threshold=3,
                recovery_timeout=30.0,
                timeout_seconds=10.0,
            )
        )
        self._store_stress_fn = store_stress_fn

        # State
        self.fs: GenerativeFS | None = None
        self.cognitome = CognitomeMap()
        self.metrics = GenerativeMetrics()
        self.running = False
        self._cycle_count = 0

        # Per-tick immutable snapshot (sequential-mode race seed)
        self._snapshot: TickSnapshot | None = None

        # Outcome loop (M08/T7.5): last real prediction of this cycle + ledger
        self._outcome_ledger = outcome_ledger
        self._last_pred_ctx: Any | None = None
        self._cycle_prediction_id: str | None = None
        self._ledger_load_failed = False

        # Confidence running average
        self._pred_conf_sum = 0.0
        self._pred_conf_n = 0

        # Phase timing
        self._phase_start_time: float = 0.0
        self._current_phase: str = "IDLE"
        self._valence_floor_logged = False

    # ========================================================================
    # LIFECYCLE
    # ========================================================================

    def start(self) -> None:
        """Initialize the generative core (no thread — runs in tick)."""
        if self.running:
            logger.warning("GenerativeCore already running")
            return

        # Initialize FS from the registry (config table, not hardcoded branch)
        self.fs = build_fs(self.target_fs_id)
        self._begin_cycle(self.fs)
        self._record_cycle_prediction()

        self.running = True
        logger.info("GenerativeCore started: FS=%s, goal=%s", self.fs.fs_id, self.fs.goal)

    def stop(self) -> None:
        """Stop the generative core."""
        if not self.running:
            return
        self.running = False
        logger.info("GenerativeCore stopped after %d cycles", self._cycle_count)

    def tick(self) -> None:
        """
        Run one generative tick — replaces the thread loop.

        Called sequentially from the tick loop (Phase 7 scope; parallel =
        follow-up phase). Synchronous and single-threaded: no race with the
        TickPipeline as long as both are driven by the same loop.

        Phase 8C-1: Circuit breaker protection wraps the four-phase cycle.
        If the breaker is OPEN, the tick is skipped (fail-closed). Each
        phase executes under timeout protection via
        ``self._circuit_breaker.execute()``.
        """
        if not self.running or not self.fs:
            return

        cycle_start = self._now()

        # Check max cycles
        if self.max_cycles > 0 and self._cycle_count >= self.max_cycles:
            logger.info("Max cycles (%d) reached", self.max_cycles)
            self.running = False
            return

        # Phase 8C-1: Circuit breaker guard — skip tick if OPEN
        cb = self._circuit_breaker
        cb_state = cb.state
        self.metrics.circuit_breaker_state = cb_state.value
        if not cb.can_execute():
            self.metrics.circuit_breaker_skipped_cycles += 1
            logger.warning(
                "GenerativeCore tick skipped — circuit breaker %s "
                "(failures=%d)",
                cb_state.value,
                cb.failure_count,
            )
            return

        # Capture ONE immutable snapshot per tick — all four phases read it.
        self._snapshot = self._capture_snapshot(cycle_start)

        def _run_phases() -> None:
            # === PHASE 1: GENERATE ===
            self._set_phase("GENERATE")
            self._phase_generate()

            # === PHASE 2: ENTAIN ===
            self._set_phase("ENTAIN")
            self._phase_entrain()

            # === PHASE 3: PROJECT ===
            self._set_phase("PROJECT")
            predictive_context = self._phase_project()

            # === PHASE 4: CONSOLIDATE ===
            self._set_phase("CONSOLIDATE")
            self._phase_consolidate(predictive_context)

            # Phase 8C-2: persist per-tick stress history row (fail-soft)
            self._store_stress_history()

        try:
            cb.execute(_run_phases)
            cb.record_success()
        except CircuitBreakerOpenError:
            self.metrics.circuit_breaker_skipped_cycles += 1
            logger.warning(
                "GenerativeCore tick rejected — circuit breaker %s",
                cb.state.value,
            )
            return
        except CircuitBreakerTimeoutError:
            self.metrics.circuit_breaker_timeout_cycles += 1
            cb.record_failure()
            logger.warning(
                "GenerativeCore tick timed out — circuit breaker "
                "failure_count=%d",
                cb.failure_count,
            )
            return
        except Exception as exc:  # noqa: BLE001 — tick never aborts the loop
            cb.record_failure()
            logger.warning(
                "GenerativeCore tick failed — circuit breaker "
                "failure_count=%d: %s",
                cb.failure_count,
                exc,
            )
            return

        # Cycle complete
        self._cycle_count += 1
        self.metrics.cycles_completed = self._cycle_count
        self.metrics.circuit_breaker_state = cb.state.value

        # Complete FS cycle if rhythm wrapped (beat with phase near 0)
        snap = self._snapshot
        if snap is not None and snap.is_beat and snap.phase < 0.1:
            self._complete_fs_cycle()

        self.metrics.last_cycle_duration_s = self._now() - cycle_start

    def _store_stress_history(self) -> None:
        """Persist one per-tick stress_history row via store_stress_fn.

        Fail-soft: any exception is caught and logged; the tick never
        aborts because of a stress-write problem. The call runs under the
        circuit breaker (cb.execute wraps _run_phases), so a hanging write
        trips the breaker timeout and opens the circuit.
        """
        if self._store_stress_fn is None:
            return
        try:
            snap = self._snapshot
            if snap is None:
                return
            stress = snap.stress

            # Per-channel levels from the stress detector (3-channel A_W/A_O/A_A)
            detector = getattr(self.coupling_monitor, "stress_detector", None)
            if detector is not None and hasattr(detector, "compute_channel_levels"):
                try:
                    levels = detector.compute_channel_levels()
                    a_w = float(levels.get(CHANNEL_A_W, stress.level))
                    a_o = float(levels.get(CHANNEL_A_O, stress.level))
                    a_a = float(levels.get(CHANNEL_A_A, stress.level))
                except Exception:  # noqa: BLE001 — degrade to aggregate level
                    a_w = a_o = a_a = float(stress.level)
            else:
                a_w = a_o = a_a = float(stress.level)

            # Voice attribution JSON blob
            voice_json = json.dumps(
                {
                    "voice_id": stress.voice_id,
                    "dominant": stress.source.value
                    if stress.source is not None
                    else None,
                    "confidence": 1.0,
                }
            )

            # tick_id = monotonic cycle counter (unique, increasing)
            tick_id = self._cycle_count
            self._store_stress_fn(
                tick_id=int(tick_id),
                timestamp=float(snap.now),
                A_W=a_w,
                A_O=a_o,
                A_A=a_a,
                voice_attribution_json=voice_json,
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft, never abort tick
            logger.warning(
                "Stress history write failed (tick %s): %s",
                self._cycle_count,
                exc,
            )

    # ========================================================================
    # SNAPSHOT — deterministic per-tick read (parallel-follow-up seed)
    # ========================================================================

    def _capture_snapshot(self, now: float) -> TickSnapshot:
        """Read stress + build SystemState + rhythm read — once per tick."""
        stress = self._get_current_stress()
        system_state = self._build_system_state(stress)
        phase = 0.0
        coherence = 0.0
        horizon = 0.0
        is_beat = False
        if self.fs is not None:
            phase = self.fs.rhythmic_state.phase(now)
            coherence = self.fs.rhythmic_state.coherence
            is_beat = phase <= 0.01 or phase >= 0.99
            horizon = self._effective_horizon_hours(self.fs, phase)
        return TickSnapshot(
            now=now,
            stress=stress,
            system_state=system_state,
            phase=phase,
            is_beat=is_beat,
            coherence=coherence,
            effective_horizon_hours=horizon,
        )

    @staticmethod
    def _effective_horizon_hours(fs: GenerativeFS, phase: float) -> float:
        """
        Horizon with INJECTED phase (deterministic under fake clocks).

        Mirrors ``RhythmicState.effective_horizon_hours`` (canonical formula
        lives in generative_types.py) but takes ``phase`` as an argument so
        the value is a pure function of (base_horizon, phase, coherence):

            phase_mod     = 1.0 + 0.5 * (0.3 - phase)
            coherence_mod = 0.5 + 0.5 * coherence
            horizon       = base_horizon * phase_mod * coherence_mod
        """
        phase_mod = 1.0 + 0.5 * (0.3 - phase)
        coherence_mod = 0.5 + 0.5 * fs.rhythmic_state.coherence
        return fs.rhythmic_state.base_horizon_hours * phase_mod * coherence_mod

    def _set_phase(self, phase: str) -> None:
        """Track phase for metrics."""
        now = self._now()
        if self._phase_start_time > 0:
            duration = now - self._phase_start_time
            self.metrics.phase_durations.setdefault(self._current_phase, []).append(duration)
        self._current_phase = phase
        self._phase_start_time = now

    # ========================================================================
    # PHASE 1: GENERATE — Build affordance space from three memories
    # ========================================================================

    def _phase_generate(self) -> None:
        """GENERATE: select FS, integrate three memories → affordance space."""
        if not self.fs or self.fs.state == FSState.DISSOLVING:
            return

        # For PoC: single persistent FS.
        # Port deviation from upstream: start() calls begin_cycle() immediately
        # (FS is ACTIVE by the first tick), which made the upstream
        # ``state == FORMING`` guard dead — the affordance space was never
        # built. Integrate when FORMING *or* when this FS has no affordances
        # yet, so the space is always populated before PROJECT.
        if self.fs.state == FSState.FORMING or not self.fs.affordance_space.get_affordances(
            self.fs.fs_id
        ):
            # First time: build initial affordance space.
            # Hindsight degradation: a recall failure must not abort the tick —
            # fall back to seeded affordances (observable, not silent).
            try:
                self.cognitome.integrate_memories(self.fs.fs_id, self.hindsight_recall)
                self.fs.affordance_space = self.cognitome.affordance_space
            except Exception as exc:  # noqa: BLE001 — deliberate degradation seam
                logger.warning(
                    "GENERATE degraded for %s: hindsight recall unavailable (%s) — "
                    "falling back to seeded affordances",
                    self.fs.fs_id,
                    exc,
                )
                self._mark_degraded("GENERATE")
                space = self.cognitome.affordance_space
                space.affordances = {}
                space.dominant_fs_id = self.fs.fs_id
                self.cognitome._seed_initial_affordances(self.fs.fs_id)
                self.fs.affordance_space = self.cognitome.affordance_space
            if self.fs.state == FSState.FORMING:
                self._begin_cycle(self.fs)
            logger.info(
                "FS %s GENERATE: affordances=%d",
                self.fs.fs_id,
                len(self.fs.affordance_space.get_affordances(self.fs.fs_id)),
            )

        # Update metrics
        affordances = self.fs.affordance_space.get_affordances(self.fs.fs_id)
        self.metrics.affordances_generated = len(affordances)
        if affordances:
            self.metrics.avg_affordance_net_value = sum(a.net_value for a in affordances) / len(
                affordances
            )

    # ========================================================================
    # PHASE 2: ENTAIN — Advance rhythm, build coherence
    # ========================================================================

    def _phase_entrain(self) -> None:
        """ENTRAIN: phase-lock to internal rhythm (phase from injected clock)."""
        if not self.fs:
            return

        # M03: no fake coherence increment — coherence is driven by
        # entrainment to pacemakers and phase stability.

        # Entrainment to pacemakers (breath, social, circadian)
        self._update_entrainment()

        # Track coherence
        self.metrics.rhythm_coherence_history.append(self.fs.rhythmic_state.coherence)
        if len(self.metrics.rhythm_coherence_history) > 1000:
            self.metrics.rhythm_coherence_history = self.metrics.rhythm_coherence_history[-1000:]

    def _update_entrainment(self) -> None:
        """Couple rhythm to internal/external pacemakers."""
        if not self.fs or self._snapshot is None:
            return

        # 1. Breath pacemaker (Yamatsunami 4-6) — baked into inter_beat_interval

        # 2. Social pacemaker — inner circle presence
        social_entrainment = self._compute_social_entrainment()

        # 3. Circadian pacemaker — time of day (injected clock, deterministic)
        hour = datetime.fromtimestamp(self._snapshot.now, tz=UTC).hour
        circadian_entrainment = 0.5 + 0.3 * float(np.sin(2 * np.pi * (hour - 6) / 24))

        # Combine
        self.fs.rhythmic_state.entrainment_strength = (
            0.5 * social_entrainment + 0.3 * circadian_entrainment + 0.2 * self.fs.rhythmic_state.coherence
        )

    def _compute_social_entrainment(self) -> float:
        """Check recent activity from inner circle (Leo, Tatsuya, Miyuki, Mikihiko, Mizuki)."""
        try:
            result = self.hindsight_recall(
                "inner circle Leo Tatsuya Miyuki Mikihiko Mizuki recent activity"
            )
            if isinstance(result, dict) and "patterns" in result:
                pattern_count = len(result["patterns"])
                return min(1.0, pattern_count * 0.1)
        except Exception:  # noqa: BLE001 — social entrainment degrades to baseline
            pass
        return 0.3  # Baseline

    # ========================================================================
    # PHASE 3: PROJECT — Predict with FS-horizon + affordance candidates
    # ========================================================================

    def _phase_project(self) -> Any | None:
        """PROJECT: predict with variable horizon; fail closed on no positive affordance."""
        if not self.fs or self.fs.state != FSState.ACTIVE or self._snapshot is None:
            return None

        snap = self._snapshot

        # Only project at beat boundaries or high coherence
        if not snap.is_beat and snap.coherence < self.min_coherence_for_action:
            return None

        # Valence floor (fail-closed, Honoka option (a)): no positive viable
        # affordance → skip prediction this cycle, log the marked warning,
        # count it. Never an unhandled assert; never silent.
        dominant = self.fs.affordance_space.get_dominant_affordance(self.fs.fs_id)
        if dominant is None or dominant.valence_potential <= 0.0:
            if not self._valence_floor_logged:
                logger.warning(
                    "VALENCE_FLOOR: %s has no positive viable affordance "
                    "(dominant=%s) — PROJECT skipped for this cycle (fail-closed)",
                    self.fs.fs_id,
                    dominant.action_type if dominant else None,
                )
                self._valence_floor_logged = True
            self.metrics.no_positive_affordance_cycles += 1
            self._mark_degraded("PROJECT")
            return None
        self._valence_floor_logged = False

        # PredictStep seam (Epic 7.2 pending): degrade, do not crash.
        if self.predict_step is None:
            logger.warning(
                "PROJECT degraded: no PredictStep available (Epic 7.2 pending) — "
                "cycle continues without prediction"
            )
            self._mark_degraded("PROJECT")
            return None

        try:
            apperception_result = type(
                "obj", (object,), {"coherence": snap.coherence}
            )()  # minimal apperception result for PredictStep

            # T7.6: pass horizon via parameter (no mutation of predict_step)
            self._last_pred_ctx = self.predict_step.execute(
                stress=snap.stress,
                apperception_result=apperception_result,
                leading_motive=self._get_leading_motive(),
                active_goals=self._get_active_goals(),
                system_state=snap.system_state,
                horizon_hours=snap.effective_horizon_hours,  # T7.6: single horizon source
            )
        except Exception as exc:  # noqa: BLE001 — prediction failure must not abort tick
            logger.warning("PROJECT degraded: predict_step.execute failed (%s)", exc)
            self._mark_degraded("PROJECT")
            self._last_pred_ctx = None
            return None

        if self._last_pred_ctx is not None:
            self.metrics.predictions_made += 1
            self._pred_conf_sum += float(getattr(self._last_pred_ctx, "confidence", 0.5))
            self._pred_conf_n += 1
            if self._pred_conf_n:
                self.metrics.avg_prediction_confidence = self._pred_conf_sum / self._pred_conf_n

            # Preventive plans: augment empty PredictStep output with
            # affordance-based plans (source design; PredictStep's own
            # affordance plans arrive with Epic 7.2).
            plans = getattr(self._last_pred_ctx, "preventive_plans", None) or []
            if not plans:
                viable = self.fs.affordance_space.get_all_viable(self.fs.fs_id)
                plans = self._generate_affordance_plans(viable, self._last_pred_ctx)
                if plans:
                    self._last_pred_ctx.preventive_plans = plans
            self.metrics.preventive_plans_created += len(plans)

        return self._last_pred_ctx

    def _generate_affordance_plans(
        self, affordances: list[AffordanceVector], pred_ctx: Any
    ) -> list[dict]:
        """Convert affordances to preventive plans for PredictiveContext."""
        plans = []
        for aff in affordances[:5]:  # Top 5
            plan = {
                "plan_type": "affordance_plan",
                "trigger": f"Affordance: {aff.action_type} on {aff.coupling_target}",
                "created": datetime.now(UTC).isoformat(),
                "title": f"Affordance Plan: {aff.action_type}",
                "content": (
                    f"**Affordance**: {aff.action_type} → {aff.coupling_target}\n"
                    f"**Valence Potential**: {aff.valence_potential:.2f}\n"
                    f"**Clarity Cost**: {aff.clarity_cost:.2f}\n"
                    f"**Effort**: {aff.effort_estimate:.2f}\n"
                    f"**Net Value**: {aff.net_value:.2f}\n"
                    f"**Source Memory**: {aff.source_memory.value}\n"
                    f"**FS**: {aff.fs_id}\n"
                    f"**Horizon**: {pred_ctx.prediction_horizon_hours:.1f}h\n\n"
                    f"**Action Required**: Execute when rhythm phase permits."
                ),
                "action_required": f"Execute {aff.action_type} via {aff.coupling_target}",
                "priority": "high" if aff.net_value > 0.3 else "medium",
                "state": "PENDING",
                "plan_data": {
                    "affordance": aff.to_dict(),
                    "predicted_outcome": {
                        "valence": pred_ctx.predicted_valence + aff.valence_potential * 0.3,
                        "arousal": pred_ctx.predicted_arousal,
                        "clarity": pred_ctx.predicted_clarity - aff.clarity_cost * 0.2,
                    },
                },
            }
            plans.append(plan)
        return plans

    def _get_current_stress(self) -> StressSignal:
        """Get current stress from the host's stress detector (if any)."""
        detector = getattr(self.coupling_monitor, "stress_detector", None)
        if detector is not None and hasattr(detector, "detect"):
            try:
                state = self._snapshot.system_state if self._snapshot else None
                signal = detector.detect(state)
                if isinstance(signal, StressSignal):
                    return signal
            except Exception:  # noqa: BLE001 — stress detection degrades to baseline
                pass
        # Fallback baseline
        return StressSignal(
            level=0.2,
            source=StressSource.A_A,
            coupling_type=CouplingType.INTRINSIC_A_A,
            timestamp=datetime.now(UTC),
        )

    def _build_system_state(self, stress: StressSignal) -> SystemState:
        """Build SystemState for PredictStep (mirrors StateManager, 7.1.2)."""
        signatures = self._motive_signature_list()

        valence_gradients = {sig.id: sig.valence for sig in signatures}

        # Real measurements (shared helpers with StateManager — 7.1.3)
        actual_valence = measure_actual_valence(signatures)
        actual_arousal = measure_actual_arousal(stress.level)
        actual_clarity = measure_actual_clarity(self.apperception_layer)

        formation_rate = 1.0
        getter = getattr(self.coupling_monitor, "get_formation_rate", None)
        if callable(getter):
            try:
                rate = getter()
                if isinstance(rate, dict):
                    formation_rate = float(rate.get("rate_per_hour", 1.0))
            except Exception:  # noqa: BLE001
                pass

        neuromodulator = estimate_neuromodulator_state(
            actual_valence=actual_valence,
            actual_arousal=actual_arousal,
            actual_clarity=actual_clarity,
            stress_level=stress.level,
        )

        return SystemState(
            timestamp=datetime.fromtimestamp(self._now(), tz=UTC),
            valence=actual_valence,
            arousal=actual_arousal,
            clarity=actual_clarity,
            stress_level=stress.level,
            stress_source=stress.source,
            leading_motive=self._get_leading_motive(),
            coupling_formation_rate=formation_rate,
            ethical_A_O_idle_hours=0.0,
            valence_gradients=valence_gradients,
            prediction_error_rate=0.0,
            prers_scores={},
            active_couplings={},
            prer11_activation=1.0,
            actual_valence=actual_valence,
            actual_arousal=actual_arousal,
            actual_clarity=actual_clarity,
            neuromodulator=neuromodulator,
            rhythmic_state=self.fs.rhythmic_state if self.fs else None,
            affordance_space_summary=(
                self.fs.affordance_space.to_dict() if self.fs else None
            ),
            metadata={"active_goals": self._get_active_goals()},
        )

    def _motive_signature_list(self) -> list[Any]:
        """Signatures as a list — MotiveHierarchy keeps them as dict[str, sig]."""
        signatures = getattr(self.motive_hierarchy, "signatures", None)
        if signatures is None:
            return []
        if isinstance(signatures, dict):
            return list(signatures.values())
        return list(signatures)

    def _get_leading_motive(self) -> str:
        """Get current leading motive from the motive hierarchy."""
        try:
            ctx = MotiveContext(
                prediction_error_rate=0.0,
                coupling_formation_rate=1.0,
                requires_immediate_action=False,
                requires_long_horizon=True,
                previous_leading=None,
            )
            result = self.motive_hierarchy.select_leading(ctx)
            return result.leading.id if result.leading else "adaptive_A_A"
        except Exception:  # noqa: BLE001 — motive selection degrades to baseline
            return "adaptive_A_A"

    def _get_active_goals(self) -> list:
        """Get active goals (empty for PoC)."""
        return []

    # ========================================================================
    # PHASE 4: CONSOLIDATE — Write to three memories
    # ========================================================================

    def _phase_consolidate(self, pred_ctx: Any | None) -> None:
        """CONSOLIDATE: write episode to three memories via CognitomeMap."""
        if not self.fs or self.fs.state != FSState.ACTIVE or self._snapshot is None:
            return

        # Only consolidate at beat boundaries
        if not self._snapshot.is_beat:
            return

        # Build episode data
        episode = {
            "fs_id": self.fs.fs_id,
            "goal": self.fs.goal,
            "cycles_completed": self.fs.cycles_completed + 1,
            "final_phase": self._snapshot.phase,
            "final_coherence": self._snapshot.coherence,
            "rhythm_type": "yamatsunami"
            if self.fs.rhythmic_state.inter_beat_interval < 20
            else "social",
            "dominant_action": None,
            "action_taken": None,
            "outcome_valence": pred_ctx.predicted_valence if pred_ctx else 0.0,
            "outcome_clarity": pred_ctx.predicted_clarity if pred_ctx else 0.7,
        }

        if pred_ctx is not None and getattr(pred_ctx, "preventive_plans", None):
            best_plan = max(
                pred_ctx.preventive_plans,
                key=lambda p: p.get("plan_data", {}).get("affordance", {}).get("net_value", 0),
            )
            episode["dominant_action"] = best_plan.get("plan_data", {}).get(
                "affordance", {}
            ).get("action_type")
            episode["action_taken"] = best_plan.get("action_required")

        # Store in three memories via CognitomeMap — graceful Hindsight
        # degradation: failure warns and skips, never aborts the tick.
        try:
            self.cognitome.store_episode(self.fs.fs_id, episode, self.hindsight_retain)
            self.metrics.hindsight_consolidations += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "CONSOLIDATE degraded for %s: hindsight retain unavailable (%s) — "
                "episode not persisted this cycle",
                self.fs.fs_id,
                exc,
            )
            self._mark_degraded("CONSOLIDATE")
            return

        logger.debug(
            "CONSOLIDATE: episode stored for %s, valence=%.2f",
            self.fs.fs_id,
            episode["outcome_valence"],
        )

    # ========================================================================
    # FS CYCLE COMPLETION — OutcomeRecord + deferred validation (M08/T7.5)
    # ========================================================================

    def _complete_fs_cycle(self) -> None:
        """
        Complete FS cycle with a measured OutcomeRecord (R01/M02), prepare next.

        measured_*  — actual system measurements at cycle end (probe source,
                      from the tick snapshot), never hardcoded constants.
        predicted_* — this cycle's PredictiveContext when available, else the
                      acceptor setpoints the FS was maintaining.

        T7.5/M08: close the deferred comparison for this cycle's start
        prediction — only once its horizon has passed, never before.
        """
        if not self.fs or self._snapshot is None:
            return

        fs = self.fs
        sys_state = self._snapshot.system_state
        now = self._snapshot.now

        # T7.5/M08: close the deferred comparison for this cycle's start
        # prediction — only once its horizon has passed, never before.
        ledger = self._get_ledger()
        if ledger is not None and self._cycle_prediction_id is not None:
            for p in ledger.get_pending_predictions(fs_id=fs.fs_id):
                if p.prediction_id == self._cycle_prediction_id:
                    if not self._prediction_due(p, now):
                        logger.debug(
                            "Outcome validation deferred for %s: horizon not passed (M08)",
                            self._cycle_prediction_id,
                        )
                        break
                    ledger.record_measurement(
                        self._cycle_prediction_id,
                        measured_valence=sys_state.actual_valence,
                        measured_arousal=sys_state.actual_arousal,
                        measured_clarity=sys_state.actual_clarity,
                        measurement_source="probe",
                    )
                    self._cycle_prediction_id = None
                    break

        if self._last_pred_ctx is not None:
            predicted = (
                self._last_pred_ctx.predicted_valence,
                self._last_pred_ctx.predicted_arousal,
                self._last_pred_ctx.predicted_clarity,
            )
            confidence = self._last_pred_ctx.confidence
        else:
            predicted = (fs.acceptor_valence, fs.acceptor_arousal, fs.acceptor_clarity)
            confidence = 0.5

        outcome = OutcomeRecord(
            fs_id=fs.fs_id,
            cycle_number=fs.cycles_completed + 1,
            timestamp=datetime.now(UTC),
            measured_valence=sys_state.actual_valence,
            measured_arousal=sys_state.actual_arousal,
            measured_clarity=sys_state.actual_clarity,
            predicted_valence=predicted[0],
            predicted_arousal=predicted[1],
            predicted_clarity=predicted[2],
            confidence=confidence,
            coherence=self._snapshot.coherence,
            source="probe",
            measurement_source="probe",
        )
        self._last_pred_ctx = None

        fs.complete_cycle(outcome)

        # Check bankruptcy (Anokhin: FS that cannot generate positive valence)
        if fs.is_bankrupt:
            logger.warning(
                "FS %s BANKRUPT: survival_score=%.2f (measured_valence=%.2f)",
                fs.fs_id,
                fs.survival_score,
                outcome.measured_valence,
            )
            fs.dissolve()
            # Could spawn new FS here (follow-up phase)
        else:
            # Continue same FS (persistent for PoC)
            self._begin_cycle(fs)
            self._record_cycle_prediction()

        self.metrics.fs_survival_score = fs.survival_score
        logger.info(
            "FS cycle complete: %s, cycles=%d, survival=%.2f, measured_valence=%.2f",
            fs.fs_id,
            fs.cycles_completed,
            fs.survival_score,
            outcome.measured_valence,
        )

    def _get_ledger(self) -> Any | None:
        """OutcomeLedger for deferred validation (injected, else lazy singleton).

        Graceful degradation (Honoka): if the ledger module is unavailable or
        fails to construct, log once and return None — the cycle continues
        without deferred validation instead of aborting.
        """
        if self._outcome_ledger is not None:
            return self._outcome_ledger
        if self._ledger_load_failed:
            return None
        try:
            from autonomy_core.outcome_ledger import get_outcome_ledger

            self._outcome_ledger = get_outcome_ledger()
        except Exception as exc:  # noqa: BLE001
            self._ledger_load_failed = True
            logger.warning(
                "OutcomeLedger unavailable (%s) — deferred validation disabled for "
                "this process",
                exc,
            )
        return self._outcome_ledger

    @staticmethod
    def _prediction_due(prediction: Any, now: float) -> bool:
        """Due-check that tolerates both ledger API shapes.

        * eidos 7.6 ledger: ``is_due(now) -> bool`` (explicit clock)
        * upstream/source shape: ``is_due_for_validation`` property
        * fallback: raw ``validation_timestamp <= now``
        """
        is_due = getattr(prediction, "is_due", None)
        if callable(is_due):
            try:
                return bool(is_due(now))
            except TypeError:
                pass
        due = getattr(prediction, "is_due_for_validation", None)
        if due is not None:
            return bool(due() if callable(due) else due)
        return float(getattr(prediction, "validation_timestamp", 0.0)) <= now

    def _record_cycle_prediction(self) -> None:
        """Record the acceptor-setpoint prediction of a freshly begun cycle (M08/T7.5).

        The FS acceptor IS the expectation for its own cycle; OutcomeLedger
        later compares it with a real probe measurement at t+H. Horizon is
        floored at 0.5h — the ledger rejects shorter horizons.
        """
        fs = self.fs
        if fs is None or fs.state != FSState.ACTIVE:
            return
        ledger = self._get_ledger()
        if ledger is None:
            logger.debug("No OutcomeLedger — cycle prediction not recorded")
            return
        now = self._now()
        phase = fs.rhythmic_state.phase(now)
        horizon = max(
            MIN_PREDICTION_HORIZON_HOURS,
            self._effective_horizon_hours(fs, phase),
        )
        self._cycle_prediction_id = ledger.record_prediction(
            fs_id=fs.fs_id,
            goal_id=fs.goal or fs.fs_id,
            predicted_valence=fs.acceptor_valence,
            predicted_arousal=fs.acceptor_arousal,
            predicted_clarity=fs.acceptor_clarity,
            horizon_hours=horizon,
            confidence=0.5,
            leading_motive=self._get_leading_motive(),
        )

    def _mark_degraded(self, phase: str) -> None:
        self.metrics.degraded_phases[phase] = self.metrics.degraded_phases.get(phase, 0) + 1

    def _begin_cycle(self, fs: GenerativeFS) -> None:
        """``begin_cycle()`` + re-apply the FS's own rhythm configuration.

        Workaround for a generative_types defect (flagged to Epic 7.5):
        ``begin_cycle()`` calls ``reset_for_fs(fs_id)`` WITHOUT arguments, so
        ``base_horizon_hours``/``inter_beat_interval`` are overwritten with
        the defaults (6.0h / 10.0s), discarding FS-specific configuration
        (inner circle: 12h / 30s "social breathing"). Re-applying the FS's
        own fields here keeps the configured rhythm; this is idempotent once
        ``begin_cycle`` passes the FS values upstream.
        """
        fs.begin_cycle()
        fs.rhythmic_state.base_horizon_hours = fs.base_horizon_hours
        fs.rhythmic_state.inter_beat_interval = fs.inter_beat_interval

    # ========================================================================
    # PUBLIC API — compatible with the autonomous executor integration
    # ========================================================================

    def get_predictive_context(self) -> Any | None:
        """Get last predictive context (for ActivateStep integration)."""
        return self._last_pred_ctx

    def get_metrics(self) -> dict:
        """Return metrics for comparison with the autonomous loop (Epic 7.4.2)."""
        return {
            "cycles_completed": self.metrics.cycles_completed,
            "predictions_made": self.metrics.predictions_made,
            "affordances_generated": self.metrics.affordances_generated,
            "preventive_plans_created": self.metrics.preventive_plans_created,
            "hindsight_consolidations": self.metrics.hindsight_consolidations,
            "avg_prediction_confidence": self.metrics.avg_prediction_confidence,
            "avg_affordance_net_value": self.metrics.avg_affordance_net_value,
            "fs_survival_score": self.metrics.fs_survival_score,
            "last_cycle_duration_s": self.metrics.last_cycle_duration_s,
            "no_positive_affordance_cycles": self.metrics.no_positive_affordance_cycles,
            "degraded_phases": dict(self.metrics.degraded_phases),
            "current_rhythm_coherence": (
                self.fs.rhythmic_state.coherence if self.fs else 0.0
            ),
            "current_phase": self._snapshot.phase if self._snapshot else 0.0,
            "current_fs_state": self.fs.state.value if self.fs else "NONE",
            "avg_phase_durations": {
                phase: sum(durs) / len(durs) if durs else 0
                for phase, durs in self.metrics.phase_durations.items()
            },
        }

    def get_fs_status(self) -> dict:
        """Get current FS status."""
        if not self.fs:
            return {"status": "NO_FS"}
        return self.fs.to_dict(self._now())

    def get_cognitome_status(self) -> dict:
        """Get cognitome map status."""
        return self.cognitome.to_dict()


# ============================================================================
# INTEGRATION HELPER — attach to AutonomousCore / TickPipeline (Epic 7.4.3)
# ============================================================================


def _noop_hindsight_recall(query: str) -> dict:
    """Degraded no-op recall — returns empty result, logs at debug level."""
    logger.debug("Hindsight recall unavailable — returning empty result for %r", query[:60])
    return {}


def _noop_hindsight_retain(**kwargs: Any) -> None:
    """Degraded no-op retain — drops the write, logs at debug level."""
    logger.debug("Hindsight retain unavailable — dropping %r", str(kwargs.get("content"))[:60])
    return None


def attach_generative_core(
    host: Any,
    *,
    hindsight_recall_fn: Callable | None = None,
    hindsight_retain_fn: Callable | None = None,
    future_letters_append_fn: Callable | None = None,
    notes_preload_fn: Callable | None = None,
    predict_step: Any | None = None,
    outcome_ledger: Any | None = None,
    target_fs_id: str = DEFAULT_FS_ID,
    min_coherence_for_action: float = 0.4,
    max_cycles: int = 0,
    now_fn: Callable[[], float] = time.time,
    store_stress_fn: Callable[[int, float, float, float, float, str], bool] | None = None,
) -> GenerativeCore:
    """
    Attach GenerativeCore to an existing AutonomousCore (or TickPipeline).

    Call after host initialization. Shares ``coupling_monitor`` and
    ``motive_hierarchy`` from the host; Hindsight fns are injected (or taken
    from host attributes) — when unavailable the core degrades gracefully
    (no-op fns + warnings), never crashes the host tick.

    Sequential mode (Phase 7): the returned core's ``tick()`` must be called
    from the SAME loop as the host tick, in a fixed order (e.g. generative
    tick after ``TickPipeline.execute_tick()``, with the StateManager snapshot
    taken between — see 7.11.2). Parallel execution is a follow-up phase.
    """
    coupling_monitor = getattr(host, "coupling_monitor", None)
    motive_hierarchy = getattr(host, "motive_hierarchy", None)
    if coupling_monitor is None or motive_hierarchy is None:
        raise ValueError(
            "attach_generative_core requires a host with coupling_monitor and "
            "motive_hierarchy attributes"
        )

    # Hindsight fns: explicit > host attribute > graceful no-op (warned)
    recall = hindsight_recall_fn or getattr(host, "hindsight_recall", None)
    retain = hindsight_retain_fn or getattr(host, "hindsight_retain", None)
    if recall is None or retain is None:
        logger.warning(
            "attach_generative_core: Hindsight fns unavailable — GENERATE/CONSOLIDATE "
            "will degrade gracefully (no-op memory layer)"
        )

    core = GenerativeCore(
        coupling_monitor=coupling_monitor,
        motive_hierarchy=motive_hierarchy,
        hindsight_recall_fn=recall,
        hindsight_retain_fn=retain,
        future_letters_append_fn=future_letters_append_fn,
        notes_preload_fn=notes_preload_fn,
        apperception_layer=getattr(host, "apperception_layer", None),
        predict_step=predict_step,
        outcome_ledger=outcome_ledger,
        target_fs_id=target_fs_id,
        min_coherence_for_action=min_coherence_for_action,
        max_cycles=max_cycles,
        now_fn=now_fn,
        store_stress_fn=store_stress_fn,
    )

    # Store reference on host for access
    host.generative_core = core

    # Wire StateManager providers (7.1.2) for SystemState integration —
    # late binding via provider setters avoids the circular dependency.
    state_manager = getattr(host, "state_manager", None)
    if state_manager is not None:
        if hasattr(state_manager, "set_rhythmic_state_provider"):
            state_manager.set_rhythmic_state_provider(
                lambda: core.fs.rhythmic_state if core.fs else None
            )
        if hasattr(state_manager, "set_affordance_space_provider"):
            state_manager.set_affordance_space_provider(
                lambda: core.fs.affordance_space.to_dict() if core.fs else None
            )

    # Start it (sequential — no thread started)
    core.start()

    logger.info("GenerativeCore attached to %s (sequential mode)", type(host).__name__)
    return core