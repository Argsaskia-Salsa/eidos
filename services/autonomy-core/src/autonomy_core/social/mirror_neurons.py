"""
Mirror Neuron System — Action observation → simulation mapping.

Implements:
- Action observation → motor simulation
- Emotion contagion via shared valence/arousal
- Imitation learning scaffold for skill acquisition
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any

import numpy as np


class ObservationType(Enum):
    """Types of observable actions."""
    MOTOR = "motor"           # Physical movement
    EMOTIONAL = "emotional"   # Facial expression, tone
    COGNITIVE = "cognitive"   # Problem-solving, decision
    SOCIAL = "social"         # Interaction with others


class ResonanceType(Enum):
    """Types of mirror resonance."""
    DIRECT = "direct"         # Same action simulation
    GOAL_DIRECTED = "goal"    # Understanding intention
    EMOTIONAL = "emotional"   # Feeling what other feels
    PREDICTIVE = "predictive" # Anticipating next action


@dataclass
class ObservedAction:
    """An observed action from another agent."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    actor_id: str = ""
    action_type: ObservationType = ObservationType.MOTOR
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = 0.0


@dataclass
class MotorSimulation:
    """Internal motor simulation of observed action."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    observed_action_id: str = ""
    simulated_motor_pattern: dict[str, float] = field(default_factory=dict)
    resonance_type: ResonanceType = ResonanceType.DIRECT
    activation_strength: float = 0.0  # 0.0 - 1.0
    prediction_error: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class EmotionalContagion:
    """Emotional resonance with observed agent."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    source_agent: str = ""
    observed_emotion: str = ""        # happy, sad, angry, fearful, surprised, disgusted
    observed_valence: float = 0.0     # -1.0 to 1.0
    observed_arousal: float = 0.0     # 0.0 to 1.0
    resonated_valence: float = 0.0    # Self's resulting valence
    resonated_arousal: float = 0.0    # Self's resulting arousal
    contagion_strength: float = 0.0   # 0.0 - 1.0
    regulation_applied: bool = False
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class ImitationAttempt:
    """Attempt to imitate an observed skill."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    observed_action_id: str = ""
    skill_name: str = ""
    simulated_pattern: dict[str, float] = field(default_factory=dict)
    executed_pattern: dict[str, float] = field(default_factory=dict)
    similarity_score: float = 0.0     # 0.0 - 1.0
    success: bool = False
    practice_count: int = 0
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


class MirrorNeuronSystem:
    """
    Mirror Neuron System for action understanding and empathy.

    Core functions:
    1. Observe action → simulate motor pattern
    2. Observe emotion → resonate emotionally (contagion)
    3. Predict next action from motor simulation
    4. Learn by imitation (scaffold for skill acquisition)
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.observation_history: list[ObservedAction] = []
        self.simulations: list[MotorSimulation] = []
        self.emotional_contagions: list[EmotionalContagion] = []
        self.imitation_attempts: list[ImitationAttempt] = []

        # Motor primitives (canonical patterns)
        self.motor_primitives: dict[str, dict[str, float]] = {
            "reach": {"shoulder": 0.8, "elbow": 0.6, "wrist": 0.4},
            "grasp": {"fingers": 0.9, "thumb": 0.8, "wrist": 0.3},
            "point": {"shoulder": 0.5, "elbow": 0.3, "index_finger": 0.9},
            "wave": {"shoulder": 0.6, "elbow": 0.8, "wrist": 0.7},
            "nod": {"neck_pitch": 0.6, "neck_yaw": 0.1},
            "shake_head": {"neck_yaw": 0.8},
            "smile": {"mouth_corners": 0.8, "cheeks": 0.6},
            "frown": {"brow": 0.7, "mouth_corners": -0.5},
            "surprise": {"eyebrows": 0.9, "eyes": 0.8, "mouth": 0.6},
        }

        # Emotion to valence/arousal mapping
        self.emotion_mapping = {
            "happy": (0.8, 0.6),
            "sad": (-0.7, 0.3),
            "angry": (-0.8, 0.9),
            "fearful": (-0.9, 0.8),
            "surprised": (0.1, 0.9),
            "disgusted": (-0.6, 0.5),
            "neutral": (0.0, 0.2),
            "curious": (0.3, 0.5),
            "focused": (0.1, 0.6),
        }

        # Contagion sensitivity (tunable)
        self.contagion_sensitivity = 0.6
        self.regulation_threshold = 0.8  # Above this, apply regulation

    def observe_action(self, action: ObservedAction) -> MotorSimulation:
        """
        Observe an action and generate motor simulation.

        This is the core mirror neuron function: seeing → simulating.
        """
        self.observation_history.append(action)

        # Match to motor primitive
        primitive = self._match_to_primitive(action)

        # Generate simulation
        simulation = MotorSimulation(
            observed_action_id=action.id,
            simulated_motor_pattern=primitive,
            resonance_type=self._determine_resonance_type(action),
            activation_strength=self._compute_activation_strength(action, primitive),
            prediction_error=0.0  # Will be updated after prediction
        )

        self.simulations.append(simulation)

        # Predict next action
        prediction = self.predict_next_action(action.actor_id)
        if prediction:
            simulation.prediction_error = 1.0 - prediction[1]  # Lower prob = higher error

        return simulation

    def _match_to_primitive(self, action: ObservedAction) -> dict[str, float]:
        """Match observed action to closest motor primitive."""
        desc = action.description.lower()

        for name, pattern in self.motor_primitives.items():
            if name in desc:
                return pattern.copy()

        # Default: generic motor pattern
        return {"generic_motor": 0.5}

    def _determine_resonance_type(self, action: ObservedAction) -> ResonanceType:
        """Determine type of mirror resonance."""
        if action.action_type == ObservationType.EMOTIONAL:
            return ResonanceType.EMOTIONAL
        elif action.action_type == ObservationType.COGNITIVE:
            return ResonanceType.GOAL_DIRECTED
        elif action.parameters.get("predictive", False):
            return ResonanceType.PREDICTIVE
        return ResonanceType.DIRECT

    def _compute_activation_strength(self, action: ObservedAction, primitive: dict[str, float]) -> float:
        """Compute how strongly this observation activates mirror system."""
        base_strength = 0.5

        # Boost for known primitives
        if any(p in action.description.lower() for p in self.motor_primitives):
            base_strength += 0.3

        # Boost for social relevance
        if action.action_type == ObservationType.SOCIAL:
            base_strength += 0.2

        # Boost for goal-directed actions
        if action.action_type == ObservationType.COGNITIVE:
            base_strength += 0.15

        return min(1.0, base_strength)

    def resonate_emotion(self, source_agent: str, emotion: str, intensity: float = 1.0) -> EmotionalContagion:
        """
        Experience emotional contagion from observed agent.

        This implements the "feeling what others feel" pathway.
        """
        valence, arousal = self.emotion_mapping.get(emotion.lower(), (0.0, 0.2))
        valence *= intensity
        arousal *= intensity

        # Apply contagion sensitivity
        resonated_valence = valence * self.contagion_sensitivity
        resonated_arousal = arousal * self.contagion_sensitivity

        # Check if regulation needed
        regulation = False
        if abs(resonated_valence) > self.regulation_threshold or resonated_arousal > self.regulation_threshold:
            regulation = True
            # Down-regulate
            resonated_valence *= 0.5
            resonated_arousal *= 0.5

        contagion = EmotionalContagion(
            source_agent=source_agent,
            observed_emotion=emotion,
            observed_valence=valence,
            observed_arousal=arousal,
            resonated_valence=resonated_valence,
            resonated_arousal=resonated_arousal,
            contagion_strength=self.contagion_sensitivity,
            regulation_applied=regulation
        )

        self.emotional_contagions.append(contagion)
        return contagion

    def predict_next_action(self, actor_id: str) -> tuple[str, float] | None:
        """
        Predict next action based on observed sequence.

        Uses motor simulation chain to anticipate.
        """
        # Get recent observations for this actor
        recent = [o for o in self.observation_history if o.actor_id == actor_id][-5:]

        if not recent:
            return None

        # Simple sequence prediction
        last = recent[-1]

        # Common transitions
        transitions = {
            "reach": [("grasp", 0.8), ("point", 0.15)],
            "grasp": [("wave", 0.3), ("point", 0.2)],
            "point": [("wave", 0.2), ("nod", 0.3)],
            "nod": [("smile", 0.4)],
            "smile": [("wave", 0.3)],
        }

        for key, next_actions in transitions.items():
            if key in last.description.lower():
                return max(next_actions, key=lambda x: x[1])

        return None

    def attempt_imitation(self, observed_action: ObservedAction, skill_name: str) -> ImitationAttempt:
        """
        Attempt to imitate an observed action (learning by observation).

        This scaffolds skill acquisition through mirror system.
        """
        # Get the simulation for this action
        simulation = next((s for s in self.simulations if s.observed_action_id == observed_action.id), None)

        if not simulation:
            simulation = self.observe_action(observed_action)

        # Simulated execution (in real system, this would drive actual motors)
        executed = simulation.simulated_motor_pattern.copy()

        # Add noise (imperfect execution)
        for k in executed:
            executed[k] *= np.random.uniform(0.8, 1.1)

        # Compute similarity
        sim_vec = np.array(list(simulation.simulated_motor_pattern.values()))
        exec_vec = np.array(list(executed.values()))

        if len(sim_vec) > 0 and len(exec_vec) > 0:
            similarity = float(np.dot(sim_vec, exec_vec) / (np.linalg.norm(sim_vec) * np.linalg.norm(exec_vec)))
        else:
            similarity = 0.0

        attempt = ImitationAttempt(
            observed_action_id=observed_action.id,
            skill_name=skill_name,
            simulated_pattern=simulation.simulated_motor_pattern,
            executed_pattern=executed,
            similarity_score=max(0.0, min(1.0, similarity)),
            success=similarity > 0.7
        )

        self.imitation_attempts.append(attempt)
        return attempt

    def practice_skill(self, skill_name: str, repetitions: int = 10) -> list[ImitationAttempt]:
        """Practice a skill through repeated imitation attempts."""
        # Find related observations
        relevant = [o for o in self.observation_history if skill_name.lower() in o.description.lower()]

        if not relevant:
            return []

        attempts = []
        for _ in range(repetitions):
            for obs in relevant[:3]:  # Top 3 relevant
                attempt = self.attempt_imitation(obs, skill_name)
                attempts.append(attempt)

        return attempts

    def get_contagion_state(self) -> dict[str, float]:
        """Get current emotional contagion state (for integration with valence/arousal)."""
        if not self.emotional_contagions:
            return {"valence": 0.0, "arousal": 0.0, "strength": 0.0}

        recent = self.emotional_contagions[-5:]
        avg_valence = sum(c.resonated_valence for c in recent) / len(recent)
        avg_arousal = sum(c.resonated_arousal for c in recent) / len(recent)
        avg_strength = sum(c.contagion_strength for c in recent) / len(recent)

        return {
            "valence": avg_valence,
            "arousal": avg_arousal,
            "strength": avg_strength
        }

    def get_simulation_accuracy(self) -> float:
        """Get average prediction accuracy of motor simulations."""
        if not self.simulations:
            return 0.0

        recent = self.simulations[-20:]
        avg_error = sum(s.prediction_error for s in recent) / len(recent)
        return max(0.0, 1.0 - avg_error)

    def export_state(self) -> dict:
        """Export mirror system state for persistence."""
        return {
            "self_agent_id": self.self_agent_id,
            "contagion_sensitivity": self.contagion_sensitivity,
            "regulation_threshold": self.regulation_threshold,
            "observation_count": len(self.observation_history),
            "simulation_count": len(self.simulations),
            "contagion_count": len(self.emotional_contagions),
            "imitation_count": len(self.imitation_attempts),
            "simulation_accuracy": self.get_simulation_accuracy(),
            "current_contagion": self.get_contagion_state()
        }


