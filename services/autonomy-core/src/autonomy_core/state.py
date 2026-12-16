import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

import portalocker
from eidos_shared.types import (
    CouplingType,
    DeliveryPriority,
    GoalPriority,
    GoalSpec,
    ScheduledDelivery,
    StressSignal,
    StressSource,
    SystemState,
)

from autonomy_core.config import AutonomyConfig


@dataclass
class StateVector:
    """Persisted state of the autonomous agent."""

    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_tick: datetime | None = None
    last_desire_cycle: datetime | None = None
    last_dream_cycle: datetime | None = None
    last_curiosity_tick: datetime | None = None
    valence: float = 0.0
    arousal: float = 0.5
    clarity: float = 0.5
    stress_level: float = 0.0
    stress_source: StressSource = StressSource.A_W
    # Phase 4.6 / G1 §4: autonomy-core-owned 3-channel stress state
    # (A_W / A_O / A_A levels, thresholds, dominant channel). Written by
    # CouplingStressDetector.sync_to_state_vector(); read-only for other services.
    stress_3channel: dict[str, Any] = field(default_factory=dict)
    # Phase 4.12 / G1 §4: rumination + self-efficacy state. Written by
    # RuminationDetector.sync_to_state_vector() and
    # SelfEfficacyTracker.sync_to_state_vector(); read-only for other services.
    rumination_status: dict[str, Any] = field(default_factory=dict)
    self_efficacy_scores: dict[str, Any] = field(default_factory=dict)
    # Phase 4.15 / G1 §4: grounding-layer read state. Written each tick by
    # Phase4TickLoop (PERCEIVE step): RealityTestingLayer coupling-quality
    # report, SocialModel coupling report, and the latest apperception
    # vector fetched via RPC from the apperception service (stale-vector
    # fallback keeps the previous value when the RPC is unavailable).
    reality_testing_state: dict[str, Any] = field(default_factory=dict)
    social_model_state: dict[str, Any] = field(default_factory=dict)
    apperception_vector: dict[str, Any] = field(default_factory=dict)
    # Phase 5.8.6.1: session identity snapshot hydrated from
    # ~/.hermes/session_context/identity.md at tick startup by
    # SessionContextLoader.hydrate_state_vector(); refreshed at tick end when
    # SOUL.md's mtime changed. JSON-safe dict (content may be None).
    session_identity: dict[str, Any] = field(default_factory=dict)
    leading_motive: str = "growth"
    coupling_formation_rate: float = 0.0
    ethical_A_O_idle_hours: float = 0.0
    # GAP1-P0-2 (phase1_gap_report_desire.md §8): strategic idle tracking
    # (symmetric to ethical_A_O) + PRER-11 continual-learning baseline.
    # Written by the tick's IdleHoursTracker / PRER-11 refresh; mirrored
    # onto SystemState via to_system_state().
    strategic_A_W_idle_hours: float = 0.0
    prer11_activation: float = 1.0
    valence_gradients: dict[str, float] = field(default_factory=dict)
    prediction_error_rate: float = 0.0
    prers_scores: dict[str, float] = field(default_factory=dict)
    active_couplings: dict[str, float] = field(default_factory=dict)
    agenda: list[GoalSpec] = field(default_factory=list)
    scheduled_deliveries: list[ScheduledDelivery] = field(default_factory=list)
    stress_history: list[StressSignal] = field(default_factory=list)
    tick_count: int = 0

    # Curiosity state
    curiosity_drive: float = 0.3
    curiosity_components: dict[str, float] = field(default_factory=dict)
    curiosity_safety_gate: bool = True
    curiosity_modulations: dict[str, float] = field(default_factory=dict)
    pixie_weight_modulation: float = 1.0
    goal_spawn_threshold: float = 0.5

    # IIT Extensions (Dream Cycle v2)
    phi_history: list[dict] = field(default_factory=list)
    concept_crystallization_log: list[dict] = field(default_factory=list)
    mice_registry: dict[str, dict] = field(default_factory=dict)
    voice_coupling_matrix: dict[str, dict[str, float]] = field(default_factory=dict)

    # Teleological Layer (Phase 3.8): goal + meaning continuity across sessions.
    # active_goals holds serialized goal dicts (see teleological_persistence.
    # serialize_active_goals); meaning_stats mirrors MeaningGenerationEngine
    # .get_meaning_stats(). valence_gradients already exists above.
    active_goals: list[dict] = field(default_factory=list)
    meaning_stats: dict[str, Any] = field(default_factory=dict)

    def to_system_state(self) -> SystemState:
        """Convert to SystemState for MCP calls."""
        return SystemState(
            timestamp=self.timestamp,
            valence=self.valence,
            arousal=self.arousal,
            clarity=self.clarity,
            stress_level=self.stress_level,
            stress_source=self.stress_source,
            leading_motive=self.leading_motive,
            coupling_formation_rate=self.coupling_formation_rate,
            ethical_A_O_idle_hours=self.ethical_A_O_idle_hours,
            strategic_A_W_idle_hours=self.strategic_A_W_idle_hours,
            prer11_activation=self.prer11_activation,
            valence_gradients=self.valence_gradients,
            prediction_error_rate=self.prediction_error_rate,
            prers_scores=self.prers_scores,
            active_couplings=self.active_couplings,
            meaning_stats=dict(self.meaning_stats) if self.meaning_stats else None,
        )

    def update_from_system_state(self, state: SystemState) -> None:
        """Update from SystemState after tick."""
        self.timestamp = state.timestamp
        self.valence = state.valence
        self.arousal = state.arousal
        self.clarity = state.clarity
        self.stress_level = state.stress_level
        self.stress_source = state.stress_source
        self.leading_motive = state.leading_motive
        self.coupling_formation_rate = state.coupling_formation_rate
        self.ethical_A_O_idle_hours = state.ethical_A_O_idle_hours
        # GAP1-P0-2: getattr keeps older SystemState-shaped test doubles working
        self.strategic_A_W_idle_hours = getattr(
            state, "strategic_A_W_idle_hours", self.strategic_A_W_idle_hours
        )
        self.prer11_activation = getattr(
            state, "prer11_activation", self.prer11_activation
        )
        self.valence_gradients = state.valence_gradients
        self.prediction_error_rate = state.prediction_error_rate
        self.prers_scores = state.prers_scores
        self.active_couplings = state.active_couplings
        self.meaning_stats = dict(getattr(state, "meaning_stats", None) or {})

    def desire_cycle_due(self, interval_hours: int = 6) -> bool:
        """Check if desire cycle is due."""
        if self.last_desire_cycle is None:
            return True
        elapsed = (datetime.now(UTC) - self.last_desire_cycle).total_seconds() / 3600
        return elapsed >= interval_hours

    def dream_cycle_due(self, interval_hours: int = 24) -> bool:
        """Check if dream cycle is due."""
        if self.last_dream_cycle is None:
            return True
        elapsed = (datetime.now(UTC) - self.last_dream_cycle).total_seconds() / 3600
        return elapsed >= interval_hours

    def to_dict(self) -> dict[str, Any]:
        """Serialize to dictionary for JSON storage."""
        data = asdict(self)
        data["timestamp"] = self.timestamp.isoformat()
        if self.last_tick:
            data["last_tick"] = self.last_tick.isoformat()
        if self.last_desire_cycle:
            data["last_desire_cycle"] = self.last_desire_cycle.isoformat()
        if self.last_dream_cycle:
            data["last_dream_cycle"] = self.last_dream_cycle.isoformat()
        if self.last_curiosity_tick:
            data["last_curiosity_tick"] = self.last_curiosity_tick.isoformat()
        data["stress_source"] = self.stress_source.value
        data["agenda"] = [self._goal_spec_to_dict(g) for g in self.agenda]
        data["scheduled_deliveries"] = [
            self._scheduled_delivery_to_dict(d) for d in self.scheduled_deliveries
        ]
        data["stress_history"] = [
            {
                "level": s.level,
                "source": s.source.value,
                "coupling_type": s.coupling_type.value,
                "timestamp": s.timestamp.isoformat(),
                # Phase 5.5.2 — voice attribution roundtrip (None-safe)
                "voice_id": s.voice_id,
            }
            for s in self.stress_history
        ]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StateVector":
        """Deserialize from dictionary."""
        data = data.copy()
        # Filter out unknown fields that may have been added by migrations
        known_fields = {
            'timestamp', 'last_tick', 'last_desire_cycle', 'last_dream_cycle',
            'last_curiosity_tick', 'valence', 'arousal', 'clarity', 'stress_level',
            'stress_source', 'leading_motive', 'coupling_formation_rate',
            'ethical_A_O_idle_hours', 'strategic_A_W_idle_hours',
            'prer11_activation', 'valence_gradients', 'prediction_error_rate',
            'prers_scores', 'active_couplings', 'agenda', 'scheduled_deliveries',
            'stress_history', 'tick_count', 'curiosity_drive',
            'curiosity_components', 'curiosity_safety_gate', 'curiosity_modulations',
            'pixie_weight_modulation', 'goal_spawn_threshold',
            'phi_history', 'concept_crystallization_log', 'mice_registry',
            'voice_coupling_matrix', 'active_goals', 'meaning_stats',
            'stress_3channel', 'rumination_status', 'self_efficacy_scores',
            'reality_testing_state', 'social_model_state', 'apperception_vector',
            'session_identity'
        }
        # Remove unknown fields
        filtered_data = {k: v for k, v in data.items() if k in known_fields}
        
        filtered_data["timestamp"] = datetime.fromisoformat(filtered_data["timestamp"])
        if filtered_data.get("last_tick"):
            filtered_data["last_tick"] = datetime.fromisoformat(filtered_data["last_tick"])
        if filtered_data.get("last_desire_cycle"):
            filtered_data["last_desire_cycle"] = datetime.fromisoformat(filtered_data["last_desire_cycle"])
        if filtered_data.get("last_dream_cycle"):
            filtered_data["last_dream_cycle"] = datetime.fromisoformat(filtered_data["last_dream_cycle"])
        if filtered_data.get("last_curiosity_tick"):
            filtered_data["last_curiosity_tick"] = datetime.fromisoformat(filtered_data["last_curiosity_tick"])
        filtered_data["stress_source"] = StressSource(filtered_data["stress_source"])
        filtered_data["agenda"] = [cls._dict_to_goal_spec(g) for g in filtered_data.get("agenda", [])]
        filtered_data["scheduled_deliveries"] = [
            cls._dict_to_scheduled_delivery(d) for d in filtered_data.get("scheduled_deliveries", [])
        ]
        filtered_data["stress_history"] = [
            StressSignal(
                level=s["level"],
                source=StressSource(s["source"]),
                coupling_type=CouplingType(s["coupling_type"]),
                timestamp=datetime.fromisoformat(s["timestamp"]),
                # Phase 5.5.2 — voice attribution; absent in pre-5.5 snapshots
                voice_id=s.get("voice_id"),
            )
            for s in filtered_data.get("stress_history", [])
        ]
        return cls(**filtered_data)

    @staticmethod
    def _goal_spec_to_dict(goal: GoalSpec) -> dict[str, Any]:
        return {
            "id": goal.id,
            "letter_type": goal.letter_type,
            "description": goal.description,
            "motive": goal.motive,
            "priority": goal.priority.value,
            "valence": goal.valence,
            "prers_dimensions": goal.prers_dimensions,
            "estimated_effort": goal.estimated_effort,
            "success_criteria": goal.success_criteria,
            "source": goal.source,
            "trigger_hash": goal.trigger_hash,
            "created_at": goal.created_at.isoformat(),
        }

    @staticmethod
    def _dict_to_goal_spec(data: dict[str, Any]) -> GoalSpec:
        return GoalSpec(
            id=data["id"],
            letter_type=data["letter_type"],
            description=data["description"],
            motive=data["motive"],
            priority=GoalPriority(data["priority"]),
            valence=data["valence"],
            prers_dimensions=data["prers_dimensions"],
            estimated_effort=data["estimated_effort"],
            success_criteria=data["success_criteria"],
            source=data["source"],
            trigger_hash=data["trigger_hash"],
            created_at=datetime.fromisoformat(data["created_at"]),
        )

    @staticmethod
    def _scheduled_delivery_to_dict(delivery: ScheduledDelivery) -> dict[str, Any]:
        goal_spec_dict = None
        if delivery.goal_spec:
            goal_spec_dict = StateVector._goal_spec_to_dict(delivery.goal_spec)
        return {
            "goal_spec_id": delivery.goal_spec_id,
            "letter_type": delivery.letter_type,
            "delivery_time": delivery.delivery_time.isoformat(),
            "slot": delivery.slot,
            "trigger_hash": delivery.trigger_hash,
            "priority": delivery.priority.value,
            "cooldown_remaining_hours": delivery.cooldown_remaining_hours,
            "goal_spec": goal_spec_dict,
        }

    @staticmethod
    def _dict_to_scheduled_delivery(data: dict[str, Any]) -> ScheduledDelivery:
        goal_spec = None
        if data.get("goal_spec"):
            goal_spec = StateVector._dict_to_goal_spec(data["goal_spec"])
        return ScheduledDelivery(
            goal_spec_id=data["goal_spec_id"],
            letter_type=data["letter_type"],
            delivery_time=datetime.fromisoformat(data["delivery_time"]),
            slot=data["slot"],
            trigger_hash=data["trigger_hash"],
            priority=DeliveryPriority(data["priority"]),
            cooldown_remaining_hours=data["cooldown_remaining_hours"],
            goal_spec=goal_spec,
        )


