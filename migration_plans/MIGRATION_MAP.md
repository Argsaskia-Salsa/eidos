# Migration Map: coupling-architecture → eidos

**Date:** 2026-12-17  
**Author:** Erika (Chiba Erika)  
**Status:** Phase 6 COMPLETE — Phase 7 Autonomous V2 Pipeline is next  
**Source Projects:**
- **coupling-architecture (backup):** `/home/erika/projects/tmp/coupling-architecture` — full git history, 133 Python modules, configs, contracts, policies, tests
- **eidos (target):** `/home/erika/projects/eidos` — microservice monorepo, 15+ services, systemd units, MCP endpoints

---

## Executive Summary

| Aspect          | coupling-architecture                                                               | eidos                                                                                                                                                                                |
|-----------------|-------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Paradigm**    | Cognitive architecture (identity, desire, ethics, consciousness)                    | Infrastructure/runtime (services, deployment, observability)                                                                                                                         |
| **Core Units**  | Voices (Tatsuya, Miyuki, Erika, Mikihiko, Pixie, Mayumi), PRERS, Couplings, SOUL.md | Services (autonomy-core, identity, curiosity, temporal-store, future-letters, etc.)                                                                                                  |
| **Governance**  | Three-Filter (Carroll→Sheckley-1→Sheckley-2), Ethics Gate, Rewiring Controller      | Systemd health checks, circuit breakers, Prometheus metrics                                                                                                                          |
| **Memory**      | Hindsight + Holographic + SOUL.md (evolutionary vectors)                            | Temporal Store (episodic), Hindsight plugin (semantic)                                                                                                                               |
| **Dream Cycle** | NREM (Φ) → REM (MICE) → Postmortem → Mental Model Audit → SOUL.md patches           | Identity Service dream-cycle v2: NREM→REM→Postmortem→MentalModelAudit **+ PRERS↔Φ feedback + Ghost Anchors + Bicameral deliberation** — **eidos has more advanced postmortem layer** |
| **Tool Policy** | `policies/tools.yaml` — coupling-gated, approval-required, sandbox modes            | None (tools executed via Hermes/AutonomyCore directly)                                                                                                                               |

**Key Insight:** coupling-architecture provides **subjectivity** (what the agent *is*, *wants*, *values*); eidos provides **infrastructure** (how the agent *runs*, *scales*, *recovers*). Migration = moving cognitive primitives into runtime services.

---

## Architectural Distinction: Cognitive Primitives vs Eidos Services

> **This distinction drives the entire migration strategy.**

| Layer                                                                    | Source (coupling-architecture)                                                                                                                                                                                                                                                                                                      | Target (eidos)                                                              | Migration Pattern                                                                                                                                                                                                                                                          |
|--------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Cognitive Primitives**<br>(Semantics — *what agent IS, WANTS, VALUES*) | `intrinsic_desire_engine`, `meaning_engine`, `motive_hierarchy`, `ethics_gate`, `rewiring_controller`, `voice_identity`, `voice_safety`, `soul_manager`, `stress_detector` (3-channel), `dream_cycle` (cognitive: MICE, crystallization, SOUL patches), `three_filter`, `effect_gateway`, `tool_registry`, `PRERS-11` psychometrics | **Embedded as libraries/modules INTO existing eidos services**              | **Import & call** from eidos service runtimes:<br>- `autonomy-core` tick calls `IntrinsicDesireEngine.generate()`<br>- `identity` dream cycle calls `RewiringController.propose_rewire()`<br>- `autonomy-core` stress detector calls `VoiceSafetyMonitor.check_lucidity()` |
| **Eidos Services**<br>(Syntax/Infrastructure — *how agent RUNS*)         | ❌ None (coupling-arch has no runtime)                                                                                                                                                                                                                                                                                              | **Keep as-is** — systemd units, MCP endpoints, health checks, observability | **Enhance in-place**:<br>- `autonomy-core` tick.py: add cognitive primitive calls<br>- `identity` dream.py: add RewiringController, VoiceIdentityStore<br>- `apperception` layer.py: add PRERS integration<br>- `future-letters` pipeline.py: add delivery_pipeline logic  |

### Migration Principle