# MCP Tool Interface Functions

def simulate_observed_action(action: dict[str, Any], observer_state: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Simulate an observed action in the mirror system.

    Args:
        action: Observed action description
        observer_state: Current state of observer (valence, arousal, etc.)

    Returns:
        Simulation result with motor pattern and prediction
    """
    return {
        "tool": "simulate_observed_action",
        "action": action,
        "observer_state": observer_state,
        "status": "interface_only",
        "note": "Implementation requires MirrorNeuronSystem instance"
    }


def resonate_emotion(observed_emotion: str, intensity: float, observer_state: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Resonate with observed emotion (emotional contagion).

    Args:
        observed_emotion: Emotion label (happy, sad, angry, etc.)
        intensity: Intensity 0.0-1.0
        observer_state: Current observer state

    Returns:
        Contagion result with resonated valence/arousal
    """
    return {
        "tool": "resonate_emotion",
        "observed_emotion": observed_emotion,
        "intensity": intensity,
        "observer_state": observer_state,
        "status": "interface_only"
    }


def imitate_skill(observed_action: dict[str, Any], skill_name: str) -> dict[str, Any]:
    """
    MCP Tool: Attempt to imitate an observed skill.

    Args:
        observed_action: The action to imitate
        skill_name: Name of skill being learned

    Returns:
        Imitation attempt result with similarity score
    """
    return {
        "tool": "imitate_skill",
        "observed_action": observed_action,
        "skill_name": skill_name,
        "status": "interface_only"
    }
