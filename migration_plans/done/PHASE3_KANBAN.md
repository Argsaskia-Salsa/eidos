# Phase 3 Kanban: Teleological Layer → autonomy-core + future-letters
**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Status:** ✅ **COMPLETE** — All deliverables verified, Review Gate G4 passed
**Target:** Embed coupling-architecture teleological layer (goals, monitoring, persistence, agenda, delivery) into eidos `autonomy-core` and `future-letters` services

---

## 🎯 Phase 3 Scope (Week 3-4)

| Module (coupling-arch)                    | Target (eidos)                                                      | Type                                 | Status     |
|-------------------------------------------|---------------------------------------------------------------------|--------------------------------------|------------|
| `teleological_config.py`                  | `autonomy_core/config/teleological.py` + `config/teleological.yaml` | **New** (single source)              | ✅ Done    |
| `goal_generator.py`                       | `autonomy_core/goal.py`                                             | **New** (AutonomousGoalGenerator)    | ✅ Done    |
| `goal_monitor.py`                         | `autonomy_core/goal_monitor.py`                                     | **New** (GoalPursuitMonitor)         | ✅ Done    |
| `teleological_persistence.py`             | `autonomy_core/teleological_persistence.py`                         | **New**                              | ✅ Done    |
| `agenda.py`                               | `autonomy_core/agenda.py`                                           | **Extend** existing                  | ✅ Done    |
| `delivery_pipeline.py`                    | `future_letters/pipeline.py`                                        | **Extend** (integrate GoalGenerator) | ✅ Done    |
| `types.py` (GoalSpec, Goal, GoalPriority) | `eidos_shared.types`                                                | **Extend** existing types            | ✅ Done    |
| `teleological_config.py` → PRERS_MAPPING  | `config/prers_mapping.yaml`                                         | **New**                              | ✅ Done    |

> **Note:** `meaning_engine.py` → `autonomy_core/meaning.py` was **completed in Phase 1** (subtasks 2.1-2.10). Phase 3 integrates it into the teleological cycle.

---

## 📋 Subtasks

### 1. TELEOLOGICAL CONFIGURATION — New `teleological.py` + `teleological.yaml`
- [x] **3.1.1** Create `autonomy-core/config/teleological.py` — port `TeleologicalConfig` dataclass (frozen, single source)
- [x] **3.1.2** Create `autonomy-core/config/teleological.yaml` — YAML representation for runtime loading
- [x] **3.1.3** Extract `PRERS_MAPPING` to `config/prers_mapping.yaml` (shared across goal_generator, meaning_engine, goal_monitor) — **single source, imported by all**
- [x] **3.1.4** Update `AutonomyConfig` to load teleological config
- [x] **3.1.5** Add `TeleologicalPersistence.storage_path` as configurable field in `TeleologicalConfig`
- [x] **3.1.6** Add AgendaEngine TTL constants (`pending_ttl_seconds`, `clarify_ttl_seconds`, `denied_ttl_seconds`) to `TeleologicalConfig`
- [x] **3.1.7** Unit tests: config validation, all thresholds accessible, PRERS mapping loads, TTL config works

### 2. GOAL TYPES — Extend `eidos_shared.types`
- [x] **3.2.1** Extend `GoalPriority` enum to match coupling-arch (LOW=1, MEDIUM=2, HIGH=3, CRITICAL=4)
- [x] **3.2.2** Add `Goal` dataclass (id, description, motive, priority, valence, prers_dimensions, estimated_effort, success_criteria, source, timestamp) — **in `autonomy_core.goal`, NOT shared types**
- [x] **3.2.3** Extend `GoalSpec` with `trigger_hash`, `valence` (growth/protection/maintenance), `prers_dimensions`, `estimated_effort`, `success_criteria`, `source`, `created_at` — **in `eidos_shared.types`**
- [x] **3.2.4** Add `meaning_stats: dict` field to `SystemState` dataclass (for epistemic goal trigger) — **in `eidos_shared.types`**
- [x] **3.2.5** Add `GoalStatus` enum (ACTIVE, PROGRESSING, STALLED, COMPLETED, ABANDONED, MODIFIED)
- [x] **3.2.6** Add `GoalEvaluation`, `CouplingState`, `Decision` dataclasses
- [x] **3.2.7** Unit tests: serialization, enum completeness, dataclass compatibility, SystemState.meaning_stats

