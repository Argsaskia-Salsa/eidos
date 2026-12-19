"""
PaperBench Evaluation Harness
==============================

PaperBench-style evaluation harness for benchmarking agents on research task reproduction.
Based on PaperBench methodology: agents reproduce research tasks from papers,
and we evaluate their ability to reproduce results.

Skills tested:
- spike: rapid prototyping / exploration
- systematic-debugging: methodical problem isolation
- architecture-verification: design validation against requirements

Based on PaperBench methodology from "PaperBench: Benchmarking AI Agents on Research Paper Reproduction"
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

# Add project root to path for imports
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from .verification import (
    get_verification_function,
    verify_contract_validator_fail_closed,
    verify_dream_cycle_consolidation,
    verify_effect_gateway_fail_closed,
    verify_full_tick_cycle,
    verify_mlp_gate_statistical,
    verify_single_confidence_formula,
    verify_single_writer_statestore,
    verify_soul_manager_deterministic,
    verify_three_filter_structured_fields,
    verify_spike_new_coupling_type,
    verify_spike_new_forward_model,
    verify_debug_formation_rate_drop,
    verify_debug_hindsight_recall_timeout,
    verify_debug_mlp_gate_not_activating,
)

logger = logging.getLogger(__name__)


class PaperBenchSkill(Enum):
    """Skills tested in PaperBench evaluation."""
    SPIKE = "spike"
    SYSTEMATIC_DEBUGGING = "systematic_debugging"
    ARCHITECTURE_VERIFICATION = "architecture_verification"


class TaskStatus(Enum):
    """Status of a PaperBench task."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"


@dataclass
class PaperBenchTask:
    """A single PaperBench evaluation task."""
    task_id: str
    name: str
    description: str
    skill: PaperBenchSkill
    difficulty: str  # "easy", "medium", "hard"
    timeout_seconds: int = 300
    success_criteria: dict[str, Any] = field(default_factory=dict)
    setup_fn: Optional[Callable] = None
    verify_fn: Optional[Callable] = None
    cleanup_fn: Optional[Callable] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PaperBenchResult:
    """Result of a PaperBench task evaluation."""
    task_id: str
    status: TaskStatus
    skill: PaperBenchSkill
    duration_seconds: float
    success: bool
    metrics: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    details: dict[str, Any] = field(default_factory=dict)


