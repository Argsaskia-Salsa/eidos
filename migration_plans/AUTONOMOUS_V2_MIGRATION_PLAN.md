# Autonomous V2 Migration Plan: coupling-architecture → eidos

**Date:** 2026-12-12  
**Source:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/autonomous_v2/`  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/`  
**Status:** Analysis complete — ready for planning decisions  

---

## 📊 Executive Summary

| Aspect                    | coupling-architecture (Autonomous V2)                                                                                     | eidos (autonomy-core)                                                                         |
|---------------------------|---------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| **Architecture**          | 12-step decomposed pipeline (SCAN→MOTIVE→PERCEIVE→PREDICT→MOTIVE→GOAL→PRIORITIZE→REALITY TEST→ACTIVATE→LEARN→DREAM→VOICE) | Flat `autonomous_tick()` with inline phases (PERCEIVE→DESIRE→AGENDA→DECIDE/ACT→PERSIST→DREAM) |
| **State Management**      | `StateManager` (centralized, single source of truth)                                                                      | Inline in `autonomous_tick()` with `_build_system_state()`                                    |
| **Generative Core**       | `GenerativeCore` (4-phase: GENERATE→ENTRAIN→PROJECT→CONSOLIDATE) with FS rhythm                                           | ❌ Absent                                                                                     |
| **Tick Pipeline**         | `TickPipeline` (12 explicit steps with clear boundaries)                                                                  | Flat `_autonomous_tick()` with inline phases                                                  |
| **Components**            | 12 step classes + `StateManager` + `GenerativeCore`                                                                       | Monolithic `AutonomousCore` class                                                             |
| **Rhythmic State**        | `RhythmicState` with phase/coherence/entrainment                                                                          | ❌ Absent                                                                                     |
| **Affordance Space**      | `AffordanceSpace` with `AffordanceVector`                                                                                 | ❌ Absent                                                                                     |
| **Outcome Ledger**        | `OutcomeLedger` with deferred validation (T7.5/M08)                                                                       | ❌ Absent                                                                                     |
| **Forward Model**         | MLP + online SGD with replay buffer                                                                                       | `ForwardModel` in predict-learn (different architecture)                                      |
| **Effective Free Energy** | `ExpectedFreeEnergy` with G = Risk + Ambiguity                                                                            | ❌ Absent                                                                                     |
| **Contract Governance**   | `VoiceContract` + `ContractValidator` (Maat)                                                                              | ❌ Absent                                                                                     |
| **Mastery Detector**      | `MasteryDetector` (Bandura self-efficacy)                                                                                 | ❌ Absent                                                                                     |
| **Neuromodulator State**  | `NeuromodulatorState` (serotonin/dopamine/norepinephrine)                                                                 | ❌ Absent                                                                                     |

---

## 🎯 What's Missing in eidos (Priority Order)

