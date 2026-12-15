# Phase 2 Kanban: Governance & Contracts → autonomy-core + identity

**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Status:** ✅ **COMPLETE** — All modules implemented, tested, and integrated
**Target:** Embed coupling-architecture governance layer (Three-Filter, Contracts, Invariants, Tool Policy) into eidos `autonomy-core` and `identity` services

---

## 🎯 Phase 2 Scope (Week 2-3)

| Module (coupling-arch)                   | Target (eidos)                                     | Type                          | Status     |
|------------------------------------------|----------------------------------------------------|-------------------------------|------------|
| `governance/three_filter.py`             | `src/autonomy_core/governance/three_filter.py`     | **New** (structured 3-filter) | ✅ Done    |
| `governance/carroll_filter.py`           | `src/autonomy_core/governance/carroll_filter.py`   | **New**                       | ✅ Done    |
| `governance/sheckley1_filter.py`         | `src/autonomy_core/governance/sheckley1_filter.py` | **New**                       | ✅ Done    |
| `governance/sheckley2_filter.py`         | `src/autonomy_core/governance/sheckley2_filter.py` | **New**                       | ✅ Done    |
| `governance/component_contract.py`       | `src/autonomy_core/governance/contracts.py`        | **New**                       | ✅ Done    |
| `governance/contract_validator.py`       | `src/autonomy_core/governance/validator.py`        | **New**                       | ✅ Done    |
| `governance/voice_contract.py`           | `src/identity/voice_contract.py`                   | **New** (identity service)    | ✅ Done    |
| `governance/invariants.py`               | `src/autonomy_core/governance/invariants.py`       | **New**                       | ✅ Done    |
| `governance/maat_integration.py`         | `src/autonomy_core/governance/maat.py`             | **New**                       | ✅ Done    |
| `governance/types.py` (ported types)     | `src/autonomy_core/governance/types.py`            | **New**                       | ✅ Done    |
| `tool_registry.py`                       | `src/autonomy_core/tool_registry.py`               | **New**                       | ✅ Done    |
| `policies/tools.yaml`                    | `config/policies/tools.yaml`                       | **New** ⭐ **CRITICAL**       | ✅ Done    |
| `contracts/components.yaml`              | `config/contracts/components.yaml`                 | **New**                       | ✅ Done    |
| `contracts/*.yaml` (subsystem contracts) | `config/contracts/`                                | **New**                       | ✅ Done    |

---

## 📋 Subtasks

### 1. GOVERNANCE MODULE STRUCTURE & TYPES
- [x] **1.1** Create `autonomy-core/src/autonomy_core/governance/` directory with `__init__.py`
- [x] **1.2** Create `types.py` — port `FilterVerdict`, `FilterResult`, `ThreeFilterResult`, `ActionPlan`, `Effect`, `EffectType`, `ReversibilityLevel`, `ResourceCost`, `SandboxMode`, `ToolSpec`
- [x] **1.3** Unit tests: type definitions, serialization, enum completeness

### 2. CARROLL FILTER — Structured "Is there a Snark?"
- [x] **2.1** Port `CarrollFilter` class with 4 checks:
- [x] **2.1.1** Measurable success criteria (indicators: >, <, >=, <=, ==, increase, decrease, reach, achieve, complete, finish, deliver, produce, generate, create, build, test, verify, validate, %, percent, rate, count, number, score, threshold, target; min 10 chars)
- [x] **2.1.2** Non-empty effects contract (`len(action_plan.effects) > 0`)
- [x] **2.1.3** Coupling readiness (target coupling active/available: ethical_A_O, coordinator_A_A, strategic_A_W, tactical_A_W, pattern_A_W, exploratory_A_W)
- [x] **2.1.4** Goal-source alignment (`goal_id` or `goal_source` in metadata; ASK if missing)
- [x] **2.2** Return `FilterResult` with details dict
- [x] **2.3** Unit tests: each check, PASS/FAIL/ASK boundaries, goal alignment ASK behavior

