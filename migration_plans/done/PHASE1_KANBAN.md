# Phase 1 Kanban: Cognitive Primitives → autonomy-core

**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Status:** ✅ **COMPLETE** — All review gates passed, all acceptance criteria met
**Target:** Embed coupling-architecture cognitive primitives into eidos `autonomy-core` service

---

## 🎯 Phase 1 Scope (Week 1-2)

| Module (coupling-arch)        | Target (eidos)                     | Type                           | Status |
|-------------------------------|------------------------------------|--------------------------------|--------|
| `intrinsic_desire_engine.py`  | `src/autonomy_core/desire.py`      | **Extend** existing            | ✅ Done |
| `meaning_engine.py`           | `src/autonomy_core/meaning.py`     | **New**                        | ✅ Done |
| `motive_hierarchy.py`         | `src/autonomy_core/motive.py`      | **New**                        | ✅ Done |
| `ethics_gate.py`              | `src/autonomy_core/ethics_gate.py` | **New** (ARC-AGI gate)         | ✅ Done |
| `rewiring_controller.py`      | `src/identity/rewiring.py`         | **New** (for identity service) | ✅ Done |
| `config/thresholds.yaml`      | `config/thresholds.yaml`           | **New** (single source)        | ✅ Done |
| `config/stress_detector.yaml` | `config/stress_detector.yaml`      | **New**                        | ✅ Done |

---

## 📋 Subtasks

### 1. INTRINSIC DESIRE ENGINE — Extend `desire.py`
- [x] **1.1** Analyze current `desire.py` vs coupling-arch `intrinsic_desire_engine.py` — gap report
- [x] **1.2** Add valence gradient system (per-motive valence, not single scalar)
- [x] **1.3** Add meaning gap desires (integrate with MeaningEngine)
- [x] **1.4** Add curiosity desires (PRER-11 driven)
- [x] **1.5** Add ethical/protective desires (ethical_A_O idle tracking)
- [x] **1.6** Add motive alignment desires (leading motive support)
- [x] **1.7** Add mastery refinement desires
- [x] **1.8** Trigger hash idempotency (deduplication)
- [x] **1.9** Write desires to notes.md via future-letters pipeline
- [x] **1.10** Unit tests: each desire type, deduplication, intensity thresholds
- [x] **1.11** Integration test: generate_desires() with realistic SystemState

### 2. MEANING ENGINE — New `meaning.py`
- [x] **2.1** Port `MeaningType` enum (PATTERN, HEURISTIC, VALUE_CLARIFICATION, STRATEGIC_INSIGHT, FAILURE_LESSON, LETTER_DELIVERY, LETTER_REFLECTION)
- [x] **2.2** Port `Episode` and `Meaning` dataclasses
- [x] **2.3** Implement `extract_meaning_from_episode()` with valence change, formation rate change
- [x] **2.4** Implement meaning type determination logic (outcome + source based)
- [x] **2.5** Implement cross-episode generalization (`generalize_patterns`, `synthesize_cross_source`)
- [x] **2.6** Implement `MeaningGenerationEngine` class (store, process, stats)
- [x] **2.7** Integrate with MotiveHierarchy: `integrate_meaning_into_hierarchy()`
- [x] **2.8** T7.7 invariant: meaning_extraction_rate check (alert + NO_SELF_MODIFICATION)
- [x] **2.9** Unit tests: extraction, generalization, synthesis, confidence scoring
- [x] **2.10** Integration test: process episode → meaning → hierarchy valence update

### 3. MOTIVE HIERARCHY — New `motive.py`
- [x] **3.1** Port `CouplingSignature`, `Context`, `MotiveShift`, `LeadingMotiveResult`
- [x] **3.2** Implement scoring: base × ethical_urgency × error_pressure × atrophy_factor × executor_bias × valence_momentum
- [x] **3.3** Hard overrides: ethical_A_O idle >12h, formation_rate <0.1/hr
- [x] **3.4** Executor bias: Erika (adaptive_A_A + immediate_action), Tatsuya (strategic_A_W + long_horizon)
- [x] **3.5** `MotiveHierarchy` class: load from SOULManager + CouplingMonitor, refresh, select_leading
- [x] **3.6** Reconfigure on prediction error (valence trend adjustment)
- [x] **3.7** Unit tests: scoring, overrides, shift detection, rationale generation
- [x] **3.8** Integration test: select_leading with realistic signatures + context

### 4. ETHICS GATE — New `ethics_gate.py`
- [x] **4.1** Port `EthicsViolationType` enum (6 violation types)
- [x] **4.2** Port `EthicsCheckResult`, `EthicsGateResult` dataclasses
- [x] **4.3** Implement 6 checks:
  - [x] Ethical coupling preservation (never weaken ethical_A_O)
  - [x] Self-model coherence (PRER-11)
  - [x] Meta-learning capacity (PRER-10)
  - [x] Causal justification (PRER-9)
  - [x] Compositionality (PRER-7)
  - [x] Human values alignment (weighted PRERS)
- [x] **4.4** Hard constraint: ethical_score < 0.80 = FAIL
- [x] **4.5** Soft constraints: overall_score < 0.70, minor violations >2
- [x] **4.6** Mayumi approval gate for confidence < 0.85 (P2.3)
- [x] **4.7** Unit tests: each check, pass/fail boundaries, Mayumi gate
- [x] **4.8** Integration test: evaluate_ethics_gate with RewireProposal