| #  | Component               | Coupling-Architecture                                         | eidos                               | Target Location                            | Priority    |
|----|-------------------------|---------------------------------------------------------------|-------------------------------------|--------------------------------------------|-------------|
| 1  | **ScanStep**            | ✅ `ScanStep` (stress detection)                              | Inline in `autonomous_tick()`       | `autonomy_core/steps/scan_step.py`         | 🔴 Critical |
| 2  | **MotiveStep**          | ✅ `MotiveStep` (leading motive selection)                    | Inline in `autonomous_tick()`       | `autonomy_core/steps/motive_step.py`       | 🔴 Critical |
| 3  | **PerceiveStep**        | ✅ `PerceiveStep` (ApperceptionLayer)                         | Inline in `_perceive()`             | `autonomy_core/steps/perceive_step.py`     | 🔴 Critical |
| 4  | **PredictStep**         | ✅ `PredictStep` (forward model, Hindsight, preventive plans) | `predict-learn` service (different) | `autonomy_core/steps/predict_step.py`      | 🔴 Critical |
| 5  | **MotiveStep**          | ✅ `MotiveStep` (leading motive)                              | Inline in `autonomous_tick()`       | `autonomy_core/steps/motive_step.py`       | 🔴 Critical |
| 6  | **GoalStep**            | ✅ `GoalStep` (generation + monitoring)                       | Inline in `autonomous_tick()`       | `autonomy_core/steps/goal_step.py`         | 🔴 Critical |
| 7  | **PrioritizeStep**      | ✅ `PrioritizeStep`                                           | Inline in `autonomous_tick()`       | `autonomy_core/steps/prioritize_step.py`   | 🔴 Critical |
| 8  | **RealityTestStep**     | ✅ `RealityTestStep` (viability check)                        | ❌ Absent                           | `autonomy_core/steps/reality_test_step.py` | 🔴 Critical |
| 9  | **ActivateStep**        | ✅ `ActivateStep` (blend vector, G-minimization)              | ❌ Absent                           | `autonomy_core/steps/activate_step.py`     | 🔴 Critical |
| 10 | **LearnStep**           | ✅ `LearnStep` (Acceptor Comparator, Mastery)                 | ❌ Absent                           | `autonomy_core/steps/learn_step.py`        | 🔴 Critical |
| 11 | **DreamStep**           | ✅ `DreamStep` (recording)                                    | `identity/dream.py`                 | `autonomy_core/steps/dream_step.py`        | 🟠 High     |
| 11 | **VoiceStep**           | ✅ `VoiceStep` (bicameral spawning)                           | `identity` service                  | `autonomy_core/steps/voice_step.py`        | 🟠 High     |
| 12 | **StateManager**        | ✅ `StateManager` (centralized)                               | Inline in `autonomous_tick()`       | `autonomy_core/state_manager.py`           | 🔴 Critical |
| 13 | **TickPipeline**        | ✅ `TickPipeline` (12-step orchestration)                     | `autonomous_tick()`                 | `autonomy_core/tick_pipeline.py`           | 🔴 Critical |
| 13 | **GenerativeCore**      | ✅ `GenerativeCore` (4-phase FS)                              | ❌ Absent                           | `autonomy_core/generative_core.py`         | 🔴 Critical |
| 14 | **StateManager**        | ✅ `StateManager` (centralized)                               | Inline                              | `autonomy_core/state_manager.py`           | 🔴 Critical |
| 15 | **GenerativeCore**      | ✅ `GenerativeCore` (4-phase FS)                              | ❌                                  | `autonomy_core/generative_core.py`         | 🔴 Critical |
| 15 | **RhythmicState**       | ✅ `RhythmicState` (phase/coherence/entrainment)              | ❌                                  | `autonomy_core/rhythmic_state.py`          | 🔴 Critical |
| 16 | **AffordanceSpace**     | ✅ `AffordanceSpace` + `AffordanceVector`                     | ❌                                  | `autonomy_core/affordance.py`              | 🔴 Critical |
| 17 | **OutcomeLedger**       | ✅ `OutcomeLedger` (T7.5/M08)                                 | ❌                                  | `autonomy_core/outcome_ledger.py`          | 🟠 High     |
| 17 | **EffectiveFreeEnergy** | ✅ `ExpectedFreeEnergy` (G = Risk + Ambiguity)                | ❌                                  | `autonomy_core/expected_free_energy.py`    | 🔴 Critical |
| 18 | **MasteryDetector**     | ✅ `MasteryDetector` (Bandura self-efficacy)                  | ❌                                  | `autonomy_core/mastery_detector.py`        | 🟠 High     |
| 19 | **NeuromodulatorState** | ✅ `NeuromodulatorState` (serotonin/dopamine/NE)              | ❌                                  | `autonomy_core/neuromodulator.py`          | 🟠 High     |
| 19 | **ContractValidator**   | ✅ `ContractValidator` (Maat)                                 | ❌                                  | `autonomy_core/contract_validator.py`      | 🟠 High     |
| 20 | **VoiceContract**       | ✅ `VoiceContract` (Maat)                                     | ❌                                  | `autonomy_core/voice_contract.py`          | 🟠 High     |
| 20 | **OutcomeLedger**       | ✅ `OutcomeLedger` (T7.5/M08)                                 | ❌                                  | `autonomy_core/outcome_ledger.py`          | 🟠 High     |
| 21 | **ValidationSuite**     | ✅ `ValidationSuite` (7 tests)                                | `tests/validation_suite.py`         | `autonomy_core/tests/validation_suite.py`  | 🟠 High     |

---

## 🔧 What eidos Already Has (Keep)