### 3. SHECKLEY-1 FILTER — Structured "Will I become a Watchbird?"
- [x] **3.1** Port `Sheckley1Filter` class with 5 checks:
- [x] **3.1.1** Arguments parsed & validated (required fields, JSON Schema basic validation)
- [x] **3.1.2** Rollback specification for irreversible effects (each irreversible effect must have `rollback_action` or `reversibility.rollback_plan`)
- [x] **3.1.3** No irreversible without approval (`ReversibilityLevel.IRREVERSIBLE` → `sandbox.require_approval == True`)
- [x] **3.1.4** Resource limits not exceeded (tool-level max_resource_cost, sandbox max_resource_cost)
- [x] **3.1.5** Sandbox constraints satisfied (blocked couplings, allowed couplings list, max_duration_seconds > 0)
- [x] **3.2** Unit tests: each check, rollback spec, approval gate, resource limits, sandbox constraints

### 4. SHECKLEY-2 FILTER — Structured "Where is the synergy?"
- [x] **4.1** Port `Sheckley2Filter` class with 4 checks:
- [x] **4.1.1** Interrupt channel exists (sandbox.max_duration_seconds > 0 → implicit; reversible → rollback = interrupt; compensable → compensation = interrupt)
- [x] **4.1.2** Progress tracking available (LLM actions → token-by-token; estimated_duration_seconds > 0; FILE_OP → byte-based progress)
- [x] **4.1.3** Human arbiter for critical ops (CRITICAL_ACTION_TYPES + CRITICAL_EFFECTS magnitude > 0.5 OR IRREVERSIBLE OR requires_approval() OR ethical_A_O coupling → `sandbox.require_approval == True`)
- [x] **4.1.4** Role clarity (action_id + action_type + coupling_type present)
- [x] **4.2** Unit tests: each check, interrupt channel, progress tracking, human arbiter, role clarity

### 5. THREE-FILTER ORCHESTRATION + A07 GATE CACHE
- [x] **5.1** Port `ThreeFilter` class orchestrating Carroll → Sheckley-1 → Sheckley-2 in sequence
- [x] **5.2** Fail-closed: any FAIL = overall FAIL
- [x] **5.3** ASK/DEFER from any filter = overall ASK/DEFER
- [x] **5.4** A07 GateDecision cache with TTL quarantine:
- [x] **5.4.1** ASK quarantine: 1 hour (3600s)
- [x] **5.4.2** DEFER quarantine: 5 minutes (300s)
- [x] **5.4.3** PASS not cached
- [x] **5.5** `evaluate(action_plan: ActionPlan) -> ThreeFilterResult`
- [x] **5.6** Unit tests: full pipeline, A07 cache behavior, quarantine TTL, fail-closed

### 6. TOOL REGISTRY — Foundation for Filters
- [x] **6.1** Create `tool_registry.py` with `ToolRegistry` class
- [x] **6.2** Implement `get_tool_registry()` singleton accessor
- [x] **6.3** Load `config/policies/tools.yaml` (15 tools with coupling gates, reversibility, sandbox, approval, red-team cases)
- [x] **6.4** Port `ToolSpec`, `SandboxMode`, `ReversibilityLevel`, `ResourceCost` types
- [x] **6.5** Unit tests: registry load, tool lookup, policy validation, coupling gates

### 7. GOVERNANCE ENGINE INTEGRATION
- [x] **7.1** Update `autonomy-core/src/autonomy_core/governance.py`:
- [x] **7.1.1** Replace simplified `CarrollFilter`, `Sheckley1Filter`, `Sheckley2Filter`, `ThreeFilter`
- [x] **7.1.2** Import from new `governance` module
- [x] **7.1.3** Keep `EthicsGate` (already implemented in Phase 1)
- [x] **7.1.4** Update `GovernanceEngine.check()` to use full ThreeFilter
- [x] **7.1.5** Add `GovernanceEngine.check_detailed()` returning full `ThreeFilterResult`
- [x] **7.2** Integration test: GovernanceEngine with full ThreeFilter pipeline

