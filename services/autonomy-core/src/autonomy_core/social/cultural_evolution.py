"""
Cultural Evolution — Meme/tradition transmission, norm learning, conformity vs innovation.

Implements:
- Meme/tradition transmission across agent generations
- Norm learning from observation
- Conformity vs innovation balance
- Cultural drift and evolution tracking
"""

import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class CulturalUnitType(Enum):
    """Types of cultural units."""
    MEME = "meme"               # Idea, behavior, style that spreads
    NORM = "norm"               # Social rule, expectation
    RITUAL = "ritual"           # Repeated symbolic action
    SKILL = "skill"             # Learned technique
    VALUE = "value"             # Shared belief about what's good
    NARRATIVE = "narrative"     # Story, myth, explanation


class TransmissionMode(Enum):
    """How cultural units are transmitted."""
    VERTICAL = "vertical"       # Parent/mentor → offspring/mentee
    HORIZONTAL = "horizontal"   # Peer → peer
    OBLIQUE = "oblique"         # Older generation → younger (non-parent)
    MASS = "mass"               # Broadcast to many


@dataclass
class CulturalUnit:
    """A unit of culture that can be transmitted."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = ""
    unit_type: CulturalUnitType = CulturalUnitType.MEME
    content: dict[str, Any] = field(default_factory=dict)  # The actual cultural information
    origin_agent: str = ""
    origin_time: datetime = field(default_factory=lambda: datetime.now(UTC))

    # Transmission properties
    transmissibility: float = 0.5    # How easily it spreads (0-1)
    fidelity: float = 0.8            # How accurately it's copied (0-1)
    mutability: float = 0.2          # How much it changes per transmission (0-1)
    stickiness: float = 0.5          # How long it persists once adopted (0-1)

    # Selection properties
    fitness: float = 0.5             # Reproductive advantage (0-1)
    cost: float = 0.1                # Cost to adopt/maintain (0-1)
    benefit: float = 0.5             # Benefit to holder (0-1)

    # Population tracking
    holders: set[str] = field(default_factory=set)  # Agents who hold this unit
    transmission_history: list[dict] = field(default_factory=list)  # Who→whom, when

    def add_holder(self, agent_id: str, source_agent: str | None = None, fidelity_actual: float = 1.0) -> None:
        """Record an agent adopting this cultural unit."""
        self.holders.add(agent_id)
        self.transmission_history.append({
            "to": agent_id,
            "from": source_agent,
            "time": datetime.now(UTC).isoformat(),
            "fidelity": fidelity_actual
        })

    def mutate(self, mutation_rate: float | None = None) -> "CulturalUnit":
        """Create a mutated variant of this cultural unit."""
        rate = mutation_rate or self.mutability
        new_unit = CulturalUnit(
            name=f"{self.name}_v{len(self.transmission_history)}",
            unit_type=self.unit_type,
            content=self.content.copy(),
            origin_agent=self.origin_agent,
            transmissibility=max(0.0, min(1.0, self.transmissibility + random.uniform(-rate, rate))),
            fidelity=max(0.0, min(1.0, self.fidelity + random.uniform(-rate, rate))),
            mutability=max(0.0, min(1.0, self.mutability + random.uniform(-rate * 0.5, rate * 0.5))),
            stickiness=max(0.0, min(1.0, self.stickiness + random.uniform(-rate, rate))),
            fitness=max(0.0, min(1.0, self.fitness + random.uniform(-rate, rate))),
            cost=max(0.0, min(1.0, self.cost + random.uniform(-rate * 0.5, rate * 0.5))),
            benefit=max(0.0, min(1.0, self.benefit + random.uniform(-rate, rate))),
        )
        return new_unit


@dataclass
class AgentCultureProfile:
    """An agent's cultural repertoire."""
    agent_id: str
    cultural_units: dict[str, CulturalUnit] = field(default_factory=dict)  # unit_id -> CulturalUnit
    adoption_times: dict[str, datetime] = field(default_factory=dict)
    proficiency: dict[str, float] = field(default_factory=dict)  # unit_id -> proficiency 0-1
    innovation_tendency: float = 0.3  # Tendency to innovate vs conform (0-1)
    conformity_tendency: float = 0.7  # Tendency to follow norms (0-1)
    last_updated: datetime = field(default_factory=lambda: datetime.now(UTC))

    def adopt_unit(self, unit: CulturalUnit, source_agent: str | None = None) -> None:
        """Adopt a cultural unit."""
        self.cultural_units[unit.id] = unit
        self.adoption_times[unit.id] = datetime.now(UTC)
        self.proficiency[unit.id] = 0.1  # Start with low proficiency
        unit.add_holder(self.agent_id, source_agent)

    def practice_unit(self, unit_id: str, practice_amount: float = 0.1) -> None:
        """Practice a cultural unit to increase proficiency."""
        if unit_id in self.proficiency:
            self.proficiency[unit_id] = min(1.0, self.proficiency[unit_id] + practice_amount)

    def get_repertoire_summary(self) -> dict[str, Any]:
        """Get summary of cultural repertoire."""
        return {
            "total_units": len(self.cultural_units),
            "by_type": {},
            "avg_proficiency": sum(self.proficiency.values()) / max(1, len(self.proficiency)),
            "innovation_tendency": self.innovation_tendency,
            "conformity_tendency": self.conformity_tendency
        }


