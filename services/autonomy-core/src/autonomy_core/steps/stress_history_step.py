"""STRESS_HISTORY Step — per-tick stress persistence (Phase 8C-2).

Port of the inline stress history persistence from TickPipeline.execute_tick.
Fail-soft: a store problem never fails the tick.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class StressHistoryResult:
    """Result of the STRESS_HISTORY step."""

    written: bool
    tick_id: int = 0
    reason: str = ""
    """'written' | 'no_writer' | 'write_failed'."""


class StressHistoryStep:
    """STRESS_HISTORY: persist one stress row per tick at the SCAN boundary.

    Responsibilities:
    - Write stress signal + channel levels to temporal store
    - Fail-soft: log warnings, never raise into the tick
    - No-op when no writer is configured
    """

    def __init__(
        self,
        stress_history_writer: Any | None = None,
    ) -> None:
        """
        Args:
            stress_history_writer: instance with ``write_tick(tick_id, stress, channel_levels)``
                method (e.g., StressHistoryWriter). When None, step is a no-op.
        """
        self._writer = stress_history_writer

    async def execute(
        self,
        tick_id: int,
        stress: Any,
        channel_levels: dict[str, float] | None = None,
    ) -> StressHistoryResult:
        """Run the STRESS_HISTORY step.

        Args:
            tick_id: current tick number (1-based).
            stress: StressSignal from SCAN.
            channel_levels: optional channel breakdown from ScanResult.
        """
        if self._writer is None:
            return StressHistoryResult(
                written=False,
                tick_id=tick_id,
                reason="no_writer",
            )

        try:
            await self._writer.write_tick(
                tick_id=tick_id,
                stress=stress,
                channel_levels=channel_levels,
            )
            return StressHistoryResult(
                written=True,
                tick_id=tick_id,
                reason="written",
            )
        except Exception as exc:
            logger.warning(
                "StressHistoryStep: tick %d write failed: %s",
                tick_id,
                exc,
            )
            return StressHistoryResult(
                written=False,
                tick_id=tick_id,
                reason="write_failed",
            )


__all__ = ["StressHistoryStep", "StressHistoryResult"]