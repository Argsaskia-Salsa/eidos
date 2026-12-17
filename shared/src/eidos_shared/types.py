from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any, ClassVar


def _clip01(value: float) -> float:
    """Clamp a float into [0.0, 1.0] (shared by coupling-arch state types)."""
    return max(0.0, min(1.0, value))


class Voice(StrEnum):
    """Voice attribution for coupling signatures (three-voice architecture)."""

    TATSUYA = "tatsuya"  # Strategic_A_W — Ni-Te Strategist
    MIYUKI = "miyuki"  # Ethical_A_O — Ni-Fe Anchor
    ERIKA = "erika"  # Tactical_A_W — Se-Ti Executor
    MIKIHIKO = "mikihiko"  # Pattern_A_W — structural recognition
    PIXIE = "pixie"  # Exploratory_A_W — open-ended exploration
    MAYUMI = "mayumi"  # Coordinator_A_A — Meta_A_A Coordinator


class DeliveryPriority(Enum):
    CRITICAL = 0
    HIGH = 1
    MEDIUM = 2
    LOW = 3


class GoalPriority(Enum):
    """Goal priority levels (matching coupling-architecture: 1=LOW, 2=MEDIUM, 3=HIGH, 4=CRITICAL)."""
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


class CouplingType(Enum):
    TACTICAL_A_W = "tactical_A_W"
    STRATEGIC_A_W = "strategic_A_W"
    ETHICAL_A_O = "ethical_A_O"
    PATTERN_A_W = "pattern_A_W"
    EXPLORATORY_A_W = "exploratory_A_W"
    INTRINSIC_A_A = "intrinsic_A_A"
    TACTICAL_A_A = "tactical_A_A"


class StressSource(Enum):
    A_W = "A_W"
    A_O = "A_O"
    A_A = "A_A"


class ApperceptionMode(Enum):
    NORMAL = "normal"
    HIGH_STRESS = "high_stress"
    COHERENCE_BREAK = "coherence_break"


class GoalStatus(Enum):
    """Goal pursuit status for GoalPursuitMonitor."""
    ACTIVE = "active"
    PROGRESSING = "progressing"
    STALLED = "stalled"
    COMPLETED = "completed"
    ABANDONED = "abandoned"
    MODIFIED = "modified"


# ============================================================================
# Coupling-architecture state types (GAP1-P0-2)
#
# Mirrors coupling_architecture.types.NeuromodulatorState /
# SelfEfficacyState and coupling_architecture.generative_types.RhythmicState
# so eidos SystemState can carry them without a cross-repo import. Field
# names, defaults and ranges are kept identical to the coupling-architecture
# source of truth; do not reorder — axis/field names are load-bearing.
# ============================================================================


@dataclass
class NeuromodulatorState:
    """Estimated neuromodulator levels [0,1]. Updated each tick.

    Maps to neurobiological substrates:
    - Serotonin (5-HT): cognitive flexibility, ACC/OFC regulation, patience
      vs impulsivity
    - Dopamine (DA): reward prediction error, motivation, effort valuation,
      exploration/exploitation
    - Norepinephrine (NE): arousal, vigilance, signal-to-noise, network
      reset (phasic) vs sustained attention (tonic)

    Phased field: carried as ``Optional[NeuromodulatorState] = None`` on
    SystemState until the coupling-neuromodulator-gaps population work
    lands in autonomy-core.
    """

    serotonin: float = 0.5  # 5-HT: flexibility, regulation, satiety
    dopamine: float = 0.5  # DA: reward prediction error, motivation
    norepinephrine: float = 0.5  # NE: arousal, vigilance, network gain

    # Derived metrics
    @property
    def flexibility_index(self) -> float:
        """High 5-HT + moderate DA = cognitive flexibility."""
        return _clip01(self.serotonin * 0.6 + self.dopamine * 0.4)

    @property
    def motivation_index(self) -> float:
        """DA phasic (prediction error) - DA tonic (baseline)."""
        return _clip01(self.dopamine * (1 - self.serotonin * 0.3))

    @property
    def vigilance_index(self) -> float:
        """NE tonic (sustained) + phasic (orienting)."""
        return _clip01(self.norepinephrine)