class PaperBenchEvaluator:
    """
    PaperBench Evaluation Harness.

    Runs a suite of PaperBench tasks and collects metrics.
    """

    def __init__(
        self,
        tasks: list[PaperBenchTask],
        output_dir: Path,
        parallel: bool = False,
        max_concurrent: int = 2,
    ):
        self.tasks = tasks
        self.output_dir = output_dir
        self.parallel = parallel
        self.max_concurrent = max_concurrent
        self.results: list[PaperBenchResult] = []

        self.output_dir.mkdir(parents=True, exist_ok=True)

    async def run(self) -> list[PaperBenchResult]:
        """Run all PaperBench tasks."""
        logger.info(f"Starting PaperBench evaluation with {len(self.tasks)} tasks")

        if self.parallel:
            semaphore = asyncio.Semaphore(self.max_concurrent)
            tasks = [self._run_task_with_semaphore(task, semaphore) for task in self.tasks]
            self.results = await asyncio.gather(*tasks)
        else:
            self.results = []
            for task in self.tasks:
                result = await self._run_task(task)
                self.results.append(result)

        # Generate report
        await self._generate_report()

        logger.info(f"PaperBench evaluation complete: {len(self.results)} tasks")
        return self.results

    async def _run_task_with_semaphore(
        self, task: PaperBenchTask, semaphore: asyncio.Semaphore
    ) -> PaperBenchResult:
        async with semaphore:
            return await self._run_task(task)

    async def _run_task(self, task: PaperBenchTask) -> PaperBenchResult:
        """Run a single PaperBench task."""
        logger.info(f"Running task: {task.task_id} ({task.name})")
        start_time = time.time()
        status = TaskStatus.FAILED  # Default, will be updated

        try:
            # Setup
            if task.setup_fn:
                await task.setup_fn()

            # Run with timeout
            if task.verify_fn:
                result = await asyncio.wait_for(
                    task.verify_fn(),
                    timeout=task.timeout_seconds
                )
                success = bool(result)
            else:
                success = True

            duration = time.time() - start_time

            # Determine status
            if success:
                status = TaskStatus.COMPLETED
            else:
                status = TaskStatus.FAILED

            result = PaperBenchResult(
                task_id=task.task_id,
                status=status,
                skill=task.skill,
                duration_seconds=duration,
                success=success,
                details={
                    "task_name": task.name,
                    "difficulty": task.difficulty,
                }
            )

        except asyncio.TimeoutError:
            duration = time.time() - start_time
            result = PaperBenchResult(
                task_id=task.task_id,
                status=TaskStatus.TIMEOUT,
                skill=task.skill,
                duration_seconds=duration,
                success=False,
                error=f"Task timed out after {task.timeout_seconds}s",
            )
        except Exception as e:
            duration = time.time() - start_time
            result = PaperBenchResult(
                task_id=task.task_id,
                status=TaskStatus.FAILED,
                skill=task.skill,
                duration_seconds=duration,
                success=False,
                error=str(e),
            )
        finally:
            # Cleanup
            if task.cleanup_fn:
                try:
                    await task.cleanup_fn()
                except Exception as e:
                    logger.warning(f"Cleanup failed for {task.task_id}: {e}")

        logger.info(f"Task {task.task_id}: {status.value} ({duration:.2f}s)")
        return result

    async def _generate_report(self) -> None:
        """Generate evaluation report."""
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        report_path = self.output_dir / f"paperbench_report_{timestamp}.json"

        # Compute aggregate metrics
        total = len(self.results)
        completed = sum(1 for r in self.results if r.status == TaskStatus.COMPLETED)
        failed = sum(1 for r in self.results if r.status == TaskStatus.FAILED)
        timeout = sum(1 for r in self.results if r.status == TaskStatus.TIMEOUT)

        by_skill = {}
        for skill in PaperBenchSkill:
            skill_results = [r for r in self.results if r.skill == skill]
            if skill_results:
                success_count = sum(1 for r in skill_results if r.success)
                by_skill[skill.value] = {
                    "total": len(skill_results),
                    "success": success_count,
                    "rate": success_count / len(skill_results) if skill_results else 0,
                }

        report = {
            "timestamp": datetime.now(UTC).isoformat(),
            "total_tasks": total,
            "completed": completed,
            "failed": failed,
            "timeout": timeout,
            "success_rate": completed / total if total > 0 else 0,
            "by_skill": by_skill,
            "results": [
                {**r.__dict__, "status": r.status.value, "skill": r.skill.value}
                for r in self.results
            ],
        }

        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        logger.info(f"Report written to {report_path}")

        # Also write markdown summary
        md_path = self.output_dir / f"paperbench_summary_{timestamp}.md"
        self._write_markdown_summary(md_path, report)

    def _write_markdown_summary(self, path: Path, report: dict) -> None:
        """Write human-readable markdown summary."""
        lines = [
            f"# PaperBench Evaluation Report",
            f"**Generated:** {report['timestamp']}",
            "",
            f"## Summary",
            f"- **Total Tasks:** {report['total_tasks']}",
            f"- **Completed:** {report['completed']}",
            f"- **Failed:** {report['failed']}",
            f"- **Timeout:** {report['timeout']}",
            f"- **Success Rate:** {report['success_rate']:.1%}",
            "",
            "## By Skill",
            "",
        ]

        for skill, metrics in report["by_skill"].items():
            lines.append(f"### {skill}")
            lines.append(f"- Total: {metrics['total']}")
            lines.append(f"- Success: {metrics['success']}")
            lines.append(f"- Rate: {metrics['rate']:.1%}")
            lines.append("")

        lines.append("## Detailed Results")
        for result in report["results"]:
            status_emoji = {
                "completed": "✅",
                "failed": "❌",
                "timeout": "⏱️",
                "pending": "⏳",
            }.get(result["status"], "❓")

            lines.append(
                f"- {status_emoji} **{result['task_id']}** "
                f"({result['skill']}, {result['details'].get('difficulty', '?')}) "
                f"- {result['duration_seconds']:.1f}s"
            )
            if result["error"]:
                lines.append(f"  - Error: {result['error']}")

        path.write_text("\n".join(lines), encoding="utf-8")


# ============================================================
# Built-in PaperBench Tasks for Coupling Architecture
# ============================================================

