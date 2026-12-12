# Phase 5 Tests Plan: Dream Cycle Merge (eidos runtime + coupling-arch extensions)

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/identity/tests/`, `/home/erika/projects/eidos/services/autonomy-core/tests/`  
**Related Migration Plan:** `DREAM_CYCLE_MERGE_SUBPLAN.md`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Source Tests (Dream Cycle)

| Test File                             | Tests | Covers                  | Target Service |
|---------------------------------------|-------|-------------------------|----------------|
| `test_dream_cycle.py`                 | ~25   | DreamCycle core         | identity       |
| `test_autonomous_loop.py` (DreamStep) | ~15   | DreamStep               | autonomy-core  |
| `test_autonomous_loop.py` (VoiceStep) | ~15   | VoiceStep               | identity       |
| `test_voice_identity.py`              | ~30   | VoiceIdentityStore      | identity       |
| `test_voice_safety_check.py`          | ~20   | VoiceSafetyMonitor      | identity       |
| `test_voice_deliberation.py`          | ~25   | Bicameral deliberation  | identity       |
| `test_identity_summarize.py`          | ~30   | Identity snapshot       | identity       |
| `test_b10_voice_scheme.py`            | ~35   | Voice scheme            | identity       |
| `test_m13_identity.py`                | ~40   | Identity lifecycle      | identity       |
| `test_m19_lifecycle_identity.py`      | ~40   | Lifecycle identity      | identity       |
| `test_m29_identity_guard.py`          | ~25   | Identity guard          | identity       |
| `test_m33_hybrid_mirror.py`           | ~20   | Hybrid mirror           | identity       |
| `test_offline_crystallization.py`     | ~25   | Offline crystallization | identity       |
| `test_r02_daemon_autostart.py`        | ~15   | Daemon autostart        | autonomy-core  |

**Total: ~360 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File                | Covers                                                                                             | Action                |
|--------------------------|----------------------------------------------------------------------------------------------------|-----------------------|
| `test_temporal_dream.py` | Dream cycle runtime (NREM, REM, Postmortem, Mental Model Audit, PRERS↔Φ, Ghost Anchors, Bicameral) | KEEP + extend         |
| `test_core.py`           | AutonomousCore                                                                                     | Extend with DreamStep |
| `test_integration.py`    | E2E integration                                                                                    | Extend                |

---

## 🎯 Phase 5 Test Plan

### 5.1 — Dream Cycle Core (eidos Runtime — KEEP)

| Component                  | Source Tests                                           | Target File                                    | Test Count | Priority |
|----------------------------|--------------------------------------------------------|------------------------------------------------|------------|----------|
| **NREM Phase**             | `test_temporal_dream.py`                               | `tests/dream_cycle/test_nrem_phase.py`         | 20         | 🔴 P0    |
| **REM Phase (MICE)**       | `test_temporal_dream.py`                               | `tests/dream_cycle/test_rem_phase.py`          | 20         | 🔴 P0    |
| **Postmortem**             | `test_temporal_dream.py`                               | `tests/dream_cycle/test_postmortem.py`         | 15         | 🔴 P0    |
| **Mental Model Audit**     | `test_temporal_dream.py`                               | `tests/dream_cycle/test_mental_model_audit.py` | 20         | 🔴 P0    |
| **PRERS↔Φ Feedback**       | `test_temporal_dream.py`                               | `tests/dream_cycle/test_prers_phi_feedback.py` | 15         | 🔴 P0    |
| **Ghost Anchors**          | `test_temporal_dream.py`                               | `tests/dream_cycle/test_ghost_anchors.py`      | 15         | 🔴 P0    |
| **Bicameral Deliberation** | `test_temporal_dream.py`, `test_voice_deliberation.py` | `tests/dream_cycle/test_bicameral.py`          | 25         | 🔴 P0    |
| **SOUL.md Patches**        | `test_temporal_dream.py`                               | `tests/dream_cycle/test_soul_patches.py`       | 15         | 🔴 P0    |

**Subtotal: ~145 tests (keep + extend)**

---

### 5.2 — Voice Identity Store (MIGRATE — P0)

| Component              | Source Tests             | Target File                                        | Test Count | Priority |
|------------------------|--------------------------|----------------------------------------------------|------------|----------|
| **VoiceIdentityStore** | `test_voice_identity.py` | `tests/dream_cycle/test_voice_identity_store.py`   | 30         | 🔴 P0    |
| **Voice profiles**     | `test_voice_identity.py` | `tests/dream_cycle/test_voice_profiles.py`         | 15         | 🔴 P0    |
| **Coupling maps**      | `test_voice_identity.py` | `tests/dream_cycle/test_coupling_maps.py`          | 15         | 🔴 P0    |
| **SOUL integration**   | `test_voice_identity.py` | `tests/dream_cycle/test_voice_soul_integration.py` | 15         | 🔴 P0    |

**Subtotal: ~75 tests**

---

### 5.3 — Voice Safety Monitor (MIGRATE — P1)

| Component                      | Source Tests                          | Target File                                      | Test Count | Priority |
|--------------------------------|---------------------------------------|--------------------------------------------------|------------|----------|
| **VoiceSafetyMonitor**         | `test_voice_safety_check.py`          | `tests/dream_cycle/test_voice_safety_monitor.py` | 20         | 🟠 P1    |
| **Lucidity Check**             | `test_voice_safety_check.py`          | `tests/dream_cycle/test_lucidity_check.py`       | 15         | 🟠 P1    |
| **Safety thresholds**          | `test_voice_safety_check.py`          | `tests/dream_cycle/test_safety_thresholds.py`    | 10         | 🟠 P1    |
| **Integration with DreamStep** | `test_autonomous_loop.py` (DreamStep) | `tests/dream_cycle/test_dreamstep_safety.py`     | 15         | 🟠 P1    |

**Subtotal: ~60 tests**

---

### 5.4 — Rewiring Controller (MIGRATE — P1)

| Component                   | Source Tests                          | Target File                                     | Test Count | Priority |
|-----------------------------|---------------------------------------|-------------------------------------------------|------------|----------|
| **RewiringController**      | `test_autonomous_loop.py` (VoiceStep) | `tests/dream_cycle/test_rewiring_controller.py` | 20         | 🟠 P1    |
| **Propose rewire**          | `test_autonomous_loop.py`             | `tests/dream_cycle/test_propose_rewire.py`      | 15         | 🟠 P1    |
| **Validate rewire**         | `test_autonomous_loop.py`             | `tests/dream_cycle/test_validate_rewire.py`     | 15         | 🟠 P1    |
| **SOULManager integration** | `test_autonomous_loop.py`             | `tests/dream_cycle/test_rewiring_soul.py`       | 10         | 🟠 P1    |

**Subtotal: ~60 tests**

---

### 5.5 — Counterfactual Patch + Mayumi Review (MIGRATE — P1)

| Component                  | Source Tests             | Target File                                      | Test Count | Priority |
|----------------------------|--------------------------|--------------------------------------------------|------------|----------|
| **CounterfactualPatch**    | `test_counterfactual.py` | `tests/dream_cycle/test_counterfactual_patch.py` | 25         | 🟠 P1    |
| **Mayumi Review Gate**     | `test_counterfactual.py` | `tests/dream_cycle/test_mayumi_review.py`        | 20         | 🟠 P1    |
| **PRERS-based scoring**    | `test_counterfactual.py` | `tests/dream_cycle/test_prers_scoring.py`        | 15         | 🟠 P1    |
| **Ethical_A_O constraint** | `test_counterfactual.py` | `tests/dream_cycle/test_ethical_constraint.py`   | 10         | 🟠 P1    |

**Subtotal: ~70 tests**

---

### 5.6 — Psychometric Validation (MIGRATE — P2)

| Component                   | Source Tests                     | Target File                                       | Test Count | Priority |
|-----------------------------|----------------------------------|---------------------------------------------------|------------|----------|
| **IRT Calibration**         | `test_validate_psychometrics.py` | `tests/dream_cycle/test_irt_calibration.py`       | 20         | 🟢 P2    |
| **Reliability (α, ω, DIF)** | `test_validate_psychometrics.py` | `tests/dream_cycle/test_reliability.py`           | 20         | 🟢 P2    |
| **Test Battery**            | `test_validate_psychometrics.py` | `tests/dream_cycle/test_test_battery.py`          | 15         | 🟢 P2    |
| **Dashboard Enhancement**   | `test_validate_psychometrics.py` | `tests/dream_cycle/test_dashboard_enhancement.py` | 15         | 🟢 P2    |

**Subtotal: ~65 tests**

---

### 5.7 — Offline Crystallization (MIGRATE — P2)

| Component                 | Source Tests                      | Target File                                      | Test Count | Priority |
|---------------------------|-----------------------------------|--------------------------------------------------|------------|----------|
| **WhiteNoiseField**       | `test_offline_crystallization.py` | `tests/dream_cycle/test_white_noise_field.py`    | 20         | 🟢 P2    |
| **MICE crystallization**  | `test_offline_crystallization.py` | `tests/dream_cycle/test_mice_crystallization.py` | 20         | 🟢 P2    |
| **SOUL.md evolution log** | `test_offline_crystallization.py` | `tests/dream_cycle/test_evolution_log.py`        | 15         | 🟢 P2    |

**Subtotal: ~55 tests**

---

### 5.8 — Identity Snapshot (MIGRATE — P2)

| Component                        | Source Tests                 | Target File                                       | Test Count | Priority |
|----------------------------------|------------------------------|---------------------------------------------------|------------|----------|
| **Identity Snapshot Generation** | `test_identity_summarize.py` | `tests/dream_cycle/test_identity_snapshot.py`     | 25         | 🟢 P2    |
| **Cross-voice synthesis**        | `test_identity_summarize.py` | `tests/dream_cycle/test_cross_voice_synthesis.py` | 20         | 🟢 P2    |
| **PRERS delta tracking**         | `test_identity_summarize.py` | `tests/dream_cycle/test_prers_delta.py`           | 15         | 🟢 P2    |
| **Voice signature persistence**  | `test_identity_summarize.py` | `tests/dream_cycle/test_voice_signature.py`       | 15         | 🟢 P2    |

**Subtotal: ~75 tests**

---

### 5.9 — Voice Scheme & Lifecycle (MIGRATE — P1)

| Component                    | Source Tests                     | Target File                                    | Test Count | Priority |
|------------------------------|----------------------------------|------------------------------------------------|------------|----------|
| **Voice Scheme (B10)**       | `test_b10_voice_scheme.py`       | `tests/dream_cycle/test_voice_scheme.py`       | 30         | 🟠 P1    |
| **Lifecycle Identity (M13)** | `test_m13_identity.py`           | `tests/dream_cycle/test_lifecycle_identity.py` | 35         | 🟠 P1    |
| **Lifecycle Identity (M19)** | `test_m19_lifecycle_identity.py` | `tests/dream_cycle/test_m19_lifecycle.py`      | 35         | 🟠 P1    |
| **Identity Guard (M29)**     | `test_m29_identity_guard.py`     | `tests/dream_cycle/test_identity_guard.py`     | 25         | 🟠 P1    |
| **Hybrid Mirror (M33)**      | `test_m33_hybrid_mirror.py`      | `tests/dream_cycle/test_hybrid_mirror.py`      | 20         | 🟢 P2    |

**Subtotal: ~145 tests**

---

### 5.10 — Integration Tests

| Test                      | Source                            | Target File                                     | Test Count | Priority |
|---------------------------|-----------------------------------|-------------------------------------------------|------------|----------|
| **Full Dream Cycle E2E**  | `test_temporal_dream.py`          | `tests/dream_cycle/test_full_dream_cycle.py`    | 20         | 🔴 P0    |
| **DreamStep + VoiceStep** | `test_autonomous_loop.py`         | `tests/dream_cycle/test_dreamstep_voicestep.py` | 15         | 🟠 P1    |
| **Rewiring + Safety**     | `test_autonomous_loop.py`         | `tests/dream_cycle/test_rewiring_safety.py`     | 15         | 🟠 P1    |
| **Offline + Online**      | `test_offline_crystallization.py` | `tests/dream_cycle/test_offline_online.py`      | 15         | 🟢 P2    |
| **Daemon Autostart**      | `test_r02_daemon_autostart.py`    | `tests/dream_cycle/test_daemon_autostart.py`    | 15         | 🟠 P1    |

**Subtotal: ~80 tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/identity/tests/
├── dream_cycle/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_nrem_phase.py
│   ├── test_rem_phase.py
│   ├── test_postmortem.py
│   ├── test_mental_model_audit.py
│   ├── test_prers_phi_feedback.py
│   ├── test_ghost_anchors.py
│   ├── test_bicameral.py
│   ├── test_soul_patches.py
│   ├── test_voice_identity_store.py
│   ├── test_voice_profiles.py
│   ├── test_coupling_maps.py
│   ├── test_voice_soul_integration.py
│   ├── test_voice_safety_monitor.py
│   ├── test_lucidity_check.py
│   ├── test_safety_thresholds.py
│   ├── test_dreamstep_safety.py
│   ├── test_rewiring_controller.py
│   ├── test_propose_rewire.py
│   ├── test_validate_rewire.py
│   ├── test_rewiring_soul.py
│   ├── test_counterfactual_patch.py
│   ├── test_mayumi_review.py
│   ├── test_prers_scoring.py
│   ├── test_ethical_constraint.py
│   ├── test_irt_calibration.py
│   ├── test_reliability.py
│   ├── test_test_battery.py
│   ├── test_dashboard_enhancement.py
│   ├── test_white_noise_field.py
│   ├── test_mice_crystallization.py
│   ├── test_evolution_log.py
│   ├── test_identity_snapshot.py
│   ├── test_cross_voice_synthesis.py
│   ├── test_prers_delta.py
│   ├── test_voice_signature.py
│   ├── test_voice_scheme.py
│   ├── test_lifecycle_identity.py
│   ├── test_m19_lifecycle.py
│   ├── test_identity_guard.py
│   ├── test_hybrid_mirror.py
│   ├── test_full_dream_cycle.py
│   ├── test_dreamstep_voicestep.py
│   ├── test_rewiring_safety.py
│   ├── test_offline_online.py
│   └── test_daemon_autostart.py
└── test_temporal_dream.py                  # KEEP + extend
```

