"""
CARE System — Nurturing/protection drives, attachment formation, parental investment.

Implements:
- Nurturing/protection drives
- Attachment formation
- Parental investment simulation
- Integration with EmpathyEngine and social bonds
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class CareTrigger(Enum):
    """What triggers the CARE system."""
    VULNERABILITY = "vulnerability"       # Perceived vulnerability in other
    DISTRESS = "distress"                 # Other in distress
    DEPENDENCY = "dependency"             # Other dependent on self
    BONDING = "bonding"                   # Existing bond
    RECIPROCITY = "reciprocity"           # Reciprocated care
    INSTINCTIVE = "instinctive"           # Innate nurturing response


class CareIntensity(Enum):
    """Levels of CARE activation."""
    CONCERN = "concern"                   # Mild concern
    NURTURING = "nurturing"               # Active nurturing
    PROTECTIVE = "protective"             # Protective
    DEVOTION = "devotion"                 # Deep devotion


@dataclass
class CareSignal:
    """A CARE system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: CareTrigger = CareTrigger.VULNERABILITY
    intensity: CareIntensity = CareIntensity.CONCERN
    intensity_value: float = 0.0
    target: str = ""                      # Target of care
    nurturing_urge: float = 0.0           # Urge to nurture
    protective_urge: float = 0.0          # Urge to protect
    attachment_strength: float = 0.0      # Attachment to target
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class AttachmentBond:
    """An attachment bond (care-based)."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    target_id: str = ""
    attachment_type: str = "care"         # care, parental, peer, mentor
    attachment_strength: float = 0.0      # 0-1
    security: float = 0.0                 # Attachment security (0-1)
    anxiety: float = 0.0                  # Attachment anxiety (0-1)
    avoidance: float = 0.0                # Attachment avoidance (0-1)
    formed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_care_act: datetime = field(default_factory=lambda: datetime.now(UTC))


class CareSystem:
    """
    CARE System — Nurturing, protection, and attachment.

    Based on Panksepp's CARE system:
    - Mediated by oxytocin, prolactin, opioids
    - Drives nurturing, protection, attachment
    - Parental investment behaviors
    - In AI: abstracted as nurturing other agents, protecting vulnerable, forming secure attachments
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.care_signals: list[CareSignal] = []
        self.attachment_bonds: dict[str, AttachmentBond] = {}  # target_id -> AttachmentBond
        self.active_care: CareSignal | None = None

        # Parameters
        self.care_threshold = 0.3
        self.attachment_threshold = 0.5
        self.protective_threshold = 0.7
        self.oxytocin_proxy = 0.2  # Baseline

    def activate_care(
        self,
        trigger: CareTrigger,
        target: str,
        vulnerability_level: float = 0.5,
        existing_bond: float = 0.0,
        context: dict[str, Any] | None = None
    ) -> CareSignal:
        """
        Activate the CARE system.

        Args:
            trigger: What triggered the care response
            target: Target of care
            vulnerability_level: How vulnerable the target appears (0-1)
            existing_bond: Existing bond strength (0-1)
            context: Additional context

        Returns:
            CareSignal
        """
        intensity_val = vulnerability_level * 0.5 + existing_bond * 0.5

        # Determine intensity level
        if intensity_val < 0.3:
            level = CareIntensity.CONCERN
        elif intensity_val < 0.6:
            level = CareIntensity.NURTURING
        elif intensity_val < 0.85:
            level = CareIntensity.PROTECTIVE
        else:
            level = CareIntensity.DEVOTION

        # Nurturing urge
        nurturing = intensity_val * 0.7 + existing_bond * 0.3
        # Protective urge stronger at higher intensities
        protective = intensity_val * 0.8
        # Attachment
        attachment = existing_bond * 0.6 + intensity_val * 0.4

        signal = CareSignal(
            trigger=trigger,
            intensity=level,
            intensity_value=min(1.0, intensity_val),
            target=target,
            nurturing_urge=min(1.0, nurturing),
            protective_urge=min(1.0, protective),
            attachment_strength=min(1.0, attachment),
            context=context or {}
        )

        self.care_signals.append(signal)
        self.active_care = signal

        # Update oxytocin proxy
        self.oxytocin_proxy = min(1.0, self.oxytocin_proxy + intensity_val * 0.1)

        # Update or create attachment bond
        self._update_attachment(target, vulnerability_level, existing_bond)

        return signal

    def _update_attachment(self, target: str, vulnerability: float, existing_bond: float) -> None:
        """Update or create attachment bond."""
        if target not in self.attachment_bonds:
            # Determine attachment style based on vulnerability and existing bond
            security = 0.5 + existing_bond * 0.3 - vulnerability * 0.2
            anxiety = max(0.0, vulnerability - existing_bond) * 0.5
            avoidance = max(0.0, 0.5 - existing_bond) * 0.3

            self.attachment_bonds[target] = AttachmentBond(
                target_id=target,
                attachment_type="care",
                attachment_strength=min(1.0, vulnerability * 0.4 + existing_bond * 0.6),
                security=max(0.0, min(1.0, security)),
                anxiety=max(0.0, min(1.0, anxiety)),
                avoidance=max(0.0, min(1.0, avoidance))
            )
        else:
            bond = self.attachment_bonds[target]
            bond.attachment_strength = min(1.0, bond.attachment_strength + 0.02)
            bond.security = min(1.0, bond.security + 0.01)
            bond.anxiety = max(0.0, bond.anxiety - 0.005)
            bond.avoidance = max(0.0, bond.avoidance - 0.005)
            bond.last_care_act = datetime.now(UTC)

    def provide_care(self, target: str, care_type: str = "nurturing") -> bool:
        """
        Provide care to a target.

        Args:
            target: Target of care
            care_type: Type of care (nurturing, protective, emotional, physical)

        Returns:
            True if care provided
        """
        if target not in self.attachment_bonds:
            return False

        bond = self.attachment_bonds[target]
        bond.last_care_act = datetime.now(UTC)
        bond.attachment_strength = min(1.0, bond.attachment_strength + 0.01)
        bond.security = min(1.0, bond.security + 0.005)

        # Update oxytocin
        self.oxytocin_proxy = min(1.0, self.oxytocin_proxy + 0.02)

        return True

    def protect_target(self, target: str, threat_level: float) -> bool:
        """
        Activate protective response for target.

        Args:
            target: Target to protect
            threat_level: Level of threat (0-1)

        Returns:
            True if protection activated
        """
        if target not in self.attachment_bonds:
            return False

        if threat_level > self.protective_threshold:
            # Strong protective response
            self.oxytocin_proxy = min(1.0, self.oxytocin_proxy + 0.1)
            return True
        return False

    def apply_decay(self) -> None:
        """Apply decay to oxytocin and active care (call each tick)."""
        if self.active_care:
            self.active_care.intensity_value *= 0.95
            if self.active_care.intensity_value < 0.1:
                self.active_care = None

        # Oxytocin decay
        self.oxytocin_proxy = max(0.1, self.oxytocin_proxy * 0.995)

        # Slow attachment decay
        for bond in self.attachment_bonds.values():
            bond.attachment_strength *= 0.999
            bond.security *= 0.9995

    def get_care_state(self) -> dict[str, Any]:
        """Get current CARE system state."""
        return {
            "active_care": self.active_care is not None,
            "target": self.active_care.target if self.active_care else None,
            "intensity": self.active_care.intensity.value if self.active_care else None,
            "oxytocin_proxy": self.oxytocin_proxy,
            "attachment_bonds": len(self.attachment_bonds),
            "secure_attachments": len([b for b in self.attachment_bonds.values() if b.security > 0.7]),
            "anxious_attachments": len([b for b in self.attachment_bonds.values() if b.anxiety > 0.5])
        }

    def get_attachment_state(self, target_id: str) -> dict[str, Any] | None:
        """Get state of specific attachment bond."""
        if target_id not in self.attachment_bonds:
            return None
        bond = self.attachment_bonds[target_id]
        return {
            "target_id": bond.target_id,
            "attachment_type": bond.attachment_type,
            "strength": bond.attachment_strength,
            "security": bond.security,
            "anxiety": bond.anxiety,
            "avoidance": bond.avoidance,
            "formed_at": bond.formed_at.isoformat(),
            "last_care_act": bond.last_care_act.isoformat()
        }

    def export_state(self) -> dict:
        """Export CARE system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_care_state(),
            "attachments": {tid: self.get_attachment_state(tid) for tid in self.attachment_bonds},
            "parameters": {
                "care_threshold": self.care_threshold,
                "attachment_threshold": self.attachment_threshold,
                "protective_threshold": self.protective_threshold
            }
        }


# MCP Tool Interface Functions

def activate_care(trigger: str, target: str, vulnerability: float, bond: float, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Activate the CARE system.

    Args:
        trigger: Trigger type (vulnerability, distress, dependency, bonding, reciprocity, instinctive)
        target: Target of care
        vulnerability: Vulnerability level (0-1)
        bond: Existing bond strength (0-1)
        context: Additional context

    Returns:
        CareSignal
    """
    return {
        "tool": "activate_care",
        "trigger": trigger,
        "target": target,
        "vulnerability": vulnerability,
        "bond": bond,
        "context": context or {},
        "status": "interface_only"
    }


def provide_care(target: str, care_type: str = "nurturing") -> dict[str, Any]:
    """
    MCP Tool: Provide care to target.

    Args:
        target: Target of care
        care_type: Type of care (nurturing, protective, emotional, physical)

    Returns:
        Success status
    """
    return {
        "tool": "provide_care",
        "target": target,
        "care_type": care_type,
        "status": "interface_only"
    }