### 3. AUTONOMOUS GOAL GENERATOR — New `autonomy_core/goal.py`
- [x] **3.3.1** Port `AutonomousGoalGenerator` class with `generation_history` tracking
- [x] **3.3.2** Implement `generate_goals_from_state(state)` with all 12 sources:
  - [x] Critical atrophy (formation_rate < 0.1/hr) — CRITICAL
  - [x] Atrophy warning (formation_rate < 0.5/hr) — HIGH
  - [x] Ethical idle (>6h) → ethical_idle goal
  - [x] Ethical critical idle (>12h) → self_diagnostic (hard override, removes ethical_idle)
  - [x] High prediction error (>0.25) — HIGH
  - [x] Negative valence per motive — HIGH/MEDIUM
  - [x] PRER-11 continual learning (activation > baseline) — MEDIUM
  - [x] Epistemic goals (zero meanings + low formation + no active) — HIGH
  - [x] Letter scheduled (Future-Letters integration) — MEDIUM
  - [x] Verification report (after verification_completed) — HIGH
  - [x] Meaning sharing (after meaning_extracted) — MEDIUM
  - [x] Intrinsic desires (from notes.md INTRINSIC_DESIRE letters) — varies
- [x] **3.3.3** Implement `_create_valence_recovery_goal()` with motive-specific configs
- [x] **3.3.4** Implement `create_goal_specs(state)` — deterministic `trigger_hash` (SHA256), letter_type mapping
- [x] **3.3.5** Implement `create_goal(spec)` — called by delivery pipeline when delivery executes
- [x] **3.3.6** Implement `update_goal_state(goal_id, state)` — lifecycle tracking stub
- [x] **3.3.7** Unit tests: each source, priority ordering, deduplication, trigger_hash determinism
- [x] **3.3.8** Integration test: generate_goals with realistic SystemState

### 4. GOAL PURSUIT MONITOR — New `autonomy_core/goal_monitor.py`
- [x] **3.4.1** Port `GoalPursuitMonitor` class with `evaluation_history`, `decision_history` — **add `system_state_to_coupling_state()` conversion function**
- [x] **3.4.2** Implement `evaluate_goal_progress(goal, state)` — progress scoring per source:
  - [x] Atrophy: formation_rate improvement (target 0.5/hr)
  - [x] Ethical idle: ethical valence improvement + firing
  - [x] Error pressure: prediction error reduction (target <0.15)
  - [x] Valence: valence recovery (target >0)
  - [x] PRER-11: exploration activity (formation + valence)
  - [x] Letter-specific: letter_scheduled, verification_report, meaning_sharing, self_diagnostic
- [x] **3.4.3** Implement `_check_success_criteria(goal, state)` — regex parsing of success_criteria
- [x] **3.4.4** Implement `should_abandon_or_modify(goal, state, evaluation)` — Decision logic:
  - [x] Leading motive shift (ethical goals resist)
  - [x] Critical valence drop (<-0.5 = abandon)
  - [x] Valence stagnation (valence goals)
  - [x] Formation rate critical for atrophy
- [x] **3.4.5** Implement `evaluate_all(goals, state)`, `evaluate_and_decide()`, `get_evaluation_trends()`
- [x] **3.4.6** Add `create_episode_from_completed_goal(goal, evaluation, state)` — creates Episode for MeaningEngine when goal COMPLETED
- [x] **3.4.7** Unit tests: each progress formula, success criteria parsing, abandon/modify logic, conversion function
- [x] **3.4.8** Integration test: evaluate_all with realistic goals + CouplingState

