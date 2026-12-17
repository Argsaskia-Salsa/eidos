"""
Interoception — Body budget tracking, visceral state representation, homeostatic regulation.

Implements:
- Body budget tracking (allostasis)
- Visceral state representation
- Homeostatic regulation signals
- Integration with affect systems
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class VisceralState(Enum):
    """Categories of visceral states."""
    NEUTRAL = "neutral"
    AROUSED = "aroused"
    DEPLETED = "depleted"
    THREATENED = "threatened"
    SATIATED = "satiated"


class HomeostaticVariable(Enum):
    """Homeostatic variables tracked."""
    ENERGY = "energy"                 # Metabolic energy
    HYDRATION = "hydration"           # Fluid balance
    TEMPERATURE = "temperature"       # Thermal regulation
    SLEEP_PRESSURE = "sleep_pressure" # Sleep need
    IMMUNE = "immune"                 # Immune activation
    PAIN = "pain"                     # Nociception
    BREATHING = "breathing"           # Respiratory need


@dataclass
class VisceralSignal:
    """A visceral/interoceptive signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    variable: HomeostaticVariable = HomeostaticVariable.ENERGY
    value: float = 0.5                # Current level (0-1)
    setpoint: float = 0.5             # Optimal level
    deviation: float = 0.0            # Deviation from setpoint
    urgency: float = 0.0              # How urgent correction is
    valence: float = 0.0              # Pleasant/unpleasant (-1 to 1)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class BodyBudget:
    """Body budget (allostatic load tracking)."""
    total_load: float = 0.0           # Cumulative allostatic load
    predicted_expenditure: float = 0.0 # Predicted energy expenditure
    actual_expenditure: float = 0.0   # Actual energy used
    reserves: float = 1.0             # Available reserves (0-1)
    debt: float = 0.0                 # Energy debt
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))