def create_coupling_architecture_tasks() -> list[PaperBenchTask]:
    """Create PaperBench tasks specific to Coupling Architecture."""
    tasks = []

    # === SPIKE TASKS ===

    tasks.append(PaperBenchTask(
        task_id="spike_001",
        name="Spike: New Coupling Type Prototype",
        description="Rapidly prototype a new coupling type 'meta_A_A' with PRER-11 focus",
        skill=PaperBenchSkill.SPIKE,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "coupling_created": True,
            "prers_engaged": ["PRER-11"],
            "tests_pass": True,
        },
        verify_fn=verify_spike_new_coupling_type,
        metadata={"category": "spike", "tags": ["prototyping", "meta_coupling"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="spike_002",
        name="Spike: New Forward Model Architecture",
        description="Rapidly prototype alternative forward model architecture (Transformer-based)",
        skill=PaperBenchSkill.SPIKE,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "model_trains": True,
            "loss_decreases": True,
            "inference_works": True,
        },
        verify_fn=verify_spike_new_forward_model,
        metadata={"category": "spike", "tags": ["forward_model", "architecture"]},
    ))

    # === SYSTEMATIC DEBUGGING TASKS ===

    tasks.append(PaperBenchTask(
        task_id="debug_001",
        name="Debug: Coupling Formation Rate Drop",
        description="Systematically debug why coupling formation rate dropped below threshold",
        skill=PaperBenchSkill.SYSTEMATIC_DEBUGGING,
        difficulty="medium",
        timeout_seconds=240,
        success_criteria={
            "root_cause_identified": True,
            "fix_proposed": True,
            "test_written": True,
        },
        verify_fn=verify_debug_formation_rate_drop,
        metadata={"category": "debugging", "tags": ["formation_rate", "regression"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="debug_002",
        name="Debug: Hindsight Recall Timeout",
        description="Debug why Hindsight recall is timing out under load",
        skill=PaperBenchSkill.SYSTEMATIC_DEBUGGING,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "bottleneck_identified": True,
            "fix_implemented": True,
            "latency_improved": True,
        },
        verify_fn=verify_debug_hindsight_recall_timeout,
        metadata={"category": "debugging", "tags": ["hindsight", "performance", "timeout"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="debug_003",
        name="Debug: MLP Gate Not Activating",
        description="Debug why MLP forward model gate is not activating despite training",
        skill=PaperBenchSkill.SYSTEMATIC_DEBUGGING,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "root_cause_found": True,
            "gate_activates": True,
            "metrics_improved": True,
        },
        verify_fn=verify_debug_mlp_gate_not_activating,
        metadata={"category": "debugging", "tags": ["mlp", "gate", "training"]},
    ))

    # === ARCHITECTURE VERIFICATION TASKS ===

    tasks.append(PaperBenchTask(
        task_id="arch_001",
        name="Verify: EffectGateway Fail-Closed",
        description="Verify EffectGateway enforces fail-closed for all actions",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "all_actions_gated": True,
            "no_policy_deny": True,
            "audit_log_complete": True,
        },
        verify_fn=verify_effect_gateway_fail_closed,
        metadata={"category": "architecture", "tags": ["effect_gateway", "security", "fail_closed"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_002",
        name="Verify: ThreeFilter Structured Fields",
        description="Verify ThreeFilter operates on structured plan fields, not description.lower()",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "no_description_lower": True,
            "structured_fields_used": True,
            "redteam_passes": True,
        },
        verify_fn=verify_three_filter_structured_fields,
        metadata={"category": "architecture", "tags": ["three_filter", "security", "structured"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_003",
        name="Verify: ContractValidator Fail-Closed",
        description="Verify ContractValidator fails closed on missing/unregistered checks",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "unregistered_check_fail": True,
            "requires_approval_enforced": True,
            "contract_violation_error": True,
        },
        verify_fn=verify_contract_validator_fail_closed,
        metadata={"category": "architecture", "tags": ["contract_validator", "fail_closed"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_004",
        name="Verify: Single Writer StateStore",
        description="Verify StateStore enforces single-writer via StoreGuard",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "single_writer_enforced": True,
            "concurrent_write_rejected": True,
            "no_data_loss": True,
        },
        verify_fn=verify_single_writer_statestore,
        metadata={"category": "architecture", "tags": ["state_store", "concurrency", "wal"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_005",
        name="Verify: MLP Gate Statistical",
        description="Verify MLP forward model activates only when beating baseline statistically",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "gate_activates_on_beat": True,
            "gate_stays_off_on_loss": True,
            "statistical_significance": True,
        },
        verify_fn=verify_mlp_gate_statistical,
        metadata={"category": "architecture", "tags": ["mlp_gate", "statistical", "baseline"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_006",
        name="Verify: Single Confidence Formula",
        description="Verify single unified confidence formula in predict_step",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "single_formula": True,
            "no_legacy_formulas": True,
            "clamp_works": True,
        },
        verify_fn=verify_single_confidence_formula,
        metadata={"category": "architecture", "tags": ["confidence", "predict_step", "unified"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="arch_007",
        name="Verify: SOULManager Deterministic",
        description="Verify SOULManager signature is deterministic (seed from voice_id)",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="medium",
        timeout_seconds=180,
        success_criteria={
            "deterministic_signature": True,
            "load_save_works": True,
            "cross_process_identical": True,
        },
        verify_fn=verify_soul_manager_deterministic,
        metadata={"category": "architecture", "tags": ["soul_manager", "deterministic", "voice_id"]},
    ))

    # === INTEGRATION TASKS ===

    tasks.append(PaperBenchTask(
        task_id="int_001",
        name="Integration: Full Tick Cycle",
        description="Run full autonomous tick cycle end-to-end",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "all_phases_complete": True,
            "state_persisted": True,
            "metrics_recorded": True,
        },
        verify_fn=verify_full_tick_cycle,
        metadata={"category": "integration", "tags": ["full_cycle", "e2e"]},
    ))

    tasks.append(PaperBenchTask(
        task_id="int_002",
        name="Integration: Dream Cycle Consolidation",
        description="Run dream cycle and verify SOUL.md evolution",
        skill=PaperBenchSkill.ARCHITECTURE_VERIFICATION,
        difficulty="hard",
        timeout_seconds=300,
        success_criteria={
            "dream_completed": True,
            "soul_updated": True,
            "evolution_vector_updated": True,
        },
        verify_fn=verify_dream_cycle_consolidation,
        metadata={"category": "integration", "tags": ["dream", "soul", "evolution"]},
    ))

    return tasks


# ============================================================
# Runner
# ============================================================

async def run_paperbench(
    output_dir: Path = Path(".hermes/cache/paperbench_results"),
    parallel: bool = False,
    max_concurrent: int = 2,
    filter_skill: Optional[PaperBenchSkill] = None,
) -> list[PaperBenchResult]:
    """Run PaperBench evaluation suite."""

    tasks = create_coupling_architecture_tasks()

    if filter_skill:
        tasks = [t for t in tasks if t.skill == filter_skill]

    evaluator = PaperBenchEvaluator(
        tasks=tasks,
        output_dir=output_dir,
        parallel=parallel,
        max_concurrent=max_concurrent,
    )

    return await evaluator.run()


# ============================================================
# CLI Entry Point
# ============================================================

def main():
    import argparse

    parser = argparse.ArgumentParser(description="PaperBench Evaluation Harness")
    parser.add_argument("--output", type=Path, default=Path("evals/paperbench/results"),
                       help="Output directory for results")
    parser.add_argument("--parallel", action="store_true", help="Run tasks in parallel")
    parser.add_argument("--max-concurrent", type=int, default=2, help="Max concurrent tasks")
    parser.add_argument("--skill", type=str, choices=[s.value for s in PaperBenchSkill],
                       help="Filter by skill")
    parser.add_argument("--task", type=str, help="Run specific task by ID")

    args = parser.parse_args()

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    # Create tasks
    tasks = create_coupling_architecture_tasks()

    if args.skill:
        tasks = [t for t in tasks if t.skill.value == args.skill]

    if args.task:
        tasks = [t for t in tasks if t.task_id == args.task]

    if not tasks:
        print("No tasks to run")
        return 1

    # Run
    evaluator = PaperBenchEvaluator(
        tasks=tasks,
        output_dir=args.output,
        parallel=args.parallel,
        max_concurrent=args.max_concurrent,
    )

    results = asyncio.run(evaluator.run())

    # Print summary
    total = len(results)
    passed = sum(1 for r in results if r.success)
    print(f"\n{'='*50}")
    print(f"PaperBench Results: {passed}/{total} passed ({passed/total:.1%})")
    print(f"{'='*50}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())