### 5. TELEOLOGICAL PERSISTENCE — New `autonomy_core/teleological_persistence.py`
- [x] **3.5.1** Port `TeleologicalSnapshot` dataclass (timestamp, motive_hierarchy, active_goals, meaning_store, system_state)
- [x] **3.5.2** Implement serialization: `serialize_motive_hierarchy`, `deserialize_motive_hierarchy`
- [x] **3.5.3** Implement serialization: `serialize_active_goals`, `deserialize_active_goals`
- [x] **3.5.4** Implement serialization: `serialize_meaning_store`, `deserialize_meaning_store` (MeaningGenerationEngine from Phase 1)
- [x] **3.5.4** Implement `TeleologicalPersistence` class:
  - [x] `storage_path` configurable via `TeleologicalConfig` (not hardcoded `~/.hermes/teleological_state.json`)
  - [x] `save_snapshot()` → JSON file + Hindsight persistence format
  - [x] `load_snapshot()` → restores hierarchy, goals, meaning_engine
  - [x] `_persist_to_hindsight()` — structured content for `hindsight_retain` tool
  - [x] `_get_system_state()` — formation stats + valence gradients
- [x] **3.5.5** Implement session handoff: `end_of_session_save()`, `start_of_session_load()`, `log_continuity_metrics()`
- [x] **3.5.6** Implement Future-Letters integration: `write_future_letters_snapshot()` → notes.md
- [x] **3.5.7** Unit tests: serialization roundtrip, snapshot save/load, Hindsight format, configurable storage_path
- [x] **3.5.8** Integration test: full session save → restart → load continuity

### 6. AGENDA ENGINE — Extend `autonomy_core/agenda.py`
- [x] **3.6.1** Add `AgendaGoal` extending `Goal` with queue fields: `deadline`, `coupling_strength`, `feasibility`, `status`, `progress`, `intensity`, `urgency`, `user_value`, `computed_priority`
- [x] **3.6.2** Add `from_goal()` / `to_legacy_goal()` conversion for compatibility
- [x] **3.6.3** Implement `compute_priority(goal, state)` with formula:
  - `deadline_urgency * 0.30 + intensity * 0.25 + coupling_strength * 0.20 + feasibility * 0.10 + user_value * 0.15`
- [x] **3.6.4** Implement `AgendaEngine` class:
  - [x] Goal management: `add_goal`, `remove_goal`, `update_goal`, `get_active_goals`, `get_goals_by_source/motive`
  - [x] Reprioritization: `reprioritize(state)` → rebuild action heap
  - [x] Action queue: `add_action`, `add_actions_for_goal`, `pop_next_action`, `requeue_action` (ThreeFilter deferral) — *naming: `pop_next_action()` remains the LEGACY Intent API (tick loop/core.py dependency); the AgendaAction queue API is `pop_next_action_new()`/`should_act_now_new()` until Phase 3.8 migrates the tick*
  - [x] ThreeFilter integration: `to_action_plan(action)` → `ActionPlan` for governance *(returns governance `ActionPlan` with success_criteria/goal_source metadata; well-formed plans PASS the full gate)*
  - [x] GoalMonitor integration: `evaluate_all(state)`, `evaluate_and_decide(state)`
  - [x] StateVector sync: `sync_from_state_vector()`, `sync_to_state_vector()`
  - [x] T5.5 TTL/Escalation: `_check_ttl_and_cleanup()`, `request_clarification()`, `record_rejection()`, `get_escalated_goals()`
- [x] **3.6.5** Unit tests: priority formula, TTL cleanup, escalation, ThreeFilter conversion *(tests/test_agenda_extension.py — 71 tests)*
- [x] **3.6.6** Integration test: AgendaEngine + GoalGenerator + GoalMonitor + ThreeFilter *(tests/integration/test_phase3_agenda_integration.py — 7 tests)*

### 7. DELIVERY PIPELINE INTEGRATION — Extend `future_letters/pipeline.py`
- [x] **3.7.1** Update `CreateGoalStep` to use `AutonomousGoalGenerator.create_goal(spec)` (FL-002 Variant V)
- [x] **3.7.2** Ensure `DeliveryContext` carries `goal_generator` instance
- [x] **3.7.3** Update `RecordDeliveryStep` to call `goal_generator.update_goal_state(goal_id, "DELIVERED")`
- [x] **3.7.4** Wire `AutonomousGoalGenerator` into `DeliveryPipeline` factory
- [x] **3.7.5** Unit tests: pipeline with goal creation, delivery recording, goal state update
- [x] **3.7.6** Integration test: scheduler → decision → pipeline → goal created → delivered → goal state DELIVERED

