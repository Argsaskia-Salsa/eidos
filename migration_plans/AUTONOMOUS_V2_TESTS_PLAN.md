# Phase 7.10 — Tests Plan: Autonomous V2 Migration

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/tests/`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Tests (Source)

| Test File                                       | Tests     | Covers                                                                          | Status in eidos |
|-------------------------------------------------|-----------|---------------------------------------------------------------------------------|-----------------|
| `test_autonomous_loop.py`                       | ~25 tests | AutonomousExecutor, VoiceStep, LearnStep, MotiveStep, RateLimiters, ScriptHooks | ❌ Needs port   |
| `test_autonomous_loop_standalone.py`            | ~19 tests | 12 V2 steps end-to-end                                                          | ❌ Needs port   |
| `test_validation_suite.py`                      | ~20 tests | ValidationSuite, GenerativeFS, AffordanceSpace, VoiceContract, SOULManager      | ❌ Needs port   |
| `test_generative_types.py`                      | ~30 tests | RhythmicState, AffordanceSpace, MemoryLayer, GenerativeFS                       | ❌ Needs port   |
| `test_r01_outcome_closure.py`                   | 5 tests   | GenerativeCore FS cycle + OutcomeLedger                                         | ❌ Needs port   |
| `test_neuromodulator_dynamics.py`               | ~15 tests | NeuromodulatorState (serotonin/dopamine/NE)                                     | ❌ Needs port   |
| `test_neuromodulator_rumination_correlation.py` | ~10 tests | NE → PredictStep correlation                                                    | ❌ Needs port   |
| `test_epistemic_goals.py`                       | ~10 tests | ExpectedFreeEnergy + ActivateStep                                               | ❌ Needs port   |
| `test_precision_weighting.py`                   | ~10 tests | PrecisionWeighting in PredictStep                                               | ❌ Needs port   |
| `test_free_energy_metric.py`                    | ~10 tests | Free energy metric                                                              | ❌ Needs port   |
| `test_predict_step_generative.py`               | ~15 tests | PredictStep + GenerativeCore integration                                        | ❌ Needs port   |
| `test_validation_phase4.py`                     | ~20 tests | Phase 4 validation scenarios                                                    | ❌ Needs port   |
| `test_l02_validation_suite_behavior.py`         | ~15 tests | Validation behavior                                                             | ❌ Needs port   |

**Total: ~214 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File                   | Covers                           | Action                          |
|-----------------------------|----------------------------------|---------------------------------|
| `test_core.py`              | AutonomousCore.autonomous_tick() | Replace with TickPipeline tests |
| `test_tick.py`              | Tick loop                        | Replace with step tests         |
| `test_agenda.py`            | AgendaEngine                     | Keep, extend with GoalStep      |
| `test_desire.py`            | IntrinsicDesireEngine            | Keep, extend with MotiveStep    |
| `test_stress.py`            | StressDetector                   | Keep, extend with ScanStep      |
| `test_state.py`             | StateVector                      | Extend with StateManager        |
| `test_governance.py`        | GovernanceEngine                 | Keep                            |
| `test_phi_monitor.py`       | Φ monitoring                     | Keep                            |
| `test_prers_validation.py`  | PRERS validation                 | Keep                            |
| `test_phi_feedback_gate.py` | Φ feedback                       | Keep                            |
| `test_integration.py`       | E2E integration                  | Extend for V2                   |
| `test_temporal_dream.py`    | Dream cycle                      | Keep, extend with DreamStep     |
| `test_llm_cost_tracker.py`  | Cost tracking                    | Keep                            |

---

## 🎯 Phase 7.10 Test Plan

### 7.10.1 — Unit Tests for 12 Step Classes

| Step                         | Source Tests                                            | Target File                             | Test Count | Priority |
|------------------------------|---------------------------------------------------------|-----------------------------------------|------------|----------|
| **ScanStep**                 | `test_autonomous_loop.py` (StressDetector)              | `tests/steps/test_scan_step.py`         | 8          | 🔴 P0    |
| **MotiveStep**               | `test_autonomous_loop.py` (TestMotiveStep)              | `tests/steps/test_motive_step.py`       | 8          | 🔴 P0    |
| **PerceiveStep**             | `test_autonomous_loop.py` (ApperceptionLayer)           | `tests/steps/test_perceive_step.py`     | 10         | 🔴 P0    |
| **PredictStep**              | `test_predict_step_generative.py`                       | `tests/steps/test_predict_step.py`      | 15         | 🔴 P0    |
| **GoalStep**                 | `test_delivery_pipeline.py` (CreateGoalStep)            | `tests/steps/test_goal_step.py`         | 10         | 🔴 P0    |
| **PrioritizeStep**           | `test_autonomous_loop.py` (resolve_priority)            | `tests/steps/test_prioritize_step.py`   | 8          | 🔴 P0    |
| **RealityTestStep**          | `test_autonomous_loop.py` (reality_test.test)           | `tests/steps/test_reality_test_step.py` | 8          | 🔴 P0    |
| **ActivateStep**             | `test_epistemic_goals.py`, `test_free_energy_metric.py` | `tests/steps/test_activate_step.py`     | 12         | 🔴 P0    |
| **LearnStep**                | `test_autonomous_loop.py` (TestLearnStep)               | `tests/steps/test_learn_step.py`        | 8          | 🔴 P0    |
| **DreamStep**                | `test_temporal_dream.py`                                | `tests/steps/test_dream_step.py`        | 8          | 🟠 P1    |
| **VoiceStep**                | `test_autonomous_loop.py` (TestVoiceStep)               | `tests/steps/test_voice_step.py`        | 8          | 🟠 P1    |
| **ScanStep** (second MOTIVE) | Same as MotiveStep                                      | N/A                                     | N/A        | —        |

**Subtotal: ~113 unit tests**

---

### 7.10.2 — Core Component Tests

| Component                             | Source Tests                                                                       | Target File                          | Test Count | Priority |
|---------------------------------------|------------------------------------------------------------------------------------|--------------------------------------|------------|----------|
| **StateManager**                      | `test_autonomous_loop.py` (TestBuildSystemState)                                   | `tests/test_state_manager.py`        | 12         | 🔴 P0    |
| **TickPipeline**                      | `test_autonomous_loop_standalone.py`                                               | `tests/test_tick_pipeline.py`        | 15         | 🔴 P0    |
| **GenerativeCore**                    | `test_generative_types.py`, `test_r01_outcome_closure.py`                          | `tests/test_generative_core.py`      | 20         | 🔴 P0    |
| **Generative Types**                  | `test_generative_types.py`                                                         | `tests/test_generative_types.py`     | 25         | 🔴 P0    |
| **RhythmicState**                     | `test_generative_types.py`                                                         | `tests/test_rhythmic_state.py`       | 12         | 🔴 P0    |
| **AffordanceSpace**                   | `test_generative_types.py`                                                         | `tests/test_affordance.py`           | 15         | 🔴 P0    |
| **OutcomeLedger**                     | `test_r01_outcome_closure.py`                                                      | `tests/test_outcome_ledger.py`       | 10         | 🟠 P1    |
| **ExpectedFreeEnergy**                | `test_epistemic_goals.py`, `test_free_energy_metric.py`                            | `tests/test_expected_free_energy.py` | 15         | 🔴 P0    |
| **NeuromodulatorState**               | `test_neuromodulator_dynamics.py`, `test_neuromodulator_rumination_correlation.py` | `tests/test_neuromodulator.py`       | 20         | 🟠 P1    |
| **MasteryDetector**                   | `test_validation_suite.py`                                                         | `tests/test_mastery_detector.py`     | 8          | 🟠 P1    |
| **ContractValidator / VoiceContract** | `test_validation_suite.py`                                                         | `tests/test_contract_validator.py`   | 10         | 🟠 P1    |

**Subtotal: ~162 core tests**

---

### 7.10.3 — Integration Tests

| Test                              | Source                                          | Target File                                | Test Count | Priority |
|-----------------------------------|-------------------------------------------------|--------------------------------------------|------------|----------|
| **Full TickPipeline E2E**         | `test_autonomous_loop_standalone.py`            | `tests/test_integration_tick_pipeline.py`  | 8          | 🔴 P0    |
| **TickPipeline + GenerativeCore** | `test_validation_phase4.py`                     | `tests/test_integration_generative.py`     | 8          | 🔴 P0    |
| **OutcomeLedger + FS Cycle**      | `test_r01_outcome_closure.py`                   | `tests/test_integration_outcome_ledger.py` | 6          | 🟠 P1    |
| **Neuromodulator + PredictStep**  | `test_neuromodulator_rumination_correlation.py` | `tests/test_integration_neuromodulator.py` | 5          | 🟠 P1    |
| **AutonomousCore V2 Swap**        | `test_core.py` (replace)                        | `tests/test_autonomous_core_v2.py`         | 10         | 🔴 P0    |
| **Cron Integration**              | `test_integration.py`                           | `tests/test_cron_integration.py`           | 5          | 🟠 P1    |

**Subtotal: ~42 integration tests**

---

### 7.10.4 — Validation Suite Tests

| Test                     | Source                      | Target File                         | Test Count | Priority |
|--------------------------|-----------------------------|-------------------------------------|------------|----------|
| **ValidationSuite**      | `test_validation_suite.py`  | `tests/test_validation_suite.py`    | 20         | 🟠 P1    |
| **PaperBench Tasks**     | `test_validation_phase4.py` | `tests/test_paperbench.py`          | 10         | 🟢 P2    |
| **Bankruptcy Scenarios** | `test_validation_suite.py`  | `tests/test_bankruptcy.py`          | 8          | 🟠 P1    |
| **Subjectivity Checks**  | `test_validation_suite.py`  | `tests/test_subjectivity.py`        | 8          | 🟠 P1    |
| **Contract Governance**  | `test_validation_suite.py`  | `tests/test_contract_governance.py` | 8          | 🟠 P1    |

**Subtotal: ~54 validation tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/autonomy-core/tests/
├── conftest.py                          # Shared fixtures (extend)
├── test_state_manager.py                # NEW: StateManager
├── test_tick_pipeline.py                # NEW: TickPipeline
├── test_generative_core.py              # NEW: GenerativeCore
├── test_generative_types.py             # NEW: RhythmicState, AffordanceSpace, MemoryLayer, GenerativeFS
├── test_rhythmic_state.py               # NEW: RhythmicState
├── test_affordance.py                   # NEW: AffordanceSpace
├── test_outcome_ledger.py               # NEW: OutcomeLedger
├── test_expected_free_energy.py         # NEW: ExpectedFreeEnergy
├── test_neuromodulator.py               # NEW: NeuromodulatorState
├── test_mastery_detector.py             # NEW: MasteryDetector
├── test_contract_validator.py           # NEW: ContractValidator, VoiceContract
├── test_validation_suite.py             # NEW: ValidationSuite
├── test_paperbench.py                   # NEW: PaperBench
├── test_bankruptcy.py                   # NEW: Bankruptcy
├── test_subjectivity.py                 # NEW: Subjectivity
├── test_contract_governance.py          # NEW: Contract governance
├── steps/
│   ├── __init__.py
│   ├── test_scan_step.py                # NEW: ScanStep
│   ├── test_motive_step.py              # NEW: MotiveStep
│   ├── test_perceive_step.py            # NEW: PerceiveStep
│   ├── test_predict_step.py             # NEW: PredictStep (adapt from predict-learn)
│   ├── test_goal_step.py                # NEW: GoalStep
│   ├── test_prioritize_step.py          # NEW: PrioritizeStep
│   ├── test_reality_test_step.py        # NEW: RealityTestStep
│   ├── test_activate_step.py            # NEW: ActivateStep
│   ├── test_learn_step.py               # NEW: LearnStep
│   ├── test_dream_step.py               # NEW: DreamStep
│   └── test_voice_step.py               # NEW: VoiceStep
├── test_integration_tick_pipeline.py    # NEW: Full pipeline E2E
├── test_integration_generative.py       # NEW: Pipeline + GenerativeCore
├── test_integration_outcome_ledger.py   # NEW: OutcomeLedger + FS
├── test_integration_neuromodulator.py   # NEW: Neuromodulator + PredictStep
├── test_autonomous_core_v2.py           # REPLACE: test_core.py
└── test_cron_integration.py             # NEW: Cron integration
```

