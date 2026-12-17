# Phase 5 Kanban: Dream Cycle Merge → identity + autonomy-core + prers-service
**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Reviewer:** Honoka (architecture review, integration validation)
**Status:** 🔄 **PLANNING** — Phase 5 ready to start after Phase 4 complete (2026-12-16)
**Target:** Merge coupling-architecture dream cycle cognitive extensions into eidos `identity` dream cycle runtime, keeping eidos advanced postmortem layer as foundation

---

## 🎯 Phase 5 Scope (Week 6-7)

| coupling-architecture Module                                        | Target (eidos)                  | Type                            | Status                         |
|---------------------------------------------------------------------|---------------------------------|---------------------------------|--------------------------------|
| `voice_identity.py`                                                 | `identity/voice_identity.py`    | **New** (VoiceIdentityStore)    | 🔄 **P0 - NEXT**               |
| `voice_safety_check.py`                                             | `identity/voice_safety.py`      | **New** (VoiceSafetyMonitor)    | 🔄 **P1**                      |
| `rewiring_controller.py`                                            | `identity/rewiring.py`          | **Replace/Extend**              | ✅ **Done in Phase 4.16**      |
| `soul_manager.py` (dream parts: SOUL.md frontmatter, evolution log) | `identity/soul_manager.py`      | **Extend**                      | ✅ **Done in Phase 4.4**       |
| `stress_detector.py` (voice profile updates)                        | `autonomy_core/stress.py`       | **Extend**                      | ✅ **Done in Phase 4.6**       |
| `dream_cycle.py` (cognitive: MICE, crystallization)                 | `identity/dream_cognitive.py`   | **New**                         | 🔄 **P2**                      |
| `psychometric_validation.py`                                        | `autonomy_core/psychometric.py` | **New** (PsychometricValidator) | 🔄 **P2**                      |
| `identity_summarize.py`                                             | `identity/session_inject.py`    | **New** (IdentitySnapshot)      | 🔄 **P2**                      |
| `mayumi_review.py` (dream coupling parts)                           | `identity/mayumi_review.py`     | **Replace/Extend**              | ✅ **Done in Phase 4.11/4.16** |

> **Key Insight:** Phase 5 is **not a full rewrite** — eidos `identity/dream.py` already has NREM→REM→Postmortem→MentalModelAudit with PRERS↔Φ feedback, Ghost Anchors, Bicameral deliberation, and aviation-style Postmortem. Phase 5 **adds the missing cognitive extensions** from coupling-arch: VoiceIdentityStore (P0 foundation), VoiceSafetyMonitor (P1), and offline/psychometric extensions (P2).

---

## 📋 Subtasks

### 0. CONFIGURATION FOUNDATION — Voice Identity & Safety Configs
- [ ] **5.0.1** Create `identity/config/voice_identity.yaml` — port VoiceIdentityStore config: persistence path (`~/.persona/identity`), drift history window (100), lucidity history window (100), evolution summary cap (20 entries), formation rate window (24h), **file_lock: true (portalocker)**
- [ ] **5.0.2** Create `identity/config/voice_safety.yaml` — port VOICE_TONALITY_RULES (7 voices with forbidden/expected tones, max durations), safety thresholds (WARNING_THRESHOLD_PCT=0.8, STUCK_VOICE_GRACE_MIN=5, MAX_VOICE_DURATION_MIN=15), lucidity score thresholds (ALARM<0.5, WARNING<0.7), **observe_lucidity hook signature**
- [ ] **5.0.3** Create `autonomy-core/config/psychometric.yaml` — PsychometricValidator config: PRERS-11 dimension names, reliability thresholds (α≥0.7, ω≥0.7), IRT min participants (50), DIF min group size (10), fairness cutoff (0.5), adverse impact threshold (0.8), **weekly cron schedule**
- [ ] **5.0.4** Update `IdentityConfig` + `AutonomyConfig` to load all new configs; add config validation on startup
- [ ] **5.0.5** Unit tests: config validation, all thresholds accessible, voice tonality rules parse, psychometric thresholds load, **file lock acquisition test**

