#!/usr/bin/env python3
"""
AgendaEngine — Goal Queue Management with Prioritization
Eidos Migration — Phase 3

Adapts existing Goal (goal.py) and GoalPursuitMonitor (goal_monitor.py)
into a lightweight queue management layer without creating god classes.

Extended with T5.3 (User Value), T5.5 (TTL/Escalation), ThreeFilter integration,
GoalMonitor integration, and StateVector sync from coupling-architecture.
"""

from __future__ import annotations

import heapq
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from eidos_shared.types import GoalPriority, GoalSpec

from autonomy_core.config import AutonomyConfig
from autonomy_core.goal import Goal
from autonomy_core.goal_monitor import CouplingState, GoalEvaluation, GoalPursuitMonitor
from autonomy_core.state import StateVector

if TYPE_CHECKING:
    from autonomy_core.governance.types import ActionPlan

logger = logging.getLogger(__name__)

# ============================================================================
# LEGACY COMPATIBILITY
# ============================================================================


class IntentStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class Intent:
    """Legacy Intent class for backward compatibility."""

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


# ============================================================================
# EXTENDED GOAL FOR AGENDA ENGINE
# ============================================================================


@dataclass
class AgendaGoal:
    """
    Extended Goal for AgendaEngine with queue management fields.
    Wraps/adapts the existing Goal from goal.py
    """

    # Core identity (from Goal)
    goal_id: str
    description: str
    motive: str
    priority: GoalPriority
    valence: str  # "growth" | "protection" | "maintenance"
    prers_dimensions: list[str]
    estimated_effort: float
    success_criteria: str
    source: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    # AgendaEngine extensions
    deadline: datetime | None = None
    coupling_strength: float = 0.0
    feasibility: float = 0.5
    status: Literal[
        "pending", "active", "blocked", "completed", "abandoned", "clarify", "denied", "failed"
    ] = "pending"
    progress: float = 0.0
    intensity: float = 0.5  # desire intensity (if desire-driven)
    urgency: float = 0.0  # deadline-based urgency

    # T5.3: User value - explicit Captain's priority, goal weight, anchoring
    user_value: float = 0.0  # explicit Captain priority [0,1], 0 = not set by Captain

    # Computed priority (0.0-1.0)
    computed_priority: float = 0.0

    # Metadata
    metadata: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def from_goal(cls, goal: Goal) -> AgendaGoal:
        """Create AgendaGoal from existing Goal (goal.py)"""
        return cls(
            goal_id=goal.id,
            description=goal.description,
            motive=goal.motive,
            priority=goal.priority,
            valence=goal.valence,
            prers_dimensions=goal.prers_dimensions,
            estimated_effort=goal.estimated_effort,
            success_criteria=goal.success_criteria,
            source=goal.source,
            timestamp=goal.timestamp,
        )

    def to_legacy_goal(self) -> Goal:
        """Convert back to legacy Goal for compatibility"""
        return Goal(
            id=self.goal_id,
            description=self.description,
            motive=self.motive,
            priority=self.priority,
            valence=self.valence,
            prers_dimensions=self.prers_dimensions,
            estimated_effort=self.estimated_effort,
            success_criteria=self.success_criteria,
            source=self.source,
            timestamp=self.timestamp,
        )


# ============================================================================
# ACTION DEFINITION
# ============================================================================


class ActionType(Enum):
    LLM_REASON = "llm_reason"
    LLM_DECIDE = "llm_decide"
    LLM_SYNTHESIZE = "llm_synthesize"
    TOOL_CALL = "tool_call"
    FILE_OP = "file_op"
    WAIT = "wait"
    INTERNAL = "internal"
    VOICE_SPAWN = "voice_spawn"
    GOAL_ACTION = "goal_action"
    HINDSIGHT_QUERY = "hindsight_query"
    COUPLING_ADJUST = "coupling_adjust"
    UNKNOWN_TOOL = "unknown_tool"


@dataclass
class AgendaAction:
    """Action in the agenda queue"""

    action_id: str
    goal_id: str
    type: ActionType
    params: dict = field(default_factory=dict)
    estimated_effort: float = 0.0
    prerequisites: list[str] = field(default_factory=list)  # action_ids
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    result: Any | None = None
    error: str | None = None


