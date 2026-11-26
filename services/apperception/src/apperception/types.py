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