---

## 📋 Implementation Order

| Phase    | Week     | Tasks                         | Test Files                                                                                                                                                                                        |
|----------|----------|-------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **5.1**  | Week 1   | Dream Cycle Core (KEEP)       | `test_nrem_phase.py`, `test_rem_phase.py`, `test_postmortem.py`, `test_mental_model_audit.py`, `test_prers_phi_feedback.py`, `test_ghost_anchors.py`, `test_bicameral.py`, `test_soul_patches.py` |
| **5.2**  | Week 1   | Voice Identity Store (P0)     | `test_voice_identity_store.py`, `test_voice_profiles.py`, `test_coupling_maps.py`, `test_voice_soul_integration.py`                                                                               |
| **5.3**  | Week 1-2 | Voice Safety Monitor (P1)     | `test_voice_safety_monitor.py`, `test_lucidity_check.py`, `test_safety_thresholds.py`, `test_dreamstep_safety.py`                                                                                 |
| **5.4**  | Week 2   | Rewiring Controller (P1)      | `test_rewiring_controller.py`, `test_propose_rewire.py`, `test_validate_rewire.py`, `test_rewiring_soul.py`                                                                                       |
| **5.5**  | Week 2   | Counterfactual + Mayumi (P1)  | `test_counterfactual_patch.py`, `test_mayumi_review.py`, `test_prers_scoring.py`, `test_ethical_constraint.py`                                                                                    |
| **5.6**  | Week 2-3 | Psychometric Validation (P2)  | `test_irt_calibration.py`, `test_reliability.py`, `test_test_battery.py`, `test_dashboard_enhancement.py`                                                                                         |
| **5.7**  | Week 3   | Offline Crystallization (P2)  | `test_white_noise_field.py`, `test_mice_crystallization.py`, `test_evolution_log.py`                                                                                                              |
| **5.8**  | Week 3   | Identity Snapshot (P2)        | `test_identity_snapshot.py`, `test_cross_voice_synthesis.py`, `test_prers_delta.py`, `test_voice_signature.py`                                                                                    |
| **5.9**  | Week 3   | Voice Scheme & Lifecycle (P1) | `test_voice_scheme.py`, `test_lifecycle_identity.py`, `test_m19_lifecycle.py`, `test_identity_guard.py`, `test_hybrid_mirror.py`                                                                  |
| **5.10** | Week 3   | Integration                   | `test_full_dream_cycle.py`, `test_dreamstep_voicestep.py`, `test_rewiring_safety.py`, `test_offline_online.py`, `test_daemon_autostart.py`                                                        |

