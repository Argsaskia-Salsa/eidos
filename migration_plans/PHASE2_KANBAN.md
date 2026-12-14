# Phase 2 Kanban: Governance & Contracts → autonomy-core + identity

**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Status:** 🟡 **IN PROGRESS** — Phase 1 complete, starting Phase 2
**Target:** Embed coupling-architecture governance layer (Three-Filter, Contracts, Invariants, Tool Policy) into eidos `autonomy-core` and `identity` services

---

## 🎯 Phase 2 Scope (Week 2-3)

| Module (coupling-arch)                   | Target (eidos)                                     | Type                          | Status     |
|------------------------------------------|----------------------------------------------------|-------------------------------|------------|
| `governance/three_filter.py`             | `src/autonomy_core/governance/three_filter.py`     | **New** (structured 3-filter) | ⏳ Pending |
| `governance/carroll_filter.py`           | `src/autonomy_core/governance/carroll_filter.py`   | **New**                       | ⏳ Pending |
| `governance/sheckley1_filter.py`         | `src/autonomy_core/governance/sheckley1_filter.py` | **New**                       | ⏳ Pending |
| `governance/sheckley2_filter.py`         | `src/autonomy_core/governance/sheckley2_filter.py` | **New**                       | ⏳ Pending |
| `governance/component_contract.py`       | `src/autonomy_core/governance/contracts.py`        | **New**                       | ⏳ Pending |
| `governance/contract_validator.py`       | `src/autonomy_core/governance/validator.py`        | **New**                       | ⏳ Pending |
| `governance/voice_contract.py`           | `src/identity/voice_contract.py`                   | **New** (identity service)    | ⏳ Pending |
| `governance/invariants.py`               | `src/autonomy_core/governance/invariants.py`       | **New**                       | ⏳ Pending |
| `governance/maat_integration.py`         | `src/autonomy_core/governance/maat.py`             | **New**                       | ⏳ Pending |
| `governance/types.py` (ported types)     | `src/autonomy_core/governance/types.py`            | **New**                       | ⏳ Pending |
| `tool_registry.py`                       | `src/autonomy_core/tool_registry.py`               | **New**                       | ⏳ Pending |
| `policies/tools.yaml`                    | `config/policies/tools.yaml`                       | **New** ⭐ **CRITICAL**       | ⏳ Pending |
| `contracts/components.yaml`              | `config/contracts/components.yaml`                 | **New**                       | ⏳ Pending |
| `contracts/*.yaml` (subsystem contracts) | `config/contracts/`                                | **New**                       | ⏳ Pending |

---

## 📋 Subtasks

### 1. GOVERNANCE MODULE STRUCTURE & TYPES
- [ ] **1.1** Create `autonomy-core/src/autonomy_core/governance/` directory with `__init__.py`
- [ ] **1.2** Create `types.py` — port `FilterVerdict`, `FilterResult`, `ThreeFilterResult`, `ActionPlan`, `Effect`, `EffectType`, `ReversibilityLevel`, `ResourceCost`, `SandboxMode`, `ToolSpec`
- [ ] **1.3** Unit tests: type definitions, serialization, enum completeness

### 2. CARROLL FILTER — Structured "Is there a Snark?"
- [ ] **2.1** Port `CarrollFilter` class with 4 checks:
- [ ] **2.1.1** Measurable success criteria (indicators: >, <, >=, <=, ==, increase, decrease, reach, achieve, complete, finish, deliver, produce, generate, create, build, test, verify, validate, %, percent, rate, count, number, score, threshold, target; min 10 chars)
- [ ] **2.1.2** Non-empty effects contract (`len(action_plan.effects) > 0`)
- [ ] **2.1.3** Coupling readiness (target coupling active/available: ethical_A_O, coordinator_A_A, strategic_A_W, tactical_A_W, pattern_A_W, exploratory_A_W)
- [ ] **2.1.4** Goal-source alignment (`goal_id` or `goal_source` in metadata; ASK if missing)
- [ ] **2.2** Return `FilterResult` with details dict
- [ ] **2.3** Unit tests: each check, PASS/FAIL/ASK boundaries, goal alignment ASK behavior

