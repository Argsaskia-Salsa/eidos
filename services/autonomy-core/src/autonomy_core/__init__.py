"""Autonomy Core - Main tick loop for Eidos autonomous agent."""

from autonomy_core.agenda import (
    AgendaEngine,
    AgendaAction,
    AgendaGoal,
    ActionType,
    GoalPriority,
    Intent,
    IntentStatus,
    create_agenda_engine,
)
from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore
from autonomy_core.desire import IntrinsicDesireEngine
from autonomy_core.governance import EthicsGate, GovernanceEngine, ThreeFilter
from autonomy_core.motive import MotiveHierarchy
from autonomy_core.meaning import (
    NO_SELF_MODIFICATION,
    Episode,
    Meaning,
    MeaningGenerationEngine,
    MeaningType,
    check_meaning_extraction_invariant,
    create_episode,
    create_meaning,
    create_meaning_engine,
    extract_meaning_from_episode,
    integrate_meaning_into_hierarchy,
    _determine_meaning_type,
)
from autonomy_core.mcp_client import (
    ApperceptionClient,
    PredictLearnClient,
    ReflexdClient,
)
from autonomy_core.state import StateVector
from autonomy_core.stress import StressChannel, StressDetector
from autonomy_core.tick import run_tick

__all__ = [
    "NO_SELF_MODIFICATION",
    "AgendaEngine",
    "ApperceptionClient",
    "AutonomousCore",
    "AutonomyConfig",
    "Episode",
    "EthicsGate",
    "GoalPriority",
    "GovernanceEngine",
    "Intent",
    "IntrinsicDesireEngine",
    "Meaning",
    "MeaningGenerationEngine",
    "MeaningType",
    "MotiveHierarchy",
    "PredictLearnClient",
    "ReflexdClient",
    "StateVector",
    "StressChannel",
    "StressDetector",
    "ThreeFilter",
    "_determine_meaning_type",
    "check_meaning_extraction_invariant",
    "create_episode",
    "create_meaning",
    "create_meaning_engine",
    "extract_meaning_from_episode",
    "integrate_meaning_into_hierarchy",
    "run_tick",
]

__version__ = "0.1.0"
