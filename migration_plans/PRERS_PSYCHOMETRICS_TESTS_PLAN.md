# Phase 6 Tests Plan: PRERS & Psychometrics Migration

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/prers-service/tests/`, `/home/erika/projects/eidos/services/autonomy-core/tests/`  
**Related Migration Plan:** `PRERS_PSYCHOMETRICS_MIGRATION_PLAN.md`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Source Tests (PRERS & Psychometrics)

| Test File | Tests | Covers | Target Service |
|-----------|-------|--------|----------------|
| `test_prers.py` | ~40 | PRERS core (11 dimensions, 30+ items) | prers-service |
| `test_prers_adapter.py` | ~20 | PRERS Adapter | prers-service |
| `test_psychometric_validation.py` | ~45 | IRT, Reliability, Test Battery | prers-service |
| `test_validate_psychometrics.py` | ~20 | Validation | prers-service |
| `test_m13_bank_adapter.py` | ~25 | Item Bank Adapter | prers-service |
| `test_m22_queue_drain.py` | ~15 | Queue drain | prers-service |
| `test_m29_identity_guard.py` | ~25 | Identity guard | prers-service |
| `test_m33_hybrid_mirror.py` | ~20 | Hybrid mirror | prers-service |
| `test_uways_profiling.py` | ~25 | U-ways profiling | prers-service |
| `test_a02_param_schema.py` | ~15 | Param schema | prers-service |
| `test_autonomous_loop.py` (PRERS integration) | ~20 | PRERS in autonomous loop | autonomy-core |

**Total: ~270 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File | Covers | Action |
|-----------|--------|--------|
| `test_prers_validation.py` | PRERS validation | Extend with full psychometrics |
| `test_core.py` | AutonomousCore | Extend with PRERS baseline |

---

## 🎯 Phase 6 Test Plan

### 6.1 — PRERS Core Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **PRERS Dimensions (11)** | `test_prers.py` | `tests/prers/test_dimensions.py` | 30 | 🔴 P0 |
| **PRERS Items (30+)** | `test_prers.py` | `tests/prers/test_items.py` | 30 | 🔴 P0 |
| **IRT Parameters (a, b, c)** | `test_prers.py` | `tests/prers/test_irt_params.py` | 20 | 🔴 P0 |
| **Response Scoring** | `test_prers.py` | `tests/prers/test_scoring.py` | 20 | 🔴 P0 |
| **Dimension Aggregation** | `test_prers.py` | `tests/prers/test_aggregation.py` | 15 | 🔴 P0 |
| **PRERS-11 (coupling_coherence)** | `test_prers.py` | `tests/prers/test_prer11_coupling.py` | 15 | 🔴 P0 |

**Subtotal: ~130 tests**

---

### 6.2 — PRERS Adapter Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **PRERSAdapter** | `test_prers_adapter.py` | `tests/prers/test_adapter.py` | 20 | 🔴 P0 |
| **Baseline Collection** | `test_prers_adapter.py` | `tests/prers/test_baseline_collection.py` | 15 | 🔴 P0 |
| **Evolution Tracking** | `test_prers_adapter.py` | `tests/prers/test_evolution_tracking.py` | 15 | 🔴 P0 |
| **Integration with AutonomousCore** | `test_autonomous_loop.py` | `tests/prers/test_autonomous_integration.py` | 20 | 🔴 P0 |

**Subtotal: ~70 tests**

---

### 6.3 — IRT Calibration Tests (MML-EM)

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **MML-EM Algorithm** | `test_psychometric_validation.py` | `tests/prers/test_mml_em.py` | 25 | 🔴 P0 |
| **Discrimination (a)** | `test_psychometric_validation.py` | `tests/prers/test_discrimination.py` | 15 | 🔴 P0 |
| **Difficulty (b)** | `test_psychometric_validation.py` | `tests/prers/test_difficulty.py` | 15 | 🔴 P0 |
| **Guessing (c)** | `test_psychometric_validation.py` | `tests/prers/test_guessing.py` | 10 | 🟠 P1 |
| **Convergence Criteria** | `test_psychometric_validation.py` | `tests/prers/test_convergence.py` | 10 | 🟠 P1 |
| **Standard Errors** | `test_psychometric_validation.py` | `tests/prers/test_standard_errors.py` | 10 | 🟠 P1 |

**Subtotal: ~85 tests**

---

### 6.4 — Reliability Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **Cronbach's α** | `test_psychometric_validation.py` | `tests/prers/test_cronbach_alpha.py` | 15 | 🔴 P0 |
| **McDonald's ω** | `test_psychometric_validation.py` | `tests/prers/test_mcdonald_omega.py` | 15 | 🔴 P0 |
| **DIF Detection** | `test_psychometric_validation.py` | `tests/prers/test_dif_detection.py` | 20 | 🔴 P0 |
| **SEM (Standard Error of Measurement)** | `test_psychometric_validation.py` | `tests/prers/test_sem.py` | 15 | 🔴 P0 |
| **ICC (Intraclass Correlation)** | `test_psychometric_validation.py` | `tests/prers/test_icc.py` | 15 | 🟠 P1 |
| **Test-Retest Reliability** | `test_psychometric_validation.py` | `tests/prers/test_test_retest.py` | 15 | 🟠 P1 |

**Subtotal: ~95 tests**

---

### 6.5 — Test Battery Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **Test Battery Structure** | `test_psychometric_validation.py` | `tests/prers/test_battery_structure.py` | 15 | 🔴 P0 |
| **Adaptive Testing** | `test_psychometric_validation.py` | `tests/prers/test_adaptive_testing.py` | 20 | 🔴 P0 |
| **Item Selection** | `test_psychometric_validation.py` | `tests/prers/test_item_selection.py` | 15 | 🟠 P1 |
| **Score Precision** | `test_psychometric_validation.py` | `tests/prers/test_score_precision.py` | 15 | 🟠 P1 |
| **Completion Criteria** | `test_psychometric_validation.py` | `tests/prers/test_completion.py` | 10 | 🟠 P1 |

**Subtotal: ~75 tests**

---

### 6.6 — Dashboard Enhancement Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **Dashboard Visualization** | `test_validate_psychometrics.py` | `tests/prers/test_dashboard_viz.py` | 15 | 🟠 P1 |
| **Real-time Updates** | `test_validate_psychometrics.py` | `tests/prers/test_realtime_updates.py` | 15 | 🟠 P1 |
| **Historical Trends** | `test_validate_psychometrics.py` | `tests/prers/test_historical_trends.py` | 15 | 🟠 P1 |
| **Alert Thresholds** | `test_validate_psychometrics.py` | `tests/prers/test_alert_thresholds.py` | 10 | 🟠 P1 |
| **Export/Reporting** | `test_validate_psychometrics.py` | `tests/prers/test_export_reporting.py` | 10 | 🟢 P2 |

**Subtotal: ~65 tests**

---

### 6.7 — Item Bank Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **Item Bank Adapter** | `test_m13_bank_adapter.py` | `tests/prers/test_item_bank_adapter.py` | 25 | 🔴 P0 |
| **Item CRUD** | `test_m13_bank_adapter.py` | `tests/prers/test_item_crud.py` | 20 | 🔴 P0 |
| **Item Versioning** | `test_m13_bank_adapter.py` | `tests/prers/test_item_versioning.py` | 15 | 🟠 P1 |
| **Item Calibration History** | `test_m13_bank_adapter.py` | `tests/prers/test_calibration_history.py` | 15 | 🟠 P1 |
| **Import/Export** | `test_m13_bank_adapter.py` | `tests/prers/test_import_export.py` | 10 | 🟠 P1 |

**Subtotal: ~85 tests**

---

### 6.8 — U-ways Profiling Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **U-ways Profiler** | `test_uways_profiling.py` | `tests/prers/test_uways_profiler.py` | 25 | 🟠 P1 |
| **Profile Generation** | `test_uways_profiling.py` | `tests/prers/test_profile_generation.py` | 20 | 🟠 P1 |
| **Coupling Mapping** | `test_uways_profiling.py` | `tests/prers/test_coupling_mapping.py` | 15 | 🟠 P1 |

**Subtotal: ~60 tests**

---

### 6.9 — Validation & Regression Tests

| Component | Source Tests | Target File | Test Count | Priority |
|-----------|-------------|-------------|------------|----------|
| **Psychometric Validation** | `test_validate_psychometrics.py` | `tests/prers/test_psychometric_validation.py` | 20 | 🔴 P0 |
| **Param Schema Validation** | `test_a02_param_schema.py` | `tests/prers/test_param_schema.py` | 15 | 🟠 P1 |
| **Queue Drain** | `test_m22_queue_drain.py` | `tests/prers/test_queue_drain.py` | 15 | 🟠 P1 |
| **Identity Guard** | `test_m29_identity_guard.py` | `tests/prers/test_identity_guard.py` | 20 | 🟠 P1 |
| **Hybrid Mirror** | `test_m33_hybrid_mirror.py` | `tests/prers/test_hybrid_mirror.py` | 15 | 🟢 P2 |

**Subtotal: ~85 tests**

---

### 6.10 — Integration Tests

| Test | Source | Target File | Test Count | Priority |
|------|--------|-------------|------------|----------|
| **Full PRERS Cycle** | `test_prers.py`, `test_psychometric_validation.py` | `tests/prers/test_full_cycle.py` | 20 | 🔴 P0 |
| **Baseline → Calibration → Dashboard** | `test_prers_adapter.py` | `tests/prers/test_baseline_calibration_dashboard.py` | 15 | 🔴 P0 |
| **AutonomousCore PRERS Integration** | `test_autonomous_loop.py` | `tests/prers/test_autonomous_integration.py` | 15 | 🔴 P0 |
| **PRERS ↔ Φ Feedback** | `test_temporal_dream.py` | `tests/prers/test_prers_phi_feedback.py` | 15 | 🔴 P0 |

**Subtotal: ~65 tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/prers-service/tests/
├── __init__.py
├── conftest.py
├── test_dimensions.py
├── test_items.py
├── test_irt_params.py
├── test_scoring.py
├── test_aggregation.py
├── test_prer11_coupling.py
├── test_adapter.py
├── test_baseline_collection.py
├── test_evolution_tracking.py
├── test_autonomous_integration.py
├── test_mml_em.py
├── test_discrimination.py
├── test_difficulty.py
├── test_guessing.py
├── test_convergence.py
├── test_standard_errors.py
├── test_cronbach_alpha.py
├── test_mcdonald_omega.py
├── test_dif_detection.py
├── test_sem.py
├── test_icc.py
├── test_test_retest.py
├── test_battery_structure.py
├── test_adaptive_testing.py
├── test_item_selection.py
├── test_score_precision.py
├── test_completion.py
├── test_dashboard_viz.py
├── test_realtime_updates.py
├── test_historical_trends.py
├── test_alert_thresholds.py
├── test_export_reporting.py
├── test_item_bank_adapter.py
├── test_item_crud.py
├── test_item_versioning.py
├── test_calibration_history.py
├── test_import_export.py
├── test_uways_profiler.py
├── test_profile_generation.py
├── test_coupling_mapping.py
├── test_psychometric_validation.py
├── test_param_schema.py
├── test_queue_drain.py
├── test_identity_guard.py
├── test_hybrid_mirror.py
├── test_full_cycle.py
├── test_baseline_calibration_dashboard.py
├── test_autonomous_integration.py
└── test_prers_phi_feedback.py
```