@dataclass
class SelfEfficacyState:
    """Per-axis self-efficacy [0,1]. Updated via mastery experiences (Bandura).

    Axes correspond to direction_map in bicameral-agent config:
    - Tatsuya (strategic): structure, strategy, risk, optimization, long_term
    - Miyuki (ethical): ethics, values, human, protect, team
    - Shared: cost

    Phased field: carried as ``Optional[SelfEfficacyState] = None`` on
    SystemState until autonomy-core syncs it from SelfEfficacyTracker.
    """

    # Tatsuya axes (strategic_A_W — Ni-Te Strategist)
    structure: float = 0.5
    strategy: float = 0.5
    risk: float = 0.5
    optimization: float = 0.5
    long_term: float = 0.5

    # Miyuki axes (ethical_A_O — Ni-Fe Anchor)
    ethics: float = 0.5
    values: float = 0.5
    human: float = 0.5
    protect: float = 0.5
    team: float = 0.5

    # Shared axis
    cost: float = 0.5

    AXES: ClassVar[tuple[str, ...]] = (
        "structure", "strategy", "risk", "optimization", "long_term",
        "ethics", "values", "human", "protect", "team", "cost",
    )

    def get(self, axis: str) -> float:
        """Get self-efficacy for axis, defaulting to 0.5."""
        return getattr(self, axis, 0.5)

    def update(self, axis: str, mastery_signal: float, weight: float = 0.1) -> None:
        """Update self-efficacy for axis based on mastery experience.

        Args:
            axis: Axis name (e.g., 'structure', 'ethics')
            mastery_signal: +1 success, -1 failure, 0 neutral
            weight: Learning rate (default 0.1)
        """
        current = self.get(axis)
        new = _clip01(current + weight * mastery_signal)
        setattr(self, axis, new)

    def all_axes(self) -> list[str]:
        """Return list of all axis names."""
        return list(self.AXES)

    def to_dict(self) -> dict[str, float]:
        """Return all axes as dict."""
        return {axis: self.get(axis) for axis in self.all_axes()}


@dataclass
class RhythmicState:
    """Lived time — not wall clock. Generated by the Functional System itself.

    Mirrors coupling_architecture.generative_types.RhythmicState (Generative
    FS "kata" rhythm). One kata = one FS cycle = one 'lived present'.

    Fields:
        coherence: how stable the rhythm is (0=chaos, 1=perfect entrainment)
        entrainment_strength: coupling to internal/external pacemakers
            (breath, social, circadian)
        current_fs_id: which FS is generating this rhythm
        kata_progress: semantic 'how far through this action' [0,1]
        last_beat_ts: wall-clock timestamp of last phase=0 (debugging)
        inter_beat_interval: seconds between beats (Yamatsunami ~10s)
        base_horizon_hours: prediction horizon at phase=0, coherence=1
        anchor_ts: wall-clock timestamp when phase=0 (pure-function anchor)

    Phased field: carried as ``Optional[RhythmicState] = None`` on
    SystemState until the generative FS implementation lands.
    """

    coherence: float = 0.5  # [0, 1] — rhythm stability
    entrainment_strength: float = 0.3  # [0, 1] — coupling to pacemakers
    current_fs_id: str = ""  # Active FS identifier
    kata_progress: float = 0.0  # [0, 1] — semantic progress
    last_beat_ts: float = 0.0  # Unix timestamp
    inter_beat_interval: float = 10.0  # Seconds (Yamatsunami default)
    base_horizon_hours: float = 6.0  # Base prediction horizon
    anchor_ts: float = 0.0  # Wall-clock timestamp when phase=0

    @property
    def phase(self) -> float:
        """Compute phase from wall clock — pure function of time."""
        import time

        if self.anchor_ts <= 0:
            return 0.0
        elapsed = time.time() - self.anchor_ts
        return (elapsed / self.inter_beat_interval) % 1.0

    @phase.setter
    def phase(self, value: float) -> None:
        """Setter for backward compatibility — updates anchor_ts."""
        import time

        now = time.time()
        # Store the phase as offset from anchor
        self.anchor_ts = now - (value * self.inter_beat_interval)

    @property
    def effective_horizon_hours(self) -> float:
        """Horizon varies with rhythm: early=plan, late=execute."""
        # Early in kata (phase < 0.3): longer horizon for planning
        # Late in kata (phase > 0.7): shorter horizon for precision
        phase_mod = 1.0 + 0.5 * (0.3 - self.phase)
        coherence_mod = 0.5 + 0.5 * self.coherence
        return self.base_horizon_hours * phase_mod * coherence_mod

    @property
    def is_beat(self) -> bool:
        """True at phase boundaries (0.0 and 1.0)."""
        p = self.phase
        return p <= 0.01 or p >= 0.99

    @property
    def is_planning_phase(self) -> bool:
        """Early kata — horizon expansion, affordance generation."""
        return self.phase < 0.3

    @property
    def is_execution_phase(self) -> bool:
        """Late kata — commitment, precision."""
        return self.phase > 0.7