# ============================================================================
# PRIORITY COMPUTATION
# ============================================================================


def compute_deadline_urgency(goal: AgendaGoal, state: Any) -> float:
    """Compute deadline-based urgency (0.0-1.0)

    Returns 0.0 if no deadline (optional, not a violation).
    """
    if goal.deadline is None:
        return 0.0  # No deadline = no urgency (optional, not a violation)

    now = datetime.now(UTC)
    if goal.deadline <= now:
        return 1.0  # Overdue = maximum urgency

    hours_left = (goal.deadline - now).total_seconds() / 3600

    # Hyperbolic decay: saturates at 1.0 for horizons <= 23h, then decays
    # (48h -> ~0.49, 72h -> ~0.33, 1 week -> ~0.14). Parity with coupling-arch.
    if hours_left <= 0:
        return 1.0
    return min(1.0, 24.0 / (hours_left + 1.0))


def compute_priority(goal: AgendaGoal, state: Any) -> float:
    """
    Compute goal priority using the formula with user_value (T5.3):

    priority = deadline_urgency * 0.30 +
               intensity * 0.25 +
               coupling_strength * 0.20 +
               feasibility * 0.10 +
               user_value * 0.15

    Weights sum to 1.0.
    deadline is optional (not a violation if missing).
    """
    deadline_urgency = compute_deadline_urgency(goal, state)

    # Intensity: from goal (desire-driven) or default
    intensity = goal.intensity

    # Coupling strength: how aligned with current leading motive
    coupling_strength = goal.coupling_strength
    if hasattr(state, "leading_motive") and goal.motive == state.leading_motive:
        coupling_strength = max(coupling_strength, 0.8)

    # Feasibility: based on valence alignment
    if hasattr(state, "valence_gradients"):
        valence_map = {
            "strategic_A_W": state.valence_gradients.get("strategic_A_W", 0.0),
            "ethical_A_O": state.valence_gradients.get("ethical_A_O", 0.0),
            "adaptive_A_A": state.valence_gradients.get("adaptive_A_A", 0.0),
            "pattern_A_W": state.valence_gradients.get("pattern_A_W", 0.0),
            "exploratory_A_W": state.valence_gradients.get("exploratory_A_W", 0.0),
        }
    elif hasattr(state, "strategic_A_W_valence"):
        valence_map = {
            "strategic_A_W": state.strategic_A_W_valence,
            "ethical_A_O": state.ethical_A_O_valence,
            "adaptive_A_A": state.adaptive_A_A_valence,
            "pattern_A_W": state.pattern_A_W_valence,
            "exploratory_A_W": state.exploratory_A_W_valence,
        }
    else:
        valence_map = {}

    current_valence = valence_map.get(goal.motive, 0.0)
    feasibility = max(0.0, min(1.0, (current_valence + 0.5)))  # -0.5 to 0.5 -> 0.0 to 1.0

    # User value: explicit Captain priority [0,1]
    user_value = goal.user_value

    priority = (
        deadline_urgency * 0.30
        + intensity * 0.25
        + coupling_strength * 0.20
        + feasibility * 0.10
        + user_value * 0.15
    )

    return min(1.0, max(0.0, priority))


def update_goal_priorities(goals: list[AgendaGoal], state: Any) -> None:
    """Update computed_priority for all goals"""
    for goal in goals:
        goal.computed_priority = compute_priority(goal, state)
        goal.updated_at = datetime.now(UTC)


# ============================================================================
# AGENDA ENGINE
# ============================================================================


