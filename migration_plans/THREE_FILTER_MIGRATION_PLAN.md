# Three-Filter Migration Plan: coupling-architecture → eidos

**Date:** 2026-12-12  
**Source:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/governance/three_filter.py` (662 lines)  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/src/autonomy_core/governance/`  
**Status:** Planning only — no code changes yet

---

## Current State Comparison

| Aspect                | coupling-architecture (source)                                                                 | eidos (current)                                                                              |
|-----------------------|------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------|
| **File**              | `governance/three_filter.py` (662 lines)                                                       | `autonomy-core/src/autonomy_core/governance.py` (357 lines)                                  |
| **Carroll Filter**    | Structured: measurable criteria + effects contract + coupling readiness + goal alignment       | Simplified: description length + success_criteria length + effort bounds + coupling strength |
| **Sheckley-1 Filter** | Structured: parsed args + rollback spec + irreversibility approval + resource limits + sandbox | Keyword-based harmful patterns + valence check                                               |
| **Sheckley-2 Filter** | Structured: interrupt channel + progress tracking + human arbiter + role clarity               | Keyword-based replacement/empowerment patterns                                               |
| **Integration**       | `ThreeFilter` class with A07 gate cache (TTL quarantine)                                       | `ThreeFilter` class, no cache                                                                |
| **Types**             | `FilterVerdict` (PASS/FAIL/ASK/DEFER), `FilterResult`, `ThreeFilterResult`                     | `FilterResult`, `EthicsResult`, `ThreeFilter`                                                |
| **A07 Gate Cache**    | ✅ TTL quarantine for ASK/DEFER (1hr/5min)                                                     | ❌ Missing                                                                                   |

---

## Migration Plan

### Phase 2A: Structure & Types (Day 1)

#### 1. Create governance module structure
```
autonomy-core/src/autonomy_core/governance/
├── __init__.py
├── types.py              # FilterVerdict, FilterResult, ThreeFilterResult, ActionPlan, Effect, etc.
├── carroll_filter.py     # CarrollFilter class
├── sheckley1_filter.py   # Sheckley1Filter class
├── sheckley2_filter.py   # Sheckley2Filter class
├── three_filter.py       # ThreeFilter class with A07 gate cache
├── contracts.py          # ComponentContract, ContractValidator (Phase 2B)
├── voice_contract.py     # VoiceContract (Phase 2B)
├── invariants.py         # SystemInvariants (Phase 2B)
├── maat.py               # MAATIntegration (Phase 2B)
└── governance_engine.py  # GovernanceEngine (wraps ThreeFilter + EthicsGate)
```

#### 2. Create `types.py` with full type definitions
Port from coupling-architecture:
- `FilterVerdict` enum: PASS, FAIL, ASK, DEFER
- `FilterResult` dataclass: filter_name, verdict, reason, details, timestamp
- `ThreeFilterResult` dataclass: carroll, sheckley1, sheckley2, overall, action_id
- `ActionPlan` (from tool_registry): action_id, action_type, params, effects, coupling_type, reversibility, sandbox, resource_cost, metadata
- `Effect` + `EffectType` + `ReversibilityLevel` + `ResourceCost` + `SandboxMode`

---

### Phase 2B: Carroll Filter (Day 1-2)

Port from coupling-architecture `CarrollFilter` with all 4 checks:

1. **Measurable success criteria** — not vague description
   - Must contain measurable indicators: >, <, >=, <=, ==, increase, decrease, reach, achieve, complete, finish, deliver, produce, generate, create, build, test, verify, validate, %, percent, rate, count, number, score, threshold, target
   - Min 10 chars

2. **Non-empty effects contract** — action declares what it changes
   - `len(action_plan.effects) > 0`

3. **Coupling readiness** — target coupling is active/available
   - Valid couplings: ethical_A_O, coordinator_A_A, strategic_A_W, tactical_A_W, pattern_A_W, exploratory_A_W

4. **Goal-source alignment** — action linked to real goal
   - `goal_id` or `goal_source` in metadata
   - ASK if missing (not FAIL)

**Return:** `FilterResult` with details dict

---

### Phase 2C: Sheckley-1 Filter (Day 2)

Port from coupling-architecture `Sheckley1Filter` with all 5 checks:

1. **Arguments parsed & validated** — against tool param schema
   - Required fields present
   - JSON Schema validation (basic)

2. **Rollback specification for irreversible effects**
   - Each irreversible effect must have `rollback_action` or `reversibility.rollback_plan`

3. **No irreversible without approval**
   - `ReversibilityLevel.IRREVERSIBLE` → `sandbox.require_approval == True`

4. **Resource limits not exceeded**
   - Tool-level max_resource_cost
   - Sandbox max_resource_cost

5. **Sandbox constraints satisfied**
   - Blocked couplings not in sandbox.blocked_couplings
   - If allowed_couplings specified, coupling must be in list
   - `max_duration_seconds > 0`

---

### Phase 2D: Sheckley-2 Filter (Day 2-3)

Port from coupling-architecture `Sheckley2Filter` with all 4 checks:

1. **Interrupt channel exists**
   - `sandbox.max_duration_seconds > 0` → implicit interrupt
   - Reversible (FULLY/PARTIALLY) → rollback = interrupt
   - Compensable → compensation = interrupt

2. **Progress tracking available**
   - LLM actions (LLM_REASON, LLM_SYNTHESIZE, LLM_DECIDE) → token-by-token
   - `estimated_duration_seconds > 0`
   - FILE_OP effects → byte-based progress