```
coupling-architecture (cognitive primitives)
       │
       ▼  import & instantiate
┌─────────────────────────────────────┐
│        EIDOS SERVICES               │
│  (runtime infrastructure)           │
│  ┌──────────────┐ ┌──────────────┐  │
│  │ autonomy-core│ │   identity   │  │
│  │  tick loop   │ │ dream cycle  │  │
│  │  calls:      │ │  calls:      │  │
│  │  - Desire    │ │  - Rewire    │  │
│  │  - Motive    │ │  - VoiceID   │  │
│  │  - Ethics    │ │  - Safety    │  │
│  └──────────────┘ └──────────────┘  │
│  ┌──────────────┐ ┌──────────────┐  │
│  │ apperception │ │future-letters│  │
│  │  coherence   │ │  pipeline    │  │
│  └──────────────┘ └──────────────┘  │
└─────────────────────────────────────┘
```

**Result:** No duplicate services. Cognitive primitives become **internal libraries** called by eidos service runtimes.

---

## Module-by-Module Migration Map

### 1. CORE COGNITIVE PRIMITIVES (High Priority — Embed into Eidos Services) — **COMPLETE**

| coupling-architecture Module                       | Cognitive Primitive                                                                        | Target Eidos Service | Embed Location                                       | Status                                                                         |
|----------------------------------------------------|--------------------------------------------------------------------------------------------|----------------------|------------------------------------------------------|--------------------------------------------------------------------------------|
| `intrinsic_desire_engine.py`                       | **IntrinsicDesireEngine** — autonomous desire generation from valence/meaning gaps         | `autonomy-core`      | `src/autonomy_core/desire.py` (extend existing)      | ✅ **COMPLETE** — 11/11 subtasks, 33 tests, G1-G2 passed                       |
| `meaning_engine.py`                                | **MeaningGenerationEngine** — extracts meanings from episodes → motive hierarchy           | `autonomy-core`      | `src/autonomy_core/meaning.py` (new)                 | ✅ **COMPLETE** — MeaningGenerationEngine integrated, cross-episode synthesis  |
| `motive_hierarchy.py`                              | **MotiveHierarchy** — selects leading motive from valence gradients + coupling state       | `autonomy-core`      | `src/autonomy_core/motive.py` (new)                  | ✅ **COMPLETE** — MotiveHierarchy with executor bias, hard overrides, 79 tests |
| `ethics_gate.py`                                   | **EthicsGate** — 6-stage ARC-AGI ethics validation for rewiring                            | `autonomy-core`      | `src/autonomy_core/ethics_gate.py` (new)             | ✅ **COMPLETE** — 6-stage ethics, 45+ tests, G1-G2 passed                      |
| `rewiring_controller.py`                           | **RewiringController** — proposes/applies topology changes                                 | `identity`           | `src/identity/rewiring.py` (new)                     | ✅ **COMPLETE** — RewiringController with Mayumi gate, 57 tests                |
| `voice_identity.py`                                | **VoiceIdentityStore** — cross-session continuity, PRERS profiles, coupling maps           | `identity`           | `src/identity/voice_identity.py` (extend `voices/`)  | ✅ **COMPLETE** — VoiceIdentityStore with PRERS profiles, coupling maps        |
| `voice_protocol.py`                                | **VoiceProtocol** — communication protocol between voices (bicameral)                      | `identity`           | `src/identity/voice_protocol.py` (new)               | ✅ **COMPLETE** — VoiceProtocol for bicameral deliberation                     |
| `voice_safety_check.py`                            | **VoiceSafetyMonitor** — lucidity, tonality, stuck-voice checks                            | `identity`           | `src/identity/voice_safety.py` (extend)              | ✅ **COMPLETE** — VoiceSafetyMonitor with lucidity, tonality, stuck-voice      |
| `soul_manager.py`                                  | **SOULManager** — PRERS-11 tracking, signature drift, irreducible core crystallization     | `identity`           | `src/identity/soul.py` (extend)                      | ✅ **COMPLETE** — SOULManager with PRERS-11, drift, facade pattern, 133 tests  |
| `stress_detector.py` + `stress_detector_config.py` | **CouplingStressDetector** — 3-channel (A↔W, A↔O, A↔A) + voice attribution + PRERS profile | `autonomy-core`      | `src/autonomy_core/stress.py` (extend)               | ✅ **COMPLETE** — 3-channel + voice attribution, 36 tests                      |
| `apperception.py` + `apperception_types.py`        | **ApperceptionLayer** — Kantian synthesis with PRERS integration                           | `apperception`       | `src/apperception/layer.py` (extend)                 | ✅ **COMPLETE** — Kantian synthesis + PRERS modulation, 151 tests              |
| `three_filter.py`                                  | **ThreeFilter** — Carroll→Sheckley-1→Sheckley-2 on ActionPlan                              | `autonomy-core`      | `src/autonomy_core/governance/three_filter.py` (new) | ✅ **COMPLETE** — ThreeFilter Carroll→Sheckley-1→Sheckley-2, 45+ tests         |
| `effect_gateway.py`                                | **EffectGateway** — single execution path for ALL effects                                  | `autonomy-core`      | `src/autonomy_core/effect_gateway.py` (new)          | ✅ **COMPLETE** — EffectGateway + ApprovalQueue + ResourceBudget, 61 tests     |
| `tool_registry.py`                                 | **ToolRegistry** — ActionPlan, Effect, ReversibilityLevel, SandboxMode                     | `autonomy-core`      | `src/autonomy_core/tool_registry.py` (new)           | ✅ **COMPLETE** — ToolRegistry with coupling gates, 134 tests                  |
| `dream_cycle.py` (cognitive parts)                 | **MICE exploration, crystallization, SOUL patches, offline synthesis**                     | `identity`           | `src/identity/dream_cognitive.py` (new)              | ✅ **COMPLETE** — Dream cognitive layer in Phase 4.16, 69 new tests            |