### 3. SHECKLEY-1 FILTER — Structured "Will I become a Watchbird?"
- [ ] **3.1** Port `Sheckley1Filter` class with 5 checks:
- [ ] **3.1.1** Arguments parsed & validated (required fields, JSON Schema basic validation)
- [ ] **3.1.2** Rollback specification for irreversible effects (each irreversible effect must have `rollback_action` or `reversibility.rollback_plan`)
- [ ] **3.1.3** No irreversible without approval (`ReversibilityLevel.IRREVERSIBLE` → `sandbox.require_approval == True`)
- [ ] **3.1.4** Resource limits not exceeded (tool-level max_resource_cost, sandbox max_resource_cost)
- [ ] **3.1.5** Sandbox constraints satisfied (blocked couplings, allowed couplings list, max_duration_seconds > 0)
- [ ] **3.2** Unit tests: each check, rollback spec, approval gate, resource limits, sandbox constraints

### 4. SHECKLEY-2 FILTER — Structured "Where is the synergy?"
- [ ] **4.1** Port `Sheckley2Filter` class with 4 checks:
- [ ] **4.1.1** Interrupt channel exists (sandbox.max_duration_seconds > 0 → implicit; reversible → rollback = interrupt; compensable → compensation = interrupt)
- [ ] **4.1.2** Progress tracking available (LLM actions → token-by-token; estimated_duration_seconds > 0; FILE_OP → byte-based progress)
- [ ] **4.1.3** Human arbiter for critical ops (CRITICAL_ACTION_TYPES + CRITICAL_EFFECTS magnitude > 0.5 OR IRREVERSIBLE OR requires_approval() OR ethical_A_O coupling → `sandbox.require_approval == True`)
- [ ] **4.1.4** Role clarity (action_id + action_type + coupling_type present)
- [ ] **4.2** Unit tests: each check, interrupt channel, progress tracking, human arbiter, role clarity

### 5. THREE-FILTER ORCHESTRATION + A07 GATE CACHE
- [ ] **5.1** Port `ThreeFilter` class orchestrating Carroll → Sheckley-1 → Sheckley-2 in sequence
- [ ] **5.2** Fail-closed: any FAIL = overall FAIL
- [ ] **5.3** ASK/DEFER from any filter = overall ASK/DEFER
- [ ] **5.4** A07 GateDecision cache with TTL quarantine:
- [ ] **5.4.1** ASK quarantine: 1 hour (3600s)
- [ ] **5.4.2** DEFER quarantine: 5 minutes (300s)
- [ ] **5.4.3** PASS not cached
- [ ] **5.5** `evaluate(action_plan: ActionPlan) -> ThreeFilterResult`
- [ ] **5.6** Unit tests: full pipeline, A07 cache behavior, quarantine TTL, fail-closed

### 6. TOOL REGISTRY — Foundation for Filters
- [ ] **6.1** Create `tool_registry.py` with `ToolRegistry` class
- [ ] **6.2** Implement `get_tool_registry()` singleton accessor
- [ ] **6.3** Load `config/policies/tools.yaml` (15 tools with coupling gates, reversibility, sandbox, approval, red-team cases)
- [ ] **6.4** Port `ToolSpec`, `SandboxMode`, `ReversibilityLevel`, `ResourceCost` types
- [ ] **6.5** Unit tests: registry load, tool lookup, policy validation, coupling gates

### 7. GOVERNANCE ENGINE INTEGRATION
- [ ] **7.1** Update `autonomy-core/src/autonomy_core/governance.py`:
- [ ] **7.1.1** Replace simplified `CarrollFilter`, `Sheckley1Filter`, `Sheckley2Filter`, `ThreeFilter`
- [ ] **7.1.2** Import from new `governance` module
- [ ] **7.1.3** Keep `EthicsGate` (already implemented in Phase 1)
- [ ] **7.1.4** Update `GovernanceEngine.check()` to use full ThreeFilter
- [ ] **7.1.5** Add `GovernanceEngine.check_detailed()` returning full `ThreeFilterResult`
- [ ] **7.2** Integration test: GovernanceEngine with full ThreeFilter pipeline

### 8. COMPONENT CONTRACTS
- [ ] **8.1** Port `ComponentContract` — registry with invariants, health checks, lifecycle
- [ ] **8.2** Port `ContractValidator` — startup validation of all contracts
- [ ] **8.3** Create `config/contracts/components.yaml` with registry for: HindsightIntegration, ForwardModel, CouplingMonitor, ApperceptionLayer, MotiveHierarchy, EffectGateway
- [ ] **8.4** Create `config/contracts/` subsystem contracts: terminal.yaml, network.yaml, llm.yaml, git.yaml, file_ops.yaml
- [ ] **8.5** Unit tests: contract validation, startup check, health check invocation

