# Phase 4 Tests Plan: Reality Grounding Migration (A↔W, A↔O, A↔A)

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/tests/`, `/home/erika/projects/eidos/services/apperception/tests/`, `/home/erika/projects/eidos/services/predict-learn/tests/`  
**Related Migration Plan:** `REALITY_GROUNDING_MIGRATION_PLAN.md`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Source Tests (Reality Grounding)

| Test File                         | Tests | Covers                      | Target Service |
|-----------------------------------|-------|-----------------------------|----------------|
| `test_apparception.py`            | ~35   | ApperceptionLayer           | apperception   |
| `test_apparception_generative.py` | ~30   | Apperception + Generative   | apperception   |
| `test_reality_testing.py`         | ~40   | RealityTestingLayer         | autonomy-core  |
| `test_social_model.py`            | ~35   | SocialModel                 | autonomy-core  |
| `test_soul_manager.py`            | ~40   | SOULManager                 | identity       |
| `test_coupling_monitor.py`        | ~45   | CouplingMonitor             | autonomy-core  |
| `test_coupling_factory.py`        | ~25   | CouplingFactory             | autonomy-core  |
| `test_stress_detector.py`         | ~50   | StressDetector (3 channels) | autonomy-core  |
| `test_free_energy_metric.py`      | ~10   | Free energy metric          | autonomy-core  |
| `test_expected_free_energy.py`    | ~15   | ExpectedFreeEnergy          | autonomy-core  |
| `test_epistemic_goals.py`         | ~15   | Epistemic goals             | autonomy-core  |
| `test_precision_weighting.py`     | ~10   | Precision weighting         | predict-learn  |
| `test_predict_step_generative.py` | ~20   | PredictStep + Generative    | predict-learn  |
| `test_rumination_detection.py`    | ~25   | Rumination detection        | autonomy-core  |
| `test_self_efficacy_tracking.py`  | ~20   | Self-efficacy tracking      | autonomy-core  |
| `test_counterfactual.py`          | ~35   | CounterfactualPatch         | autonomy-core  |
| `test_validation_suite.py`        | ~20   | ValidationSuite             | autonomy-core  |

**Total: ~470 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File                   | Covers         | Action                 |
|-----------------------------|----------------|------------------------|
| `test_stress.py`            | StressDetector | Extend with 3 channels |
| `test_phi_monitor.py`       | Φ monitoring   | Keep                   |
| `test_phi_feedback_gate.py` | Φ feedback     | Keep                   |
| `test_temporal_dream.py`    | Dream cycle    | Keep                   |

---

## 🎯 Phase 4 Test Plan

### 4.1 — Apperception Layer Tests

| Component                  | Source Tests                      | Target File                                               | Test Count | Priority |
|----------------------------|-----------------------------------|-----------------------------------------------------------|------------|----------|
| **ThoughtVector**          | `test_apparception.py`            | `tests/reality_grounding/test_thought_vector.py`          | 15         | 🔴 P0    |
| **ApperceptionLayer**      | `test_apparception.py`            | `tests/reality_grounding/test_apperception_layer.py`      | 25         | 🔴 P0    |
| **Self-Awareness Check**   | `test_apparception.py`            | `tests/reality_grounding/test_self_awareness.py`          | 15         | 🔴 P0    |
| **Ground Alignment**       | `test_apparception.py`            | `tests/reality_grounding/test_ground_alignment.py`        | 10         | 🔴 P0    |
| **Apperceptive Mass**      | `test_apparception.py`            | `tests/reality_grounding/test_apperceptive_mass.py`       | 15         | 🟠 P1    |
| **Generative Integration** | `test_apparception_generative.py` | `tests/reality_grounding/test_apparception_generative.py` | 25         | 🟠 P1    |

**Subtotal: ~105 tests**

---

### 4.2 — Reality Testing Layer Tests

| Component                    | Source Tests              | Target File                                          | Test Count | Priority |
|------------------------------|---------------------------|------------------------------------------------------|------------|----------|
| **RealityTest**              | `test_reality_testing.py` | `tests/reality_grounding/test_reality_test.py`       | 20         | 🔴 P0    |
| **ViabilityCheck**           | `test_reality_testing.py` | `tests/reality_grounding/test_viability_check.py`    | 20         | 🔴 P0    |
| **Prerequisites validation** | `test_reality_testing.py` | `tests/reality_grounding/test_prerequisites.py`      | 15         | 🔴 P0    |
| **PRERS coverage check**     | `test_reality_testing.py` | `tests/reality_grounding/test_prers_coverage.py`     | 15         | 🟠 P1    |
| **Stress thresholds**        | `test_reality_testing.py` | `tests/reality_grounding/test_stress_thresholds.py`  | 15         | 🟠 P1    |
| **Tool alignment**           | `test_reality_testing.py` | `tests/reality_grounding/test_tool_alignment.py`     | 15         | 🟠 P1    |
| **Ethical preemption**       | `test_reality_testing.py` | `tests/reality_grounding/test_ethical_preemption.py` | 15         | 🔴 P0    |

**Subtotal: ~115 tests**

---

### 4.3 — Social Model Tests

| Component                 | Source Tests           | Target File                                             | Test Count | Priority |
|---------------------------|------------------------|---------------------------------------------------------|------------|----------|
| **SocialModel**           | `test_social_model.py` | `tests/reality_grounding/test_social_model.py`          | 20         | 🔴 P0    |
| **Intent Classification** | `test_social_model.py` | `tests/reality_grounding/test_intent_classification.py` | 20         | 🔴 P0    |
| **Outcome Observation**   | `test_social_model.py` | `tests/reality_grounding/test_outcome_observation.py`   | 15         | 🟠 P1    |
| **A↔O coupling quality**  | `test_social_model.py` | `tests/reality_grounding/test_ao_coupling.py`           | 15         | 🟠 P1    |
| **PRER-2/6 integration**  | `test_social_model.py` | `tests/reality_grounding/test_prer2_6_integration.py`   | 10         | 🟠 P1    |

**Subtotal: ~80 tests**

---

### 4.4 — SOUL Manager Tests

| Component            | Source Tests           | Target File                                        | Test Count | Priority |
|----------------------|------------------------|----------------------------------------------------|------------|----------|
| **SOULManager**      | `test_soul_manager.py` | `tests/reality_grounding/test_soul_manager.py`     | 20         | 🔴 P0    |
| **Signature Drift**  | `test_soul_manager.py` | `tests/reality_grounding/test_signature_drift.py`  | 20         | 🔴 P0    |
| **Evolution Vector** | `test_soul_manager.py` | `tests/reality_grounding/test_evolution_vector.py` | 15         | 🔴 P0    |
| **PRERS Modulation** | `test_soul_manager.py` | `tests/reality_grounding/test_prers_modulation.py` | 15         | 🟠 P1    |
| **Identity Anchors** | `test_soul_manager.py` | `tests/reality_grounding/test_identity_anchors.py` | 15         | 🟠 P1    |

**Subtotal: ~85 tests**

---

### 4.5 — Coupling Monitor & Factory Tests

| Component               | Source Tests               | Target File                                           | Test Count | Priority |
|-------------------------|----------------------------|-------------------------------------------------------|------------|----------|
| **CouplingMonitor**     | `test_coupling_monitor.py` | `tests/reality_grounding/test_coupling_monitor.py`    | 25         | 🔴 P0    |
| **Formation Rate**      | `test_coupling_monitor.py` | `tests/reality_grounding/test_formation_rate.py`      | 15         | 🔴 P0    |
| **Priority Resolution** | `test_coupling_monitor.py` | `tests/reality_grounding/test_priority_resolution.py` | 15         | 🔴 P0    |
| **CouplingFactory**     | `test_coupling_factory.py` | `tests/reality_grounding/test_coupling_factory.py`    | 20         | 🔴 P0    |
| **Coupling creation**   | `test_coupling_factory.py` | `tests/reality_grounding/test_coupling_creation.py`   | 15         | 🟠 P1    |

**Subtotal: ~90 tests**

---

### 4.6 — Stress Detector Tests (3 Channels)

| Component                       | Source Tests              | Target File                                       | Test Count | Priority |
|---------------------------------|---------------------------|---------------------------------------------------|------------|----------|
| **StressDetector**              | `test_stress_detector.py` | `tests/reality_grounding/test_stress_detector.py` | 20         | 🔴 P0    |
| **A_W Channel**                 | `test_stress_detector.py` | `tests/reality_grounding/test_aw_channel.py`      | 20         | 🔴 P0    |
| **A_O Channel**                 | `test_stress_detector.py` | `tests/reality_grounding/test_ao_channel.py`      | 20         | 🔴 P0    |
| **A_A Channel**                 | `test_stress_detector.py` | `tests/reality_grounding/test_aa_channel.py`      | 20         | 🔴 P0    |
| **ARC-AGI-3 Action Efficiency** | `test_stress_detector.py` | `tests/reality_grounding/test_arc_agi3.py`        | 15         | 🔴 P0    |
| **Cooldown / Anti-flapping**    | `test_stress_detector.py` | `tests/reality_grounding/test_cooldown.py`        | 15         | 🟠 P1    |
| **Priority Resolution**         | `test_stress_detector.py` | `tests/reality_grounding/test_stress_priority.py` | 15         | 🟠 P1    |

**Subtotal: ~125 tests**

---

### 4.7 — Free Energy & Predictive Tests

| Component                    | Source Tests                                              | Target File                                            | Test Count | Priority |
|------------------------------|-----------------------------------------------------------|--------------------------------------------------------|------------|----------|
| **Free Energy Metric**       | `test_free_energy_metric.py`                              | `tests/reality_grounding/test_free_energy_metric.py`   | 10         | 🔴 P0    |
| **ExpectedFreeEnergy**       | `test_expected_free_energy.py`, `test_epistemic_goals.py` | `tests/reality_grounding/test_expected_free_energy.py` | 25         | 🔴 P0    |
| **Precision Weighting**      | `test_precision_weighting.py`                             | `tests/reality_grounding/test_precision_weighting.py`  | 10         | 🔴 P0    |
| **PredictStep + Generative** | `test_predict_step_generative.py`                         | `tests/reality_grounding/test_predict_generative.py`   | 20         | 🔴 P0    |

**Subtotal: ~65 tests**

---

### 4.8 — Rumination & Self-Efficacy Tests

| Component                  | Source Tests                     | Target File                                            | Test Count | Priority |
|----------------------------|----------------------------------|--------------------------------------------------------|------------|----------|
| **Rumination Detection**   | `test_rumination_detection.py`   | `tests/reality_grounding/test_rumination_detection.py` | 20         | 🟠 P1    |
| **Self-Efficacy Tracking** | `test_self_efficacy_tracking.py` | `tests/reality_grounding/test_self_efficacy.py`        | 15         | 🟠 P1    |
| **Bandura Mastery**        | `test_self_efficacy_tracking.py` | `tests/reality_grounding/test_bandura_mastery.py`      | 15         | 🟠 P1    |

**Subtotal: ~50 tests**

---

### 4.9 — Counterfactual & Validation Tests

| Component               | Source Tests               | Target File                                        | Test Count | Priority |
|-------------------------|----------------------------|----------------------------------------------------|------------|----------|
| **CounterfactualPatch** | `test_counterfactual.py`   | `tests/reality_grounding/test_counterfactual.py`   | 30         | 🔴 P0    |
| **Mayumi Review**       | `test_counterfactual.py`   | `tests/reality_grounding/test_mayumi_review.py`    | 20         | 🟠 P1    |
| **ValidationSuite**     | `test_validation_suite.py` | `tests/reality_grounding/test_validation_suite.py` | 20         | 🟠 P1    |

**Subtotal: ~70 tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/autonomy-core/tests/
├── reality_grounding/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_thought_vector.py
│   ├── test_apperception_layer.py
│   ├── test_self_awareness.py
│   ├── test_ground_alignment.py
│   ├── test_apperceptive_mass.py
│   ├── test_apparception_generative.py
│   ├── test_reality_test.py
│   ├── test_viability_check.py
│   ├── test_prerequisites.py
│   ├── test_prers_coverage.py
│   ├── test_stress_thresholds.py
│   ├── test_tool_alignment.py
│   ├── test_ethical_preemption.py
│   ├── test_social_model.py
│   ├── test_intent_classification.py
│   ├── test_outcome_observation.py
│   ├── test_ao_coupling.py
│   ├── test_prer2_6_integration.py
│   ├── test_soul_manager.py
│   ├── test_signature_drift.py
│   ├── test_evolution_vector.py
│   ├── test_prers_modulation.py
│   ├── test_identity_anchors.py
│   ├── test_coupling_monitor.py
│   ├── test_formation_rate.py
│   ├── test_priority_resolution.py
│   ├── test_coupling_factory.py
│   ├── test_coupling_creation.py
│   ├── test_stress_detector.py
│   ├── test_aw_channel.py
│   ├── test_ao_channel.py
│   ├── test_aa_channel.py
│   ├── test_arc_agi3.py
│   ├── test_cooldown.py
│   ├── test_stress_priority.py
│   ├── test_free_energy_metric.py
│   ├── test_expected_free_energy.py
│   ├── test_precision_weighting.py
│   ├── test_predict_generative.py
│   ├── test_rumination_detection.py
│   ├── test_self_efficacy.py
│   ├── test_bandura_mastery.py
│   ├── test_counterfactual.py
│   ├── test_mayumi_review.py
│   └── test_validation_suite.py
├── test_stress.py                      # EXTEND
├── test_phi_monitor.py                 # KEEP
├── test_phi_feedback_gate.py           # KEEP
└── test_temporal_dream.py              # KEEP
```