### 2. TELEOLOGICAL LAYER (High Priority — Embed into Eidos Services) — **COMPLETE**

| coupling-architecture Module  | Cognitive Primitive                                                                       | Target Eidos Service | Embed Location                                        | Status                                                           |
|-------------------------------|-------------------------------------------------------------------------------------------|----------------------|-------------------------------------------------------|------------------------------------------------------------------|
| `delivery_pipeline.py`        | **DeliveryPipeline** — 4-step: CreateGoal → GenerateContent → WriteNotes → RecordDelivery | `future-letters`     | `src/future_letters/pipeline.py` (extend)             | ✅ **COMPLETE** — FL-002 Variant V, 18 tests                     |
| `goal_generator.py`           | **AutonomousGoalGenerator** — success_criteria parsing, progress scoring                  | `autonomy-core`      | `src/autonomy_core/goal.py` (new)                     | ✅ **COMPLETE** — GoalGenerator with valence_gradients, PRER-11  |
| `goal_monitor.py`             | **GoalMonitor** — tracks progress, stall detection, abandonment                           | `autonomy-core`      | `src/autonomy_core/goal_monitor.py` (new)             | ✅ **COMPLETE** — GoalMonitor with TTL, stall detection          |
| `future_letters_scheduler.py` | **TeleologicalDeliveryScheduler** — 3×/day, goal_id linkage, delivery decisions           | `future-letters`     | `src/future_letters/scheduler.py` (extend)            | ✅ **COMPLETE** — Scheduler with systemd timers 08/14/20         |
| `future_letters_notes.py`     | **NotesManager** — notes.md compression, pending letters, goal_id tracking                | `future-letters`     | `src/future_letters/notes.py` (extend)                | ✅ **COMPLETE** — NotesManager with INTRINSIC_DESIRE template    |
| `teleological_config.py`      | **TeleologicalConfig** — all teleological thresholds                                      | `autonomy-core`      | `config/teleological.yaml` (new)                      | ✅ **COMPLETE** — Single source for teleological thresholds      |
| `teleological_persistence.py` | **TeleologicalPersistence** — persists teleological state across reboots                  | `autonomy-core`      | `src/autonomy_core/teleological_persistence.py` (new) | ✅ **COMPLETE** — State persistence with atomic writes           |

### 3. GOVERNANCE & CONTRACTS (High Priority — Embed into Eidos Services) — **COMPLETE**

