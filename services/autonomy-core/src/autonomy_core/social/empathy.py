"""
Empathy Engine — Affective and cognitive empathy with compassion regulation.

Implements:
- Affective empathy: valence resonance with observed agent
- Cognitive empathy: perspective-taking via Theory of Mind
- Compassion regulation: avoid empathic distress, maintain helping stance
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class EmpathyType(Enum):
    """Types of empathy."""
    AFFECTIVE = "affective"     # Feeling what other feels
    COGNITIVE = "cognitive"     # Understanding other's perspective
    COMPASSIONATE = "compassionate"  # Caring motivation to help


class EmpathyTrigger(Enum):
    """What triggers empathy response."""
    OBSERVED_DISTRESS = "observed_distress"
    OBSERVED_JOY = "observed_joy"
    SHARED_EXPERIENCE = "shared_experience"
    PERSPECTIVE_REQUEST = "perspective_request"
    SOCIAL_BOND = "social_bond"


@dataclass
class EmpathyResponse:
    """A single empathy response event."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    source_agent: str = ""
    trigger: EmpathyTrigger = EmpathyTrigger.OBSERVED_DISTRESS
    empathy_type: EmpathyType = EmpathyType.AFFECTIVE

    # Affective component
    observed_valence: float = 0.0
    observed_arousal: float = 0.0
    resonated_valence: float = 0.0
    resonated_arousal: float = 0.0

    # Cognitive component
    perspective_accuracy: float = 0.0  # How well we model their state
    mental_state_attributed: dict[str, Any] = field(default_factory=dict)

    # Compassion component
    compassion_level: float = 0.0      # Motivational component
    helping_intention: bool = False
    distress_regulation: bool = False  # Whether we regulated empathic distress

    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class PerspectiveState:
    """Representation of another agent's perspective."""
    agent_id: str
    beliefs: dict[str, Any] = field(default_factory=dict)
    desires: dict[str, Any] = field(default_factory=dict)
    intentions: dict[str, Any] = field(default_factory=dict)
    emotional_state: dict[str, float] = field(default_factory=dict)
    knowledge_gaps: list[str] = field(default_factory=list)
    confidence: float = 0.5
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))


