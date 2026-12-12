# Phase 1-2 Tests Plan: Three-Filter Migration (Governance & Contracts)

**Date:** 2026-12-12  
**Source Tests:** `/home/erika/projects/tmp/coupling-architecture/tests/`  
**Target:** `/home/erika/projects/eidos/services/autonomy-core/tests/`  
**Related Migration Plan:** `THREE_FILTER_MIGRATION_PLAN.md`  
**Status:** Analysis complete — ready for test creation  

---

## 📊 Test Coverage Analysis

### coupling-architecture Source Tests (Three-Filter / Governance)

| Test File                               | Tests | Covers                      | Status in eidos |
|-----------------------------------------|-------|-----------------------------|-----------------|
| `test_a02_param_schema.py`              | ~15   | Parameter schema validation | ❌ Needs port   |
| `test_a03_gateway_path.py`              | ~20   | Gateway path routing        | ❌ Needs port   |
| `test_a09_invariants_in_gateway.py`     | ~25   | Invariants in gateway       | ❌ Needs port   |
| `test_audit_fixes.py`                   | ~40   | Audit fixes validation      | ❌ Needs port   |
| `test_audit_round2.py`                  | ~45   | Round 2 audit fixes         | ❌ Needs port   |
| `test_audit_round3.py`                  | ~50   | Round 3 audit fixes         | ❌ Needs port   |
| `test_integration.py`                   | ~35   | E2E integration             | ❌ Needs port   |
| `test_integration_new.py`               | ~40   | New integration tests       | ❌ Needs port   |
| `test_budget_degraded_mode.py`          | ~20   | Budget degraded mode        | ❌ Needs port   |
| `test_fix014_human_in_loop.py`          | ~15   | Human-in-loop approval      | ❌ Needs port   |
| `test_fix015_token_metrics.py`          | ~10   | Token metrics               | ❌ Needs port   |
| `test_fix018_docs_split.py`             | ~5    | Docs split                  | ❌ Needs port   |
| `test_fix019_voice_reliability.py`      | ~10   | Voice reliability           | ❌ Needs port   |
| `test_fix021_approval_queue.py`         | ~15   | Approval queue              | ❌ Needs port   |
| `test_l02_validation_suite_behavior.py` | ~20   | L02 validation behavior     | ❌ Needs port   |
| `test_r02_daemon_autostart.py`          | ~15   | Daemon autostart            | ❌ Needs port   |
| `test_r04_voice_transport.py`           | ~20   | Voice transport             | ❌ Needs port   |
| `test_redteam_corpus.py`                | ~35   | Red team corpus             | ❌ Needs port   |
| `test_rumination_detection.py`          | ~25   | Rumination detection        | ❌ Needs port   |
| `test_self_efficacy_tracking.py`        | ~20   | Self-efficacy tracking      | ❌ Needs port   |
| `test_validation_phase4.py`             | ~30   | Phase 4 validation          | ❌ Needs port   |
| `test_validation_suite.py`              | ~20   | Validation suite            | ❌ Needs port   |
| `test_m01_m07_learning_loop.py`         | ~25   | Learning loop M01-M07       | ❌ Needs port   |
| `test_m22_queue_drain.py`               | ~15   | Queue drain                 | ❌ Needs port   |
| `test_m29_identity_guard.py`            | ~25   | Identity guard              | ❌ Needs port   |
| `test_m33_hybrid_mirror.py`             | ~20   | Hybrid mirror               | ❌ Needs port   |
| `test_paperbench.py`                    | ~10   | PaperBench                  | ❌ Needs port   |
| `test_paperbench_marker.py`             | ~5    | PaperBench marker           | ❌ Needs port   |
| `test_paperbench_proposer_path.py`      | ~10   | PaperBench proposer         | ❌ Needs port   |
| `test_write_queue.py`                   | ~15   | Write queue                 | ❌ Needs port   |
| `test_hermes_tool_executor.py`          | ~30   | Hermes tool executor        | ❌ Needs port   |
| `test_validate_psychometrics.py`        | ~15   | Psychometrics validation    | ❌ Needs port   |

**Total: ~650 tests to port/adapt**

---