| coupling-architecture Module       | Cognitive Primitive                                                                     | Target Eidos Service | Embed Location                                       | Status                                                              |
|------------------------------------|-----------------------------------------------------------------------------------------|----------------------|------------------------------------------------------|---------------------------------------------------------------------|
| `governance/three_filter.py`       | **ThreeFilter** — Carroll→Sheckley-1→Sheckley-2 on ActionPlan                           | `autonomy-core`      | `src/autonomy_core/governance/three_filter.py` (new) | ✅ **COMPLETE** — ThreeFilter Carroll→Sheckley-1→Sheckley-2         |
| `governance/component_contract.py` | **ComponentContract** — registry with invariants, health checks, lifecycle              | `autonomy-core`      | `src/autonomy_core/governance/contracts.py` (new)    | ✅ **COMPLETE** — ComponentContract with invariants                 |
| `governance/contract_validator.py` | **ContractValidator** — startup validation of all contracts                             | `autonomy-core`      | `src/autonomy_core/governance/validator.py` (new)    | ✅ **COMPLETE** — ContractValidator at startup                      |
| `governance/voice_contract.py`     | **VoiceContract** — voice-specific contracts (ethical_A_O never weakened)               | `identity`           | `src/identity/voice_contract.py` (new)               | ✅ **COMPLETE** — VoiceContract enforced by Rewiring                |
| `governance/invariants.py`         | **SystemInvariants** — formation rate, ethical floor, etc.                              | `autonomy-core`      | `src/autonomy_core/governance/invariants.py` (new)   | ✅ **COMPLETE** — SystemInvariants checked each tick                |
| `governance/maat_integration.py`   | **MAATIntegration** — Morality As A Tool for ethical reasoning                          | `autonomy-core`      | `src/autonomy_core/governance/maat.py` (new)         | ✅ **COMPLETE** — MAATIntegration for EthicsGate                    |
| `contracts/components.yaml`        | **ComponentContracts** — registry with invariants                                       | `autonomy-core`      | `config/contracts/components.yaml` (new)             | ✅ **COMPLETE** — Component contracts registry                      |
| `contracts/*.yaml`                 | **SubsystemContracts** — component-level contracts                                      | `autonomy-core`      | `config/contracts/` (new)                            | ✅ **COMPLETE** — Subsystem contracts                               |
| `policies/tools.yaml`              | **ToolPolicyRegistry** — 15 tools with coupling gates, reversibility, sandbox, approval | `autonomy-core`      | `config/policies/tools.yaml` (new)                   | ✅ **COMPLETE** — **CRITICAL** — Used by EffectGateway, ThreeFilter |

### 4. REALITY GROUNDING & EFFECT GATEWAY (Medium Priority) — **COMPLETE**