### 9. VOICE CONTRACTS (identity service)
- [ ] **9.1** Port `VoiceContract` — voice-specific contracts (ethical_A_O never weakened)
- [ ] **9.2** Create `src/identity/voice_contract.py` in identity service
- [ ] **9.3** Enforce by RewiringController (from Phase 1)
- [ ] **9.4** Unit tests: ethical_A_O preservation, voice-specific constraints

### 10. SYSTEM INVARIANTS
- [ ] **10.1** Port `SystemInvariants` — formation rate, ethical floor, valence bankruptcy, drift threshold, ambiguity ceiling, free energy bound
- [ ] **10.2** Create `src/autonomy_core/governance/invariants.py`
- [ ] **10.3** Checked each tick in `autonomy-core` tick loop
- [ ] **10.4** Unit tests: each invariant, violation detection, alert emission

### 11. MAAT INTEGRATION
- [ ] **11.1** Port `MAATIntegration` — Morality As A Tool for ethical reasoning
- [ ] **11.2** Create `src/autonomy_core/governance/maat.py`
- [ ] **11.3** Used by EthicsGate (Phase 1) for weighted PRERS human values alignment
- [ ] **11.4** Unit tests: moral reasoning scenarios, PRERS integration

### 12. TOOL POLICY REGISTRY (CRITICAL)
- [ ] **12.1** Create `config/policies/tools.yaml` — 15 tools with coupling gates, reversibility, sandbox, approval, red-team cases
- [ ] **12.2** Structure per coupling-architecture: tool name, coupling_gate, reversibility_level, sandbox_mode, approval_required, resource_cost, red_team_cases
- [ ] **12.3** Loaded by ToolRegistry (6.3)
- [ ] **12.4** Used by EffectGateway (Phase 4) and ThreeFilter (5.x)
- [ ] **12.5** Validation test: all 15 tools parse, coupling gates match voice couplings

### 13. INTEGRATION & VALIDATION
- [ ] **13.1** Wire ThreeFilter into `autonomy-core` tick loop GOVERNANCE step (before ACTIVATE)
- [ ] **13.2** Wire ContractValidator into service startup (autonomy-core, identity, apperception, predict-learn)
- [ ] **13.3** Wire SystemInvariants check into each tick (PERCEIVE step)
- [ ] **13.4** Wire VoiceContract into RewiringController (identity service)
- [ ] **13.5** End-to-end test: ActionPlan → ThreeFilter → EffectGateway (mock) → Invariant check
- [ ] **13.6** Regression test: existing governance.py functionality preserved

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                              | Verification                                      | Status |
|--------------------------------------------------------|---------------------------------------------------|--------|
| All 13 governance modules implemented                  | Code exists at target paths                       | ⏳     |
| Unit tests ≥ 90% coverage per module                   | `pytest --cov=autonomy_core.governance`           | ⏳     |
| Integration tests pass                                 | `pytest tests/integration/test_phase2_*.py`       | ⏳     |
| No regression in existing autonomy-core                | `pytest tests/` (full suite green)                | ⏳     |
| ToolRegistry loads policies/tools.yaml                 | `get_tool_registry().get_tool("terminal")` works  | ⏳     |
| ThreeFilter evaluates with A07 cache                   | Test: ASK quarantined 1hr, DEFER 5min             | ⏳     |
| ContractValidator validates all components at startup  | Service startup logs show validation PASS         | ⏳     |
| VoiceContract enforces ethical_A_O preservation        | RewiringController test passes                    | ⏳     |
| SystemInvariants checked each tick                     | Tick log shows invariant check                    | ⏳     |
| GovernanceEngine.check_detailed() returns full result  | Integration test verifies ThreeFilterResult       | ⏳     |

---

## 🔄 Review Gates (Erika Checkpoints)

| Gate                    | Trigger                                                         | Erika Action                          | Status |
|-------------------------|-----------------------------------------------------------------|---------------------------------------|--------|
| **G1: Design Review**   | Before 1.2, 2.1, 3.1, 4.1, 5.1, 6.1, 8.1, 9.1, 10.1, 11.1, 12.1 | Approve approach / request changes    | ⏳     |
| **G2: Mid-Point**       | After 2.3, 3.2, 4.2, 5.6, 6.5, 8.5, 9.4, 10.4, 11.4, 12.5       | Review code, run tests, feedback      | ⏳     |
| **G3: Pre-Integration** | After 7.2, 13.4                                                 | Full module test run, merge readiness | ⏳     |
| **G4: Integration**     | After 13.6                                                      | E2E test, regression check, sign-off  | ⏳     |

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

*Created: 2026-12-14 | Phase 2 Kanban v1.0 | **IN PROGRESS: 2026-12-14***