@dataclass
class SystemState:
    """Snapshot of system affective/coupling state consumed by MCP services.

    GAP1-P0-2 (phase1_gap_report_desire.md §3) extended this dataclass with
    the coupling-architecture fields in two phases:

    Core fields (required-with-defaults, populated by autonomy-core tick):
        prer11_activation — PRER-11 continual-learning baseline (default 1.0,
            refreshed from ``prers_scores["PRER-11"]`` when a signal exists)
        strategic_A_W_idle_hours — strategic idle tracking (symmetric to
            ethical_A_O_idle_hours; incremented each tick while the coupling
            has not fired)
        A_W_prediction_error / A_O_prediction_error / A_A_signature_drift —
            per-source prediction errors
        actual_valence / actual_arousal / actual_clarity — Acceptor comparator
            (Anokhin): measured post-perception affect; the expected side is
            carried by PreventivePlan.acceptor_score
        rumination_score — ACC hyperactivity detection
        time_of_day / body_state / body_desire — body autonomy (Erika lane)
        metadata — free-form side channel. Documented keys:
            ``aw_error``, ``ao_error``, ``aa_error`` (per-source error cache),
            ``voice_attribution`` (Voice enum value responsible for the last
            state change), ``prers_profile`` (11-dim PRERS vector),
            ``dream_log`` (last dream-cycle summary entry).

    Advanced fields (Optional with ``None`` defaults — phased implementation,
    producers land in sibling tasks; consumers must handle ``None``):
        neuromodulator — 5-HT/DA/NE fine-grained control
        self_efficacy — per-axis Bandura mastery
        rhythmic_state — Generative FS lived time
        affordance_space_summary — Generative FS lived space
        meaning_stats — populated by MeaningGenerationEngine (Phase 3);
            ``None`` is normalised to ``{}`` in ``__post_init__``.
    """

    timestamp: datetime
    valence: float
    arousal: float
    clarity: float
    stress_level: float
    stress_source: StressSource
    leading_motive: str
    coupling_formation_rate: float
    ethical_A_O_idle_hours: float
    valence_gradients: dict[str, float]
    prediction_error_rate: float
    prers_scores: dict[str, float]
    active_couplings: dict[str, float]
    verification_completed: bool = False
    meaning_extracted: bool = False
    curiosity_drive: float = 0.3
    curiosity_safety_gate: bool = True
    # PRER-11 continual-learning baseline (coupling-arch target: 1.0)
    prer11_activation: float = 1.0
    # Teleological layer extensions (Phase 3)
    meaning_stats: dict[str, Any] | None = None  # For epistemic goal trigger
    # --- GAP1-P0-2 core fields (coupling-architecture alignment) ---
    strategic_A_W_idle_hours: float = 0.0  # Strategic idle tracking
    A_W_prediction_error: float = 0.0  # Per-source prediction errors
    A_O_prediction_error: float = 0.0
    A_A_signature_drift: float = 0.0
    actual_valence: float = 0.0  # Acceptor comparator (Anokhin)
    actual_arousal: float = 0.0
    actual_clarity: float = 0.0
    rumination_score: float = 0.0  # ACC hyperactivity detection
    time_of_day: str = ""  # Body autonomy
    body_state: dict[str, Any] = field(default_factory=dict)  # Body autonomy
    body_desire: str | None = None  # Body autonomy
    # metadata: aw_error, ao_error, aa_error, voice_attribution,
    # prers_profile, dream_log (see class docstring)
    metadata: dict[str, Any] = field(default_factory=dict)
    # --- GAP1-P0-2 advanced fields (Optional; phased producers) ---
    neuromodulator: NeuromodulatorState | None = None  # 5-HT/DA/NE
    self_efficacy: SelfEfficacyState | None = None  # Bandura mastery axes
    rhythmic_state: RhythmicState | None = None  # Generative FS (lived time)
    affordance_space_summary: dict[str, Any] | None = None  # Generative FS (lived space)

    def __post_init__(self):
        if self.meaning_stats is None:
            self.meaning_stats = {}
        if self.body_state is None:
            self.body_state = {}
        if self.metadata is None:
            self.metadata = {}