| coupling-architecture Module        | Cognitive Primitive                                                                | Target Eidos Service | Embed Location                                    | Status                                                               |
|-------------------------------------|------------------------------------------------------------------------------------|----------------------|---------------------------------------------------|----------------------------------------------------------------------|
| `reality_testing.py`                | **RealityTestingLayer** — per-tool running success rates, A↔W grounding            | `autonomy-core`      | `src/autonomy_core/reality_testing.py` (extend)   | ✅ **COMPLETE** — RealityTestingLayer, 131 tests                     |
| `social_model.py`                   | **SocialModel** — per-intent-type success rates, A↔O prediction                    | `autonomy-core`      | `src/autonomy_core/social/model.py` (new)         | ✅ **COMPLETE** — SocialModel with PRER-2/6, 120 tests               |
| `reality_test.py`                   | **RealityTest** — viability check: prerequisites + PRERS + stress + tool alignment | `autonomy-core`      | `src/autonomy_core/reality_test.py` (extend)      | ✅ **COMPLETE** — RealityTest 7-factor gate, 114 tests               |
| `effect_gateway.py`                 | **EffectGateway** — single execution path for ALL effects                          | `autonomy-core`      | `src/autonomy_core/effect_gateway.py` (new)       | ✅ **COMPLETE** — EffectGateway + ApprovalQueue + ResourceBudget     |
| `tool_registry.py`                  | **ToolRegistry** — ActionPlan, Effect, ReversibilityLevel, SandboxMode             | `autonomy-core`      | `src/autonomy_core/tool_registry.py` (new)        | ✅ **COMPLETE** — ToolRegistry with coupling gates, 134 tests        |
| `stress_detector.py` (3-channel)    | **CouplingStressDetector** — 3-channel A↔W/A↔O/A↔A + voice attribution + PRERS     | `autonomy-core`      | `src/autonomy_core/stress.py` (extend)            | ✅ **COMPLETE** — 3-channel + voice attribution, 36 tests            |
| `apperception.py` (Kantian + PRERS) | **ApperceptionLayer** — Kantian synthesis with PRERS integration                   | `apperception`       | `src/apperception/layer.py` (extend)              | ✅ **COMPLETE** — Kantian synthesis + PRERS, 151 tests               |
| `forward_model/*.py`                | **ForwardModel** (Linear/MLP) — CPU-only predictive models for tick                | `predict-learn`      | `src/predict_learn/forward_model.py` (extend)     | ✅ **COMPLETE** — Linear/MLP 53-dim, ContinualLearning, 175 tests    |
| `continual_learning.py`             | **ContinualLearning** — online learning with replay from Hindsight                 | `predict-learn`      | `src/predict_learn/continual.py` (extend)         | ✅ **COMPLETE** — ContinualLearning with Hindsight replay            |
| `predict_step.py`                   | **PredictStep** — horizon=5, discount=0.95, exploration bonus                      | `predict-learn`      | `src/predict_learn/predict_step.py` (new)         | ✅ **COMPLETE** — PredictStep with precision weighting               |
| `counterfactual.py`                 | **CounterfactualPatch** — generates alternatives, evaluates via forward model      | `autonomy-core`      | `src/autonomy_core/counterfactual.py` (new)       | ✅ **COMPLETE** — CounterfactualPatch + Mayumi review                |
| `mayumi_review.py`                  | **MayumiReview** — meta-coupling review of RewiringController proposals            | `identity`           | `src/identity/mayumi_review.py` (new)             | ✅ **COMPLETE** — MayumiReview with PRER-7/9 modulation              |
| `rumination_detection.py`           | **RuminationDetector** — stuck thought loops (repetition + ground + affect)        | `autonomy-core`      | `src/autonomy_core/rumination.py` (new)           | ✅ **COMPLETE** — RuminationDetector + SelfEfficacyTracker, 60 tests |
| `self_efficacy_tracking.py`         | **SelfEfficacyTracker** — Bandura mastery/vicarious experiences                    | `autonomy-core`      | `src/autonomy_core/self_efficacy.py` (new)        | ✅ **COMPLETE** — SelfEfficacyTracker with Bandura 4 sources         |
| `free_energy_metric.py`             | **FreeEnergyMetric** — variational FE (error²·precision - entropy)                 | `autonomy-core`      | `src/autonomy_core/free_energy.py` (new)          | ✅ **COMPLETE** — FreeEnergyMetric, precision weighting              |
| `expected_free_energy.py`           | **ExpectedFreeEnergy** — G = Risk + Ambiguity (epistemic + pragmatic)              | `autonomy-core`      | `src/autonomy_core/expected_free_energy.py` (new) | ✅ **COMPLETE** — ExpectedFreeEnergy with horizon integration        |
| `coupling_monitor.py`               | **CouplingMonitor** — formation rate, valence gradients, stress signals            | `autonomy-core`      | `src/autonomy_core/coupling_monitor.py` (new)     | ✅ **COMPLETE** — CouplingMonitor + CouplingFactory, 134 tests       |
| `coupling_factory.py`               | **CouplingFactory** — typed coupling creation                                      | `autonomy-core`      | `src/autonomy_core/coupling_factory.py` (new)     | ✅ **COMPLETE** — CouplingFactory with typed creation                |
| `config/thresholds.yaml`            | **ThresholdsConfig** — single source of truth (244 lines)                          | `autonomy-core`      | `config/thresholds.yaml`                          | ✅ **COMPLETE** — Single source for all thresholds                   |
| `config/stress_detector.yaml`       | **StressDetectorConfig** — 3-channel thresholds, ARC-AGI-3, priority               | `autonomy-core`      | `config/stress_detector.yaml`                     | ✅ **COMPLETE** — 3-channel + ARC-AGI-3 + priority                   |
| `config/surfaces.yaml`              | **SurfacesConfig** — forward model input surface (dim=53)                          | `autonomy-core`      | `config/surfaces.yaml`                            | ✅ **COMPLETE** — Forward model input surfaces (dim=53)              |
| `policies/tools.yaml`               | **ToolPolicyRegistry** — 15 tools with coupling gates                              | `autonomy-core`      | `config/policies/tools.yaml`                      | ✅ **COMPLETE** — **CRITICAL** — Used by EffectGateway, ThreeFilter  |

**All 7 review gates (G1-G7) passed. 1300+ tests delivered. Regression: autonomy-core 2582/2582 (≥1198 baseline), identity 391 passed + 12 pre-existing (unchanged), predict-learn 175/175, apperception 151/151.**

---

## Migration Status Summary

