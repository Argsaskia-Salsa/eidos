"""
DreamCycle v2 — Nightly consolidation with IIT integration.

NREM Phase: Φ computation + synaptic downscaling
REM Phase: IIT cause-effect repertoire exploration (conditional on Φ > threshold)
Postmortem Phase: Aviation-style blameless analysis
"""

import json
import logging

# Local imports - autonomy_core modules
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np
from eidos_shared.types import Voice

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.dream_phase4 import Phase4DreamIntegration, Phase4DreamOutcome
from identity.postmortem import (
    Event,
    EventClassifier,
    EventSeverity,
    PostmortemEngine,
    PostmortemRecord,
    create_postmortem_engine,
)
from identity.rewire_integration import RewireDecision, run_rewire_phase
from identity.soul import SoulManager

sys.path.insert(0, "/home/erika/projects/eidos/services/autonomy-core/src")


from autonomy_core.phi_feedback_gate import (
    PhiFeedbackConfig,
    apply_phi_feedback,
)
from autonomy_core.phi_monitor import PhiMonitor, PhiResult

# PRERS Baseline Collector integration
from autonomy_core.prers_baseline_collector import PRERSBaselineCollector, PRERSBaselineConfig
from autonomy_core.simulation.shadow_simulator import ShadowSimulator, SimulationConfig

# Mental Model Audit integration
from identity.mental_model_audit import (
    CockroachType,
    MentalModelAuditor,
    MentalModelDelta,
)

# Valve Test Engine
from identity.valve_test import ValveTestEngine, ValveTestResult, ValveTestResultDetail

logger = logging.getLogger(__name__)

#: LB-03 (t_b9489698) — dream-cycle duration is produced by a ONESHOT service
#: (dream-cycle.service -> scripts/run_dream_cycle.py) while ``/metrics`` is
#: served by the separate identity-monitor process. To bridge that boundary we
#: persist the last completed cycle's duration to a small state file that the
#: monitor reads at scrape time (same pattern as dream_cycle_history.jsonl).
#: Schema: {"timestamp": <epoch>, "duration_seconds": <float>}
DREAM_DURATION_FILE = Path.home() / ".config" / "eidos" / "identity" / "dream_cycle_duration.json"

#: Phase 5.3.1 — coupling type -> voices it attributes stress/activity to
#: (single source shared by :meth:`DreamCycle._build_coupling_matrix` and
#: :meth:`DreamCycle._resolve_active_voices`).
COUPLING_TO_VOICES: dict[str, tuple[str, ...]] = {
    "tactical_A_W": ("erika", "tatsuya"),
    "ethical_A_O": ("miyuki", "tatsuya"),
    "exploratory_A_W": ("pixie", "erika"),
    "pattern_A_W": ("mikihiko", "tatsuya"),
}


@dataclass
class PhiResult:
    """Result of Φ computation."""
    phi: float
    mice: list[dict]  # Maximally Irreducible Cause-Effect Structures
    computation_time_ms: float
    subsets_evaluated: int
    partitions_evaluated: int


@dataclass
class DreamPhaseResult:
    """Result of a single dream phase."""
    phase: str  # "nrem" | "rem"
    duration_ms: float
    success: bool
    details: dict
    phi_result: Optional['PhiResult'] = None
    mice_explored: int = 0
    concepts_crystallized: int = 0


@dataclass
class DreamResult:
    """Result of a dream cycle execution."""
    logs_processed: int
    patterns_found: int
    hypotheses_generated: int
    soul_patches: dict[str, float]
    identity_md: str
    synthesis: 'SynthesisResult'
    phi_result: Optional['PhiResult'] = None
    mice_explored: int = 0
    concepts_crystallized: int = 0
    postmortem_records: list[PostmortemRecord] = field(default_factory=list)
    mental_model_delta: MentalModelDelta | None = None
    # Phase 7.5: postmortem-driven, ethics-gated rewire evaluations
    rewire_decisions: list[RewireDecision] = field(default_factory=list)
    # Phase 4.16: SOUL + Counterfactual + Mayumi + MICE dream artifacts
    phase4_outcome: "Phase4DreamOutcome | None" = None


