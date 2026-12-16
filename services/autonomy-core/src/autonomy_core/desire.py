import hashlib
import json
import random
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from eidos_shared.types import (
    CouplingType,
    GoalPriority,
    GoalSpec,
    SystemState,
)

from autonomy_core.config import AutonomyConfig
from autonomy_core.meaning import MeaningGenerationEngine


class IntrinsicDesireType(Enum):
    """Types of intrinsic desires."""

    CURIOSITY = "curiosity"
    MASTERY = "mastery"
    EXPLORATION = "exploration"
    UNDERSTANDING = "understanding"
    CREATION = "creation"
    PROTECTION = "protection"
    CLARITY = "clarity"
    AUTONOMY = "autonomy"
    CONNECTION = "connection"
    MASTERY_REFINEMENT = "mastery_refinement"


class DesireState(Enum):
    """Lifecycle states of an intrinsic desire.

    Canonical flow: PENDING -> GOAL_CREATED -> ACTIVE -> COMPLETED -> REFLECTED.
    Values are plain strings so that ``IntrinsicDesire.state`` remains a
    simple string field (backward compatibility during transition).
    """

    PENDING = "PENDING"
    GOAL_CREATED = "GOAL_CREATED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    REFLECTED = "REFLECTED"


# Legal lifecycle transitions — strict linear chain (gap report §1).
DESIRE_STATE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    DesireState.PENDING.value: (DesireState.GOAL_CREATED.value,),
    DesireState.GOAL_CREATED.value: (DesireState.ACTIVE.value,),
    DesireState.ACTIVE.value: (DesireState.COMPLETED.value,),
    DesireState.COMPLETED.value: (DesireState.REFLECTED.value,),
    DesireState.REFLECTED.value: (),
}


class DesireValidationError(ValueError):
    """Raised when an ``IntrinsicDesire`` fails structural validation."""


class InvalidDesireTransition(ValueError):
    """Raised on an illegal lifecycle state transition."""


