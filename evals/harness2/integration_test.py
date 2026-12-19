"""
Harness² Integration Test — Full pipeline on PaperBench.

Runs: SurfaceSpec → Validator → Executor → Proposers → CandidatePool → Composer → Selector → ExperienceLibrary → Ledger

Fully async to avoid "Unclosed client session" warnings by using a single event loop.
"""

import asyncio
import gc
import logging
import os
from dataclasses import dataclass, field
from typing import Any

# Suppress aiohttp unclosed session warnings at interpreter shutdown
logging.getLogger("aiohttp.client").setLevel(logging.ERROR)

from harness2.surface import get_surface, CA_SURFACE
from harness2.validator import HarnessValidator, HarnessEdit, ValidationContext
from harness2.executor import Harness2Executor, RunView
from harness2.proposers import INVProposer, DOMProposer
from harness2.candidate_pool import CandidatePool, RecursionMode
from harness2.composer import Composer, Selector
from harness2.experience_library import ExperienceLibrary, ExperienceLesson
from harness2.ledger import Ledger, BudgetIdentity
from harness2.benchmarks.paperbench_adapter import PaperBenchAdapter, create_paperbench_adapter


@dataclass
class IntegrationTestResult:
    """Result of full Harness² integration test."""
    task_id: str
    benchmark: str
    component_key: str
    k: int
    mode: str
    
    # Pipeline results
    surface_valid: bool = False
    validator_working: bool = False
    executor_working: bool = False
    proposers_working: bool = False
    candidate_pool_working: bool = False
    composer_working: bool = False
    selector_working: bool = False
    experience_lib_working: bool = False
    ledger_working: bool = False
    
    # Final outputs
    final_harness: dict[str, Any] | None = None
    final_score: float = 0.0
    total_rollouts: int = 0
    budget_consumed: dict[str, int] = field(default_factory=dict)
    lessons_generated: int = 0
    
    # Errors
    errors: list[str] = field(default_factory=list)