---

## 📋 Implementation Order

| Phase | Week | Tasks | Test Files |
|-------|------|-------|------------|
| **6.1** | Week 1 | PRERS Core | `test_dimensions.py`, `test_items.py`, `test_irt_params.py`, `test_scoring.py`, `test_aggregation.py`, `test_prer11_coupling.py` |
| **6.2** | Week 1 | PRERS Adapter | `test_adapter.py`, `test_baseline_collection.py`, `test_evolution_tracking.py`, `test_autonomous_integration.py` |
| **6.3** | Week 1-2 | IRT Calibration | `test_mml_em.py`, `test_discrimination.py`, `test_difficulty.py`, `test_guessing.py`, `test_convergence.py`, `test_standard_errors.py` |
| **6.4** | Week 2 | Reliability | `test_cronbach_alpha.py`, `test_mcdonald_omega.py`, `test_dif_detection.py`, `test_sem.py`, `test_icc.py`, `test_test_retest.py` |
| **6.5** | Week 2 | Test Battery | `test_battery_structure.py`, `test_adaptive_testing.py`, `test_item_selection.py`, `test_score_precision.py`, `test_completion.py` |
| **6.6** | Week 2-3 | Dashboard | `test_dashboard_viz.py`, `test_realtime_updates.py`, `test_historical_trends.py`, `test_alert_thresholds.py`, `test_export_reporting.py` |
| **6.7** | Week 3 | Item Bank | `test_item_bank_adapter.py`, `test_item_crud.py`, `test_item_versioning.py`, `test_calibration_history.py`, `test_import_export.py` |
| **6.8** | Week 3 | U-ways Profiling | `test_uways_profiler.py`, `test_profile_generation.py`, `test_coupling_mapping.py` |
| **6.9** | Week 3 | Validation & Regression | `test_psychometric_validation.py`, `test_param_schema.py`, `test_queue_drain.py`, `test_identity_guard.py`, `test_hybrid_mirror.py` |
| **6.10** | Week 3 | Integration | `test_full_cycle.py`, `test_baseline_calibration_dashboard.py`, `test_autonomous_integration.py`, `test_prers_phi_feedback.py` |