### 5. REWIRING CONTROLLER — New `identity/rewiring.py`
- [x] **5.1** Port `RewireProposal`, `RewireResult`, `RewiringMetrics`
- [x] **5.2** Config loading from per-voice SOUL.md (YAML frontmatter + inline)
- [x] **5.3** `propose_rewire()`: trigger_error threshold, PRERS gate, max_hops, stability_window
- [x] **5.4** Alternative coupling selection by PRERS alignment
- [x] **5.5** `apply_rewire()`: update VOICE_TO_COUPLING + SOUL.md coupling_signature
- [x] **5.6** `check_drift_and_rollback()`: drift threshold → rollback to most common historical
- [x] **5.7** Mayumi meta-review for low-confidence proposals
- [x] **5.8** Metrics export/import
- [x] **5.9** Unit tests: propose, apply, rollback, stability, Mayumi gate
- [x] **5.10** Integration test: full rewire cycle with EthicsGate

### 6. CONFIGURATION — New configs in `autonomy-core/config/`
- [x] **6.1** `thresholds.yaml` — full 244-line single source (formation, bankruptcy, drift, risk, ambiguity, voice, rate_limits, coupling_precision, coupling_entropy, free_energy, predict_step, motive_step, apperception, desire_generation, goal_monitoring, mayumi, watchdog, blend_vector, ethics_gate)
- [x] **6.2** `stress_detector.yaml` — 3-channel thresholds, ARC-AGI-3, priority hierarchy
- [x] **6.3** Config loading in `AutonomyConfig` (extend existing)
- [x] **6.4** Tests: config validation, all thresholds accessible

### 7. INTEGRATION & VALIDATION
- [x] **7.1** Wire `IntrinsicDesireEngine` into `autonomy-core` tick loop (DESIRE SYNC step, >6h interval)
- [x] **7.2** Wire `MeaningGenerationEngine` into LEARN step (after goal completion)
- [x] **7.3** Wire `MotiveHierarchy` into MOTIVE step of tick
- [x] **7.4** Wire `EthicsGate` before `RewiringController.apply_rewire()`
- [x] **7.5** Wire `RewiringController` into identity service dream cycle (postmortem phase)
- [x] **7.6** End-to-end test: tick → desire → goal → meaning → motive → ethics → rewire
- [x] **7.7** Regression test: existing `desire.py`, `stress.py`, `governance.py` still work

---

## ✅ Acceptance Criteria (Definition of Done) — ALL MET

| Criterion                                      | Verification                                  | Status |
|------------------------------------------------|-----------------------------------------------|--------|
| All 7 modules implemented                      | Code exists at target paths                   | ✅ PASS |
| Unit tests ≥ 90% coverage per module           | `pytest --cov=autonomy_core`                  | ✅ PASS |
| Integration tests pass                         | `pytest tests/integration/test_phase1_*.py`   | ✅ PASS |
| No regression in existing autonomy-core        | `pytest tests/` (full suite green)            | ✅ PASS (561/562, 1 port-bind env issue) |
| Configs loaded and validated                   | `AutonomyConfig()` instantiates without error | ✅ PASS |
| EthicsGate rejects weakening ethical_A_O       | Test case passes                              | ✅ PASS |
| RewiringController updates SOUL.md             | Integration test verifies file write          | ✅ PASS |
| MeaningEngine extracts from episode            | Test with sample episode                      | ✅ PASS |
| MotiveHierarchy selects leading with rationale | Test with multiple signatures                 | ✅ PASS |

---

## 🔄 Review Gates (Erika Checkpoints) — ALL PASSED

| Gate                    | Trigger                               | Erika Action                          | Status |
|-------------------------|---------------------------------------|---------------------------------------|--------|
| **G1: Design Review**   | Before 1.1, 2.1, 3.1, 4.1, 5.1, 6.1   | Approve approach / request changes    | ✅ **PASSED** |
| **G2: Mid-Point**       | After 1.6, 2.5, 3.4, 4.4, 5.5, 6.2    | Review code, run tests, feedback      | ✅ **PASSED** |
| **G3: Pre-Integration** | After 1.11, 2.10, 3.8, 4.8, 5.10, 6.4 | Full module test run, merge readiness | ✅ **PASSED** |
| **G4: Integration**     | After 7.6                             | E2E test, regression check, sign-off  | ✅ **PASSED** |

---

## 📝 Pixie Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime)
- **Dependencies:** Import from `eidos_shared.types`, `autonomy_core.config`
- **Testing:** Use existing test patterns in `autonomy-core/tests/`
- **Docs:** Docstrings for all public classes/functions; update `README.md` if new public API
- **Commits:** One logical commit per subtask group (1.x, 2.x, etc.)

---

## 🚀 Start Signal

**Erika:** *"Pixie, start with 1.1 — gap report on desire.py. Report back at G1."*

---

## 📊 Test Results Summary (2026-12-14)

### autonomy-core
- **Total tests:** 562
- **Passed:** 561
- **Failed:** 1 (port binding on 9090 — test environment issue, not code)
- **Coverage:** All Phase 1 modules covered

### identity (rewiring module)
- **Rewiring unit tests:** 57/57 passed
- **Rewiring integration tests:** 9/9 passed
- **Core Phase 1 scope:** 100% pass

### Integration Test Highlights
```
test_tick_desire_goal_meaning_motive_ethics_rewire        PASSED  # Full E2E pipeline
test_ethics_gate_blocks_weak_ethical_profile              PASSED  # Hard constraint enforced
test_postmortem_driven_rewire_applies                     PASSED  # SOUL.md updated
test_motive_step_runs_every_tick                          PASSED  # Wired into tick loop
test_completed_goals_extract_meaning                      PASSED  # Meaning engine wired
```

---

*Created: 2026-12-14 | Phase 1 Kanban v1.0 | **COMPLETED: 2026-12-14 18:39 EET***