"""Curiosity Service - Epistemic drive and exploration goal generation for Eidos."""

from curiosity.config import CuriosityConfig, load_config
from curiosity.engine import (
    CuriosityEngine,
    ExplorationGoal,
    GoalType,
    ExplorationSource,
    NoveltyEntry,
    FrontierState,
    RelationalGap,
    SkillProgress,
    CuriosityDrive,
)
# Variant G: Bicameral integration
from curiosity.daemon import (
    CuriosityDaemon,
    NoveltyBuffer,
    RelationalGapTracker,
    CompetenceTracker,
    Hypothesis,
)

__all__ = [
    "CuriosityConfig",
    "load_config",
    "CuriosityEngine",
    "ExplorationGoal",
    "GoalType",
    "ExplorationSource",
    "NoveltyEntry",
    "FrontierState",
    "RelationalGap",
    "SkillProgress",
    "CuriosityDrive",
    # Variant G
    "CuriosityDaemon",
    "NoveltyBuffer",
    "RelationalGapTracker",
    "CompetenceTracker",
    "Hypothesis",
]

__version__ = "0.1.0"