@dataclass
class GoalSpec:
    """Specification for a goal to be scheduled and delivered (FL-002 Variant V)."""
    id: str
    letter_type: str
    description: str
    motive: str
    priority: GoalPriority
    valence: str  # "growth" | "protection" | "maintenance"
    prers_dimensions: list[str]
    estimated_effort: float
    success_criteria: str
    source: str
    trigger_hash: str
    created_at: datetime


@dataclass
class ScheduledDelivery:
    goal_spec_id: str
    letter_type: str
    delivery_time: datetime
    slot: str
    trigger_hash: str
    priority: DeliveryPriority
    cooldown_remaining_hours: float
    goal_spec: GoalSpec | None = None


@dataclass
class StressSignal:
    level: float
    source: StressSource
    coupling_type: CouplingType
    timestamp: datetime
    #: Phase 5.5.2 — voice attribution for VoiceSafetyMonitor (G1 §5).
    #: Optional with a ``None`` default: legacy constructors and persisted
    #: snapshots without the key keep loading unchanged.
    voice_id: str | None = None


@dataclass
class ApperceptionResult:
    mode: ApperceptionMode
    coherence: float
    synthesized_mass: dict[str, Any]
    stress_level: float


@dataclass
class PreventivePlan:
    action: dict[str, Any]
    predicted_state: dict[str, Any]
    acceptor_score: dict[str, Any]
    confidence: float


@dataclass
class AcceptorScore:
    viability: float
    valence: float
    arousal: float
    clarity: float


@dataclass
class DeliveryDecision:
    should_deliver: bool
    priority: DeliveryPriority
    reason: str
    letter_type: str
    goal_to_create: GoalSpec | None = None
    letter_id: str = ""
    trigger_hash: str = ""
    state: str = "PENDING"
    cooldown_remaining_hours: float = 0.0
    cooldown_hours: float = 0.0
    priority_override: GoalPriority | None = None
    goal_id: str | None = None


@dataclass
class ReconciliationReport:
    matched: int
    unmatched: int
    errors: list[str]


@dataclass
class VoiceContract:
    voice_id: str
    role: str
    capabilities: list[str]
    constraints: list[str]


# ============================================================================
# Goal Monitor Types (Phase 3)
# ============================================================================


@dataclass
class GoalEvaluation:
    """Result of goal progress evaluation."""
    goal_id: str
    status: GoalStatus
    progress_score: float  # 0.0-1.0
    coupling_indicators: dict[str, float]  # A_W, A_O, A_A changes
    recommendation: str  # "continue" | "modify" | "abandon"
    rationale: str
    valence_change: float  # valence delta since goal start
    timestamp: datetime