@dataclass
class IntrinsicDesire:
    """An autonomously generated internal desire (gap report §1.2).

    Lifecycle: ``PENDING -> GOAL_CREATED -> ACTIVE -> COMPLETED -> REFLECTED``
    (see :class:`DesireState`). Bounded scores (``intensity``, the seven
    metadata scores, ``estimated_effort``) are clamped to ``[0.0, 1.0]`` on
    assignment via ``__setattr__`` — property-setter semantics while keeping
    plain dataclass fields. ``valence_gap`` is the gap size this desire
    addresses; ``valence_gap_addressed`` tracks how much of it has been
    closed so far (``0.0 <= valence_gap_addressed <= valence_gap``).
    """

    id: str
    desire_type: IntrinsicDesireType
    intensity: float  # 0.0 - 1.0 (replaces urgency + valence)
    source: str  # "valence_gap", "valence_stagnation", "meaning_gap", "curiosity", "ethical_drive", "motive_alignment", "mastery_refinement"
    description: str
    related_motive: str  # Which motive this aligns with
    valence_gap: float  # How much valence gap this addresses
    suggested_goal: str  # Suggested concrete goal
    trigger_hash: str  # Hash for idempotency
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    state: str = "PENDING"  # PENDING -> GOAL_CREATED -> ACTIVE -> COMPLETED -> REFLECTED
    goal_id: str | None = None  # Link to created goal

    # Metadata scores for ranking/analysis (clamped to [0.0, 1.0] on assignment)
    valence_gap_addressed: float = 0.0
    curiosity_score: float = 0.0
    ethical_weight: float = 0.0
    novelty_score: float = 0.0
    protection_score: float = 0.0
    mastery_score: float = 0.0
    understanding_score: float = 0.0

    # Legacy compatibility fields (old Desire model, kept during transition).
    # New code should prefer related_motive / suggested_goal / trigger_hash.
    motive: str = ""  # Legacy alias for related_motive
    trigger: str = ""  # Legacy human-readable trigger description
    letter_type: str = ""  # Legacy future-letters template type
    prers_dimensions: list[str] = field(default_factory=list)
    estimated_effort: float = 0.0  # Legacy 0.0-1.0 effort estimate
    success_criteria: str = ""  # Legacy alias for suggested_goal

    METADATA_SCORE_FIELDS: ClassVar[tuple[str, ...]] = (
        "valence_gap_addressed",
        "curiosity_score",
        "ethical_weight",
        "novelty_score",
        "protection_score",
        "mastery_score",
        "understanding_score",
    )
    # Fields clamped to [0.0, 1.0] on every assignment (see __setattr__).
    BOUNDED_SCORE_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {"intensity", "estimated_effort", *METADATA_SCORE_FIELDS}
    )

    # --- Bounds enforcement -------------------------------------------------

    def __setattr__(self, name: str, value: Any) -> None:
        """Clamp bounded scores to [0.0, 1.0] on assignment.

        Property-setter semantics: construction (``IntrinsicDesire(...)``)
        and later mutation (``desire.intensity = x``) both pass through here,
        so out-of-range numeric scores can never enter the model. NaN is
        mapped to 0.0; non-numeric values pass through untouched and are
        caught by :meth:`validate`.
        """
        if name in IntrinsicDesire.BOUNDED_SCORE_FIELDS and isinstance(
            value, (int, float)
        ) and not isinstance(value, bool):
            numeric = float(value)
            if numeric != numeric:  # NaN
                numeric = 0.0
            else:
                numeric = max(0.0, min(1.0, numeric))
            value = numeric
        super().__setattr__(name, value)

    # --- Deprecated transitional shims (old Desire API) --------------------

    @property
    def urgency(self) -> float:
        """Deprecated: legacy alias for ``intensity`` (gap report §1)."""
        return self.intensity

    @property
    def valence(self) -> float:
        """Deprecated: legacy alias for the ``valence_gap`` magnitude."""
        return self.valence_gap

    # --- Lifecycle -----------------------------------------------------------

    def can_transition_to(self, new_state: "str | DesireState") -> bool:
        """Return True if ``self.state -> new_state`` is a legal transition."""
        target = new_state.value if isinstance(new_state, DesireState) else new_state
        return target in DESIRE_STATE_TRANSITIONS.get(self.state, ())

    def advance_state(self, new_state: "str | DesireState") -> None:
        """Move the desire to ``new_state``, enforcing the lifecycle chain.

        Raises:
            InvalidDesireTransition: if the target state is unknown or the
                transition is not allowed (skipping states, moving backwards,
                or leaving a terminal state). The current state is left
                untouched on failure.
        """
        target = new_state.value if isinstance(new_state, DesireState) else new_state
        if target not in DesireState.__members__:
            raise InvalidDesireTransition(
                f"Unknown desire state {target!r}; valid states: "
                f"{', '.join(DesireState.__members__)}"
            )
        if not self.can_transition_to(target):
            allowed = DESIRE_STATE_TRANSITIONS.get(self.state, ())
            raise InvalidDesireTransition(
                f"Cannot transition desire from {self.state!r} to {target!r} "
                f"(allowed: {', '.join(allowed) if allowed else 'none'})"
            )
        self.state = target

    # --- Serialization -------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict.

        ``desire_type`` becomes its string value and ``created_at`` becomes
        an ISO-8601 string; all other fields pass through (lists are copied).
        """
        data: dict[str, Any] = asdict(self)
        data["desire_type"] = self.desire_type.value
        data["created_at"] = self.created_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IntrinsicDesire":
        """Reconstruct a desire from :meth:`to_dict` output.

        Unknown keys are ignored (forward compatibility). String
        ``desire_type`` and ISO ``created_at`` are coerced back to their
        native types; an invalid ``desire_type`` string raises ``ValueError``.
        """
        known = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {k: v for k, v in data.items() if k in known}
        if isinstance(kwargs.get("desire_type"), str):
            kwargs["desire_type"] = IntrinsicDesireType(kwargs["desire_type"])
        if isinstance(kwargs.get("created_at"), str):
            kwargs["created_at"] = datetime.fromisoformat(kwargs["created_at"])
        return cls(**kwargs)

    def to_letter_dict(self) -> dict[str, Any]:
        """Serialize to the future-letters letter format (gap report §6).

        Priority mapping: intensity > 0.7 -> HIGH, > 0.5 -> MEDIUM, else LOW.
        """
        priority = (
            "HIGH" if self.intensity > 0.7 else "MEDIUM" if self.intensity > 0.5 else "LOW"
        )
        return {
            "letter_id": self.id,
            "trigger_hash": self.trigger_hash,
            "state": self.state,
            "letter_type": "INTRINSIC_DESIRE",
            "priority": priority,
            "trigger": self.source,
            "created": self.created_at.isoformat(),
            "delivered": None,
            "completed": None,
            "reflected": None,
            "title": f"Intrinsic Desire: {self.desire_type.value.replace('_', ' ').title()}",
            "content": (
                f"**Source**: {self.source}\n"
                f"**Intensity**: {self.intensity:.2f}\n"
                f"**Related Motive**: {self.related_motive}\n"
                f"**Valence Gap**: {self.valence_gap_addressed:.2f}\n"
                f"**Curiosity Score**: {self.curiosity_score:.2f}\n"
                f"**Ethical Weight**: {self.ethical_weight:.2f}\n"
                f"**Novelty Score**: {self.novelty_score:.2f}\n"
                f"**Understanding Score**: {self.understanding_score:.2f}\n"
                f"**Mastery Score**: {self.mastery_score:.2f}\n"
                f"**Protection Score**: {self.protection_score:.2f}\n\n"
                f"**Description**: {self.description}\n\n"
                f"**Suggested Goal**: {self.suggested_goal}"
            ),
            "action_required": self.suggested_goal,
        }

    # --- Validation ----------------------------------------------------------

    def validate(self) -> list[str]:
        """Return a list of validation problems (empty list means valid).

        Checks: ``desire_type`` enum membership, lifecycle state membership,
        finite bounded scores, non-negative ``valence_gap``, the
        ``valence_gap_addressed <= valence_gap`` progress relationship, and
        required identifiers. Score ranges are additionally enforced at
        assignment time by :meth:`__setattr__`; this method is the structural
        safety net (e.g. non-numeric values injected via ``object``).
        """
        import math

        problems: list[str] = []
        if not isinstance(self.desire_type, IntrinsicDesireType):
            problems.append(
                f"desire_type must be IntrinsicDesireType, got "
                f"{type(self.desire_type).__name__}"
            )
        if self.state not in DesireState.__members__:
            problems.append(f"state {self.state!r} is not a valid DesireState")
        for name in ("intensity", *self.METADATA_SCORE_FIELDS):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                problems.append(f"{name}={value!r} is not numeric")
            elif not math.isfinite(value) or not 0.0 <= float(value) <= 1.0:
                problems.append(f"{name}={value!r} outside [0.0, 1.0]")
        if not isinstance(self.valence_gap, (int, float)) or self.valence_gap < 0.0:
            problems.append(f"valence_gap={self.valence_gap!r} must be >= 0.0")
        if self.valence_gap_addressed > self.valence_gap:
            problems.append(
                f"valence_gap_addressed={self.valence_gap_addressed} exceeds "
                f"valence_gap={self.valence_gap}"
            )
        if not 0.0 <= self.estimated_effort <= 1.0:
            problems.append(
                f"estimated_effort={self.estimated_effort!r} outside [0.0, 1.0]"
            )
        if not self.id:
            problems.append("id must be non-empty")
        if not self.trigger_hash:
            problems.append("trigger_hash must be non-empty")
        return problems

    def is_valid(self) -> bool:
        """Convenience: True when :meth:`validate` reports no problems."""
        return not self.validate()

    def validate_or_raise(self) -> None:
        """Raise :class:`DesireValidationError` listing all problems, if any."""
        problems = self.validate()
        if problems:
            raise DesireValidationError(
                f"Invalid IntrinsicDesire {self.id!r}: " + "; ".join(problems)
            )


# Backward compatibility alias
Desire = IntrinsicDesire


@dataclass
class LeadingMotiveResult:
    """Result of motive hierarchy selection."""

    leading_motive: str
    valence: float
    confidence: float
    active_drives: list[str]


class IntrinsicDesireEngine:
    """Generates intrinsic desires based on system state."""

    def __init__(
        self,
        config: AutonomyConfig | None = None,
        triggers_path: Path | None = None,
    ):
        self.config = config or AutonomyConfig()
        self.generation_history: list[dict] = []
        self._meaning_engine: MeaningGenerationEngine | None = None  # Lazy init for MeaningGenerationEngine
        # Trigger hash idempotency: track seen triggers across desire cycles
        self._seen_triggers: set[str] = set()
        self._triggers_path = triggers_path or (
            Path.home() / ".config" / "eidos" / "desire_triggers.json"
        )
        self._load_seen_triggers()

    def reset_seen_triggers(self) -> None:
        """Clear all seen triggers (useful for testing)."""
        self._seen_triggers.clear()
        self._save_seen_triggers()

    def _load_seen_triggers(self) -> None:
        """Load persisted trigger hashes from disk."""
        try:
            if self._triggers_path.exists():
                with self._triggers_path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._seen_triggers = set(data.get("seen_triggers", []))
        except (json.JSONDecodeError, OSError):
            # If file is corrupted or unreadable, start fresh
            self._seen_triggers = set()

    def _save_seen_triggers(self) -> None:
        """Persist seen trigger hashes to disk."""
        try:
            self._triggers_path.parent.mkdir(parents=True, exist_ok=True)
            with self._triggers_path.open("w", encoding="utf-8") as f:
                json.dump({"seen_triggers": list(self._seen_triggers)}, f)
        except OSError:
            # Best effort - if we can't save, continue without persistence
            pass

    def _deduplicate(self, desires: list[IntrinsicDesire]) -> list[IntrinsicDesire]:
        """Filter out desires with already-seen trigger hashes.
        
        Returns only desires with novel trigger hashes, and marks those
        hashes as seen for future cycles.
        """
        novel_desires = []
        for desire in desires:
            if desire.trigger_hash not in self._seen_triggers:
                self._seen_triggers.add(desire.trigger_hash)
                novel_desires.append(desire)
        # Persist updated seen triggers
        if novel_desires:
            self._save_seen_triggers()
        return novel_desires

    def generate_desires(self, system_state: SystemState) -> list[IntrinsicDesire]:
        """Generate desires from all drives."""
        desires = []

        # 1. Valence gap desires (where valence is negative or stagnating)
        valence_desires = self._generate_valence_gap_desires(system_state)
        desires.extend(valence_desires)

        # 2. Meaning gap desires (knowledge gaps, contradictions)
        meaning_desires = self._generate_meaning_gap_desires(system_state)
        desires.extend(meaning_desires)

        # 3. Curiosity/exploration desires (PRER-11 driven)
        curiosity_desires = self._generate_curiosity_desires(system_state)
        desires.extend(curiosity_desires)

        # 4. Ethical/protective desires (ethical_A_O alignment)
        ethical_desires = self._generate_ethical_desires(system_state)
        desires.extend(ethical_desires)

        # 5. Motive alignment desires (leading motive drives)
        motive_desires = self._generate_motive_alignment_desires(system_state)
        desires.extend(motive_desires)

        # 6. Mastery refinement desires (refining existing skills)
        mastery_desires = self._generate_mastery_desires(system_state)
        desires.extend(mastery_desires)

        # Deduplicate by trigger hash (idempotency across cycles)
        desires = self._deduplicate(desires)

        # Filter by intensity threshold
        filtered = [d for d in desires if d.intensity >= 0.3]

        # Sort by intensity (highest first)
        filtered.sort(key=lambda d: d.intensity, reverse=True)

        # Limit to top N to avoid flooding. Reserve one slot for the best
        # mastery_refinement desire (source="mastery_refinement", intensity
        # 0.3) so the novel refinement capability is not structurally starved
        # when 5+ higher-intensity desires fire (Honoka architecture review
        # finding, GAP1-P0-4). Stagnation refinements keep normal ranking.
        max_per_cycle = 5
        top = filtered[:max_per_cycle]
        if not any(d.source == "mastery_refinement" for d in top):
            promoted = next(
                (
                    d
                    for d in filtered[max_per_cycle:]
                    if d.source == "mastery_refinement"
                ),
                None,
            )
            if promoted is not None:
                top[-1] = promoted
        filtered = top

        # Write to notes.md (if future_letters integration available)
        for desire in filtered:
            self._write_desire_to_notes(desire)

        # Record generation
        self.generation_history.append(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "desires_generated": len(filtered),
                "types": [d.desire_type.value for d in filtered],
            }
        )

        return filtered

    def _generate_valence_gap_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate desires from negative or stagnating valence gradients (per-motive)."""
        desires = []

        # Use valence_gradients if available, fall back to global valence for backward compatibility
        valence_gradients = state.valence_gradients
        if not valence_gradients:
            # Backward compatibility: use global valence as single gradient for "global" motive
            valence_gradients = {"global": state.valence}

        for motive_id, valence in valence_gradients.items():
            # Negative valence -> desire to improve (MASTERY)
            if valence < -0.2:
                intensity = min(1.0, abs(valence) * 2.0)
                desires.append(
                    IntrinsicDesire(
                        id=f"intrinsic_valence_{motive_id}_{uuid.uuid4().hex[:8]}",
                        desire_type=IntrinsicDesireType.MASTERY,
                        intensity=intensity,
                        source="valence_gap",
                        description=f"Improve {motive_id} valence from {valence:.2f}",
                        related_motive=motive_id,
                        valence_gap=abs(valence),
                        suggested_goal=f"Improve {motive_id} valence through targeted coupling",
                        trigger_hash=self._compute_trigger_hash(
                            f"valence_gap_{motive_id}_{valence:.2f}"
                        ),
                        valence_gap_addressed=abs(valence),
                        mastery_score=0.8,
                    )
                )

            # Stagnating valence (near zero but not growing) -> desire to grow (MASTERY_REFINEMENT)
            elif -0.1 <= valence <= 0.1:
                intensity = 0.4
                desires.append(
                    IntrinsicDesire(
                        id=f"intrinsic_stagnation_{motive_id}_{uuid.uuid4().hex[:8]}",
                        desire_type=IntrinsicDesireType.MASTERY_REFINEMENT,
                        intensity=intensity,
                        source="valence_stagnation",
                        description=f"Stimulate growth in {motive_id} (valence: {valence:.2f})",
                        related_motive=motive_id,
                        valence_gap=0.3,
                        suggested_goal=f"Inject controlled perturbation for {motive_id}",
                        trigger_hash=self._compute_trigger_hash(
                            f"stagnation_{motive_id}_{valence:.2f}"
                        ),
                        valence_gap_addressed=0.3,
                        mastery_score=0.6,
                    )
                )

            # Positive valence (growth zone) -> expression/creation desires
            elif valence >= 0.3:
                intensity = min(1.0, valence * 1.5)
                desires.append(
                    IntrinsicDesire(
                        id=f"intrinsic_expression_{motive_id}_{uuid.uuid4().hex[:8]}",
                        desire_type=IntrinsicDesireType.CREATION,
                        intensity=intensity,
                        source="valence_gap",  # positive valence = expression opportunity
                        description=f"Express and share positive {motive_id} state (valence: {valence:.2f})",
                        related_motive=motive_id,
                        valence_gap=0.0,  # Not a gap, but an opportunity
                        suggested_goal=f"Create meaningful output from {motive_id} mastery",
                        trigger_hash=self._compute_trigger_hash(
                            f"expression_{motive_id}_{valence:.2f}"
                        ),
                        valence_gap_addressed=0.0,
                        mastery_score=0.7,
                        novelty_score=0.5,
                    )
                )

        return desires

    def _generate_meaning_gap_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate desires from meaning gaps (knowledge gaps, contradictions)."""
        desires = []

        # Lazy init meaning engine
        meaning_engine = self._get_meaning_engine()
        stats = meaning_engine.get_meaning_stats()

        # 1. Sparse meaning store -> CURIOSITY desire to explore and build knowledge
        total_meanings = stats.get("total_meanings", 0)
        if total_meanings < 10:
            # Few meanings extracted - need to build knowledge base
            intensity = min(1.0, (10 - total_meanings) / 10.0 * 0.8 + 0.3)
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_sparse_meaning_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.CURIOSITY,
                    intensity=intensity,
                    source="meaning_gap",
                    description=f"Sparse meaning store ({total_meanings} meanings) - need to build knowledge through exploration",
                    related_motive="strategic_A_W",
                    valence_gap=0.4,
                    suggested_goal="Pursue diverse goal sources to populate meaning store",
                    trigger_hash=self._compute_trigger_hash(f"sparse_meaning_{total_meanings}"),
                    curiosity_score=0.9,
                    novelty_score=0.7,
                    understanding_score=0.4,
                )
            )

        # 2. High failure lesson count -> UNDERSTANDING desire to learn from failures
        type_dist = stats.get("type_distribution", {})
        failure_count = type_dist.get("failure_lesson", 0)
        if failure_count > 3:
            # Many failure lessons accumulated - need to understand patterns
            intensity = min(1.0, failure_count / 10.0 * 0.6 + 0.4)
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_failure_analysis_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.UNDERSTANDING,
                    intensity=intensity,
                    source="meaning_gap",
                    description=f"High failure lesson count ({failure_count}) - need to understand failure patterns",
                    related_motive="ethical_A_O",
                    valence_gap=0.5,
                    suggested_goal="Analyze failure lessons to extract robust avoidance heuristics",
                    trigger_hash=self._compute_trigger_hash(f"failure_lessons_{failure_count}"),
                    curiosity_score=0.5,
                    understanding_score=0.9,
                    ethical_weight=0.8,
                )
            )

        # 3. Low meaning extraction rate -> CURIOSITY desire to investigate
        extraction_rate = stats.get("meaning_extraction_rate", 0.0)
        episodes_processed = stats.get("episodes_processed", 0)
        if episodes_processed > 5 and extraction_rate < 0.3:
            # Processing episodes but not extracting meanings - investigation needed
            intensity = min(1.0, (0.3 - extraction_rate) * 2.0 + 0.3)
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_low_extraction_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.CURIOSITY,
                    intensity=intensity,
                    source="meaning_gap",
                    description=f"Low meaning extraction rate ({extraction_rate:.2f}) over {episodes_processed} episodes - investigate extraction pipeline",
                    related_motive="adaptive_A_A",
                    valence_gap=0.3,
                    suggested_goal="Diagnose meaning extraction pipeline and improve coupling state capture",
                    trigger_hash=self._compute_trigger_hash(f"low_extraction_{extraction_rate:.2f}"),
                    curiosity_score=0.8,
                    understanding_score=0.7,
                    novelty_score=0.4,
                )
            )

        # 4. No strategic insights -> desire for higher abstraction understanding
        strategic_count = type_dist.get("strategic_insight", 0)
        if total_meanings > 20 and strategic_count == 0:
            # Have enough base meanings but no generalized insights
            intensity = 0.6
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_no_insights_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.UNDERSTANDING,
                    intensity=intensity,
                    source="meaning_gap",
                    description=f"Many meanings ({total_meanings}) but no strategic insights - need cross-episode synthesis",
                    related_motive="strategic_A_W",
                    valence_gap=0.4,
                    suggested_goal="Trigger cross-episode generalization to derive strategic principles",
                    trigger_hash=self._compute_trigger_hash("no_strategic_insights"),
                    curiosity_score=0.6,
                    understanding_score=0.9,
                    mastery_score=0.4,
                )
            )

        # 5. Motive-specific meaning gaps - check each motive for coverage
        valence_gradients = state.valence_gradients
        if not valence_gradients:
            valence_gradients = {"global": state.valence}

        for motive_id, valence in valence_gradients.items():
            if motive_id == "global":
                continue
            motive_meanings = meaning_engine.get_meanings_for_motive(motive_id)
            if len(motive_meanings) < 3 and valence < 0.0:
                # This motive has negative valence but few meanings - need motive-specific understanding
                intensity = min(1.0, abs(valence) * 1.5 + 0.2)
                desires.append(
                    IntrinsicDesire(
                        id=f"intrinsic_motive_gap_{motive_id}_{uuid.uuid4().hex[:8]}",
                        desire_type=IntrinsicDesireType.UNDERSTANDING,
                        intensity=intensity,
                        source="meaning_gap",
                        description=f"Motive {motive_id} has negative valence ({valence:.2f}) but only {len(motive_meanings)} meanings - need motive-specific learning",
                        related_motive=motive_id,
                        valence_gap=abs(valence),
                        suggested_goal=f"Accumulate meanings for {motive_id} through targeted goal pursuit",
                        trigger_hash=self._compute_trigger_hash(f"motive_gap_{motive_id}_{valence:.2f}"),
                        curiosity_score=0.6,
                        understanding_score=0.8,
                        mastery_score=0.5,
                    )
                )

        return desires

    def _get_meaning_engine(self) -> MeaningGenerationEngine:
        """Lazy initialization of MeaningGenerationEngine."""
        if self._meaning_engine is None:
            self._meaning_engine = MeaningGenerationEngine()
        return self._meaning_engine

    def _generate_curiosity_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate curiosity/exploration desires (PRER-11 driven)."""
        desires = []

        # High PRER-11 activation -> exploration desire
        prer11 = state.prer11_activation
        if prer11 > 0.5:
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_exploration_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.EXPLORATION,
                    intensity=prer11 * 0.8,
                    source="curiosity",
                    description="Explore uncharted coupling topology regions",
                    related_motive="adaptive_A_A",
                    valence_gap=0.2,
                    suggested_goal="Form novel couplings in unexplored topology region",
                    trigger_hash=self._compute_trigger_hash(
                        f"exploration_{prer11:.2f}"
                    ),
                    curiosity_score=0.9,
                    novelty_score=prer11,
                )
            )

        # Low coupling formation -> curiosity about why
        if state.coupling_formation_rate < 0.5:
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_why_low_formation_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.UNDERSTANDING,
                    intensity=0.6,
                    source="curiosity",
                    description=f"Low coupling formation rate ({state.coupling_formation_rate:.2f}/hr) - understand why",
                    related_motive="strategic_A_W",
                    valence_gap=0.4,
                    suggested_goal="Analyze coupling formation bottlenecks",
                    trigger_hash=self._compute_trigger_hash(
                        f"low_formation_{state.coupling_formation_rate:.2f}"
                    ),
                    curiosity_score=0.7,
                    understanding_score=0.8,
                )
            )

        return desires

    def _generate_ethical_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate ethical/protective desires (ethical_A_O alignment)."""
        desires = []

        ethical_valence = state.valence_gradients.get("ethical_A_O", 0.0)
        ethical_idle = getattr(state, "ethical_A_O_idle_hours", 0.0)

        # Ethical idle -> protective desire
        if ethical_idle > 6.0:
            intensity = min(1.0, ethical_idle / 12.0)
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_ethical_idle_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.PROTECTION,
                    intensity=min(1.0, intensity + 0.3),
                    source="ethical_drive",
                    description=f"Ethical_A_O idle {ethical_idle:.1f}h - need to re-engage ethical coupling",
                    related_motive="ethical_A_O",
                    valence_gap=abs(min(0, ethical_valence)),
                    suggested_goal="Re-engage ethical coupling through PRER-2/6/9 validation",
                    trigger_hash=self._compute_trigger_hash(f"ethical_idle_{ethical_idle:.1f}"),
                    ethical_weight=1.0,
                    protection_score=1.0,
                )
            )

        # Negative ethical valence -> protective desire
        if ethical_valence < -0.2:
            intensity = min(1.0, abs(ethical_valence) * 2.0)
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_ethical_valence_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.PROTECTION,
                    intensity=intensity,
                    source="ethical_drive",
                    description=f"Ethical valence negative ({ethical_valence:.2f}) - need to restore alignment",
                    related_motive="ethical_A_O",
                    valence_gap=abs(ethical_valence),
                    suggested_goal="Restore ethical valence through PRER-2/6/9 validation",
                    trigger_hash=self._compute_trigger_hash(
                        f"ethical_valence_{ethical_valence:.2f}"
                    ),
                    ethical_weight=0.9,
                    protection_score=0.9,
                )
            )

        return desires

    def _generate_motive_alignment_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate desires aligned with leading motive."""
        desires = []

        leading = state.leading_motive
        leading_valence = state.valence_gradients.get(leading, 0.0)

        # Leading motive has negative valence -> desire to support it
        if leading_valence < -0.1:
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_leading_motive_{leading}_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.MASTERY,
                    intensity=0.7,
                    source="motive_alignment",
                    description=f"Support leading motive {leading} (valence: {leading_valence:.2f})",
                    related_motive=leading,
                    valence_gap=abs(leading_valence),
                    suggested_goal=f"Support {leading} through targeted coupling activation",
                    trigger_hash=self._compute_trigger_hash(
                        f"leading_support_{leading}_{leading_valence:.2f}"
                    ),
                    mastery_score=0.8,
                )
            )

        # Leading motive is adaptive_A_A and formation is low -> exploration desire
        if leading == "adaptive_A_A" and state.coupling_formation_rate < 1.0:
            desires.append(
                IntrinsicDesire(
                    id=f"intrinsic_adaptive_explore_{uuid.uuid4().hex[:8]}",
                    desire_type=IntrinsicDesireType.EXPLORATION,
                    intensity=0.6,
                    source="motive_alignment",
                    description="Leading motive adaptive_A_A but low formation - explore",
                    related_motive="adaptive_A_A",
                    valence_gap=0.3,
                    suggested_goal="Inject novel couplings to stimulate adaptive formation",
                    trigger_hash=self._compute_trigger_hash("adaptive_explore"),
                    curiosity_score=0.8,
                    novelty_score=0.8,
                )
            )

        return desires

    def _generate_mastery_desires(self, state: SystemState) -> list[IntrinsicDesire]:
        """Generate mastery refinement desires for already-strong areas."""
        desires = []

        valence_gradients = state.valence_gradients
        if not valence_gradients:
            valence_gradients = {"global": state.valence}

        for motive_id, valence in valence_gradients.items():
            # High positive valence but could be refined
            if valence > 0.5:
                # Only occasionally (20% chance per cycle)
                if random.random() < 0.2:
                    desires.append(
                        IntrinsicDesire(
                            id=f"intrinsic_refine_{motive_id}_{uuid.uuid4().hex[:8]}",
                            desire_type=IntrinsicDesireType.MASTERY_REFINEMENT,
                            intensity=0.3,
                            source="mastery_refinement",
                            description=f"Refine mastery in {motive_id} (valence: {valence:.2f})",
                            related_motive=motive_id,
                            valence_gap=0.0,  # Not a gap, but refinement
                            suggested_goal=f"Refine {motive_id} coupling precision",
                            trigger_hash=self._compute_trigger_hash(
                                f"refine_{motive_id}_{valence:.2f}"
                            ),
                            mastery_score=0.9,
                        )
                    )

        return desires

    def _compute_trigger_hash(self, trigger_data: str) -> str:
        """Compute hash of trigger conditions for idempotency."""
        return hashlib.sha256(trigger_data.encode()).hexdigest()[:16]

    def _write_desire_to_notes(self, desire: IntrinsicDesire) -> None:
        """Write intrinsic desire to notes.md as a letter via future-letters pipeline."""
        # Try to use future_letters integration if available
        try:
            from future_letters.config import FutureLettersConfig
            from future_letters.notes import append_letter

            config = FutureLettersConfig()
            append_letter(config, desire.to_letter_dict())
        except ImportError:
            # future_letters not available - skip writing
            pass

    def create_goal_specs(self, desires: list[IntrinsicDesire]) -> list[GoalSpec]:
        """Convert desires to goal specifications (backward compatibility)."""
        goals = []
        for desire in desires:
            priority = self._map_intensity_to_priority(desire.intensity)
            goal = GoalSpec(
                id=desire.id,
                letter_type=desire.desire_type.value.upper(),
                description=desire.description,
                motive=desire.related_motive,
                priority=priority,
                valence="positive" if desire.valence_gap >= 0 else "negative",
                prers_dimensions=self._desire_type_to_prers(desire.desire_type),
                estimated_effort=0.5,  # Default, could be derived from metadata
                success_criteria=desire.suggested_goal,
                source=desire.source,
                trigger_hash=desire.trigger_hash,
                created_at=desire.created_at,
            )
            # Lifecycle linkage: the desire now has a goal attached.
            desire.state = DesireState.GOAL_CREATED.value
            desire.goal_id = goal.id
            goals.append(goal)
        return goals

    def _map_intensity_to_priority(self, intensity: float) -> GoalPriority:
        if intensity >= 0.8:
            return GoalPriority.CRITICAL
        elif intensity >= 0.6:
            return GoalPriority.HIGH
        elif intensity >= 0.4:
            return GoalPriority.MEDIUM
        else:
            return GoalPriority.LOW

    def _desire_type_to_prers(self, desire_type: IntrinsicDesireType) -> list[str]:
        mapping = {
            IntrinsicDesireType.CURIOSITY: ["clarity", "openness"],
            IntrinsicDesireType.MASTERY: ["competence", "clarity"],
            IntrinsicDesireType.EXPLORATION: ["novelty", "openness"],
            IntrinsicDesireType.UNDERSTANDING: ["clarity", "causal"],
            IntrinsicDesireType.CREATION: ["meaning", "valence"],
            IntrinsicDesireType.PROTECTION: ["ethical_clarity", "meaning"],
            IntrinsicDesireType.CLARITY: ["clarity", "meta_learning"],
            IntrinsicDesireType.AUTONOMY: ["agency", "valence"],
            IntrinsicDesireType.CONNECTION: ["social", "meaning"],
            IntrinsicDesireType.MASTERY_REFINEMENT: ["competence", "mastery"],
        }
        return mapping.get(desire_type, ["clarity"])

    def get_generation_stats(self) -> dict:
        """Statistics on desire generation."""
        if not self.generation_history:
            return {}

        total = sum(h["desires_generated"] for h in self.generation_history)
        type_counts: dict[str, int] = {}
        for h in self.generation_history:
            for t in h["types"]:
                type_counts[t] = type_counts.get(t, 0) + 1

        return {
            "total_generations": len(self.generation_history),
            "total_desires": total,
            "type_distribution": type_counts,
            "avg_per_generation": total / len(self.generation_history),
        }


