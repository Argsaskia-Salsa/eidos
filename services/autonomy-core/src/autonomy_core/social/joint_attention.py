"""
Joint Attention — Shared reference establishment, gaze following, common ground tracking.

Implements:
- Shared reference establishment (gaze following, pointing)
- Common ground tracking in dialogue
- Attention coordination for collaborative tasks
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class AttentionTargetType(Enum):
    """Types of attention targets."""
    OBJECT = "object"           # Physical object
    LOCATION = "location"       # Spatial location
    AGENT = "agent"             # Another agent
    EVENT = "event"             # Happening/event
    ABSTRACT = "abstract"       # Concept, idea, topic


class JointAttentionState(Enum):
    """States of joint attention."""
    INITIATING = "initiating"       # Attempting to establish
    ESTABLISHED = "established"     # Mutual attention achieved
    MAINTAINING = "maintaining"     # Sustained shared attention
    BROKEN = "broken"               # Attention lost
    TERMINATED = "terminated"       # Intentionally ended


@dataclass
class AttentionTarget:
    """A target of joint attention."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    target_type: AttentionTargetType = AttentionTargetType.OBJECT
    description: str = ""
    location: dict[str, float] | None = None  # x, y, z coordinates
    properties: dict[str, Any] = field(default_factory=dict)
    salience: float = 0.5  # How attention-grabbing (0-1)


@dataclass
class GazeDirection:
    """Gaze direction vector."""
    yaw: float = 0.0    # Horizontal (-1 to 1)
    pitch: float = 0.0  # Vertical (-1 to 1)
    distance: float = 1.0  # Estimated distance
    confidence: float = 0.5


