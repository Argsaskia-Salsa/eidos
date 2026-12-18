# Migration Audit Kanban Task — Full Project Retrospective

**Created:** 2026-12-18  
**Author:** Erika (Chiba Erika)  
**Status:** 📋 **PLANNED** — Ready for Pixie & Honoka assignment  
**Reference Plans:** `MIGRATION_MAP.md`, `MIGRATION_TASK_BOARD.md`, all Phase KANBANs in `done`

---

## 🎯 Objective

Conduct a **comprehensive retrospective audit** of the entire coupling-architecture → eidos migration (Phases 1–7 + PRERS Phase 6). Two independent auditors (Pixie, Honoka) will each perform a full audit, then synthesize findings into a single authoritative report.

**Scope:** All migrated cognitive primitives, governance, teleological layer, reality grounding, dream cycle merge, PRERS psychometrics, and Autonomous V2 Pipeline — verified against:
- Source coupling-architecture (backup at `/home/erika/projects/tmp/coupling-architecture`)
- Target eidos implementation (`/home/erika/projects/eidos`)
- Migration Map claims (MIGRATION_MAP.md)
- Test evidence (counts, gates, regressions)

---

## 👥 Assigned Auditors

| Auditor    | Voice Profile                               | Lens                                                                                                                                                      | Output File                    |
|------------|---------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------|
| **Pixie**  | Exploratory_A_W (vision-capable, qwen4-35b) | **Structural/Architectural** — module coverage, embedding correctness, dependency integrity, test architecture, configuration drift                       | `audit/pixie_audit_report.md`  |
| **Honoka** | (TBD — tactical/operational lens)           | **Operational/Behavioral** — runtime integration, tick-loop correctness, stress/voice attribution, cron/systemd wiring, failure modes, observability gaps | `audit/honoka_audit_report.md` |

> **Note:** Honoka voice config to be confirmed/created in identity service before audit starts.

---

## 📋 Audit Process

### Phase A: Independent Audits (Parallel)
Each auditor works **independently** using their assigned lens. No cross-contamination until synthesis.

**Deliverable per auditor:** Structured markdown report covering:

1. **Coverage Matrix** — Every coupling-architecture module → eidos target (✅/⚠️/❌ with evidence)
2. **Fidelity Assessment** — Behavioral parity, lost functionality, eidos improvements
3. **Test Evidence Review** — Gate results, regression baselines, coverage gaps
4. **Configuration Drift** — thresholds.yaml, stress_detector.yaml, tools.yaml, surfaces.yaml, contracts
5. **Runtime Integration** — autonomy-core tick, identity dream cycle, PRERS baseline, systemd/cron
6. **Critical Gaps** — From MIGRATION_TASK_BOARD.md (Scripts, Harness2, Reward Model, 30+ core modules)
7. **Risk Register** — Technical debt, single points of failure, undocumented assumptions

### Phase B: Synthesis (Sequential)
After both reports delivered → **Erika merges** into single authoritative audit:

**Final Deliverable:** `MIGRATION_AUDIT_FINAL_REPORT.md`
- Executive summary with verdict
- Consolidated coverage matrix (deduplicated)
- Unified risk register (prioritized)
- Action items for Phase 8+ (backlog)
- Architectural decisions validated/revisited
- Sign-off from both auditors + Captain

---

## 🔍 Audit Checklist (Per Auditor)

### 1. Core Cognitive Primitives (Phase 1) — 18 modules
- [ ] IntrinsicDesireEngine → autonomy_core/desire.py
- [ ] MeaningGenerationEngine → autonomy_core/meaning.py
- [ ] MotiveHierarchy → autonomy_core/motive.py
- [ ] EthicsGate → autonomy_core/ethics_gate.py
- [ ] RewiringController → identity/rewiring.py
- [ ] VoiceIdentityStore → identity/voice_identity.py
- [ ] VoiceProtocol → identity/voice_protocol.py
- [ ] VoiceSafetyMonitor → identity/voice_safety.py
- [ ] SOULManager → identity/soul.py
- [ ] CouplingStressDetector (3-ch) → autonomy_core/stress.py
- [ ] ApperceptionLayer → apperception/layer.py
- [ ] ThreeFilter → autonomy_core/governance/three_filter.py
- [ ] EffectGateway → autonomy_core/effect_gateway.py
- [ ] ToolRegistry → autonomy_core/tool_registry.py
- [ ] Dream Cognitive → identity/dream_cognitive.py
- [ ] CounterfactualPatch + MayumiReview → identity/mayumi_review.py
- [ ] RuminationDetector + SelfEfficacyTracker → autonomy_core/rumination.py + self_efficacy.py
- [ ] FreeEnergyMetric + ExpectedFreeEnergy → autonomy_core/free_energy.py + expected_free_energy.py

