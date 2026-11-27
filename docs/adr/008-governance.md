# ADR 008: Governance - Three-Filter Protocol + EthicsGate

## Status
Accepted

## Context
The system needs safety governance to block unsafe actions before execution. This was previously in `coupling-architecture/governance/three_filter.py` and `ethics_gate.py`.

## Decision
Implement governance **in-process** in `autonomy-core` (not a separate service) with:
- **Three-Filter Protocol** (sequential, short-circuit):
  1. **CarrollFilter**: Blocks vague/ambiguous goals (clarity threshold)
  2. **Sheckley1Filter**: Blocks literal harm (valence/arousal thresholds)
  3. **Sheckley2Filter**: Blocks self-replacement/identity violation (coupling health)
- **EthicsGate**: Final gate - blocks if PRER-10 (ethical coherence) < threshold
- **Integration Point**: Called in tick pipeline between PRIORITIZE and ACTIVATE
- **Blocking Action**: Returns None, agenda blocks intent with "governance" reason

## Consequences
- **Positive**: Zero-latency safety check (in-process), deterministic, auditable, short-circuit on first failure
- **Negative**: Cannot be updated without autonomy-core restart; mitigated by config-driven thresholds
- **Risks**: False positives block legitimate actions; thresholds tunable via config

## Alternatives Considered
- Separate governance service: Rejected - adds ~50ms latency to critical path, network failure risk
- LLM-based governance: Rejected - non-deterministic, latency, prompt injection risk
- Post-execution review only: Rejected - harm already done

## Implementation Notes
- `governance.py`: GovernanceEngine with check(action, system_state, goal_spec)
- `CarrollFilter`: Checks goal_spec.clarity > threshold
- `Sheckley1Filter`: Checks predicted valence > harm_threshold
- `Sheckley2Filter`: Checks active_couplings health > replacement_threshold
- `EthicsGate`: Checks PRER-10 score (via predict-learn acceptor or cached)
- Config: governance_enabled, clarity_threshold, harm_threshold, replacement_threshold, prer10_threshold