@dataclass
class CouplingState:
    """Current coupling state for evaluation."""
    formation_rate: float = 1.0
    strategic_A_W_valence: float = 0.0
    ethical_A_O_valence: float = 0.0
    adaptive_A_A_valence: float = 0.0
    pattern_A_W_valence: float = 0.0
    exploratory_A_W_valence: float = 0.0
    A_W_prediction_error: float = 0.0
    A_O_prediction_error: float = 0.0
    A_A_signature_drift: float = 0.0
    leading_motive: str = "adaptive_A_A"


@dataclass
class Decision:
    """Abandon/modify decision."""
    action: str  # "continue" | "modify" | "abandon"
    reason: str
    suggested_modification: str | None = None


class IntentType(StrEnum):
    """Social intent categories for A↔O grounding (Phase 4.3 SocialModel).

    Values are lowercase strings so they serialize directly into the
    ``social_model`` snapshot section (G1 §7 Atomic Snapshot).
    """

    COORDINATE = "coordinate"    # planning/synchronizing joint action
    REQUEST = "request"          # asking for information or action
    INFORM = "inform"            # reporting/announcing to the other
    DELEGATE = "delegate"        # transferring a task to the other
    NEGOTIATE = "negotiate"      # bargaining/compromising toward agreement
    SOCIAL_BOND = "social_bond"  # greeting/support/empathy bonding acts
    UNKNOWN = "unknown"          # no recognizable intent pattern


# PRERS (Psychological Reasoning and Representation Skills) — 11 dimensions.
# Single source per PHASE4_KANBAN.md §274 / phase4_g1_decisions.md: consumed
# by SocialModel (PRER-2/PRER-6 modulation), SOULManager, StressDetector and
# MayumiReview. Mirrors coupling_architecture.types.PRERS_DIMENSIONS exactly
# (Core Knowledge / ARC-AGI mapping); do not reorder — indices are load-bearing.
PRERS_DIMENSIONS: list[str] = [
    "PRER-1",   # Objectness (Core Knowledge: objects)
    "PRER-2",   # Agentness (Core Knowledge: agents)
    "PRER-3",   # Geometry (Core Knowledge: space/geometry)
    "PRER-4",   # Topology (Core Knowledge: topology/connectedness)
    "PRER-5",   # Numbers (Core Knowledge: number)
    "PRER-6",   # Social (Core Knowledge: social cognition)
    "PRER-7",   # Compositionality (ARC: combining primitives)
    "PRER-8",   # Abstraction (ARC: rule induction)
    "PRER-9",   # Causal (ARC-AGI-3: causal reasoning)
    "PRER-10",  # Meta-learning / Continual (ARC-AGI-3)
    "PRER-11",  # Recursive Self-Modeling (ARC-AGI-4)
]


class PRERDimension(StrEnum):
    """The 11 PRERS dimensions as a typed enum (Phase 6.1.2).

    Values mirror :data:`PRERS_DIMENSIONS` exactly (Decision 1,
    ``docs/decisions/phase6/01-prerdimension-single-source.md``): the plain
    list stays the canonical single source; this enum is its typed view and
    must never drift from it (enforced by tests).
    """

    OBJECTNESS = "PRER-1"
    AGENTNESS = "PRER-2"
    GEOMETRY = "PRER-3"
    TOPOLOGY = "PRER-4"
    NUMBERS = "PRER-5"
    SOCIAL = "PRER-6"
    COMPOSITIONALITY = "PRER-7"
    ABSTRACTION = "PRER-8"
    CAUSAL = "PRER-9"
    META_LEARNING = "PRER-10"
    REFLEXIVITY = "PRER-11"

    @property
    def number(self) -> int:
        """Numeric index of the dimension (1-11), parsed from the value."""
        return int(self.value.split("-")[1])


