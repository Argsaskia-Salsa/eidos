# Phase 3 Tests Plan: Teleological Layer Migration (Goals, Desires, Meaning, Delivery)

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/tests/`, `/home/erika/projects/eidos/services/predict-learn/tests/`  
**Related Migration Plan:** `TELEOLOGICAL_LAYER_MIGRATION_PLAN.md`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Source Tests (Teleological Layer)

| Test File                          | Tests | Covers                  | Target Service |
|------------------------------------|-------|-------------------------|----------------|
| `test_goal_generator.py`           | ~40   | AutonomousGoalGenerator | autonomy-core  |
| `test_goal_monitor.py`             | ~35   | GoalMonitor             | autonomy-core  |
| `test_meaning_engine.py`           | ~40   | MeaningEngine           | autonomy-core  |
| `test_teleological_persistence.py` | ~45   | TeleologicalPersistence | autonomy-core  |
| `test_motive_hierarchy.py`         | ~45   | MotiveHierarchy         | autonomy-core  |
| `test_agenda.py`                   | ~50   | AgendaEngine            | autonomy-core  |
| `test_delivery_pipeline.py`        | ~40   | Delivery Pipeline       | autonomy-core  |
| `test_autonomy.py`                 | ~55   | Autonomy integration    | autonomy-core  |
| `test_state_vector.py`             | ~30   | StateVector             | autonomy-core  |
| `test_desire.py`                   | ~25   | IntrinsicDesireEngine   | autonomy-core  |

**Total: ~400 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File        | Covers                | Action                      |
|------------------|-----------------------|-----------------------------|
| `test_agenda.py` | AgendaEngine          | Extend with GoalGenerator   |
| `test_desire.py` | IntrinsicDesireEngine | Extend with MotiveHierarchy |
| `test_core.py`   | AutonomousCore        | Extend                      |
| `test_state.py`  | StateVector           | Extend                      |

---

## 🎯 Phase 3 Test Plan

### 3.1 — Motive Hierarchy Tests

| Component                     | Source Tests               | Target File                                     | Test Count | Priority |
|-------------------------------|----------------------------|-------------------------------------------------|------------|----------|
| **CouplingSignature**         | `test_motive_hierarchy.py` | `tests/teleological/test_coupling_signature.py` | 15         | 🔴 P0    |
| **MotiveHierarchy**           | `test_motive_hierarchy.py` | `tests/teleological/test_motive_hierarchy.py`   | 25         | 🔴 P0    |
| **LeadingMotiveResult**       | `test_motive_hierarchy.py` | `tests/teleological/test_leading_motive.py`     | 15         | 🔴 P0    |
| **PRERS Profile Integration** | `test_motive_hierarchy.py` | `tests/teleological/test_prers_profile.py`      | 10         | 🔴 P0    |

**Subtotal: ~65 tests**

---

### 3.2 — Goal Generator Tests

| Component                      | Source Tests             | Target File                                    | Test Count | Priority |
|--------------------------------|--------------------------|------------------------------------------------|------------|----------|
| **GoalSource enum**            | `test_goal_generator.py` | `tests/teleological/test_goal_source.py`       | 10         | 🔴 P0    |
| **GoalPriority enum**          | `test_goal_generator.py` | `tests/teleological/test_goal_priority.py`     | 10         | 🔴 P0    |
| **AutonomousGoal**             | `test_goal_generator.py` | `tests/teleological/test_autonomous_goal.py`   | 15         | 🔴 P0    |
| **generate_goals_from_state**  | `test_goal_generator.py` | `tests/teleological/test_goal_generation.py`   | 25         | 🔴 P0    |
| **Source-specific generation** | `test_goal_generator.py` | `tests/teleological/test_source_generation.py` | 30         | 🔴 P0    |
| - Atrophy                      |                          |                                                |            |          |
| - Self-diagnostic              |                          |                                                |            |          |
| - Valence recovery             |                          |                                                |            |          |
| - PRER-11 exploration          |                          |                                                |            |          |
| - Letter scheduled             |                          |                                                |            |          |
| - Verification report          |                          |                                                |            |          |
| - Meaning sharing              |                          |                                                |            |          |
| - Error pressure               |                          |                                                |            |          |

**Subtotal: ~90 tests**

---

### 3.3 — Goal Monitor Tests

| Component                          | Source Tests           | Target File                                        | Test Count | Priority |
|------------------------------------|------------------------|----------------------------------------------------|------------|----------|
| **GoalEvaluation**                 | `test_goal_monitor.py` | `tests/teleological/test_goal_evaluation.py`       | 15         | 🔴 P0    |
| **GoalDecision**                   | `test_goal_monitor.py` | `tests/teleological/test_goal_decision.py`         | 15         | 🔴 P0    |
| **GoalMonitor.evaluate_goals**     | `test_goal_monitor.py` | `tests/teleological/test_goal_monitor_eval.py`     | 20         | 🔴 P0    |
| **GoalMonitor.finalize_decisions** | `test_goal_monitor.py` | `tests/teleological/test_goal_monitor_finalize.py` | 15         | 🔴 P0    |
| **Coupling state tracking**        | `test_goal_monitor.py` | `tests/teleological/test_coupling_tracking.py`     | 10         | 🟠 P1    |

**Subtotal: ~75 tests**

---

### 3.4 — Meaning Engine Tests

| Component                                   | Source Tests             | Target File                                      | Test Count | Priority |
|---------------------------------------------|--------------------------|--------------------------------------------------|------------|----------|
| **MeaningType**                             | `test_meaning_engine.py` | `tests/teleological/test_meaning_type.py`        | 10         | 🔴 P0    |
| **MeaningUnit**                             | `test_meaning_engine.py` | `tests/teleological/test_meaning_unit.py`        | 15         | 🔴 P0    |
| **MeaningEpisode**                          | `test_meaning_engine.py` | `tests/teleological/test_meaning_episode.py`     | 15         | 🔴 P0    |
| **MeaningGenerationEngine.process_episode** | `test_meaning_engine.py` | `tests/teleological/test_meaning_process.py`     | 25         | 🔴 P0    |
| **integrate_meaning_into_hierarchy**        | `test_meaning_engine.py` | `tests/teleological/test_meaning_integration.py` | 15         | 🔴 P0    |
| **Cross-coupling synthesis**                | `test_meaning_engine.py` | `tests/teleological/test_cross_coupling.py`      | 15         | 🟠 P1    |

**Subtotal: ~95 tests**

---

### 3.5 — Teleological Persistence Tests

| Component                    | Source Tests                       | Target File                                      | Test Count | Priority |
|------------------------------|------------------------------------|--------------------------------------------------|------------|----------|
| **TeleologicalPersistence**  | `test_teleological_persistence.py` | `tests/teleological/test_persistence.py`         | 25         | 🔴 P0    |
| **State serialization**      | `test_teleological_persistence.py` | `tests/teleological/test_serialization.py`       | 15         | 🔴 P0    |
| **Goal episode persistence** | `test_teleological_persistence.py` | `tests/teleological/test_episode_persistence.py` | 15         | 🟠 P1    |
| **Meaning persistence**      | `test_teleological_persistence.py` | `tests/teleological/test_meaning_persistence.py` | 15         | 🟠 P1    |
| **Recovery after restart**   | `test_teleological_persistence.py` | `tests/teleological/test_recovery.py`            | 15         | 🟠 P1    |

**Subtotal: ~85 tests**

---

### 3.6 — Agenda Engine Tests

| Component                         | Source Tests     | Target File                                      | Test Count | Priority |
|-----------------------------------|------------------|--------------------------------------------------|------------|----------|
| **AgendaEngine**                  | `test_agenda.py` | `tests/teleological/test_agenda_engine.py`       | 25         | 🔴 P0    |
| **Priority formula**              | `test_agenda.py` | `tests/teleological/test_priority_formula.py`    | 15         | 🔴 P0    |
| **Deadline/coupling/feasibility** | `test_agenda.py` | `tests/teleological/test_priority_components.py` | 20         | 🔴 P0    |
| **Queue operations**              | `test_agenda.py` | `tests/teleological/test_queue_ops.py`           | 15         | 🔴 P0    |

**Subtotal: ~75 tests**

---

### 3.7 — Delivery Pipeline Tests

| Component                     | Source Tests                | Target File                                       | Test Count | Priority |
|-------------------------------|-----------------------------|---------------------------------------------------|------------|----------|
| **DeliveryContext**           | `test_delivery_pipeline.py` | `tests/teleological/test_delivery_context.py`     | 10         | 🔴 P0    |
| **CreateGoalStep**            | `test_delivery_pipeline.py` | `tests/teleological/test_create_goal_step.py`     | 15         | 🔴 P0    |
| **ScheduleLetterStep**        | `test_delivery_pipeline.py` | `tests/teleological/test_schedule_letter_step.py` | 15         | 🟠 P1    |
| **DeliverLetterStep**         | `test_delivery_pipeline.py` | `tests/teleological/test_deliver_letter_step.py`  | 15         | 🟠 P1    |
| **VerificationReportStep**    | `test_delivery_pipeline.py` | `tests/teleological/test_verification_step.py`    | 15         | 🟠 P1    |
| **Full pipeline integration** | `test_delivery_pipeline.py` | `tests/teleological/test_delivery_integration.py` | 20         | 🔴 P0    |

**Subtotal: ~90 tests**

---

### 3.8 — StateVector & IntrinsicDesire Tests

| Component                                    | Source Tests           | Target File                                   | Test Count | Priority |
|----------------------------------------------|------------------------|-----------------------------------------------|------------|----------|
| **StateVector**                              | `test_state_vector.py` | `tests/teleological/test_state_vector.py`     | 25         | 🔴 P0    |
| **IntrinsicDesireEngine**                    | `test_desire.py`       | `tests/teleological/test_intrinsic_desire.py` | 25         | 🔴 P0    |
| **Valence/meaning/curiosity/ethical/motive** | `test_desire.py`       | `tests/teleological/test_desire_types.py`     | 20         | 🔴 P0    |

**Subtotal: ~70 tests**

---

### 3.9 — Integration Tests

| Test                                   | Source                             | Target File                                         | Test Count | Priority |
|----------------------------------------|------------------------------------|-----------------------------------------------------|------------|----------|
| **Full teleological cycle**            | `test_autonomy.py`                 | `tests/teleological/test_full_cycle.py`             | 20         | 🔴 P0    |
| **Goal → Monitor → Meaning → Persist** | `test_autonomy.py`                 | `tests/teleological/test_goal_monitor_meaning.py`   | 15         | 🔴 P0    |
| **Desire → Agenda → Delivery**         | `test_autonomy.py`                 | `tests/teleological/test_desire_agenda_delivery.py` | 15         | 🔴 P0    |
| **Persistence recovery**               | `test_teleological_persistence.py` | `tests/teleological/test_persist_recovery.py`       | 10         | 🟠 P1    |

**Subtotal: ~60 tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/autonomy-core/tests/
├── teleological/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_coupling_signature.py
│   ├── test_motive_hierarchy.py
│   ├── test_leading_motive.py
│   ├── test_prers_profile.py
│   ├── test_goal_source.py
│   ├── test_goal_priority.py
│   ├── test_autonomous_goal.py
│   ├── test_goal_generation.py
│   ├── test_source_generation.py
│   ├── test_goal_evaluation.py
│   ├── test_goal_decision.py
│   ├── test_goal_monitor_eval.py
│   ├── test_goal_monitor_finalize.py
│   ├── test_coupling_tracking.py
│   ├── test_meaning_type.py
│   ├── test_meaning_unit.py
│   ├── test_meaning_episode.py
│   ├── test_meaning_process.py
│   ├── test_meaning_integration.py
│   ├── test_cross_coupling.py
│   ├── test_persistence.py
│   ├── test_serialization.py
│   ├── test_episode_persistence.py
│   ├── test_meaning_persistence.py
│   ├── test_recovery.py
│   ├── test_agenda_engine.py
│   ├── test_priority_formula.py
│   ├── test_priority_components.py
│   ├── test_queue_ops.py
│   ├── test_delivery_context.py
│   ├── test_create_goal_step.py
│   ├── test_schedule_letter_step.py
│   ├── test_deliver_letter_step.py
│   ├── test_verification_step.py
│   ├── test_delivery_integration.py
│   ├── test_state_vector.py
│   ├── test_intrinsic_desire.py
│   ├── test_desire_types.py
│   ├── test_full_cycle.py
│   ├── test_goal_monitor_meaning.py
│   ├── test_desire_agenda_delivery.py
│   └── test_persist_recovery.py
├── test_agenda.py                      # EXTEND
├── test_desire.py                      # EXTEND
├── test_core.py                        # EXTEND
└── test_state.py                       # EXTEND
```