---

## 📋 Implementation Order

| Phase       | Week     | Tasks                                               | Test Files                                                                                                                                                |
|-------------|----------|-----------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|
| **7.10.1**  | Week 5   | Core types + StateManager + ScanStep + MotiveStep   | `test_state_manager.py`, `tests/steps/test_scan_step.py`, `tests/steps/test_motive_step.py`                                                               |
| **7.10.2**  | Week 5   | PerceiveStep + PredictStep + GoalStep               | `tests/steps/test_perceive_step.py`, `tests/steps/test_predict_step.py`, `tests/steps/test_goal_step.py`                                                  |
| **7.10.3**  | Week 5   | PrioritizeStep + RealityTestStep + ActivateStep     | `tests/steps/test_prioritize_step.py`, `tests/steps/test_reality_test_step.py`, `tests/steps/test_activate_step.py`                                       |
| **7.10.4**  | Week 5   | LearnStep + DreamStep + VoiceStep                   | `tests/steps/test_learn_step.py`, `tests/steps/test_dream_step.py`, `tests/steps/test_voice_step.py`                                                      |
| **7.10.5**  | Week 5   | TickPipeline + StateManager integration             | `test_tick_pipeline.py`, `test_integration_tick_pipeline.py`                                                                                              |
| **7.10.6**  | Week 5-6 | GenerativeCore + Types                              | `test_generative_core.py`, `test_generative_types.py`, `test_rhythmic_state.py`, `test_affordance.py`                                                     |
| **7.10.7**  | Week 6   | OutcomeLedger + ExpectedFreeEnergy + Neuromodulator | `test_outcome_ledger.py`, `test_expected_free_energy.py`, `test_neuromodulator.py`                                                                        |
| **7.10.8**  | Week 6   | MasteryDetector + ContractValidator                 | `test_mastery_detector.py`, `test_contract_validator.py`                                                                                                  |
| **7.10.9**  | Week 6   | Integration tests                                   | `test_integration_generative.py`, `test_integration_outcome_ledger.py`, `test_integration_neuromodulator.py`, `test_autonomous_core_v2.py`                |
| **7.10.10** | Week 6   | Validation suite                                    | `test_validation_suite.py`, `test_paperbench.py`, `test_bankruptcy.py`, `test_subjectivity.py`, `test_contract_governance.py`, `test_cron_integration.py` |