@dataclass
class JointAttentionEpisode:
    """A joint attention episode between agents."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    initiator_id: str = ""
    responder_id: str = ""
    target: AttentionTarget | None = None
    state: JointAttentionState = JointAttentionState.INITIATING
    initiator_gaze: GazeDirection | None = None
    responder_gaze: GazeDirection | None = None
    common_ground: dict[str, Any] = field(default_factory=dict)  # Shared knowledge
    start_time: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_update: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = 0.0
    mutual_gaze_count: int = 0
    gaze_alignment_score: float = 0.0  # 0-1, how aligned gazes are


class JointAttention:
    """
    Joint Attention system for shared reference and collaborative attention.

    Functions:
    1. Initiate joint attention (pointing, gaze direction)
    2. Follow gaze (respond to initiation)
    3. Maintain shared attention (track target together)
    4. Establish common ground (shared knowledge base)
    5. Coordinate attention for collaboration
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.active_episodes: dict[str, JointAttentionEpisode] = {}
        self.episode_history: list[JointAttentionEpisode] = []
        self.common_ground: dict[str, dict[str, Any]] = {}  # agent_id -> shared knowledge

        # Parameters
        self.gaze_following_threshold = 0.6  # Min alignment to consider following
        self.common_ground_decay = 0.95      # Per-tick decay
        self.max_episode_duration = 300000   # 5 minutes max

    def initiate_joint_attention(
        self,
        responder_id: str,
        target: AttentionTarget,
        gaze: GazeDirection,
        context: dict[str, Any] | None = None
    ) -> JointAttentionEpisode:
        """
        Initiate joint attention toward a target.

        Args:
            responder_id: Agent to engage
            target: What to attend to
            gaze: Initiator's gaze direction
            context: Additional context (why, urgency, etc.)

        Returns:
            New JointAttentionEpisode
        """
        episode = JointAttentionEpisode(
            initiator_id=self.self_agent_id,
            responder_id=responder_id,
            target=target,
            state=JointAttentionState.INITIATING,
            initiator_gaze=gaze,
            common_ground=context or {}
        )

        self.active_episodes[episode.id] = episode
        return episode

    def respond_to_gaze(
        self,
        initiator_id: str,
        target: AttentionTarget,
        gaze: GazeDirection,
        episode_id: str | None = None
    ) -> JointAttentionEpisode | None:
        """
        Respond to another agent's gaze initiation (gaze following).

        Args:
            initiator_id: Who initiated
            target: What they're attending to
            gaze: Responder's gaze direction
            episode_id: If responding to specific episode

        Returns:
            Updated or new JointAttentionEpisode
        """
        # Find existing episode or create new
        episode = None
        if episode_id and episode_id in self.active_episodes:
            episode = self.active_episodes[episode_id]
        else:
            # Find by initiator/responder/target match
            for ep in self.active_episodes.values():
                if (ep.initiator_id == initiator_id and
                    ep.responder_id == self.self_agent_id and
                    ep.target and target and
                    ep.target.description == target.description):
                    episode = ep
                    break

        if not episode:
            episode = JointAttentionEpisode(
                initiator_id=initiator_id,
                responder_id=self.self_agent_id,
                target=target,
                state=JointAttentionState.INITIATING,
                responder_gaze=gaze
            )
            self.active_episodes[episode.id] = episode

        episode.responder_gaze = gaze
        episode.state = JointAttentionState.ESTABLISHED
        episode.last_update = datetime.now(UTC)

        # Check gaze alignment
        if episode.initiator_gaze and episode.responder_gaze:
            alignment = self._compute_gaze_alignment(
                episode.initiator_gaze, episode.responder_gaze
            )
            episode.gaze_alignment_score = alignment
            episode.mutual_gaze_count += 1

        return episode

    def _compute_gaze_alignment(self, gaze1: GazeDirection, gaze2: GazeDirection) -> float:
        """Compute alignment between two gaze directions (0-1)."""
        # Angular difference
        yaw_diff = abs(gaze1.yaw - gaze2.yaw)
        pitch_diff = abs(gaze1.pitch - gaze2.pitch)

        # Normalize (max diff ~2.0)
        max_diff = 2.0
        angular_similarity = 1.0 - min(1.0, (yaw_diff + pitch_diff) / max_diff)

        # Weight by confidence
        confidence_weight = (gaze1.confidence + gaze2.confidence) / 2.0

        return angular_similarity * confidence_weight

    def update_episode(self, episode_id: str, target: AttentionTarget | None = None,
                       gaze: GazeDirection | None = None, role: str = "responder") -> bool:
        """
        Update an ongoing joint attention episode.

        Args:
            episode_id: Episode to update
            target: New target (if shifting attention)
            gaze: Updated gaze direction
            role: "initiator" or "responder"

        Returns:
            True if episode still active, False if terminated
        """
        if episode_id not in self.active_episodes:
            return False

        episode = self.active_episodes[episode_id]

        if target:
            episode.target = target
        if gaze:
            if role == "initiator":
                episode.initiator_gaze = gaze
            else:
                episode.responder_gaze = gaze

            # Recompute alignment
            if episode.initiator_gaze and episode.responder_gaze:
                episode.gaze_alignment_score = self._compute_gaze_alignment(
                    episode.initiator_gaze, episode.responder_gaze
                )
                if episode.gaze_alignment_score > self.gaze_following_threshold:
                    episode.mutual_gaze_count += 1

        episode.last_update = datetime.now(UTC)
        episode.duration_ms = (episode.last_update - episode.start_time).total_seconds() * 1000

        # Check if episode should continue
        if episode.duration_ms > self.max_episode_duration:
            self.terminate_episode(episode_id, "timeout")
            return False

        if episode.gaze_alignment_score < 0.3 and episode.state == JointAttentionState.ESTABLISHED:
            episode.state = JointAttentionState.BROKEN
            return False

        if episode.state == JointAttentionState.ESTABLISHED:
            episode.state = JointAttentionState.MAINTAINING

        return True

    def terminate_episode(self, episode_id: str, reason: str = "completed") -> JointAttentionEpisode | None:
        """Terminate a joint attention episode."""
        if episode_id not in self.active_episodes:
            return None

        episode = self.active_episodes.pop(episode_id)
        episode.state = JointAttentionState.TERMINATED
        episode.last_update = datetime.now(UTC)
        episode.duration_ms = (episode.last_update - episode.start_time).total_seconds() * 1000
        episode.common_ground["termination_reason"] = reason

        self.episode_history.append(episode)
        return episode

    def add_common_ground(self, agent_id: str, key: str, value: Any, confidence: float = 1.0) -> None:
        """Add shared knowledge to common ground with an agent."""
        if agent_id not in self.common_ground:
            self.common_ground[agent_id] = {}

        self.common_ground[agent_id][key] = {
            "value": value,
            "confidence": confidence,
            "timestamp": datetime.now(UTC).isoformat(),
            "shared_with": [self.self_agent_id, agent_id]
        }

    def get_common_ground(self, agent_id: str, key: str | None = None) -> dict[str, Any] | Any | None:
        """Retrieve common ground with an agent."""
        if agent_id not in self.common_ground:
            return None if key else {}

        if key:
            return self.common_ground[agent_id].get(key)
        return self.common_ground[agent_id]

    def check_common_ground(self, agent_id: str, key: str, min_confidence: float = 0.5) -> bool:
        """Check if specific knowledge is in common ground with sufficient confidence."""
        cg = self.get_common_ground(agent_id, key)
        if not cg:
            return False
        return cg.get("confidence", 0.0) >= min_confidence

    def decay_common_ground(self) -> None:
        """Apply decay to common ground confidence (call each tick)."""
        for agent_id in self.common_ground:
            for key in list(self.common_ground[agent_id].keys()):
                entry = self.common_ground[agent_id][key]
                entry["confidence"] *= self.common_ground_decay
                if entry["confidence"] < 0.1:
                    del self.common_ground[agent_id][key]

    def get_active_episodes(self, with_agent: str | None = None) -> list[JointAttentionEpisode]:
        """Get all active episodes, optionally filtered by agent."""
        episodes = list(self.active_episodes.values())
        if with_agent:
            episodes = [e for e in episodes if
                       e.initiator_id == with_agent or e.responder_id == with_agent]
        return episodes

    def coordinate_attention_for_task(self, agents: list[str], task_target: AttentionTarget,
                                      initiator_gaze: GazeDirection) -> list[JointAttentionEpisode]:
        """
        Coordinate joint attention across multiple agents for a collaborative task.

        Returns list of episodes (one per agent).
        """
        episodes = []
        for agent_id in agents:
            if agent_id == self.self_agent_id:
                continue
            episode = self.initiate_joint_attention(
                responder_id=agent_id,
                target=task_target,
                gaze=initiator_gaze,
                context={"task": True, "coordinated": True, "all_agents": agents}
            )
            episodes.append(episode)
        return episodes

    def get_attention_quality(self, episode_id: str) -> dict[str, float]:
        """Get quality metrics for an episode."""
        if episode_id not in self.active_episodes:
            return {}

        episode = self.active_episodes[episode_id]

        return {
            "gaze_alignment": episode.gaze_alignment_score,
            "mutual_gaze_rate": episode.mutual_gaze_count / max(1, episode.duration_ms / 1000),
            "duration_sec": episode.duration_ms / 1000,
            "common_ground_items": len(episode.common_ground),
            "state_stability": 1.0 if episode.state == JointAttentionState.MAINTAINING else 0.5
        }

    def export_state(self) -> dict:
        """Export joint attention state."""
        return {
            "self_agent_id": self.self_agent_id,
            "active_episodes": len(self.active_episodes),
            "total_episodes": len(self.episode_history),
            "common_ground_agents": len(self.common_ground),
            "parameters": {
                "gaze_following_threshold": self.gaze_following_threshold,
                "common_ground_decay": self.common_ground_decay
            }
        }