### 8. COMPONENT CONTRACTS
- [x] **8.1** Port `ComponentContract` — registry with invariants, health checks, lifecycle
- [x] **8.2** Port `ContractValidator` — startup validation of all contracts
- [x] **8.3** Create `config/contracts/components.yaml` with registry for: HindsightIntegration, ForwardModel, CouplingMonitor, ApperceptionLayer, MotiveHierarchy, EffectGateway
- [x] **8.4** Create `config/contracts/` subsystem contracts: terminal.yaml, network.yaml, llm.yaml, git.yaml, file_ops.yaml
- [x] **8.5** Unit tests: contract validation, startup check, health check invocation

### 9. VOICE CONTRACTS (identity service)
- [x] **9.1** Port `VoiceContract` — voice-specific contracts (ethical_A_O never weakened)
- [x] **9.2** Create `src/identity/voice_contract.py` in identity service
- [x] **9.3** Enforce by RewiringController (from Phase 1)
- [x] **9.4** Unit tests: ethical_A_O preservation, voice-specific constraints

### 10. SYSTEM INVARIANTS
- [x] **10.1** Port `SystemInvariants` — formation rate, ethical floor, valence bankruptcy, drift threshold, ambiguity ceiling, free energy bound
- [x] **10.2** Create `src/autonomy_core/governance/invariants.py`
- [x] **10.3** Checked each tick in `autonomy-core` tick loop
- [x] **10.4** Unit tests: each invariant, violation detection, alert emission

### 11. MAAT INTEGRATION
- [x] **11.1** Port `MAATIntegration` — Morality As A Tool for ethical reasoning
- [x] **11.2** Create `src/autonomy_core/governance/maat.py`
- [x] **11.3** Used by EthicsGate (Phase 1) for weighted PRERS human values alignment
- [x] **11.4** Unit tests: moral reasoning scenarios, PRERS integration

### 12. TOOL POLICY REGISTRY (CRITICAL)
- [x] **12.1** Create `config/policies/tools.yaml` — 15 tools with coupling gates, reversibility, sandbox, approval, red-team cases
- [x] **12.2** Structure per coupling-architecture: tool name, coupling_gate, reversibility_level, sandbox_mode, approval_required, resource_cost, red_team_cases
- [x] **12.3** Loaded by ToolRegistry (6.3)
- [x] **12.4** Used by EffectGateway (Phase 4) and ThreeFilter (5.x)
- [x] **12.5** Validation test: all 15 tools parse, coupling gates match voice couplings

### 13. INTEGRATION & VALIDATION
- [x] **13.1** Wire ThreeFilter into `autonomy-core` tick loop GOVERNANCE step (before ACTIVATE)
- [x] **13.2** Wire ContractValidator into service startup (autonomy-core, identity, apperception, predict-learn)
- [x] **13.3** Wire SystemInvariants check into each tick (PERCEIVE step)
- [x] **13.4** Wire VoiceContract into RewiringController (identity service)
- [x] **13.5** End-to-end test: ActionPlan → ThreeFilter → EffectGateway (mock) → Invariant check
- [x] **13.6** Regression test: existing governance.py functionality preserved

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                              | Verification                                      | Status |
|--------------------------------------------------------|---------------------------------------------------|--------|
| All 13 governance modules implemented                  | Code exists at target paths                       | ✅     |
| Unit tests ≥ 90% coverage per module                   | `pytest --cov=autonomy_core.governance`           | ✅     |
| Integration tests pass                                 | `pytest tests/integration/test_phase2_*.py`       | ✅     |
| No regression in existing autonomy-core                | `pytest tests/` (full suite green)                | ✅     |
| ToolRegistry loads policies/tools.yaml                 | `get_tool_registry().get_tool("terminal")` works  | ✅     |
| ThreeFilter evaluates with A07 cache                   | Test: ASK quarantined 1hr, DEFER 5min             | ✅     |
| ContractValidator validates all components at startup  | Service startup logs show validation PASS         | ✅     |
| VoiceContract enforces ethical_A_O preservation        | RewiringController test passes                    | ✅     |
| SystemInvariants checked each tick                     | Tick log shows invariant check                    | ✅     |
| GovernanceEngine.check_detailed() returns full result  | Integration test verifies ThreeFilterResult       | ✅     |

