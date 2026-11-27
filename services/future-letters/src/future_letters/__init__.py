"""Future-Letters service package."""

from .config import FutureLettersConfig
from .mcp_server import mcp
from .notes import (
    append_letter,
    compact_notes,
    generate_letter_content,
    get_letters_summary,
    get_pending_letters,
    parse_letters,
)
from .pipeline import DeliveryContext, DeliveryPipeline, DeliveryResult
from .scheduler import ScheduledDelivery, TeleologicalDeliveryScheduler

__all__ = [
    "DeliveryContext",
    "DeliveryPipeline",
    "DeliveryResult",
    "FutureLettersConfig",
    "ScheduledDelivery",
    "TeleologicalDeliveryScheduler",
    "append_letter",
    "compact_notes",
    "generate_letter_content",
    "get_letters_summary",
    "get_pending_letters",
    "mcp",
    "parse_letters",
]
