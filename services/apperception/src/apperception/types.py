from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

import numpy as np
from eidos_shared.types import (
    StressSignal,
    SystemState,
)


class ApperceptionMode(StrEnum):
    """Operating modes of apperception layer."""

    IDLE = "idle"
    PERCEIVING = "perceiving"
    SYNTHESIZING = "synthesizing"
    CRYSTALLIZING = "crystallizing"
    REFLECTING = "reflecting"


@dataclass
class ApperceptiveMass:
    chosen_family: dict[str, Any] = field(default_factory=dict)
    soul_signature: np.ndarray | None = None
    stress: StressSignal | None = None
    session_context: dict[str, Any] = field(default_factory=dict)


@dataclass
class GroundSelf:
    unity_statement: str
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class Perception:
    raw_input: str
    system_state: SystemState | None = None
    session_context: dict[str, Any] = field(default_factory=dict)


@dataclass
class ThoughtVector:
    direction: np.ndarray
    magnitude: float
    persistence: float
    ground_alignment: float
    birth_step: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class WhiteNoiseField:
    dimension: int
    field: np.ndarray


@dataclass
class CrystallizationEvent:
    thought: ThoughtVector
    timestamp: datetime = field(default_factory=datetime.now)
    validated: bool = False
    action: dict[str, Any] | None = None


@dataclass
class ApperceptionResult:
    mode: ApperceptionMode
    coherence: float
    synthesized_mass: dict[str, Any]
    stress_level: float
    # Phase 4.7 (Kantian synthesis) — optional, backward-compatible additions.
    thought_vector: "ThoughtVector | None" = None
    self_awareness_score: float = 0.0
    ground_alignment_score: float = 0.0


@dataclass
class SelfAwarenessReport:
    """Outcome of a SelfAwarenessCheck observation (Phase 4.7).

    ``coherence_score`` is the graded self-awareness signal in [0, 1];
    ``fragmentation_score`` rises when recent thought directions diverge.
    """

    coherent: bool
    coherence_score: float
    fragmentation_score: float
    magnitude_stability: float
    n_observed: int
    flags: list[str] = field(default_factory=list)


@dataclass
class GroundAlignmentReport:
    """Outcome of validating a thought vector against grounding sources.

    ``components`` maps source name -> value in [0, 1] or None when the
    source was unavailable (missing collaborator or missing evidence).
    """

    score: float
    validated: bool
    components: dict[str, float | None] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)


@dataclass
class GenerativeCandidate:
    """One MICE exploration candidate produced by ApperceptionGenerative.

    ``mice_drive`` names the generative strategy; MICE = Maximally
    Irreducible Cause-Effect Structures (identity/dream.py REM phase).
    """

    thought: ThoughtVector
    mice_drive: str
    hypothesis: str
    novelty: float
    metadata: dict[str, Any] = field(default_factory=dict)