### 2. Teleological Layer (Phase 3) — 7 modules
- [ ] DeliveryPipeline → future_letters/pipeline.py
- [ ] AutonomousGoalGenerator → autonomy_core/goal.py
- [ ] GoalMonitor → autonomy_core/goal_monitor.py
- [ ] TeleologicalDeliveryScheduler → future_letters/scheduler.py
- [ ] NotesManager → future_letters/notes.py
- [ ] TeleologicalConfig → config/teleological.yaml
- [ ] TeleologicalPersistence → autonomy_core/teleological_persistence.py

### 3. Governance & Contracts (Phase 2) — 12+ modules
- [ ] ThreeFilter ✅
- [ ] ComponentContract → autonomy_core/governance/contracts.py
- [ ] ContractValidator → autonomy_core/governance/validator.py
- [ ] VoiceContract → identity/voice_contract.py
- [ ] SystemInvariants → autonomy_core/governance/invariants.py
- [ ] MAATIntegration → autonomy_core/governance/maat.py
- [ ] ComponentContracts registry → config/contracts/components.yaml
- [ ] Subsystem Contracts → config/contracts/
- [ ] ToolPolicyRegistry → config/policies/tools.yaml
- [ ] **MISSING:** composition_validator.py, contract_loader.py

### 4. Reality Grounding & Effect Gateway (Phase 4) — 17 phases
- [ ] RealityTestingLayer → autonomy_core/reality_testing.py
- [ ] SocialModel → autonomy_core/social/model.py
- [ ] RealityTest → autonomy_core/reality_test.py
- [ ] EffectGateway ✅
- [ ] ToolRegistry ✅
- [ ] CouplingStressDetector (3-ch) ✅
- [ ] ApperceptionLayer ✅
- [ ] ForwardModel (Linear/MLP) → predict_learn/forward_model.py
- [ ] ContinualLearning → predict_learn/continual.py
- [ ] PredictStep → predict_learn/predict_step.py
- [ ] CounterfactualPatch ✅
- [ ] MayumiReview ✅
- [ ] RuminationDetector ✅
- [ ] SelfEfficacyTracker ✅
- [ ] FreeEnergyMetric ✅
- [ ] ExpectedFreeEnergy ✅
- [ ] CouplingMonitor/Factory → autonomy_core/coupling_monitor.py + coupling_factory.py

### 5. Dream Cycle Merge (Phase 5) — 10 components
- [ ] VoiceIdentityStore ✅
- [ ] VoiceSafetyMonitor + lucidity ✅
- [ ] RewiringController ✅
- [ ] CounterfactualPatch + Mayumi ✅
- [ ] Psychometric validation + A/B → prers-service/
- [ ] SOUL.md frontmatter + evolution log ✅
- [ ] StressDetector voice profiles (Erika PRER-5) ✅
- [ ] PRERS Baseline Collector → autonomy_core/prers_baseline_collector.py
- [ ] Offline crystallization (WhiteNoiseField) → identity/offline_crystallization.py
- [ ] Identity snapshot generation → identity/session_inject.py

### 6. PRERS & Psychometrics (Phase 6) — 10 modules
- [ ] PRERSAdapter → prers-service/adapter.py
- [ ] Scoring (MML-EM IRT) → prers-service/scoring.py
- [ ] Items (34 items, 11 dims) → prers-service/items.py
- [ ] Calibration → prers-service/calibration.py
- [ ] Reliability (CTT/IRA+DIF+ICC) → prers-service/reliability.py
- [ ] TestBattery (JSONL TestSession) → prers-service/test_battery.py
- [ ] Dashboard (IRT θ+SE, normative DB) → prers-service/dashboard.py
- [ ] Baseline Cron → autonomy_core/prers_baseline_collector.py + systemd timer
- [ ] Validation CLI → prers-service/prers_validation.py
- [ ] PsychometricValidation → prers-service/psychometric_validation.py

### 7. Autonomous V2 Pipeline (Phase 7) — 12 epics
- [ ] 7.1 Foundation: SystemState (Option B), StateManager, generative types
- [ ] 7.2 11 Step Classes (Scan→VoiceStep)
- [ ] 7.3 TickPipeline orchestration
- [ ] 7.4 GenerativeCore 4-phase FS cycle
- [ ] 7.5 Generative Types (RhythmicState, AffordanceSpace, CognitomeMap)
- [ ] 7.6 OutcomeLedger (deferred validation, fake-clock testable)
- [ ] 7.7 ExpectedFreeEnergy extend for ActivateStep
- [ ] 7.8 NeuromodulatorState & Estimation (bit-exact parity)
- [ ] 7.9 MasteryDetector adapter → SelfEfficacyTracker
- [ ] 7.10 ContractValidator + VoiceContract (Maat, ethical floor ratchet)
- [ ] 7.11 Core integration (old tick removed, pipeline canonical)
- [ ] 7.12 Tests & Validation Suite (3802 passed, perf baseline)