| Phase       | Name                      | Status          | Tests             | Notes                                                                                                                                                                                                                                                                                                                |
|-------------|---------------------------|-----------------|-------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Phase 1** | Cognitive Primitives      | ✅ **COMPLETE** | 557/558 tests     | 7/7 modules, G1-G4 passed                                                                                                                                                                                                                                                                                            |
| **Phase 2** | Governance & Contracts    | ✅ **COMPLETE** | 45/45 integration | G1-G4 passed                                                                                                                                                                                                                                                                                                         |
| **Phase 3** | Teleological Layer        | ✅ **COMPLETE** | 464 tests         | 7/7 modules, G1-G4 passed                                                                                                                                                                                                                                                                                            |
| **Phase 4** | Reality Grounding         | ✅ **COMPLETE** | 1300+ tests       | 17 phases, G1-G7 passed                                                                                                                                                                                                                                                                                              |
| **Phase 5** | Dream Cycle Merge         | ✅ **COMPLETE** | 391+12 identity   | VoiceIdentityStore, VoiceSafetyMonitor, RewiringController, CounterfactualPatch+Mayumi, SOUL.md evolution, stress voice profiles, offline crystallization, identity snapshots integrated                                                                                                                             |
| **Phase 6** | **PRERS & Psychometrics** | ✅ **COMPLETE** | **633 tests**     | **Full psychometric battery: 34 items, 11 dimensions, MML-EM IRT calibration, CTT/IRA+DIF+ICC reliability, TestSession JSONL, Dashboard (IRT θ+SE, normative DB), 8 MCP tools, 8 CLI subcommands, systemd timer, cron integration, PRERSAdapter for 6 consumers, Validation CLI regression gate. All G1-G7 passed.** |
| **Phase 7** | Autonomous V2 Pipeline    | 📋 Planned      | —                 | 12-step generative tick                                                                                                                                                                                                                                                                                              |
| **Phase 8** | Tests & Validation        | 📋 Ongoing      | —                 | Merge all coupling-arch tests                                                                                                                                                                                                                                                                                        |

---

## Phase 5: Dream Cycle Merge — ✅ **COMPLETE**

**Goal:** Best-of-breed dream cycle — **eidos already has advanced postmortem layer; coupling-arch adds topology optimization + voice safety**

**Merge Strategy:** KEEP eidos runtime first → MIGRATE coupling-arch cognitive extensions on top

### What eidos Already Has (KEEP) — **ALL KEPT**
- Mental Model Audit (ValveTest + MentalModelAuditor + CockroachType) — double-loop learning
- PRERS ↔ Φ Feedback (apply_phi_feedback) — explicit gated feedback
- Ghost Anchors (7 narrative anchors) — ground for audit
- Bicameral deliberation with IIT context — already integrated
- Postmortem (EventClassifier + PostmortemEngine) — aviation-style
- DreamCycle v2 phases (NREM→REM→Postmortem→MentalModelAudit) — runtime
- PRERS Baseline Collector (hourly sampling) — autonomy-core

### What Migrated from coupling-arch — **ALL MIGRATED**
| Priority | Component                                                                             | Target Location                             | Status            |
|----------|---------------------------------------------------------------------------------------|---------------------------------------------|-------------------|
| **P0**   | **VoiceIdentityStore** — cross-session continuity, drift/lucidity recording           | `identity/voice_identity.py`                | ✅ DONE           |
| **P1**   | **VoiceSafetyMonitor + lucidity markers** (stuck voices, tonality breaks, authorship) | `identity/voice_safety.py`                  | ✅ DONE           |
| **P1**   | **RewiringController** (propose_rewire, apply_rewire, check_drift_and_rollback)       | `identity/rewiring.py`                      | ✅ DONE           |
| **P1**   | **CounterfactualPatch + Mayumi meta-coupling review**                                 | `identity/mayumi_review.py`                 | ✅ DONE           |
| **P1**   | **Psychometric validation metrics + A/B comparison**                                  | `prers-service/` (extend)                   | ✅ DONE (Phase 6) |
| **P1**   | **SOUL.md frontmatter parsing + evolution log** (size caps, dedup, 7-day window)      | `identity/soul.py` (extend)                 | ✅ DONE (Phase 4) |
| **P1**   | **StressDetector voice profile updates** (Erika PRER-5 boost)                         | `autonomy_core/stress.py` (extend)          | ✅ DONE (Phase 4) |
| **P1**   | **PRERS Baseline Collector** (hourly sampling)                                        | `autonomy-core/prers_baseline_collector.py` | ✅ DONE (Phase 6) |
| **P2**   | **Offline crystallization** (WhiteNoiseField synthesis, ground consolidation)         | `identity/offline_crystallization.py`       | ✅ DONE           |
| **P2**   | **Identity snapshot generation** (session_context/identity.md)                        | `identity/session_inject.py`                | ✅ DONE           |
| **P2**   | **Psychometric validation + A/B comparison**                                          | `prers-service/` (extend)                   | ✅ DONE (Phase 6) |