class AgendaEngine:
    """
    Lightweight goal queue management with prioritization.

    Responsibilities:
    - Goal queue management (add, remove, update)
    - Priority computation and reprioritization
    - Action queue management
    - Integration with GoalPursuitMonitor for evaluation
    - TTL/Escalation (T5.5)
    - ThreeFilter integration (to_action_plan)
    - StateVector sync

    Does NOT:
    - Generate goals (use AutonomousGoalGenerator)
    - Evaluate progress (use GoalPursuitMonitor)
    - Execute actions (handled by ActivateStep/LLMGateway)

    Naming note: ``pop_next_action()`` is the LEGACY Intent-based API used by
    the tick loop (core.py). The AgendaAction queue API is
    ``pop_next_action_new()`` / ``should_act_now_new()``; both coexist until
    Phase 3.8 migrates the tick loop to the new queue.
    """

    def __init__(self, config: AutonomyConfig | None = None, goal_monitor: GoalPursuitMonitor | None = None):
        # Backward compatibility: legacy callers passed goal_monitor as the
        # first positional argument (e.g. AgendaEngine(config) bugs, or
        # AgendaEngine(monitor_instance)). Detect and remap.
        if isinstance(config, GoalPursuitMonitor):
            config, goal_monitor = None, config
        self.config = config or AutonomyConfig()
        self.goals: dict[str, AgendaGoal] = {}
        self.actions: dict[str, AgendaAction] = {}
        self.action_heap: list[tuple] = []  # (-priority, action_id) for queue
        self.action_queue: list[str] = []  # ordered action_ids for FIFO fallback

        # Integration with existing monitoring
        self.goal_monitor = goal_monitor or GoalPursuitMonitor()

        # Goal -> actions mapping
        self.goal_actions: dict[str, list[str]] = {}  # goal_id -> [action_ids]

        # T5.5: TTL and escalation tracking
        # TTL in seconds for pending/clarify/denied states
        # Load from TeleologicalConfig if available
        from autonomy_core.teleological_config import CONFIG as TeleologicalConfig

        self.pending_ttl_seconds: int = getattr(TeleologicalConfig, "PENDING_TTL_SECONDS", 3600)
        self.clarify_ttl_seconds: int = getattr(TeleologicalConfig, "CLARIFY_TTL_SECONDS", 86400)
        self.denied_ttl_seconds: int = getattr(TeleologicalConfig, "DENIED_TTL_SECONDS", 604800)

        # Clarification tracking
        self.clarification_counts: dict[str, int] = {}  # goal_id -> count per day
        self.last_clarification_reset: datetime = datetime.now(UTC)
        self.max_clarifications_per_day: int = 3

        # Rejection tracking for escalation
        self.rejection_counts: dict[str, int] = {}  # goal_id -> rejection count
        self.max_rejections_before_escalation: int = 3

        # Starved intrinsic desires metric
        self.starved_intrinsic_desires_count: int = 0

        # Legacy compatibility: internal intent queue
        self._queue: list[Intent] = []
        self._completed: list[Intent] = []
        self._failed: list[Intent] = []

    # ================================================================
    # GOAL MANAGEMENT
    # ================================================================

    def add_goal(self, goal: AgendaGoal) -> None:
        """Add goal to agenda"""
        if goal.goal_id in self.goals:
            # Update existing
            existing = self.goals[goal.goal_id]
            # Preserve computed fields
            goal.computed_priority = existing.computed_priority
            goal.status = existing.status
            goal.progress = existing.progress
        # Don't override status if already set (preserve incoming status)
        # Default is already "pending" from dataclass

        self.goals[goal.goal_id] = goal
        # Preserve existing action mappings on re-add (setdefault, not reset)
        self.goal_actions.setdefault(goal.goal_id, [])

    def remove_goal(self, goal_id: str) -> bool:
        """Remove goal and its actions"""
        if goal_id not in self.goals:
            return False

        # Remove associated actions
        for action_id in self.goal_actions.get(goal_id, []):
            self.actions.pop(action_id, None)
            # Remove from heap/queue
            self.action_heap = [(p, aid) for p, aid in self.action_heap if aid != action_id]
            self.action_queue = [aid for aid in self.action_queue if aid != action_id]

        self.goal_actions.pop(goal_id, None)
        self.goals.pop(goal_id, None)
        return True

    def update_goal(self, goal_id: str, **kwargs) -> bool:
        """Update goal fields"""
        if goal_id not in self.goals:
            return False

        goal = self.goals[goal_id]
        for key, value in kwargs.items():
            if hasattr(goal, key):
                setattr(goal, key, value)
        goal.updated_at = datetime.now(UTC)
        return True

    def get_goal(self, goal_id: str) -> AgendaGoal | None:
        return self.goals.get(goal_id)

    def get_active_goals(self) -> list[AgendaGoal]:
        """Get all non-completed/abandoned goals"""
        return [g for g in self.goals.values() if g.status in ("pending", "active", "blocked")]

    @property
    def active_goals(self) -> list[AgendaGoal]:
        """Attribute alias for get_active_goals() — used by tick metrics (tick.py)."""
        return self.get_active_goals()

    def get_goals_by_source(self, source: str) -> list[AgendaGoal]:
        return [g for g in self.goals.values() if g.source == source]

    def get_goals_by_motive(self, motive: str) -> list[AgendaGoal]:
        return [g for g in self.goals.values() if g.motive == motive]

    # ================================================================
    # LEGACY COMPATIBILITY API
    # ================================================================

    def enqueue(self, goal_spec: GoalSpec, coupling_strength: float = 0.5, feasibility: float = 1.0) -> Intent:
        """Legacy: Add a goal to the agenda with computed priority."""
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

        # Also add as AgendaGoal for new system
        agenda_goal = AgendaGoal.from_goal(
            Goal(
                id=goal_spec.id,
                description=goal_spec.description,
                motive=goal_spec.motive,
                priority=goal_spec.priority,
                valence=goal_spec.valence,
                prers_dimensions=goal_spec.prers_dimensions,
                estimated_effort=goal_spec.estimated_effort,
                success_criteria=goal_spec.success_criteria,
                source=goal_spec.source,
                timestamp=goal_spec.created_at,
            )
        )
        agenda_goal.deadline = deadline
        agenda_goal.coupling_strength = coupling_strength
        agenda_goal.feasibility = feasibility
        agenda_goal.status = "pending"
        self.add_goal(agenda_goal)

        return intent

    def dequeue(self) -> Intent | None:
        """Legacy: Remove and return the highest priority intent."""
        while self._queue:
            intent = heapq.heappop(self._queue)
            if intent.status == IntentStatus.PENDING:
                return intent
        return None

    def pop_next_action(self) -> Intent | None:
        """Legacy: Get next actionable intent, marking it IN_PROGRESS."""
        intent = self.dequeue()
        if intent:
            intent.status = IntentStatus.IN_PROGRESS
            intent.attempts += 1
            return intent
        return None

    def get_in_progress(self) -> list[Intent]:
        """Legacy: Get all in-progress intents."""
        return [i for i in self._queue if i.status == IntentStatus.IN_PROGRESS]

    def get_pending(self) -> list[Intent]:
        """Legacy: Get all pending intents sorted by priority."""
        return sorted([i for i in self._queue if i.status == IntentStatus.PENDING], reverse=True)

    def complete_intent(self, intent: Intent) -> None:
        """Legacy: Mark intent as completed."""
        intent.status = IntentStatus.COMPLETED
        self._completed.append(intent)

    def fail_intent(self, intent: Intent, error: str | None = None) -> None:
        """Legacy: Mark intent as failed."""
        intent.status = IntentStatus.FAILED
        self._failed.append(intent)

    def block_intent(self, intent: Intent, reason: str) -> None:
        """Legacy: Mark intent as blocked."""
        intent.status = IntentStatus.BLOCKED
        self._failed.append(intent)

    def clear_completed(self, max_keep: int = 100) -> None:
        """Legacy: Clear old completed intents."""
        if len(self._completed) > max_keep:
            self._completed = self._completed[-max_keep:]

    def _calculate_deadline(self, goal_spec: GoalSpec) -> datetime | None:
        """Calculate deadline based on priority and effort."""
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
        """Legacy priority calculation."""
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
        """Legacy: Number of items in queue."""
        return len(self._queue)

    # ================================================================
    # PRIORITIZATION & REPRIORITIZATION
    # ================================================================

    def reprioritize(self, state: Any) -> None:
        """Recompute priorities for all active goals"""
        active = self.get_active_goals()
        update_goal_priorities(active, state)

        # Update legacy queue coupling_strength
        if hasattr(state, "active_couplings"):
            for intent in self._queue:
                if intent.status == IntentStatus.PENDING:
                    intent.coupling_strength = state.active_couplings.get(intent.goal_spec.motive, 0.5)

        # Rebuild action heap based on goal priorities
        self._rebuild_action_heap()

    def _rebuild_action_heap(self) -> None:
        """Rebuild action heap based on parent goal priorities"""
        self.action_heap = []
        for action in self.actions.values():
            if action.status == "pending":
                goal = self.goals.get(action.goal_id)
                if goal:
                    heapq.heappush(self.action_heap, (-goal.computed_priority, action.action_id))

    # ================================================================
    # ACTION QUEUE MANAGEMENT
    # ================================================================

    def add_action(self, action: AgendaAction) -> None:
        """Add action to queue"""
        self.actions[action.action_id] = action

        # Add to goal's action list
        if action.goal_id not in self.goal_actions:
            self.goal_actions[action.goal_id] = []
        self.goal_actions[action.goal_id].append(action.action_id)

        # Add to heap (priority queue)
        goal = self.goals.get(action.goal_id)
        priority = goal.computed_priority if goal else 0.5
        heapq.heappush(self.action_heap, (-priority, action.action_id))

        # Also add to FIFO queue for fairness
        self.action_queue.append(action.action_id)

    def add_actions_for_goal(self, goal: AgendaGoal, actions: list[AgendaAction]) -> None:
        """Add multiple actions for a goal"""
        for action in actions:
            action.goal_id = goal.goal_id
            self.add_action(action)

    def should_act_now(self, intent: Intent, system_state: Any) -> bool:
        """Legacy: Determine if an intent should be acted on now."""
        if intent.status != IntentStatus.IN_PROGRESS:
            return False

        if intent.attempts >= intent.max_attempts:
            intent.status = IntentStatus.FAILED
            self._failed.append(intent)
            return False

        active_couplings = getattr(system_state, "active_couplings", {})
        coupling_strength = active_couplings.get(intent.goal_spec.motive, 0.0)

        return coupling_strength > 0.3

    def should_act_now_new(self, state: Any) -> bool:
        """New API: Check if there are actions ready to execute."""
        # Has pending actions?
        if self.action_heap:
            return True

        # Or has active goals with no actions yet
        active = self.get_active_goals()
        for goal in active:
            if goal.status == "active" and not self.goal_actions.get(goal.goal_id):
                return True

        return False

    def pop_next_action_new(self) -> AgendaAction | None:
        """New API: Get highest priority pending action."""
        while self.action_heap:
            _neg_priority, action_id = heapq.heappop(self.action_heap)
            action = self.actions.get(action_id)

            if action and action.status == "pending":
                action.status = "running"
                action.started_at = datetime.now(UTC)
                return action

        # Fallback to FIFO queue
        while self.action_queue:
            action_id = self.action_queue.pop(0)
            action = self.actions.get(action_id)
            if action and action.status == "pending":
                action.status = "running"
                action.started_at = datetime.now(UTC)
                return action

        return None

    def _get_action_priority(self, action: AgendaAction) -> float:
        """Get priority for an action (for heap ordering).

        Uses the parent goal's computed_priority (0-1) so requeued actions
        sort consistently with the rest of the heap (which negates
        computed_priority). Falls back to 0.5 (neutral) for orphan actions,
        matching add_action's default.
        """
        goal = self.goals.get(action.goal_id)
        if goal:
            return goal.computed_priority
        return 0.5

    def requeue_action(self, action: AgendaAction) -> None:
        """Re-queue an action that was deferred by ThreeFilter gate."""
        if action.action_id in self.actions:
            action.status = "pending"
            action.started_at = None
            # Re-add to heap with same priority
            priority = self._get_action_priority(action)
            heapq.heappush(self.action_heap, (-priority, action.action_id))
            logger.info(f"Re-queued action {action.action_id} after ThreeFilter deferral")

    def to_action_plan(self, action: AgendaAction) -> "ActionPlan":
        """Convert AgendaAction to a governance ActionPlan for ThreeFilter evaluation.

        The plan carries everything the Three-Filter Protocol inspects:
        - metadata.success_criteria / goal_source (Carroll: measurable criteria,
          goal alignment) — taken from the parent goal when known
        - non-empty effects contract (Carroll): actions that declare no changes
          intentionally FAIL the gate (Watchbird guard); an action with
          params["content"] declares a reversible FILE_OP effect
        - estimated_duration_seconds (Sheckley-2: progress tracking)
        - reversibility/sandbox specs (Sheckley-1/2)

        Lazy import avoids a circular import between agenda and governance.
        """
        from autonomy_core.governance.types import (
            ActionPlan,
            Effect,
            EffectType,
            ReversibilityLevel,
            ReversibilitySpec,
            ResourceCost,
            SandboxMode,
            SandboxSpec,
        )

        goal = self.goals.get(action.goal_id)
        coupling_type = "strategic_A_W"  # default

        if goal and goal.motive in (
            "ethical_A_O",
            "tactical_A_W",
            "pattern_A_W",
            "exploratory_A_W",
        ):
            coupling_type = goal.motive

        # Create basic effects from action params
        effects = []
        if action.params.get("content"):
            effects.append(
                Effect(
                    type=EffectType.FILE_OP,
                    target=action.params.get("path", ""),
                    magnitude=0.3,
                    reversible=True,
                    coupling_type=coupling_type,
                )
            )

        is_read = "read" in action.type.value.lower()
        return ActionPlan(
            action_id=action.action_id,
            action_type=action.type.value,
            coupling_type=coupling_type,
            tool_name=action.type.value,
            params=action.params,
            effects=effects,
            reversibility=ReversibilitySpec(
                level=ReversibilityLevel.FULLY_REVERSIBLE,
                rollback_plan="Action can be reverted by undoing file changes or reverting commands",
            ),
            sandbox=SandboxSpec(
                mode=SandboxMode.READ_ONLY if is_read else SandboxMode.RESTRICTED,
                require_approval=coupling_type == "ethical_A_O",
            ),
            resource_cost=ResourceCost(cpu_seconds=0.1, memory_mb=10.0, token_count=100),
            estimated_duration_seconds=action.estimated_effort,
            description=f"Agenda action: {action.type.value}",
            metadata={
                "goal_id": action.goal_id,
                "goal_source": goal.source if goal else "",
                "success_criteria": goal.success_criteria if goal else "",
                "original_type": action.type.value,
            },
        )

    def complete_action(self, action_id: str, result: Any = None) -> bool:
        """Mark action as completed."""
        action = self.actions.get(action_id)
        if not action:
            return False

        action.status = "completed"
        action.completed_at = datetime.now(UTC)
        action.result = result

        # Update goal progress
        goal = self.goals.get(action.goal_id)
        if goal:
            self._update_goal_progress(action.goal_id)

        return True

    def fail_action(self, action_id: str, error: str) -> bool:
        """Mark action as failed"""
        action = self.actions.get(action_id)
        if not action:
            return False

        action.status = "failed"
        action.error = error
        return True

    def _update_goal_progress(self, goal_id: str) -> None:
        """Update goal progress based on completed actions"""
        goal = self.goals.get(goal_id)
        if not goal:
            return

        goal_actions = self.goal_actions.get(goal_id, [])
        if not goal_actions:
            return

        total = len(goal_actions)
        completed = sum(
            1
            for aid in goal_actions
            if self.actions.get(aid) and self.actions.get(aid).status == "completed"
        )

        if total > 0:
            goal.progress = completed / total

            if completed == total:
                goal.status = "completed"
            elif completed > 0 or goal.status == "pending":
                goal.status = "active"

    # ================================================================
    # INTEGRATION WITH GOAL MONITOR
    # ================================================================

    def evaluate_all(self, state: CouplingState) -> list[GoalEvaluation]:
        """Evaluate all goals using GoalPursuitMonitor"""
        # Convert to legacy goals for monitor
        legacy_goals = [g.to_legacy_goal() for g in self.get_active_goals()]
        return self.goal_monitor.evaluate_all(legacy_goals, state)

    def get_goals_to_continue(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        return self.goal_monitor.get_goals_to_continue(evaluations)

    def get_goals_to_modify(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        return self.goal_monitor.get_goals_to_modify(evaluations)

    def get_goals_to_abandon(self, evaluations: list[GoalEvaluation]) -> list[GoalEvaluation]:
        return self.goal_monitor.get_goals_to_abandon(evaluations)

    def evaluate_and_decide(self, state: CouplingState) -> dict[str, list]:
        """Full evaluation cycle with decisions"""
        active = self.get_active_goals()
        legacy_goals = [g.to_legacy_goal() for g in active]
        return self.goal_monitor.evaluate_and_decide(legacy_goals, state)

    # ================================================================
    # SYNC WITH STATE VECTOR
    # ================================================================

    @staticmethod
    def _goal_from_spec(spec: GoalSpec) -> AgendaGoal:
        """Build a minimal AgendaGoal from a GoalSpec (StateVector agenda entry)."""
        return AgendaGoal(
            goal_id=spec.id,
            description=spec.description,
            motive=spec.motive,
            priority=spec.priority,
            valence=spec.valence,
            prers_dimensions=spec.prers_dimensions,
            estimated_effort=spec.estimated_effort,
            success_criteria=spec.success_criteria,
            source=spec.source,
            timestamp=spec.created_at,
        )

    def sync_from_state_vector(self, state_vector: StateVector) -> None:
        """Sync goals from StateVector.

        StateVector.agenda holds GoalSpec entries (the future-letters delivery
        queue); scheduled_deliveries may embed a goal_spec. Unknown specs become
        pending AgendaGoals; known goals keep their queue state and refresh
        static fields (priority/description) from the spec.
        """
        for spec in state_vector.agenda:
            if spec.id in self.goals:
                goal = self.goals[spec.id]
                goal.priority = spec.priority
                goal.description = spec.description
                goal.updated_at = datetime.now(UTC)
            else:
                self.add_goal(self._goal_from_spec(spec))

        # Sync goals embedded in scheduled deliveries
        for delivery in state_vector.scheduled_deliveries:
            if delivery.goal_spec and delivery.goal_spec.id not in self.goals:
                self.add_goal(self._goal_from_spec(delivery.goal_spec))

    def sync_to_state_vector(self, state_vector: StateVector) -> None:
        """Push goal state back to StateVector.

        Conservative by design: StateVector.agenda is the future-letters
        delivery queue owned by the delivery pipeline (Phase 3.7). We only
        refresh fields of specs that already exist (matched by goal id) and
        never inject autonomous goals into the delivery queue.
        """
        for spec in state_vector.agenda:
            goal = self.goals.get(spec.id)
            if goal:
                spec.priority = goal.priority

    def get_stats(self) -> dict:
        """Engine statistics"""
        active = self.get_active_goals()

        # T5.5: Count starved intrinsic desires (intrinsic goals with no actions for > 24h)
        starved_count = 0
        now = datetime.now(UTC)
        for goal in active:
            if goal.source == "intrinsic_desire":
                goal_actions = self.goal_actions.get(goal.goal_id, [])
                has_recent_action = False
                for aid in goal_actions:
                    action = self.actions.get(aid)
                    if action and action.started_at:
                        if (now - action.started_at).total_seconds() < 86400:
                            has_recent_action = True
                            break
                if not has_recent_action:
                    self.starved_intrinsic_desires_count += 1
                    starved_count += 1

        return {
            "total_goals": len(self.goals),
            "active_goals": len(active),
            "pending_actions": len([a for a in self.actions.values() if a.status == "pending"]),
            "running_actions": len([a for a in self.actions.values() if a.status == "running"]),
            "completed_actions": len([a for a in self.actions.values() if a.status == "completed"]),
            # T5.5 metrics
            "starved_intrinsic_desires": starved_count,
            "total_starved_intrinsic_desires": self.starved_intrinsic_desires_count,
            "escalated_goals": len(
                [
                    g
                    for g in self.goals.values()
                    if self.rejection_counts.get(g.goal_id, 0) >= self.max_rejections_before_escalation
                ]
            ),
            "by_source": {
                s: len(self.get_goals_by_source(s)) for s in {g.source for g in self.goals.values()}
            },
            "by_motive": {
                m: len(self.get_goals_by_motive(m)) for m in {g.motive for g in self.goals.values()}
            },
        }

    # ================================================================
    # T5.5: TTL CLEANUP AND ESCALATION
    # ================================================================

    def _check_ttl_and_cleanup(self) -> None:
        """Check TTL for pending/clarify/denied goals and clean up expired ones."""
        now = datetime.now(UTC)

        # Reset daily clarification counter
        if (now - self.last_clarification_reset).total_seconds() >= 86400:
            self.clarification_counts.clear()
            self.last_clarification_reset = now

        for goal_id, goal in list(self.goals.items()):
            if goal.status == "pending":
                age = (now - goal.updated_at).total_seconds()
                if age > self.pending_ttl_seconds:
                    # Move to denied or abandon
                    goal.status = "denied"
                    goal.metadata["ttl_expired"] = True
                    logger.info(f"Goal {goal_id} denied due to pending TTL expiry")

            elif goal.status == "clarify":
                age = (now - goal.updated_at).total_seconds()
                if age > self.clarify_ttl_seconds:
                    # Move to denied
                    goal.status = "denied"
                    goal.metadata["ttl_expired"] = True
                    logger.info(f"Goal {goal_id} denied due to clarify TTL expiry")

            elif goal.status == "denied":
                age = (now - goal.updated_at).total_seconds()
                if age > self.denied_ttl_seconds:
                    # Permanently remove
                    self.remove_goal(goal_id)
                    logger.info(f"Goal {goal_id} removed due to denied TTL expiry")

    def _check_clarification_limits(self, goal_id: str) -> bool:
        """Check if goal has exceeded daily clarification limit."""
        if goal_id not in self.clarification_counts:
            self.clarification_counts[goal_id] = 0
        return self.clarification_counts[goal_id] < self.max_clarifications_per_day

    def request_clarification(self, goal_id: str) -> bool:
        """Request clarification for a goal. Returns True if allowed."""
        if not self._check_clarification_limits(goal_id):
            return False

        self.clarification_counts[goal_id] += 1
        goal = self.goals.get(goal_id)
        if goal:
            goal.status = "clarify"
            goal.updated_at = datetime.now(UTC)
        return True

    def record_rejection(self, goal_id: str) -> bool:
        """Record a rejection for a goal. Returns True if escalation triggered."""
        if goal_id not in self.rejection_counts:
            self.rejection_counts[goal_id] = 0

        self.rejection_counts[goal_id] += 1
        count = self.rejection_counts[goal_id]

        if count >= self.max_rejections_before_escalation:
            # Escalate to Captain
            goal = self.goals.get(goal_id)
            if goal:
                goal.metadata["escalated"] = True
                goal.metadata["escalation_reason"] = f"Rejected {count} times"
                goal.metadata["escalated_at"] = datetime.now(UTC).isoformat()
            logger.warning(f"Goal {goal_id} escalated to Captain after {count} rejections")
            return True

        return False

    def get_escalated_goals(self) -> list[AgendaGoal]:
        """Get all goals that have been escalated."""
        escalated = []
        for goal in self.goals.values():
            if goal.metadata.get("escalated", False):
                escalated.append(goal)
        return escalated


# ============================================================================
# FACTORY & CONVENIENCE
# ============================================================================


def create_agenda_engine(
    goal_monitor: GoalPursuitMonitor | None = None, config: AutonomyConfig | None = None
) -> AgendaEngine:
    """Factory function"""
    return AgendaEngine(config=config, goal_monitor=goal_monitor)


if __name__ == "__main__":
    # Smoke test
    from autonomy_core.goal import SystemState
    from autonomy_core.goal_monitor import CouplingState

    # Create engine
    engine = AgendaEngine()

    # Create test state
    state = SystemState(
        coupling_formation_rate=0.8,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={"strategic_A_W": 0.3, "ethical_A_O": 0.1, "adaptive_A_A": 0.5},
        leading_motive="strategic_A_W",
    )

    # Create test goal
    goal = AgendaGoal(
        goal_id="test_1",
        description="Test goal",
        motive="strategic_A_W",
        priority=GoalPriority.HIGH,
        valence="growth",
        prers_dimensions=["PRER-7", "PRER-11"],
        estimated_effort=0.5,
        success_criteria="Formation rate > 0.5/hr",
        source="atrophy",
        deadline=datetime.now(UTC) + timedelta(hours=6),
        coupling_strength=0.8,
        feasibility=0.7,
        intensity=0.7,
    )

    engine = AgendaEngine()
    engine.add_goal(goal)
    engine.reprioritize(SystemState())

    # Test action queue
    action = AgendaAction(
        action_id="act_1",
        goal_id=goal.goal_id,
        type=ActionType.TOOL_CALL,
        params={"tool": "terminal", "cmd": "echo test"},
    )
    engine.add_action(action)

    next_action = engine.pop_next_action()