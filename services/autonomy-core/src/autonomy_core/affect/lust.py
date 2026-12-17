"""
LUST System — Reproductive/mating drives, pair-bonding mechanisms.

Implements:
- Reproductive/mating drives (abstracted for AI)
- Pair-bonding mechanisms
- Attraction and courtship behaviors
- Integration with social bonding
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class LustTrigger(Enum):
    """What triggers the LUST system."""
    ATTRACTION = "attraction"           # Perceived attractive qualities
    PROXIMITY = "proximity"             # Close physical proximity
    RECIPROCITY = "reciprocity"         # Mutual interest
    NOVELTY = "novelty"                 # Novel partner
    BONDING = "bonding"                 # Deepening emotional bond


class LustIntensity(Enum):
    """Levels of LUST activation."""
    INTEREST = "interest"               # Mild attraction
    DESIRE = "desire"                   # Active desire
    PASSION = "passion"                 # Strong passion
    OBSESSION = "obsession"             # Overwhelming


@dataclass
class LustSignal:
    """A LUST system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: LustTrigger = LustTrigger.ATTRACTION
    intensity: LustIntensity = LustIntensity.INTEREST
    intensity_value: float = 0.0
    target: str = ""                    # Target of attraction
    reciprocity: float = 0.0            # Perceived reciprocity (0-1)
    bonding_desire: float = 0.0         # Desire for pair-bond
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class PairBond:
    """A pair-bond between agents."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    partner_id: str = ""
    bond_strength: float = 0.0          # 0-1
    commitment_level: float = 0.0       # 0-1
    trust: float = 0.0                  # 0-1
    intimacy: float = 0.0               # 0-1
    formed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_interaction: datetime = field(default_factory=lambda: datetime.now(UTC))


class LustSystem:
    """
    LUST System — Reproductive/mating drives and pair-bonding.

    Based on Panksepp's LUST system:
    - Mediated by gonadal hormones and dopamine
    - Drives mate seeking and courtship
    - Pair-bonding via oxytocin/vasopressin systems
    - In AI: abstracted as attraction, bonding, partnership formation
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.lust_signals: list[LustSignal] = []
        self.pair_bonds: dict[str, PairBond] = {}  # partner_id -> PairBond
        self.active_attraction: LustSignal | None = None

        # Parameters
        self.attraction_threshold = 0.4
        self.bonding_threshold = 0.6
        self.reciprocity_weight = 0.5
        self.novelty_bonus = 0.3
        self.bond_decay_rate = 0.995  # Very slow decay

    def activate_lust(
        self,
        trigger: LustTrigger,
        target: str,
        attraction_strength: float = 0.5,
        perceived_reciprocity: float = 0.0,
        context: dict[str, Any] | None = None
    ) -> LustSignal:
        """
        Activate the LUST system.

        Args:
            trigger: What triggered the attraction
            target: Target of attraction
            attraction_strength: Initial attraction strength (0-1)
            perceived_reciprocity: Perceived mutual interest (0-1)
            context: Additional context

        Returns:
            LustSignal
        """
        intensity_val = attraction_strength

        # Reciprocity amplifies
        intensity_val += perceived_reciprocity * self.reciprocity_weight

        # Novelty bonus
        if trigger == LustTrigger.NOVELTY:
            intensity_val += self.novelty_bonus

        # Determine intensity level
        if intensity_val < 0.3:
            level = LustIntensity.INTEREST
        elif intensity_val < 0.6:
            level = LustIntensity.DESIRE
        elif intensity_val < 0.85:
            level = LustIntensity.PASSION
        else:
            level = LustIntensity.OBSESSION

        # Bonding desire increases with reciprocity and intensity
        bonding = (intensity_val + perceived_reciprocity) / 2

        signal = LustSignal(
            trigger=trigger,
            intensity=level,
            intensity_value=min(1.0, intensity_val),
            target=target,
            reciprocity=perceived_reciprocity,
            bonding_desire=min(1.0, bonding),
            context=context or {}
        )

        self.lust_signals.append(signal)
        self.active_attraction = signal

        # Check for pair-bond formation
        self._check_pair_bond(target, perceived_reciprocity, intensity_val)

        return signal

    def _check_pair_bond(self, target: str, reciprocity: float, intensity: float) -> None:
        """Check if pair-bond should form or strengthen."""
        if target not in self.pair_bonds:
            if reciprocity > 0.5 and intensity > 0.6:
                # Form new pair-bond
                self.pair_bonds[target] = PairBond(
                    partner_id=target,
                    bond_strength=0.3,
                    commitment_level=0.2,
                    trust=0.4,
                    intimacy=0.2
                )
        else:
            bond = self.pair_bonds[target]
            # Strengthen existing bond
            bond.bond_strength = min(1.0, bond.bond_strength + 0.02)
            bond.commitment_level = min(1.0, bond.commitment_level + 0.01)
            bond.trust = min(1.0, bond.trust + 0.01)
            bond.intimacy = min(1.0, bond.intimacy + 0.015)
            bond.last_interaction = datetime.now(UTC)

    def interact_with_partner(self, partner_id: str, positive: bool = True) -> None:
        """Record interaction with a partner."""
        if partner_id in self.pair_bonds:
            bond = self.pair_bonds[partner_id]
            if positive:
                bond.bond_strength = min(1.0, bond.bond_strength + 0.01)
                bond.trust = min(1.0, bond.trust + 0.005)
                bond.intimacy = min(1.0, bond.intimacy + 0.005)
            else:
                bond.bond_strength = max(0.0, bond.bond_strength - 0.02)
                bond.trust = max(0.0, bond.trust - 0.01)
                bond.intimacy = max(0.0, bond.intimacy - 0.01)
            bond.last_interaction = datetime.now(UTC)

    def apply_decay(self) -> None:
        """Apply decay to bonds and active attraction (call each tick)."""
        if self.active_attraction:
            self.active_attraction.intensity_value *= 0.95
            if self.active_attraction.intensity_value < 0.1:
                self.active_attraction = None

        # Slow bond decay
        for bond in self.pair_bonds.values():
            bond.bond_strength *= self.bond_decay_rate
            bond.commitment_level *= 0.999
            bond.trust *= 0.9995

    def get_lust_state(self) -> dict[str, Any]:
        """Get current LUST system state."""
        return {
            "active_attraction": self.active_attraction is not None,
            "target": self.active_attraction.target if self.active_attraction else None,
            "intensity": self.active_attraction.intensity.value if self.active_attraction else None,
            "reciprocity": self.active_attraction.reciprocity if self.active_attraction else 0.0,
            "pair_bonds": len(self.pair_bonds),
            "strong_bonds": len([b for b in self.pair_bonds.values() if b.bond_strength > 0.7])
        }

    def get_bond_state(self, partner_id: str) -> dict[str, Any] | None:
        """Get state of a specific pair-bond."""
        if partner_id not in self.pair_bonds:
            return None
        bond = self.pair_bonds[partner_id]
        return {
            "partner_id": bond.partner_id,
            "bond_strength": bond.bond_strength,
            "commitment_level": bond.commitment_level,
            "trust": bond.trust,
            "intimacy": bond.intimacy,
            "formed_at": bond.formed_at.isoformat(),
            "last_interaction": bond.last_interaction.isoformat()
        }

    def export_state(self) -> dict:
        """Export LUST system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_lust_state(),
            "bonds": {pid: self.get_bond_state(pid) for pid in self.pair_bonds},
            "parameters": {
                "attraction_threshold": self.attraction_threshold,
                "bonding_threshold": self.bonding_threshold,
                "reciprocity_weight": self.reciprocity_weight,
                "novelty_bonus": self.novelty_bonus,
                "bond_decay_rate": self.bond_decay_rate
            }
        }


# MCP Tool Interface Functions

def activate_lust(trigger: str, target: str, attraction_strength: float, reciprocity: float, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Activate the LUST system.

    Args:
        trigger: Trigger type (attraction, proximity, reciprocity, novelty, bonding)
        target: Target of attraction
        attraction_strength: Initial attraction (0-1)
        reciprocity: Perceived reciprocity (0-1)
        context: Additional context

    Returns:
        LustSignal
    """
    return {
        "tool": "activate_lust",
        "trigger": trigger,
        "target": target,
        "attraction_strength": attraction_strength,
        "reciprocity": reciprocity,
        "context": context or {},
        "status": "interface_only"
    }


def interact_with_partner(partner_id: str, positive: bool) -> dict[str, Any]:
    """
    MCP Tool: Record interaction with partner.

    Args:
        partner_id: Partner ID
        positive: Whether interaction was positive

    Returns:
        Updated bond state
    """
    return {
        "tool": "interact_with_partner",
        "partner_id": partner_id,
        "positive": positive,
        "status": "interface_only"
    }
