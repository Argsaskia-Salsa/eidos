"""Eidos Identity Service - SoulManager + Bicameral + DreamCycle."""

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.dream_phase4 import Phase4DreamIntegration, Phase4DreamOutcome
from identity.mayumi_review import MayumiReview, ReviewDecision, ReviewResult
from identity.rewiring import (
    RewireProposal,
    RewireResult,
    RewiringMetrics,
    export_metrics,
    get_metrics,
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
    "MayumiReview",
    "Phase4DreamIntegration",
    "Phase4DreamOutcome",
    "ReviewDecision",
    "ReviewResult",
    "RewireProposal",
    "RewireResult",
    "RewiringMetrics",
    "SOULManager",
    "SoulManager",
    "SynthesisResult",
    "export_metrics",
    "get_metrics",
    "import_metrics",
]