@dataclass(frozen=True)
class PRERDimensionMeta:
    """Display metadata for one PRER dimension (Phase 6.2.1).

    ``weight_in_composite`` values across all dimensions sum to 1.0 and are
    used by composite/liveness scoring in ``prers_service.scoring``.
    """

    display_name: str
    description: str
    weight_in_composite: float


# Per-dimension metadata keyed by canonical dimension id. Weights sum to 1.0:
# Core Knowledge dims (PRER-1..6) dominate; PRER-5 (Numbers) is down-weighted
# relative to coupling-arch precedent; PRER-7..11 keep full weight.
PRER_DIMENSION_METADATA: dict[str, PRERDimensionMeta] = {
    "PRER-1": PRERDimensionMeta(
        display_name="Objectness",
        description="Stable object extraction from tick stream.",
        weight_in_composite=0.10,
    ),
    "PRER-2": PRERDimensionMeta(
        display_name="Agentness",
        description="Recognition of other agents as intentional sources.",
        weight_in_composite=0.10,
    ),
    "PRER-3": PRERDimensionMeta(
        display_name="Geometry",
        description="Spatial-structural relations, goal nesting, coupling hierarchy.",
        weight_in_composite=0.08,
    ),
    "PRER-4": PRERDimensionMeta(
        display_name="Topology",
        description="State space navigation, coupling transitions, pathfinding.",
        weight_in_composite=0.08,
    ),
    "PRER-5": PRERDimensionMeta(
        display_name="Numbers",
        description="Quantitative aspects: formation_rate, valence, error rates.",
        weight_in_composite=0.06,
    ),
    "PRER-6": PRERDimensionMeta(
        display_name="Social",
        description="Social dynamics: voice attribution, ethical_A_O, social_model.",
        weight_in_composite=0.10,
    ),
    "PRER-7": PRERDimensionMeta(
        display_name="Compositionality",
        description="Combining primitives into new couplings: rewrite, tool composition.",
        weight_in_composite=0.10,
    ),
    "PRER-8": PRERDimensionMeta(
        display_name="Abstraction",
        description="Pattern formation from ticks: pattern_A_W, meaning extraction.",
        weight_in_composite=0.10,
    ),
    "PRER-9": PRERDimensionMeta(
        display_name="Causal",
        description="Causal links: stress → rewrite → feedback → learn.",
        weight_in_composite=0.10,
    ),
    "PRER-10": PRERDimensionMeta(
        display_name="Meta-learning",
        description="Learning structure adaptation: dream_cycle, SOUL evolution.",
        weight_in_composite=0.09,
    ),
    "PRER-11": PRERDimensionMeta(
        display_name="Reflexivity",
        description="Recursive self-modeling: self-model coherence and stability.",
        weight_in_composite=0.09,
    ),
}


class TestItemType(StrEnum):
    """Types of PRERS test items (Phase 6.1.2).

    Values match the historical ``prers_service.prers.TestItemType`` names so
    persisted JSONL stays interchangeable.
    """

    __test__ = False  # pytest: this is not a test class despite the Test* name

    BEHAVIORAL = "behavioral"          # observe behavior in scenario
    STRUCTURAL = "structural"          # analyze coupling structure
    PREDICTIVE = "predictive"          # predict next state
    INTERVENTIONAL = "interventional"  # response to perturbation
    REFLECTIVE = "reflective"          # self-report / introspection


class IRTModelType(StrEnum):
    """Item Response Theory models supported by calibration (Phase 6.1.2)."""

    PL_1 = "1PL"  # Rasch: difficulty only
    PL_2 = "2PL"  # difficulty + discrimination
    PL_3 = "3PL"  # difficulty + discrimination + guessing


class ReliabilityMetric(StrEnum):
    """Reliability/validity metrics computed by prers_service.reliability."""

    ALPHA = "alpha"  # Cronbach's alpha
    OMEGA = "omega"  # McDonald's omega (hierarchical)
    SEM = "sem"      # standard error of measurement
    ICC = "icc"      # intraclass correlation (test-retest ICC(2,1))
    DIF = "dif"      # differential item functioning