---

## 📋 Implementation Order

| Phase   | Week     | Tasks                         | Test Files                                                                                                                                                                         |
|---------|----------|-------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **3.1** | Week 1   | Motive Hierarchy              | `test_coupling_signature.py`, `test_motive_hierarchy.py`, `test_leading_motive.py`, `test_prers_profile.py`                                                                        |
| **3.2** | Week 1   | Goal Generator                | `test_goal_source.py`, `test_goal_priority.py`, `test_autonomous_goal.py`, `test_goal_generation.py`, `test_source_generation.py`                                                  |
| **3.3** | Week 1-2 | Goal Monitor                  | `test_goal_evaluation.py`, `test_goal_decision.py`, `test_goal_monitor_eval.py`, `test_goal_monitor_finalize.py`, `test_coupling_tracking.py`                                      |
| **3.4** | Week 2   | Meaning Engine                | `test_meaning_type.py`, `test_meaning_unit.py`, `test_meaning_episode.py`, `test_meaning_process.py`, `test_meaning_integration.py`, `test_cross_coupling.py`                      |
| **3.5** | Week 2   | Teleological Persistence      | `test_persistence.py`, `test_serialization.py`, `test_episode_persistence.py`, `test_meaning_persistence.py`, `test_recovery.py`                                                   |
| **3.6** | Week 2   | Agenda Engine                 | `test_agenda_engine.py`, `test_priority_formula.py`, `test_priority_components.py`, `test_queue_ops.py`                                                                            |
| **3.7** | Week 2-3 | Delivery Pipeline             | `test_delivery_context.py`, `test_create_goal_step.py`, `test_schedule_letter_step.py`, `test_deliver_letter_step.py`, `test_verification_step.py`, `test_delivery_integration.py` |
| **3.8** | Week 3   | StateVector & IntrinsicDesire | `test_state_vector.py`, `test_intrinsic_desire.py`, `test_desire_types.py`                                                                                                         |
| **3.9** | Week 3   | Integration                   | `test_full_cycle.py`, `test_goal_monitor_meaning.py`, `test_desire_agenda_delivery.py`, `test_persist_recovery.py`                                                                 |

