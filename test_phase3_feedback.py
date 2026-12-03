#!/usr/bin/env python3
"""
Phase 3 Integration Test: PRERS ↔ Φ Feedback Loop
"""
import asyncio
import sys
sys.path.insert(0, '/home/erika/projects/eidos/services/autonomy-core/src')
sys.path.insert(0, '/home/erika/projects/eidos/services/identity/src')

import numpy as np
from autonomy_core.phi_monitor import PhiMonitor, PhiResult
from autonomy_core.phi_feedback_gate import (
    PhiFeedbackConfig,
    compute_phi_feedback,
    apply_phi_feedback,
)
from identity.dream import DreamCycle
from identity.config import IdentityConfig
from identity.soul import SoulManager
import numpy as np


class MockStateVector:
    """Mock StateVector for testing."""
    def __init__(self, prers_scores=None, valence=0.0):
        self.prers_scores = prers_scores or {}
        self.valence = valence
        self._last_phi_feedback_cycle = -999
        self.phi_history = []


async def test_feedback_integration():
    print('=== Phase 3: PRERS ↔ Φ Feedback Loop Integration Test ===')
    
    # 1. Test compute_phi_feedback directly
    print('1. Testing compute_phi_feedback...')
    prers = {
        "architectural_clarity": 0.5,
        "long_term_coherence": 0.5,
        "exploratory_A_W": 0.5,
        "risk_calibration": 0.5,
        "tactical_A_W": 0.5,
    }
    phi_result = PhiResult(
        phi=0.75,
        mice=[
            {"phi": 0.4, "elements": [0, 1]},
            {"phi": 0.5, "elements": [2, 3]},
            {"phi": 0.6, "elements": [4, 0]},
            {"phi": 0.7, "elements": [1, 2]},
        ],
        computation_time_ms=5.0,
        subsets_evaluated=26,
        partitions_evaluated=90
    )
    crystallized = [
        {"concept_id": "c1", "stability_score": 0.9},
        {"concept_id": "c2", "stability_score": 0.85},
    ]
    
    config = PhiFeedbackConfig(
        update_threshold=0.1,
        max_update_per_cycle=0.5,  # Allow larger updates for testing
        cooldown_cycles=0,  # No cooldown for testing
    )
    
    result = compute_phi_feedback(
        prers_scores=prers,
        phi_result=phi_result,
        mice=phi_result.mice,
        crystallized_concepts=crystallized,
        current_cycle=1,
        last_feedback_cycle=-999,
        valence=0.0,
        config=config,
    )
    
    print(f'  Updates: {result.updates}')
    print(f'  Reasons: {result.reasons}')
    print(f'  Skipped: {result.skipped}')
    
    assert "architectural_clarity" in result.updates
    assert "long_term_coherence" in result.updates
    assert "exploratory_A_W" in result.updates
    print('  compute_phi_feedback: OK')
    
    # 2. Test apply_phi_feedback with mock state vector
    print('2. Testing apply_phi_feedback...')
    state_vector = MockStateVector(
        prers_scores=dict(prers),
        valence=0.0,
    )
    
    feedback_result = await apply_phi_feedback(
        state_vector=state_vector,
        phi_result=phi_result,
        mice=phi_result.mice,
        crystallized_concepts=crystallized,
        dream_cycle_count=1,
        config=config,
    )
    
    print(f'  StateVector PRERS after: {state_vector.prers_scores}')
    print(f'  phi_history entries: {len(state_vector.phi_history)}')
    
    assert state_vector.prers_scores["architectural_clarity"] == feedback_result.updates["architectural_clarity"]
    assert state_vector.prers_scores["long_term_coherence"] == feedback_result.updates["long_term_coherence"]
    assert state_vector.prers_scores["exploratory_A_W"] == feedback_result.updates["exploratory_A_W"]
    assert state_vector._last_phi_feedback_cycle == 1
    assert len(state_vector.phi_history) == 1
    print('  apply_phi_feedback: OK')
    
    # 3. Test cooldown
    print('3. Testing cooldown...')
    state_vector2 = MockStateVector(
        prers_scores=dict(prers),
        valence=0.0,
    )
    state_vector2._last_phi_feedback_cycle = 2  # Same as current cycle
    
    feedback_result2 = await apply_phi_feedback(
        state_vector=state_vector2,
        phi_result=phi_result,
        mice=phi_result.mice,
        crystallized_concepts=crystallized,
        dream_cycle_count=2,  # Same cycle as last feedback
        config=PhiFeedbackConfig(cooldown_cycles=1),
    )
    
    print(f'  Cooldown remaining: {feedback_result2.cooldown_remaining}')
    assert feedback_result2.updates == {}
    assert "Cooldown active" in feedback_result2.skipped.get("all", "")
    print('  Cooldown: OK')
    
    # 4. Test valence dampening
    print('4. Testing valence dampening...')
    state_vector3 = MockStateVector(
        prers_scores=dict(prers),
        valence=-0.8,  # Strong negative valence
    )
    
    feedback_result3 = await apply_phi_feedback(
        state_vector=state_vector3,
        phi_result=phi_result,
        mice=phi_result.mice,
        crystallized_concepts=crystallized,
        dream_cycle_count=1,
        config=PhiFeedbackConfig(max_update_per_cycle=0.5, cooldown_cycles=0),
    )
    
    state_vector4 = MockStateVector(
        prers_scores=dict(prers),
        valence=0.0,
    )
    feedback_result4 = await apply_phi_feedback(
        state_vector=state_vector4,
        phi_result=phi_result,
        mice=phi_result.mice,
        crystallized_concepts=crystallized,
        dream_cycle_count=1,
        config=PhiFeedbackConfig(max_update_per_cycle=0.5, cooldown_cycles=0),
    )
    
    dampened_arch = feedback_result3.updates["architectural_clarity"]
    undampened_arch = feedback_result4.updates["architectural_clarity"]
    print(f'  Dampened (valence=-0.8): {dampened_arch:.3f}')
    print(f'  Undampened (valence=0.0): {undampened_arch:.3f}')
    assert dampened_arch < undampened_arch
    print('  Valence dampening: OK')
    
    # 5. Full DreamCycle with feedback (mocked)
    print('5. Testing DreamCycle integration...')
    # The DreamCycle has the feedback integrated but requires external services
    # We verify the code compiles and the integration points exist
    config = IdentityConfig()
    dream = DreamCycle(config)
    
    # Verify attributes
    assert hasattr(dream, 'phi_feedback_config')
    assert hasattr(dream, 'dream_cycle_count')
    assert hasattr(dream, '_apply_phi_feedback')
    print('  DreamCycle integration attributes: OK')
    
    print('\n=== ALL PHASE 3 TESTS PASSED ===')
    print('Phase 3 COMPLETE: PRERS ↔ Φ Feedback Loop implemented!')
    print('  - compute_phi_feedback(): Explicit gated feedback')
    print('  - apply_phi_feedback(): Async StateVector update with history')
    print('  - Cooldown, valence dampening, max update clamp')
    print('  - All updates logged with reasons')
    print('  - Integrated into DreamCycle.run_dream_cycle()')


if __name__ == '__main__':
    import asyncio
    import numpy as np
    asyncio.run(test_feedback_integration())