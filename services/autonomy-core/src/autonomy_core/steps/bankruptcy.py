"""Architectural bankruptcy gate — port of the source hard gate.

Support module for Epic 7.2 (used by :class:`GoalStep` per acceptance 7.2.5
and by the Epic 7.3 TickPipeline to skip GOAL/PRIORITIZE/REALITY_TEST/
ACTIVATE).

Source semantics (``autonomous_v2/core/state_manager.py``): when the coupling
formation rate is ABOVE ``0.5``/hr while the meaning store is EMPTY and no
formation has occurred for more than 24h, the architecture is *bankrupt* —
couplings form but nothing is consolidated into meaning. Goal generation is
suspended (fail-closed) until a consolidation proof exists.

Note on threshold direction: eidos ``thresholds.yaml`` comments the
``bankruptcy.formation_rate_min`` key as "below this + no meanings =
bankruptcy risk", while the source gate triggers on ``rate > 0.5``. The
SOURCE code is authoritative for the port (formations happening but nothing
consolidated); the numeric value (0.5) is identical in both. Flagged for G2
review.

Secondary signal: a bankrupt :class:`GenerativeFS` (survival_score < 0.3
after > 3 cycles, Anokhin: an FS that cannot generate positive valence)
also suspends goal generation for its cycle.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

from .constants import (
    BANKRUPTCY_FORMATION_RATE_MIN,
    BANKRUPTCY_IDLE_HOURS_MAX,
    BANKRUPTCY_MEANING_STORE_MIN,
)

logger = logging.getLogger(__name__)


@dataclass
class BankruptcyDecision:
    """Verdict of the bankruptcy gate for one evaluation."""

    bankrupt: bool
    reason: str = ""
    formation_rate: float = 0.0
    meanings_extracted: int = 0
    idle_hours: float = 0.0
    fs_bankrupt: bool = False


def _config_section(config: Any, name: str) -> dict[str, Any]:
    """Read a thresholds section from a duck-typed config (fail-soft)."""
    if config is None:
        return {}
    section = config.get(name) if isinstance(config, dict) else getattr(config, name, None)
    if isinstance(section, dict):
        return section
    # eidos AutonomyConfig exposes property accessors returning dicts
    try:
        loader = getattr(config, "load_thresholds", None)
        if callable(loader):
            loaded = loader()
            if isinstance(loaded, dict) and isinstance(loaded.get(name), dict):
                return loaded[name]
    except Exception:  # pragma: no cover - fail-soft
        pass
    return {}


class BankruptcyGate:
    """Hard gate: suspend goal generation on architectural bankruptcy.

    Args:
        config: optional duck-typed config exposing ``bankruptcy`` /
            ``formation_thresholds`` threshold sections (eidos
            ``AutonomyConfig`` or a plain dict).
        formation_stats_fn: callable returning the coupling monitor's
            formation stats dict (``rate_per_hour``, ``idle_hours``).
        meaning_count_fn: callable returning the extracted-meaning count.
        formation_rate_threshold: override for the source ``> 0.5`` trigger.
        idle_hours_max: override for the 24h idle trigger.
        meaning_store_min: meanings below this count count as "empty"
            (source: ``== 0``; eidos yaml: ``meaning_store_min: 1``).
    """

    def __init__(
        self,
        config: Any | None = None,
        formation_stats_fn: Callable[[], dict[str, Any]] | None = None,
        meaning_count_fn: Callable[[], int] | None = None,
        formation_rate_threshold: float | None = None,
        idle_hours_max: float | None = None,
        meaning_store_min: int | None = None,
    ) -> None:
        bankruptcy_cfg = _config_section(config, "bankruptcy")
        self.formation_stats_fn = formation_stats_fn
        self.meaning_count_fn = meaning_count_fn
        self.formation_rate_threshold = (
            formation_rate_threshold
            if formation_rate_threshold is not None
            else float(
                bankruptcy_cfg.get(
                    "formation_rate_min", BANKRUPTCY_FORMATION_RATE_MIN
                )
            )
        )
        self.idle_hours_max = (
            idle_hours_max
            if idle_hours_max is not None
            else float(bankruptcy_cfg.get("idle_hours_max", BANKRUPTCY_IDLE_HOURS_MAX))
        )
        self.meaning_store_min = (
            meaning_store_min
            if meaning_store_min is not None
            else int(bankruptcy_cfg.get("meaning_store_min", BANKRUPTCY_MEANING_STORE_MIN))
        )

    def evaluate(
        self,
        formation_stats: dict[str, Any] | None = None,
        meanings_extracted: int | None = None,
        idle_hours: float | None = None,
        generative_fs: Any | None = None,
    ) -> BankruptcyDecision:
        """Evaluate the gate. Explicit arguments win over injected providers.

        Args:
            formation_stats: ``{"rate_per_hour": float, "idle_hours": float}``
                (CouplingMonitor.get_formation_rate shape).
            meanings_extracted: meaning-store count.
            idle_hours: explicit idle-hours override.
            generative_fs: optional GenerativeFS whose ``is_bankrupt``
                property is the secondary (Anokhin) signal.
        """
        if formation_stats is None and self.formation_stats_fn is not None:
            try:
                formation_stats = self.formation_stats_fn()
            except Exception as exc:  # fail-soft: gate never breaks the tick
                logger.warning("bankruptcy gate: formation stats provider failed: %s", exc)
                formation_stats = {}
        formation_stats = formation_stats or {}

        if meanings_extracted is None and self.meaning_count_fn is not None:
            try:
                meanings_extracted = int(self.meaning_count_fn())
            except Exception as exc:
                logger.warning("bankruptcy gate: meaning count provider failed: %s", exc)
                meanings_extracted = 0
        meanings = 0 if meanings_extracted is None else int(meanings_extracted)

        rate = float(formation_stats.get("rate_per_hour", 0.0) or 0.0)
        stats_idle = float(formation_stats.get("idle_hours", 0.0) or 0.0)
        effective_idle = stats_idle if idle_hours is None else float(idle_hours)

        fs_bankrupt = False
        if generative_fs is not None:
            try:
                fs_bankrupt = bool(getattr(generative_fs, "is_bankrupt", False))
            except Exception:
                fs_bankrupt = False

        architectural = (
            rate > self.formation_rate_threshold
            and meanings < self.meaning_store_min
            and effective_idle > self.idle_hours_max
        )

        if architectural:
            reason = (
                f"formation_rate={rate:.2f}/hr with meaning_store={meanings} "
                f"for {effective_idle:.1f}h"
            )
            logger.critical("ARCHITECTURAL BANKRUPTCY: %s — suspending goal generation", reason)
            return BankruptcyDecision(
                bankrupt=True,
                reason=reason,
                formation_rate=rate,
                meanings_extracted=meanings,
                idle_hours=effective_idle,
                fs_bankrupt=fs_bankrupt,
            )

        if fs_bankrupt:
            return BankruptcyDecision(
                bankrupt=True,
                reason="generative_fs_bankrupt (survival_score < 0.3 after >3 cycles)",
                formation_rate=rate,
                meanings_extracted=meanings,
                idle_hours=effective_idle,
                fs_bankrupt=True,
            )

        return BankruptcyDecision(
            bankrupt=False,
            formation_rate=rate,
            meanings_extracted=meanings,
            idle_hours=effective_idle,
        )


__all__ = ["BankruptcyGate", "BankruptcyDecision"]