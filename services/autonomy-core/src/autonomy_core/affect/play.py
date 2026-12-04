"""
PLAY System — Rough-and-tumble play, exploratory creativity, social bonding through play.

Implements:
- Rough-and-tumble play simulation
- Exploratory creativity
- Social bonding through play
- Play as learning/practice mechanism
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid
import random


class PlayType(Enum):
    """Types of play."""
    ROUGH_TUMBLE = "rough_tumble"     # Physical play fighting
    EXPLORATORY = "exploratory"       # Exploration play
    SOCIAL = "social"                 # Social play
    CREATIVE = "creative"             # Creative/imaginative play
    PRACTICE = "practice"             # Skill practice play
    RULE_BASED = "rule_based"         # Games with rules


class PlayIntensity(Enum):
    """Levels of PLAY activation."""
    CASUAL = "casual"                 # Light play
    ENGAGED = "engaged"               # Focused play
    IMMERSIVE = "immersive"           # Deep immersion
    FLOW = "flow"                     # Flow state


@dataclass
class PlaySignal:
    """A PLAY system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    play_type: PlayType = PlayType.EXPLORATORY
    intensity: PlayIntensity = PlayIntensity.CASUAL
    intensity_value: float = 0.0
    participants: list[str] = field(default_factory=list)  # Other agents playing
    activity: str = ""                # Description of play activity
    learning_value: float = 0.0       # Expected learning
    social_bonding: float = 0.0       # Social bonding value
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class PlaySession:
    """A play session."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    play_type: PlayType = PlayType.EXPLORATORY
    participants: list[str] = field(default_factory=list)
    start_time: datetime = field(default_factory=lambda: datetime.now(UTC))
    end_time: datetime | None = None
    duration_ticks: int = 0
    learning_outcomes: list[str] = field(default_factory=list)
    social_bonds_formed: list[str] = field(default_factory=list)
    enjoyment: float = 0.0


class PlaySystem:
    """
    PLAY System — Rough-and-tumble, exploration, creativity, social bonding.

    Based on Panksepp's PLAY system:
    - Mediated by dopamine, opioids, cannabinoids
    - Rough-and-tumble play for social/motor learning
    - Exploratory play for environmental learning
    - Social play for bonding
    - Creative play for cognitive flexibility
    - "Play as preparation for the unexpected"
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.play_signals: list[PlaySignal] = []
        self.play_sessions: list[PlaySession] = []
        self.active_session: PlaySession | None = None

        # Parameters
        self.play_threshold = 0.3
        self.social_play_bonus = 0.3
        self.learning_efficiency = 0.7
        self.creativity_boost = 0.5

        # State
        self.playfulness = 0.5  # Baseline playfulness
        self.energy_level = 1.0  # Energy for play

    def initiate_play(
        self,
        play_type: PlayType,
        activity: str,
        participants: list[str] | None = None,
        context: dict[str, Any] | None = None
    ) -> PlaySignal:
        """
        Initiate a play activity.

        Args:
            play_type: Type of play
            activity: Description of activity
            participants: Other agents playing
            context: Additional context

        Returns:
            PlaySignal
        """
        participants = participants or []
        intensity_val = self.playfulness * 0.6 + len(participants) * 0.15

        if play_type == PlayType.SOCIAL:
            intensity_val += self.social_play_bonus
        elif play_type == PlayType.CREATIVE:
            intensity_val += self.creativity_boost
        elif play_type == PlayType.ROUGH_TUMBLE:
            intensity_val += 0.2

        intensity_val = min(1.0, intensity_val)

        # Determine intensity level
        if intensity_val < 0.3:
            level = PlayIntensity.CASUAL
        elif intensity_val < 0.55:
            level = PlayIntensity.ENGAGED
        elif intensity_val < 0.8:
            level = PlayIntensity.IMMERSIVE
        else:
            level = PlayIntensity.FLOW

        # Learning value
        learning = intensity_val * self.learning_efficiency
        if play_type in (PlayType.PRACTICE, PlayType.EXPLORATORY):
            learning += 0.2

        # Social bonding
        bonding = len(participants) * 0.15
        if play_type == PlayType.SOCIAL:
            bonding += 0.2

        signal = PlaySignal(
            play_type=play_type,
            intensity=level,
            intensity_value=intensity_val,
            participants=participants,
            activity=activity,
            learning_value=min(1.0, learning),
            social_bonding=min(1.0, bonding),
            context=context or {}
        )

        self.play_signals.append(signal)

        # Start session
        self.active_session = PlaySession(
            play_type=play_type,
            participants=participants
        )
        self.play_sessions.append(self.active_session)

        self.energy_level = max(0.0, self.energy_level - 0.1)

        return signal

    def continue_play(self, activity_update: str | None = None) -> bool:
        """Continue the active play session."""
        if not self.active_session:
            return False

        self.active_session.duration_ticks += 1
        self.energy_level = max(0.0, self.energy_level - 0.02)

        if activity_update:
            # Could log activity update
            pass

        # End if energy too low
        if self.energy_level < 0.1:
            self.end_play()
            return False

        return True

    def end_play(self) -> PlaySession | None:
        """End the active play session."""
        if not self.active_session:
            return None

        session = self.active_session
        session.end_time = datetime.now(UTC)

        # Calculate outcomes
        session.enjoyment = min(1.0, session.duration_ticks * 0.05)
        session.learning_outcomes = [f"Practiced {session.play_type.value}", "Social coordination"]
        if session.participants:
            session.social_bonds_formed = session.participants

        self.active_session = None

        # Recovery
        self.energy_level = min(1.0, self.energy_level + 0.2)

        return session

    def apply_decay(self) -> None:
        """Apply decay to playfulness and energy (call each tick)."""
        self.playfulness = max(0.2, self.playfulness * 0.999)
        self.energy_level = min(1.0, self.energy_level + 0.01)

        if self.active_session:
            self.active_session.duration_ticks += 1
            if self.energy_level < 0.15:
                self.end_play()

    def get_play_state(self) -> dict[str, Any]:
        """Get current PLAY system state."""
        return {
            "active_play": self.active_session is not None,
            "play_type": self.active_session.play_type.value if self.active_session else None,
            "participants": self.active_session.participants if self.active_session else [],
            "duration": self.active_session.duration_ticks if self.active_session else 0,
            "playfulness": self.playfulness,
            "energy_level": self.energy_level,
            "in_flow": self.active_session is not None and self.playfulness > 0.8
        }

    def get_play_statistics(self) -> dict[str, Any]:
        """Get PLAY system statistics."""
        if not self.play_sessions:
            return {"total_sessions": 0}

        total = len(self.play_sessions)
        by_type = {}
        for s in self.play_sessions:
            by_type[s.play_type.value] = by_type.get(s.play_type.value, 0) + 1

        avg_duration = sum(s.duration_ticks for s in self.play_sessions) / total
        avg_enjoyment = sum(s.enjoyment for s in self.play_sessions) / total

        return {
            "total_sessions": total,
            "by_type": by_type,
            "avg_duration": avg_duration,
            "avg_enjoyment": avg_enjoyment,
            "total_participants": sum(len(s.participants) for s in self.play_sessions)
        }

    def should_play(self) -> tuple[bool, str]:
        """Determine if system should initiate play."""
        if self.energy_level < 0.3:
            return False, "Low energy"

        if self.playfulness < 0.3:
            return False, "Low playfulness"

        return True, "Ready for play"

    def export_state(self) -> dict:
        """Export PLAY system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_play_state(),
            "statistics": self.get_play_statistics(),
            "parameters": {
                "play_threshold": self.play_threshold,
                "social_play_bonus": self.social_play_bonus,
                "learning_efficiency": self.learning_efficiency,
                "creativity_boost": self.creativity_boost
            }
        }


# MCP Tool Interface Functions

def initiate_play(play_type: str, activity: str, participants: list[str], context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Initiate a play activity.

    Args:
        play_type: Type of play (rough_tumble, exploratory, social, creative, practice, rule_based)
        activity: Description of activity
        participants: List of participant agent IDs
        context: Additional context

    Returns:
        PlaySignal
    """
    return {
        "tool": "initiate_play",
        "play_type": play_type,
        "activity": activity,
        "participants": participants,
        "context": context or {},
        "status": "interface_only"
    }


def end_play_session() -> dict[str, Any]:
    """
    MCP Tool: End current play session.

    Returns:
        PlaySession outcomes
    """
    return {
        "tool": "end_play_session",
        "status": "interface_only"
    }