### 1. VOICE IDENTITY STORE — `identity/voice_identity.py` (P0 FOUNDATION)
- [ ] **5.1.1** Port `VoiceIdentityVector` dataclass: cumulative metrics (sessions, hours, coupling formations), drift_history (100 entries), lucidity_history (100 entries), evolution_summary (20 entries), session metadata, JSON serialization
- [ ] **5.1.2** Port `CrossSessionIdentityState` container: version, timestamps, global session/hours, all voice vectors, JSON serialization with atomic write (temp file → rename)
- [ ] **5.1.3** Port `VoiceIdentityStore` class: thread-safe singleton, **`portalocker` file locking for multi-process safety**, lazy load on init, debounced flush, `get_vector(voice)`, `start_session(voice)`, `end_session(voice, hours, formations)`, `record_drift(voice, drift)`, `record_lucidity(voice, lucidity)`, `update_evolution(voice, summary)`, `get_continuity_report()`
- [ ] **5.1.4** Add persistence: `save_state()` / `load_state()` with Hindsight integration for cross-session continuity
- [ ] **5.1.5** Factory function `get_identity_store(identity_dir)` and `reset_identity_store()` for testing
- [ ] **5.1.6** Unit tests: vector CRUD, session tracking, drift/lucidity history truncation, evolution summary capping, atomic write/read, **file lock concurrent access (4 processes × 100 writes)**, thread safety, continuity report format

### 2. VOICE SAFETY MONITOR — `identity/voice_safety.py` (P1)
- [ ] **5.2.1** Port enums: `SafetyLevel` (SAFE, WARNING, ALARM, CRITICAL), `SafetyViolationType` (DURATION_EXCEEDED, TONALITY_MISMATCH, STUCK_VOICE, UNAUTHORIZED_VOICE, IDENTITY_DRIFT, CONSTRAINT_VIOLATION)
- [ ] **5.2.2** Port `VOICE_TONALITY_RULES` for 7 voices (tatsuya, miyuki, erika, mikihiko, pixie, mayumi, plus extensible) with forbidden/expected tones and max durations
- [ ] **5.2.3** Port `VoiceActivationRecord`: voice, started_at (UTC-aware), stress_signal_at_start, stress_source_at_start, tonality_samples, computed properties (duration_min, current_valence, is_stale)
- [ ] **5.2.4** Port `SafetyViolation` and `VoiceSafetyReport` dataclasses with `summary()` method
- [ ] **5.2.5** Port `VoiceSafetyMonitor` core: `on_stress_detected(stress, voice_attribution)`, `on_stress_resolved(resolved_voices)`, `record_tonality(voice, marker)`, `generate_report()`, `check_stuck_voices(current_stress_level)`, `force_end_voice(voice)`, **`observe_lucidity(voice_id, markers, stress_event)` hook for dream_phase4.py integration**
- [ ] **5.2.6** Implement lucidity markers check: lucidity_score, voices_lost_control, tonality_breaks, authorship_restored → SafetyViolations
- [ ] **5.2.7** Integrate with VoiceIdentityStore: `start_session`/`end_session` on voice activation boundaries
- [ ] **5.2.8** Factory function `create_voice_safety_monitor(identity_store)`
- [ ] **5.2.9** Unit tests: duration checks, tonality forbidden/expected, stuck voice detection with grace period, lucidity markers from dream report, voice identity integration, report generation, **observe_lucidity hook signature test**

### 3. INTEGRATE INTO DREAM CYCLE — `identity/dream.py` + `identity/dream_phase4.py` (P1)
- [ ] **5.3.1** Wire `VoiceIdentityStore` into DreamCycle: `start_session(voice)` at cycle start for active voices, `end_session(voice, hours, formations)` at cycle end, `flush()` on completion
- [ ] **5.3.2** Wire `VoiceSafetyMonitor` into DreamCycle: `check_lucidity(report)` after `measure_lucidity()` (4.16.2), feed lucidity markers + stress event to monitor
- [ ] **5.3.3** Wire `VoiceSafetyMonitor` into stress detector flow: `on_stress_detected()` when stress detector emits voice_attribution, `on_stress_resolved()` when stress clears
- [ ] **5.3.4** Add `VoiceSafetyReport` to `Phase4DreamOutcome` (extend dataclass with `safety_report: dict`)
- [ ] **5.3.5** Integration test: full dream cycle with voice identity + safety monitoring active, verify continuity report generated, safety report included in outcome