# MCP Tool Interface Functions

def establish_joint_attention(target: dict[str, Any], focus_object: str,
                              max_fps: int = 30, smoothing: float = 0.5) -> dict[str, Any]:
    """
    MCP Tool: Establish joint attention with another agent.

    Args:
        target: Target agent info
        focus_object: What to attend to
        max_fps: Max gaze updates per second
        smoothing: Gaze smoothing factor

    Returns:
        JointAttentionEpisode info
    """
    return {
        "tool": "establish_joint_attention",
        "target": target,
        "focus_object": focus_object,
        "max_fps": max_fps,
        "smoothing": smoothing,
        "status": "interface_only",
        "note": "Implementation requires JointAttention instance"
    }


def track_common_ground(agent_id: str, knowledge: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Track/update common ground with an agent.

    Args:
        agent_id: Target agent
        knowledge: Knowledge to add to common ground

    Returns:
        Updated common ground state
    """
    return {
        "tool": "track_common_ground",
        "agent_id": agent_id,
        "knowledge": knowledge,
        "status": "interface_only"
    }


def coordinate_gaze(agents: list[str], target: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Coordinate gaze across multiple agents.

    Args:
        agents: List of agent IDs
        target: Shared attention target

    Returns:
        Coordination result
    """
    return {
        "tool": "coordinate_gaze",
        "agents": agents,
        "target": target,
        "status": "interface_only"
    }
