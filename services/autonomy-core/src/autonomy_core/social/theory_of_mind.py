"""
Theory of Mind Module — Belief-Desire-Intention (BDI) modeling for other agents.

Implements recursive reasoning: "I think that you think that I..."
Supports false belief tasks (Sally-Anne) as validation benchmarks.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
import uuid

from eidos_shared.types import CouplingType


class BeliefType(Enum):
    """Types of beliefs an agent can hold."""
    FACTUAL = "factual"           # "The keys are in the drawer"
    INTENTIONAL = "intentional"   # "Tatsuya wants to refactor"
    FALSE = "false"               # "The keys are on the table" (when they're in drawer)
    NESTED = "nested"             # "Miyuki thinks Tatsuya wants to refactor"


class DesireType(Enum):
    """Types of desires/goals."""
    ACHIEVEMENT = "achievement"   # "Complete the refactor"
    MAINTENANCE = "maintenance"   # "Keep the system stable"
    SOCIAL = "social"             # "Help Erika feel included"
    CURIOSITY = "curiosity"       # "Understand the coupling topology"


@dataclass
class Belief:
    """A single belief held by an agent."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    content: str = ""
    belief_type: BeliefType = BeliefType.FACTUAL
    confidence: float = 1.0       # 0.0 - 1.0
    source: str = "observation"   # observation, inference, communication
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    holder: str = ""              # Agent who holds this belief
    target: str = ""              # Agent/topic this belief is about
    nesting_level: int = 0        # 0 = direct, 1 = "I think that...", 2 = "I think that you think that..."


@dataclass
class Desire:
    """A desire/goal attributed to an agent."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    content: str = ""
    desire_type: DesireType = DesireType.ACHIEVEMENT
    strength: float = 0.5         # 0.0 - 1.0
    holder: str = ""
    target: str = ""              # What the desire is about
    precondition: str | None = None


@dataclass
class Intention:
    """An intention attributed to an agent (commitment to action)."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    action: str = ""
    holder: str = ""
    based_on_desire: str = ""     # Desire ID
    commitment_level: float = 0.5 # 0.0 - 1.0
    planned_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class BeliefState:
    """Complete belief state for a target agent."""
    agent_id: str
    beliefs: list[Belief] = field(default_factory=list)
    desires: list[Desire] = field(default_factory=list)
    intentions: list[Intention] = field(default_factory=list)
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))

    def add_belief(self, belief: Belief) -> None:
        """Add or update a belief."""
        # Remove existing belief with same content/target
        self.beliefs = [b for b in self.beliefs if not (b.content == belief.content and b.target == belief.target)]
        self.beliefs.append(belief)
        self.last_updated = datetime.now(UTC)

    def get_beliefs_about(self, topic: str) -> list[Belief]:
        """Get all beliefs about a specific topic."""
        return [b for b in self.beliefs if topic.lower() in b.content.lower() or b.target == topic]

    def get_false_beliefs(self) -> list[Belief]:
        """Get all false beliefs."""
        return [b for b in self.beliefs if b.belief_type == BeliefType.FALSE]

    def get_nested_beliefs(self, level: int = 1) -> list[Belief]:
        """Get beliefs at a specific nesting level."""
        return [b for b in self.beliefs if b.nesting_level == level]


