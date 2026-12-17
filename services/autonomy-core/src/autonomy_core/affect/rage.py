"""
RAGE System — Frustration → aggression pathway, goal blockade response, defensive aggression.

Implements:
- Frustration → aggression pathway
- Goal blockade response
- Defensive aggression triggers
- Integration with StressDetector
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class RageTrigger(Enum):
    """What triggers the RAGE system."""
    GOAL_BLOCKADE = "goal_blockade"       # Goal prevented
    RESOURCE_LOSS = "resource_loss"       # Lost something valuable
    TERRITORY_THREAT = "territory_threat" # Boundary violation
    FRUSTRATION = "frustration"           # Repeated failure
    RESTRAINT = "restraint"               # Physical/psychological restraint
    INJUSTICE = "injustice"               # Perceived unfairness


class RageIntensity(Enum):
    """Levels of RAGE activation."""
    IRRITATION = "irritation"       # Low: annoyance, impatience
    ANGER = "anger"                 # Moderate: anger, hostility
    RAGE = "rage"                   # High: rage, fury
    FURY = "fury"                   # Extreme: uncontrolled fury


@dataclass
class RageSignal:
    """A RAGE system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: RageTrigger = RageTrigger.FRUSTRATION
    intensity: RageIntensity = RageIntensity.IRRITATION
    intensity_value: float = 0.0      # 0-1 continuous
    target: str = ""                  # Target of rage
    frustration_level: float = 0.0    # Underlying frustration
    action_urge: str = ""             # Urge to act (attack, destroy, escape)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class RageEpisode:
    """A RAGE episode with escalation tracking."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: RageTrigger = RageTrigger.FRUSTRATION
    peak_intensity: RageIntensity = RageIntensity.IRRITATION
    duration_ticks: int = 0
    target: str = ""
    action_taken: str | None = None
    resolution: str | None = None
    start_time: datetime = field(default_factory=lambda: datetime.now(UTC))
    end_time: datetime | None = None
    escalation_rate: float = 0.0


class RageSystem:
    """
    RAGE System — Frustration-aggression pathway.

    Based on Panksepp's RAGE system:
    - Triggered by goal blockade, frustration, restraint
    - Mediated by amygdala-hypothalamus-PAG circuit
    - Generates aggressive/defensive behavior
    - Integrates with stress system
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.rage_signals: list[RageSignal] = []
        self.rage_episodes: list[RageEpisode] = []
        self.current_episode: RageEpisode | None = None

        # Parameters
        self.frustration_threshold = 0.5
        self.rage_threshold = 0.7
        self.escalation_rate = 0.15  # Per-tick escalation
        self.decay_rate = 0.92       # Per-tick decay
        self.aggression_threshold = 0.8

        # Tracking
        self.frustration_accumulator = 0.0
        self.blocked_goals: list[str] = []

    def trigger_rage(
        self,
        trigger: RageTrigger,
        target: str,
        frustration_increase: float = 0.3,
        context: dict[str, Any] | None = None
    ) -> RageSignal:
        """
        Trigger the RAGE system.

        Args:
            trigger: What triggered the rage
            target: Target of rage
            frustration_increase: How much to increase frustration
            context: Additional context

        Returns:
            RageSignal
        """
        # Accumulate frustration
        self.frustration_accumulator = min(1.0, self.frustration_accumulator + frustration_increase)

        # Determine intensity
        if self.frustration_accumulator < 0.3:
            intensity = RageIntensity.IRRITATION
            intensity_val = self.frustration_accumulator
        elif self.frustration_accumulator < 0.5:
            intensity = RageIntensity.ANGER
            intensity_val = self.frustration_accumulator
        elif self.frustration_accumulator < 0.8:
            intensity = RageIntensity.RAGE
            intensity_val = self.frustration_accumulator
        else:
            intensity = RageIntensity.FURY
            intensity_val = self.frustration_accumulator

        # Action urge based on intensity
        urges = {
            RageIntensity.IRRITATION: "complain, persist",
            RageIntensity.ANGER: "confront, remove obstacle",
            RageIntensity.RAGE: "attack, destroy obstacle",
            RageIntensity.FURY: "uncontrolled aggression"
        }

        signal = RageSignal(
            trigger=trigger,
            intensity=intensity,
            intensity_value=intensity_val,
            target=target,
            frustration_level=self.frustration_accumulator,
            action_urge=urges[intensity],
            context=context or {}
        )

        self.rage_signals.append(signal)

        # Manage episode
        if self.current_episode is None:
            self.current_episode = RageEpisode(
                trigger=trigger,
                peak_intensity=intensity,
                target=target,
                escalation_rate=self.escalation_rate
            )
            self.rage_episodes.append(self.current_episode)
        else:
            self.current_episode.duration_ticks += 1
            if intensity_val > self._intensity_to_value(self.current_episode.peak_intensity):
                self.current_episode.peak_intensity = intensity

        return signal

    def _intensity_to_value(self, intensity: RageIntensity) -> float:
        mapping = {
            RageIntensity.IRRITATION: 0.2,
            RageIntensity.ANGER: 0.4,
            RageIntensity.RAGE: 0.6,
            RageIntensity.FURY: 0.9
        }
        return mapping.get(intensity, 0.0)

    def goal_blocked(self, goal_id: str, context: dict[str, Any] | None = None) -> RageSignal:
        """
        Handle goal blockade - primary RAGE trigger.

        Args:
            goal_id: The blocked goal
            context: Additional context

        Returns:
            RageSignal
        """
        self.blocked_goals.append(goal_id)
        return self.trigger_rage(
            trigger=RageTrigger.GOAL_BLOCKADE,
            target=goal_id,
            frustration_increase=0.4,
            context={"blocked_goal": goal_id, **(context or {})}
        )

    def apply_decay(self) -> None:
        """Apply decay to frustration and rage (call each tick)."""
        self.frustration_accumulator *= 0.95

        # Decay current episode
        if self.current_episode:
            self.current_episode.duration_ticks += 1
            # Check if episode should end
            if self.frustration_accumulator < 0.2:
                self.current_episode.end_time = datetime.now(UTC)
                self.current_episode = None

    def should_act_aggressively(self) -> tuple[bool, str]:
        """
        Determine if aggressive action should be taken.

        Returns:
            (should_act, reason)
        """
        if self.frustration_accumulator > self.aggression_threshold:
            return True, "Frustration exceeded aggression threshold"

        if self.current_episode and self.current_episode.peak_intensity == RageIntensity.FURY:
            return True, "Rage at FURY level"

        return False, "Below aggression threshold"

    def get_rage_state(self) -> dict[str, Any]:
        """Get current RAGE system state."""
        return {
            "frustration_level": self.frustration_accumulator,
            "active": self.current_episode is not None,
            "current_intensity": self.current_episode.peak_intensity.value if self.current_episode else None,
            "episode_duration": self.current_episode.duration_ticks if self.current_episode else 0,
            "blocked_goals_count": len(self.blocked_goals),
            "aggression_risk": self.frustration_accumulator > self.aggression_threshold
        }

    def get_rage_statistics(self) -> dict[str, Any]:
        """Get RAGE system statistics."""
        if not self.rage_episodes:
            return {"total_episodes": 0}

        total = len(self.rage_episodes)
        by_intensity = {}
        for ep in self.rage_episodes:
            by_intensity[ep.peak_intensity.value] = by_intensity.get(ep.peak_intensity.value, 0) + 1

        avg_duration = sum(ep.duration_ticks for ep in self.rage_episodes) / total

        return {
            "total_episodes": total,
            "by_intensity": by_intensity,
            "avg_duration": avg_duration,
            "blocked_goals_total": len(self.blocked_goals)
        }

    def export_state(self) -> dict:
        """Export RAGE system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_rage_state(),
            "statistics": self.get_rage_statistics(),
            "parameters": {
                "frustration_threshold": self.frustration_threshold,
                "rage_threshold": self.rage_threshold,
                "escalation_rate": self.escalation_rate,
                "decay_rate": self.decay_rate,
                "aggression_threshold": self.aggression_threshold
            }
        }


# MCP Tool Interface Functions

def trigger_rage(trigger: str, target: str, frustration_increase: float, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Trigger the RAGE system.

    Args:
        trigger: Trigger type (goal_blockade, resource_loss, territory_threat, frustration, restraint, injustice)
        target: Target of rage
        frustration_increase: Frustration increase (0-1)
        context: Additional context

    Returns:
        RageSignal
    """
    return {
        "tool": "trigger_rage",
        "trigger": trigger,
        "target": target,
        "frustration_increase": frustration_increase,
        "context": context or {},
        "status": "interface_only"
    }


def goal_blocked(goal_id: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Handle goal blockade.

    Args:
        goal_id: Blocked goal ID
        context: Additional context

    Returns:
        RageSignal
    """
    return {
        "tool": "goal_blocked",
        "goal_id": goal_id,
        "context": context or {},
        "status": "interface_only"
    }
