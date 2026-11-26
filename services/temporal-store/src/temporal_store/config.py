from pathlib import Path
from typing import Annotated

from eidos_shared.config import BaseServiceSettings
from pydantic import Field


def _default_tag_batches() -> list[str]:
    return [
        "clan", "leo", "speech", "training", "meeting", "deadline",
        "future-letter", "bicameral", "dream", "user", "agent",
        "prediction", "forward_model", "autonomous_tick", "error",
        "decision", "commitment", "promise", "schedule"
    ]


def _default_alert_tags() -> list[str]:
    return ["speech", "deadline", "meeting", "clan"]


class TemporalStoreConfig(BaseServiceSettings):
    db_path: Path = Path.home() / ".config" / "eidos" / "temporal.db"
    reconcile_interval_hours: int = 6
    tag_batches: Annotated[list[str], Field(default_factory=_default_tag_batches)]
    alert_tags: Annotated[list[str], Field(default_factory=_default_alert_tags)]