class EmpathyEngine:
    """
    Empathy Engine integrating affective, cognitive, and compassionate empathy.

    Flow:
    1. Trigger detected (observed distress/joy, shared experience, etc.)
    2. Affective resonance (via mirror neurons / emotional contagion)
    3. Cognitive perspective-taking (via Theory of Mind)
    4. Compassion generation (motivation to help)
    5. Distress regulation (prevent empathic overload)
    6. Action selection (help, comfort, celebrate, etc.)
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.empathy_history: list[EmpathyResponse] = []
        self.perspective_cache: dict[str, PerspectiveState] = {}

        # Empathy parameters
        self.affective_sensitivity = 1.0      # How strongly we feel others' emotions
        self.cognitive_effort = 0.8           # Effort invested in perspective-taking
        self.compassion_threshold = 0.3       # Minimum resonance for compassion
        self.distress_threshold = 0.8         # Above this, regulate distress
        self.regulation_strength = 0.6        # How much to down-regulate

        # Social bond weights (modulate empathy)
        self.social_bonds: dict[str, float] = {}  # agent_id -> bond_strength 0-1

    def set_social_bond(self, agent_id: str, strength: float) -> None:
        """Set social bond strength with an agent (0.0 - 1.0)."""
        self.social_bonds[agent_id] = max(0.0, min(1.0, strength))

    def get_social_bond(self, agent_id: str) -> float:
        """Get social bond strength (default 0.3 for unknown)."""
        return self.social_bonds.get(agent_id, 0.3)

    def process_empathy_trigger(
        self,
        source_agent: str,
        trigger: EmpathyTrigger,
        observed_state: dict[str, Any],
        context: dict[str, Any] | None = None
    ) -> EmpathyResponse:
        """
        Process an empathy trigger and generate full empathy response.

        Args:
            source_agent: The agent triggering empathy
            trigger: What triggered the empathy
            observed_state: Their observed valence, arousal, emotional state
            context: Additional context (situation, relationship, etc.)

        Returns:
            Complete EmpathyResponse
        """
        bond = self.get_social_bond(source_agent)

        # 1. Affective resonance (feeling with)
        affective = self._affective_resonance(source_agent, observed_state, bond)

        # 2. Cognitive perspective-taking (understanding)
        cognitive = self._cognitive_perspective_taking(source_agent, observed_state, context)

        # 3. Compassion generation (caring motivation)
        compassion = self._generate_compassion(affective, cognitive, trigger, bond)

        # 4. Distress regulation (prevent overwhelm)
        regulated = self._regulate_distress(affective, compassion)

        # 5. Helping intention
        # Help when compassion is high AND distress is manageable (either low naturally, or regulated down)
        distress_manageable = not regulated["distress_regulated"] or (regulated["distress_regulated"] and regulated["regulated_valence"] > -0.5)
        helping = compassion > self.compassion_threshold and distress_manageable

        response = EmpathyResponse(
            source_agent=source_agent,
            trigger=trigger,
            empathy_type=self._determine_primary_type(affective, cognitive, compassion),

            observed_valence=observed_state.get("valence", 0.0),
            observed_arousal=observed_state.get("arousal", 0.0),
            resonated_valence=affective["valence"],
            resonated_arousal=affective["arousal"],

            perspective_accuracy=cognitive["accuracy"],
            mental_state_attributed=cognitive["attributed_state"],

            compassion_level=compassion,
            helping_intention=helping,
            distress_regulation=regulated["distress_regulated"]
        )

        self.empathy_history.append(response)
        return response

    def _affective_resonance(
        self,
        source_agent: str,
        observed_state: dict[str, Any],
        bond: float
    ) -> dict[str, float]:
        """
        Affective empathy: automatic emotional resonance.

        Modulated by social bond and affective sensitivity.
        """
        observed_valence = observed_state.get("valence", 0.0)
        observed_arousal = observed_state.get("arousal", 0.0)

        # Bond amplifies resonance
        bond_factor = 0.5 + 0.5 * bond  # 0.5 - 1.0

        resonated_valence = observed_valence * self.affective_sensitivity * bond_factor
        resonated_arousal = observed_arousal * self.affective_sensitivity * bond_factor

        return {
            "valence": resonated_valence,
            "arousal": resonated_arousal,
            "strength": (abs(resonated_valence) + resonated_arousal) / 2
        }

    def _cognitive_perspective_taking(
        self,
        source_agent: str,
        observed_state: dict[str, Any],
        context: dict[str, Any] | None
    ) -> dict[str, Any]:
        """
        Cognitive empathy: active perspective-taking.

        Uses Theory of Mind to model their mental state.
        """
        # Get or create perspective model
        if source_agent not in self.perspective_cache:
            self.perspective_cache[source_agent] = PerspectiveState(agent_id=source_agent)

        perspective = self.perspective_cache[source_agent]

        # Update perspective with observed state
        perspective.emotional_state = {
            "valence": observed_state.get("valence", 0.0),
            "arousal": observed_state.get("arousal", 0.0),
            "dominant_emotion": observed_state.get("emotion", "neutral")
        }

        # Infer beliefs/desires from context
        if context:
            if "goal" in context:
                perspective.desires["current_goal"] = context["goal"]
            if "belief" in context:
                perspective.beliefs.update(context["belief"])

        # Accuracy depends on cognitive effort and available info
        info_completeness = min(1.0, len(context or {}) / 5.0)
        accuracy = self.cognitive_effort * (0.5 + 0.5 * info_completeness)

        perspective.confidence = accuracy
        perspective.last_updated = datetime.now(UTC)

        return {
            "accuracy": accuracy,
            "attributed_state": {
                "emotional": perspective.emotional_state,
                "beliefs": perspective.beliefs,
                "desires": perspective.desires
            }
        }

    def _generate_compassion(
        self,
        affective: dict[str, float],
        cognitive: dict[str, Any],
        trigger: EmpathyTrigger,
        bond: float
    ) -> float:
        """
        Compassion: caring motivation to help.

        Distinct from affective empathy - it's a motivational state.
        """
        # Base compassion from affective resonance strength
        affective_strength = affective["strength"]

        # Cognitive understanding amplifies compassion
        cognitive_factor = cognitive["accuracy"]

        # Bond strongly modulates compassion
        bond_factor = 0.3 + 0.7 * bond

        # Trigger type matters
        trigger_weights = {
            EmpathyTrigger.OBSERVED_DISTRESS: 1.0,
            EmpathyTrigger.SHARED_EXPERIENCE: 0.8,
            EmpathyTrigger.SOCIAL_BOND: 0.9,
            EmpathyTrigger.OBSERVED_JOY: 0.6,  # Shared joy, less "help" needed
            EmpathyTrigger.PERSPECTIVE_REQUEST: 0.7
        }
        trigger_weight = trigger_weights.get(trigger, 0.5)

        compassion = affective_strength * cognitive_factor * bond_factor * trigger_weight

        return min(1.0, compassion)

    def _regulate_distress(
        self,
        affective: dict[str, float],
        compassion: float
    ) -> dict[str, Any]:
        """
        Regulate empathic distress to prevent overwhelm.

        High distress (especially from others' suffering) can paralyze helping.
        Regulation maintains functional compassion.
        """
        distress_level = max(0.0, -affective["valence"]) * affective["arousal"]

        distress_regulated = False
        regulated_valence = affective["valence"]
        regulated_arousal = affective["arousal"]

        if distress_level > self.distress_threshold:
            distress_regulated = True
            # Down-regulate negative valence, keep some arousal for motivation
            regulated_valence = affective["valence"] * (1 - self.regulation_strength) + 0.2 * self.regulation_strength
            regulated_arousal = affective["arousal"] * (1 - self.regulation_strength * 0.5)

        return {
            "distress_level": distress_level,
            "distress_regulated": distress_regulated,
            "regulated_valence": regulated_valence,
            "regulated_arousal": regulated_arousal
        }

    def _determine_primary_type(
        self,
        affective: dict[str, float],
        cognitive: dict[str, Any],
        compassion: float
    ) -> EmpathyType:
        """Determine primary empathy type for this response."""
        if compassion > 0.6:
            return EmpathyType.COMPASSIONATE
        elif cognitive["accuracy"] > 0.7:
            return EmpathyType.COGNITIVE
        return EmpathyType.AFFECTIVE

    def take_perspective(self, agent_id: str, situation: str) -> PerspectiveState:
        """
        Actively take another agent's perspective on a situation.

        This is effortful cognitive empathy.
        """
        if agent_id not in self.perspective_cache:
            self.perspective_cache[agent_id] = PerspectiveState(agent_id=agent_id)

        perspective = self.perspective_cache[agent_id]

        # Simulate their reasoning about the situation
        # (In real implementation, would use ToM module)
        perspective.beliefs["situation_assessment"] = f"Their view of: {situation}"
        perspective.desires["outcome_preference"] = "Favorable resolution"
        perspective.confidence = self.cognitive_effort

        return perspective

    def get_empathy_towards(self, agent_id: str) -> dict[str, float]:
        """Get current empathy state towards a specific agent."""
        recent = [e for e in self.empathy_history if e.source_agent == agent_id][-10:]

        if not recent:
            return {"affective": 0.0, "cognitive": 0.0, "compassion": 0.0}

        avg_affective = sum(e.resonated_valence for e in recent) / len(recent)
        avg_cognitive = sum(e.perspective_accuracy for e in recent) / len(recent)
        avg_compassion = sum(e.compassion_level for e in recent) / len(recent)

        return {
            "affective": avg_affective,
            "cognitive": avg_cognitive,
            "compassion": avg_compassion,
            "bond": self.get_social_bond(agent_id)
        }

    def should_help(self, agent_id: str, situation: dict[str, Any]) -> tuple[bool, str]:
        """
        Determine if we should help an agent and why.

        Returns (should_help, reason)
        """
        empathy_state = self.get_empathy_towards(agent_id)
        compassion = empathy_state["compassion"]
        bond = empathy_state["bond"]

        if compassion > self.compassion_threshold:
            if bond > 0.5:
                return True, "Strong compassion for bonded agent"
            return True, "Compassion exceeds threshold"

        if situation.get("urgency", 0) > 0.8 and bond > 0.3:
            return True, "Urgent situation with social bond"

        return False, "Insufficient compassion or bond"

    def celebrate_with(self, agent_id: str, reason: str) -> EmpathyResponse:
        """Generate shared joy response (positive empathy)."""
        return self.process_empathy_trigger(
            source_agent=agent_id,
            trigger=EmpathyTrigger.OBSERVED_JOY,
            observed_state={"valence": 0.8, "arousal": 0.6, "emotion": "happy"},
            context={"reason": reason, "shared_joy": True}
        )

    def export_state(self) -> dict:
        """Export empathy engine state."""
        return {
            "self_agent_id": self.self_agent_id,
            "parameters": {
                "affective_sensitivity": self.affective_sensitivity,
                "cognitive_effort": self.cognitive_effort,
                "compassion_threshold": self.compassion_threshold,
                "distress_threshold": self.distress_threshold,
                "regulation_strength": self.regulation_strength
            },
            "social_bonds": self.social_bonds,
            "empathy_events": len(self.empathy_history),
            "perspective_models": len(self.perspective_cache),
            "recent_empathy": [
                {
                    "source": e.source_agent,
                    "trigger": e.trigger.value,
                    "type": e.empathy_type.value,
                    "compassion": e.compassion_level,
                    "helping": e.helping_intention,
                    "timestamp": e.timestamp.isoformat()
                }
                for e in self.empathy_history[-20:]
            ]
        }


# MCP Tool Interface Functions

def empathize_with(target_state: dict[str, Any], self_state: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Generate empathy response for observed agent state.

    Args:
        target_state: Observed agent's state (valence, arousal, emotion, context)
        self_state: Self's current state (valence, arousal, social bonds)

    Returns:
        EmpathyResponse with affective, cognitive, compassionate components
    """
    return {
        "tool": "empathize_with",
        "target_state": target_state,
        "self_state": self_state,
        "status": "interface_only",
        "note": "Implementation requires EmpathyEngine instance"
    }


def regulate_empathic_distress(current_distress: float, compassion_level: float) -> dict[str, Any]:
    """
    MCP Tool: Regulate empathic distress to maintain functional compassion.

    Args:
        current_distress: Current empathic distress level
        compassion_level: Current compassion motivation

    Returns:
        Regulated state and whether regulation was applied
    """
    return {
        "tool": "regulate_empathic_distress",
        "current_distress": current_distress,
        "compassion_level": compassion_level,
        "status": "interface_only"
    }


def take_perspective(agent_id: str, situation: str, context: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Actively take another agent's perspective.

    Args:
        agent_id: Target agent
        situation: Situation to reason about
        context: Additional context

    Returns:
        PerspectiveState with attributed beliefs, desires, emotional state
    """
    return {
        "tool": "take_perspective",
        "agent_id": agent_id,
        "situation": situation,
        "context": context,
        "status": "interface_only"
    }