class CulturalEvolution:
    """
    Cultural Evolution system for meme/tradition transmission and norm learning.

    Processes:
    1. Transmission: Units spread between agents
    2. Selection: Fit units proliferate, unfit ones die out
    3. Mutation: Units change during transmission
    4. Innovation: New units created
    5. Conformity: Agents align with population norms
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.agent_profiles: dict[str, AgentCultureProfile] = {}
        self.cultural_pool: dict[str, CulturalUnit] = {}  # All known units
        self.population_norms: dict[str, float] = {}  # norm_id -> prevalence

        # Evolution parameters
        self.mutation_rate = 0.1
        self.transmission_fidelity = 0.8
        self.selection_strength = 0.5
        self.innovation_rate = 0.05
        self.conformity_pressure = 0.6
        self.max_units_per_agent = 20

        # Tracking
        self.transmission_events: list[dict] = []
        self.innovation_events: list[dict] = []
        self.extinction_events: list[dict] = []

    def register_agent(self, agent_id: str, innovation_tendency: float = 0.3,
                       conformity_tendency: float = 0.7) -> AgentCultureProfile:
        """Register an agent in the cultural evolution system."""
        if agent_id not in self.agent_profiles:
            profile = AgentCultureProfile(
                agent_id=agent_id,
                innovation_tendency=innovation_tendency,
                conformity_tendency=conformity_tendency
            )
            self.agent_profiles[agent_id] = profile
        return self.agent_profiles[agent_id]

    def introduce_cultural_unit(self, unit: CulturalUnit, initial_holders: list[str] | None = None) -> CulturalUnit:
        """Introduce a new cultural unit into the population."""
        self.cultural_pool[unit.id] = unit

        if initial_holders:
            for agent_id in initial_holders:
                self.register_agent(agent_id)
                self.agent_profiles[agent_id].adopt_unit(unit, source_agent=unit.origin_agent)

        return unit

    def transmit_unit(self, from_agent: str, to_agent: str, unit_id: str,
                      transmission_mode: TransmissionMode = TransmissionMode.HORIZONTAL) -> bool:
        """
        Transmit a cultural unit from one agent to another.

        Returns True if transmission successful.
        """
        if from_agent not in self.agent_profiles or to_agent not in self.agent_profiles:
            return False

        from_profile = self.agent_profiles[from_agent]
        to_profile = self.agent_profiles[to_agent]

        if unit_id not in from_profile.cultural_units:
            return False

        if len(to_profile.cultural_units) >= self.max_units_per_agent:
            # Cultural capacity full
            return False

        unit = from_profile.cultural_units[unit_id]

        # Determine transmission fidelity (with mutation)
        actual_fidelity = self.transmission_fidelity
        if random.random() < self.mutation_rate:
            # Mutation occurs
            mutated_unit = unit.mutate(self.mutation_rate)
            self.cultural_pool[mutated_unit.id] = mutated_unit
            to_profile.adopt_unit(mutated_unit, source_agent=from_agent)
            self._record_transmission(from_agent, to_agent, mutated_unit.id, transmission_mode, actual_fidelity)
            return True
        else:
            # Faithful transmission
            to_profile.adopt_unit(unit, source_agent=from_agent)
            self._record_transmission(from_agent, to_agent, unit_id, transmission_mode, actual_fidelity)
            return True

    def _record_transmission(self, from_agent: str, to_agent: str, unit_id: str,
                            mode: TransmissionMode, fidelity: float) -> None:
        """Record a transmission event."""
        self.transmission_events.append({
            "from": from_agent,
            "to": to_agent,
            "unit_id": unit_id,
            "mode": mode.value,
            "fidelity": fidelity,
            "time": datetime.now(UTC).isoformat()
        })

    def innovate(self, agent_id: str, base_unit_id: str | None = None,
                 unit_type: CulturalUnitType = CulturalUnitType.MEME) -> CulturalUnit | None:
        """
        Agent creates a new cultural unit (innovation).

        Can be based on existing unit (modification) or entirely novel.
        """
        if agent_id not in self.agent_profiles:
            return None

        profile = self.agent_profiles[agent_id]

        # Check innovation tendency
        if random.random() > profile.innovation_tendency:
            return None

        if base_unit_id and base_unit_id in profile.cultural_units:
            # Modify existing unit
            base_unit = profile.cultural_units[base_unit_id]
            new_unit = base_unit.mutate(self.mutation_rate * 2)  # Higher mutation for innovation
            new_unit.name = f"innovation_{new_unit.name}"
            new_unit.origin_agent = agent_id
            new_unit.origin_time = datetime.now(UTC)
        else:
            # Entirely novel
            new_unit = CulturalUnit(
                name=f"novel_{unit_type.value}_{agent_id}_{datetime.now(UTC).strftime('%H%M%S')}",
                unit_type=unit_type,
                content={"description": f"Novel {unit_type.value} by {agent_id}"},
                origin_agent=agent_id,
                transmissibility=random.uniform(0.3, 0.7),
                fidelity=random.uniform(0.5, 0.9),
                mutability=random.uniform(0.1, 0.4),
                stickiness=random.uniform(0.3, 0.8),
                fitness=random.uniform(0.2, 0.8),
                cost=random.uniform(0.0, 0.3),
                benefit=random.uniform(0.2, 0.9),
            )

        # Add to pool and agent's repertoire
        self.cultural_pool[new_unit.id] = new_unit
        profile.adopt_unit(new_unit)

        # Record innovation
        self.innovation_events.append({
            "agent": agent_id,
            "unit_id": new_unit.id,
            "base_unit": base_unit_id,
            "type": "modification" if base_unit_id else "novel",
            "time": datetime.now(UTC).isoformat()
        })

        return new_unit

    def apply_selection(self) -> dict[str, int]:
        """
        Apply cultural selection: fit units spread, unfit ones decline.

        Returns counts of changes.
        """
        changes = {"adopted": 0, "dropped": 0, "extinct": 0}

        for agent_id, profile in self.agent_profiles.items():
            units_to_drop = []

            for unit_id, unit in profile.cultural_units.items():
                # Calculate net fitness
                net_fitness = unit.fitness + unit.benefit - unit.cost

                # Selection: drop units with negative net fitness
                if net_fitness < 0.1 and random.random() < self.selection_strength:
                    units_to_drop.append(unit_id)
                    changes["dropped"] += 1

                # Conformity: adopt popular units
                prevalence = len(unit.holders) / max(1, len(self.agent_profiles))
                if prevalence > 0.5 and unit_id not in profile.cultural_units:
                    if random.random() < profile.conformity_tendency * self.conformity_pressure:
                        profile.adopt_unit(unit)
                        changes["adopted"] += 1

            # Drop selected units
            for unit_id in units_to_drop:
                unit = profile.cultural_units.pop(unit_id)
                unit.holders.discard(agent_id)
                profile.adoption_times.pop(unit_id, None)
                profile.proficiency.pop(unit_id, None)

                # Check for extinction
                if len(unit.holders) == 0:
                    self.cultural_pool.pop(unit_id, None)
                    self.extinction_events.append({
                        "unit_id": unit_id,
                        "unit_name": unit.name,
                        "time": datetime.now(UTC).isoformat()
                    })
                    changes["extinct"] += 1

        return changes

    def update_population_norms(self) -> None:
        """Update population-level norms based on unit prevalence."""
        self.population_norms = {}
        for unit_id, unit in self.cultural_pool.items():
            if unit.unit_type == CulturalUnitType.NORM:
                prevalence = len(unit.holders) / max(1, len(self.agent_profiles))
                self.population_norms[unit_id] = prevalence

    def get_cultural_diversity(self) -> dict[str, float]:
        """Calculate cultural diversity metrics."""
        if not self.cultural_pool:
            return {"richness": 0, "evenness": 0, "total_holders": 0}

        total_units = len(self.cultural_pool)
        total_holders = sum(len(u.holders) for u in self.cultural_pool.values())

        # Richness: number of distinct units
        richness = total_units

        # Evenness: how evenly distributed holders are across units
        import math
        if total_holders > 0:
            proportions = [len(u.holders) / total_holders for u in self.cultural_pool.values() if u.holders]
            shannon = -sum(p * math.log2(p) for p in proportions) if proportions else 0.0
            evenness = shannon / math.log2(total_units) if total_units > 1 else 1.0
        else:
            evenness = 0.0

        return {
            "richness": richness,
            "evenness": evenness,
            "total_holders": total_holders,
            "active_agents": len(self.agent_profiles),
            "norms_count": len(self.population_norms)
        }

    def get_agent_culture(self, agent_id: str) -> dict[str, Any] | None:
        """Get an agent's cultural profile."""
        if agent_id not in self.agent_profiles:
            return None

        profile = self.agent_profiles[agent_id]
        return {
            "agent_id": agent_id,
            "units": [
                {
                    "id": u.id,
                    "name": u.name,
                    "type": u.unit_type.value,
                    "fitness": u.fitness,
                    "proficiency": profile.proficiency.get(u.id, 0.0),
                    "holders_count": len(u.holders)
                }
                for u in profile.cultural_units.values()
            ],
            "summary": profile.get_repertoire_summary()
        }

    def export_state(self) -> dict:
        """Export cultural evolution state."""
        return {
            "self_agent_id": self.self_agent_id,
            "cultural_pool_size": len(self.cultural_pool),
            "registered_agents": len(self.agent_profiles),
            "transmission_events": len(self.transmission_events),
            "innovation_events": len(self.innovation_events),
            "extinction_events": len(self.extinction_events),
            "population_norms": len(self.population_norms),
            "diversity": self.get_cultural_diversity(),
            "parameters": {
                "mutation_rate": self.mutation_rate,
                "transmission_fidelity": self.transmission_fidelity,
                "selection_strength": self.selection_strength,
                "innovation_rate": self.innovation_rate,
                "conformity_pressure": self.conformity_pressure
            }
        }