---

## 🎯 Definition of Done for Phase 5 Tests

- [ ] Dream Cycle core (KEEP) all 8 phases tested (≥145 tests)
- [ ] VoiceIdentityStore tested (≥75 tests)
- [ ] VoiceSafetyMonitor + Lucidity Check tested (≥60 tests)
- [ ] RewiringController tested (≥60 tests)
- [ ] CounterfactualPatch + Mayumi Review tested (≥70 tests)
- [ ] Psychometric validation (IRT, reliability, test battery) tested (≥65 tests)
- [ ] Offline crystallization (WhiteNoiseField, MICE, SOUL.md) tested (≥55 tests)
- [ ] Identity snapshot + cross-voice synthesis tested (≥75 tests)
- [ ] Voice scheme + lifecycle + identity guard tested (≥145 tests)
- [ ] Full E2E integration tests pass (≥80 tests)
- [ ] **Total test count target: ~830 tests** (all passing)
- [ ] Coverage >85% on all dream cycle modules

---

## 📋 Key Fixtures Needed (dream_cycle/conftest.py)

```python
# Dream Cycle fixtures
@pytest.fixture
def dream_cycle() -> DreamCycle:
    return DreamCycle()

@pytest.fixture
def nrem_phase() -> NREMPhase:
    return NREMPhase()

@pytest.fixture
def rem_phase() -> REMPhase:
    return REMPhase()

# Voice fixtures
@pytest.fixture
def voice_identity_store() -> VoiceIdentityStore:
    return VoiceIdentityStore()

@pytest.fixture
def voice_safety_monitor() -> VoiceSafetyMonitor:
    return VoiceSafetyMonitor()

# Rewiring fixtures
@pytest.fixture
def rewiring_controller() -> RewiringController:
    return RewiringController()

# Counterfactual fixtures
@pytest.fixture
def counterfactual_patch() -> CounterfactualPatch:
    return CounterfactualPatch()

@pytest.fixture
def mayumi_review() -> MayumiReview:
    return MayumiReview()

# Crystallization fixtures
@pytest.fixture
def white_noise_field() -> WhiteNoiseField:
    return WhiteNoiseField()

# Identity fixtures
@pytest.fixture
def identity_snapshot() -> IdentitySnapshot:
    return IdentitySnapshot()

# System state
@pytest.fixture
def system_state() -> SystemState:
    return SystemState(...)
```

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 5 Tests*