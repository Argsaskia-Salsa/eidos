"""
SLO/SLI definitions for Eidos production hardening (Phase 8C-6).

Defines Service Level Objectives (SLOs) and Service Level Indicators (SLIs)
for critical eidos services, plus alert rules and dashboard configuration.

Three-Filter check (Erika, Tactical_A_W):
- Carroll: Real Snark — production needs measurable SLAs to detect degradation
  before users notice; SLOs provide the quantitative basis.
- Sheckley-1: Watchbird if missing — without SLOs, there is no objective
  accountability; failures degrade silently until users notice.
- Sheckley-2: Synergy — Platform implements dashboards/alerting, Erika defines
  SLO thresholds, Pixie implements metric collection, Honoka verifies alerts.

Created by Erika (Chiba Erika), 2026-12-20.
Consultants: Pixie (metrics), Tatsuya (SLO thresholds), Miyuki (ethical review).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


__all__ = [
    "SLOTarget",
    "SLI",
    "SLO_TARGETS",
    "check_slo",
    "slo_status",
]


class SLOTarget(Enum):
    """SLO target levels.

    An SLO is a target level of reliability for a service, expressed as the
    percentage of successful requests over a time window.
    """

    # 99.9% (three nines) — standard for user-facing services
    THREE_NINES = 99.9
    # 99.99% (four nines) — for critical infrastructure
    FOUR_NINES = 99.99
    # 99.999% (five nines) — for safety-critical paths
    FIVE_NINES = 99.999


@dataclass
class SLI:
    """Service Level Indicator — a measurable metric over a time window.

    Attributes:
        name: Human-readable SLI name.
        metric: Prometheus metric name.
        window_seconds: Evaluation window in seconds.
        target: Target SLOTarget percentage.
        good_events: Count of good (successful) events in the window.
        total_events: Count of total events in the window.
        current_value: Current ratio (good/total) as 0.0-1.0.
    """

    name: str
    metric: str
    window_seconds: int
    target: SLOTarget
    good_events: int = 0
    total_events: int = 0

    @property
    def current_ratio(self) -> float:
        """Current success ratio as 0.0-1.0."""
        if self.total_events == 0:
            return 1.0
        return self.good_events / self.total_events

    @property
    def current_percentage(self) -> float:
        """Current success percentage."""
        return self.current_ratio * 100.0

    @property
    def meeting_target(self) -> bool:
        """True if current performance meets the SLO target."""
        return self.current_percentage >= self.target.value

    @property
    def error_budget_remaining(self) -> float:
        """Error budget remaining as percentage (0.0 = exhausted, 1.0 = full)."""
        if self.total_events == 0:
            return 1.0
        allowed_errors = self.total_events * (1.0 - self.target.value / 100.0)
        actual_errors = self.total_events - self.good_events
        remaining = allowed_errors - actual_errors
        return max(0.0, remaining / max(allowed_errors, 1))


@dataclass
class SLODefinition:
    """Definition of an SLO with its SLI and alert thresholds.

    Attributes:
        name: Human-readable SLO name.
        description: Description of what the SLO measures.
        sli: The SLI being measured.
        target: Target percentage.
        warning_threshold: Alert when current_percentage drops below this.
        critical_threshold: PagerDuty alert when current_percentage drops below this.
    """

    name: str
    description: str
    sli: SLI
    target: SLOTarget
    warning_threshold: float = 99.0  # Warn at 99.0%
    critical_threshold: float = 95.0  # Page at 95.0%

    @property
    def meeting_slo(self) -> bool:
        """True if current performance meets the SLO target."""
        return self.sli.meeting_target

    @property
    def error_budget_remaining(self) -> float:
        """Error budget remaining as percentage."""
        return self.sli.error_budget_remaining


# ============================================================================
# Default SLO definitions for Eidos services
# ============================================================================

SLO_TARGETS: dict[str, SLODefinition] = {}

# AutonomyCore tick success rate — the most critical SLO
SLO_TARGETS["autonomy_core_tick_success"] = SLODefinition(
    name="AutonomyCore Tick Success",
    description="Percentage of autonomy-core ticks that complete successfully "
    "(not skipped due to circuit breaker, not failed)",
    sli=SLI(
        name="autonomy_core_tick_success",
        metric="eidos_autonomy_tick_success_rate",
        window_seconds=3600,  # 1 hour window
        target=SLOTarget.FOUR_NINES,
    ),
    target=SLOTarget.FOUR_NINES,
    warning_threshold=99.0,
    critical_threshold=95.0,
)

# LLM Gateway request success rate
SLO_TARGETS["llm_gateway_success"] = SLODefinition(
    name="LLM Gateway Success",
    description="Percentage of LLM gateway requests that complete successfully "
    "(not denied due to circuit breaker or provider failure)",
    sli=SLI(
        name="llm_gateway_success",
        metric="eidos_llm_requests_total",
        window_seconds=3600,
        target=SLOTarget.THREE_NINES,
    ),
    target=SLOTarget.THREE_NINES,
    warning_threshold=99.0,
    critical_threshold=95.0,
)

# Dream cycle success rate
SLO_TARGETS["dream_cycle_success"] = SLODefinition(
    name="Dream Cycle Success",
    description="Percentage of dream cycles that complete successfully",
    sli=SLI(
        name="dream_cycle_success",
        metric="eidos_autonomy_dream_cycle_total",
        window_seconds=86400,  # 24 hour window
        target=SLOTarget.THREE_NINES,
    ),
    target=SLOTarget.THREE_NINES,
    warning_threshold=98.0,
    critical_threshold=90.0,
)

# PRERS baseline update success
SLO_TARGETS["prers_baseline_success"] = SLODefinition(
    name="PRERS Baseline Success",
    description="Percentage of PRERS baseline collections that complete successfully",
    sli=SLI(
        name="prers_baseline_success",
        metric="eidos_prers_baseline_last_update_timestamp",
        window_seconds=86400,
        target=SLOTarget.THREE_NINES,
    ),
    target=SLOTarget.THREE_NINES,
    warning_threshold=98.0,
    critical_threshold=90.0,
)

# Approval flow success rate
SLO_TARGETS["approval_flow_success"] = SLODefinition(
    name="Approval Flow Success",
    description="Percentage of EffectGateway approval requests that complete "
    "(not timed out or denied)",
    sli=SLI(
        name="approval_flow_success",
        metric="eidos_autonomy_approval_pending",
        window_seconds=3600,
        target=SLOTarget.FOUR_NINES,
    ),
    target=SLOTarget.FOUR_NINES,
    warning_threshold=99.5,
    critical_threshold=99.0,
)


# ============================================================================
# SLO evaluation helpers
# ============================================================================


def check_slo(slo: SLODefinition) -> dict[str, Any]:
    """Evaluate an SLO definition against current metrics.

    Returns a dict with the evaluation result:
        {
            "name": str,
            "meeting_slo": bool,
            "current_percentage": float,
            "target_percentage": float,
            "error_budget_remaining": float,
            "status": "passing" | "warning" | "critical",
        }
    """
    current = slo.sli.current_percentage
    target = slo.target.value
    meeting = slo.meeting_slo

    if current >= slo.warning_threshold:
        status = "passing"
    elif current >= slo.critical_threshold:
        status = "warning"
    else:
        status = "critical"

    return {
        "name": slo.name,
        "meeting_slo": meeting,
        "current_percentage": current,
        "target_percentage": target,
        "error_budget_remaining": slo.error_budget_remaining,
        "status": status,
    }


def slo_status() -> dict[str, Any]:
    """Evaluate all SLO definitions and return status summary.

    Returns:
        {
            "overall_status": "passing" | "warning" | "critical",
            "slo_count": int,
            "passing_count": int,
            "warning_count": int,
            "critical_count": int,
            "slos": [slo_dict, ...],
        }
    """
    results = [check_slo(slo) for slo in SLO_TARGETS.values()]

    passing = sum(1 for r in results if r["status"] == "passing")
    warning = sum(1 for r in results if r["status"] == "warning")
    critical = sum(1 for r in results if r["status"] == "critical")

    if critical > 0:
        overall = "critical"
    elif warning > 0:
        overall = "warning"
    else:
        overall = "passing"

    return {
        "overall_status": overall,
        "slo_count": len(results),
        "passing_count": passing,
        "warning_count": warning,
        "critical_count": critical,
        "slos": results,
    }