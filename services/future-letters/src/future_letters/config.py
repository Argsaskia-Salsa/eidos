from __future__ import annotations

from datetime import time
from pathlib import Path

from eidos_shared.config import BaseServiceSettings
from pydantic import Field

try:
    from gateway.config import GatewayConfig
    GATEWAY_CONFIG_AVAILABLE = True
except ImportError:
    GatewayConfig = None
    GATEWAY_CONFIG_AVAILABLE = False


class FutureLettersConfig(BaseServiceSettings):
    """Configuration for Future-Letters service."""

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "case_sensitive": False,
        "env_prefix": "FUTURE_LETTERS_",
    }

    notes_path: Path = Field(
        default=Path.home() / ".config" / "eidos" / "future-letters" / "notes.md",
        description="Path to notes.md file",
    )
    session_context_dir: Path = Field(
        default=Path.home() / ".hermes" / "session_context",
        description="Directory for session context files",
    )
    verification_file: str = Field(
        default="future_letters_verification.md",
        description="Pre-session verification output file name",
    )
    scheduled_times: list[time] = Field(
        default=[time(8, 0), time(14, 0), time(20, 0)],
        description="Scheduled delivery times (UTC)",
    )
    window_minutes: int = Field(
        default=30,
        description="Delivery window in minutes around scheduled time",
    )
    cooldown_hours: dict[str, int] = Field(
        default={
            "self_diagnostic": 12,
            "strategic_intervention": 6,
            "strategic_perturbation": 4,
            "valence_recovery": 3,
            "error_pressure_report": 2,
            "verification_report": 1,
            "meaning_sharing": 6,
            "scheduled": 5,
        },
        description="Cooldown hours per letter type",
    )
    compact_max_delivered_keep: int = Field(
        default=50,
        description="Maximum delivered letters to keep during compaction",
    )
    compact_max_total_size_kb: int = Field(
        default=8,
        description="Maximum total notes.md size in KB",
    )
    compact_max_age_days: int = Field(
        default=30,
        description="Maximum age in days for non-pending letters",
    )
    metrics_enabled: bool = Field(
        default=True,
        description="Enable delivery metrics logging",
    )
    metrics_path: Path = Field(
        default=Path.home() / ".config" / "eidos" / "metrics" / "future_letters_delivery.jsonl",
        description="Path to metrics JSONL file",
    )
    max_hours_without_delivery: int = Field(
        default=24,
        description="Force delivery if no delivery for this many hours",
    )
    llm_gateway_url: str = Field(
        default="http://localhost:8768/mcp",
        description="URL for LLM Gateway MCP server (legacy, kept for compat)",
    )

    def create_gateway_config(self) -> "GatewayConfig":
        """Create GatewayConfig for in-process LLMGateway."""
        if not GATEWAY_CONFIG_AVAILABLE:
            raise RuntimeError("eidos-gateway not installed. Run: pip install -e ../eidos-gateway")
        return GatewayConfig()