# MCP Tool Interface Functions

def transmit_cultural_unit(unit_id: str, from_agent: str, to_agent: str,
                           mode: str = "horizontal") -> dict[str, Any]:
    """
    MCP Tool: Transmit a cultural unit between agents.

    Args:
        unit_id: Cultural unit to transmit
        from_agent: Source agent
        to_agent: Target agent
        mode: Transmission mode (vertical/horizontal/oblique/mass)

    Returns:
        Transmission result
    """
    return {
        "tool": "transmit_cultural_unit",
        "unit_id": unit_id,
        "from_agent": from_agent,
        "to_agent": to_agent,
        "mode": mode,
        "status": "interface_only",
        "note": "Implementation requires CulturalEvolution instance"
    }


def innovate_cultural_unit(agent_id: str, base_unit_id: str | None = None,
                           unit_type: str = "meme") -> dict[str, Any]:
    """
    MCP Tool: Agent creates a new cultural unit.

    Args:
        agent_id: Innovating agent
        base_unit_id: Optional base unit to modify
        unit_type: Type of cultural unit

    Returns:
        New cultural unit
    """
    return {
        "tool": "innovate_cultural_unit",
        "agent_id": agent_id,
        "base_unit_id": base_unit_id,
        "unit_type": unit_type,
        "status": "interface_only"
    }


def learn_norm(agent_id: str, norm_content: dict[str, Any]) -> dict[str, Any]:
    """
    MCP Tool: Agent learns a social norm from observation.

    Args:
        agent_id: Learning agent
        norm_content: The norm to learn

    Returns:
        Learned norm unit
    """
    return {
        "tool": "learn_norm",
        "agent_id": agent_id,
        "norm_content": norm_content,
        "status": "interface_only"
    }
