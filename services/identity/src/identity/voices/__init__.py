"""Voice implementations for Bicameral deliberation."""

from identity.voices.base import BaseVoice, DeliberationResult
from identity.voices.erika import ErikaVoice
from identity.voices.mikihiko import MikihikoVoice
from identity.voices.miyuki import MiyukiVoice
from identity.voices.pixie import PixieVoice
from identity.voices.tatsuya import TatsuyaVoice

__all__ = [
    "BaseVoice",
    "DeliberationResult",
    "ErikaVoice",
    "MikihikoVoice",
    "MiyukiVoice",
    "PixieVoice",
    "TatsuyaVoice",
]