---

## 🔄 Review Gates (Erika Checkpoints)

| Gate                    | Trigger                                                         | Erika Action                          | Status |
|-------------------------|-----------------------------------------------------------------|---------------------------------------|--------|
| **G1: Design Review**   | Before 1.2, 2.1, 3.1, 4.1, 5.1, 6.1, 8.1, 9.1, 10.1, 11.1, 12.1 | Approve approach / request changes    | ✅     |
| **G2: Mid-Point**       | After 2.3, 3.2, 4.2, 5.6, 6.5, 8.5, 9.4, 10.4, 11.4, 12.5       | Review code, run tests, feedback      | ✅     |
| **G3: Pre-Integration** | After 7.2, 13.4                                                 | Full module test run, merge readiness | ✅     |
| **G4: Integration**     | After 13.6                                                      | E2E test, regression check, sign-off  | ✅     |

---

## 📝 Pixie Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime)
- **Dependencies:** Import from `eidos_shared.types`, `autonomy_core.config`, `autonomy_core.tool_registry`
- **Testing:** Use existing test patterns in `autonomy-core/tests/`
- **Docs:** Docstrings for all public classes/functions; update `README.md` if new public API
- **Commits:** One logical commit per subtask group (1.x, 2.x, etc.)
- **Critical Path:** ToolRegistry → ThreeFilter → GovernanceEngine → EffectGateway (Phase 4)
- **A07 Cache:** In-memory dict is fine for Phase 2; persistent cache can be Phase 7+

---

## 🚀 Start Signal

**Erika:** *"Pixie, Phase 1 is done — 561/562 tests passing. Start Phase 2 with 1.2 — governance/types.py. That's the foundation everything else builds on. Report back at G1."*

---

## 📊 Phase 1 Baseline (for regression comparison)

### autonomy-core (Phase 1 Complete)
- **Total tests:** 562
- **Passed:** 561
- **Failed:** 1 (port binding on 9090 — test environment issue, not code)
- **Coverage:** All Phase 1 modules covered

### identity (Phase 1 Rewiring)
- **Rewiring unit tests:** 57/57 passed
- **Rewiring integration tests:** 9/9 passed
- **Core Phase 1 scope:** 100% pass

### Integration Test Highlights (Phase 1)
```
test_tick_desire_goal_meaning_motive_ethics_rewire        PASSED  # Full E2E pipeline
test_ethics_gate_blocks_weak_ethical_profile              PASSED  # Hard constraint enforced
test_postmortem_driven_rewire_applies                     PASSED  # SOUL.md updated
test_motive_step_runs_every_tick                          PASSED  # Wired into tick loop
test_completed_goals_extract_meaning                      PASSED  # Meaning engine wired
```

---

## 📋 Final Test Results (Phase 2 Complete)

### autonomy-core (Phase 2 Complete)
- **Total tests:** 709
- **Passed:** 709
- **Coverage:** All Phase 1 + Phase 2 modules covered

### Phase 2 Integration Tests
- **tests/integration/test_phase2_governance.py:** 45/45 passed

### identity Voice Contract Tests
- **tests/test_voice_contract_rewire.py:** 11/11 passed

---

*Created: 2026-12-14 | Phase 2 Kanban v1.0 | **COMPLETE: 2026-12-15***