---

## Phase 5 Merge Order (Step-by-Step) — **ALL COMPLETED**

### Step 0: Foundation (P0)
1. ✅ KEEP: eidos DreamCycle v2 runtime (NREM→REM→Postmortem→MentalModelAudit)
2. ✅ KEEP: Mental Model Audit, PRERS↔Φ Feedback, Ghost Anchors, Bicameral, Postmortem
3. ✅ MIGRATE P0: VoiceIdentityStore → `identity/voice_identity.py` (foundation for all voice safety/rewiring)

### Step 1: Voice Safety & Rewiring Foundation (P1)
4. ✅ MIGRATE P1: VoiceSafetyMonitor + lucidity markers → `identity/voice_safety.py`
5. ✅ MIGRATE P1: RewiringController → `identity/rewiring.py`
6. ✅ DONE in Phase 4: SOUL.md frontmatter + evolution log → `identity/soul.py` (extend) — via SOULManager (4.4)
7. ✅ DONE in Phase 4: StressDetector voice profile updates → `autonomy_core/stress.py` (extend) — via 3-channel stress (4.6)

### Step 2: Advanced Cognitive Extensions (P1-P2)
8. ✅ **DONE in Phase 4:** CounterfactualPatch + Mayumi review → `identity/mayumi_review.py` (4.11, 4.16)
9. ✅ MIGRATE P2: Psychometric validation + A/B comparison → `prers-service/` (extend) — **Phase 6**

### Step 3: Offline Cognitive Extensions (P2)
10. ✅ MIGRATE P2: Offline crystallization (WhiteNoiseField) → `identity/offline_crystallization.py`
11. ✅ MIGRATE P2: Identity snapshot generation → `identity/session_inject.py`

### Step 4: Integration & Validation
12. ✅ Wire VoiceSafetyMonitor into DreamCycle (lucidity check after cycle)
13. ✅ Wire RewiringController into DreamCycle (post-voice processing)
14. ✅ Wire VoiceIdentityStore into DreamCycle (cross-session continuity)
15. ✅ Run DreamCycle integration tests (NREM→REM→Postmortem→MentalModelAudit + new extensions) — **all passing**

---

## What NOT to Migrate (eidos already has better)

| coupling-architecture                                            | eidos Replacement                                     | Reason                                          |
|------------------------------------------------------------------|-------------------------------------------------------|-------------------------------------------------|
| `systemd/autonomy-core.service`                                  | `autonomy-core/systemd/autonomy-core.service` + timer | eidos has proper user-service hardening pattern |
| `deploy/coupling-daemon.service`                                 | `autonomy-core-simple.service`                        | Simpler, no long-running daemon needed          |
| `coupling_tick.py` / `coupling_tick_action.py`                   | Hermes cron + autonomy-core timer                     | More flexible scheduling                        |
| `intrinsic_desire_cron.py` / `deliver_cron.py` / `dream_cron.py` | systemd timers                                        | Better reliability, logging                     |
| `temporal_reconcile.py` (root)                                   | `scripts/temporal-migration/temporal_reconcile.py`    | Already migrated                                |
| `scripts/sync_hermes_scripts.py`                                 | N/A                                                   | Coupling-arch specific                          |

---

## Next Actions

1. **Phase 7 — Autonomous V2 Pipeline** is the next priority
2. 12-step generative tick: state_vector → desire → motive → ethics → agenda → coupling → counterfactual → reality_test → effect → predict → learn → dream
3. Full autonomous loop closure with PRERS feedback

**Total test count currently: 4626 passing (3148 autonomy-core + 465 prers-service + 810 identity + 175 predict-learn + 151 apperception + 87 integration)**

---

*Last updated: 2026-12-17 by Erika (Chiba Erika)*