### 4. SOUL.MD FRONTMATTER + EVOLUTION LOG — `identity/soul_manager.py` extend (P1) — **VERIFY Phase 4.4 COMPLETE**
- [ ] **5.4.1** Verify `SOULManager` has frontmatter parsing: title, version, identity anchors, evolution log size caps, dedup, 7-day window
- [ ] **5.4.2** Verify `apply_prers_deltas()` writes to evolution log with proper format (timestamp, drift, PRERS deltas, coupling changes, lucidity markers, insights)
- [ ] **5.4.3** Verify `get_identity_anchors()` returns 7 narrative Ghost Anchors from frontmatter
- [ ] **5.4.4** If gaps found: extend `SOULManager` with missing frontmatter/evolution log features
- [ ] **5.4.5** Unit tests: frontmatter roundtrip, evolution log append/read, size cap enforcement, dedup by day, 7-day window trim

### 5. STRESS DETECTOR VOICE PROFILE UPDATES — `autonomy_core/stress.py` extend (P1) — **VERIFY Phase 4.6 COMPLETE**
- [ ] **5.5.1** Verify `CouplingStressDetector` loads voice profiles from `config/stress_detector.yaml` (Erika PRER-5 boost, etc.)
- [ ] **5.5.2** Verify voice attribution in `StressSignal` carries `voice_id` for VoiceSafetyMonitor
- [ ] **5.5.3** Verify A_A channel uses `SOULManager.measure_signature_drift()` for identity stress
- [ ] **5.5.4** If gaps found: extend stress detector with missing voice profile features
- [ ] **5.5.5** Unit tests: voice profile loading, PRER-5 boost application, A_A channel identity stress computation

### 6. PSYCHOMETRIC VALIDATION + A/B — `autonomy_core/psychometric.py` (P2) — **Library, not service**
- [ ] **5.6.1** Port `PRERSItemResponse`, `PRERSTestRecord`, `ReliabilityResult`, `IRTResult`, `ValidityResult`, `DIFResult`, `FairnessResult`, `PsychometricReport` dataclasses
- [ ] **5.6.2** Port `CTTReliabilityAnalyzer`: Cronbach α, McDonald ω, split-half, item-total correlations, `analyze_reliability(records)`
- [ ] **5.6.3** Port `IRTCalibrator`: 1PL/2PL/3PL calibration (joint MLE), test information function, infit/outfit MNSQ — **T10.2: only run when participants ≥50**
- [ ] **5.6.4** Port `ValidityAnalyzer`: convergent, discriminant, nomological network, criterion validity
- [ ] **5.6.5** Port `DIFAnalyzer`: Mantel-Haenszel (uniform DIF), logistic regression (uniform + non-uniform) — **T10.2: only run when groups ≥10 each**
- [ ] **5.6.6** Port `FairnessAnalyzer`: impact ratio (4/5 rule), multi-group fairness across 5 voices, `analyze_fairness(records, group_key="voice")`
- [ ] **5.6.7** Port `StandardSettingAnalyzer`: Angoff, bookmark, percentile-based performance levels, Ebel method
- [ ] **5.6.8** Port `PsychometricValidator` integration class: `validate(responses, item_scores, ...)` with T10.2 conditional execution flags (`run_irt`, `run_dif`)
- [ ] **5.6.9** Add PRERS Baseline Collector integration: collect hourly PRERS samples → feed into psychometric validation weekly via **systemd timer `psychometric-validation.timer`**
- [ ] **5.6.10** A/B comparison framework: `compare_conditions(condition_a_records, condition_b_records)` → statistical significance + effect sizes
- [ ] **5.6.11** Unit tests: reliability metrics, IRT calibration (mock data), validity correlations, DIF detection, fairness 4/5 rule, standard setting, conditional execution flags

### 7. OFFLINE CRYSTALLIZATION (WHITENOISEFIELD) — `identity/offline_crystallization.py` (P2)
- [ ] **5.7.1** Port `WhiteNoiseField` synthesis: stochastic resonance for memory consolidation, ground consolidation from dream cycle outputs
- [ ] **5.7.2** Implement `crystallize(evolution_entries, soul_state, max_concepts)` → irreducible core concepts with persistence scores
- [ ] **5.7.3** Add atrophy detection: concepts not reinforced in 7 days decay, below threshold → archived
- [ ] **5.7.4** Integrate with `SOULManager.get_irreducible_core()` and `apply_prers_deltas()` for concept reinforcement
- [ ] **5.7.5** Schedule: run after dream cycle (cron 06:30) or on-demand via `identity/mcp_server.py`
- [ ] **5.7.6** Unit tests: crystallization output format, atrophy detection, concept persistence scoring, SOUL integration