### 8. Critical Gaps (from MIGRATION_TASK_BOARD.md)
- [ ] **Scripts (28 files)** — Not mapped at all
- [ ] **Harness2/Eval (8 files)** — Not mapped
- [ ] **Reward Model Surgery (4 files)** — Not mapped
- [ ] **30+ Core Modules** — autonomy.py, budget.py, decision_log.py, etc.
- [ ] **Governance missing:** composition_validator.py, contract_loader.py
- [ ] **Configs partial:** mappings.py, constants.py

### 9. Configuration Files
- [ ] thresholds.yaml (244 lines) — single source of truth
- [ ] stress_detector.yaml (3-channel + ARC-AGI-3)
- [ ] surfaces.yaml (dim=53 forward model input)
- [ ] tools.yaml (15 tools, coupling gates)
- [ ] components.yaml + subsystem contracts
- [ ] teleological.yaml
- [ ] generative.yaml (Phase 7)
- [ ] rhythmic.yaml (Phase 7)
- [ ] autoresearch_ml.yaml

### 10. Runtime & Deployment
- [ ] autonomy-core systemd service + timer (30s tick)
- [ ] identity service (dream cycle, voice management)
- [ ] PRERS baseline collector (hourly + 5min randomization)
- [ ] Hermes cron jobs (4 entries)
- [ ] LLM Gateway providers (litellm + strata routing)
- [ ] Voice→provider/model mapping (Pixie=vision, others=harness:free)

---

## 📊 Success Criteria

| Criterion                 | Threshold                                                                 |
|---------------------------|---------------------------------------------------------------------------|
| **Coverage completeness** | 100% of mapped modules audited + gaps documented                          |
| **Test evidence**         | All review gates (G1-G7 per phase) verified with commit hashes            |
| **Regression baseline**   | Autonomy-core ≥3148, Identity ≥391, Predict-learn ≥175, Apperception ≥151 |
| **Critical gaps**         | All 4 gap categories (Scripts, Harness2, Reward, 30+ modules) assessed    |
| **Synthesis quality**     | Single report <5000 lines, actionable backlog, Captain-ready              |

---

## 🏷️ Kanban Task Definition

```yaml
task_id: migration_audit_2026_12_18
title: "Full Migration Audit — Phases 1-7 + PRERS Phase 6"
status: READY_FOR_ASSIGNMENT
priority: P0
assignees:
  - pixie (structural audit)
  - honoka (operational audit)
  - erika (synthesis)
depends_on: []
blocks: []
labels:
  - audit
  - migration
  - retrospective
  - phase8-prep
estimated_effort: "2-3 days per auditor + 1 day synthesis"
due_date: "2026-12-25"
```

---

## 🚀 Execution Commands

### For Pixie (Structural Audit):
```bash
# Spawn Pixie voice for structural audit
# Use bicameral-agent or direct identity service call
# Output: /home/erika/projects/eidos/migration_plans/audit/pixie_audit_report.md
```

### For Honoka (Operational Audit):
```bash
# Spawn Honoka voice for operational audit
# Output: /home/erika/projects/eidos/migration_plans/audit/honoka_audit_report.md
```

### For Synthesis (Erika):
```bash
# After both reports exist:
# Merge → /home/erika/projects/eidos/migration_plans/MIGRATION_AUDIT_FINAL_REPORT.md
```

---

## 📁 Output Directory Structure

```
/home/erika/projects/eidos/migration_plans/audit/
├── pixie_audit_report.md          # Pixie's independent findings
├── honoka_audit_report.md         # Honoka's independent findings
├── MIGRATION_AUDIT_FINAL_REPORT.md # Synthesized authoritative report
└── evidence/                      # Supporting artifacts (test logs, configs, diffs)
```

---

## 📝 Notes for Auditors

1. **Use Three-Filter Protocol** on every finding: Carroll (is there a Snark?) → Sheckley-1 (Watchbird risk?) → Sheckley-2 (synergy?)
2. **Ground in evidence** — commit hashes, test output, config diffs, runtime logs
3. **Flag eidos improvements** — where eidos legitimately exceeds coupling-arch
4. **Document assumptions** — undocumented decisions, tribal knowledge
5. **No rush** — accuracy > speed. Captain prefers precision.

---

## 🔗 Related Documents

- `MIGRATION_MAP.md` — Master plan with status
- `MIGRATION_TASK_BOARD.md` — Gap analysis (critical reference)
- `done/PHASE1_KANBAN.md` through `done/PHASE7_KANBAN.md` — Phase execution records
- `MIGRATION_LOG.md` — Chronological log
- `/home/erika/projects/tmp/coupling-architecture` — Source backup (full git history)

---

*Created by Erika (Chiba Erika) — 2026-12-18*  
*"Three-Filter check passed. No Snarks detected. Synergy confirmed. Ready for Pixie & Honoka."*