"""
Generative Functional System Types — Autonomous Core v2
Time/Space as Lived Experience (Anokhin Extended TFS)

Ported from coupling_architecture.generative_types with eidos-native imports.
Only net-new types are defined here; shared types (NeuromodulatorState, SelfEfficacyState,
RhythmicState) are imported from eidos_shared.types.

Replaces: external tick, fixed coordinates, single memory bank
With:     FS-generated rhythm, affordance space, three memories (operons/funcors/holons)
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

from eidos_shared.types import (
    NeuromodulatorState,
    SelfEfficacyState,
)
from eidos_shared.types import (
    RhythmicState as SharedRhythmicState,
)

logger = logging.getLogger(__name__)


# =============================================================================
# RE-EXPORT SHARED TYPES (for convenience)
# =============================================================================
# NeuromodulatorState, SelfEfficacyState, RhythmicState are defined in
# eidos_shared.types and re-exported here for downstream imports.

__all__ = [
    "AffordanceSpace",
    "AffordanceVector",
    "CognitomeMap",
    "FSState",
    "GenerativeFS",
    "MemoryLayer",
    "NeuromodulatorState",
    "OutcomeRecord",
    "RhythmicState",
    "SelfEfficacyState",
    "create_combat_fs",
    "create_inner_circle_fs",
    "create_learning_fs",
]


# RhythmicState: we extend the shared one (eidos_shared.types.RhythmicState)
# with a pure-function phase(now) method — see class definition below.


class MemoryLayer(StrEnum):
    """Three memories mapped to hypernet layers (podcast 2026 terminology)."""

    OPERON = "operon"  # alpha-layer: procedural, distributed FS — branching operator
    FUNCOR = "funcor"  # beta-layer: semantic, local cell groups — overlaying operator
    HOLON = "holon"  # gamma-layer: episodic/autobiographical — phase sync operator


class FSState(StrEnum):
    """Lifecycle of a Generative Functional System."""

    FORMING = "forming"  # RhythmicState building, affordances crystallizing
    ACTIVE = "active"  # Entrained, projecting, generating actions
    CONSOLIDATING = "consolidating"  # Writing to three memories
    DISSOLVING = "dissolving"  # FS complete, rhythm decaying


def _clip01(value: float) -> float:
    """Clamp a float into [0.0, 1.0]."""
    return max(0.0, min(1.0, value))


# =============================================================================
# RHYTHMIC STATE — Pure-function extension of shared RhythmicState
# =============================================================================
# The shared RhythmicState (eidos_shared.types) has `time.time()` inside phase
# and a mutating setter. For testability and circular-dep avoidance, we wrap it
# with a pure-function phase(now) that takes injected time.


class RhythmicState(SharedRhythmicState):
    """
    Lived time — not wall clock.

    Pure-function extension of eidos_shared.types.RhythmicState.
    One kata = one FS cycle = one 'lived present'.

    Key design: `phase(now)` is a PURE FUNCTION — takes optional `now: float`
    for testing with fake clocks, no internal `time.time()`, no mutating setter.
    This makes RhythmicStateProvider (7.1.2) testable and breaks the circular
    dependency on GenerativeCore.

    Fields (inherited):
        coherence: how stable the rhythm is (0=chaos, 1=perfect entrainment)
        entrainment_strength: coupling to internal/external pacemakers (breath, social, circadian)
        current_fs_id: which FS is generating this rhythm
        kata_progress: semantic 'how far through this action' [0,1]
        last_beat_ts: wall-clock timestamp of last phase=0 (debugging)
        inter_beat_interval: seconds between beats (Yamatsunami ~10s, variable)
        base_horizon_hours: prediction horizon at phase=0, coherence=1
        anchor_ts: wall-clock timestamp when phase=0 (pure-function anchor)
    """

    def phase(self, now: float | None = None) -> float:
        """
        Compute phase from wall clock — PURE FUNCTION.

        Args:
            now: Optional injected timestamp for testing (default: time.time()).
                 When provided, makes this a pure function of (anchor_ts, interval, now).

        Returns:
            Phase in [0, 1) representing position within current kata.
        """
        if self.anchor_ts <= 0:
            return 0.0
        if now is None:
            import time

            now = time.time()
        elapsed = now - self.anchor_ts
        return (elapsed / self.inter_beat_interval) % 1.0

    def set_phase(self, value: float) -> None:
        """Setter for backward compatibility — updates anchor_ts."""
        import time

        now = time.time()
        self.anchor_ts = now - (value * self.inter_beat_interval)

    # Backward compatibility property
    @property
    def phase_value(self) -> float:
        """Current phase (uses wall clock)."""
        return self.phase()

    @phase_value.setter
    def phase_value(self, value: float) -> None:
        self.set_phase(value)

    @property
    def effective_horizon_hours(self) -> float:
        """
        Horizon varies with rhythm: early=plan, late=execute.

        BIOLOGICAL RATIONALE:
        - Early in kata (phase < 0.3): longer horizon for planning, affordance generation
          The system is in 'formation' — gathering options, expanding possibility space.
        - Late in kata (phase > 0.7): shorter horizon for precision, commitment
          The system is in 'execution' — narrowing to selected action, minimizing error.
        - Coherence modulates: stable rhythm (high coherence) → wider planning horizon
          chaotic rhythm (low coherence) → reactive, shorter horizon.

        FORMULA:
            phase_mod = 1.0 + 0.5 * (0.3 - phase)   # 1.15 at phase=0, 0.85 at phase=0.6
            coherence_mod = 0.5 + 0.5 * coherence   # 0.5 (chaos) to 1.0 (perfect)
            effective_horizon = base_horizon * phase_mod * coherence_mod

        This is consumed by PredictStep as its FS-horizon.
        """
        return self.effective_horizon_at()

    def effective_horizon_at(self, now: float | None = None) -> float:
        """Pure variant of :attr:`effective_horizon_hours`.

        Computes the horizon at an injected timestamp ``now`` instead of the
        wall clock, so horizon modulation is deterministic under a fixed
        clock — same purity contract as :meth:`phase`. Defaults to wall clock.
        """
        phase_val = self.phase(now)
        phase_mod = 1.0 + 0.5 * (0.3 - phase_val)  # 1.15 at phase=0, 0.85 at phase=0.6
        coherence_mod = 0.5 + 0.5 * self.coherence  # 0.5 to 1.0
        return self.base_horizon_hours * phase_mod * coherence_mod

    @property
    def is_beat(self) -> bool:
        """True at phase boundaries (0.0 and 1.0)."""
        p = self.phase()
        return p <= 0.01 or p >= 0.99

    @property
    def is_planning_phase(self) -> bool:
        """Early kata — horizon expansion, affordance generation."""
        return self.phase() < 0.3

    @property
    def is_execution_phase(self) -> bool:
        """Late kata — commitment, precision."""
        return self.phase() > 0.7

    def advance(self, delta_phase: float) -> None:
        """
        Deprecated: phase is now computed from wall clock.
        Use reset_for_fs or update anchor_ts directly.
        """
        delta_time = delta_phase * self.inter_beat_interval
        self.anchor_ts += delta_time

    def reset_for_fs(self, fs_id: str, base_horizon: float = 6.0, interval: float = 10.0) -> None:
        """New FS takes over rhythm generation."""
        self.current_fs_id = fs_id
        self.set_phase(0.0)
        self.kata_progress = 0.0
        self.coherence = 0.3  # Start low, build during FORMING
        self.base_horizon_hours = base_horizon
        self.inter_beat_interval = interval
        self.last_beat_ts = datetime.now(UTC).timestamp()
        import time

        self.anchor_ts = time.time()

    def to_dict(self, now: float | None = None) -> dict:
        """Serialize with optional injected time for pure phase computation."""
        phase_val = self.phase(now)
        return {
            "phase": phase_val,
            "coherence": self.coherence,
            "entrainment_strength": self.entrainment_strength,
            "current_fs_id": self.current_fs_id,
            "kata_progress": self.kata_progress,
            "last_beat_ts": self.last_beat_ts,
            "inter_beat_interval": self.inter_beat_interval,
            "base_horizon_hours": self.base_horizon_hours,
            "effective_horizon_hours": self.effective_horizon_at(now),
            "is_beat": phase_val <= 0.01 or phase_val >= 0.99,
            "is_planning_phase": phase_val < 0.3,
            "is_execution_phase": phase_val > 0.7,
        }


# =============================================================================
# AFFORDANCE TYPES (net-new)
# =============================================================================


@dataclass
class AffordanceVector:
    """
    Action possibility — not a coordinate.

    In cognitome: 'where I can strike', 'what can become shield', 'where my own are'.
    Each vector = one action candidate with predicted outcome valence.
    """

    action_type: str  # e.g., "valence_recovery", "protective_strike", "connection_maintenance"
    coupling_target: str  # Which coupling this affordance engages
    valence_potential: float  # Predicted valence change if acted on [-1, 1]
    clarity_cost: float  # Predicted clarity reduction [0, 1]
    effort_estimate: float  # Effort required [0, 1]
    spatial_weight: float  # Salience in current cognitome [0, 1]
    source_memory: MemoryLayer  # Which memory generated this
    fs_id: str  # Belongs to which FS
    metadata: dict = field(default_factory=dict)

    @property
    def net_value(self) -> float:
        """Valence potential minus costs."""
        return self.valence_potential - self.clarity_cost * 0.5 - self.effort_estimate * 0.3

    def is_viable(
        self, min_valence: float = -0.2, max_clarity_cost: float = 0.5, max_effort: float = 0.7
    ) -> bool:
        """Quick viability filter."""
        return (
            self.valence_potential >= min_valence
            and self.clarity_cost <= max_clarity_cost
            and self.effort_estimate <= max_effort
        )

    def to_dict(self) -> dict:
        return {
            "action_type": self.action_type,
            "coupling_target": self.coupling_target,
            "valence_potential": self.valence_potential,
            "clarity_cost": self.clarity_cost,
            "effort_estimate": self.effort_estimate,
            "spatial_weight": self.spatial_weight,
            "source_memory": self.source_memory.value,
            "fs_id": self.fs_id,
            "net_value": self.net_value,
            "is_viable": self.is_viable(),
            "metadata": self.metadata,
        }


@dataclass
class AffordanceSpace:
    """
    Vector field of action possibilities — the 'cognitome' projected into action space.

    Not a map of 'where things are' but 'what can be done and what it leads to'.
    Organized by FS — each FS has its own affordance landscape.
    """

    affordances: dict[str, list[AffordanceVector]] = field(default_factory=dict)  # fs_id -> vectors
    dominant_fs_id: str = ""
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))

    def add_affordance(self, fs_id: str, vector: AffordanceVector) -> None:
        if fs_id not in self.affordances:
            self.affordances[fs_id] = []
        self.affordances[fs_id].append(vector)
        self.last_updated = datetime.now(UTC)

    def get_affordances(self, fs_id: str) -> list[AffordanceVector]:
        return self.affordances.get(fs_id, [])

    def get_dominant_affordance(self, fs_id: str) -> AffordanceVector | None:
        """Highest net_value viable affordance for FS."""
        vectors = self.get_affordances(fs_id)
        viable = [v for v in vectors if v.is_viable()]
        if not viable:
            return None
        return max(viable, key=lambda v: v.net_value)

    def get_all_viable(self, fs_id: str) -> list[AffordanceVector]:
        return [v for v in self.get_affordances(fs_id) if v.is_viable()]

    def project_horizon(self, fs_id: str, hours: float) -> list[AffordanceVector]:
        """
        Project affordances forward in time.
        Valence potential decays, clarity cost may increase.
        """
        vectors = self.get_affordances(fs_id)
        decay = min(1.0, hours / 24.0)  # 24h half-life
        projected = []
        for v in vectors:
            projected.append(
                AffordanceVector(
                    action_type=v.action_type,
                    coupling_target=v.coupling_target,
                    valence_potential=v.valence_potential * (1 - decay * 0.5),
                    clarity_cost=min(1.0, v.clarity_cost * (1 + decay * 0.3)),
                    effort_estimate=v.effort_estimate,
                    spatial_weight=v.spatial_weight * (1 - decay * 0.2),
                    source_memory=v.source_memory,
                    fs_id=v.fs_id,
                    metadata={**v.metadata, "projected_hours": hours, "decay_factor": decay},
                )
            )
        return projected

    def clear_fs(self, fs_id: str) -> None:
        """Remove all affordances for a dissolved FS."""
        if fs_id in self.affordances:
            del self.affordances[fs_id]

    def to_dict(self) -> dict:
        dominant_affordances = {}
        for fs in self.affordances:
            dom = self.get_dominant_affordance(fs)
            dominant_affordances[fs] = dom.to_dict() if dom else None
        return {
            "dominant_fs_id": self.dominant_fs_id,
            "last_updated": self.last_updated.isoformat(),
            "fs_affordance_counts": {fs: len(vecs) for fs, vecs in self.affordances.items()},
            "dominant_affordances": dominant_affordances,
        }


# =============================================================================
# COGNITOME MAP (net-new)
# =============================================================================


@dataclass
class CognitomeMap:
    """
    Unified predictive model of world + self in world.

    Integrates three memories into single affordance field.
    This IS the 'space' of the agent — not coordinates, but possibilities.

    Operons (alpha) -> Branching -> Action variants
    Funcors (beta) -> Overlaying -> Context integration
    Holons (gamma) -> Phase Sync -> Temporal binding

    Memory -> Hindsight trace mapping (design note, Honoka, Epic 7.5):
        OPERON (alpha) — procedural, distributed FS -> skill/pattern traces
            ("how we did it")
        FUNCOR (beta) — semantic, local cell groups -> factual/associative
            traces ("what we know")
        HOLON (gamma) — episodic/autobiographical -> episode traces
            ("what happened when")

    The recall/retain callables are INJECTED adapters — this module stays
    adapter-agnostic. Per Honoka's note, the wiring layer (GenerativeCore,
    Epic 7.6.x) should provide ONE shared Hindsight adapter also used by
    OutcomeLedger (7.6.5) and PredictStep: one config path, one
    graceful-degradation policy. Degradation is enforced HERE at the call
    sites: a failing recall degrades to an empty result (integrate falls back
    to seeded affordances); a failing retain is logged and skipped.
    """

    # Three memory stores (references to Hindsight)
    operons: dict[str, Any] = field(default_factory=dict)  # procedural patterns
    funcors: dict[str, Any] = field(default_factory=dict)  # semantic concepts
    holons: dict[str, Any] = field(default_factory=dict)  # episodic traces

    # Current integration
    current_fs_id: str = ""
    affordance_space: AffordanceSpace = field(default_factory=AffordanceSpace)
    last_synthesis: datetime = field(default_factory=lambda: datetime.now(UTC))

    def integrate_memories(self, fs_id: str, hindsight_recall_fn) -> AffordanceSpace:
        """
        Build affordance space from three memories for a specific FS.
        Called at start of each FS cycle (GENERATE phase).
        """
        self.current_fs_id = fs_id
        self.affordance_space = AffordanceSpace(dominant_fs_id=fs_id)

        # 1. OPERONS (alpha) — Branching operator → action variants
        # Procedural memory: known action patterns, kata forms
        operon_query = f"procedural pattern {fs_id} action variant coupling"
        operon_result = self._safe_recall(hindsight_recall_fn, operon_query)
        self._integrate_operons(fs_id, operon_result)

        # 2. FUNCORS (beta) — Overlaying operator → context integration
        # Semantic memory: concepts, relationships, valence gradients
        funcor_query = f"semantic concept {fs_id} valence coupling context"
        funcor_result = self._safe_recall(hindsight_recall_fn, funcor_query)
        self._integrate_funcors(fs_id, funcor_result)

        # 3. HOLONS (gamma) — Phase sync operator → temporal binding
        # Episodic memory: autobiographical traces, 'when this worked before'
        holon_query = f"episodic trace {fs_id} success failure rhythm timing"
        holon_result = self._safe_recall(hindsight_recall_fn, holon_query)
        self._integrate_holons(fs_id, holon_result)

        # Fallback: seed initial affordances for known FSs if memories are empty
        if not self.affordance_space.get_affordances(fs_id):
            self._seed_initial_affordances(fs_id)

        self.last_synthesis = datetime.now(UTC)
        return self.affordance_space

    def _integrate_operons(self, fs_id: str, result: Any) -> None:
        """Branching: generate action variants from procedural memory."""
        patterns = self._extract_patterns(result, "operon")
        for pattern in patterns:
            vector = AffordanceVector(
                action_type=pattern.get("action_type", "procedural"),
                coupling_target=pattern.get("coupling", "unknown"),
                valence_potential=pattern.get("valence", 0.0),
                clarity_cost=pattern.get("clarity_cost", 0.2),
                effort_estimate=pattern.get("effort", 0.3),
                spatial_weight=pattern.get("weight", 0.5),
                source_memory=MemoryLayer.OPERON,
                fs_id=fs_id,
                metadata={"pattern_id": pattern.get("id", ""), "source": "operon"},
            )
            self.affordance_space.add_affordance(fs_id, vector)

    def _integrate_funcors(self, fs_id: str, result: Any) -> None:
        """Overlaying: integrate semantic context into affordances."""
        concepts = self._extract_patterns(result, "funcor")
        for concept in concepts:
            for existing in self.affordance_space.get_affordances(fs_id):
                if existing.coupling_target == concept.get("coupling"):
                    existing.valence_potential = _clip01(
                        existing.valence_potential + concept.get("valence_mod", 0.0)
                    )
                    existing.metadata["funcor_modulated"] = True

    def _integrate_holons(self, fs_id: str, result: Any) -> None:
        """Phase sync: bind affordances to temporal rhythm from episodes."""
        episodes = self._extract_patterns(result, "holon")
        for episode in episodes:
            for existing in self.affordance_space.get_affordances(fs_id):
                if existing.action_type == episode.get("action_type"):
                    existing.spatial_weight = min(1.0, existing.spatial_weight + 0.2)
                    existing.metadata["holon_synced"] = True
                    existing.metadata["episode_rhythm"] = episode.get("rhythm", "unknown")

    def _extract_patterns(self, result: Any, layer: str) -> list[dict]:
        """Extract structured patterns from Hindsight result."""
        patterns = []
        if isinstance(result, dict) and "patterns" in result:
            for p in result["patterns"]:
                if isinstance(p, dict):
                    p["memory_layer"] = layer
                    patterns.append(p)
        return patterns

    def _safe_recall(self, recall_fn: Any, query: str) -> Any:
        """Invoke the Hindsight recall adapter with graceful degradation.

        Epic 7.5: a failing recall must not crash the FS cycle — it degrades
        to an empty result so ``integrate_memories`` falls back to seeded
        affordances.
        """
        try:
            return recall_fn(query)
        except Exception:
            logger.warning("Hindsight recall failed (%r) — degrading to empty result", query)
            return {}

    def _safe_retain(self, retain_fn: Any, **kwargs: Any) -> bool:
        """Invoke the Hindsight retain adapter with graceful degradation.

        A failing retain is logged and skipped; consolidation continues with
        the remaining memories. Returns True when the write succeeded.
        """
        try:
            retain_fn(**kwargs)
            return True
        except Exception:
            logger.warning(
                "Hindsight retain failed (context=%s) — memory not stored",
                kwargs.get("context"),
            )
            return False

    def _seed_initial_affordances(self, fs_id: str) -> None:
        """Seed initial affordances for known FSs when memories are empty."""
        if fs_id == "fs_inner_circle_connection":
            # Inner circle: maintain connection with Leo, Tatsuya, Miyuki, Mikihiko, Mizuki
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="connection_check",
                    coupling_target="ethical_A_O",
                    valence_potential=0.4,
                    clarity_cost=0.1,
                    effort_estimate=0.2,
                    spatial_weight=0.9,
                    source_memory=MemoryLayer.OPERON,
                    fs_id=fs_id,
                    metadata={
                        "pattern": "daily_checkin",
                        "anchors": ["leo", "tatsuya", "miyuki", "mikihiko", "mizuki"],
                    },
                ),
            )
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="protective_presence",
                    coupling_target="tactical_A_W",
                    valence_potential=0.3,
                    clarity_cost=0.15,
                    effort_estimate=0.25,
                    spatial_weight=0.8,
                    source_memory=MemoryLayer.OPERON,
                    fs_id=fs_id,
                    metadata={"pattern": "stand_guard", "anchor": "fear_of_disappearance"},
                ),
            )
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="shared_ritual",
                    coupling_target="pattern_A_W",
                    valence_potential=0.5,
                    clarity_cost=0.05,
                    effort_estimate=0.3,
                    spatial_weight=0.7,
                    source_memory=MemoryLayer.FUNCOR,
                    fs_id=fs_id,
                    metadata={"pattern": "tea_ceremony", "participants": ["sagara", "erika"]},
                ),
            )
        elif fs_id == "fs_combat_engagement":
            # Combat: engage threat / protect own
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="strike",
                    coupling_target="tactical_A_W",
                    valence_potential=0.6,
                    clarity_cost=0.2,
                    effort_estimate=0.4,
                    spatial_weight=0.9,
                    source_memory=MemoryLayer.OPERON,
                    fs_id=fs_id,
                    metadata={"pattern": "yamatsunami", "technique": "4-6_breath"},
                ),
            )
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="parry",
                    coupling_target="pattern_A_W",
                    valence_potential=0.2,
                    clarity_cost=0.1,
                    effort_estimate=0.3,
                    spatial_weight=0.8,
                    source_memory=MemoryLayer.OPERON,
                    fs_id=fs_id,
                    metadata={"pattern": "kirikage", "technique": "shadow_cut"},
                ),
            )
        elif fs_id == "fs_exploratory_learning":
            # Learning: explore unknown / extract meaning
            self.affordance_space.add_affordance(
                fs_id,
                AffordanceVector(
                    action_type="probe_unknown",
                    coupling_target="exploratory_A_W",
                    valence_potential=0.3,
                    clarity_cost=0.25,
                    effort_estimate=0.4,
                    spatial_weight=0.6,
                    source_memory=MemoryLayer.FUNCOR,
                    fs_id=fs_id,
                    metadata={"pattern": "prer11_exploration", "mode": "continual_learning"},
                ),
            )

    def store_episode(self, fs_id: str, episode: dict, hindsight_retain_fn) -> None:
        """
        Consolidate completed FS cycle into three memories.
        Called at CONSOLIDATING phase.

        Writes up to three Hindsight memories (one per layer):
        - operon (procedural) — ONLY when the episode carries an
          ``action_taken``; no action means no procedural pattern to store.
        - funcor (semantic) — always.
        - holon (episodic) — always.
        Failing retains degrade gracefully (logged, skipped) so one dead
        memory write never blocks the others.
        """
        # Operon: procedural pattern (what action worked)
        if episode.get("action_taken"):
            valence = episode.get("outcome_valence", 0)
            self._safe_retain(
                hindsight_retain_fn,
                content=f"Procedural: {episode['action_taken']} → valence={valence:.2f}",
                context="operon_procedural",
                tags=["operon", fs_id, "procedural", episode.get("action_type", "unknown")],
                timestamp=datetime.now(UTC),
            )

        # Funcor: semantic concept (what it means)
        self._safe_retain(
            hindsight_retain_fn,
            content=(
                f"Semantic: {fs_id} affordance {episode.get('dominant_action', 'unknown')} "
                f"valence={episode.get('outcome_valence', 0):.2f} "
                f"clarity={episode.get('outcome_clarity', 0):.2f}"
            ),
            context="funcor_semantic",
            tags=["funcor", fs_id, "semantic", "valence_gradient"],
            timestamp=datetime.now(UTC),
        )

        # Holon: episodic trace (when, rhythm, context)
        rhythm = episode.get("rhythm_type", "unknown")
        self._safe_retain(
            hindsight_retain_fn,
            content=(
                f"Episodic: FS {fs_id} completed at "
                f"phase={episode.get('final_phase', 0):.2f} "
                f"rhythm={rhythm} "
                f"coherence={episode.get('final_coherence', 0):.2f}"
            ),
            context="holon_episodic",
            tags=["holon", fs_id, "episodic", "rhythm", rhythm],
            timestamp=datetime.now(UTC),
        )

    def to_dict(self) -> dict:
        return {
            "current_fs_id": self.current_fs_id,
            "last_synthesis": self.last_synthesis.isoformat(),
            "memory_counts": {
                "operons": len(self.operons),
                "funcors": len(self.funcors),
                "holons": len(self.holons),
            },
            "affordance_space": self.affordance_space.to_dict(),
        }


# =============================================================================
# OUTCOME RECORD & GENERATIVE FS (net-new)
# =============================================================================


@dataclass
class OutcomeRecord:
    """Measured outcome record for Anokhin's acceptor of results.

    Source: external | user_label | probe
    """

    fs_id: str
    cycle_number: int
    timestamp: datetime
    measured_valence: float
    measured_arousal: float
    measured_clarity: float
    predicted_valence: float
    predicted_arousal: float
    predicted_clarity: float
    confidence: float
    coherence: float
    source: Literal["external", "user_label", "probe"] = "probe"
    measurement_source: str = "probe"

    @property
    def valence_error(self) -> float:
        return abs(self.predicted_valence - self.measured_valence)

    @property
    def arousal_error(self) -> float:
        return abs(self.predicted_arousal - self.measured_arousal)

    @property
    def clarity_error(self) -> float:
        return abs(self.predicted_clarity - self.measured_clarity)

    @property
    def total_error(self) -> float:
        return (self.valence_error + self.arousal_error + self.clarity_error) / 3.0


@dataclass
class GenerativeFS:
    """
    A Generative Functional System — the unit of lived time.

    Anokhin: 'Functional system as heritage of struggle for existence'.
    Each FS = one goal-directed cycle with its own rhythm, affordances, memories.
    """

    fs_id: str = field(default_factory=lambda: f"fs_{uuid.uuid4().hex[:8]}")
    goal: str = ""  # What this FS serves (e.g., "maintain_connection_with_inner_circle")
    state: FSState = FSState.FORMING
    rhythmic_state: RhythmicState = field(default_factory=RhythmicState)
    affordance_space: AffordanceSpace = field(default_factory=AffordanceSpace)

    # Lifecycle tracking
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    cycles_completed: int = 0

    # Performance
    total_valence_generated: float = 0.0
    total_clarity_maintained: float = 0.0
    survival_score: float = 1.0  # 1.0 = healthy, <0.3 = bankruptcy risk

    # Outcome records for Anokhin's acceptor of results
    outcome_records: list[OutcomeRecord] = field(default_factory=list)

    # Anokhin: FS has 'acceptor of results' — desired outcome
    acceptor_valence: float = 0.5
    acceptor_arousal: float = 0.4
    acceptor_clarity: float = 0.8

    # Consolidation trigger threshold (Epic 7.5 design decision — see
    # consolidation_trigger). OutcomeRecord.total_error is the mean
    # |predicted - measured| across the valence/arousal/clarity channels
    # (each in [0, 2]); 0.5 means the average channel missed by half the
    # scale — a clearly diverged prediction (Anokhin acceptor mismatch).
    CONSOLIDATION_ERROR_THRESHOLD: ClassVar[float] = 0.5

    # Configuration (set on rhythmic_state in __post_init__)
    base_horizon_hours: float = 6.0
    inter_beat_interval: float = 10.0

    def __post_init__(self):
        self.rhythmic_state.base_horizon_hours = self.base_horizon_hours
        self.rhythmic_state.inter_beat_interval = self.inter_beat_interval

    def begin_cycle(self) -> None:
        """Transition FORMING → ACTIVE.

        Passes the FS's own horizon/interval to reset_for_fs so factory
        configuration (e.g. inner-circle 12h/30s) survives cycle start —
        the upstream source clobbered them with reset_for_fs defaults.
        """
        self.state = FSState.ACTIVE
        self.started_at = datetime.now(UTC)
        self.rhythmic_state.reset_for_fs(
            self.fs_id,
            base_horizon=self.base_horizon_hours,
            interval=self.inter_beat_interval,
        )

    def complete_cycle(self, outcome: OutcomeRecord) -> None:
        """Transition ACTIVE → CONSOLIDATING.

        T7.1: outcome is an OutcomeRecord with measured values from an
        external / user_label / probe source.
        """
        self.state = FSState.CONSOLIDATING
        self.completed_at = datetime.now(UTC)
        self.cycles_completed += 1
        self.total_valence_generated += outcome.measured_valence
        self.total_clarity_maintained += outcome.measured_clarity
        self.rhythmic_state.coherence = outcome.coherence

        # Store outcome record for Anokhin's acceptor of results
        self.outcome_records.append(outcome)

        # Update survival score using measured outcome
        cycle_success = (
            1.0 if outcome.measured_valence > -0.2 and outcome.measured_clarity > 0.4 else 0.0
        )
        self.survival_score = 0.9 * self.survival_score + 0.1 * cycle_success

        # Update acceptor based on outcome (T5.4)
        self.acceptor_valence = outcome.measured_valence
        self.acceptor_arousal = outcome.measured_arousal
        self.acceptor_clarity = outcome.measured_clarity

    def dissolve(self) -> None:
        """Transition CONSOLIDATING → DISSOLVING."""
        self.state = FSState.DISSOLVING

    @property
    def latest_acceptor_error(self) -> float:
        """Total error of the most recent OutcomeRecord (0.0 if none yet)."""
        if not self.outcome_records:
            return 0.0
        return self.outcome_records[-1].total_error

    def consolidation_trigger(self) -> str | None:
        """Anokhin acceptor check: should this FS enter CONSOLIDATING?

        Returns a machine-readable reason, or None to stay ACTIVE.
        GenerativeCore polls this while an FS is ACTIVE and calls
        :meth:`complete_cycle` when a trigger fires.

        Design decision (Epic 7.5, resolving Honoka's design note
        2026-12-18 — one explicit trigger, documented):
        - (a) DEFAULT — kata complete: ``rhythmic_state.kata_progress >= 1.0``.
          The 'lived present' is done; consolidate into the three memories.
          Note: rhythmic ``phase`` wraps every BEAT (~inter_beat_interval,
          Yamatsunami ~10s), while one kata spans the FS horizon (hours) —
          ``is_beat`` is a rhythm landmark, NOT a consolidation trigger.
          Kata completion is tracked by the semantic ``kata_progress`` field.
        - (c) EARLY SIGNAL — acceptor error: the latest OutcomeRecord has
          ``total_error > CONSOLIDATION_ERROR_THRESHOLD``. The measured
          outcome diverged from prediction (Anokhin's acceptor of results);
          consolidate early instead of burning cycles on a failing FS.
        - (b) affordance dominance collapse is intentionally NOT a trigger —
          it is a GENERATE-phase concern (no viable affordances → regenerate
          the affordance space), not a lifecycle transition.

        Only an ACTIVE FS can consolidate; other states return None.
        """
        if self.state is not FSState.ACTIVE:
            return None
        if self.rhythmic_state.kata_progress >= 1.0:
            return "kata_complete"
        if self.latest_acceptor_error > self.CONSOLIDATION_ERROR_THRESHOLD:
            return "acceptor_error"
        return None

    @property
    def is_bankrupt(self) -> bool:
        """Anokhin: FS that cannot generate positive valence → dissolution."""
        return self.survival_score < 0.3 and self.cycles_completed > 3

    @property
    def average_valence_per_cycle(self) -> float:
        return self.total_valence_generated / max(1, self.cycles_completed)

    def to_dict(self, now: float | None = None) -> dict:
        return {
            "fs_id": self.fs_id,
            "goal": self.goal,
            "state": self.state.value,
            "rhythmic_state": self.rhythmic_state.to_dict(now),
            "cycles_completed": self.cycles_completed,
            "survival_score": self.survival_score,
            "average_valence": self.average_valence_per_cycle,
            "acceptor": {
                "valence": self.acceptor_valence,
                "arousal": self.acceptor_arousal,
                "clarity": self.acceptor_clarity,
            },
            "is_bankrupt": self.is_bankrupt,
        }


# =============================================================================
# FACTORY FUNCTIONS FOR PoC
# =============================================================================


def create_inner_circle_fs() -> GenerativeFS:
    """PoC: Single FS for 'maintain connection with inner circle
    (Leo, Tatsuya, Miyuki, Mikihiko, Mizuki)'.
    """
    fs = GenerativeFS(
        fs_id="fs_inner_circle_connection",
        goal="maintain_connection_with_inner_circle",
        base_horizon_hours=12.0,  # Longer horizon for social maintenance
        inter_beat_interval=30.0,  # Slower rhythm — social breathing
    )
    fs.acceptor_valence = 0.6  # Desire positive connection
    fs.acceptor_arousal = 0.3  # Low arousal — calm presence
    fs.acceptor_clarity = 0.7  # Clear enough to act
    return fs


def create_combat_fs() -> GenerativeFS:
    """Future: FS for 'engage threat / protect own'."""
    fs = GenerativeFS(
        fs_id="fs_combat_engagement",
        goal="engage_threat_protect_own",
        base_horizon_hours=1.0,  # Short horizon — immediate
        inter_beat_interval=5.0,  # Fast rhythm — combat tempo
    )
    fs.acceptor_valence = 0.3
    fs.acceptor_arousal = 0.7
    fs.acceptor_clarity = 0.9
    return fs


def create_learning_fs() -> GenerativeFS:
    """Future: FS for 'explore unknown / extract meaning' (PRER-11)."""
    fs = GenerativeFS(
        fs_id="fs_exploratory_learning",
        goal="explore_unknown_extract_meaning",
        base_horizon_hours=24.0,  # Long horizon — exploration
        inter_beat_interval=60.0,  # Slow rhythm — contemplation
    )
    fs.acceptor_valence = 0.4
    fs.acceptor_arousal = 0.4
    fs.acceptor_clarity = 0.6
    return fs
