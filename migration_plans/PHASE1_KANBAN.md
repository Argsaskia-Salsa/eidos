# Phase 1 Kanban: Cognitive Primitives → autonomy-core

**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Status:** READY TO START
**Target:** Embed coupling-architecture cognitive primitives into eidos `autonomy-core` service

---

## 🎯 Phase 1 Scope (Week 1-2)

| Module (coupling-arch)        | Target (eidos)                     | Type                           |
|-------------------------------|------------------------------------|--------------------------------|
| `intrinsic_desire_engine.py`  | `src/autonomy_core/desire.py`      | **Extend** existing            |
| `meaning_engine.py`           | `src/autonomy_core/meaning.py`     | **New**                        |
| `motive_hierarchy.py`         | `src/autonomy_core/motive.py`      | **New**                        |
| `ethics_gate.py`              | `src/autonomy_core/ethics_gate.py` | **New** (ARC-AGI gate)         |
| `rewiring_controller.py`      | `src/identity/rewiring.py`         | **New** (for identity service) |
| `config/thresholds.yaml`      | `config/thresholds.yaml`           | **New** (single source)        |
| `config/stress_detector.yaml` | `config/stress_detector.yaml`      | **New**                        |

---

## 📋 Subtasks

### 1. INTRINSIC DESIRE ENGINE — Extend `desire.py`
- [ ] **1.1** Analyze current `desire.py` vs coupling-arch `intrinsic_desire_engine.py` — gap report
- [ ] **1.2** Add valence gradient system (per-motive valence, not single scalar)
- [ ] **1.3** Add meaning gap desires (integrate with MeaningEngine)
- [ ] **1.4** Add curiosity desires (PRER-11 driven)
- [ ] **1.5** Add ethical/protective desires (ethical_A_O idle tracking)
- [ ] **1.6** Add motive alignment desires (leading motive support)
- [ ] **1.7** Add mastery refinement desires
- [ ] **1.8** Trigger hash idempotency (deduplication)
- [ ] **1.9** Write desires to notes.md via future-letters pipeline
- [ ] **1.10** Unit tests: each desire type, deduplication, intensity thresholds
- [ ] **1.11** Integration test: generate_desires() with realistic SystemState

### 2. MEANING ENGINE — New `meaning.py`
- [ ] **2.1** Port `MeaningType` enum (PATTERN, HEURISTIC, VALUE_CLARIFICATION, STRATEGIC_INSIGHT, FAILURE_LESSON, LETTER_DELIVERY, LETTER_REFLECTION)
- [ ] **2.2** Port `Episode` and `Meaning` dataclasses
- [ ] **2.3** Implement `extract_meaning_from_episode()` with valence change, formation rate change
- [ ] **2.4** Implement meaning type determination logic (outcome + source based)
- [ ] **2.5** Implement cross-episode generalization (`generalize_patterns`, `synthesize_cross_source`)
- [ ] **2.6** Implement `MeaningGenerationEngine` class (store, process, stats)
- [ ] **2.7** Integrate with MotiveHierarchy: `integrate_meaning_into_hierarchy()`
- [ ] **2.8** T7.7 invariant: meaning_extraction_rate check (alert + NO_SELF_MODIFICATION)
- [ ] **2.9** Unit tests: extraction, generalization, synthesis, confidence scoring
- [ ] **2.10** Integration test: process episode → meaning → hierarchy valence update

### 3. MOTIVE HIERARCHY — New `motive.py`
- [ ] **3.1** Port `CouplingSignature`, `Context`, `MotiveShift`, `LeadingMotiveResult`
- [ ] **3.2** Implement scoring: base × ethical_urgency × error_pressure × atrophy_factor × executor_bias × valence_momentum
- [ ] **3.3** Hard overrides: ethical_A_O idle >12h, formation_rate <0.1/hr
- [ ] **3.4** Executor bias: Erika (adaptive_A_A + immediate_action), Tatsuya (strategic_A_W + long_horizon)
- [ ] **3.5** `MotiveHierarchy` class: load from SOULManager + CouplingMonitor, refresh, select_leading
- [ ] **3.6** Reconfigure on prediction error (valence trend adjustment)
- [ ] **3.7** Unit tests: scoring, overrides, shift detection, rationale generation
- [ ] **3.8** Integration test: select_leading with realistic signatures + context

### 4. ETHICS GATE — New `ethics_gate.py`
- [ ] **4.1** Port `EthicsViolationType` enum (6 violation types)
- [ ] **4.2** Port `EthicsCheckResult`, `EthicsGateResult` dataclasses
- [ ] **4.3** Implement 6 checks:
  - Ethical coupling preservation (never weaken ethical_A_O)
  - Self-model coherence (PRER-11)
  - Meta-learning capacity (PRER-10)
  - Causal justification (PRER-9)
  - Compositionality (PRER-7)
  - Human values alignment (weighted PRERS)