### 8. IDENTITY SNAPSHOT GENERATION — `identity/session_inject.py` (P2)
- [ ] **5.8.1** Port `EvolutionEntry` parser: parse SOUL.md evolution log entries (drift, PRERS deltas, coupling changes, lucidity markers, insights)
- [ ] **5.8.2** Port section extractors: `extract_signature_drift_trajectory`, `extract_prers_deltas`, `extract_coupling_changes`, `extract_lucidity_markers`, `extract_key_insights` (≤5, prioritized)
- [ ] **5.8.3** Port `load_identity_anchors(soul_path)` — immutable anchors from SOUL.md frontmatter
- [ ] **5.8.4** Port `build_identity_snapshot(evolution_content, soul_path, max_size_kb=8)` with hard size cap (trim oldest drift, smallest PRERS, old lucidity)
- [ ] **5.8.5** Port `summarize_evolution_log(evolution_path, soul_path, output_path, max_size_kb=8)` — main entry point, writes `session_context/identity.md`
- [ ] **5.8.6** Integrate into DreamCycle: call at end of cycle, inject `identity.md` into next session context via Hermes/Hindsight
- [ ] **5.8.6.1** **Add `SessionContextLoader` to `autonomy_core/session_context.py`**: load `~/.hermes/session_context/identity.md` at tick startup → populate `StateVector.session_identity`, save at tick end if SOUL.md mtime changed (port from coupling-arch Phase 3)
- [ ] **5.8.7** Unit tests: parser dedup by day, section extraction, priority insight selection, size cap trimming (8KB), file write idempotency, **SessionContextLoader hydration test**

### 9. INTEGRATION TESTS & VALIDATION (P0-P2)
- [ ] **5.9.1** Full dream cycle test: NREM→REM→Postmortem→MentalModelAudit + VoiceIdentityStore + VoiceSafetyMonitor + SOUL evolution + snapshot
- [ ] **5.9.2** VoiceSafetyMonitor + StressDetector integration: stress detected → voice attributed → safety monitor tracks → stuck voice detected → lucidity check after dream
- [ ] **5.9.3** VoiceIdentityStore cross-session test: save → kill process → restart → verify continuity report shows previous sessions
- [ ] **5.9.4** Psychometric validation pipeline: PRERS Baseline Collector (hourly) → weekly PsychometricValidator run → report stored in Hindsight
- [ ] **5.9.5** Offline crystallization test: run after 7 dream cycles → verify irreducible core concepts, atrophy detection
- [ ] **5.9.6** Identity snapshot test: evolution log → identity.md ≤8KB → injected into next session context
- [ ] **5.9.7** Regression test: existing identity tests still pass (391 passed, 12 pre-existing unchanged) — **zero new failures**
- [ ] **5.9.8** Regression test: autonomy-core tests still pass (2582/2582) — **no regression**
- [ ] **5.9.9** Regression test: apperception tests still pass (151/151)
- [ ] **5.9.10** Regression test: predict-learn tests still pass (175/175)

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                                             | Verification                                                                                                                   | Status        |
|-----------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|---------------|
| VoiceIdentityStore migrated and integrated in DreamCycle              | `identity/voice_identity.py` exists, `start_session`/`end_session` called in dream cycle, continuity report generated          | 🔄            |
| VoiceSafetyMonitor migrated, lucidity check works after DreamCycle    | `identity/voice_safety.py` exists, `check_lucidity(dream_report)` returns `VoiceSafetyReport`, integrated in `dream_phase4.py` | 🔄            |
| SOUL.md frontmatter + evolution log works (size caps, dedup, 7-day)   | `SOULManager` evolution log append/read, frontmatter parsed, 7-day window enforced                                             | ✅ Phase 4.4  |
| StressDetector voice profile updates work (Erika PRER-5 boost)        | `CouplingStressDetector` loads voice profiles, A_A channel uses signature drift                                                | ✅ Phase 4.6  |
| CounterfactualPatch + Mayumi review work                              | `dream_phase4.py` 4.16.3 counterfactual rank + Mayumi review integrated                                                        | ✅ Phase 4.16 |
| Psychometric validation + A/B integrated in autonomy-core             | `autonomy_core/psychometric.py` has `PsychometricValidator`, weekly run from baseline collector                                | 🔄            |
| Offline crystallization (WhiteNoiseField) works                       | `identity/offline_crystallization.py` exists, runs post-dream, updates SOUL irreducible core                                   | 🔄            |
| Identity snapshot generation works (session_context/identity.md ≤8KB) | `identity/session_inject.py` exists, `summarize_evolution_log` produces valid snapshot                                         | 🔄            |
| All integration tests pass                                            | `pytest tests/integration/test_phase5_*.py` (target ~480 tests)                                                                | 🔄            |
| No regression in identity                                             | `pytest services/identity/tests/` (391 passed, 12 pre-existing unchanged)                                                      | 🔄            |
| No regression in autonomy-core                                        | `pytest services/autonomy-core/tests/` (2582/2582 passed)                                                                      | 🔄            |
| No regression in predict-learn                                        | `pytest services/predict-learn/tests/` (175/175)                                                                               | 🔄            |
| No regression in apperception                                         | `pytest services/apperception/tests/` (151/151)                                                                                | 🔄            |
| Configs single-source                                                 | `voice_identity.yaml`, `voice_safety.yaml`, `psychometric.yaml` imported by all services                                       | 🔄            |

