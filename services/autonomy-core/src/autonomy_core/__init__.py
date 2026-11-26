"""Autonomy Core - Main tick loop for Eidos autonomous agent."""

from autonomy_core.agenda import AgendaEngine, GoalPriority, Intent
from autonomy_core.config import AutonomyConfig
from autonomy_core.core import AutonomousCore
from autonomy_core.desire import IntrinsicDesireEngine, MotiveHierarchy
from autonomy_core.governance import EthicsGate, GovernanceEngine, ThreeFilter
from autonomy_core.mcp_client import (
    ApperceptionClient,
    PredictLearnClient,
    ReflexdClient,
)
from autonomy_core.state import StateVector
from autonomy_core.stress import StressChannel, StressDetector
from autonomy_core.tick import run_tick

__all__ = [
    "AgendaEngine",
    "ApperceptionClient",
    "AutonomousCore",
    "AutonomyConfig",
    "EthicsGate",
    "GoalPriority",
    "GovernanceEngine",
    "Intent",
    "IntrinsicDesireEngine",
    "MotiveHierarchy",
    "PredictLearnClient",
    "ReflexdClient",
    "StateVector",
    "StressChannel",
    "StressDetector",
    "ThreeFilter",
    "run_tick",
]

__version__ = "0.1.0"
