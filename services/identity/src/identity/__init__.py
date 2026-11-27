"""Eidos Identity Service - SoulManager + Bicameral + DreamCycle."""

from identity.bicameral import BicameralOrchestrator, SynthesisResult
from identity.config import IdentityConfig
from identity.dream import DreamCycle, DreamResult
from identity.soul import SoulManager
from identity.voices.base import BaseVoice, DeliberationResult

__all__ = [
    "BaseVoice",
    "BicameralOrchestrator",
    "DeliberationResult",
    "DreamCycle",
    "DreamResult",
    "IdentityConfig",
    "SoulManager",
    "SynthesisResult",
]