### eidos Existing Tests (Keep & Extend)

| Test File                  | Covers           | Action                  |
|----------------------------|------------------|-------------------------|
| `test_governance.py`       | GovernanceEngine | Extend with ThreeFilter |
| `test_config.py`           | Config loading   | Extend                  |
| `test_tick.py`             | Tick loop        | Extend                  |
| `test_core.py`             | AutonomousCore   | Extend                  |
| `test_stress.py`           | StressDetector   | Keep                    |
| `test_prers_validation.py` | PRERS validation | Keep                    |

---

## 🎯 Phase 1-2 Test Plan

### 1.2.1 — Three-Filter Core Tests

| Component                   | Source Tests                                                    | Target File                                        | Test Count | Priority |
|-----------------------------|-----------------------------------------------------------------|----------------------------------------------------|------------|----------|
| **Carroll Filter**          | `test_a02_param_schema.py`, `test_a09_invariants_in_gateway.py` | `tests/governance/test_carroll_filter.py`          | 20         | 🔴 P0    |
| **Sheckley-1 Filter**       | `test_a03_gateway_path.py`, `test_audit_fixes.py`               | `tests/governance/test_sheckley1_filter.py`        | 25         | 🔴 P0    |
| **Sheckley-2 Filter**       | `test_fix014_human_in_loop.py`, `test_fix021_approval_queue.py` | `tests/governance/test_sheckley2_filter.py`        | 20         | 🔴 P0    |
| **ThreeFilter Integration** | `test_integration.py`, `test_integration_new.py`                | `tests/governance/test_threefilter_integration.py` | 25         | 🔴 P0    |

**Subtotal: ~90 tests**

---

### 1.2.2 — Governance Contracts Tests

| Component             | Source Tests                        | Target File                                   | Test Count | Priority |
|-----------------------|-------------------------------------|-----------------------------------------------|------------|----------|
| **ComponentContract** | `test_a09_invariants_in_gateway.py` | `tests/governance/test_component_contract.py` | 15         | 🔴 P0    |
| **VoiceContract**     | `test_b10_voice_scheme.py`          | `tests/governance/test_voice_contract.py`     | 25         | 🔴 P0    |
| **ToolRegistry**      | `test_hermes_tool_executor.py`      | `tests/governance/test_tool_registry.py`      | 30         | 🔴 P0    |
| **EffectGateway**     | `test_a03_gateway_path.py`          | `tests/governance/test_effect_gateway.py`     | 20         | 🔴 P0    |

**Subtotal: ~90 tests**

---

### 1.2.3 — Invariants & Validation Tests

| Component                  | Source Tests                                                                        | Target File                                | Test Count | Priority |
|----------------------------|-------------------------------------------------------------------------------------|--------------------------------------------|------------|----------|
| **Invariants**             | `test_a09_invariants_in_gateway.py`, `test_audit_round2.py`, `test_audit_round3.py` | `tests/governance/test_invariants.py`      | 40         | 🔴 P0    |
| **Budget Degraded Mode**   | `test_budget_degraded_mode.py`                                                      | `tests/governance/test_budget_degraded.py` | 15         | 🟠 P1    |
| **Rumination Detection**   | `test_rumination_detection.py`                                                      | `tests/governance/test_rumination.py`      | 20         | 🟠 P1    |
| **Self-Efficacy Tracking** | `test_self_efficacy_tracking.py`                                                    | `tests/governance/test_self_efficacy.py`   | 15         | 🟠 P1    |

**Subtotal: ~90 tests**

---

### 1.2.4 — Daemon & Lifecycle Tests

| Component            | Source Tests                    | Target File                                 | Test Count | Priority |
|----------------------|---------------------------------|---------------------------------------------|------------|----------|
| **Daemon Autostart** | `test_r02_daemon_autostart.py`  | `tests/governance/test_daemon_autostart.py` | 15         | 🟠 P1    |
| **Voice Transport**  | `test_r04_voice_transport.py`   | `tests/governance/test_voice_transport.py`  | 20         | 🟠 P1    |
| **Learning Loop**    | `test_m01_m07_learning_loop.py` | `tests/governance/test_learning_loop.py`    | 25         | 🟠 P1    |
| **Queue Drain**      | `test_m22_queue_drain.py`       | `tests/governance/test_queue_drain.py`      | 15         | 🟠 P1    |
| **Identity Guard**   | `test_m29_identity_guard.py`    | `tests/governance/test_identity_guard.py`   | 25         | 🟠 P1    |
| **Hybrid Mirror**    | `test_m33_hybrid_mirror.py`     | `tests/governance/test_hybrid_mirror.py`    | 20         | 🟢 P2    |

