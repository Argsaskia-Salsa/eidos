"""
FEAR System — Threat detection (amygdala-like), freeze/flight/fight selection, conditioned fear learning.

Implements:
- Threat detection (amygdala-like)
- Freeze/flight/fight selection
- Conditioned fear learning
- Integration with GovernanceEngine safety gate
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid
import random


class FearTrigger(Enum):
    """What triggers the FEAR system."""
    IMMEDIATE_THREAT = "immediate_threat"     # Direct danger
    PREDICTED_THREAT = "predicted_threat"     # Anticipated danger
    CONDITIONED_CUE = "conditioned_cue"       # Learned fear cue
    UNCERTAINTY = "uncertainty"               # High uncertainty
    NOVELTY = "novelty"                       # Novel potentially dangerous stimulus
    SOCIAL_THREAT = "social_threat"           # Social evaluation threat


class FearResponse(Enum):
    """Fear response types (defensive behaviors)."""
    FREEZE = "freeze"           # Immobility, assessment
    FLIGHT = "flight"           # Escape, avoidance
    FIGHT = "fight"             # Defensive aggression
    APPEASEMENT = "appeasement" # Submission, de-escalation
    RISK_ASSESSMENT = "risk_assessment" # Information gathering


@dataclass
class FearSignal:
    """A FEAR system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: FearTrigger = FearTrigger.UNCERTAINTY
    intensity: float = 0.0              # 0-1: Fear intensity
    response: FearResponse = FearResponse.FREEZE
    threat_source: str = ""             # Source of threat
    probability: float = 0.0            # Estimated threat probability
    urgency: float = 0.0                # Time pressure
    somatic_markers: dict[str, float] = field(default_factory=dict)  # heart_rate, cortisol, etc.
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class FearMemory:
    """A conditioned fear memory."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    cue: str = ""                       # Conditioned stimulus
    original_threat: str = ""           # Unconditioned stimulus
    association_strength: float = 0.0   # 0-1: Conditioning strength
    extinction_level: float = 0.0       # 0-1: Extinction progress
    last_activated: datetime = field(default_factory=lambda: datetime.now(UTC))
    activation_count: int = 0


class FearSystem:
    """
    FEAR System — Threat detection and defensive behavior selection.

    Based on Panksepp's FEAR system:
    - Amygdala-centered threat detection
    - Fast (thalamus→amygdala) and slow (thalamus→cortex→amygdala) pathways
    - Freeze/flight/fight selection based on threat proximity/inescapability
    - Conditioned fear learning (Pavlovian conditioning)
    - Integrates with governance safety gates
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.fear_signals: list[FearSignal] = []
        self.fear_memories: dict[str, FearMemory] = {}  # cue -> FearMemory
        self.active_fear: FearSignal | None = None

        # Parameters
        self.threat_threshold = 0.4
        self.conditioning_rate = 0.3
        self.extinction_rate = 0.1
        self.generalization_gradient = 0.5  # How much similar cues activate fear

        # Response selection weights
        self.response_weights = {
            FearResponse.FREEZE: {"proximity": 0.8, "escape_possible": 0.1},
            FearResponse.FLIGHT: {"proximity": 0.4, "escape_possible": 0.9},
            FearResponse.FIGHT: {"proximity": 0.9, "escape_possible": 0.2},
            FearResponse.APPEASEMENT: {"proximity": 0.7, "escape_possible": 0.3},
            FearResponse.RISK_ASSESSMENT: {"proximity": 0.5, "escape_possible": 0.5}
        }

        # Somatic state
        self.baseline_arousal = 0.2
        self.current_arousal = 0.2

    def detect_threat(
        self,
        trigger: FearTrigger,
        threat_source: str,
        probability: float,
        urgency: float = 0.5,
        proximity: float = 0.5,
        escape_possible: float = 0.5,
        context: dict[str, Any] | None = None
    ) -> FearSignal:
        """
        Detect a threat and activate FEAR system.

        Args:
            trigger: What triggered the fear
            threat_source: Source of threat
            probability: Estimated threat probability (0-1)
            urgency: Time pressure (0-1)
            proximity: How close/immediate (0-1)
            escape_possible: Whether escape is possible (0-1)
            context: Additional context

        Returns:
            FearSignal
        """
        intensity = probability * 0.6 + urgency * 0.3 + proximity * 0.1
        intensity = min(1.0, intensity)

        # Select response based on proximity and escapability
        response = self._select_response(proximity, escape_possible, intensity)

        # Somatic markers
        somatic = {
            "heart_rate_increase": intensity * 0.5,
            "cortisol_proxy": intensity * 0.4,
            "respiration_rate": intensity * 0.3,
            "muscle_tension": intensity * 0.6
        }

        self.current_arousal = min(1.0, self.current_arousal + intensity * 0.3)

        signal = FearSignal(
            trigger=trigger,
            intensity=intensity,
            response=response,
            threat_source=threat_source,
            probability=probability,
            urgency=urgency,
            somatic_markers=somatic,
            context=context or {}
        )

        self.fear_signals.append(signal)
        self.active_fear = signal

        # Check for conditioned cues
        self._check_conditioned_cues(threat_source, context or {})

        return signal

    def _select_response(self, proximity: float, escape_possible: float, intensity: float) -> FearResponse:
        """Select appropriate fear response based on situation."""
        # Simple decision logic
        if proximity > 0.7 and escape_possible < 0.3:
            return FearResponse.FIGHT
        elif proximity > 0.5 and escape_possible > 0.5:
            return FearResponse.FLIGHT
        elif proximity > 0.6 and escape_possible < 0.5:
            return FearResponse.FREEZE
        elif intensity < 0.3:
            return FearResponse.RISK_ASSESSMENT
        else:
            return FearResponse.APPEASEMENT

    def _check_conditioned_cues(self, threat_source: str, context: dict[str, Any]) -> None:
        """Check if any conditioned cues are present."""
        for cue, memory in self.fear_memories.items():
            if cue in threat_source or cue in str(context):
                memory.activation_count += 1
                memory.last_activated = datetime.now(UTC)
                # Activate fear memory
                if memory.association_strength > 0.5:
                    # This could trigger a fear response
                    pass

    def condition_fear(self, cue: str, threat: str, strength: float = 1.0) -> FearMemory:
        """
        Create or strengthen a conditioned fear association.

        Args:
            cue: Conditioned stimulus (cue)
            threat: Unconditioned stimulus (threat)
            strength: Conditioning strength (0-1)

        Returns:
            FearMemory
        """
        if cue not in self.fear_memories:
            self.fear_memories[cue] = FearMemory(cue=cue, original_threat=threat)

        memory = self.fear_memories[cue]
        memory.association_strength = min(1.0, memory.association_strength + self.conditioning_rate * strength)
        memory.original_threat = threat

        return memory

    def extinguish_fear(self, cue: str) -> bool:
        """
        Extinguish a conditioned fear (exposure therapy).

        Args:
            cue: Cue to extinguish

        Returns:
            True if extinction occurred
        """
        if cue not in self.fear_memories:
            return False

        memory = self.fear_memories[cue]
        memory.extinction_level = min(1.0, memory.extinction_level + self.extinction_rate)
        memory.association_strength = max(0.0, memory.association_strength - self.extinction_rate)

        if memory.association_strength < 0.1:
            # Fear fully extinguished
            return True

        return False

    def get_fear_response(self, threat_source: str, escape_possible: float = 0.5) -> FearResponse:
        """
        Get the predicted fear response for a threat.

        Args:
            threat_source: Source of threat
            escape_possible: Whether escape is possible

        Returns:
            Predicted FearResponse
        """
        # Check conditioned fears first
        for cue, memory in self.fear_memories.items():
            if cue in threat_source and memory.association_strength > memory.extinction_level:
                # Strong conditioned fear
                proximity = 0.8  # High proximity due to conditioning
                return self._select_response(proximity, escape_possible, 0.8)

        return FearResponse.RISK_ASSESSMENT

    def apply_decay(self) -> None:
        """Apply decay to arousal and active fear (call each tick)."""
        self.current_arousal = max(self.baseline_arousal, self.current_arousal * 0.95)

        if self.active_fear:
            self.active_fear.intensity *= 0.9
            if self.active_fear.intensity < 0.1:
                self.active_fear = None

    def should_avoid(self, target: str) -> tuple[bool, str]:
        """
        Determine if should avoid a target.

        Returns:
            (should_avoid, reason)
        """
        # Check conditioned fears
        for cue, memory in self.fear_memories.items():
            if cue in target and memory.association_strength > 0.6:
                return True, f"Conditioned fear of {cue} (strength: {memory.association_strength:.2f})"

        # Check active fear
        if self.active_fear and self.active_fear.threat_source in target:
            if self.active_fear.intensity > 0.5:
                return True, f"Active fear of {self.active_fear.threat_source}"

        return False, "No fear-based avoidance"

    def get_fear_state(self) -> dict[str, Any]:
        """Get current FEAR system state."""
        return {
            "active": self.active_fear is not None,
            "active_intensity": self.active_fear.intensity if self.active_fear else 0.0,
            "active_response": self.active_fear.response.value if self.active_fear else None,
            "arousal": self.current_arousal,
            "conditioned_fears": len([m for m in self.fear_memories.values() if m.association_strength > 0.5]),
            "extinguished_fears": len([m for m in self.fear_memories.values() if m.extinction_level > 0.5])
        }

    def get_fear_statistics(self) -> dict[str, Any]:
        """Get FEAR system statistics."""
        if not self.fear_signals:
            return {"total_signals": 0}

        total = len(self.fear_signals)
        by_response = {}
        for s in self.fear_signals:
            by_response[s.response.value] = by_response.get(s.response.value, 0) + 1

        avg_intensity = sum(s.intensity for s in self.fear_signals) / total

        return {
            "total_signals": total,
            "by_response": by_response,
            "avg_intensity": avg_intensity,
            "conditioned_cues": len(self.fear_memories),
            "strong_conditioned": len([m for m in self.fear_memories.values() if m.association_strength > 0.7])
        }

    def export_state(self) -> dict:
        """Export FEAR system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_fear_state(),
            "statistics": self.get_fear_statistics(),
            "parameters": {
                "threat_threshold": self.threat_threshold,
                "conditioning_rate": self.conditioning_rate,
                "extinction_rate": self.extinction_rate,
                "generalization_gradient": self.generalization_gradient
            }
        }


# MCP Tool Interface Functions

def detect_threat(trigger: str, threat_source: str, probability: float, urgency: float, proximity: float, escape_possible: float) -> dict[str, Any]:
    """
    MCP Tool: Detect a threat and activate FEAR system.

    Args:
        trigger: Trigger type (immediate_threat, predicted_threat, conditioned_cue, uncertainty, novelty, social_threat)
        threat_source: Source of threat
        probability: Threat probability (0-1)
        urgency: Urgency (0-1)
        proximity: Proximity (0-1)
        escape_possible: Whether escape is possible (0-1)

    Returns:
        FearSignal
    """
    return {
        "tool": "detect_threat",
        "trigger": trigger,
        "threat_source": threat_source,
        "probability": probability,
        "urgency": urgency,
        "proximity": proximity,
        "escape_possible": escape_possible,
        "status": "interface_only"
    }


def condition_fear(cue: str, threat: str, strength: float = 1.0) -> dict[str, Any]:
    """
    MCP Tool: Create conditioned fear association.

    Args:
        cue: Conditioned stimulus
        threat: Unconditioned stimulus
        strength: Conditioning strength (0-1)

    Returns:
        FearMemory
    """
    return {
        "tool": "condition_fear",
        "cue": cue,
        "threat": threat,
        "strength": strength,
        "status": "interface_only"
    }


def extinguish_fear(cue: str) -> dict[str, Any]:
    """
    MCP Tool: Extinguish conditioned fear.

    Args:
        cue: Cue to extinguish

    Returns:
        Extinction result
    """
    return {
        "tool": "extinguish_fear",
        "cue": cue,
        "status": "interface_only"
    }