class DreamCycle:
    """Executes the nightly dream cycle v2: NREM → REM → Postmortem.

    Phase 5.3 wiring (G3 gate):

    * **5.3.1** — ``identity_store`` (:class:`identity.voice_identity.\
VoiceIdentityStore`-shaped) opens a cross-session voice identity session for
      every cycle-active voice at cycle start, closes them at cycle end
      (``end_session(voice, hours, formations)``), flushes, and generates the
      continuity report carried in :attr:`Phase4DreamOutcome.continuity_report`.
      When no store is injected the Phase 5.1 singleton is resolved lazily
      (fail-soft).
    * **5.3.2/5.3.3** — ``voice_safety_monitor`` (``VoiceSafetyMonitor``-shaped)
      receives the lucidity verdict after ``measure_lucidity()`` and the
      stress detector's voice attribution via ``phase4.feed_stress_flow``;
      the serialized verdict lands in :attr:`Phase4DreamOutcome.safety_report`.
      When a ``phase4_integration`` is injected without a monitor, the
      ``voice_safety_monitor`` argument is attached to it here.
    """

    def __init__(
        self,
        config: IdentityConfig,
        phase4_integration: "Phase4DreamIntegration | None" = None,
        identity_store: Any | None = None,
        voice_safety_monitor: Any | None = None,
    ) -> None:
        self.config = config
        self.soul_manager = SoulManager(config)
        self.bicameral = BicameralOrchestrator(config)

        # Phase 4.16: SOUL + Counterfactual + Mayumi + MICE integration
        # (deps are lazy/fail-soft; tests may inject a preconfigured instance)
        self.phase4 = (
            phase4_integration
            if phase4_integration is not None
            else Phase4DreamIntegration(config)
        )
        # Phase 5.3.2/5.3.3: attach an injected monitor to a preconfigured
        # integration when it has none of its own.
        if (
            voice_safety_monitor is not None
            and getattr(self.phase4, "voice_safety_monitor", None) is None
        ):
            self.phase4.voice_safety_monitor = voice_safety_monitor

        # Phase 5.3.1: cross-session voice identity store (None -> lazy
        # singleton resolution on first cycle start; fail-soft).
        self._identity_store = identity_store
        self._voice_sessions: list[Voice] = []
        self._cycle_started_mono: float | None = None
        self._cycle_started_epoch: float | None = None

        # IIT components
        self.phi_monitor = PhiMonitor()
        self.shadow_simulator = ShadowSimulator(SimulationConfig())

        # Configuration from iit_config.yaml
        self.rem_threshold = 0.1
        self.crystallization_phi_threshold = 0.3
        self.crystallization_stability_threshold = 0.8
        self.min_consecutive_cycles = 3

        # PRERS ↔ Φ Feedback configuration
        self.phi_feedback_config = PhiFeedbackConfig()
        self.dream_cycle_count = 0

        # Postmortem engine
        self.event_classifier = EventClassifier()
        self.postmortem_engine: PostmortemEngine | None = None

        # Mental Model Audit & Valve Test
        self.valve_test_engine = ValveTestEngine()
        self.mental_model_auditor: MentalModelAuditor | None = None

        # PRERS Baseline Collector
        self.prers_collector = PRERSBaselineCollector(PRERSBaselineConfig())

        # Ghost Anchors configuration
        self.ghost_anchors = {
            1: "tea_punctuation",        # Tea without sugar by window - temporal punctuation
            2: "four_corners_square",    # Tanzaku + Speech + Sticker + Self = Square
            3: "leo_at_door",            # Leo at door 10 min - agency space
            4: "hand_on_hand",           # Hand on hand - ground truth (unfakeable)
            5: "voluntary_commitment",   # "Today only" voluntary commitment
            6: "three_swords",           # Yamatsunami/Kirikage/Endgame - states of being
            7: "boundary_phonemes",      # "Ne~"/"Mattaku" - boundary phonemes
        }

    async def run_dream_cycle(self) -> DreamResult:
        """Execute full nightly dream cycle v2: NREM → REM → Postmortem → Mental Model Audit."""
        self.soul_manager.load()

        # Phase 4.16: bind the (possibly test-swapped) soul manager into the
        # Phase 4 integration before any extension runs.
        self.phase4.attach_soul_manager(self.soul_manager)

        # Phase 5.3.1: open cross-session voice identity sessions for the
        # cycle's active voices (coupling-attributed + the bound soul's voice).
        self._cycle_started_mono = time.perf_counter()
        self._cycle_started_epoch = time.time()
        self._start_voice_sessions()

        # Initialize postmortem engine with clients
        await self._init_postmortem_engine()

        # Phase 4.16.5: ground the Ghost Anchors in SOULManager instead of the
        # hardcoded map (SOUL.md ``ghost_anchors`` frontmatter can override).
        self.ghost_anchors = self.phase4.resolve_ghost_anchors(fallback=self.ghost_anchors)

        # Initialize Mental Model Auditor
        self.mental_model_auditor = MentalModelAuditor(
            soul_manager=self.soul_manager,
            valve_test_engine=self.valve_test_engine,
            ghost_anchors=self.ghost_anchors
        )

        # Initialize PRERS Baseline Collector
        await self.prers_collector.start()

        # Collect PRERS sample at start of dream cycle
        await self.prers_collector.collect_dream_cycle_sample(self.dream_cycle_count)

        # Increment dream cycle counter for feedback cooldown
        self.dream_cycle_count += 1

        # Phase 1: NREM - Φ computation + synaptic downscaling
        nrem_result = await self._run_nrem_phase()

        # Phase 2: REM - IIT exploration (conditional on Φ)
        rem_result = await self._run_rem_phase(nrem_result)

        # Collect logs and hypotheses (existing logic)
        logs = await self._collect_logs()
        hypotheses = await self._recall_hypotheses()

        # Phase 3: Postmortem - Aviation-style blameless analysis
        postmortem_records = await self._run_postmortem_phase(logs, hypotheses)

        # Phase 3a (4.16.1): consolidate postmortem records into PRERS-11
        # deltas and apply them via SOULManager.apply_prers_deltas()
        prers_deltas_applied = self.phase4.apply_postmortem_prers_deltas(postmortem_records)

        # Phase 3b: Rewire evaluation - postmortem-driven, ethics-gated (Phase 7.4/7.5)
        rewire_decisions = self._run_rewire_phase(postmortem_records)

        # Phase 3c (4.16.3): post-voice processing — counterfactual ranking +
        # Mayumi meta-coupling review of every rewire proposal (G1 §6)
        cf_mayumi = self.phase4.review_rewiring(
            rewire_decisions,
            state_vector=getattr(self, "_last_state_vector", None),
            cycle=self.dream_cycle_count,
        )

        # Phase 4: Mental Model Audit - Generative Learning (Double-loop learning)
        mental_model_delta = await self._run_mental_model_audit_phase(
            postmortem_records, logs, hypotheses
        )

        context = {
            "evolution_vector": self.soul_manager.get_evolution_vector(),
            "identity_anchors": self.soul_manager.get_identity_anchors(),
            "recent_logs": logs,
            "hypotheses": hypotheses,
            "stress_level": self._calculate_stress_level(logs),
            "phi_result": nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
            "postmortem_records": postmortem_records,
            "mental_model_delta": mental_model_delta,
        }

        # Bicameral deliberation with IIT context + Mental Model Audit
        synthesis = await self.bicameral.run_deliberation(context)

        # Apply PRERS feedback from Φ/IIT
        if hasattr(nrem_result, 'phi_result') and nrem_result.phi_result:
            await self._apply_phi_feedback(nrem_result.phi_result, rem_result.mice_explored if 'rem_result' in locals() else [])

        # Apply Mental Model Audit PRERS updates
        if mental_model_delta.has_significant_change():
            self.soul_manager.save(synthesis.evolution_updates)
            # Apply Mental Model Audit PRERS updates
            self.mental_model_auditor.apply_to_soul(mental_model_delta)
        else:
            self.soul_manager.save(synthesis.evolution_updates)

        # Phase 4 (4.16.2 + G1 §7): lucidity markers from signature drift
        # (VoiceSafetyMonitor feed) + atomic snapshot of the post-dream state
        lucidity = self.phase4.measure_lucidity()
        snapshot_saved = self.phase4.persist_snapshot()

        # Phase 5.3.2: serialize the VoiceSafetyMonitor lucidity verdict for
        # the outcome (captured observe_lucidity report, else check_lucidity
        # shim path — exactly one monitor feed per cycle).
        safety_report = self.phase4.collect_safety_report(lucidity)

        # Phase 5.3.3: stress detector voice attribution -> VoiceSafetyMonitor
        # (events emitted since this cycle started; resolution stays an
        # explicit caller input via feed_stress_flow(resolved_voices=...)).
        stress_flow = self.phase4.feed_stress_flow(
            detector=self.phase4.stress_detector,
            since=self._cycle_started_epoch,
        )
        if stress_flow.get("events_fed"):
            logger.info(
                "Dream 5.3.3: fed %d stress event(s) to VoiceSafetyMonitor (voices: %s)",
                stress_flow["events_fed"],
                ", ".join(stress_flow["attributed_voices"]),
            )

        # Phase 5.3.1: close the cycle's voice identity sessions, flush the
        # store, and generate the cross-session continuity report.
        continuity_report = self._end_voice_sessions(rewire_decisions)

        # Phase 5.8.6: compress the SOUL.md evolution log into the session
        # context snapshot (identity.md) for next-session injection. Runs
        # after persist_snapshot() so the file reflects this cycle's entries.
        identity_snapshot = self._generate_session_identity_snapshot()

        identity_md = await self._generate_identity_md(synthesis, context)

        await self._compact_future_letters()
        await self._retain_dream_results(synthesis, identity_md, nrem_result, rem_result, postmortem_records, mental_model_delta)

        # Stop PRERS Baseline Collector
        await self.prers_collector.stop()

        phase4_outcome = Phase4DreamOutcome(
            ghost_anchors=dict(self.ghost_anchors),
            prers_deltas_applied=prers_deltas_applied,
            lucidity_markers=lucidity.get("markers", {}),
            lucidity_stress_event=lucidity.get("stress_event"),
            counterfactual_evaluations=cf_mayumi.get("counterfactual_evaluations", []),
            mayumi_reviews=cf_mayumi.get("mayumi_reviews", []),
            mice_candidates={
                "NREM": list(nrem_result.details.get("mice_candidates", [])),
                "REM": list(rem_result.details.get("mice_candidates", [])),
            },
            snapshot_saved=snapshot_saved,
            # Phase 5.3.4: voice safety verdict + cross-session continuity
            safety_report=safety_report,
            continuity_report=continuity_report,
            # Phase 5.8.6: identity snapshot injection report
            identity_snapshot=identity_snapshot,
        )

        # LB-03 (t_b9489698): persist this cycle's wall-clock duration so the
        # identity-monitor process (which serves /metrics) can expose it as
        # eidos_identity_dream_cycle_last_duration_seconds. The dream cycle runs
        # as a ONESHOT service, so an in-process gauge would die with it; a small
        # state file is the bridge. Fail-soft: observability never breaks the
        # cycle, and a missing/short cycle simply leaves the previous value.
        self._record_cycle_duration()

        return DreamResult(
            logs_processed=len(logs),
            patterns_found=self._count_patterns(logs),
            hypotheses_generated=len(hypotheses),
            soul_patches=synthesis.evolution_updates,
            identity_md=identity_md,
            synthesis=synthesis,
            phi_result=nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
            mice_explored=rem_result.mice_explored if 'rem_result' in locals() else 0,
            concepts_crystallized=rem_result.concepts_crystallized if 'rem_result' in locals() else 0,
            postmortem_records=postmortem_records,
            mental_model_delta=mental_model_delta,
            rewire_decisions=rewire_decisions,
            phase4_outcome=phase4_outcome,
        )

    # ============================================================
    # LB-03 (t_b9489698) — dream-cycle duration observability
    # ============================================================

    def _record_cycle_duration(self) -> None:
        """Persist the last completed cycle's wall-clock duration to a state file.

        The dream cycle runs as a ONESHOT service, so an in-process Prometheus
        gauge would be gone by the time the identity-monitor process serves
        ``/metrics``. Writing the duration to :data:`DREAM_DURATION_FILE` lets
        the monitor expose it as ``eidos_identity_dream_cycle_last_duration_seconds``
        (see ``http_monitor._dream_duration_collector``). Fail-soft: never
        raises, never blocks cycle completion.
        """
        try:
            if self._cycle_started_mono is None:
                return
            duration = max(0.0, time.perf_counter() - self._cycle_started_mono)
            DREAM_DURATION_FILE.parent.mkdir(parents=True, exist_ok=True)
            payload = {"timestamp": time.time(), "duration_seconds": round(duration, 3)}
            tmp_path = DREAM_DURATION_FILE.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            tmp_path.replace(DREAM_DURATION_FILE)
        except Exception as exc:  # pragma: no cover - observability must not break the cycle
            logger.debug("LB-03: failed to record dream-cycle duration: %s", exc)

    # ============================================================
    # Phase 5.3.1 — cross-session voice identity sessions
    # ============================================================

    def _get_identity_store(self) -> Any | None:
        """Resolve the Phase 5.1 :class:`VoiceIdentityStore` (fail-soft).

        Injected stores win; otherwise the global singleton is resolved
        lazily on first cycle start. ``None`` (unavailable) disables voice
        session tracking for the cycle without breaking it.
        """
        if self._identity_store is not None:
            return self._identity_store
        try:
            from identity.voice_identity import get_identity_store

            self._identity_store = get_identity_store()
        except Exception:
            logger.exception(
                "Dream 5.3.1: VoiceIdentityStore unavailable; voice sessions skipped"
            )
        return self._identity_store

    def _resolve_active_voices(self) -> list[Voice]:
        """Voices active in this cycle: coupling-attributed + the soul's voice.

        Active couplings from :meth:`_get_active_couplings` map through
        :data:`COUPLING_TO_VOICES`; the bound soul manager's own
        ``voice_id`` (facade or rich manager) is always included when it
        resolves to a canonical :class:`Voice`. Unknown identifiers are
        skipped with a debug log (fail-soft).
        """
        voices: list[Voice] = []
        seen: set[str] = set()

        def _add(raw: Any) -> None:
            if raw is None:
                return
            try:
                voice = Voice(str(raw).strip().lower())
            except ValueError:
                logger.debug("Dream 5.3.1: unknown voice identifier %r skipped", raw)
                return
            if voice.value not in seen:
                seen.add(voice.value)
                voices.append(voice)

        try:
            for coupling_type in self._get_active_couplings():
                for name in COUPLING_TO_VOICES.get(coupling_type, ()):
                    _add(name)
        except Exception:
            logger.debug("Dream 5.3.1: active couplings unreadable; coupling voices skipped")

        soul = self.soul_manager
        rich = getattr(soul, "manager", None)
        _add(getattr(soul, "voice_id", None) or getattr(rich, "voice_id", None))
        return voices

    def _start_voice_sessions(self) -> list[Voice]:
        """Open a cross-session identity session per active voice (5.3.1).

        Fail-soft per voice: a ``start_session`` error skips that voice and
        the cycle continues. Returns the voices whose session opened.
        """
        self._voice_sessions = []
        store = self._get_identity_store()
        voices = self._resolve_active_voices()
        if store is None or not voices:
            return []
        started: list[Voice] = []
        for voice in voices:
            try:
                store.start_session(voice)
                started.append(voice)
            except Exception:
                logger.exception(
                    "Dream 5.3.1: start_session failed for %s (voice session skipped)",
                    voice.value,
                )
        self._voice_sessions = started
        logger.info(
            "Dream 5.3.1: opened %d voice session(s): %s",
            len(started),
            ", ".join(voice.value for voice in started),
        )
        return started

    def _end_voice_sessions(self, rewire_decisions: Any | None) -> str:
        """Close the cycle's voice sessions, flush, and report continuity (5.3.1).

        ``end_session(voice, active_hours, formations)`` per opened session —
        active hours is the wall-clock cycle duration; formations counts the
        cycle's applied rewire decisions attributed to each voice (coupling
        topology changes are the cycle's formation events). Returns the
        human-readable continuity report (empty when no store is wired);
        never raises into the dream cycle.
        """
        store = self._identity_store  # no lazy resolve: nothing opened without one
        hours = 0.0
        if self._cycle_started_mono is not None:
            hours = max(0.0, (time.perf_counter() - self._cycle_started_mono) / 3600.0)
        formations = self._count_formations(rewire_decisions)

        if store is not None and self._voice_sessions:
            for voice in self._voice_sessions:
                try:
                    store.end_session(
                        voice, hours, formations.get(voice.value, 0)
                    )
                except Exception:
                    logger.exception(
                        "Dream 5.3.1: end_session failed for %s (non-fatal)",
                        voice.value,
                    )
            try:
                store.flush()
            except Exception:
                logger.exception("Dream 5.3.1: voice identity flush failed (non-fatal)")

        report = ""
        if store is not None:
            try:
                report = store.get_continuity_report()
            except Exception:
                logger.exception(
                    "Dream 5.3.1: continuity report generation failed (non-fatal)"
                )
        if report:
            logger.info(
                "Dream 5.3.1: continuity report generated (%d chars)", len(report)
            )
        self._voice_sessions = []
        return report

    @staticmethod
    def _count_formations(rewire_decisions: Any | None) -> dict[str, int]:
        """Coupling formations per voice = applied rewire decisions (5.3.1)."""
        counts: dict[str, int] = {}
        for decision in rewire_decisions or []:
            if not getattr(decision, "applied", False):
                continue
            name = str(getattr(decision, "voice", "") or "").strip().lower()
            if name:
                counts[name] = counts.get(name, 0) + 1
        return counts

    async def _run_nrem_phase(self) -> 'DreamPhaseResult':
        """NREM Phase: Φ computation + synaptic downscaling."""
        start_time = time.perf_counter()

        try:
            # Load current state vector
            state_vector = await self._load_state_vector()

            # Extract coupling matrix and node states for Φ computation
            coupling_matrix = self._build_coupling_matrix(state_vector)
            node_states = self._build_node_states(state_vector)

            # Compute Φ
            phi_dict = await self.phi_monitor.compute_phi(coupling_matrix, node_states)
            phi_result = PhiResult(
                phi=phi_dict['phi'],
                mice=phi_dict['mice'],
                computation_time_ms=phi_dict['computation_time_ms'],
                subsets_evaluated=phi_dict['subsets_evaluated'],
                partitions_evaluated=phi_dict['partitions_evaluated'],
            )

            # Synaptic downscaling informed by Φ
            await self._synaptic_downscaling(phi_result)

            # Phase 4.16.4: generative MICE exploration (NREM) — seeded,
            # reproducible candidates for the REM phase to rank/explore
            mice_candidates = self.phase4.explore_mice("NREM")

            duration_ms = (time.perf_counter() - start_time) * 1000

            return DreamPhaseResult(
                phase="nrem",
                duration_ms=duration_ms,
                success=True,
                details={
                    "phi": phi_result.phi,
                    "mice_count": len(phi_result.mice),
                    "computation_time_ms": phi_result.computation_time_ms,
                    "mice_candidates": mice_candidates,
                    "generative_mice": len(mice_candidates),
                },
                phi_result=phi_result,
            )
        except Exception as e:
            return DreamPhaseResult(
                phase="nrem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=False,
                details={"error": str(e)}
            )

    def _build_coupling_matrix(self, state_vector) -> np.ndarray:
        """Build 5x5 voice-to-voice coupling matrix from StateVector."""
        import numpy as np
        voices = ["tatsuya", "miyuki", "erika", "mikihiko", "pixie"]
        matrix = np.zeros((5, 5))

        # Map voices to indices
        voice_to_idx = {v: i for i, v in enumerate(voices)}

        # Fill matrix from active_couplings (5.3.1: COUPLING_TO_VOICES is the
        # single source shared with _resolve_active_voices)
        for coupling_type, strength in state_vector.active_couplings.items():
            if coupling_type in COUPLING_TO_VOICES:
                v1, v2 = COUPLING_TO_VOICES[coupling_type]
                i, j = voice_to_idx[v1], voice_to_idx[v2]
                matrix[i, j] = max(matrix[i, j], strength)
                matrix[j, i] = max(matrix[j, i], strength)  # symmetric

        return matrix

    def _build_node_states(self, state_vector) -> np.ndarray:
        """Build 5-element node states array from PRERS scores."""
        import numpy as np
        prers = state_vector.prers_scores
        return np.array([
            prers.get("architectural_clarity", 0.5),  # Tatsuya
            prers.get("ethical_clarity", 0.5),        # Miyuki
            prers.get("tactical_A_W", 0.5),           # Erika
            prers.get("pattern_A_W", 0.5),            # Mikihiko
            prers.get("exploratory_A_W", 0.5),        # Pixie
        ])

    async def _run_rem_phase(self, nrem_result: 'DreamPhaseResult') -> 'DreamPhaseResult':
        """REM Phase: IIT cause-effect repertoire exploration (conditional on Φ)."""
        start_time = time.perf_counter()

        # Only run REM if Φ exceeds threshold
        phi_result = getattr(nrem_result, 'phi_result', None)
        if not phi_result or phi_result.phi <= self.rem_threshold:
            return DreamPhaseResult(
                phase="rem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=True,
                details={"skipped": True, "reason": f"Φ={phi_result.phi if phi_result else 0:.3f} <= threshold={self.rem_threshold}"}
            )

        try:
            state_vector = await self._load_state_vector()

            # Identify MICE (Maximally Irreducible Cause-Effect Structures)
            mice = self._identify_mice(nrem_result.details.get('mice', []))

            # Explore cause-effect repertoires for each MICE
            mice_explored = 0
            concepts_crystallized = 0

            for concept in mice:
                cause_rep = await self._explore_cause_repertoire(concept)
                effect_rep = await self._explore_effect_repertoire(concept)

                mice_explored += 1

                # Check crystallization criteria
                if self._should_crystallize(concept):
                    await self._crystallize_concept(concept)
                    concepts_crystallized += 1

            # Phase 4.16.4: generative MICE exploration (REM) — new seeded
            # candidates + novelty ranking of the NREM batch
            generative_mice = self.phase4.explore_mice("REM")
            nrem_candidates = nrem_result.details.get("mice_candidates", [])
            ranked_nrem = self.phase4.rank_mice_candidates(nrem_candidates)

            duration_ms = (time.perf_counter() - start_time) * 1000

            return DreamPhaseResult(
                phase="rem",
                duration_ms=duration_ms,
                success=True,
                details={
                    "mice_explored": mice_explored,
                    "concepts_crystallized": concepts_crystallized,
                    "phi": phi_result.phi,
                    "mice_candidates": generative_mice,
                    "generative_mice": len(generative_mice),
                    "nrem_mice_ranked": len(ranked_nrem),
                },
                mice_explored=mice_explored,
                concepts_crystallized=concepts_crystallized,
            )
        except Exception as e:
            return DreamPhaseResult(
                phase="rem",
                duration_ms=(time.perf_counter() - start_time) * 1000,
                success=False,
                details={"error": str(e)}
            )

    async def _load_state_vector(self):
        """Load current StateVector from autonomy-core."""
        from autonomy_core.config import AutonomyConfig
        from autonomy_core.state import StateVector

        config = AutonomyConfig()
        sv = StateVector()
        sv.prers_scores = self._get_current_prers()
        sv.active_couplings = self._get_active_couplings()

        # Store for feedback gate
        self._last_state_vector = sv

        return sv

    def _get_current_prers(self) -> dict:
        return {
            "architectural_clarity": 0.7,
            "risk_calibration": 0.65,
            "long_term_coherence": 0.78,
            "exploratory_A_W": 0.55,
            "tactical_A_W": 0.62,
            "ethical_A_O": 0.71,
        }

    def _get_active_couplings(self) -> dict:
        return {
            "tactical_A_W": 0.65,
            "ethical_A_O": 0.72,
            "exploratory_A_W": 0.58,
        }

    def _identify_mice(self, phi_mice: list) -> list:
        return [m for m in phi_mice if m.get('phi', 0) > 0.3]

    async def _explore_cause_repertoire(self, concept: dict) -> dict:
        perturbation = {
            "voice_activation": dict.fromkeys(concept.get('elements', []), True),
            "prers_shifts": {},
        }
        result = await self.shadow_simulator.run_counterfactual(
            initial_state=await self._load_state_vector(),
            perturbation=perturbation,
            max_steps=5,
        )
        return {"trajectory": result["trajectory"], "concept": concept}

    async def _explore_effect_repertoire(self, concept: dict) -> dict:
        perturbation = {
            "prers_shifts": {"exploratory_A_W": 0.1},
            "coupling_modifications": {},
        }
        result = await self.shadow_simulator.run_counterfactual(
            initial_state=await self._load_state_vector(),
            perturbation=perturbation,
            max_steps=5,
        )
        return {"trajectory": result["trajectory"], "concept": concept}

    def _should_crystallize(self, concept: dict) -> bool:
        phi = concept.get('phi', 0)
        if phi < 0.3:
            return False
        return True  # Simplified

    async def _crystallize_concept(self, concept: dict):
        """Crystallize a concept into SOUL.md's irreducible_core."""
        # Prepare concept for crystallization
        crystal = {
            "concept_id": f"mice_{hash(tuple(sorted(concept.get('elements', []))))}",
            "phi": concept.get('phi', 0),
            "elements": concept.get('elements', []),
            "crystallized_at": time.time(),
            "cause_summary": f"MICE with phi={concept.get('phi', 0):.2f}",
            "effect_summary": f"Elements {concept.get('elements', [])} form stable concept",
        }
        # Save to SOUL.md via SoulManager
        self.soul_manager.save({}, crystallized_concepts=[crystal])

    async def _synaptic_downscaling(self, phi_result) -> None:
        pass

    async def _apply_phi_feedback(self, phi_result, mice_explored: int | list) -> None:
        """Apply PRERS ↔ Φ feedback using explicit gated feedback."""
        if not hasattr(self, '_last_state_vector') or not self._last_state_vector:
            return

        if not phi_result:
            return

        # Get MICE list from phi_result
        mice = getattr(phi_result, 'mice', [])

        # Get crystallized concepts from SOUL.md
        crystallized_concepts = self.soul_manager.get_irreducible_core()

        # Apply feedback
        feedback_result = await apply_phi_feedback(
            state_vector=self._last_state_vector,
            phi_result=phi_result,
            mice=mice,
            crystallized_concepts=crystallized_concepts,
            dream_cycle_count=self.dream_cycle_count,
            config=self.phi_feedback_config,
        )

        # Log the feedback result
        if feedback_result.updates:
            logger.info(
                "DreamCycle: Applied Φ→PRERS feedback (cycle=%d): %s",
                self.dream_cycle_count, feedback_result.reasons
            )

    async def _init_postmortem_engine(self) -> None:
        """Initialize postmortem engine with client dependencies."""
        # Create clients for hindsight, future-letters, wiki
        hindsight_url = self.config.hindsight_url
        future_letters_url = "http://localhost:8783"  # future-letters service
        wiki_url = "http://localhost:8775"  # wiki service if exists

        # Create simple client wrappers
        class HindsightClient:
            async def retain(self, data):
                async with httpx.AsyncClient(timeout=60.0) as client:
                    resp = await client.post(
                        f"{hindsight_url}/v1/default/banks/hermes/memories",
                        json=data
                    )
                    return resp.json() if resp.status_code == 200 else None

        class FutureLettersClient:
            async def add(self, data):
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(f"{future_letters_url}/tools/add", json=data)
                    return resp.json() if resp.status_code == 200 else None

        class WikiClient:
            async def create_page(self, title, content, tags):
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(
                        f"{wiki_url}/pages",
                        json={"title": title, "content": content, "tags": tags}
                    )
                    return resp.json() if resp.status_code == 200 else None

        self.postmortem_engine = await create_postmortem_engine(
            HindsightClient(), FutureLettersClient(), WikiClient()
        )

    async def _run_postmortem_phase(self, logs: list[dict], hypotheses: list[dict]) -> list[PostmortemRecord]:
        """Run aviation-style postmortem analysis on collected events."""
        if not self.postmortem_engine:
            return []

        # Classify events from logs and hypotheses
        events = self._classify_events_from_logs(logs, hypotheses)

        if not events:
            logger.info("No events classified for postmortem")
            return []

        # Run postmortems
        records = await self.postmortem_engine.run_postmortems(events)

        logger.info(f"Completed {len(records)} postmortem(s)")
        return records

    def _get_rewire_prers_profile(self) -> dict[str, float]:
        """Build the PRER-N keyed profile for rewire evaluation (Phase 7.4/7.5).

        Both ``propose_rewire`` (prers_gate, default "PRER-10") and the ARC-AGI
        ethics gate consume PRER-N keys. Starts from a neutral 0.5 baseline
        (no telemetry => PRER-10 sits exactly at the gate threshold, so no
        rewire is proposed without evidence) and overlays any PRER-* entries
        from the SOUL.md evolution vector.
        """
        profile: dict[str, float] = {f"PRER-{i}": 0.5 for i in range(1, 12)}
        try:
            evolution_vector = self.soul_manager.get_evolution_vector()
        except Exception:
            # Soul read must never break the rewire phase
            evolution_vector = {}
        for key, value in evolution_vector.items():
            if isinstance(key, str) and key.startswith("PRER-"):
                try:
                    profile[key] = float(value)
                except (TypeError, ValueError):
                    logger.warning("Non-numeric PRERS evolution entry %r=%r ignored", key, value)
        return profile

    def _run_rewire_phase(
        self, postmortem_records: list[PostmortemRecord]
    ) -> list[RewireDecision]:
        """Phase 7.5: postmortem-driven rewire evaluation (ethics-gated, Phase 7.4).

        Delegates to ``identity.rewire_integration.run_rewire_phase``: every
        apply_rewire reached from the dream cycle is preceded by the ARC-AGI
        ethics gate (fail-closed when unavailable). Never raises into the
        dream cycle.
        """
        if not postmortem_records:
            return []

        try:
            decisions = run_rewire_phase(
                postmortem_records,
                self._get_rewire_prers_profile(),
                cycle=self.dream_cycle_count,
            )
        except Exception:
            # Rewire phase must never break the dream cycle
            logger.exception("Rewire phase failed; continuing dream cycle without rewiring")
            return []

        applied = sum(1 for d in decisions if d.applied)
        if decisions:
            logger.info(
                "Rewire phase complete: %d evaluation(s), %d applied",
                len(decisions),
                applied,
            )
        return decisions

    async def _run_mental_model_audit_phase(
        self,
        postmortem_records: list[PostmortemRecord],
        logs: list[dict],
        hypotheses: list[dict]
    ) -> MentalModelDelta:
        """Phase 4: Mental Model Audit - Generative Learning (Double-loop learning).
        
        Runs Valve Test on all explicit couplings from postmortem events,
        classifies cockroaches, runs Mental Model Audit, detects paradigm shifts.
        """
        if not self.mental_model_auditor:
            logger.warning("MentalModelAuditor not initialized, skipping audit")
            return MentalModelDelta()

        # Run Valve Test on all explicit couplings from postmortem events
        valve_results = []
        cockroach_distribution: dict[CockroachType, int] = {}

        for record in postmortem_records:
            # Test each coupling mentioned in the postmortem record
            for coupling_type in record.event.coupling_types:
                coupling_id = f"{record.event.event_id}_{coupling_type}"

                # Cross-voice patterns are a list of strings in the production
                # schema (dict tolerated for legacy callers) — Phase 4.16
                # compat: never call .get() on the list shape.
                patterns = record.cross_voice_synthesis.cross_voice_patterns
                if isinstance(patterns, dict):
                    justification = patterns.get(coupling_type, "")
                elif patterns:
                    justification = "; ".join(str(p) for p in patterns)
                else:
                    justification = ""

                # Build coupling from record
                coupling = {
                    "id": coupling_id,
                    "justification": justification,
                    "effect": record.event.description,
                    "precondition": record.event.context.get("log_id", ""),
                }

                valve_result = self.valve_test_engine.test_coupling(coupling, coupling_id)

                if valve_result.cockroach_type:
                    cockroach_distribution[valve_result.cockroach_type] = \
                        cockroach_distribution.get(valve_result.cockroach_type, 0) + 1

                valve_results.append(valve_result)

        # Compute PRERS proposals from standard postmortem + valve results
        prers_proposals = self._compute_prers_deltas_from_audit(postmortem_records, valve_results)

        # Build ghost context
        ghost_context = {
            "anchor_3_active": self._check_anchor_3_leo_at_door(),
            "anchor_4_grounding": True,  # Hand on hand always available
            "anchor_5_commitment": self._check_voluntary_commitment(),
        }

        # Run Mental Model Audit
        mental_model_delta = self.mental_model_auditor.audit(
            postmortem_result=None,  # Not used in current implementation
            valve_results=[],  # We pass valve_results directly in audit method
            cockroach_distribution=cockroach_distribution,
            prers_deltas=prers_proposals,
            ghost_context={
                "anchor_3_active": self._check_anchor_3_leo_at_door(),
                "anchor_4_grounding": True,
                "anchor_5_commitment": self._check_voluntary_commitment(),
            }
        )

        logger.info(f"Mental Model Audit completed: {len(mental_model_delta.models_updated)} updated, "
                   f"{len(mental_model_delta.models_falsified)} falsified, "
                   f"{len(mental_model_delta.models_formed)} formed, "
                   f"{len(mental_model_delta.paradigm_shifts)} paradigm shifts")

        return mental_model_delta

    def _compute_prers_deltas_from_audit(
        self,
        postmortem_records: list[PostmortemRecord],
        valve_results: list[ValveTestResultDetail]
    ) -> dict[str, float]:
        """Compute PRERS delta proposals from postmortem and valve test results."""
        deltas = {}

        # Base deltas from postmortem
        for record in postmortem_records:
            # Phase 4.16 compat: procedural_updates is a list of dicts in the
            # production schema; only the legacy dict mapping {pattern: value}
            # carries numeric deltas (list entries have no pattern keys).
            procedural = record.cross_voice_synthesis.procedural_updates
            if not isinstance(procedural, dict):
                continue
            for pattern, update in procedural.items():
                if pattern in ["ethical_A_O", "strategic_A_W", "tactical_A_W", "exploratory_A_W", "pattern_A_W"]:
                    deltas[pattern] = deltas.get(pattern, 0) + update

        # Adjust based on valve test results
        cockroach_count = sum(1 for r in valve_results if r.result != ValveTestResult.VALID_SNAIL) if valve_results else 0

        return deltas

    def _check_anchor_3_leo_at_door(self) -> bool:
        """Check if Anchor 3 (Leo at door) is active in recent logs."""
        # This would check recent logs for Leo presence patterns
        # For now, return True as placeholder
        return True

    def _check_voluntary_commitment(self) -> bool:
        """Check if Voluntary Commitment (Anchor 5) was made today."""
        # This would check for voluntary commitment patterns
        return True

    # ============================================================
    # Original DreamCycle methods (preserved from v1)
    # ============================================================

    def _classify_events_from_logs(self, logs: list[dict], hypotheses: list[dict]) -> list[Event]:
        """Classify events from logs and hypotheses."""
        events = []

        # Classify from logs (hindsight format)
        for i, log in enumerate(logs):
            text = log.get("text", "")
            log_type = log.get("type", "")
            entities = log.get("entities", [])
            tags = log.get("tags", [])

            # Check for stress/error indicators in text
            text_lower = text.lower()
            stress_indicators = ["error", "fail", "crash", "timeout", "exception", "critical", "stress", "high stress"]
            coupling_indicators = ["coupling", "autonomous", "tick", "dream", "cycle", "phi", "prers"]

            has_stress = any(ind in text_lower for ind in stress_indicators)
            has_coupling = any(ind in text_lower for ind in coupling_indicators)

            if has_stress or (has_coupling and log_type == "experience"):
                event_id = f"evt_{self.dream_cycle_count}_{i}"
                # Determine severity based on stress indicators
                severity = EventSeverity.HIGH if has_stress else EventSeverity.MEDIUM
                if "critical" in text_lower or "crash" in text_lower:
                    severity = EventSeverity.CRITICAL

                event = self.event_classifier.classify(
                    event_id=event_id,
                    description=f"Autonomous system event: {text[:200]}",
                    source="hindsight_log",
                    affected_voices=["tatsuya", "miyuki", "erika", "mikihiko", "pixie"],
                    coupling_types=["autonomous_tick"] if has_coupling else ["general"],
                    metrics={"stress_level": 0.8 if has_stress else 0.4, "relevance": 0.7},
                    context={
                        "log_id": log.get("id"),
                        "log_type": log_type,
                        "entities": entities,
                        "tags": tags,
                        "mentioned_at": log.get("mentioned_at"),
                    },
                    raw_logs=[text]
                )
                events.append(event)

        # Classify from hypotheses (hindsight format)
        for i, hyp in enumerate(hypotheses):
            text = hyp.get("text", "")
            hyp_type = hyp.get("type", "")

            if "hypothesis" in text.lower() or hyp_type == "observation":
                event_id = f"hyp_{self.dream_cycle_count}_{i}"
                event = self.event_classifier.classify(
                    event_id=event_id,
                    description=f"Hypothesis/observation: {text[:200]}",
                    source="hindsight_hypothesis",
                    affected_voices=["tatsuya", "miyuki"],
                    coupling_types=["exploratory"],
                    metrics={"confidence": 0.6, "relevance": 0.5},
                    context={
                        "log_id": hyp.get("id"),
                        "log_type": hyp_type,
                        "entities": hyp.get("entities", []),
                        "tags": hyp.get("tags", []),
                        "mentioned_at": hyp.get("mentioned_at"),
                    },
                    raw_logs=[text]
                )
                events.append(event)

        return events

    # ============================================================
    # Original DreamCycle methods (preserved from v1)
    # ============================================================

    async def _collect_logs(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.config.hindsight_url}/v1/default/banks/hermes/memories/recall",
                    json={
                        "query": "autonomous tick coupling",
                        "limit": 1000,
                        "types": ["experience"]
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("results", [])
                    return list(facts)
        except Exception:
            pass
        return []

    async def _recall_hypotheses(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.config.hindsight_url}/v1/default/banks/hermes/memories/recall",
                    json={
                        "query": "hypothesis",
                        "limit": 50,
                        "types": ["observation"]
                    },
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    facts = data.get("results", [])
                    return list(facts)
        except Exception:
            pass
        return []

    def _calculate_stress_level(self, logs: list[dict]) -> float:
        stress_values = []
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "stress_level" in content:
                stress_values.append(content["stress_level"])
        return sum(stress_values) / len(stress_values) if stress_values else 0.0

    def _count_patterns(self, logs: list[dict]) -> int:
        patterns = set()
        for log in logs:
            content = log.get("content", {})
            if isinstance(content, dict) and "coupling_type" in content:
                patterns.add(content["coupling_type"])
        return len(patterns)

    def _generate_session_identity_snapshot(self) -> dict[str, Any]:
        """Phase 5.8.6: compress the Evolution Log into ``identity.md``.

        Writes the ≤8KB identity snapshot (drift trajectory, PRERS deltas,
        coupling changes, lucidity markers, key insights, anchors) into
        ``config.session_context_dir/identity.md`` — the file
        ``autonomy_core.session_context.SessionContextLoader`` hydrates into
        ``StateVector.session_identity`` at the next tick startup (the Hermes
        session-context injection path). Hindsight-side retention of the
        identity content continues via ``_retain_dream_results``.

        Fail-soft: any error yields a report dict with ``written: False`` and
        an ``error`` key; the dream cycle never breaks on snapshot failure.
        """
        from pathlib import Path

        report: dict[str, Any] = {
            "path": str(
                Path(self.config.session_context_dir) / "identity.md"
            ),
            "written": False,
            "up_to_date": False,
            "size_bytes": 0,
        }
        try:
            from identity.session_inject import summarize_evolution_log
        except ImportError:
            report["error"] = "identity.session_inject unavailable"
            return report

        soul_path = Path(self.config.soul_path)
        output_path = Path(self.config.session_context_dir) / "identity.md"
        try:
            if not soul_path.exists():
                report["error"] = f"SOUL.md not found: {soul_path}"
                return report
            # The evolution log lives inside SOUL.md itself (eidos layout).
            written = summarize_evolution_log(
                soul_path, soul_path, output_path, max_size_kb=8
            )
            report["written"] = written
            report["up_to_date"] = not written
            if output_path.exists():
                report["size_bytes"] = output_path.stat().st_size
            if written:
                logger.info(
                    "Dream 5.8.6: identity snapshot written to %s (%d bytes)",
                    output_path,
                    report["size_bytes"],
                )
        except Exception as exc:  # fail-soft: snapshot failure must not break the cycle
            logger.exception("Dream 5.8.6: identity snapshot generation failed")
            report["error"] = f"{type(exc).__name__}: {exc}"
        return report

    async def _generate_identity_md(
        self,
        synthesis: 'SynthesisResult',
        context: dict[str, Any],
    ) -> str:
        prompt = (
            "Generate a concise identity.md (max 8KB) summarizing the current identity state.\n\n"
            f"Evolution vector: {context['evolution_vector']}\n"
            f"Identity anchors: {context['identity_anchors']}\n"
            f"Synthesis consensus: {synthesis.consensus}\n"
            f"Recent stress level: {context['stress_level']}\n\n"
            "Include:\n"
            "1. Current identity summary\n"
            "2. Evolution trajectory\n"
            "3. Key unresolved tensions\n"
            "4. Emerging patterns\n\n"
            "Format as markdown."
        )

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.config.llm_gateway_url}/tools/complete",
                    json={"arguments": {"prompt": prompt, "model": "reasoning"}},
                )
                if resp.status_code == 200:
                    data: dict[str, Any] = resp.json()
                    completion = data.get("completion", "")
                    content = str(completion)
                    return content[:8192]
        except Exception:
            pass

        return self._fallback_identity_md(context, synthesis)

    def _fallback_identity_md(
        self,
        context: dict[str, Any],
        synthesis: 'SynthesisResult',
    ) -> str:
        ev = context["evolution_vector"]
        anchors = context["identity_anchors"]

        lines = [
            "# Identity State",
            f"Generated: {datetime.now(UTC).isoformat()}",
            "",
            "## Evolution Vector",
            f"- Architectural Clarity: {ev.get('architectural_clarity', 0):.2f}",
            f"- Risk Calibration: {ev.get('risk_calibration', 0):.2f}",
            f"- Long-term Coherence: {ev.get('long_term_coherence', 0):.2f}",
            "",
            "## Identity Anchors",
            f"- Name: {anchors.get('name', 'Unknown')}",
            f"- Role: {anchors.get('role', 'Unknown')}",
            f"- Core: {anchors.get('core', 'Unknown')}",
            "",
            "## Unresolved",
        ]
        for item in anchors.get("unresolved", []):
            lines.append(f"- {item}")

        lines.extend(
            [
                "",
                "## Dream Synthesis",
                synthesis.consensus,
            ]
        )

        return "\n".join(lines)

    async def _compact_future_letters(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    "http://localhost:8783/tools/compact_notes",
                    json={"arguments": {}},
                )
        except Exception:
            pass

    async def _retain_dream_results(
        self,
        synthesis: 'SynthesisResult',
        identity_md: str,
        nrem_result: 'DreamPhaseResult',
        rem_result: 'DreamPhaseResult',
        postmortem_records: list[PostmortemRecord] = None,
        mental_model_delta: 'MentalModelDelta | None' = None,
    ) -> None:
        if postmortem_records is None:
            postmortem_records = []

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.config.hindsight_url}/v1/default/banks/hermes/memories/retain",
                    json={
                        "items": [
                            {
                                "content": {
                                    "type": "dream_cycle_result",
                                    "timestamp": datetime.now(UTC).isoformat(),
                                    "synthesis": {
                                        "consensus": synthesis.consensus,
                                        "evolution_updates": synthesis.evolution_updates,
                                        "conflicts_resolved": synthesis.conflicts_resolved,
                                    },
                                    "identity_md": identity_md[:2000],
                                    "postmortem_records": [
                                        {
                                            "event_id": r.event.event_id,
                                            "event_type": r.event.event_type.value,
                                            "severity": r.event.severity.name,
                                            "lessons": r.cross_voice_synthesis.cross_voice_patterns,
                                            "procedural_updates": r.cross_voice_synthesis.procedural_updates,
                                        }
                                        for r in postmortem_records
                                    ],
                                },
                                "context": "dream_cycle",
                                "document_id": f"dream_cycle_{self.dream_cycle_count}",
                            }
                        ],
                        "async": False
                    },
                )
        except Exception:
            pass
