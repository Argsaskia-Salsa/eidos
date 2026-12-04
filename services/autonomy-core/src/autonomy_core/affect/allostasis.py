"""
Allostasis — Predictive regulation of internal state, anticipatory vs reactive control, cumulative load tracking.

Implements:
- Predictive regulation (allostasis vs homeostasis)
- Anticipatory vs reactive control
- Cumulative allostatic load tracking
- Cross-system integration
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid


class AllostaticMode(Enum):
    """Modes of allostatic regulation."""
    HOMEOSTATIC = "homeostatic"       # Reactive, setpoint-based
    ALLOSTATIC = "allostatic"         # Predictive, anticipatory
    OVERLOAD = "overload"             # Allostatic overload
    RECOVERY = "recovery"             # Active recovery


class AllostaticThreat(Enum):
    """Types of allostatic threats."""
    PREDICTED_DEMAND = "predicted_demand"   # Anticipated high demand
    UNPREDICTED_DEMAND = "unpredicted_demand" # Sudden demand
    RESOURCE_SHORTFALL = "resource_shortfall" # Insufficient reserves
    CHRONIC_STRESS = "chronic_stress"       # Sustained high load
    REGULATORY_FAILURE = "regulatory_failure" # Regulation breakdown


@dataclass
class AllostaticSignal:
    """An allostatic regulation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    mode: AllostaticMode = AllostaticMode.HOMEOSTATIC
    threat: AllostaticThreat | None = None
    predicted_load: float = 0.0         # Predicted allostatic load
    current_load: float = 0.0           # Current allostatic load
    reserve_margin: float = 0.0         # Reserves - predicted demand
    regulation_effort: float = 0.0      # Effort being expended
    efficiency: float = 1.0             # Regulation efficiency (0-1)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class AllostaticBudget:
    """Allostatic budget tracking."""
    baseline_reserves: float = 1.0      # Baseline reserves
    current_reserves: float = 1.0       # Current reserves
    cumulative_load: float = 0.0        # Cumulative allostatic load
    peak_load: float = 0.0              # Peak load experienced
    overload_events: int = 0            # Number of overload events
    recovery_capacity: float = 1.0      # Ability to recover
    last_overload: datetime | None = None