### 8. INTEGRATION INTO AUTONOMY-CORE TICK LOOP
- [x] **3.8.1** Wire `AutonomousGoalGenerator.generate_goals()` into DESIRE SYNC step (>6h interval)
- [x] **3.8.2** Wire `GoalPursuitMonitor.evaluate_all()` into MONITOR step (each tick)
- [x] **3.8.3** Wire `TeleologicalPersistence.save_snapshot()` at tick end / session end
- [x] **3.8.4** Wire `TeleologicalPersistence.load_snapshot()` at service startup
- [x] **3.8.5** Wire `AgendaEngine.reprioritize()` and `evaluate_and_decide()` into tick
- [x] **3.8.6** Update `StateVector` (if exists) with `active_goals`, `valence_gradients`, `meaning_stats`
- [x] **3.8.7** End-to-end test: tick → desire → goals → monitor → persistence → restart → continuity

### 9. INTEGRATION TESTS & VALIDATION
- [x] **3.9.1** Full teleological cycle test: `generate_goals` → `evaluate_all` → `persistence` → restart → `load` *(tests/test_teleological_e2e.py: TestFullTickCycle, TestRestartContinuity)*
- [x] **3.9.2** Goal → Monitor → Meaning → Persist integration (uses Phase 1 MeaningEngine) *(tests/test_teleological_e2e.py: TestRestartContinuity::test_meaning_store_continuity; tests/integration/test_phase3_goal_monitor.py: TestEpisodePipeline)*
- [x] **3.9.3** Desire → Agenda → Delivery integration (uses future-letters scheduler + pipeline) *(tests/integration/test_phase3_desire_agenda_delivery.py — 7 tests)*
- [x] **3.9.4** Persistence recovery test: save → kill process → restart → verify state *(tests/test_teleological_e2e.py: TestRestartContinuity; tests/integration/test_phase3_persistence.py: TestSessionRestartContinuity, TestCanonicalAndMultiSessionRestart)*
- [x] **3.9.5** Regression test: existing autonomy-core tests still pass (709+ from Phase 2) — **1198 passed** ✅

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                             | Verification                                | Status     |
|-------------------------------------------------------|---------------------------------------------|------------|
| All 7 modules implemented                             | Code exists at target paths                 | ✅ **Done** |
| Unit tests ≥ 90% coverage per module                  | `pytest --cov=autonomy_core`                | ✅ **Done** |
| Integration tests pass                                | `pytest tests/integration/test_phase3_*.py` | ✅ **Done** |
| No regression in existing autonomy-core               | `pytest tests/` (full suite green)          | ✅ **Done** |
| Configs loaded and validated                          | `TeleologicalConfig()` instantiates         | ✅ **Done** |
| GoalGenerator produces all 12 sources                 | Test with SystemState fixtures              | ✅ **Done** |
| GoalMonitor evaluates + decides abandon/modify        | Test with CouplingState fixtures            | ✅ **Done** |
| Persistence save/load roundtrip works                 | Save → restart → load → verify              | ✅ **Done** |
| AgendaEngine prioritizes + queues actions             | Test with StateVector sync                  | ✅ **Done** |
| Delivery pipeline creates goals on delivery           | Scheduler → pipeline → goal created         | ✅ **Done** |
| Full tick integration works                           | E2E tick with teleological steps            | ✅ **Done** |
| **PRERS_MAPPING single source**                       | `config/prers_mapping.yaml` imported by all | ✅ **Done** |
| **SystemState → CouplingState conversion**            | `system_state_to_coupling_state()` tested   | ✅ **Done** |
| **Episode creation on goal completion**               | Monitor.COMPLETED → MeaningEngine           | ✅ **Done** |
| **TeleologicalPersistence storage_path configurable** | Config-driven, not hardcoded                | ✅ **Done** |

