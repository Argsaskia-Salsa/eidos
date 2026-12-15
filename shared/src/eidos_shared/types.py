from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any, Optional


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


@dataclass
class SystemState:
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
    prer11_activation: float = 0.0
    # Teleological layer extensions (Phase 3)
    meaning_stats: Optional[dict[str, Any]] = None  # For epistemic goal trigger

    def __post_init__(self):
        if self.meaning_stats is None:
            self.meaning_stats = {}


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