---

## 🔄 Review Gates (Erika + Honoka Checkpoints)

| Gate                             | Trigger                                         | Status         |
|----------------------------------|-------------------------------------------------|----------------|
| **G1: Design Review**            | Before 5.0.1, 5.1.1, 5.2.1, 5.6.1, 5.7.1, 5.8.1 | 🔄 **Pending** |
| **G2: Config & Foundation**      | After 5.0.5, 5.1.6, 5.2.9                       | 🔄             |
| **G3: Voice Identity & Safety**  | After 5.3.5, 5.4.5, 5.5.5                       | 🔄             |
| **G4: Psychometric & Offline**   | After 5.6.11, 5.7.6, 5.8.7                      | 🔄             |
| **G5: Integration & Validation** | After 5.9.10                                    | 🔄             |

---

## 📝 Pixie Implementation Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime, `StrEnum`, frozen configs)
- **Dependencies:** Import from `eidos_shared.types`, `identity.config`, `identity.voice_identity`, `identity.soul_manager`, `autonomy_core.stress`, `autonomy_core.psychometric`, `apperception.layer`
- **Testing:** Use existing test patterns in `identity/tests/`; **unit tests in `tests/voice_identity/`**, `tests/voice_safety/`, `tests/psychometric/`, `tests/offline_crystallization/`, `tests/session_inject/`; **integration in `tests/integration/test_phase5_*.py`**
- **Docs:** Docstrings for all public classes/functions; update `../../README.md` if new public API
- **Commits:** One logical commit per subtask group (5.0.x, 5.1.x, etc.)
- **Critical Path:** Configs → VoiceIdentityStore (+portalocker) → VoiceSafetyMonitor (+observe_lucidity) → DreamCycle Integration → SOUL/Stress Verify → PsychometricValidator (autonomy-core) → OfflineCrystallization → SessionInject (+SessionContextLoader) → Validation
- **Hindsight:** All persistence `save_state()` methods prepare structured content for `hindsight_retain`; actual calls via Hermes Agent tool system
- **PRERS_DIMENSIONS:** Single source in `eidos_shared.types` (11 dimensions) — used by PsychometricValidator, SOULManager, StressDetector, MayumiReview
- **VoiceIdentityStore singleton:** Global instance via `get_identity_store()`, thread-safe with `threading.Lock`, **`portalocker` file locking for multi-process**, atomic JSON writes
- **VoiceSafetyMonitor fail-soft:** Never raises into dream cycle; violations logged, report returned; **`observe_lucidity(voice_id, markers, stress_event)` hook matches dream_phase4.py 4.16.2**
- **PsychometricValidator T10.2 compliance:** IRT/DIF/Angoff only run when data supports them (participants ≥50, groups ≥10) — flags `run_irt`, `run_dif`; **embedded in autonomy-core as library**
- **Identity snapshot size cap:** Hard 8KB limit, trim priority: oldest drift → smallest PRERS deltas → old lucidity markers
- **Offline crystallization schedule:** Cron 06:30 (after 06:00 dream cycle) via `identity-crystallization.timer` or manual via MCP `crystallize_identity` tool
- **Psychometric validation schedule:** Weekly via `psychometric-validation.timer` (Mon 02:00) — reads Hindsight → PsychometricValidator → stores report in Hindsight
- **SessionContextLoader:** Loads `~/.hermes/session_context/identity.md` at autonomy-core tick startup → `StateVector.session_identity`; saves at tick end if SOUL.md mtime changed