---

## 📋 Implementation Order

| Phase   | Week     | Tasks                        | Test Files                                                                                                                                                                                |
|---------|----------|------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **4.1** | Week 1   | Apperception Layer           | `test_thought_vector.py`, `test_apperception_layer.py`, `test_self_awareness.py`, `test_ground_alignment.py`, `test_apperceptive_mass.py`, `test_apparception_generative.py`              |
| **4.2** | Week 1   | Reality Testing Layer        | `test_reality_test.py`, `test_viability_check.py`, `test_prerequisites.py`, `test_prers_coverage.py`, `test_stress_thresholds.py`, `test_tool_alignment.py`, `test_ethical_preemption.py` |
| **4.3** | Week 1-2 | Social Model                 | `test_social_model.py`, `test_intent_classification.py`, `test_outcome_observation.py`, `test_ao_coupling.py`, `test_prer2_6_integration.py`                                              |
| **4.4** | Week 2   | SOUL Manager                 | `test_soul_manager.py`, `test_signature_drift.py`, `test_evolution_vector.py`, `test_prers_modulation.py`, `test_identity_anchors.py`                                                     |
| **4.5** | Week 2   | Coupling Monitor & Factory   | `test_coupling_monitor.py`, `test_formation_rate.py`, `test_priority_resolution.py`, `test_coupling_factory.py`, `test_coupling_creation.py`                                              |
| **4.6** | Week 2   | Stress Detector (3 channels) | `test_stress_detector.py`, `test_aw_channel.py`, `test_ao_channel.py`, `test_aa_channel.py`, `test_arc_agi3.py`, `test_cooldown.py`, `test_stress_priority.py`                            |
| **4.7** | Week 2-3 | Free Energy & Predictive     | `test_free_energy_metric.py`, `test_expected_free_energy.py`, `test_precision_weighting.py`, `test_predict_generative.py`                                                                 |
| **4.8** | Week 3   | Rumination & Self-Efficacy   | `test_rumination_detection.py`, `test_self_efficacy.py`, `test_bandura_mastery.py`                                                                                                        |
| **4.9** | Week 3   | Counterfactual & Validation  | `test_counterfactual.py`, `test_mayumi_review.py`, `test_validation_suite.py`                                                                                                             |