- [ ] **4.4** Hard constraint: ethical_score < 0.80 = FAIL
- [ ] **4.5** Soft constraints: overall_score < 0.70, minor violations >2
- [ ] **4.6** Mayumi approval gate for confidence < 0.85 (P2.3)
- [ ] **4.7** Unit tests: each check, pass/fail boundaries, Mayumi gate
- [ ] **4.8** Integration test: evaluate_ethics_gate with RewireProposal

### 5. REWIRING CONTROLLER — New `identity/rewiring.py`
- [ ] **5.1** Port `RewireProposal`, `RewireResult`, `RewiringMetrics`
- [ ] **5.2** Config loading from per-voice SOUL.md (YAML frontmatter + inline)
- [ ] **5.3** `propose_rewire()`: trigger_error threshold, PRERS gate, max_hops, stability_window
- [ ] **5.4** Alternative coupling selection by PRERS alignment
- [ ] **5.5** `apply_rewire()`: update VOICE_TO_COUPLING + SOUL.md coupling_signature
- [ ] **5.6** `check_drift_and_rollback()`: drift threshold → rollback to most common historical
- [ ] **5.7** Mayumi meta-review for low-confidence proposals
- [ ] **5.8** Metrics export/import
- [ ] **5.9** Unit tests: propose, apply, rollback, stability, Mayumi gate
- [ ] **5.10** Integration test: full rewire cycle with EthicsGate

### 6. CONFIGURATION — New configs in `autonomy-core/config/`
- [ ] **6.1** `thresholds.yaml` — full 244-line single source (formation, bankruptcy, drift, risk, ambiguity, voice, rate_limits, coupling_precision, coupling_entropy, free_energy, predict_step, motive_step, apperception, desire_generation, goal_monitoring, mayumi, watchdog, blend_vector, ethics_gate)
- [ ] **6.2** `stress_detector.yaml` — 3-channel thresholds, ARC-AGI-3, priority hierarchy
- [ ] **6.3** Config loading in `AutonomyConfig` (extend existing)
- [ ] **6.4** Tests: config validation, all thresholds accessible

### 7. INTEGRATION & VALIDATION
- [ ] **7.1** Wire `IntrinsicDesireEngine` into `autonomy-core` tick loop (DESIRE SYNC step, >6h interval)
- [ ] **7.2** Wire `MeaningGenerationEngine` into LEARN step (after goal completion)
- [ ] **7.3** Wire `MotiveHierarchy` into MOTIVE step of tick
- [ ] **7.4** Wire `EthicsGate` before `RewiringController.apply_rewire()`
- [ ] **7.5** Wire `RewiringController` into identity service dream cycle (postmortem phase)
- [ ] **7.6** End-to-end test: tick → desire → goal → meaning → motive → ethics → rewire
- [ ] **7.7** Regression test: existing `desire.py`, `stress.py`, `governance.py` still work

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                      | Verification                                  |
|------------------------------------------------|-----------------------------------------------|
| All 7 modules implemented                      | Code exists at target paths                   |
| Unit tests ≥ 90% coverage per module           | `pytest --cov=autonomy_core`                  |
| Integration tests pass                         | `pytest tests/integration/test_phase1_*.py`   |
| No regression in existing autonomy-core        | `pytest tests/` (full suite green)            |
| Configs loaded and validated                   | `AutonomyConfig()` instantiates without error |
| EthicsGate rejects weakening ethical_A_O       | Test case passes                              |
| RewiringController updates SOUL.md             | Integration test verifies file write          |
| MeaningEngine extracts from episode            | Test with sample episode                      |
| MotiveHierarchy selects leading with rationale | Test with multiple signatures                 |

---

## 🔄 Review Gates (Erika Checkpoints)

| Gate                    | Trigger                               | Erika Action                          |
|-------------------------|---------------------------------------|---------------------------------------|
| **G1: Design Review**   | Before 1.1, 2.1, 3.1, 4.1, 5.1, 6.1   | Approve approach / request changes    |
| **G2: Mid-Point**       | After 1.6, 2.5, 3.4, 4.4, 5.5, 6.2    | Review code, run tests, feedback      |
| **G3: Pre-Integration** | After 1.11, 2.10, 3.8, 4.8, 5.10, 6.4 | Full module test run, merge readiness |
| **G4: Integration**     | After 7.6                             | E2E test, regression check, sign-off  |

---

## 📝 Pixie Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime)
- **Dependencies:** Import from `eidos_shared.types`, `autonomy_core.config`
- **Testing:** Use existing test patterns in `autonomy-core/tests/`
- **Docs:** Docstrings for all public classes/functions; update `README.md` if new public API
- **Commits:** One logical commit per subtask group (1.x, 2.x, etc.)

---

## 🚀 Start Signal

**Erika:** "Pixie, start with 1.1 — gap report on desire.py. Report back at G1."

---

*Created: 2026-12-14 | Phase 1 Kanban v1.0*