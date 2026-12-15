"""Eidos Identity Service - SoulManager + Bicameral + DreamCycle."""

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.rewiring import (
    RewireProposal,
    RewireResult,
    RewiringMetrics,
    get_metrics,
    export_metrics,
    import_metrics,
)
from identity.soul import SoulManager
from identity.soul_manager import SOULManager
from identity.voices.base import BaseVoice, DeliberationResult

__all__ = [
    "BaseVoice",
    "BicameralOrchestrator",
    "DeliberationResult",
    "DreamCycle",
    "DreamResult",
    "IdentityConfig",
    "RewireProposal",
    "RewireResult",
    "RewiringMetrics",
    "get_metrics",
    "export_metrics",
    "import_metrics",
    "SOULManager",
    "SoulManager",
    "SynthesisResult",
]