---

## 🎯 Honoka Review Focus Areas

1. **Architecture Boundaries** — Cognitive primitives (VoiceIdentityStore, VoiceSafetyMonitor, PsychometricValidator, WhiteNoiseField, SessionInject, SessionContextLoader) MUST be imported/called from eidos services, NOT duplicated as services. **PsychometricValidator in autonomy-core (library), not prers-service**
2. **Data Flow Integrity** — VoiceIdentityStore → VoiceSafetyMonitor → DreamCycle → SOULManager → SessionInject → SessionContextLoader → StateVector: verify no stale reads, atomic persistence, file locking
3. **Fail-Soft Governance** — VoiceSafetyMonitor violations never crash dream cycle; PsychometricValidator conditional execution (T10.2) respects data availability; observe_lucidity hook never raises
4. **Config Isolation** — Single-source configs (voice_identity.yaml, voice_safety.yaml, psychometric.yaml) imported by all; no service-local overrides
5. **Voice Safety Loop** — StressDetector voice attribution → VoiceSafetyMonitor tracking → lucidity markers from dream → SOULManager drift → stress A_A channel (full loop verified) — **portalocker prevents concurrent write corruption**
6. **Cross-Session Continuity** — VoiceIdentityStore survives process restart; continuity report shows session history; identity.md injected into next session context via SessionContextLoader
7. **Psychometric Rigor** — CTT reliability always runs; IRT/DIF/Fairness conditional (T10.2); A/B comparison framework statistically sound; **weekly systemd timer, not ad-hoc**
8. **No Circular Dependencies** — identity ↔ autonomy-core ↔ prers-service ↔ apperception: verify import graph is DAG; PsychometricValidator in autonomy-core breaks potential cycle
9. **Performance** — Dream cycle + VoiceIdentityStore + VoiceSafetyMonitor + PsychometricValidator (weekly) must complete within existing time budgets; profile hot paths; file lock overhead < 1ms
10. **Test Coverage** — Target ~480 tests across all Phase 5 modules (unit + integration); **concurrent write test for VoiceIdentityStore (4 processes × 100 writes)**

---

## 📋 G1 Demo Requirements (Honoka's Gate)

| Demo                                   | Subtask | Success Criteria                                                                                     |
|----------------------------------------|---------|------------------------------------------------------------------------------------------------------|
| VoiceIdentityStore concurrent write    | 5.1.3   | 4 processes × 100 writes = 400 sessions, zero corruption, all sessions counted                       |
| observe_lucidity interface             | 5.2.5   | dream_phase4.py `_feed_voice_safety_monitor` calls VoiceSafetyMonitor.observe_lucidity without error |
| PsychometricValidator in autonomy-core | 5.6.1   | `from autonomy_core.psychometric import PsychometricValidator` works, no prers-service bloat         |
| SessionContextLoader hydration         | 5.8.6.1 | autonomy-core tick startup loads identity.md → `StateVector.session_identity` populated              |
| portalocker file lock acquisition      | 5.0.5   | File lock acquired/released under concurrent access, no deadlock                                     |

---

## 📊 Phase 4 Baseline (for regression comparison)

### identity (Phase 4 Complete)
- **Total tests:** 391
- **Passed:** 391
- **Failed:** 12 (pre-existing, connection-related — **zero new failures allowed**)

### autonomy-core (Phase 4 Complete)
- **Total tests:** 2582
- **Passed:** 2582
- **Coverage:** All Phase 1-4 modules covered

### predict-learn (Phase 4 Complete)
- **Total tests:** 175
- **Passed:** 175

### apperception (Phase 4 Complete)
- **Total tests:** 151
- **Passed:** 151

---

## 🎯 Phase 5 Test Targets (from DREAM_CYCLE_MERGE_SUBPLAN + new modules)