class StateVectorPersistence:
    """Handles atomic persistence of StateVector with backup rotation."""

    def __init__(self, config: AutonomyConfig):
        self.config = config
        self.path = config.state_vector_path
        self.backup_count = config.state_backup_count
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(self, state: StateVector) -> None:
        """Save state vector atomically with backup rotation."""
        data = state.to_dict()
        json_str = json.dumps(data, ensure_ascii=False, indent=2)

        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, delete=False, suffix=".tmp"
        ) as f:
            f.write(json_str)
            temp_name = f.name

        try:
            self._rotate_backups()
            os.replace(temp_name, self.path)
        except Exception:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
            raise

    def load(self) -> StateVector:
        """Load state vector, returning default if not found."""
        if not self.path.exists():
            return StateVector()

        with portalocker.Lock(self.path, timeout=5, mode="r") as f:
            data = json.load(f)
        return StateVector.from_dict(data)

    def _rotate_backups(self) -> None:
        """Rotate backup files, keeping only the last N."""
        for i in range(self.backup_count - 1, 0, -1):
            src = self.path.with_suffix(f".bak{i}")
            dst = self.path.with_suffix(f".bak{i + 1}")
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.rename(dst)

        if self.path.exists():
            bak1 = self.path.with_suffix(".bak1")
            if bak1.exists():
                bak1.unlink()
            self.path.rename(bak1)

    def get_state_for_mcp(self) -> dict[str, Any]:
        """Get current state for MCP read endpoint."""
        state = self.load()
        return state.to_dict()


def create_state_vector(config: AutonomyConfig) -> tuple[StateVector, StateVectorPersistence]:
    """Factory function to create StateVector and persistence."""
    persistence = StateVectorPersistence(config)
    state = persistence.load()
    return state, persistence