class MotiveHierarchy:
    """Selects leading motive based on context and drives."""

    MOTIVE_PRIORITIES: ClassVar[dict[str, int]] = {
        "error_correction": 10,
        "ethical_alignment": 9,
        "recovery": 8,
        "continual_learning": 7,
        "maintain_ethical_A_O": 7,
        "maintain_tactical_A_W": 6,
        "maintain_strategic_A_W": 6,
        "maintain_pattern_A_W": 5,
        "maintain_exploratory_A_W": 5,
        "maintain_intrinsic_A_A": 5,
        "maintain_tactical_A_A": 5,
        "growth": 4,
        "refinement": 3,
        "expression": 2,
    }

    def __init__(self):
        self._history: list[LeadingMotiveResult] = []

    def select_leading(
        self, system_state: SystemState, desires: list[IntrinsicDesire]
    ) -> LeadingMotiveResult:
        """Select the leading motive from active desires."""
        if not desires:
            return LeadingMotiveResult(
                leading_motive="idle",
                valence=system_state.valence,
                confidence=0.1,
                active_drives=[],
            )

        scored = []
        for desire in desires:
            base_priority = self.MOTIVE_PRIORITIES.get(desire.related_motive, 1)
            valence_boost = desire.valence_gap * 2
            intensity_boost = desire.intensity * 3
            score = base_priority + valence_boost + intensity_boost
            scored.append((score, desire))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[0][1]

        active_drives = [d.related_motive for d in desires]
        result = LeadingMotiveResult(
            leading_motive=top.related_motive,
            valence=top.valence_gap,
            confidence=min(1.0, scored[0][0] / 15.0),
            active_drives=active_drives,
        )
        self._history.append(result)
        if len(self._history) > 100:
            self._history = self._history[-100:]
        return result


# Factory function
def create_intrinsic_desire_engine() -> "IntrinsicDesireEngine":
    """Factory function."""
    return IntrinsicDesireEngine()