| Test Group                                                                                                  | Target Count   | Priority |
|-------------------------------------------------------------------------------------------------------------|----------------|----------|
| Voice Identity Store (VoiceIdentityVector, CrossSessionIdentityState, VoiceIdentityStore, portalocker)      | ~75            | 🔴 P0    |
| Voice Safety Monitor (SafetyLevel, violations, lucidity, duration, tonality, stuck voice, observe_lucidity) | ~95            | 🔴 P0    |
| Dream Cycle Integration (VoiceIdentity + VoiceSafety + SOUL + Stress + SessionInject)                       | ~80            | 🔴 P0    |
| Psychometric Validation (CTT, IRT, Validity, DIF, Fairness, StandardSetting, Validator)                     | ~120           | 🟠 P1    |
| Offline Crystallization (WhiteNoiseField, atrophy, SOUL integration)                                        | ~45            | 🟠 P1    |
| Identity Snapshot (parser, extractors, size cap, injection) + SessionContextLoader                          | ~65            | 🟠 P1    |
| **Total Target**                                                                                            | **~480 tests** |          |

---

## 🚀 Start Signal

**Erika:** *"Pixie, Phase 4 is done — 2582/2582 autonomy-core tests, 391/391 identity tests. Phase 5 starts with 5.0.1 — VoiceIdentityStore config as the foundation. Everything in Phase 5 depends on cross-session voice identity continuity: VoiceSafetyMonitor needs it for session tracking, DreamCycle needs it for continuity reports, PsychometricValidator needs it for per-voice PRERS baselines. Config drift killed Phase 1 once — we don't repeat that. Report back at G1 with config validation tests passing."*

**Honoka:** *"Architecture review at G1 will focus on: VoiceIdentityStore singleton boundaries (no global state leaks), VoiceSafetyMonitor fail-soft contract (never raises into dream cycle), PsychometricValidator T10.2 conditional execution (IRT/DIF flags), identity snapshot 8KB hard cap enforcement, and the full voice safety loop: StressDetector attribution → VoiceSafetyMonitor tracking → DreamCycle lucidity → SOULManager drift → StressDetector A_A channel. No implementation before G1 pass."*

---

## 📈 Implementation Order (Week-by-Week)

| Week    | Focus                                   | Subtasks           | Key Deliverables                                             |
|---------|-----------------------------------------|--------------------|--------------------------------------------------------------|
| **5.1** | **Configs + Voice Identity Foundation** | 5.0, 5.1           | 3 configs, VoiceIdentityStore with persistence               |
| **5.2** | **Voice Safety + Dream Integration**    | 5.2, 5.3, 5.4, 5.5 | VoiceSafetyMonitor, DreamCycle wiring, SOUL/Stress verify    |
| **5.3** | **Psychometric + Offline Cognitive**    | 5.6, 5.7           | PsychometricValidator in autonomy-core, WhiteNoiseField      |
| **5.4** | **Session Injection + Validation**      | 5.8, 5.9           | SessionInject identity.md, E2E integration tests, regression |

---

## 📋 Dependencies on Prior Phases

| Phase | Required Deliverable                                                                                                                                                                                                                                           | Used By (Phase 5)                                                              |
|-------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| 1     | `IntrinsicDesireEngine`, `MeaningGenerationEngine`, `MotiveHierarchy`, `config/thresholds.yaml` (partial)                                                                                                                                                      | PsychometricValidator baseline, SOULManager                                    |
| 2     | `ThreeFilter`, `EthicsGate`, `ComponentContracts`, `VoiceContract`, `ToolPolicyRegistry`                                                                                                                                                                       | VoiceSafetyMonitor CONSTRAINT_VIOLATION, MayumiReview                          |
| 3     | `TeleologicalConfig`, `AutonomousGoalGenerator`, `GoalPursuitMonitor`, `TeleologicalPersistence`, `AgendaEngine`, `StateVector`                                                                                                                                | DreamCycle integration, PsychometricValidator session context                  |
| 4     | **ALL Phase 4 modules** (RealityTestingLayer, SocialModel, SOULManager, RealityTest, 3-channel Stress, ApperceptionLayer, ForwardModel, EffectGateway, ToolRegistry, CounterfactualPatch, MayumiReview, Rumination, SelfEfficacy, CouplingMonitor, FreeEnergy) | **Direct dependencies** — Phase 5 builds ON Phase 4 dream_phase4.py extensions |

---

*Created: 2026-12-16*  
*Author: Erika (Chiba Erika)*  
*Status: 🔄 **PLANNING COMPLETE** — Ready for G1 Design Review*