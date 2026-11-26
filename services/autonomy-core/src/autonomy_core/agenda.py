import heapq
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from eidos_shared.types import GoalPriority, GoalSpec

from autonomy_core.config import AutonomyConfig


class IntentStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class Intent:
    """An actionable intent derived from a goal."""

    id: str
    goal_spec: GoalSpec
    priority: float
    created_at: datetime
    status: IntentStatus = IntentStatus.PENDING
    assigned_t1_tool: str | None = None
    deadline: datetime | None = None
    coupling_strength: float = 0.0
    feasibility: float = 1.0
    attempts: int = 0
    max_attempts: int = 3

    def __lt__(self, other: "Intent") -> bool:
        return self.priority > other.priority


class AgendaEngine:
    """Manages the agent's action agenda with priority-based scheduling."""

    def __init__(self, config: AutonomyConfig | None = None):
        self.config = config or AutonomyConfig()
        self._queue: list[Intent] = []
        self._completed: list[Intent] = []
        self._failed: list[Intent] = []

    def enqueue(
        self, goal_spec: GoalSpec, coupling_strength: float = 0.5, feasibility: float = 1.0
    ) -> Intent:
        """Add a goal to the agenda with computed priority."""
        deadline = self._calculate_deadline(goal_spec)
        priority = self._calculate_priority(goal_spec, coupling_strength, feasibility, deadline)

        intent = Intent(
            id=str(uuid.uuid4())[:8],
            goal_spec=goal_spec,
            priority=priority,
            created_at=datetime.now(UTC),
            deadline=deadline,
            coupling_strength=coupling_strength,
            feasibility=feasibility,
        )
        heapq.heappush(self._queue, intent)
        return intent

    def dequeue(self) -> Intent | None:
        """Remove and return the highest priority intent."""
        while self._queue:
            intent = heapq.heappop(self._queue)
            if intent.status == IntentStatus.PENDING:
                return intent
        return None

    def pop_next_action(self) -> Intent | None:
        """Get next actionable intent, marking it IN_PROGRESS."""
        intent = self.dequeue()
        if intent:
            intent.status = IntentStatus.IN_PROGRESS
            intent.attempts += 1
        return intent

    def reprioritize(self, system_state: Any) -> None:
        """Recalculate priorities for all pending intents."""
        if not self._queue:
            return

        active_couplings = getattr(system_state, "active_couplings", {})
        new_queue = []

        for intent in self._queue:
            if intent.status != IntentStatus.PENDING:
                continue

            coupling_strength = active_couplings.get(intent.goal_spec.motive, 0.5)
            intent.coupling_strength = coupling_strength
            intent.priority = self._calculate_priority(
                intent.goal_spec, coupling_strength, intent.feasibility, intent.deadline
            )
            new_queue.append(intent)

        heapq.heapify(new_queue)
        self._queue = new_queue

    def should_act_now(self, intent: Intent, system_state: Any) -> bool:
        """Determine if an intent should be acted on now."""
        if intent.status != IntentStatus.IN_PROGRESS:
            return False

        if intent.attempts >= intent.max_attempts:
            intent.status = IntentStatus.FAILED
            self._failed.append(intent)
            return False

        active_couplings = getattr(system_state, "active_couplings", {})
        coupling_strength = active_couplings.get(intent.goal_spec.motive, 0.0)

        return coupling_strength > 0.3

    def complete_intent(self, intent: Intent) -> None:
        """Mark intent as completed."""
        intent.status = IntentStatus.COMPLETED
        self._completed.append(intent)

    def fail_intent(self, intent: Intent, error: str | None = None) -> None:
        """Mark intent as failed."""
        intent.status = IntentStatus.FAILED
        self._failed.append(intent)

    def block_intent(self, intent: Intent, reason: str) -> None:
        """Mark intent as blocked."""
        intent.status = IntentStatus.BLOCKED
        self._failed.append(intent)

    def get_pending(self) -> list[Intent]:
        """Get all pending intents sorted by priority."""
        return sorted([i for i in self._queue if i.status == IntentStatus.PENDING], reverse=True)

    def get_in_progress(self) -> list[Intent]:
        """Get all in-progress intents."""
        return [i for i in self._queue if i.status == IntentStatus.IN_PROGRESS]

    def clear_completed(self, max_keep: int = 100) -> None:
        """Clear old completed intents."""
        if len(self._completed) > max_keep:
            self._completed = self._completed[-max_keep:]

    def _calculate_deadline(self, goal_spec: GoalSpec) -> datetime | None:
        """Calculate deadline based on priority and effort."""
        from datetime import timedelta

        base_hours = {
            GoalPriority.CRITICAL: 1,
            GoalPriority.HIGH: 4,
            GoalPriority.MEDIUM: 12,
            GoalPriority.LOW: 24,
        }
        hours = base_hours.get(goal_spec.priority, 12) + goal_spec.estimated_effort * 2
        return datetime.now(UTC) + timedelta(hours=hours)

    def _calculate_priority(
        self,
        goal_spec: GoalSpec,
        coupling_strength: float,
        feasibility: float,
        deadline: datetime | None,
    ) -> float:
        """Calculate priority:
        deadline_factor * 0.4 + coupling_factor * 0.35 + feasibility * 0.25."""
        deadline_factor = self._deadline_factor(deadline)
        coupling_factor = coupling_strength

        return deadline_factor * 0.4 + coupling_factor * 0.35 + feasibility * 0.25

    def _deadline_factor(self, deadline: datetime | None) -> float:
        """Calculate urgency factor based on time until deadline."""
        if deadline is None:
            return 0.5

        now = datetime.now(UTC)
        if deadline <= now:
            return 1.0

        hours_left = (deadline - now).total_seconds() / 3600

        if hours_left <= 1:
            return 1.0
        elif hours_left <= 4:
            return 0.8
        elif hours_left <= 12:
            return 0.6
        elif hours_left <= 24:
            return 0.4
        else:
            return 0.2

    def __len__(self) -> int:
        return len(self._queue)

    def __bool__(self) -> bool:
        return bool(self._queue)
