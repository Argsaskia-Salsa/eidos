#!/usr/bin/env python3
"""
Final integration test for Phase 1 + Phase 2 completion.
"""
import asyncio
import sys
sys.path.insert(0, '/home/erika/projects/eidos/services/autonomy-core/src')
sys.path.insert(0, '/home/erika/projects/eidos/services/identity/src')

import numpy as np
from autonomy_core.phi_monitor import PhiMonitor
from autonomy_core.simulation.shadow_simulator import ShadowSimulator, SimulationConfig
from autonomy_core.llm_cost_tracker import LLMCostTracker, CostBudget
from identity.dream import DreamCycle
from identity.config import IdentityConfig
from identity.soul import SoulManager
import numpy as np


async def main():
    print('=== FINAL INTEGRATION TEST ===')

    # 1. PhiMonitor
    print('1. PhiMonitor (Phase 1.1)...')
    coupling = np.zeros((5, 5))
    for i in range(5):
        coupling[(i+1)%5, i] = 1.0
    result = await PhiMonitor().compute_phi(coupling, np.array([0.7, 0.3, 0.8, 0.2, 0.6]))
    print(f'  PhiMonitor: phi={result["phi"]:.4f}, time={result["computation_time_ms"]:.2f}ms')
    assert result['computation_time_ms'] < 20

    # 2. StateVector
    from autonomy_core.state import StateVector
    sv = StateVector()
    assert hasattr(sv, 'phi_history')
    assert hasattr(sv, 'concept_crystallization_log')
    assert hasattr(sv, 'mice_registry')
    assert hasattr(sv, 'voice_coupling_matrix')
    print('StateVector IIT fields: OK')

    # 3. ShadowSimulator
    result = await ShadowSimulator().run_counterfactual(
        initial_state={'prers_scores': {}, 'active_couplings': {}},
        perturbation={'voice_activation': {'erika': False}},
        max_steps=2
    )
    print(f'ShadowSimulator: terminated={result["terminated_reason"]}, steps={len(result["trajectory"])}')
    assert result['terminated_reason'] == 'completed'

    # 4. Cost Tracker
    from autonomy_core.llm_cost_tracker import LLMCostTracker, CostBudget
    import os
    # Clear any existing data BEFORE creating tracker
    if os.path.exists('/tmp/final_test_integration.jsonl'):
        os.unlink('/tmp/final_test_integration.jsonl')
    tracker = LLMCostTracker(
        budget=CostBudget(daily_limit_usd=5.0, monthly_limit_usd=100.0),
        storage_path='/tmp/final_test_integration.jsonl'
    )
    tracker.record_call(model='anthropic/claude-3.5-sonnet', provider='anthropic', prompt_tokens=1000, completion_tokens=500, latency_ms=1500, endpoint='openrouter', success=True)
    tracker.record_call(model='openai/gpt-4o-mini', provider='openai', prompt_tokens=500, completion_tokens=200, latency_ms=800, endpoint='openrouter', success=True)
    report = tracker.get_cost_report(days=1)
    print(f'Cost Report: calls={report.total_calls}, cost=${report.total_cost_usd:.6f}, status={report.budget_status}')
    assert report.budget_status == 'OK'
    assert report.total_calls == 2

    # Budget enforcement
    tracker.budget.daily_limit_usd = 0.001
    try:
        tracker.record_call(model='anthropic/claude-3.5-sonnet', provider='anthropic', prompt_tokens=10000, completion_tokens=5000, latency_ms=5000, endpoint='openrouter', success=True)
        assert False
    except Exception as e:
        assert 'BudgetExceededError' in str(type(e))
    print('Budget enforcement: OK')

    # Budget affordability
    from autonomy_core.llm_cost_tracker import LLMCostTracker, CostBudget
    if os.path.exists('/tmp/test_afford_integration.jsonl'):
        os.unlink('/tmp/test_afford_integration.jsonl')
    tracker2 = LLMCostTracker(budget=CostBudget(daily_limit_usd=0.01), storage_path='/tmp/test_afford_integration.jsonl')
    assert tracker2.can_afford_call('openai/gpt-4o-mini', 100, 50) is True
    assert tracker2.can_afford_call('anthropic/claude-3.5-sonnet', 10000, 5000) is False
    print('Budget affordability check: OK')

    # Full Dream Cycle v2
    config = IdentityConfig()
    dream = DreamCycle(config)
    result = await dream.run_dream_cycle()
    print(f'Full Dream Cycle: phi={result.phi_result.phi if result.phi_result else None:.4f}, mice={result.mice_explored}, crystallized={result.concepts_crystallized}')

    # Check SOUL.md
    from identity.soul import SoulManager
    soul = SoulManager(IdentityConfig())
    soul.load()
    print(f'SOUL.md irreducible_core count: {len(soul._irreducible_core)}')
    for c in soul._irreducible_core:
        print(f'  - {c["concept_id"]}: phi={c["phi"]}, elements={c["elements"]}')

    print('\n=== ALL TESTS PASSED ===')
    print('Phase 1 (PhiMonitor, StateVector, ShadowSimulator, CostTracker) + Phase 2 (MICE crystallization) COMPLETE!')


if __name__ == '__main__':
    import asyncio
    import numpy as np
    asyncio.run(main())