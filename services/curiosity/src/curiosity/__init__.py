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
]

__version__ = "0.1.0"