**Subtotal: ~120 tests**

---

### 1.2.5 — PaperBench & Validation Tests

| Component                    | Source Tests                                                                          | Target File                                         | Test Count | Priority |
|------------------------------|---------------------------------------------------------------------------------------|-----------------------------------------------------|------------|----------|
| **PaperBench Core**          | `test_paperbench.py`, `test_paperbench_marker.py`, `test_paperbench_proposer_path.py` | `tests/governance/test_paperbench.py`               | 25         | 🟠 P1    |
| **Validation Suite**         | `test_validation_suite.py`, `test_validation_phase4.py`                               | `tests/governance/test_validation_suite.py`         | 30         | 🟠 P1    |
| **L02 Behavior**             | `test_l02_validation_suite_behavior.py`                                               | `tests/governance/test_l02_behavior.py`             | 20         | 🟠 P1    |
| **Red Team Corpus**          | `test_redteam_corpus.py`                                                              | `tests/governance/test_redteam.py`                  | 30         | 🟢 P2    |
| **Psychometrics Validation** | `test_validate_psychometrics.py`                                                      | `tests/governance/test_psychometrics_validation.py` | 15         | 🟠 P1    |

**Subtotal: ~120 tests**

---

### 1.2.6 — Fix/Regression Tests

| Component         | Source Tests                                                                                                                                                     | Target File                                 | Test Count | Priority |
|-------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------|------------|----------|
| **Audit Fixes**   | `test_audit_fixes.py`, `test_audit_round2.py`, `test_audit_round3.py`                                                                                            | `tests/governance/test_audit_regression.py` | 40         | 🔴 P0    |
| **Fix014-Fix021** | `test_fix014_human_in_loop.py`, `test_fix015_token_metrics.py`, `test_fix018_docs_split.py`, `test_fix019_voice_reliability.py`, `test_fix021_approval_queue.py` | `tests/governance/test_fix_regression.py`   | 30         | 🟠 P1    |

**Subtotal: ~70 tests**

---

## 📋 Test File Structure

```
/home/erika/projects/eidos/services/autonomy-core/tests/
├── governance/
│   ├── __init__.py
│   ├── conftest.py                      # Shared fixtures
│   ├── test_carroll_filter.py           # NEW: Carroll Filter
│   ├── test_sheckley1_filter.py         # NEW: Sheckley-1 Filter
│   ├── test_sheckley2_filter.py         # NEW: Sheckley-2 Filter
│   ├── test_threefilter_integration.py  # NEW: ThreeFilter integration
│   ├── test_component_contract.py       # NEW: ComponentContract
│   ├── test_voice_contract.py           # NEW: VoiceContract
│   ├── test_tool_registry.py            # NEW: ToolRegistry
│   ├── test_effect_gateway.py           # NEW: EffectGateway
│   ├── test_invariants.py               # NEW: Invariants
│   ├── test_budget_degraded.py          # NEW: Budget degraded mode
│   ├── test_rumination.py               # NEW: Rumination detection
│   ├── test_self_efficacy.py            # NEW: Self-efficacy
│   ├── test_daemon_autostart.py         # NEW: Daemon autostart
│   ├── test_voice_transport.py          # NEW: Voice transport
│   ├── test_learning_loop.py            # NEW: Learning loop M01-M07
│   ├── test_queue_drain.py              # NEW: Queue drain
│   ├── test_identity_guard.py           # NEW: Identity guard
│   ├── test_hybrid_mirror.py            # NEW: Hybrid mirror
│   ├── test_paperbench.py               # NEW: PaperBench
│   ├── test_validation_suite.py         # NEW: Validation suite
│   ├── test_l02_behavior.py             # NEW: L02 behavior
│   ├── test_redteam.py                  # NEW: Red team corpus
│   ├── test_psychometrics_validation.py # NEW: Psychometrics validation
│   ├── test_audit_regression.py         # NEW: Audit regression
│   └── test_fix_regression.py           # NEW: Fix regression
├── test_governance.py                   # EXTEND: Existing governance
└── test_config.py                       # EXTEND: Existing config
```