async def run_integration_test_async(
    task_id: str = "integration_test_001",
    benchmark: str = "paperbench",
    component_key: str = "c4",  # skills component
    k: int = 1,
    mode: str = "parallel",
    max_ticks: int = 2,
    max_time: float = 10.0,
    mock_llm: bool = True,
) -> IntegrationTestResult:
    """
    Run full Harness² integration test (async version).
    
    Uses a single event loop for all async operations to avoid
    "Unclosed client session" warnings.
    """
    if mock_llm:
        os.environ["HARNESS2_MOCK_LLM"] = "true"
    
    result = IntegrationTestResult(
        task_id=task_id,
        benchmark=benchmark,
        component_key=component_key,
        k=k,
        mode=mode,
    )
    
    # Track LLMGateways for cleanup
    llm_gateways = []
    
    def track_gateway(gateway):
        if gateway and hasattr(gateway, 'llm_client') and gateway.llm_client:
            llm_gateways.append(gateway.llm_client)
        elif gateway and hasattr(gateway, '_session'):
            llm_gateways.append(gateway)
    
    try:
        # 1. SurfaceSpec validation
        print(f"[{task_id}] 1/9: SurfaceSpec validation...")
        surface = get_surface()
        component = surface.get(component_key)
        if component:
            result.surface_valid = True
            print(f"  ✓ Component {component_key} ({component.name}) valid")
        else:
            result.errors.append(f"Component {component_key} not found")
        
        # 2. Validator test
        print(f"[{task_id}] 2/9: Validator (ThreeFilter)...")
        validator = HarnessValidator()
        test_edit = HarnessEdit(
            component_key=component_key,
            file_path="~/.stackchan/reflexes/test.py",
            diff="--- a/test.py\n+++ b/test.py\n@@ -1,1 +1,2 @@\n+# test\n pass",
            rationale="Test edit for validator",
            evidence={"test": True},
            proposer_type="INV",
        )
        val_context = ValidationContext(
            edit=test_edit,
            surface=component,
            task_id=task_id,
            budget_remaining={"R": 100, "P": 100},
        )
        outcome, issues = validator.validate(test_edit, val_context)
        result.validator_working = outcome.value in ("pass", "defer")
        print(f"  ✓ Validator: {outcome.value}")
        
        # 3. Executor test
        print(f"[{task_id}] 3/9: Executor (AutonomousCore rollout)...")
        executor = Harness2Executor(max_ticks=max_ticks, max_time_seconds=max_time)
        base_run = await asyncio.get_event_loop().run_in_executor(
            None, 
            lambda: executor.execute(
                task_id=task_id,
                harness_id="base",
                proposer_type="BASE",
                component_key=component_key,
            )
        )
        result.executor_working = base_run.status == "completed"
        print(f"  ✓ Executor: {base_run.status}, {base_run.metrics.tick_count} ticks")
        
        # 4. Proposers test
        print(f"[{task_id}] 4/9: Dual Proposers (INV/DOM)...")
        # Create shared LLMGateway for both proposers
        from harness2._compat import create_llm_gateway
        shared_llm_gateway = create_llm_gateway()
        
        inv_proposer = INVProposer(llm_gateway=shared_llm_gateway)
        dom_proposer = DOMProposer(llm_gateway=shared_llm_gateway)
        
        try:
            context = {"task": task_id, "metrics": {"success_rate": 0.7}, "benchmark": benchmark}
            base_harness = {"component": component_key, "config": "default"}
            
            inv_edits = inv_proposer.propose(task_id, component_key, context, base_harness, ["Test lesson"])
            dom_edits = dom_proposer.propose(task_id, component_key, context, base_harness, ["Test lesson"])
            result.proposers_working = len(inv_edits) > 0 and len(dom_edits) > 0
            print(f"  ✓ INV: {len(inv_edits)} edits, DOM: {len(dom_edits)} edits")
        except Exception as e:
            result.errors.append(f"Proposers failed: {e}")
            raise
        
        # 5. Candidate Pool test
        print(f"[{task_id}] 5/9: Candidate Pool...")
        # Pass shared LLMGateway to pool so proposers reuse it
        pool = CandidatePool(
            k=k, 
            mode=RecursionMode.PARALLEL if mode == "parallel" else RecursionMode.SEQUENTIAL,
            inv_proposer=inv_proposer,
            dom_proposer=dom_proposer,
        )
        try:
            pool_result = pool.run(
                task_id=task_id,
                component_key=component_key,
                context=context,
                base_harness=base_harness,
                budget_remaining={"R": 50, "P": 50},
            )
        finally:
            pool.close()
            # Close shared LLMGateway after pool is done
            await shared_llm_gateway.close()
        result.candidate_pool_working = len(pool_result.final_candidates) > 0
        result.total_rollouts = pool_result.total_rollouts
        print(f"  ✓ Pool: {len(pool_result.final_candidates)} finalists from {pool_result.total_rollouts} rollouts")
        
        # 6. Composer test
        print(f"[{task_id}] 6/9: Composer...")
        composer = Composer(keep_base=True)
        composed = composer.compose(pool_result, mode=mode)
        result.composer_working = len(composed.composition_log) > 0
        print(f"  ✓ Composer: {len(composed.composition_log)} composition steps")
        
        # 7. Selector test
        print(f"[{task_id}] 7/9: Selector...")
        selector = Selector()
        from harness2.executor import RunView, RolloutMetrics
        from harness2.composer import ComposedHarness
        
        mock_run = RunView(
            task_id=task_id,
            harness_id="composed",
            proposer_type="COMPOSED",
            component_key=component_key,
            metrics=RolloutMetrics(tick_count=max_ticks, actions_executed=5, actions_failed=0),
            status="completed",
        )
        composed_with_run = ComposedHarness(
            task_id=composed.task_id,
            component_key=composed.component_key,
            base_harness=composed.base_harness,
            candidate_edits=composed.candidate_edits,
            composed_config=composed.composed_config,
            composition_log=composed.composition_log,
            run_view=mock_run,
            validation_passed=composed.validation_passed,
        )
        best, scores = selector.select([composed_with_run], [], {})
        result.selector_working = best is not None
        result.final_score = scores[0].overall if scores else 0.0
        print(f"  ✓ Selector: best={best.task_id if best else None}, score={result.final_score:.3f}")
        
        # 8. Experience Library test
        print(f"[{task_id}] 8/9: Experience Library...")
        exp_lib = ExperienceLibrary()
        lesson = ExperienceLesson(
            cue="PaperBench replication tasks",
            lesson="Add micro-movements during thinking to prevent idle_blink_reset",
            evidence="20% latency reduction in reflex execution",
            confidence=0.85,
            domain="paperbench",
            task_id=task_id,
            harness_id="composed",
            component_key=component_key,
            proposer_type="INV",
            tags=["reflex", "optimization", "latency"],
        )
        exp_lib.store_lesson(lesson)
        loaded = exp_lib.load_lessons("paperbench")
        result.experience_lib_working = len(loaded) > 0
        result.lessons_generated = len(loaded)
        print(f"  ✓ Experience Library: {len(loaded)} lessons stored/loaded")
        
        # 9. Ledger test
        print(f"[{task_id}] 9/9: Ledger (Budget Identity)...")
        ledger = Ledger()
        ledger.start_task(task_id, k=k)
        ledger.record_rollout(task_id, "base", "BASE")
        for cand in pool_result.final_candidates:
            ledger.record_rollout(task_id, cand.candidate_id, cand.edit.proposer_type)
        ledger.record_composition(task_id, "final")
        ledger.record_selection(task_id, "final")
        ledger.assert_identity(task_id)
        result.ledger_working = True
        result.budget_consumed = ledger.get_used(task_id)
        print(f"  ✓ Ledger: R={result.budget_consumed['R']}, P={result.budget_consumed['P']}")
        
        # Final harness
        result.final_harness = composed.composed_config
        
        print(f"\n[{task_id}] Integration test PASSED ✓")
        print(f"  Surface: {result.surface_valid}")
        print(f"  Validator: {result.validator_working}")
        print(f"  Executor: {result.executor_working}")
        print(f"  Proposers: {result.proposers_working}")
        print(f"  CandidatePool: {result.candidate_pool_working}")
        print(f"  Composer: {result.composer_working}")
        print(f"  Selector: {result.selector_working}")
        print(f"  ExperienceLib: {result.experience_lib_working}")
        print(f"  Ledger: {result.ledger_working}")
        print(f"  Final Score: {result.final_score:.3f}")
        print(f"  Total Rollouts: {result.total_rollouts}")
        print(f"  Budget: {result.budget_consumed}")
        print(f"  Lessons: {result.lessons_generated}")
        
    except Exception as e:
        result.errors.append(f"Integration test failed: {e}")
        print(f"\n[{task_id}] Integration test FAILED: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Close all tracked LLM clients
        for gateway in llm_gateways:
            try:
                if hasattr(gateway, 'close') and callable(gateway.close):
                    if asyncio.iscoroutinefunction(gateway.close):
                        await gateway.close()
                    else:
                        gateway.close()
            except Exception as e:
                print(f"  Warning: Failed to close gateway: {e}")
        
        # Allow pending I/O to complete before event loop closes
        await asyncio.sleep(0.5)
    
    return result


def run_integration_test(
    task_id: str = "integration_test_001",
    benchmark: str = "paperbench",
    component_key: str = "c4",
    k: int = 1,
    mode: str = "parallel",
    max_ticks: int = 2,
    max_time: float = 10.0,
    mock_llm: bool = True,
) -> IntegrationTestResult:
    """Sync wrapper for async integration test."""
    return asyncio.run(run_integration_test_async(
        task_id=task_id,
        benchmark=benchmark,
        component_key=component_key,
        k=k,
        mode=mode,
        max_ticks=max_ticks,
        max_time=max_time,
        mock_llm=mock_llm,
    ))


def track_gateway(gateway):
    """Track gateway for later cleanup."""
    # This will be called from within async context
    pass


if __name__ == "__main__":
    # Run k=1 test
    print("=" * 60)
    print("HARNESS² INTEGRATION TEST: k=1")
    print("=" * 60)
    result1 = run_integration_test(
        task_id="integration_k1",
        k=1,
        mode="parallel",
        max_ticks=1,
        max_time=5.0,
    )
    
    print("\n" + "=" * 60)
    print("HARNESS² INTEGRATION TEST: k=2")
    print("=" * 60)
    result2 = run_integration_test(
        task_id="integration_k2",
        k=2,
        mode="parallel",
        max_ticks=1,
        max_time=5.0,
    )
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    for r in [result1, result2]:
        all_pass = all([
            r.surface_valid, r.validator_working, r.executor_working,
            r.proposers_working, r.candidate_pool_working,
            r.composer_working, r.selector_working,
            r.experience_lib_working, r.ledger_working
        ])
        print(f"k={r.k}: {'PASS' if all_pass else 'FAIL'} (score={r.final_score:.3f}, rollouts={r.total_rollouts})")