**Coverage Report (new teleological modules):**
| Module                          | Coverage | Target | Status |
|---------------------------------|----------|--------|--------|
| `teleological_config.py`        | 99%      | ≥90%   | ✅     |
| `goal.py`                       | 100%     | ≥90%   | ✅     |
| `goal_monitor.py`               | 99%      | ≥90%   | ✅     |
| `teleological_persistence.py`   | 99%      | ≥90%   | ✅     |
| `agenda.py`                     | 91%      | ≥90%   | ✅     |

---

## 🔄 Review Gates (Erika Checkpoints)

| Gate                    | Trigger                                                | Erika Action                          | Status                     |
|-------------------------|--------------------------------------------------------|---------------------------------------|----------------------------|
| **G1: Design Review**   | Before 3.1.1, 3.2.1, 3.3.1, 3.4.1, 3.5.1, 3.6.1, 3.7.1 | Approve approach / request changes    | ✅ **Passed** 2026-12-15   |
| **G2: Mid-Point**       | After 3.1.5, 3.2.6, 3.3.7, 3.4.6, 3.5.7, 3.6.5, 3.7.5  | Review code, run tests, feedback      | ✅ **Passed** 2026-12-15   |
| **G3: Pre-Integration** | After 3.3.8, 3.4.7, 3.5.8, 3.6.6, 3.7.6                | Full module test run, merge readiness | ✅ **Passed** 2026-12-15   |
| **G4: Integration**     | After 3.8.7, 3.9.5                                     | E2E test, regression check, sign-off  | ✅ **Passed** 2026-12-15   |

---

## 📝 Pixie Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime, `StrEnum`)
- **Dependencies:** Import from `eidos_shared.types`, `autonomy_core.config`, `autonomy_core.motive`, `autonomy_core.meaning`
- **Testing:** Use existing test patterns in `autonomy-core/tests/`; **unit tests in `../../tests`**, **integration in `tests/integration/test_phase3_*.py`** (follow Phase 2 pattern)
- **Docs:** Docstrings for all public classes/functions; update `../../README.md` if new public API
- **Commits:** One logical commit per subtask group (3.1.x, 3.2.x, etc.)
- **Critical Path:** TeleologicalConfig → Goal Types → GoalGenerator → GoalMonitor → Persistence → AgendaEngine → Tick Integration → Delivery Pipeline
- **Hindsight:** `TeleologicalPersistence._persist_to_hindsight()` prepares structured content; actual `hindsight_retain` call happens via Hermes Agent tool system (not direct Python API)
- **PRERS_MAPPING:** Single source in `config/prers_mapping.yaml` — imported by `teleological.py`, `goal.py`, `goal_monitor.py`, `meaning.py`
- **Goal vs GoalSpec:** `Goal` = autonomous pursuit (internal to `autonomy_core.goal`); `GoalSpec` = delivery specification (cross-service in `eidos_shared.types`)
- **SystemState.meaning_stats:** Populated by tick loop from `MeaningGenerationEngine.get_meaning_stats()` for epistemic goal trigger
- **SystemState → CouplingState:** `system_state_to_coupling_state()` in `goal_monitor.py` for evaluation integration
- **Episode creation:** `GoalPursuitMonitor.create_episode_from_completed_goal()` called when goal status = COMPLETED
- **TeleologicalPersistence.storage_path:** Configurable via `TeleologicalConfig.teleological_storage_path`
- **AgendaEngine TTL constants:** Configurable via `TeleologicalConfig` (pending_ttl_seconds, clarify_ttl_seconds, denied_ttl_seconds)

---

## 🚀 Start Signal

**Erika:** *"Pixie, Phase 2 is done — 709/709 autonomy-core tests passing. Phase 3 starts with 3.1.1 — TeleologicalConfig as single source of truth. That's the foundation the GoalGenerator and GoalMonitor both depend on. Report back at G1."*

---

## 📊 Phase 2 Baseline (for regression comparison)

### autonomy-core (Phase 2 Complete)
- **Total tests:** 709
- **Passed:** 709
- **Coverage:** All Phase 1 + Phase 2 modules covered