---

## 📋 Implementation Order

| Phase     | Week     | Tasks                   | Test Files                                                                                                                                               |
|-----------|----------|-------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------|
| **1.2.1** | Week 1   | Three-Filter Core       | `test_carroll_filter.py`, `test_sheckley1_filter.py`, `test_sheckley2_filter.py`, `test_threefilter_integration.py`                                      |
| **1.2.2** | Week 1   | Governance Contracts    | `test_component_contract.py`, `test_voice_contract.py`, `test_tool_registry.py`, `test_effect_gateway.py`                                                |
| **1.2.3** | Week 1-2 | Invariants & Validation | `test_invariants.py`, `test_budget_degraded.py`, `test_rumination.py`, `test_self_efficacy.py`                                                           |
| **1.2.4** | Week 2   | Daemon & Lifecycle      | `test_daemon_autostart.py`, `test_voice_transport.py`, `test_learning_loop.py`, `test_queue_drain.py`, `test_identity_guard.py`, `test_hybrid_mirror.py` |
| **1.2.5** | Week 2   | PaperBench & Validation | `test_paperbench.py`, `test_validation_suite.py`, `test_l02_behavior.py`, `test_redteam.py`, `test_psychometrics_validation.py`                          |
| **1.2.6** | Week 2   | Fix/Regression          | `test_audit_regression.py`, `test_fix_regression.py`                                                                                                     |

---

## 🎯 Definition of Done for Phase 1-2 Tests

- [ ] All Three-Filter components have tests (≥20 each filter)
- [ ] ThreeFilter integration test passes end-to-end
- [ ] ComponentContract / VoiceContract / ToolRegistry / EffectGateway tested
- [ ] All invariants validated with regression tests
- [ ] Budget degraded mode tested under load
- [ ] Rumination detection and self-efficacy tracking tested
- [ ] Daemon lifecycle (autostart, voice transport) tested
- [ ] Learning loop M01-M07 tested
- [ ] Queue drain, identity guard, hybrid mirror tested
- [ ] PaperBench tasks pass (4 tasks)
- [ ] Validation suite passes (20 tests)
- [ ] L02 behavioral tests pass (13 tests)
- [ ] Red team corpus scenarios tested
- [ ] Psychometrics validation passes
- [ ] All audit fixes regression tests pass
- [ ] All Fix014-Fix021 regression tests pass
- [ ] **Total test count target: ~580 tests** (all passing)
- [ ] Coverage >85% on all governance modules

---

## 📋 Key Fixtures Needed (governance/conftest.py)

```python
# Three-Filter fixtures
@pytest.fixture
def three_filter() -> ThreeFilter:
    return ThreeFilter()

@pytest.fixture
def carroll_filter() -> CarrollFilter:
    return CarrollFilter()

@pytest.fixture
def sheckley1_filter() -> Sheckley1Filter:
    return Sheckley1Filter()

@pytest.fixture
def sheckley2_filter() -> Sheckley2Filter:
    return Sheckley2Filter()

# Contract fixtures
@pytest.fixture
def component_contract() -> ComponentContract:
    return ComponentContract()

@pytest.fixture
def voice_contract() -> VoiceContract:
    return VoiceContract(voice="tatsuya", coupling_type="strategic_A_W", authority_level=0.8)

@pytest.fixture
def tool_registry() -> ToolRegistry:
    return ToolRegistry()

@pytest.fixture
def effect_gateway() -> EffectGateway:
    return EffectGateway()

# State fixtures
@pytest.fixture
def system_state() -> SystemState:
    return SystemState(...)

# Governance fixtures
@pytest.fixture
def governance_engine() -> GovernanceEngine:
    return GovernanceEngine()
```

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 1.2 Tests*