class AllostasisSystem:
    """
    Allostasis System — Predictive regulation and cumulative load tracking.

    Functions:
    1. Predictive regulation (anticipate demands)
    2. Allostatic load accumulation
    3. Overload detection and prevention
    4. Cross-system resource allocation
    5. Recovery management
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.allostatic_signals: list[AllostaticSignal] = []
        self.budget = AllostaticBudget()

        # Parameters
        self.load_accumulation_rate = 0.02
        self.overload_threshold = 0.8
        self.recovery_rate = 0.01
        self.prediction_horizon = 10  # Ticks ahead

        # Integration with other systems
        self.system_loads: dict[str, float] = {}  # system -> load contribution

    def predict_demand(
        self,
        anticipated_events: list[dict[str, Any]],
        current_reserves: float | None = None
    ) -> AllostaticSignal:
        """
        Predict allostatic demand for upcoming events.

        Args:
            anticipated_events: List of anticipated events with load estimates
            current_reserves: Current reserves (uses budget if None)

        Returns:
            AllostaticSignal
        """
        reserves = current_reserves if current_reserves is not None else self.budget.current_reserves

        # Calculate predicted load
        predicted = sum(e.get("load", 0.1) for e in anticipated_events)

        # Add baseline maintenance
        predicted += 0.05

        # Determine mode
        if predicted > self.overload_threshold:
            mode = AllostaticMode.OVERLOAD
            threat = AllostaticThreat.PREDICTED_DEMAND
        elif predicted > 0.5:
            mode = AllostaticMode.ALLOSTATIC
            threat = AllostaticThreat.PREDICTED_DEMAND
        else:
            mode = AllostaticMode.HOMEOSTATIC
            threat = None

        # Calculate reserve margin
        margin = reserves - predicted

        # Regulation effort
        effort = predicted / max(0.1, reserves)

        # Efficiency drops under high load
        efficiency = 1.0 - min(0.5, self.budget.cumulative_load * 0.3)

        signal = AllostaticSignal(
            mode=mode,
            threat=threat,
            predicted_load=predicted,
            current_load=self.budget.cumulative_load,
            reserve_margin=margin,
            regulation_effort=effort,
            efficiency=max(0.1, efficiency),
            context={"anticipated_events": len(anticipated_events)}
        )

        self.allostatic_signals.append(signal)
        return signal

    def register_system_load(self, system: str, load: float) -> None:
        """Register load contribution from a subsystem."""
        self.system_loads[system] = load

    def accumulate_load(self, load: float, source: str = "") -> None:
        """
        Accumulate allostatic load.

        Args:
            load: Load to add
            source: Source of load
        """
        self.budget.cumulative_load = min(1.0, self.budget.cumulative_load + load)
        self.budget.peak_load = max(self.budget.peak_load, self.budget.cumulative_load)

        # Check for overload
        if self.budget.cumulative_load > self.overload_threshold:
            self.budget.overload_events += 1
            self.budget.last_overload = datetime.now(UTC)

        # Reserves decrease with load
        self.budget.current_reserves = max(0.0, self.budget.current_reserves - load * 0.5)

    def allocate_resources(self, demands: dict[str, float]) -> dict[str, float]:
        """
        Allocate resources across competing demands.

        Args:
            demands: system -> demanded resources

        Returns:
            Allocated resources per system
        """
        total_demand = sum(demands.values())
        available = self.budget.current_reserves

        if total_demand <= available:
            # Can satisfy all
            return demands

        # Proportional allocation
        allocations = {}
        for system, demand in demands.items():
            allocations[system] = demand * (available / total_demand)

        return allocations

    def check_overload(self) -> tuple[bool, str]:
        """
        Check for allostatic overload.

        Returns:
            (is_overloaded, reason)
        """
        if self.budget.cumulative_load > self.overload_threshold:
            return True, f"Cumulative load {self.budget.cumulative_load:.2f} exceeds threshold {self.overload_threshold}"

        if self.budget.current_reserves < 0.2:
            return True, f"Reserves critically low: {self.budget.current_reserves:.2f}"

        # Check for regulatory failure (efficiency too low)
        recent = self.allostatic_signals[-5:]
        if recent:
            avg_efficiency = sum(s.efficiency for s in recent) / len(recent)
            if avg_efficiency < 0.4:
                return True, f"Regulatory efficiency critically low: {avg_efficiency:.2f}"

        return False, "Within normal range"

    def initiate_recovery(self) -> None:
        """Initiate active recovery mode."""
        # This would be called when overload detected
        pass

    def apply_recovery(self) -> None:
        """Apply recovery processes (call each tick)."""
        # Reduce cumulative load
        self.budget.cumulative_load = max(0.0, self.budget.cumulative_load - self.recovery_rate)

        # Recover reserves
        self.budget.current_reserves = min(1.0, self.budget.current_reserves + self.recovery_rate * 0.5)

        # Improve recovery capacity
        self.budget.recovery_capacity = min(1.0, self.budget.recovery_capacity + self.recovery_rate * 0.1)

        # Clear old system loads
        self.system_loads = {k: v * 0.95 for k, v in self.system_loads.items()}

    def get_allostatic_state(self) -> dict[str, Any]:
        """Get current allostasis state."""
        overloaded, reason = self.check_overload()

        return {
            "mode": "overload" if overloaded else ("allostatic" if self.budget.cumulative_load > 0.5 else "homeostatic"),
            "cumulative_load": self.budget.cumulative_load,
            "peak_load": self.budget.peak_load,
            "reserves": self.budget.current_reserves,
            "reserve_margin": self.budget.current_reserves - sum(self.system_loads.values()),
            "overload_events": self.budget.overload_events,
            "overloaded": overloaded,
            "overload_reason": reason if overloaded else None,
            "recovery_capacity": self.budget.recovery_capacity,
            "active_systems": len(self.system_loads),
            "system_loads": self.system_loads
        }

    def get_allostatic_statistics(self) -> dict[str, Any]:
        """Get allostasis statistics."""
        if not self.allostatic_signals:
            return {"total_signals": 0}

        total = len(self.allostatic_signals)
        by_mode = {}
        for s in self.allostatic_signals:
            by_mode[s.mode.value] = by_mode.get(s.mode.value, 0) + 1

        avg_efficiency = sum(s.efficiency for s in self.allostatic_signals) / total
        avg_load = sum(s.predicted_load for s in self.allostatic_signals) / total

        return {
            "total_signals": total,
            "by_mode": by_mode,
            "avg_efficiency": avg_efficiency,
            "avg_predicted_load": avg_load,
            "overload_events": self.budget.overload_events,
            "peak_load": self.budget.peak_load
        }

    def export_state(self) -> dict:
        """Export allostasis state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_allostatic_state(),
            "statistics": self.get_allostatic_statistics(),
            "budget": {
                "baseline_reserves": self.budget.baseline_reserves,
                "current_reserves": self.budget.current_reserves,
                "cumulative_load": self.budget.cumulative_load,
                "peak_load": self.budget.peak_load,
                "overload_events": self.budget.overload_events,
                "recovery_capacity": self.budget.recovery_capacity
            },
            "parameters": {
                "load_accumulation_rate": self.load_accumulation_rate,
                "overload_threshold": self.overload_threshold,
                "recovery_rate": self.recovery_rate,
                "prediction_horizon": self.prediction_horizon
            }
        }


# MCP Tool Interface Functions

def predict_allostatic_demand(events: list[dict[str, Any]]) -> dict[str, Any]:
    """
    MCP Tool: Predict allostatic demand for upcoming events.

    Args:
        events: List of anticipated events with load estimates

    Returns:
        AllostaticSignal with prediction
    """
    return {
        "tool": "predict_allostatic_demand",
        "events": events,
        "status": "interface_only"
    }


def allocate_allostatic_resources(demands: dict[str, float]) -> dict[str, Any]:
    """
    MCP Tool: Allocate resources across competing demands.

    Args:
        demands: system -> demanded resources

    Returns:
        Allocated resources
    """
    return {
        "tool": "allocate_allostatic_resources",
        "demands": demands,
        "status": "interface_only"
    }