---

## 🎯 Definition of Done for Phase 4 Tests

- [ ] ApperceptionLayer with ThoughtVector, self-awareness, ground alignment tested (≥105 tests)
- [ ] RealityTestingLayer with all 7 viability factors tested (≥115 tests)
- [ ] SocialModel with intent classification + outcome observation tested (≥80 tests)
- [ ] SOULManager with signature drift, evolution vector, PRERS modulation tested (≥85 tests)
- [ ] CouplingMonitor + CouplingFactory tested (≥90 tests)
- [ ] StressDetector 3 channels (A_W, A_O, A_A) + ARC-AGI-3 tested (≥125 tests)
- [ ] Free energy metric + ExpectedFreeEnergy + Precision weighting tested (≥65 tests)
- [ ] Rumination detection + Bandura self-efficacy tested (≥50 tests)
- [ ] CounterfactualPatch + Mayumi Review + ValidationSuite tested (≥70 tests)
- [ ] **Total test count target: ~785 tests** (all passing)
- [ ] Coverage >85% on all reality grounding modules

---

## 📋 Key Fixtures Needed (reality_grounding/conftest.py)

```python
# Apperception fixtures
@pytest.fixture
def apperception_layer() -> ApperceptionLayer:
    return ApperceptionLayer(dim=32)

@pytest.fixture
def thought_vector() -> ThoughtVector:
    return ThoughtVector(direction=np.ones(32), magnitude=0.8, persistence=0.5, ground_alignment=0.9, birth_step=1, metadata={})

# Reality Testing fixtures
@pytest.fixture
def reality_test() -> RealityTest:
    return RealityTest()

@pytest.fixture
def viability_check() -> ViabilityCheck:
    return ViabilityCheck()

# Social Model fixtures
@pytest.fixture
def social_model() -> SocialModel:
    return SocialModel()

# SOUL fixtures
@pytest.fixture
def soul_manager() -> SOULManager:
    return SOULManager()

# Coupling fixtures
@pytest.fixture
def coupling_monitor() -> CouplingMonitor:
    return CouplingMonitor(config=None, identity_store=None, soul_manager=None)

@pytest.fixture
def coupling_factory() -> CouplingFactory:
    return CouplingFactory()

# Stress fixtures
@pytest.fixture
def stress_detector() -> CouplingStressDetector:
    return CouplingStressDetector(config=None)

# Free Energy fixtures
@pytest.fixture
def expected_free_energy() -> ExpectedFreeEnergy:
    return ExpectedFreeEnergy()

# Counterfactual fixtures
@pytest.fixture
def counterfactual_patch() -> CounterfactualPatch:
    return CounterfactualPatch()
```

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 4 Tests*