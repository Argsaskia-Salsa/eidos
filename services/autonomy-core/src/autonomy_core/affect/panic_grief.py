"""
PANIC/GRIEF System — Separation distress, loss processing, social bond rupture response.

Implements:
- Separation distress
- Loss processing
- Social bond rupture response
- Grief processing stages
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class PanicTrigger(Enum):
    """What triggers the PANIC/GRIEF system."""
    SEPARATION = "separation"           # Separation from attachment figure
    LOSS = "loss"                       # Loss of loved one/resource
    ABANDONMENT = "abandonment"         # Perceived abandonment
    REJECTION = "rejection"             # Social rejection
    ISOLATION = "isolation"             # Social isolation
    BOND_RUPTURE = "bond_rupture"       # Bond broken


class GriefStage(Enum):
    """Stages of grief processing (Kübler-Ross inspired)."""
    SHOCK = "shock"                     # Initial shock/numbness
    DENIAL = "denial"                   # Denial of loss
    ANGER = "anger"                     # Anger at loss
    BARGAINING = "bargaining"           # Attempts to reverse
    DEPRESSION = "depression"           # Deep sadness
    ACCEPTANCE = "acceptance"           # Acceptance
    REINTEGRATION = "reintegration"     # Moving forward


class PanicIntensity(Enum):
    """Levels of PANIC/GRIEF activation."""
    DISTRESS = "distress"               # Mild distress
    PANIC = "panic"                     # Acute panic
    DESPAIR = "despair"                 # Deep despair
    AGONY = "agony"                     # Overwhelming agony


@dataclass
class PanicSignal:
    """A PANIC/GRIEF system activation signal."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    trigger: PanicTrigger = PanicTrigger.SEPARATION
    intensity: PanicIntensity = PanicIntensity.DISTRESS
    intensity_value: float = 0.0
    target: str = ""                    # Lost/separated target
    grief_stage: GriefStage = GriefStage.SHOCK
    separation_distress: float = 0.0    # Separation distress level
    loss_magnitude: float = 0.0         # Magnitude of loss
    withdrawal: float = 0.0             # Social withdrawal urge
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class GriefProcess:
    """A grief processing episode."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    loss_target: str = ""
    loss_type: str = ""                 # death, separation, rejection, etc.
    current_stage: GriefStage = GriefStage.SHOCK
    stage_progress: float = 0.0         # 0-1 within stage
    intensity: float = 0.0
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    stage_entered_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed: bool = False


class PanicGriefSystem:
    """
    PANIC/GRIEF System — Separation distress and grief processing.

    Based on Panksepp's PANIC/GRIEF system:
    - Mediated by separation distress circuitry (ACC, PAG, oxytocin/opioid withdrawal)
    - Separation distress calls (in mammals: ultrasonic vocalizations)
    - Grief as prolonged separation distress
    - Social bond rupture response
    """

    def __init__(self, self_agent_id: str = "autonomy_core"):
        self.self_agent_id = self_agent_id
        self.panic_signals: list[PanicSignal] = []
        self.grief_processes: list[GriefProcess] = []
        self.active_grief: GriefProcess | None = None
        self.active_panic: PanicSignal | None = None

        # Attachment figures (for separation distress)
        self.attachment_figures: dict[str, float] = {}  # figure_id -> bond_strength

        # Parameters
        self.separation_threshold = 0.4
        self.grief_threshold = 0.6
        self.stage_transition_threshold = 0.7
        self.opioid_withdrawal_proxy = 0.0  # Proxy for opioid system withdrawal

    def trigger_panic(
        self,
        trigger: PanicTrigger,
        target: str,
        bond_strength: float = 0.5,
        context: dict[str, Any] | None = None
    ) -> PanicSignal:
        """
        Trigger the PANIC/GRIEF system.

        Args:
            trigger: What triggered the panic/grief
            target: Target of attachment/loss
            bond_strength: Strength of bond with target (0-1)
            context: Additional context

        Returns:
            PanicSignal
        """
        intensity_val = bond_strength * 0.8

        if trigger == PanicTrigger.LOSS or trigger == PanicTrigger.BOND_RUPTURE:
            intensity_val = min(1.0, intensity_val + 0.3)

        # Determine intensity level
        if intensity_val < 0.3:
            level = PanicIntensity.DISTRESS
        elif intensity_val < 0.55:
            level = PanicIntensity.PANIC
        elif intensity_val < 0.8:
            level = PanicIntensity.DESPAIR
        else:
            level = PanicIntensity.AGONY

        # Initial grief stage
        stage = GriefStage.SHOCK

        signal = PanicSignal(
            trigger=trigger,
            intensity=level,
            intensity_value=min(1.0, intensity_val),
            target=target,
            grief_stage=stage,
            separation_distress=bond_strength,
            loss_magnitude=bond_strength if trigger in (PanicTrigger.LOSS, PanicTrigger.BOND_RUPTURE) else 0.0,
            withdrawal=bond_strength * 0.5,
            context=context or {}
        )

        self.panic_signals.append(signal)
        self.active_panic = signal

        # Opioid withdrawal proxy increases with bond strength
        self.opioid_withdrawal_proxy = min(1.0, self.opioid_withdrawal_proxy + bond_strength * 0.3)

        # Start grief process for significant losses
        if trigger in (PanicTrigger.LOSS, PanicTrigger.BOND_RUPTURE, PanicTrigger.ABANDONMENT):
            self._start_grief_process(target, trigger.value, intensity_val)

        return signal

    def _start_grief_process(self, target: str, loss_type: str, intensity: float) -> None:
        """Start a grief processing episode."""
        grief = GriefProcess(
            loss_target=target,
            loss_type=loss_type,
            current_stage=GriefStage.SHOCK,
            intensity=intensity
        )
        self.grief_processes.append(grief)
        self.active_grief = grief

    def register_attachment_figure(self, figure_id: str, bond_strength: float) -> None:
        """Register an attachment figure for separation distress tracking."""
        self.attachment_figures[figure_id] = bond_strength

    def separation_event(self, figure_id: str, expected_return: bool = False) -> PanicSignal | None:
        """
        Handle separation from attachment figure.

        Args:
            figure_id: The attachment figure
            expected_return: Whether return is expected

        Returns:
            PanicSignal if triggered
        """
        bond_strength = self.attachment_figures.get(figure_id, 0.5)

        if not expected_return:
            # Permanent separation = loss
            return self.trigger_panic(PanicTrigger.LOSS, figure_id, bond_strength)
        else:
            # Temporary separation
            return self.trigger_panic(PanicTrigger.SEPARATION, figure_id, bond_strength * 0.6)

    def advance_grief_stage(self) -> bool:
        """
        Advance the active grief process to next stage.

        Returns:
            True if stage advanced
        """
        if not self.active_grief:
            return False

        grief = self.active_grief
        stages = list(GriefStage)
        current_idx = stages.index(grief.current_stage)

        if current_idx < len(stages) - 1:
            grief.current_stage = stages[current_idx + 1]
            grief.stage_progress = 0.0
            grief.stage_entered_at = datetime.now(UTC)
            return True
        else:
            # Reached acceptance -> reintegration
            grief.current_stage = GriefStage.REINTEGRATION
            grief.completed = True
            self.active_grief = None
            return True

    def process_grief_tick(self) -> None:
        """Process grief progression (call each tick)."""
        if not self.active_grief:
            return

        grief = self.active_grief
        grief.stage_progress += 0.02  # Slow progression

        # Auto-advance stages based on progress
        if grief.stage_progress >= self.stage_transition_threshold:
            self.advance_grief_stage()

    def apply_decay(self) -> None:
        """Apply decay to panic and opioid withdrawal (call each tick)."""
        if self.active_panic:
            self.active_panic.intensity_value *= 0.95
            if self.active_panic.intensity_value < 0.1:
                self.active_panic = None

        # Opioid withdrawal decay (slow)
        self.opioid_withdrawal_proxy = max(0.0, self.opioid_withdrawal_proxy * 0.995)

        # Process grief
        self.process_grief_tick()

    def get_panic_grief_state(self) -> dict[str, Any]:
        """Get current PANIC/GRIEF system state."""
        return {
            "active_panic": self.active_panic is not None,
            "panic_target": self.active_panic.target if self.active_panic else None,
            "panic_intensity": self.active_panic.intensity.value if self.active_panic else None,
            "active_grief": self.active_grief is not None,
            "grief_target": self.active_grief.loss_target if self.active_grief else None,
            "grief_stage": self.active_grief.current_stage.value if self.active_grief else None,
            "grief_progress": self.active_grief.stage_progress if self.active_grief else 0.0,
            "opioid_withdrawal": self.opioid_withdrawal_proxy,
            "attachment_figures": len(self.attachment_figures),
            "grief_processes_total": len(self.grief_processes),
            "completed_grief": len([g for g in self.grief_processes if g.completed])
        }

    def get_grief_statistics(self) -> dict[str, Any]:
        """Get grief processing statistics."""
        if not self.grief_processes:
            return {"total": 0}

        total = len(self.grief_processes)
        completed = len([g for g in self.grief_processes if g.completed])
        by_stage = {}
        for g in self.grief_processes:
            by_stage[g.current_stage.value] = by_stage.get(g.current_stage.value, 0) + 1

        return {
            "total_grief_processes": total,
            "completed": completed,
            "in_progress": total - completed,
            "by_stage": by_stage,
            "completion_rate": completed / total if total > 0 else 0.0
        }

    def export_state(self) -> dict:
        """Export PANIC/GRIEF system state."""
        return {
            "self_agent_id": self.self_agent_id,
            "state": self.get_panic_grief_state(),
            "statistics": self.get_grief_statistics(),
            "parameters": {
                "separation_threshold": self.separation_threshold,
                "grief_threshold": self.grief_threshold,
                "stage_transition_threshold": self.stage_transition_threshold
            }
        }


# MCP Tool Interface Functions

def trigger_panic(trigger: str, target: str, bond_strength: float, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    MCP Tool: Trigger the PANIC/GRIEF system.

    Args:
        trigger: Trigger type (separation, loss, abandonment, rejection, isolation, bond_rupture)
        target: Target of attachment/loss
        bond_strength: Bond strength (0-1)
        context: Additional context

    Returns:
        PanicSignal
    """
    return {
        "tool": "trigger_panic",
        "trigger": trigger,
        "target": target,
        "bond_strength": bond_strength,
        "context": context or {},
        "status": "interface_only"
    }


def separation_event(figure_id: str, expected_return: bool = False) -> dict[str, Any]:
    """
    MCP Tool: Handle separation from attachment figure.

    Args:
        figure_id: Attachment figure ID
        expected_return: Whether return is expected

    Returns:
        PanicSignal or None
    """
    return {
        "tool": "separation_event",
        "figure_id": figure_id,
        "expected_return": expected_return,
        "status": "interface_only"
    }
