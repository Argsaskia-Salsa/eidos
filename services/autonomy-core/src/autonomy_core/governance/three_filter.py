#!/usr/bin/env python3
"""
Three-Filter Governance Engine — Carroll → Sheckley-1 → Sheckley-2

Orchestrates the three filters in sequence with A07 GateDecision cache
and TTL quarantine for ASK/DEFER results.

Coupling Architecture v2 — T4.2
"""

from __future__ import annotations

import logging
import time
from typing import Any

from autonomy_core.governance.types import (
    ActionPlan,
    FilterResult,
    FilterResultLegacy,
    FilterVerdict,
    ThreeFilterResult,
)

from .carroll_filter import CarrollFilter
from .sheckley1_filter import Sheckley1Filter
from .sheckley2_filter import Sheckley2Filter

logger = logging.getLogger(__name__)


class ThreeFilter:
    """
    Three-Filter Governance Engine.

    Combines Carroll → Sheckley-1 → Sheckley-2 in sequence.
    All must PASS for overall PASS.
    Any FAIL = overall FAIL (fail-closed).
    ASK/DEFER = overall ASK/DEFER (needs human).

    A07: GateDecision cache with TTL quarantine to avoid re-evaluating
    deferred actions on every tick.
    """

    def __init__(self, tool_registry: Any | None = None):
        self.tool_registry = tool_registry
        self.carroll = CarrollFilter(tool_registry)
        self.sheckley1 = Sheckley1Filter(tool_registry)
        self.sheckley2 = Sheckley2Filter(tool_registry)

        # A07: GateDecision cache with TTL quarantine
        # Maps action_id -> (ThreeFilterResult, expires_at)
        self._gate_cache: dict[str, tuple[ThreeFilterResult, float]] = {}
        # TTLs: ASK gets longer quarantine (needs human), DEFER shorter
        self._ttl_ask_seconds = 3600.0  # 1 hour for ASK
        self._ttl_defer_seconds = 300.0  # 5 minutes for DEFER

    def evaluate(self, action_plan: ActionPlan) -> ThreeFilterResult:
        """Run all three filters on action plan with A07 gate cache."""
        action_id = action_plan.action_id
        now = time.time()

        # A07: Check gate cache for ASK/DEFER quarantine
        if action_id in self._gate_cache:
            cached_result, expires_at = self._gate_cache[action_id]
            if now < expires_at:
                logger.debug(
                    f"Gate cache hit for {action_id} (expires in {expires_at - now:.0f}s)"
                )
                return cached_result
            else:
                # Expired - remove and re-evaluate
                del self._gate_cache[action_id]

        # Carroll Filter
        carroll_result = self.carroll.evaluate(action_plan)
        sheckley1_result: FilterResult | None = None
        sheckley2_result: FilterResult | None = None

        if carroll_result.verdict == FilterVerdict.FAIL:
            overall = FilterVerdict.FAIL
            sheckley1_result = FilterResult(
                filter_name="Sheckley-1",
                verdict=FilterVerdict.FAIL,
                reason="Skipped due to Carroll failure",
            )
            sheckley2_result = FilterResult(
                filter_name="Sheckley-2",
                verdict=FilterVerdict.FAIL,
                reason="Skipped due to Carroll failure",
            )
        else:
            # Sheckley-1 Filter
            sheckley1_result = self.sheckley1.evaluate(action_plan)
            if sheckley1_result.verdict == FilterVerdict.FAIL:
                overall = FilterVerdict.FAIL
                sheckley2_result = FilterResult(
                    filter_name="Sheckley-2",
                    verdict=FilterVerdict.FAIL,
                    reason="Skipped due to Sheckley-1 failure",
                )
            else:
                # Sheckley-2 Filter
                sheckley2_result = self.sheckley2.evaluate(action_plan)
                if sheckley2_result.verdict == FilterVerdict.FAIL:
                    overall = FilterVerdict.FAIL
                elif any(
                    r.verdict == FilterVerdict.ASK
                    for r in [carroll_result, sheckley1_result, sheckley2_result]
                ):
                    # ASK takes precedence over DEFER
                    overall = FilterVerdict.ASK
                elif any(
                    r.verdict == FilterVerdict.DEFER
                    for r in [carroll_result, sheckley1_result, sheckley2_result]
                ):
                    # DEFER-only -> DEFER (keeps the 5-min DEFER quarantine reachable, plan 5.4.2)
                    overall = FilterVerdict.DEFER
                else:
                    overall = FilterVerdict.PASS

        result = ThreeFilterResult(
            carroll=carroll_result,
            sheckley1=sheckley1_result,
            sheckley2=sheckley2_result,
            overall=overall,
            action_id=action_id,
        )

        # A07: Cache ASK/DEFER results with TTL quarantine
        if overall in (FilterVerdict.ASK, FilterVerdict.DEFER):
            ttl = self._ttl_ask_seconds if overall == FilterVerdict.ASK else self._ttl_defer_seconds
            self._gate_cache[action_id] = (result, now + ttl)
            logger.info(f"Gate decision cached for {action_id}: {overall.value} (TTL={ttl}s)")

        return result

    def clear_cache(self, action_id: str | None = None) -> None:
        """Clear gate cache for specific action or all."""
        if action_id:
            self._gate_cache.pop(action_id, None)
        else:
            self._gate_cache.clear()

    def get_cached_result(self, action_id: str) -> ThreeFilterResult | None:
        """Get cached result if not expired."""
        if action_id in self._gate_cache:
            result, expires_at = self._gate_cache[action_id]
            if time.time() < expires_at:
                return result
            else:
                del self._gate_cache[action_id]
        return None

    # ========================================================================
    # BACKWARD COMPATIBILITY — Legacy API for existing tests
    # ========================================================================

    def check(self, action: dict[str, Any], state: Any) -> list[FilterResultLegacy]:
        """Legacy check method for backward compatibility with tests.

        Runs all three filters in sequence, stopping at first failure.
        Returns list of FilterResultLegacy objects.
        """
        results = []

        # Carroll Filter
        carroll_result = self.carroll.check(action, state)
        results.append(carroll_result)
        if not carroll_result.passed:
            return results

        # Sheckley-1 Filter
        sheckley1_result = self.sheckley1.check(action, state)
        results.append(sheckley1_result)
        if not sheckley1_result.passed:
            return results

        # Sheckley-2 Filter
        sheckley2_result = self.sheckley2.check(action, state)
        results.append(sheckley2_result)

        return results


# Global instance
_three_filter: ThreeFilter | None = None


def get_three_filter(tool_registry: Any | None = None) -> ThreeFilter:
    """Get global ThreeFilter instance."""
    global _three_filter
    if _three_filter is None:
        _three_filter = ThreeFilter(tool_registry)
    return _three_filter


def reset_three_filter() -> None:
    """Reset for testing."""
    global _three_filter
    _three_filter = None
