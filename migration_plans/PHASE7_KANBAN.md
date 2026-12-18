# Phase 7: Autonomous V2 Pipeline — Kanban Plan

**Date:** 2026-12-18  
**Author:** Erika (Chiba Erika)  
**Status:** 📋 Planning — **Revision 1** (post Pixie/Honoka critique) — awaiting Captain approval  
**Source:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/autonomous_v2/` + root cognitive primitives  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/src/autonomy_core/` + `identity/` + `predict-learn/`  
**Critiques:** Pixie (comment 173), Honoka (comment 174) — both CONDITIONAL PASS  

---

## 🎯 Executive Summary

Phase 7 migrates the **Autonomous V2 Pipeline** — an **11-step** decomposed generative tick architecture that replaces the flat `autonomous_tick()` in `autonomy-core` with an explicit, instrumented pipeline. It introduces the **Generative Functional System (FS)** architecture: FS-driven rhythm, affordance space, three-memory cognitome, and deferred outcome validation (Anokhin's acceptor of results).

**Key architectural shift:**  
- **From:** External wall-clock tick → monolithic inline phases  
- **To:** FS-generated rhythm (RhythmicState) → **11 explicit step classes** → GenerativeCore (4-phase FS cycle) running in parallel  

**Total scope:** ~19 new modules + integration into existing services, **~3,500 LOC from coupling-architecture** (steps ≈ 1,656 LOC PredictStep + ~1,500 other steps; generative_types ~733 LOC; generative_core ~1.2k; outcome_ledger ~1.1k; validation_suite ~1,189 LOC), plus test suite.

---

## 📋 Kanban Board Structure

### Columns
| Column          | Description                                   | WIP Limit |
|-----------------|-----------------------------------------------|-----------|
| **Backlog**     | Planned but not yet ready                     | —         |
| **Ready**       | Dependencies satisfied, can start             | —         |
| **In Progress** | Actively being worked                         | 2         |
| **Review**      | Self-verified, awaiting pixie/honoka critique | 1         |
| **Done**        | Complete, tested, integrated                  | —         |

---

## 🗂️ Epic Breakdown

### Epic 7.1: Foundation — Core Types & StateManager
**Priority:** 🔴 Critical | **Dependencies:** None | **Target:** `services/autonomy-core/src/autonomy_core/state_manager.py`, **Decision: SystemState extension strategy — RESOLVED: Option B**

| Task ID | Title                                         | Description                                                                                                                                                                                                                                                                                                                                                                                             | Acceptance Criteria                                                                                                                                       |
|---------|-----------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|
| 7.1.1   | **DECISION: SystemState extension strategy**  | `SystemState` lives in `eidos_shared.types` (shared across identity, apperception, predict-learn). Two options: **(A)** Extend `eidos_shared.types.SystemState` — requires cross-service regression suite for all consumers; **(B)** Create `AutonomySystemState` adapter in autonomy-core extending `state.py`'s `to_system_state()`/`update_from_system_state()` path. **Must resolve before 7.1.2.** | ✅ **DECIDED: Option B** — AutonomySystemState adapter in autonomy-core. Trade-offs recorded below. No cross-service regression gate needed. |

---

#### 📋 Decision Record: 7.1.1 SystemState Extension Strategy (2026-12-18)

**Chosen Option: B — AutonomySystemState Adapter in autonomy-core**

**Rationale:**
1. **Follows existing pattern** — `autonomy_core.state.StateVector` already uses `to_system_state()` / `update_from_system_state()` conversion. This is the established adapter pattern for internal↔shared state.
2. **No cross-service ripple** — `eidos_shared.types.SystemState` is consumed by identity, apperception, predict-learn, AND autonomy-core. Extending it would require regression testing all 4 services + contract tests in Epic 7.12.6.
3. **Clean boundaries** — Autonomy-core owns its generative state completely (`GenerativeFS`, `AffordanceSpace`, `CognitomeMap`, `OutcomeRecord`). Other services only need the summary dict via `affordance_space_summary` (already exists in SystemState).
4. **Phased fields already in shared** — SystemState already carries `rhythmic_state`, `affordance_space_summary`, `neuromodulator`, `self_efficacy` as Optional[...]=None for cross-service visibility. Full generative types stay internal.
5. **Dual representation is existing practice** — StateVector↔SystemState conversion happens every tick; adding generative fields to StateVector and embedding summaries in SystemState.metadata/affordance_space_summary continues this pattern.

**Implementation Path (Option B):**
- Add generative types to `services/autonomy-core/src/autonomy_core/generative_types.py` (Task 7.1.4)
- Extend `StateVector` with generative fields (`current_fs`, `affordance_space`, `cognitome_map`, `outcome_ledger`, `generative_metrics`)
- Update `to_system_state()` to embed generative summaries in `metadata` and `affordance_space_summary`
- Create `StateManager.build_system_state()` that constructs the full SystemState snapshot for MCP consumers
- No changes to `eidos_shared.types.SystemState` required

**If Option A had been chosen:** Cross-service regression gate would be added to Epic 7.12 (Task 7.12.6) with contract tests for identity, apperception, predict-learn.

---
| 7.1.2   | Create `StateManager` class                   | Centralized `SystemState` construction (single source of truth). Takes `RhythmicStateProvider` interface (pure function from 7.5.1) — **NOT GenerativeCore** (avoids circular dep). Calls `_estimate_neuromodulator_state`, `_measure_actual_*`.                                                                                                                                                        | ✅ Builds complete `SystemState` with all generative fields; no duplicate state construction in tick loop; GenerativeCore attached later via 7.4.3 helper |
| 7.1.3   | Add `NeuromodulatorState` dataclass           | `serotonin`, `dopamine`, `norepinephrine` estimation from valence/arousal/clarity/stress (Anokhin-inspired). In `services/autonomy-core/src/autonomy_core/types.py` (new) or `state_manager.py`.                                                                                                                                                                                                        | ✅ Dataclass with clip bounds [0,1], estimation logic matches coupling-arch                                                                               |
| 7.1.4   | Add `RhythmicState` & `AffordanceSpace` types | Port from `generative_types.py`: `RhythmicState` (phase, coherence, entrainment, horizon), `AffordanceVector`, `AffordanceSpace`, `MemoryLayer`, `FSState`, `CognitomeMap`, `GenerativeFS`, `OutcomeRecord`. In `services/autonomy-core/src/autonomy_core/generative_types.py`.                                                                                                                         | ✅ All types ported, pure functions, no coupling-arch imports                                                                                             |
| 7.1.5   | Unit tests for StateManager                   | Test `build_system_state` with mocked dependencies; verify all generative fields populated.                                                                                                                                                                                                                                                                                                             | ✅ ≥10 tests, 100% coverage on StateManager                                                                                                               |

---

### Epic 7.2: 11 Step Classes
**Priority:** 🔴 Critical | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/steps/*.py` (11 files)

| Task ID | Title                                   | Source                                     | Target                                                                | Acceptance Criteria                                                                                                                   |
|---------|-----------------------------------------|--------------------------------------------|-----------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------|
| 7.2.1   | `ScanStep`                              | `autonomous_v2/steps/scan_step.py`         | `services/autonomy-core/src/autonomy_core/steps/scan_step.py`         | ✅ Stress detection via `CouplingMonitor.stress_detector`; returns `StressSignal`                                                     |
| 7.2.2   | `MotiveStep` (Leading Motive Selection) | `autonomous_v2/steps/motive_step.py`       | `services/autonomy-core/src/autonomy_core/steps/motive_step.py`       | ✅ Wraps `MotiveHierarchy.select_leading`; returns `LeadingMotiveResult`                                                              |
| 7.2.3   | `PerceiveStep`                          | `autonomous_v2/steps/perceive_step.py`     | `services/autonomy-core/src/autonomy_core/steps/perceive_step.py`     | ✅ Calls `ApperceptionLayer.synthesize`; returns thought vector                                                                       |
| 7.2.4   | `PredictStep`                           | `autonomous_v2/steps/predict_step.py`      | `services/autonomy-core/src/autonomy_core/steps/predict_step.py`      | ✅ **Major port** — FS-horizon, affordance-based preventive plans, OutcomeLedger integration, Hindsight recall/retain. **~1,656 LOC** |
| 7.2.5   | `GoalStep`                              | `autonomous_v2/steps/goal_step.py`         | `services/autonomy-core/src/autonomy_core/steps/goal_step.py`         | ✅ Wraps `AutonomousGoalGenerator` + `GoalPursuitMonitor`; bankruptcy gate integration                                                |
| 7.2.6   | `PrioritizeStep`                        | `autonomous_v2/steps/prioritize_step.py`   | `services/autonomy-core/src/autonomy_core/steps/prioritize_step.py`   | ✅ Selects priority coupling from stress couplings + leading motive                                                                   |
| 7.2.7   | `RealityTestStep`                       | `autonomous_v2/steps/reality_test_step.py` | `services/autonomy-core/src/autonomy_core/steps/reality_test_step.py` | ✅ Wraps `RealityTest` (7-factor gate); returns `ViabilityResult`                                                                     |
| 7.2.8   | `ActivateStep`                          | `autonomous_v2/steps/activate_step.py`     | `services/autonomy-core/src/autonomy_core/steps/activate_step.py`     | ✅ Blend vector, G-minimization via ExpectedFreeEnergy, EffectGateway integration                                                     |
| 7.2.9   | `LearnStep`                             | `autonomous_v2/steps/learn_step.py`        | `services/autonomy-core/src/autonomy_core/steps/learn_step.py`        | ✅ Acceptor Comparator, MasteryDetector, SOUL update via `update_soul`                                                                |
| 7.2.10  | `DreamStep`                             | `autonomous_v2/steps/dream_step.py`        | `services/autonomy-core/src/autonomy_core/steps/dream_step.py`        | ✅ Records activation outcome; integrates with `identity` dream cycle                                                                 |
| 7.2.11  | `VoiceStep`                             | `autonomous_v2/steps/voice_step.py`        | `services/autonomy-core/src/autonomy_core/steps/voice_step.py`        | ✅ Bicameral spawning via `identity` service; stress-triggered (threshold specified)                                                  |
| 7.2.12  | `Steps __init__` + exports              | `autonomous_v2/steps/__init__.py`          | `services/autonomy-core/src/autonomy_core/steps/__init__.py`          | ✅ Clean exports, no circular imports                                                                                                 |
| 7.2.13  | Step class unit tests                   | —                                          | `services/autonomy-core/src/autonomy_core/tests/test_steps/`          | ✅ ≥5 tests per step (55+ total), mocked dependencies                                                                                 |

---

### Epic 7.3: TickPipeline Orchestration
**Priority:** 🔴 Critical | **Dependencies:** 7.2 | **Target:** `services/autonomy-core/src/autonomy_core/tick_pipeline.py`

| Task ID | Title                              | Description                                                                                                            | Acceptance Criteria                                                                                                     |
|---------|------------------------------------|------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------|
| 7.3.1   | Create `TickPipeline` class        | 11-step sequential execution with bankruptcy gate, stress metadata pass-through, async `execute_tick(stress, context)` | ✅ Executes all 11 steps in order; bankruptcy skips GOAL/PRIORITIZE/REALITY_TEST/ACTIVATE; returns final `StressSignal` |
| 7.3.2   | `ComponentRegistry` (DI container) | Simple dependency injection for step construction                                                                      | ✅ Register/get factories/instances; no hardcoded deps in pipeline                                                      |
| 7.3.3   | Integration test: full tick        | End-to-end tick with all 11 steps, mocked external services                                                            | ✅ 1 integration test, verifies step order, data flow, bankruptcy path                                                  |
| 7.3.4   | Performance baseline               | Measure tick latency (target: **≤ existing `autonomous_tick` p99 × 1.2**)                                              | ✅ Benchmark recorded in test output; baseline becomes gate for 7.11                                                    |

---

### Epic 7.4: GenerativeCore — 4-Phase FS Cycle
**Priority:** 🔴 Critical | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/generative_core.py`

| Task ID | Title                           | Description                                                                                                                                                   | Acceptance Criteria                                                                                                                       |
|---------|---------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------|
| 7.4.1   | Port `GenerativeCore` class     | 4 phases: GENERATE (affordance space from 3 memories) → ENTAIN (rhythm/coherence) → PROJECT (PredictStep with FS-horizon) → CONSOLIDATE (write to 3 memories) | ✅ Runs alongside TickPipeline; single FS PoC: `fs_inner_circle_connection` **with assertion that affordance_space.dominant.valence > 0** |
| 7.4.2   | Port `GenerativeMetrics`        | Cycles, predictions, affordances, preventive plans, consolidations, survival score                                                                            | ✅ Metrics exposed via `get_metrics()`                                                                                                    |
| 7.4.3   | `attach_generative_core` helper | Attaches to `AutonomousCore` (or `TickPipeline`), shares `coupling_monitor`, `motive_hierarchy`, Hindsight fns                                                | ✅ Can run in **sequential** mode with TickPipeline without race conditions; **parallel = follow-up phase**                               |
| 7.4.4   | OutcomeLedger integration       | Record cycle prediction at FS start (acceptor setpoint), validate at horizon via `record_measurement`                                                         | ✅ Deferred comparison works (M08/T7.5); horizon enforcement                                                                              |
| 7.4.5   | Unit tests for GenerativeCore   | Test 4-phase cycle, FS lifecycle, metrics, OutcomeLedger integration                                                                                          | ✅ ≥15 tests, covers bankruptcy detection, rhythm coherence                                                                               |

---

### Epic 7.5: Generative Types (RhythmicState, AffordanceSpace, CognitomeMap)
**Priority:** 🔴 Critical | **Dependencies:** 7.1.4 | **Target:** `services/autonomy-core/src/autonomy_core/generative_types.py`

| Task ID | Title                                  | Description                                                                                                            | Acceptance Criteria                                                                  |
|---------|----------------------------------------|------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| 7.5.1   | `RhythmicState`                        | Phase computed from **injected `now: float`** (pure function: `phase(now)`), coherence/entrainment, horizon modulation | ✅ `phase(now)` property pure; `effective_horizon_hours` varies with phase/coherence |
| 7.5.2   | `AffordanceVector` + `AffordanceSpace` | Action possibilities with valence/clarity/effort, net_value, viability filter, horizon projection                      | ✅ `net_value` formula; `project_horizon` decay; `get_dominant_affordance`           |
| 7.5.3   | `CognitomeMap`                         | Three memories (operons/funcors/holons) → affordance space via Hindsight recall; `store_episode` consolidation         | ✅ `integrate_memories` calls Hindsight 3×; `store_episode` writes 3 memories        |
| 7.5.4   | `GenerativeFS` + `OutcomeRecord`       | FS lifecycle (FORMING→ACTIVE→CONSOLIDATING→DISSOLVING), survival score, acceptor of results                            | ✅ `is_bankrupt` threshold; `complete_cycle` updates acceptor                        |
| 7.5.5   | Factory functions                      | `create_inner_circle_fs`, `create_combat_fs`, `create_learning_fs`                                                     | ✅ PoC FS configurations with correct horizons/intervals                             |
| 7.5.6   | Unit tests                             | All type methods, edge cases (empty memories, bankruptcy, horizon projection)                                          | ✅ ≥25 tests, 100% coverage on generative_types                                      |

---

### Epic 7.6: OutcomeLedger — Deferred Validation
**Priority:** 🔴 Critical | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/outcome_ledger.py`

| Task ID | Title                                                        | Description                                                                                                                                                                                                                     | Acceptance Criteria                                                                                         |
|---------|--------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------|
| 7.6.1   | `PredictedOutcome` / `MeasuredOutcome` / `OutcomeComparison` | Dataclasses for deferred comparison                                                                                                                                                                                             | ✅ Serialization, error properties                                                                          |
| 7.6.2   | `OutcomeLedger` class                                        | `record_prediction` (with horizon ≥0.5h enforcement), `record_measurement` (defers if before horizon), `process_due_validations`, error stats, horizon accuracy. **Takes `now_fn: Callable[[], float]` (default `time.time`)**. | ✅ **M08/T7.5**: comparison before horizon forbidden; deferred measurements stored; **fake-clock testable** |
| 7.6.3   | Deferred-measurement lifecycle                               | Expiry policy: measurements older than `2× horizon` without validation are dropped with warning. Max pending set size: **10,000 entries** (configurable).                                                                       | ✅ No memory leak under long horizons; cleanup tested                                                       |
| 7.6.4   | StateStore persistence                                       | Binary transitions storage in `~/.local/share/autonomy-core/outcome_ledger/` (one file per FS). Startup loads pending predictions.                                                                                              | ✅ Loads pending on startup; survives restart                                                               |
| 7.6.5   | Hindsight integration                                        | Log predictions and comparisons to Hindsight (Hermes plugin) via adapter. Tags: `prediction`, `comparison`, `acceptor_of_results`. **Specify adapter path in config**.                                                          | ✅ Hindsight plugin called via adapter; graceful degradation if unavailable                                 |
| 7.6.6   | Unit tests                                                   | Horizon enforcement, deferred measurement, expiry, stats, cleanup, fake clock                                                                                                                                                   | ✅ ≥15 tests, covers M08 violation rejection, expiry, clock injection                                       |

---

### Epic 7.7: ExpectedFreeEnergy — Extend Existing for ActivateStep
**Priority:** 🔴 Critical | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/expected_free_energy.py` (extend), `services/autonomy-core/src/autonomy_core/free_energy.py` (extend)

| Task ID | Title                           | Description                                                                                                                                                                                                                      | Acceptance Criteria                                                                                                                   |
|---------|---------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------|
| 7.7.1   | **Extend `ExpectedFreeEnergy`** | Existing module (36KB) implements G = risk + ambiguity, per-channel weights, horizon integration, config hooks. **Add**: affordance-candidate G-minimization for `ActivateStep` (blend vector generation over affordance space). | ✅ `ActivateStep` uses extended `ExpectedFreeEnergy` for coupling selection; existing EFE tests still pass                            |
| 7.7.2   | **Extend `FreeEnergyMetric`**   | Existing module implements variational FE (error²·precision - entropy). **Add**: integration with affordance evaluation if needed.                                                                                               | ✅ Used for model evaluation; existing tests pass                                                                                     |
| 7.7.3   | Integration with `ActivateStep` | Blend vector generation via G-minimization over affordance candidates                                                                                                                                                            | ✅ `ActivateStep` uses `ExpectedFreeEnergy` for coupling selection; **diff-based AC**: new method added, no existing behavior changed |

---

### Epic 7.8: NeuromodulatorState & Estimation
**Priority:** 🔴 Critical | **Dependencies:** 7.1.3 | **Target:** `services/autonomy-core/src/autonomy_core/neuromodulator.py`

| Task ID | Title                           | Description                                                                                                                                       | Acceptance Criteria                                          |
|---------|---------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------|
| 7.8.1   | `NeuromodulatorState` dataclass | `serotonin`, `dopamine`, `norepinephrine` in [0,1]                                                                                                | ✅ Already in 7.1.3; separate module for estimation logic    |
| 7.8.2   | Estimation function             | From valence/arousal/clarity/stress (Anokhin-inspired): serotonin ∝ clarity - stress, dopamine ∝ valence - 0.2×arousal, NE ∝ arousal + 0.5×stress | ✅ Pure function, clip bounds, matches coupling-arch exactly |
| 7.8.3   | Unit tests                      | Edge cases (high stress, negative valence, etc.)                                                                                                  | ✅ ≥10 tests                                                 |

---

### Epic 7.9: MasteryDetector — Adapter to Existing SelfEfficacyTracker
**Priority:** 🟠 High | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/mastery_adapter.py` (new thin adapter), `services/autonomy-core/src/autonomy_core/self_efficacy.py` (extend)

| Task ID | Title                                      | Description                                                                                                                                                                                                                                                                                              | Acceptance Criteria                                                               |
|---------|--------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| 7.9.1   | **Thin adapter for `SelfEfficacyTracker`** | Existing `self_efficacy.py` implements `SelfEfficacyTracker` with all four Bandura sources (`update_mastery`, `update_vicarious`, `update_verbal_persuasion`, `update_physiological`). **Do not create new tracker.** Create `mastery_adapter.py` so `LearnStep`/goal-evaluations call existing tracker. | ✅ LearnStep/goal-evals call existing tracker via adapter; 4 sources functional   |
| 7.9.2   | **Add decay wiring**                       | If missing, add self-efficacy decay per coupling (configurable half-life).                                                                                                                                                                                                                               | ✅ Decay implemented; coupling-specific efficacy modulates future goal generation |
| 7.9.3   | Integration with `LearnStep`               | Called on goal evaluations; feeds `SelfEfficacyTracker` via adapter                                                                                                                                                                                                                                      | ✅ Self-efficacy modulates future goal generation; existing tests pass            |
| 7.9.4   | Unit tests                                 | Adapter wiring, four sources, decay, coupling-specific efficacy                                                                                                                                                                                                                                          | ✅ ≥12 tests; **no duplicate tracker tests**                                      |

---

### Epic 7.10: ContractValidator & VoiceContract (Maat Governance) — Extend Existing
**Priority:** 🟠 High | **Dependencies:** 7.1 | **Target:** `services/autonomy-core/src/autonomy_core/governance/contract_validator.py` (extend), `services/autonomy-core/src/autonomy_core/governance/voice_contract.py` (new), `services/autonomy-core/src/autonomy_core/governance/` (existing: three_filter.py, sheckley1/2_filter.py, carroll_filter.py, maat.py, invariants.py)

| Task ID | Title                          | Description                                                                              | Acceptance Criteria                                                                               |
|---------|--------------------------------|------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------|
| 7.10.1  | **Add `VoiceContract`**        | Voice-specific contracts (ethical_A_O never weakened, tactical_A_W bounded) — new module | ✅ Enforced by existing governance engine (or `RewiringController` if ported — see 7.11)          |
| 7.10.2  | **Extend `ContractValidator`** | Startup validation extended to voice invariants; MaatIntegration for ethical reasoning   | ✅ Runs at service startup; blocks on invariant violation; **existing 3-filter tests still pass** |
| 7.10.3  | Integration with `ThreeFilter` | Contract invariants as Sheckley-2 constraints                                            | ✅ ThreeFilter checks contract invariants; **diff-based AC**                                      |
| 7.10.4  | Unit tests                     | VoiceContract validation, ethical floor, voice-specific rules                            | ✅ ≥15 tests; **no regression in existing governance tests**                                      |

---

### Epic 7.11: Integration into `autonomy_core/core.py`
**Priority:** 🔴 Critical | **Dependencies:** 7.3, 7.4, 7.6, 7.7, 7.8, 7.9, 7.10 | **Target:** `services/autonomy-core/src/autonomy_core/core.py`

| Task ID | Title                                           | Description                                                                                                                                                       | Acceptance Criteria                                                                                |
|---------|-------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|
| 7.11.1  | Replace `autonomous_tick()` with `TickPipeline` | Remove monolithic inline phases; construct `TickPipeline` via `ComponentRegistry`. **Migrate 33 call sites across 9 test files** (see `grep -r autonomous_tick`). | ✅ Old `autonomous_tick` removed; new tick calls `pipeline.execute_tick()`; all call sites updated |
| 7.11.2  | Attach `GenerativeCore`                         | Call `attach_generative_core` on startup; run `generative_core.tick()` in **sequential** mode (parallel = follow-up phase)                                        | ✅ Both loops run; GenerativeCore shares StateManager                                              |
| 7.11.3  | OutcomeLedger integration                       | `OutcomeLedger` singleton attached; `process_due_validations` called each tick                                                                                    | ✅ Deferred comparisons processed automatically                                                    |
| 7.11.4  | Config wiring                                   | Load all new configs (thresholds, generative, rhythmic)                                                                                                           | ✅ Single `AutonomyConfig` loads all YAMLs                                                         |
| 7.11.5  | Backward compatibility                          | Ensure existing cron/systemd timers still trigger tick                                                                                                            | ✅ `autonomy_core_wrapper.sh` unchanged; systemd timers work                                       |
| 7.11.6  | **Reconcile tick entrypoints**                  | `tick.py` and `phase4_tick.py` exist alongside `core.autonomous_tick()`. Designate **one canonical tick entrypoint**; deprecate/remove others.                    | ✅ Single tick entrypoint documented; old paths removed or redirected                              |
| 7.11.7  | **`rewiring_controller.py` decision**           | Referenced by 7.10.1 ("enforced by RewiringController"). Either port from coupling-arch or confirm enforcement lives in existing governance engine.               | ✅ Decision recorded; implementation matches                                                       |
| 7.11.8  | **`autonomous_v2/hooks.py` decision**           | 4.6KB unmigrated. Port or explicitly drop with rationale.                                                                                                         | ✅ Decision recorded with rationale                                                                |

---

### Epic 7.12: Tests & Validation Suite
**Priority:** 🟠 High | **Dependencies:** 7.1–7.11 | **Target:** `services/autonomy-core/src/autonomy_core/tests/`

| Task ID | Title                                      | Description                                                                                                                                                    | Acceptance Criteria                                                                 |
|---------|--------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------|
| 7.12.1  | Port `ValidationSuite` (7 test categories) | From `autonomous_v2/validation_suite.py`: tick pipeline, generative core, outcome ledger, neuromodulator, mastery, contracts, integration                      | ✅ All 7 categories pass                                                            |
| 7.12.2  | Integration tests: full autonomous loop    | End-to-end: stress → 11 steps → generative FS → outcome validation. **≥5 integration tests**.                                                                  | ✅ ≥5 integration tests pass                                                        |
| 7.12.3  | Regression tests                           | **Current autonomy-core suite (~3,100 tests)** still pass. **If 7.1.1 touches `eidos_shared` → extend gate to identity/apperception/predict-learn consumers**. | ✅ Zero regressions in autonomy-core; **cross-service gate if shared-type changed** |
| 7.12.4  | Performance benchmarks                     | Tick latency, memory, GenerativeCore cycle time. Target: **≤ existing `autonomous_tick` p99 × 1.2**                                                            | ✅ Benchmarks recorded, baseline gated                                              |
| 7.12.5  | Property-based tests                       | RhythmicState phase purity (`phase(now)`), AffordanceSpace projection monotonicity, OutcomeLedger horizon enforcement, FS determinism under fixed clock        | ✅ Hypothesis tests for core invariants                                             |
| 7.12.6  | **Contract tests for shared-type change**  | If 7.1.1 chooses Option A (extend eidos_shared), contract tests verifying all consumers (identity, apperception, predict-learn) accept new fields.             | ✅ Contract tests pass for all consumers                                            |
| 7.12.7  | **Fail-soft tests**                        | Hindsight/temporal-store unavailability mid-tick: step degrades gracefully (abort tick? log warning? return default?).                                         | ✅ Documented behavior; tests verify degradation path                               |
| 7.12.8  | **Startup contract-validation test**       | ContractValidator runs at startup, blocks on invariant violation.                                                                                              | ✅ Test verifies startup validation executes                                        |
| 7.12.9  | **Wrapper/timer backward-compat test**     | `autonomy_core_wrapper.sh` and systemd timers still trigger tick correctly.                                                                                    | ✅ Test verifies cron/timer integration                                             |

---

## 🔗 Dependency Graph

```mermaid
graph TD
    7.1[Epic 7.1: Foundation] --> 7.2[Epic 7.2: 11 Steps]
    7.1 --> 7.4[Epic 7.4: GenerativeCore]
    7.1 --> 7.5[Epic 7.5: Generative Types]
    7.1 --> 7.6[Epic 7.6: OutcomeLedger]
    7.1 --> 7.7[Epic 7.7: ExpectedFreeEnergy]
    7.1 --> 7.8[Epic 7.8: Neuromodulator]
    7.1 --> 7.9[Epic 7.9: MasteryAdapter]
    7.1 --> 7.10[Epic 7.10: Contracts]
    7.2 --> 7.3[Epic 7.3: TickPipeline]
    7.3 --> 7.11[Epic 7.11: Core Integration]
    7.4 --> 7.11
    7.5 --> 7.4
    7.6 --> 7.4
    7.6 --> 7.11
    7.7 --> 7.2.8[ActivateStep]
    7.8 --> 7.1.2[StateManager]
    7.9 --> 7.2.9[LearnStep]
    7.10 --> 7.2.1[ScanStep]
    7.10 --> 7.3[TickPipeline]
    7.11 --> 7.12[Epic 7.12: Tests]
```

**Fixed edges from critique:**
- 7.10 (Contracts) → 7.2.1 (ScanStep): **Contracts now in Week 2** (sprint adjusted)
- 7.7 (ExpectedFreeEnergy) → 7.2.8 (ActivateStep): **EFE now in Week 3** (sprint adjusted)
- 7.9 (MasteryAdapter) → 7.2.9 (LearnStep): **MasteryAdapter now in Week 3** (sprint adjusted)
- 7.11 depends on 7.7, 7.8, 7.9, 7.10 (added)

---

## 📅 Suggested Sprint Plan (7 Weeks — added hardening week)

| Week  | Epics                               | Focus                                                                                                                                                          |
|-------|-------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **1** | 7.1, 7.5.1–7.5.3                    | Foundation: SystemState extension **DECISION**, StateManager, RhythmicState, AffordanceSpace, CognitomeMap                                                     |
| **2** | 7.2.1–7.2.7, 7.5.4–7.5.6, **7.10**  | Core steps (Scan→RealityTest), GenerativeFS, types tests, **Contracts (7.10) for ScanStep dep**                                                                |
| **3** | 7.2.8–7.2.13, **7.7, 7.9**, 7.8     | Activate/Learn/Dream/Voice steps, **EFE (7.7) for ActivateStep**, **MasteryAdapter (7.9) for LearnStep**, Neuromodulator, Step tests                           |
| **4** | 7.3, 7.6                            | TickPipeline, OutcomeLedger (with clock injection, expiry, persistence)                                                                                        |
| **5** | **7.4**, 7.11.1–7.11.5              | **GenerativeCore 4-phase cycle** (sequential-only), Core integration (TickPipeline + GenerativeCore + OutcomeLedger)                                           |
| **6** | 7.11.6–7.11.8, 7.12.1–7.12.5        | Tick entrypoint reconciliation, rewiring_controller/hooks decisions, ValidationSuite port, integration tests, property tests, regression gate                  |
| **7** | 7.12.6–7.12.9, **Hardening/Buffer** | Contract tests (if 7.1.1=Option A), fail-soft tests, startup validation test, wrapper compat test, **buffer for spillover**, performance baseline finalization |

**Changes from critique:** Contracts/EFE/Mastery moved earlier to satisfy deps; PredictStep split across Weeks 2–3; Week 7 added as hardening buffer; sequential-only GenerativeCore in Week 5.

---

## 🎯 Definition of Done (Phase 7)

- [ ] All **11** step classes ported, tested, integrated
- [ ] `TickPipeline` executes **11** steps in sequence with bankruptcy gate
- [ ] `GenerativeCore` runs 4-phase FS cycle alongside TickPipeline (**sequential-only in Phase 7**)
- [ ] `StateManager` provides single-source `SystemState` with all generative fields
- [ ] `GenerativeCore` integrated with `TickPipeline` (sequential)
- [ ] `OutcomeLedger` records predictions and validates at horizon (M08/T7.5 enforced) with clock injection, expiry policy, max pending size
- [ ] `ExpectedFreeEnergy` minimizes G for action selection in `ActivateStep` (**extend existing, not port**)
- [ ] `NeuromodulatorState` estimates serotonin/dopamine/NE from system observations
- [ ] `MasteryAdapter` calls existing `SelfEfficacyTracker` across 4 sources (**adapter, not new tracker**)
- [ ] `ContractValidator` enforces Maat governance at startup + Sheckley-2 (**extend existing, VoiceContract added**)
- [ ] All validation tests pass (7 categories from `ValidationSuite`)
- [ ] Integration tests pass end-to-end (stress → 11 steps → generative FS → outcome)
- [ ] **Zero regressions** in autonomy-core existing test suite (**~3,100 tests**; cross-service if 7.1.1=Option A)
- [ ] Performance: tick latency **≤ existing `autonomous_tick` p99 × 1.2** (baseline gated)
- [ ] Single canonical tick entrypoint; `rewiring_controller.py` and `hooks.py` decisions resolved
- [ ] Contract tests, fail-soft tests, startup validation test, wrapper compat test all pass

---

## 🔍 Review Gates (Pixie + Honoka)

| Gate                           | Trigger                             | Reviewers                                   | Criteria                                                                                                                                                          |
|--------------------------------|-------------------------------------|---------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **G1: Foundation Review**      | 7.1 + 7.5.1–7.5.3 complete          | Pixie (vision/architecture), Honoka (rigor) | Types correct, StateManager single-source, no circular deps, **SystemState DECISION made**, **RhythmicState.phase(now) pure**                                     |
| **G2: Steps Review**           | 7.2.1–7.2.7 complete                | Pixie, Honoka                               | Step boundaries clean, data flow verified, bankruptcy gate works, **Contracts (7.10) integrated for ScanStep**                                                    |
| **G3: Pipeline Review**        | 7.3 + 7.2.8–7.2.13 complete         | Pixie, Honoka                               | 11-step order, async execution, stress metadata pass-through, **EFE (7.7) for ActivateStep, MasteryAdapter (7.9) for LearnStep**                                  |
| **G4: Generative Review**      | 7.4 + 7.5 + 7.6 complete            | Pixie, Honoka                               | 4-phase cycle, OutcomeLedger horizon enforcement + clock injection + expiry, 3-memory consolidation, **sequential-only verified**                                 |
| **G4.5: Sequential-Only Gate** | 7.4 sequential integration complete | Pixie, Honoka                               | **GenerativeCore runs sequentially with TickPipeline; no race conditions; parallel = follow-up phase**                                                            |
| **G5: Integration Review**     | 7.11 complete                       | Pixie, Honoka                               | Old tick removed, new pipeline + generative core run, configs wired, **tick entrypoint reconciled, rewiring_controller/hooks decisions resolved**                 |
| **G6: Validation Review**      | 7.12 complete                       | Pixie, Honoka                               | 7-category suite passes, integration tests pass, **regression gate clean (~3,100 + cross-service if shared-type)**, contract/fail-soft/startup/wrapper tests pass |
| **G7: Final Approval**         | All Done criteria met               | Pixie, Honoka, Captain                      | Phase 7 complete, production-ready                                                                                                                                |

**CONDITIONAL PASS tracking:** Each gate uses explicit CONDITIONAL PASS/FAIL with tracked action items (per Phase 6 t_da0fd436 practice). Reviewers = live profiles (`pixie`, `default` — **not `erika`**). Child cards carry pathspec-scoped commit convention to avoid file collisions.

---

## 📝 Notes for Implementation

### Migration Pattern Reminder
> **Cognitive Primitives → Embed into Eidos Services**
> - `autonomy_core/steps/*` — new step classes (cognitive primitives)
> - `autonomy_core/tick_pipeline.py` — orchestration (cognitive primitive)
> - `autonomy_core/generative_core.py` — FS runtime (cognitive primitive)
> - `autonomy_core/generative_types.py` — core types (cognitive primitive)
> - `autonomy_core/outcome_ledger.py` — deferred validation (cognitive primitive)
> - `autonomy_core/expected_free_energy.py` — **extend existing** for ActivateStep (cognitive primitive)
> - `autonomy_core/free_energy.py` — **extend existing** (cognitive primitive)
> - `autonomy_core/neuromodulator.py` — neuromod estimation (cognitive primitive)
> - `autonomy_core/mastery_adapter.py` — **thin adapter to existing SelfEfficacyTracker** (cognitive primitive)
> - `autonomy_core/governance/contract_validator.py` + `voice_contract.py` — **extend existing governance** (cognitive primitive)
> - **NO duplicate services** — all embedded into `autonomy-core` runtime
> - **NO duplicate trackers** — extend `self_efficacy.py`, `expected_free_energy.py`, `governance/`

### Key Coupling-Architecture Files to Port
| Source                                                     | Target                                                               | Notes                                                                                     |
|------------------------------------------------------------|----------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| `autonomous_v2/steps/*.py` (11 files)                      | `services/autonomy-core/src/autonomy_core/steps/*.py`                | Direct port, adapt imports                                                                |
| `autonomous_v2/core/state_manager.py`                      | `services/autonomy-core/src/autonomy_core/state_manager.py`          | Extend with eidos deps; **RhythmicStateProvider interface, not GenerativeCore**           |
| `autonomous_v2/core/generative_core.py`                    | `services/autonomy-core/src/autonomy_core/generative_core.py`        | Direct port; **sequential-only Phase 7**                                                  |
| `generative_types.py`                                      | `services/autonomy-core/src/autonomy_core/generative_types.py`       | Direct port; **RhythmicState.phase(now) pure**                                            |
| `outcome_ledger.py`                                        | `services/autonomy-core/src/autonomy_core/outcome_ledger.py`         | Direct port; **add now_fn, expiry, max pending, concrete persistence, Hindsight adapter** |
| `expected_free_energy.py` (root)                           | `services/autonomy-core/src/autonomy_core/expected_free_energy.py`   | **Extend existing 36KB module** — add affordance G-minimization                           |
| `free_energy.py` (root)                                    | `services/autonomy-core/src/autonomy_core/free_energy.py`            | **Extend existing**                                                                       |
| `neuromodulator.py` (create)                               | `services/autonomy-core/src/autonomy_core/neuromodulator.py`         | Extract from state_manager                                                                |
| `mastery_detector.py` (in autonomous_v2/steps)             | `services/autonomy-core/src/autonomy_core/mastery_adapter.py`        | **Adapter to existing self_efficacy.py**                                                  |
| `contract_validator.py` + `voice_contract.py` (governance) | `services/autonomy-core/src/autonomy_core/governance/`               | **Extend existing governance**                                                            |
| `autonomous_v2/validation_suite.py`                        | `services/autonomy-core/src/autonomy_core/tests/validation_suite.py` | Port 7 test categories                                                                    |
| `autonomous_v2/hooks.py` (4.6KB)                           | **DECISION**                                                         | Port or drop with rationale (see 7.11.8)                                                  |
| `rewiring_controller.py` (if exists)                       | **DECISION**                                                         | Port or confirm governance engine handles (see 7.11.7)                                    |

### Integration Points with Existing Eidos Services
| Service                        | Integration                                                                                                                                                                |
|--------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `autonomy-core`                | **Primary target** — all new modules embed here                                                                                                                            |
| `identity`                     | `DreamStep` → `identity/dream.py`; `VoiceStep` → `identity/bicameral.py`; `VoiceContract` → `identity/voice_contract.py`                                                   |
| `predict-learn`                | `PredictStep` uses `ForwardModel` from predict-learn; `ExpectedFreeEnergy` uses precision from predict-learn                                                               |
| `apperception`                 | `PerceiveStep` calls `ApperceptionLayer.synthesize`                                                                                                                        |
| `prers-service`                | `PredictStep` + `RealityTestStep` use PRERS profiles; `OutcomeLedger` comparisons feed PRERS                                                                               |
| `temporal-store` / `hindsight` | `PredictStep`, `GenerativeCore` (GENERATE/CONSOLIDATE), `OutcomeLedger` all use Hindsight recall/retain **via Hermes plugin adapter**; graceful degradation if unavailable |

---

## 🚨 Risks & Mitigations (Updated)

| Risk                                            | Likelihood     | Impact   | Mitigation                                                                                                          |
|-------------------------------------------------|----------------|----------|---------------------------------------------------------------------------------------------------------------------|
| PredictStep complexity (~1,656 LOC)             | High           | High     | Port incrementally; test each sub-component (horizon, affordance plans, preventive plans, OutcomeLedger) separately |
| GenerativeCore + TickPipeline race conditions   | **Eliminated** | —        | **Phase 7 = sequential only**; shared StateManager; parallel = follow-up phase                                      |
| OutcomeLedger horizon enforcement (M08)         | Medium         | High     | Unit test horizon violation rejection; fake-clock integration test; expiry policy + max pending                     |
| Regression in **~3,100** existing tests         | Medium         | Critical | Run full test suite after each epic; gate G6 requires zero regressions; **cross-service gate if 7.1.1=Option A**    |
| Config explosion (new YAMLs)                    | Medium         | Medium   | Single `AutonomyConfig` loads all; validate at startup via `ContractValidator`                                      |
| Circular imports (steps ↔ core ↔ types)         | Medium         | Medium   | Strict layering: types → steps → pipeline → core; use `ComponentRegistry` for DI                                    |
| **Hindsight plugin unavailable mid-tick**       | Medium         | High     | Fail-soft tests (7.12.7); documented degradation path per step                                                      |
| **`autonomous_tick` call sites (33×, 9 files)** | High           | High     | Systematic migration in 7.11.1; grep + replace all callers                                                          |
| **SystemState extension strategy (7.1.1)**      | High           | High     | **DECISION before 7.1.2**; if Option A → contract tests + cross-service regression                                  |

---

## ✅ Next Actions

1. **Captain approval** of this revised plan (Revision 1)
2. **Resolve 7.1.1 DECISION** (SystemState extension strategy) — must complete before 7.1.2
3. **Create Kanban child tasks** for each Epic (7.1–7.12) with **live assignees** (`pixie`, `default`)
4. **Set up CI** for Autonomous V2 validation (new test suite)
5. **Start Epic 7.1** — Foundation types + StateManager (after DECISION)

---

*Plan authored by Erika (Chiba Erika) — 2026-12-18*  
*Revision 1: Post Pixie (comment 173) + Honoka (comment 174) critiques — CONDITIONAL PASS addressed*  
*Ready for Captain approval*