---

## 🎯 Definition of Done for Phase 6 Tests

- [ ] PRERS 11 dimensions + 30+ items + IRT params tested (≥130 tests)
- [ ] PRERS Adapter baseline + evolution + autonomous integration tested (≥70 tests)
- [ ] MML-EM IRT calibration (a, b, c) tested (≥85 tests)
- [ ] Reliability (α, ω, DIF, SEM, ICC, test-retest) tested (≥95 tests)
- [ ] Test Battery (adaptive, item selection, precision) tested (≥75 tests)
- [ ] Dashboard (viz, realtime, trends, alerts, export) tested (≥65 tests)
- [ ] Item Bank (CRUD, versioning, calibration history, import/export) tested (≥85 tests)
- [ ] U-ways profiling tested (≥60 tests)
- [ ] Validation & regression tests pass (≥85 tests)
- [ ] Full integration cycles pass (≥65 tests)
- [ ] **Total test count target: ~815 tests** (all passing)
- [ ] Coverage >85% on all PRERS modules
- [ ] All psychometric standards met (7 standards: IRT, Reliability, Validity, Fairness, Standardization, Adaptive, Reporting)

---

## 📋 Key Fixtures Needed (conftest.py)

```python
# PRERS fixtures
@pytest.fixture
def prers_dimensions() -> List[PRERSDimension]:
    return [PRERSDimension(id=f"PRER-{i}", name=..., items=...) for i in range(1, 12)]

@pytest.fixture
def prers_items() -> List[PRERSItem]:
    return [PRERSItem(id=f"item_{i}", dimension=f"PRER-{i//3+1}", irt_a=1.0, irt_b=0.0, irt_c=0.2, ...) for i in range(30)]

@pytest.fixture
def prers_adapter() -> PRERSAdapter:
    return PRERSAdapter()

@pytest.fixture
def irt_calibrator() -> IRTCalibrator:
    return IRTCalibrator()

@pytest.fixture
def reliability_analyzer() -> ReliabilityAnalyzer:
    return ReliabilityAnalyzer()

@pytest.fixture
def test_battery() -> TestBattery:
    return TestBattery()

@pytest.fixture
def dashboard() -> PRERSDashboard:
    return PRERSDashboard()

@pytest.fixture
def item_bank() -> ItemBank:
    return ItemBank()

@pytest.fixture
def uways_profiler() -> UwaysProfiler:
    return UwaysProfiler()
```

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 6 Tests*