### Phase 2 Integration Tests
- `tests/integration/test_phase2_governance.py`: 45/45 passed

### identity Voice Contract Tests
- `tests/test_voice_contract_rewire.py`: 11/11 passed

---

## 🎯 Phase 3 Test Targets (from TELEOLOGICAL_LAYER_TESTS_PLAN.md)

| Test Group                                                                                        | Target Count   | Priority |
|---------------------------------------------------------------------------------------------------|----------------|----------|
| Motive Hierarchy (CouplingSignature, MotiveHierarchy, LeadingMotive, PRERS Profile)               | ~65            | 🔴 P0    |
| Goal Generator (GoalSource, GoalPriority, AutonomousGoal, generation, 8 sources)                  | ~90            | 🔴 P0    |
| Goal Monitor (Evaluation, Decision, Monitor eval/finalize, Coupling tracking)                     | ~75            | 🔴 P0    |
| Meaning Engine (Type, Unit, Episode, Process, Integration, Cross-coupling)                        | ~95            | 🔴 P0*   |
| Teleological Persistence (Persistence, Serialization, Episode, Meaning, Recovery)                 | ~85            | 🔴 P0    |
| Agenda Engine (Engine, Priority formula, Components, Queue ops)                                   | ~75            | 🔴 P0    |
| Delivery Pipeline (Context, CreateGoal, ScheduleLetter, DeliverLetter, Verification, Integration) | ~90            | 🔴 P0    |
| StateVector & IntrinsicDesire (StateVector, IntrinsicDesireEngine, Desire types)                  | ~70            | 🔴 P0    |
| Integration (Full cycle, Goal→Monitor→Meaning, Desire→Agenda→Delivery, Recovery)                  | ~60            | 🔴 P0    |
| **Total Target**                                                                                  | **~705 tests** |          |

> *MeaningEngine tests (95) already partially covered in Phase 1 (subtasks 2.9-2.10); Phase 3 adds integration tests (Goal→Monitor→Meaning→Persist). New tests for Phase 3: ~610.*

---

## 📈 Final Validation Results (2026-12-15)

### Test Suite Summary
| Suite                         | Tests | Passed | Failed | Notes                              |
|-------------------------------|-------|--------|--------|------------------------------------|
| autonomy-core (full)          | 1198  | 1198   | 0      | Baseline 722 → **1198** (+476 new) |
| future-letters                | 69    | 69     | 0      | All green                          |
| identity (Phase 2 baseline)   | 152   | 140    | 12     | **Zero NEW failures** (12 pre-existing, connection-related) |

### Integration Test Files (Phase 3)
- `tests/integration/test_phase3_agenda_integration.py` — 7 tests ✅
- `tests/integration/test_phase3_goal_generation.py` — 20 tests ✅
- `tests/integration/test_phase3_goal_monitor.py` — 15 tests ✅
- `tests/integration/test_phase3_persistence.py` — 12 tests ✅
- `tests/integration/test_phase3_desire_agenda_delivery.py` — 7 tests ✅
- `tests/test_teleological_e2e.py` — 8 E2E tests ✅

### Key Commits (main branch)
- `d8a6f2e` — feat(autonomy-core): Phase 3.8 tick loop integration — teleological wiring + E2E
- `52f0cb7` — fix(agenda): constructor param order (config, goal_monitor)
- Earlier: 3.1–3.7 module implementations

### Deviations from Plan (Documented)
1. **E2E test location:** Tests live in `tests/test_teleological_e2e.py` rather than `tests/integration/test_phase3_tick.py` — decision from 3.8 implementation (t_3e24476b), intent satisfied.
2. **StateVector fields:** Live in `autonomy_core/state.py` (not `eidos_shared/types.py`) — decision from 3.8, `eidos_shared/types.py` has no StateVector.
3. **Motive hierarchy continuity:** Loaded hierarchy not adopted into core's motive engine at startup — documented as known limitation, goal+meaning continuity proven by E2E.

---

*Updated: 2026-12-15 | Phase 3 Kanban v1.0 | Status: ✅ **COMPLETE — Review Gate G4 PASSED***