---

## 🎯 Definition of Done for Phase 7.10

- [ ] All 12 step classes have unit tests (≥8 tests each)
- [ ] All core components have tests (≥10 tests each)
- [ ] TickPipeline executes 12 steps in sequence (integration test)
- [ ] GenerativeCore runs 4-phase cycle alongside TickPipeline
- [ ] OutcomeLedger records predictions and validates at horizon
- [ ] ExpectedFreeEnergy minimizes G for action selection
- [ ] NeuromodulatorState estimates serotonin/dopamine/NE
- [ ] MasteryDetector tracks Bandura self-efficacy
- [ ] ContractValidator enforces Maat governance
- [ ] All validation suite tests pass (20 tests)
- [ ] PaperBench tasks pass (4 tasks)
- [ ] AutonomousCore V2 swap test passes (replaces old tick)
- [ ] Cron integration test passes
- [ ] **Total test count target: ~371 tests** (all passing)
- [ ] Coverage >85% on all new modules

---

## 📋 Key Fixtures Needed (conftest.py additions)

```python
# Autonomous V2 fixtures
@pytest.fixture
def constants() -> AutonomousConstants:
    return AutonomousConstants()

@pytest.fixture
def rate_limiters(constants) -> RateLimiters:
    return RateLimiters(constants)

@pytest.fixture
def script_hooks() -> ScriptHooks:
    return ScriptHooks()

@pytest.fixture
def state_manager() -> StateManager:
    return StateManager()

@pytest.fixture
def generative_core(state_manager) -> GenerativeCore:
    return GenerativeCore(state_manager)

@pytest.fixture
def tick_pipeline(state_manager, generative_core) -> TickPipeline:
    return TickPipeline(state_manager, generative_core)

# Step fixtures
@pytest.fixture
def scan_step() -> ScanStep:
    return ScanStep()

@pytest.fixture
def motive_step() -> MotiveStep:
    return MotiveStep()

# ... etc for all 12 steps

# System state fixture
@pytest.fixture
def system_state() -> SystemState:
    return SystemState(...)
```

---

## 🎯 Next Steps

1. **Approve test plan** with Captain
2. **Start 7.10.1** — Core types + StateManager + ScanStep + MotiveStep tests
3. **Create conftest.py** with V2 fixtures
4. **Run tests incrementally** as each step class is implemented

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 7.10*