| Component                          | eidos Location                | Notes                                    |
|------------------------------------|-------------------------------|------------------------------------------|
| `AutonomousCore.autonomous_tick()` | `autonomy_core/core.py`       | Keep as reference, will be replaced      |
| `IntrinsicDesireEngine`            | `autonomy_core/desire.py`     | Extend with V2 `GoalStep`                |
| `AgendaEngine`                     | `autonomy_core/agenda.py`     | Extend with V2 `GoalStep`                |
| `GovernanceEngine`                 | `autonomy_core/governance.py` | Extend with V2 `ThreeFilter`             |
| `ApperceptionLayer`                | `apperception`Tests (ongoing) service        | Keep, integrate with `PerceiveStep`      |
| `StressDetector`                   | `autonomy_core/stress.py`     | Extend with V2 `ScanStep`                |
| `CouplingMonitor`                  | `autonomy_core`               | Keep, integrate with `ScanStep`          |
| `IntrinsicDesireEngine`            | `autonomy_core/desire.py`     | Integrate with `GoalStep`                |
| `IntrinsicDesireEngine`            | `autonomy_core/desire.py`     | Extend with V2 `MotiveStep`              |
| `PredictStep`                      | `predict-learn` service       | Different architecture, migrate concepts |
| `ForwardModel`                     | `predict-learn` service       | Different arch, port concepts            |
| `HindsightIntegration`             | `hindsight` plugin            | Keep, integrate with `PredictStep`       |
| `DreamCycle`                       | `identity/dream.py`           | Keep, integrate with `DreamStep`         |
| `BicameralOrchestrator`            | `identity/bicameral.py`       | Keep, integrate with `VoiceStep`         |
| `SOULManager`                      | `identity/soul.py`            | Extend with V2 `StateManager`            |
| `StateVector`                      | `autonomy_core/state.py`      | Extend with V2 fields                    |
| `StressDetector`                   | `autonomy_core/stress.py`     | Extend with V2 `ScanStep`                |

---

## 📋 Migration Plan: Phase 7 (Autonomous V2)

| Step     | Task                                  | Target                                                                   | Dependencies |
|----------|---------------------------------------|--------------------------------------------------------------------------|--------------|
| **7.1**  | **Core Types & StateManager**         | `autonomy_core/state_manager.py`, `autonomy_core/types.py` (extend)      | None         |
| **7.2**  | **12 Step Classes**                   | `autonomy_core/steps/*.py` (12 files)                                    | 7.1          |
| **7.3**  | **TickPipeline**                      | `autonomy_core/tick_pipeline.py`                                         | 7.2          |
| **7.4**  | **GenerativeCore**                    | `autonomy_core/generative_core.py`                                       | 7.1, 7.2     |
| **7.5**  | **Generative Types**                  | `autonomy_core/generative_types.py`                                      | 7.4          |
| **7.6**  | **RhythmicState & AffordanceSpace**   | `autonomy_core/rhythmic_state.py`, `autonomy_core/affordance.py`         | 7.4          |
| **7.7**  | **OutcomeLedger**                     | `autonomy_core/outcome_ledger.py`                                        | 7.4          |
| **7.8**  | **EffectiveFreeEnergy**               | `autonomy_core/expected_free_energy.py`                                  | 7.1          |
| **7.9**  | **NeuromodulatorState**               | `autonomy_core/neuromodulator.py`                                        | 7.1          |
| **7.10** | **MasteryDetector**                   | `autonomy_core/mastery_detector.py`                                      | 7.1          |
| **7.10** | **ContractValidator / VoiceContract** | `autonomy_core/contract_validator.py`, `autonomy_core/voice_contract.py` | 7.1          |
| **7.11** | **TickPipeline Integration**          | `autonomy_core/core.py` (replace `autonomous_tick`)                      | 7.2, 7.3     |
| **7.12** | **GenerativeCore Integration**        | `autonomy_core/core.py` (attach)                                         | 7.4, 7.11    |
| **7.12** | **OutcomeLedger Integration**         | `autonomy_core/core.py`                                                  | 7.7, 7.11    |
| **7.13** | **Tests**                             | `autonomy_core/tests/`                                                   | 7.1-7.12     |

---

## 📁 File Mapping