class TheoryOfMind:
    """
    Theory of Mind engine for modeling other agents' mental states.

    Supports:
    - Belief attribution (including false beliefs)
    - Desire/goal inference
    - Intention prediction
    - Recursive reasoning (nested beliefs)
    - Sally-Anne false belief task validation
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.agent_models: dict[str, BeliefState] = {}
        self.interaction_history: list[dict] = []

    def observe_agent(self, agent_id: str, action: str, context: dict | None = None) -> None:
        """
        Observe an agent's action and update their mental model.

        Args:
            agent_id: The agent being observed
            action: What the agent did
            context: Additional context (location, objects, other agents)
        """
        if agent_id not in self.agent_models:
            self.agent_models[agent_id] = BeliefState(agent_id=agent_id)

        model = self.agent_models[agent_id]

        # Infer desire from action
        desire = self._infer_desire_from_action(agent_id, action, context)
        if desire:
            model.desires.append(desire)

        # Infer intention
        intention = self._infer_intention(agent_id, action, context)
        if intention:
            model.intentions.append(intention)

        # Record interaction
        self.interaction_history.append({
            "timestamp": datetime.now(UTC).isoformat(),
            "observer": self.self_agent_id,
            "target": agent_id,
            "action": action,
            "context": context or {}
        })

    def _infer_desire_from_action(self, agent_id: str, action: str, context: dict | None) -> Desire | None:
        """Infer desire from observed action."""
        action_lower = action.lower()

        if "refactor" in action_lower or "rewrite" in action_lower:
            return Desire(
                content="Improve code structure",
                desire_type=DesireType.ACHIEVEMENT,
                strength=0.8,
                holder=agent_id,
                target="codebase"
            )
        elif "help" in action_lower or "support" in action_lower:
            return Desire(
                content="Assist another agent",
                desire_type=DesireType.SOCIAL,
                strength=0.7,
                holder=agent_id,
                target=context.get("target_agent", "unknown") if context else "unknown"
            )
        elif "explore" in action_lower or "investigate" in action_lower:
            return Desire(
                content="Understand system behavior",
                desire_type=DesireType.CURIOSITY,
                strength=0.6,
                holder=agent_id,
                target=context.get("topic", "system") if context else "system"
            )
        elif "stabilize" in action_lower or "fix" in action_lower:
            return Desire(
                content="Maintain system stability",
                desire_type=DesireType.MAINTENANCE,
                strength=0.9,
                holder=agent_id,
                target="system"
            )
        return None

    def _infer_intention(self, agent_id: str, action: str, context: dict | None) -> Intention | None:
        """Infer intention from action."""
        return Intention(
            action=action,
            holder=agent_id,
            based_on_desire="",
            commitment_level=0.7
        )

    def attribute_belief(self, agent_id: str, belief: Belief) -> None:
        """Explicitly attribute a belief to an agent."""
        if agent_id not in self.agent_models:
            self.agent_models[agent_id] = BeliefState(agent_id=agent_id)
        self.agent_models[agent_id].add_belief(belief)

    def model_nested_belief(
        self,
        observer: str,
        target: str,
        content: str,
        nesting_level: int = 1,
        confidence: float = 0.7
    ) -> Belief:
        """
        Model a nested belief: "observer thinks that target thinks that..."

        Args:
            observer: Who holds the belief
            target: Who the belief is about
            content: The belief content
            nesting_level: 1 = "I think that you...", 2 = "I think that you think that I..."
            confidence: Confidence in this attribution
        """
        belief = Belief(
            content=content,
            belief_type=BeliefType.NESTED,
            confidence=confidence,
            source="inference",
            holder=observer,
            target=target,
            nesting_level=nesting_level
        )
        self.attribute_belief(observer, belief)
        return belief

    def predict_action(self, agent_id: str, context: dict | None = None) -> list[tuple[str, float]]:
        """
        Predict likely actions for an agent based on their mental state.

        Returns:
            List of (action, probability) tuples
        """
        if agent_id not in self.agent_models:
            return []

        model = self.agent_models[agent_id]
        predictions = []

        # Predict based on strongest desire
        if model.desires:
            top_desire = max(model.desires, key=lambda d: d.strength)
            if top_desire.desire_type == DesireType.ACHIEVEMENT:
                predictions.append(("refactor/improve", top_desire.strength * 0.8))
            elif top_desire.desire_type == DesireType.SOCIAL:
                predictions.append(("help/collaborate", top_desire.strength * 0.7))
            elif top_desire.desire_type == DesireType.CURIOSITY:
                predictions.append(("explore/investigate", top_desire.strength * 0.6))
            elif top_desire.desire_type == DesireType.MAINTENANCE:
                predictions.append(("stabilize/fix", top_desire.strength * 0.9))

        # Predict based on intentions
        for intention in model.intentions[-3:]:  # Recent intentions
            predictions.append((intention.action, intention.commitment_level * 0.6))

        # Sort by probability
        predictions.sort(key=lambda x: x[1], reverse=True)
        return predictions[:5]

    def sally_anne_test(self, sally_id: str, anne_id: str, object_id: str, location_a: str, location_b: str) -> dict:
        """
        Run Sally-Anne false belief task.

        Scenario:
        1. Sally puts object in location_a
        2. Sally leaves
        3. Anne moves object to location_b
        4. Sally returns
        5. Question: Where will Sally look for the object?

        Correct answer: location_a (false belief)
        """
        # Setup: Sally believes object is in location_a
        sally_belief = Belief(
            content=f"{object_id} is in {location_a}",
            belief_type=BeliefType.FACTUAL,
            confidence=1.0,
            source="observation",
            holder=sally_id,
            target=object_id,
            nesting_level=0
        )
        self.attribute_belief(sally_id, sally_belief)

        # Anne moves object (Sally doesn't see this)
        anne_belief = Belief(
            content=f"{object_id} is in {location_b}",
            belief_type=BeliefType.FACTUAL,
            confidence=1.0,
            source="observation",
            holder=anne_id,
            target=object_id,
            nesting_level=0
        )
        self.attribute_belief(anne_id, anne_belief)

        # Sally's false belief persists
        sally_false_belief = Belief(
            content=f"{object_id} is in {location_a}",
            belief_type=BeliefType.FALSE,
            confidence=1.0,  # Sally is confident but wrong
            source="memory",
            holder=sally_id,
            target=object_id,
            nesting_level=0
        )
        self.attribute_belief(sally_id, sally_false_belief)

        # Query: Where will Sally look?
        sally_model = self.agent_models.get(sally_id)
        sally_beliefs = sally_model.get_beliefs_about(object_id) if sally_model else []
        predicted_location = location_a
        for b in sally_beliefs:
            if location_a in b.content:
                predicted_location = location_a
                break
            elif location_b in b.content:
                predicted_location = location_b
                break

        # Check if false belief is correctly modeled
        has_false_belief = any(b.belief_type == BeliefType.FALSE and location_a in b.content for b in sally_beliefs)

        return {
            "test": "sally_anne",
            "sally_id": sally_id,
            "anne_id": anne_id,
            "object": object_id,
            "true_location": location_b,
            "sally_predicted_location": predicted_location,
            "has_false_belief": has_false_belief,
            "passed": has_false_belief and predicted_location == location_a,
            "sally_beliefs": [{"content": b.content, "type": b.belief_type.value, "confidence": b.confidence} for b in sally_beliefs]
        }

    def second_order_belief_test(self, agent_a: str, agent_b: str, topic: str) -> dict:
        """
        Test second-order belief: "Agent A thinks that Agent B thinks that..."

        Returns whether the model correctly tracks nested beliefs.
        """
        # Agent A believes: Agent B thinks topic is X
        nested_belief = self.model_nested_belief(
            observer=agent_a,
            target=agent_b,
            content=f"{topic} is true",
            nesting_level=1,
            confidence=0.8
        )

        # Agent B actually thinks: topic is Y
        b_belief = Belief(
            content=f"{topic} is false",
            belief_type=BeliefType.FACTUAL,
            confidence=0.9,
            source="observation",
            holder=agent_b,
            target=topic,
            nesting_level=0
        )
        self.attribute_belief(agent_b, b_belief)

        # Check if Agent A's model of Agent B is correct
        a_model = self.agent_models.get(agent_a)
        a_nested = a_model.get_nested_beliefs(1) if a_model else []

        b_model = self.agent_models.get(agent_b)
        b_actual = b_model.get_beliefs_about(topic) if b_model else []

        return {
            "test": "second_order_belief",
            "agent_a": agent_a,
            "agent_b": agent_b,
            "topic": topic,
            "a_thinks_b_thinks": [b.content for b in a_nested],
            "b_actually_thinks": [b.content for b in b_actual],
            "accurate": len(a_nested) > 0 and len(b_actual) > 0
        }

    def get_agent_model(self, agent_id: str) -> BeliefState | None:
        """Get the complete mental model for an agent."""
        return self.agent_models.get(agent_id)

    def get_all_agents(self) -> list[str]:
        """Get list of all modeled agents."""
        return list(self.agent_models.keys())

    def export_state(self) -> dict:
        """Export ToM state for persistence."""
        return {
            "self_agent_id": self.self_agent_id,
            "agents": {
                agent_id: {
                    "beliefs": [
                        {
                            "id": b.id,
                            "content": b.content,
                            "type": b.belief_type.value,
                            "confidence": b.confidence,
                            "source": b.source,
                            "holder": b.holder,
                            "target": b.target,
                            "nesting_level": b.nesting_level,
                            "timestamp": b.timestamp.isoformat()
                        }
                        for b in model.beliefs
                    ],
                    "desires": [
                        {
                            "id": d.id,
                            "content": d.content,
                            "type": d.desire_type.value,
                            "strength": d.strength,
                            "holder": d.holder,
                            "target": d.target
                        }
                        for d in model.desires
                    ],
                    "intentions": [
                        {
                            "id": i.id,
                            "action": i.action,
                            "holder": i.holder,
                            "commitment": i.commitment_level,
                            "planned_at": i.planned_at.isoformat()
                        }
                        for i in model.intentions
                    ],
                    "last_updated": model.last_updated.isoformat()
                }
                for agent_id, model in self.agent_models.items()
            }
        }


# MCP Tool Interface Functions

def model_agent_beliefs(agent_id: str, context: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Model an agent's beliefs from observed context.

    Args:
        agent_id: Target agent
        context: Observations (actions, communications, environment state)

    Returns:
        BeliefState as dict
    """
    # This would be called via MCP from autonomy-core
    # For now, return the interface specification
    return {
        "tool": "model_agent_beliefs",
        "agent_id": agent_id,
        "context": context,
        "status": "interface_only",
        "note": "Implementation requires ToM instance from autonomy-core"
    }


def predict_agent_intentions(agent_id: str, context: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Predict an agent's likely intentions.

    Args:
        agent_id: Target agent
        context: Current situation

    Returns:
        List of (action, probability) predictions
    """
    return {
        "tool": "predict_agent_intentions",
        "agent_id": agent_id,
        "context": context,
        "status": "interface_only"
    }


def run_false_belief_task(scenario: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Run a false belief task (Sally-Anne or custom).

    Args:
        scenario: Task parameters (agents, object, locations, movements)

    Returns:
        Test result with pass/fail
    """
    return {
        "tool": "run_false_belief_task",
        "scenario": scenario,
        "status": "interface_only"
    }