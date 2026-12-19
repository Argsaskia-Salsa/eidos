"""
Harness2Executor — Wraps AutonomousCore as a solver executor for Harness².

Returns RunView with trajectory, deliverables, and metrics for each rollout.
Integrates with CA's existing tick loop, StateVector, and budget management.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from harness2._compat import AutonomousCore
from harness2._compat import StateVector, get_state_vector
from harness2._compat import BudgetManager, get_budget_manager
from harness2._compat import HindsightIntegration
from harness2.surface import get_surface


@dataclass(frozen=True)
class RolloutMetrics:
    """Metrics collected during a single solver rollout."""
    tick_count: int = 0
    total_tokens: int = 0
    total_time_ms: float = 0.0
    goals_completed: int = 0
    goals_failed: int = 0
    desires_generated: int = 0
    actions_executed: int = 0
    actions_failed: int = 0
    three_filter_passes: int = 0
    three_filter_fails: int = 0
    three_filter_defers: int = 0
    stress_events: int = 0
    dream_cycles: int = 0


@dataclass(frozen=True)
class Deliverable:
    """Artifact produced by a rollout (for blind selection)."""
    name: str
    content: str
    artifact_type: str  # "code", "document", "config", "log", "metric"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunView:
    """
    Complete view of a single harness rollout.

    Harness² uses this for:
    - Probe scoring (PredictStep as simulated probe)
    - Blind selection over deliverables
    - Experience library storage
    """
    task_id: str
    harness_id: str           # Which harness variant was run (base, candidate_001, etc.)
    proposer_type: str        # "INV" or "DOM"
    component_key: str        # Which surface component was edited (c1..c8)
    
    # Trajectory
    trajectory: list[dict[str, Any]] = field(default_factory=list)
    metrics: RolloutMetrics = field(default_factory=RolloutMetrics)
    
    # Outputs
    deliverables: list[Deliverable] = field(default_factory=list)
    final_state: dict[str, Any] = field(default_factory=dict)
    
    # Harness² specific
    budget_consumed: dict[str, int] = field(default_factory=dict)  # R, P used
    hindsight_units_created: int = 0
    experience_lesson: str = ""
    
    # Status
    status: str = "completed"  # "completed", "failed", "timeout", "budget_exhausted"
    error: str = ""
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None


class Harness2Executor:
    """
    Executes a single harness rollout using CA's AutonomousCore.
    
    Each rollout:
    1. Initializes AutonomousCore with specific harness variant
    2. Runs tick loop for N ticks or until completion criteria
    3. Collects trajectory, metrics, deliverables
    4. Returns RunView for Harness² evaluation
    """

    def __init__(
        self,
        max_ticks: int = 10,
        max_time_seconds: float = 300.0,
        state_vector: StateVector | None = None,
        budget_manager: BudgetManager | None = None,
        hindsight: HindsightIntegration | None = None,
    ):
        self.max_ticks = max_ticks
        self.max_time_seconds = max_time_seconds
        self.state_vector = state_vector or get_state_vector()
        self.budget_manager = budget_manager or get_budget_manager()
        self.hindsight = hindsight or HindsightIntegration()
        self.surface = get_surface()

    def execute(
        self,
        task_id: str,
        harness_id: str,
        proposer_type: str,
        component_key: str,
        harness_variant: dict[str, Any] | None = None,
        initial_goals: list[dict[str, Any]] | None = None,
    ) -> RunView:
        """
        Execute a single harness rollout (sync wrapper for async core).

        Args:
            task_id: Harness² task identifier
            harness_id: Variant identifier (e.g., "base", "candidate_001", "final_001")
            proposer_type: "INV" or "DOM"
            component_key: Surface component being tested (c1..c8)
            harness_variant: Optional dict with modified component configs
            initial_goals: Optional seed goals for the rollout

        Returns:
            RunView with full trajectory and deliverables
        """
        # Check if we're already in an async context
        try:
            loop = asyncio.get_running_loop()
            # We're in async context - run in executor to avoid nested event loops
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(asyncio.run, self._execute_async(
                    task_id, harness_id, proposer_type, component_key,
                    harness_variant, initial_goals
                ))
                return future.result()
        except RuntimeError:
            # No running loop - safe to use asyncio.run
            return asyncio.run(self._execute_async(
                task_id, harness_id, proposer_type, component_key,
                harness_variant, initial_goals
            ))

    async def execute_async(
        self,
        task_id: str,
        harness_id: str,
        proposer_type: str,
        component_key: str,
        harness_variant: dict[str, Any] | None = None,
        initial_goals: list[dict[str, Any]] | None = None,
    ) -> RunView:
        """Async execution of harness rollout (preferred for async contexts)."""
        return await self._execute_async(
            task_id, harness_id, proposer_type, component_key,
            harness_variant, initial_goals
        )

    async def _execute_async(
        self,
        task_id: str,
        harness_id: str,
        proposer_type: str,
        component_key: str,
        harness_variant: dict[str, Any] | None = None,
        initial_goals: list[dict[str, Any]] | None = None,
    ) -> RunView:
        """Async execution of harness rollout."""
        start_time = datetime.now(UTC)
        
        # Mutable metrics collector
        metrics = {
            "tick_count": 0,
            "total_tokens": 0,
            "total_time_ms": 0.0,
            "goals_completed": 0,
            "goals_failed": 0,
            "desires_generated": 0,
            "actions_executed": 0,
            "actions_failed": 0,
            "three_filter_passes": 0,
            "three_filter_fails": 0,
            "three_filter_defers": 0,
            "stress_events": 0,
            "dream_cycles": 0,
        }
        trajectory = []
        deliverables = []
        hindsight_units = 0

        # Initialize AutonomousCore with harness variant
        core = self._create_core(harness_variant)
        
        # Seed initial goals if provided (would need agenda access)
        if initial_goals:
            for goal_data in initial_goals:
                if hasattr(core.agenda, 'add_goal'):
                    core.agenda.add_goal(goal_data)

        # Run tick loop
        for tick_num in range(self.max_ticks):
            tick_start = datetime.now(UTC)
            
            # Check budget
            budget = self.budget_manager.get_metrics()
            daily = budget.get("daily", {})
            tokens_used = daily.get("tokens", {}).get("used", 0)
            tokens_limit = daily.get("tokens", {}).get("limit", 1)
            if tokens_used >= tokens_limit:
                return RunView(
                    task_id=task_id,
                    harness_id=harness_id,
                    proposer_type=proposer_type,
                    component_key=component_key,
                    trajectory=trajectory,
                    metrics=RolloutMetrics(**metrics),
                    deliverables=deliverables,
                    status="budget_exhausted",
                    error="Daily token budget exhausted",
                    started_at=start_time,
                    completed_at=datetime.now(UTC),
                    budget_consumed={"R": 1, "P": 1},
                )

            # Execute tick
            try:
                tick_result = await core.autonomous_tick()
                tick_time_ms = (datetime.now(UTC) - tick_start).total_seconds() * 1000
                
                # Update metrics (extract from tick_result and core state)
                metrics["tick_count"] += 1
                metrics["total_time_ms"] += tick_time_ms
                
                # Extract stress events
                if hasattr(tick_result, 'level') and tick_result.level > 0.5:
                    metrics["stress_events"] += 1
                
                # Check for dream cycle
                if hasattr(core.state, 'dream_cycle_due') and core.state.dream_cycle_due():
                    metrics["dream_cycles"] += 1

                # Record trajectory snapshot
                trajectory.append({
                    "tick": tick_num,
                    "timestamp": tick_start.isoformat(),
                    "duration_ms": tick_time_ms,
                    "stress_level": getattr(tick_result, 'level', 0.0),
                    "state_snapshot": self._capture_state_snapshot(core),
                })

                # Check completion criteria
                if self._check_completion(core):
                    break

            except Exception as e:
                return RunView(
                    task_id=task_id,
                    harness_id=harness_id,
                    proposer_type=proposer_type,
                    component_key=component_key,
                    trajectory=trajectory,
                    metrics=RolloutMetrics(**metrics),
                    deliverables=deliverables,
                    status="failed",
                    error=str(e),
                    started_at=start_time,
                    completed_at=datetime.now(UTC),
                    budget_consumed={"R": 1, "P": 1},
                )

            # Check time limit
            elapsed = (datetime.now(UTC) - start_time).total_seconds()
            if elapsed > self.max_time_seconds:
                break

        # Collect deliverables from final state
        deliverables = self._collect_deliverables(core, task_id, harness_id)
        
        # Stop the core to close LLMGateway
        try:
            await core.stop()
        except Exception as e:
            logger.warning(f"Failed to stop core: {e}")
        
        # Generate experience lesson
        lesson = self._generate_lesson(trajectory, metrics, deliverables)
        
        # Store to Hindsight
        hindsight_units = self._store_to_hindsight(task_id, harness_id, trajectory, metrics, deliverables, lesson)

        completed_at = datetime.now(UTC)
        return RunView(
            task_id=task_id,
            harness_id=harness_id,
            proposer_type=proposer_type,
            component_key=component_key,
            trajectory=trajectory,
            metrics=RolloutMetrics(**metrics),
            deliverables=deliverables,
            final_state=self._capture_state_snapshot(core),
            budget_consumed={"R": 1, "P": 1},
            hindsight_units_created=hindsight_units,
            experience_lesson=lesson,
            status="completed",
            started_at=start_time,
            completed_at=completed_at,
        )

    def _create_core(self, harness_variant: dict[str, Any] | None = None) -> AutonomousCore:
        """Create AutonomousCore instance with optional harness variant applied."""
        core = AutonomousCore(
            tick_interval=10,  # Fast ticks for testing
            enable_action=False,  # No real actions in rollout
            human_in_loop=False,
        )
        
        if harness_variant:
            self._apply_variant(core, harness_variant)
        
        return core

    def _apply_variant(self, core: AutonomousCore, variant: dict[str, Any]) -> None:
        """Apply harness variant modifications to core components."""
        # This would modify: system_prompt, guardrails, memory config, etc.
        # based on the surface component being tested
        pass

    def _capture_state_snapshot(self, core: AutonomousCore) -> dict[str, Any]:
        """Capture relevant state for trajectory."""
        return {
            "agenda_size": len(core.agenda.goals) if hasattr(core.agenda, 'goals') else 0,
            "desire_count": len(core.desire_engine.desires) if hasattr(core.desire_engine, 'desires') else 0,
            "stress_level": core.stress_detector.current_level if hasattr(core, 'stress_detector') else 0.0,
            "last_tick": getattr(core.state, 'last_tick', ''),
        }

    def _check_completion(self, core: AutonomousCore) -> bool:
        """Check if rollout should terminate early."""
        if hasattr(core.agenda, 'goals'):
            active_goals = [g for g in core.agenda.goals.values() if getattr(g, 'status', '') == 'active']
            if not active_goals:
                return True
        return False

    def _collect_deliverables(self, core: AutonomousCore, task_id: str, harness_id: str) -> list[Deliverable]:
        """Collect artifacts produced during rollout."""
        deliverables = []
        
        # StateVector snapshot as deliverable
        try:
            if hasattr(self.state_vector, 'data'):
                state_export = str(self.state_vector.data)
                deliverables.append(Deliverable(
                    name=f"{task_id}_{harness_id}_state_vector",
                    content=state_export,
                    artifact_type="state",
                    metadata={"task_id": task_id, "harness_id": harness_id},
                ))
        except Exception:
            pass
        
        return deliverables

    def _generate_lesson(
        self,
        trajectory: list[dict[str, Any]],
        metrics: dict[str, Any],
        deliverables: list[Deliverable],
    ) -> str:
        """Generate transferable lesson for Experience Library."""
        if not trajectory:
            return "No trajectory data"
        
        lessons = []
        
        # Performance lesson
        avg_tick_time = metrics["total_time_ms"] / max(metrics["tick_count"], 1)
        lessons.append(f"Avg tick time: {avg_tick_time:.1f}ms over {metrics['tick_count']} ticks")
        
        # Stress lesson
        if metrics["stress_events"] > 0:
            lessons.append(f"Stress events: {metrics['stress_events']} (may indicate instability)")
        
        # Dream cycle lesson
        if metrics["dream_cycles"] > 0:
            lessons.append(f"Dream cycles run: {metrics['dream_cycles']}")
        
        return " | ".join(lessons)

    def _store_to_hindsight(
        self,
        task_id: str,
        harness_id: str,
        trajectory: list[dict[str, Any]],
        metrics: dict[str, Any],
        deliverables: list[Deliverable],
        lesson: str,
    ) -> int:
        """Store rollout results to Hindsight for Experience Library."""
        units_stored = 0
        
        try:
            self.hindsight.retain(
                content=f"Harness² rollout {harness_id} for task {task_id}: {lesson}",
                context=f"harness2/{task_id}/{harness_id}",
                tags=["harness2", "rollout", harness_id, task_id],
            )
            units_stored += 1
        except Exception:
            pass
        
        try:
            self.hindsight.retain(
                content=f"Metrics: {metrics['tick_count']} ticks, {metrics['total_time_ms']:.0f}ms total, "
                       f"stress={metrics['stress_events']}, dreams={metrics['dream_cycles']}",
                context=f"harness2/{task_id}/{harness_id}/metrics",
                tags=["harness2", "metrics", harness_id, task_id],
            )
            units_stored += 1
        except Exception:
            pass
        
        return units_stored


def create_executor(
    max_ticks: int = 10,
    max_time_seconds: float = 300.0,
) -> Harness2Executor:
    """Factory for Harness2Executor."""
    return Harness2Executor(max_ticks=max_ticks, max_time_seconds=max_time_seconds)


if __name__ == "__main__":
    executor = create_executor(max_ticks=2, max_time_seconds=10.0)
    print("Harness2Executor initialized")
    print(f"Max ticks: {executor.max_ticks}")
    print(f"Max time: {executor.max_time_seconds}s")