| coupling-architecture                      | eidos Target                               |
|--------------------------------------------|--------------------------------------------|
| `autonomous_v2/steps/scan_step.py`         | `autonomy_core/steps/scan_step.py`         |
| `autonomous_v2/steps/motive_step.py`       | `autonomy_core/steps/motive_step.py`       |
| `autonomous_v2/steps/perceive_step.py`     | `autonomy_core/steps/perceive_step.py`     |
| `autonomous_v2/steps/predict_step.py`      | `autonomy_core/steps/predict_step.py`      |
| `autonomous_v2/steps/motive_step.py`       | `autonomy_core/steps/motive_step.py`       |
| `autonomous_v2/steps/goal_step.py`         | `autonomy_core/steps/goal_step.py`         |
| `autonomous_v2/steps/prioritize_step.py`   | `autonomy_core/steps/prioritize_step.py`   |
| `autonomous_v2/steps/reality_test_step.py` | `autonomy_core/steps/reality_test_step.py` |
| `autonomous_v2/steps/activate_step.py`     | `autonomy_core/steps/activate_step.py`     |
| `autonomous_v2/steps/learn_step.py`        | `autonomy_core/steps/learn_step.py`        |
| `autonomous_v2/steps/dream_step.py`        | `autonomy_core/steps/dream_step.py`        |
| `autonomous_v2/steps/voice_step.py`        | `autonomy_core/steps/voice_step.py`        |
| `autonomous_v2/core/state_manager.py`      | `autonomy_core/state_manager.py`           |
| `autonomous_v2/core/generative_core.py`    | `autonomy_core/generative_core.py`         |
| `autonomous_v2/core/state_manager.py`      | `autonomy_core/state_manager.py`           |
| `autonomous_v2/validation_suite.py`        | `autonomy_core/tests/validation_suite.py`  |
| `autonomous_v2/hooks.py`                   | `autonomy_core/hooks.py`                   |
| `autonomous_v2/__init__.py`                | `autonomy_core/steps/__init__.py`          |
| `generative_types.py`                      | `autonomy_core/generative_types.py`        |
| `rhythmic_state.py` (in generative_types)  | `autonomy_core/rhythmic_state.py`          |
| `affordance.py` (in generative_types)      | `autonomy_core/affordance.py`              |
| `outcome_ledger.py`                        | `autonomy_core/outcome_ledger.py`          |
| `expected_free_energy.py`                  | `autonomy_core/expected_free_energy.py`    |
| `neuromodulator.py`                        | `autonomy_core/neuromodulator.py`          |
| `mastery_detector.py`                      | `autonomy_core/mastery_detector.py`        |
| `contract_validator.py`                    | `autonomy_core/contract_validator.py`      |
| `voice_contract.py`                        | `autonomy_core/voice_contract.py`          |

---

## 📋 Phase 7 Migration Plan

| Phase    | Week     | Tasks                                               |
|----------|----------|-----------------------------------------------------|
| **7.1**  | Week 1   | Core Types + StateManager + ScanStep + MotiveStep   |
| **7.2**  | Week 1-2 | PerceiveStep + PredictStep + MotiveStep + GoalStep  |
| **7.3**  | Week 2   | PrioritizeStep + RealityTestStep + ActivateStep     |
| **7.4**  | Week 2-3 | LearnStep + DreamStep + VoiceStep + ScanStep        |
| **7.5**  | Week 3   | TickPipeline + StateManager integration             |
| **7.6**  | Week 3-4 | GenerativeCore + RhythmicState + AffordanceSpace    |
| **7.7**  | Week 4   | OutcomeLedger + ExpectedFreeEnergy + Neuromodulator |
| **7.8**  | Week 4   | MasteryDetector + ContractValidator + VoiceContract |
| **7.9**  | Week 4-5 | Integration into `autonomy_core/core.py`            |
| **7.10** | Week 5-6 | Tests + Validation Suite + Integration Tests        |

---

## 📋 Definition of Done for Phase 7

- [ ] All 12 step classes ported and tested
- [ ] TickPipeline executes 12 steps in sequence
- [ ] GenerativeCore runs 4-phase cycle alongside TickPipeline
- [ ] StateManager provides single-source SystemState
- [ ] GenerativeCore integrated with TickPipeline (parallel or sequential)
- [ ] OutcomeLedger records predictions and validates at horizon
- [ ] ExpectedFreeEnergy minimizes G for action selection
- [ ] NeuromodulatorState estimates serotonin/dopamine/NE
- [ ] MasteryDetector tracks Bandura self-efficacy
- [ ] ContractValidator enforces Maat governance
- [ ] All validation tests pass (7 test categories)
- [ ] Integration tests pass end-to-end

---

## 🎯 Next Steps

1. **Approve Phase 7 plan** with Captain
2. **Start 7.1** — Core Types + StateManager (foundation)
3. **Create tracking issues** in eidos repo for each step class
4. **Set up CI** for Autonomous V2 validation

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 7*