---

## 🎯 Definition of Done for Phase 3 Tests

- [ ] MotiveHierarchy with CouplingSignature tested (≥65 tests)
- [ ] AutonomousGoalGenerator with all 8 sources tested (≥90 tests)
- [ ] GoalMonitor evaluation + finalization tested (≥75 tests)
- [ ] MeaningEngine process + integration tested (≥95 tests)
- [ ] TeleologicalPersistence serialization + recovery tested (≥85 tests)
- [ ] AgendaEngine priority formula + queue tested (≥75 tests)
- [ ] Delivery Pipeline all 5 steps + integration tested (≥90 tests)
- [ ] StateVector + IntrinsicDesireEngine tested (≥70 tests)
- [ ] Full teleological cycle integration tests pass (≥60 tests)
- [ ] **Total test count target: ~705 tests** (all passing)
- [ ] Coverage >85% on all teleological modules

---

## 📋 Key Fixtures Needed (teleological/conftest.py)

```python
# Motive fixtures
@pytest.fixture
def coupling_signature() -> CouplingSignature:
    return CouplingSignature(id="test", activation=0.5, valence=0.1, ethical_weight=0.3, ...)

@pytest.fixture
def motive_hierarchy() -> MotiveHierarchy:
    return MotiveHierarchy()

@pytest.fixture
def system_state() -> SystemState:
    return SystemState(...)

# Goal fixtures
@pytest.fixture
def goal_generator() -> AutonomousGoalGenerator:
    return AutonomousGoalGenerator()

@pytest.fixture
def goal_monitor() -> GoalMonitor:
    return GoalMonitor()

# Meaning fixtures
@pytest.fixture
def meaning_engine() -> MeaningGenerationEngine:
    return MeaningGenerationEngine()

# Persistence fixtures
@pytest.fixture
def teleological_persistence(tmp_path) -> TeleologicalPersistence:
    return TeleologicalPersistence(storage_path=tmp_path)

# Agenda fixtures
@pytest.fixture
def agenda_engine() -> AgendaEngine:
    return AgendaEngine()

# Delivery fixtures
@pytest.fixture
def delivery_context() -> DeliveryContext:
    return DeliveryContext()

# State fixtures
@pytest.fixture
def state_vector() -> StateVector:
    return StateVector()

@pytest.fixture
def intrinsic_desire_engine() -> IntrinsicDesireEngine:
    return IntrinsicDesireEngine()
```

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 3 Tests*