class InteroceptionSystem:
    """
    Interoception System — Body budget, visceral state, homeostatic regulation.

    Functions:
    1. Track homeostatic variables (energy, hydration, temperature, etc.)
    2. Maintain body budget (allostasis)
    3. Generate visceral signals for affect systems
    3. Predict bodily needs
    4. Detect homeostatic threats
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.visceral_signals: list[VisceralSignal] = []
        self.body_budget = BodyBudget()
        self.current_state = VisceralState.NEUTRAL

        # Homeostatic setpoints
        self.setpoints = {
            HomeostaticVariable.ENERGY: 0.7,
            HomeostaticVariable.HYDRATION: 0.7,
            HomeostaticVariable.TEMPERATURE: 0.5,
            HomeostaticVariable.SLEEP_PRESSURE: 0.3,
            HomeostaticVariable.IMMUNE: 0.2,
            HomeostaticVariable.PAIN: 0.1,
            HomeostaticVariable.BREATHING: 0.5
        }

        # Current values
        self.current_values = {var: sp for var, sp in self.setpoints.items()}

        # Parameters
        self.regulation_strength = 0.1
        self.allostatic_load_accumulation = 0.02
        self.recovery_rate = 0.01

    def update_homeostatic_variable(
        self,
        variable: HomeostaticVariable | str,
        change: float,
        cause: str = ""
    ) -> VisceralSignal:
        """
        Update a homeostatic variable.

        Args:
            variable: Which variable to update (enum or string name)
            change: Amount of change (-1 to 1)
            cause: What caused the change

        Returns:
            VisceralSignal
        """
        # Convert string to enum if needed
        if isinstance(variable, str):
            variable = HomeostaticVariable(variable)
        old_value = self.current_values[variable]
        new_value = max(0.0, min(1.0, old_value + change))
        self.current_values[variable] = new_value

        setpoint = self.setpoints[variable]
        deviation = new_value - setpoint

        # Urgency based on deviation magnitude
        urgency = abs(deviation)

        # Valence: positive if moving toward setpoint, negative if away
        if (deviation > 0 and change < 0) or (deviation < 0 and change > 0):
            valence = 0.3  # Corrective
        else:
            valence = -0.3 * urgency  # Worsening

        # Determine visceral state
        max_dev = max(abs(v - self.setpoints[k]) for k, v in self.current_values.items())
        if max_dev > 0.5:
            self.current_state = VisceralState.THREATENED
        elif max_dev > 0.3:
            self.current_state = VisceralState.AROUSED
        elif min(self.current_values.values()) < 0.3:
            self.current_state = VisceralState.DEPLETED
        else:
            self.current_state = VisceralState.NEUTRAL

        signal = VisceralSignal(
            variable=variable,
            value=new_value,
            setpoint=setpoint,
            deviation=deviation,
            urgency=urgency,
            valence=valence
        )

        self.visceral_signals.append(signal)

        # Update body budget
        if variable == HomeostaticVariable.ENERGY:
            self.body_budget.actual_expenditure += abs(change)
            if change < 0:
                self.body_budget.debt += abs(change)

        return signal

    def predict_expenditure(self, planned_actions: list[dict[str, Any]]) -> float:
        """
        Predict energy expenditure for planned actions.

        Args:
            planned_actions: List of planned actions with energy costs

        Returns:
            Predicted energy expenditure
        """
        total = 0.0
        for action in planned_actions:
            cost = action.get("energy_cost", 0.1)
            total += cost

        self.body_budget.predicted_expenditure = total
        return total

    def check_body_budget(self) -> dict[str, Any]:
        """
        Check body budget status.

        Returns:
            Budget status dict
        """
        budget = self.body_budget
        net = budget.reserves - budget.debt - budget.predicted_expenditure

        return {
            "reserves": budget.reserves,
            "debt": budget.debt,
            "predicted_expenditure": budget.predicted_expenditure,
            "net_budget": net,
            "solvent": net > 0,
            "total_load": budget.total_load,
            "warning": net < 0.2
        }

    def get_visceral_state(self) -> dict[str, Any]:
        """Get current interoceptive state."""
        # Find most urgent signal
        urgent_signals = [s for s in self.visceral_signals[-10:] if s.urgency > 0.5]

        return {
            "state": self.current_state.value,
            "homeostatic_values": {k.value: v for k, v in self.current_values.items()},
            "setpoints": {k.value: v for k, v in self.setpoints.items()},
            "deviations": {k.value: v - self.setpoints[k] for k, v in self.current_values.items()},
            "urgent_signals": len(urgent_signals),
            "body_budget": self.check_body_budget(),
            "valence_sum": sum(s.valence for s in self.visceral_signals[-10:])
        }

    def apply_regulation(self) -> None:
        """Apply homeostatic regulation (call each tick)."""
        # Regulate toward setpoints
        for var, value in self.current_values.items():
            setpoint = self.setpoints[var]
            if value < setpoint:
                # Need to increase
                self.current_values[var] = min(setpoint, value + self.regulation_strength)
            elif value > setpoint:
                # Need to decrease
                self.current_values[var] = max(setpoint, value - self.regulation_strength)

        # Recover body budget
        self.body_budget.reserves = min(1.0, self.body_budget.reserves + self.recovery_rate)
        self.body_budget.debt = max(0.0, self.body_budget.debt - self.recovery_rate * 0.5)
        self.body_budget.total_load = max(0.0, self.body_budget.total_load - self.recovery_rate * 0.1)

        # Sleep pressure naturally increases
        self.current_values[HomeostaticVariable.SLEEP_PRESSURE] = min(1.0,
            self.current_values[HomeostaticVariable.SLEEP_PRESSURE] + 0.001)

    def should_sleep(self) -> tuple[bool, str]:
        """Determine if sleep is needed."""
        pressure = self.current_values[HomeostaticVariable.SLEEP_PRESSURE]
        if pressure > 0.8:
            return True, "High sleep pressure"
        if pressure > 0.6 and self.body_budget.reserves < 0.3:
            return True, "Low reserves with moderate sleep pressure"
        return False, "Sleep not urgently needed"

    def should_eat(self) -> tuple[bool, str]:
        """Determine if eating is needed."""
        energy = self.current_values[HomeostaticVariable.ENERGY]
        if energy < 0.3:
            return True, "Low energy"
        if energy < 0.5 and self.body_budget.predicted_expenditure > 0.3:
            return True, "Upcoming high expenditure"
        return False, "Energy sufficient"

    def export_state(self) -> dict:
        """Export interoception state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_visceral_state(),
            "body_budget": self.check_body_budget(),
            "parameters": {
                "regulation_strength": self.regulation_strength,
                "allostatic_load_accumulation": self.allostatic_load_accumulation,
                "recovery_rate": self.recovery_rate
            }
        }


# MCP Tool Interface Functions

def update_homeostatic_variable(variable: str, change: float, cause: str = "") -> dict[str, Any]:
    """
    MCP Tool: Update a homeostatic variable.

    Args:
        variable: Variable to update (energy, hydration, temperature, sleep_pressure, immune, pain, breathing)
        change: Change amount (-1 to 1)
        cause: Cause of change

    Returns:
        VisceralSignal
    """
    return {
        "tool": "update_homeostatic_variable",
        "variable": variable,
        "change": change,
        "cause": cause,
        "status": "interface_only"
    }


def check_body_budget() -> dict[str, Any]:
    """
    MCP Tool: Check body budget status.

    Returns:
        Budget status
    """
    return {
        "tool": "check_body_budget",
        "status": "interface_only"
    }