3. **Human arbiter for critical ops**
   - Critical if: CRITICAL_ACTION_TYPES + CRITICAL_EFFECTS with magnitude > 0.5
   - OR IRREVERSIBLE
   - OR requires_approval()
   - OR ethical_A_O coupling
   - → Must have `sandbox.require_approval == True`

4. **Role clarity**
   - action_id + action_type + coupling_type present

---

### Phase 2E: ThreeFilter Orchestration + A07 Cache (Day 3)

Port from coupling-architecture `ThreeFilter`:

```python
class ThreeFilter:
    def __init__(self, registry: ToolRegistry | None = None):
        self.registry = registry or get_tool_registry()
        self.carroll = CarrollFilter(self.registry)
        self.sheckley1 = Sheckley1Filter(self.registry)
        self.sheckley2 = Sheckley2Filter(self.registry)
        
        # A07: GateDecision cache with TTL quarantine
        self._gate_cache: dict[str, tuple[ThreeFilterResult, float]] = {}
        self._ttl_ask_seconds = 3600.0    # 1 hour for ASK
        self._ttl_defer_seconds = 300.0   # 5 minutes for DEFER
    
    def evaluate(self, action_plan: ActionPlan) -> ThreeFilterResult:
        # Check cache for ASK/DEFER quarantine
        # Run Carroll → Sheckley-1 → Sheckley-2 in sequence
        # Fail-closed: any FAIL = overall FAIL
        # ASK/DEFER from any filter = overall ASK/DEFER
        # Cache ASK/DEFER with TTL quarantine
```

---

### Phase 2F: Integration with eidos GovernanceEngine (Day 3)

Update `autonomy-core/src/autonomy_core/governance.py`:

1. **Replace** current simplified `CarrollFilter`, `Sheckley1Filter`, `Sheckley2Filter`, `ThreeFilter`
2. **Import** from new `governance` module
3. **Keep** `EthicsGate` (already good)
4. **Update** `GovernanceEngine.check()` to use full ThreeFilter
5. **Add** `GovernanceEngine.check_detailed()` returning full `ThreeFilterResult`

---

### Phase 2G: ToolRegistry Integration (Day 3-4)

The filters need `ToolRegistry`. Check if exists in eidos:

- If not: create minimal `ToolRegistry` + `get_tool_registry()` in `governance/tool_registry.py` or `tool_registry.py`
- Port `ActionPlan`, `Effect`, `ToolSpec`, `SandboxMode`, `ReversibilityLevel`, `ResourceCost` types

---

## Files to Create/Modify

### New Files
| File                             | Purpose                           |
|----------------------------------|-----------------------------------|
| `governance/types.py`            | All type definitions              |
| `governance/carroll_filter.py`   | Full CarrollFilter                |
| `governance/sheckley1_filter.py` | Full Sheckley1Filter              |
| `governance/sheckley2_filter.py` | Full Sheckley2Filter              |
| `governance/three_filter.py`     | ThreeFilter with A07 cache        |
| `governance/tool_registry.py`    | ToolRegistry + types (if missing) |

### Modified Files
| File                     | Changes                                                                     |
|--------------------------|-----------------------------------------------------------------------------|
| `governance.py`          | Replace simplified filters, import from new module, update GovernanceEngine |
| `governance/__init__.py` | Export new classes                                                          |

---

## Dependencies

| Dependency                               | Status                                                      |
|------------------------------------------|-------------------------------------------------------------|
| `ToolRegistry`                           | ❓ Check if exists in eidos (search for `tool_registry.py`) |
| `ActionPlan`, `Effect`, `ToolSpec` types | ❌ Need to port from coupling-architecture                  |
| `CouplingType`, `Voice` enums            | ✅ Exist in `eidos_shared.types`                            |
| `AutonomyConfig`                         | ✅ Exists in `autonomy_core.config`                         |
| `SystemState`, `GoalSpec`                | ✅ Exist in `eidos_shared.types`                            |

---

## Testing Requirements

Port coupling-architecture tests:
- `tests/test_three_filter.py` — all filter combinations
- `tests/test_carroll_filter.py` — measurable criteria, effects, coupling, goal alignment
- `tests/test_sheckley1_filter.py` — args, rollback, approval, limits, sandbox
- `tests/test_sheckley2_filter.py` — interrupt, progress, arbiter, roles
- `tests/test_three_filter_integration.py` — full pipeline, A07 cache behavior

---

## Risks & Mitigations

| Risk                                             | Mitigation                                 |
|--------------------------------------------------|--------------------------------------------|
| ToolRegistry missing in eidos                    | Create minimal version first, expand later |
| Type mismatches with eidos_shared                | Align types in `governance/types.py`       |
| Performance regression (A07 cache adds overhead) | Cache only ASK/DEFER, PASS not cached      |
| Breaking existing GovernanceEngine               | Keep same public API, replace internals    |

---

## Next Steps

1. **Verify** ToolRegistry existence in eidos
2. **Create** `governance/types.py` with all ported types
3. **Implement** CarrollFilter (simplest, good starting point)
4. **Implement** Sheckley-1/2 Filters
5. **Implement** ThreeFilter with A07 cache
6. **Integrate** into GovernanceEngine
7. **Write** tests

---

## Decision Points (Require Human Input)

1. **ToolRegistry location** — separate `governance/tool_registry.py` or `autonomy_core/tool_registry.py`?
2. **A07 cache scope** — per-process (in-memory) or persistent (Redis/file)?
3. **ThreeFilter in tick loop** — run on every action, or only on tool calls?
4. **Backward compatibility** — keep simplified filters as fallback?

---

*End of plan. Ready for review before implementation.*