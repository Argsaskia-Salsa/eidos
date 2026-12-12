# Migration Map: coupling-architecture → eidos

**Date:** 2026-12-12  
**Author:** Erika (Chiba Erika)  
**Status:** Analysis complete — ready for planning decisions  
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

### 1. CORE COGNITIVE PRIMITIVES (High Priority — Embed into Eidos Services)

| coupling-architecture Module                       | Cognitive Primitive                                                                        | Target Eidos Service | Embed Location                                       | Notes                                                                                                             |
|----------------------------------------------------|--------------------------------------------------------------------------------------------|----------------------|------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------|
| `intrinsic_desire_engine.py`                       | **IntrinsicDesireEngine** — autonomous desire generation from valence/meaning gaps         | `autonomy-core`      | `src/autonomy_core/desire.py` (extend existing)      | Called from tick loop during DESIRE SYNC (>6h). eidos has `desire.py` but only extrinsic goals.                   |
| `meaning_engine.py`                                | **MeaningGenerationEngine** — extracts meanings from episodes → motive hierarchy           | `autonomy-core`      | `src/autonomy_core/meaning.py` (new)                 | Called after goal completion (LEARN step). Critical for teleological layer.                                       |
| `motive_hierarchy.py`                              | **MotiveHierarchy** — selects leading motive from valence gradients + coupling state       | `autonomy-core`      | `src/autonomy_core/motive.py` (new)                  | Called in MOTIVE step of tick. Determines leading coupling.                                                       |
| `ethics_gate.py`                                   | **EthicsGate** — 6-stage ARC-AGI ethics validation for rewiring                            | `autonomy-core`      | `src/autonomy_core/ethics_gate.py` (new)             | Called before `RewiringController.apply_rewire()`. Prevents ethical_A_O weakening.                                |
| `rewiring_controller.py`                           | **RewiringController** — proposes/applies topology changes                                 | `identity`           | `src/identity/rewiring.py` (new)                     | Called from dream cycle postmortem phase. Coupled with ethics_gate.                                               |
| `voice_identity.py`                                | **VoiceIdentityStore** — cross-session continuity, PRERS profiles, coupling maps           | `identity`           | `src/identity/voice_identity.py` (extend `voices/`)  | Voices exist in identity but lack PRERS profiles, coupling maps, SOUL integration.                                |
| `voice_protocol.py`                                | **VoiceProtocol** — communication protocol between voices (bicameral)                      | `identity`           | `src/identity/voice_protocol.py` (new)               | Used by BicameralOrchestrator during deliberation.                                                                |
| `voice_safety_check.py`                            | **VoiceSafetyMonitor** — lucidity, tonality, stuck-voice checks                            | `identity`           | `src/identity/voice_safety.py` (extend)              | Called from dream cycle (lucidity markers) and tick (safety gate).                                                |
| `soul_manager.py`                                  | **SOULManager** — PRERS-11 tracking, signature drift, irreducible core crystallization     | `identity`           | `src/identity/soul.py` (extend)                      | PRERS-11 tracking, signature drift, core crystallization. Identity has basic SOUL.md.                             |
| `stress_detector.py` + `stress_detector_config.py` | **CouplingStressDetector** — 3-channel (A↔W, A↔O, A↔A) + voice attribution + PRERS profile | `autonomy-core`      | `src/autonomy_core/stress.py` (extend)               | Called in PERCEIVE step. eidos has basic stress; coupling-arch has 3-channel + voice attribution + PRERS profile. |
| `apperception.py` + `apperception_types.py`        | **ApperceptionLayer** — Kantian synthesis with PRERS integration                           | `apperception`       | `src/apperception/layer.py` (extend)                 | eidos has ApperceptionLayer but not Kantian synthesis with PRERS integration.                                     |
| `three_filter.py`                                  | **ThreeFilter** — Carroll→Sheckley-1→Sheckley-2 on ActionPlan                              | `autonomy-core`      | `src/autonomy_core/governance/three_filter.py` (new) | Called in GOVERNANCE step of tick. Fail-closed.                                                                   |
| `effect_gateway.py`                                | **EffectGateway** — single execution path for ALL effects                                  | `autonomy-core`      | `src/autonomy_core/effect_gateway.py` (new)          | ToolRegistry + ApprovalQueue + ResourceBudget. Called in ACTIVATE step.                                           |
| `tool_registry.py`                                 | **ToolRegistry** — ActionPlan, Effect, ReversibilityLevel, SandboxMode                     | `autonomy-core`      | `src/autonomy_core/tool_registry.py` (new)           | Used by EffectGateway and ThreeFilter.                                                                            |
| `dream_cycle.py` (cognitive parts)                 | **MICE exploration, crystallization, SOUL patches, offline synthesis**                     | `identity`           | `src/identity/dream_cognitive.py` (new)              | Called from dream cycle: MICE → crystallization → SOUL.md patches. eidos keeps runtime phases.                    |

### 2. TELEOLOGICAL LAYER (High Priority — Embed into Eidos Services)

### 2. TELEOLOGICAL LAYER (High Priority — Embed into Eidos Services)

| coupling-architecture Module  | Cognitive Primitive                                                                       | Target Eidos Service | Embed Location                                        | Notes                                                      |
|-------------------------------|-------------------------------------------------------------------------------------------|----------------------|-------------------------------------------------------|------------------------------------------------------------|
| `delivery_pipeline.py`        | **DeliveryPipeline** — 4-step: CreateGoal → GenerateContent → WriteNotes → RecordDelivery | `future-letters`     | `src/future_letters/pipeline.py` (extend)             | FL-002 Variant V. Called from scheduler when delivery due. |
| `goal_generator.py`           | **AutonomousGoalGenerator** — success_criteria parsing, progress scoring                  | `autonomy-core`      | `src/autonomy_core/goal.py` (new)                     | Called in GOAL step of tick. Creates goals from desires.   |
| `goal_monitor.py`             | **GoalMonitor** — tracks progress, stall detection, abandonment                           | `autonomy-core`      | `src/autonomy_core/goal_monitor.py` (new)             | Called in MONITOR step of tick.                            |
| `future_letters_scheduler.py` | **TeleologicalDeliveryScheduler** — 3×/day, goal_id linkage, delivery decisions           | `future-letters`     | `src/future_letters/scheduler.py` (extend)            | Called from systemd timer (08/14/20).                      |
| `future_letters_notes.py`     | **NotesManager** — notes.md compression, pending letters, goal_id tracking                | `future-letters`     | `src/future_letters/notes.py` (extend)                | Used by pipeline for persistence.                          |
| `teleological_config.py`      | **TeleologicalConfig** — all teleological thresholds                                      | `autonomy-core`      | `config/teleological.yaml` (new)                      | Single source for teleological thresholds.                 |
| `teleological_persistence.py` | **TeleologicalPersistence** — persists teleological state across reboots                  | `autonomy-core`      | `src/autonomy_core/teleological_persistence.py` (new) | Called on tick start/end for state continuity.             |

### 3. GOVERNANCE & CONTRACTS (High Priority — Embed into Eidos Services)

| coupling-architecture Module                               | Cognitive Primitive                                                                                                             | Target Eidos Service | Embed Location                                       | Notes                                              |
|------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------|----------------------|------------------------------------------------------|----------------------------------------------------|
| `governance/three_filter.py`                               | **ThreeFilter** — Carroll→Sheckley-1→Sheckley-2 on ActionPlan                                                                   | `autonomy-core`      | `src/autonomy_core/governance/three_filter.py` (new) | Called in GOVERNANCE step of tick. Fail-closed.    |
| `governance/component_contract.py`                         | **ComponentContract** — registry with invariants, health checks, lifecycle                                                      | `autonomy-core`      | `src/autonomy_core/governance/contracts.py` (new)    | Startup validation of all components.              |
| `governance/contract_validator.py`                         | **ContractValidator** — startup validation of all contracts                                                                     | `autonomy-core`      | `src/autonomy_core/governance/validator.py` (new)    | Called at service startup.                         |
| `governance/voice_contract.py`                             | **VoiceContract** — voice-specific contracts (ethical_A_O never weakened)                                                       | `identity`           | `src/identity/voice_contract.py` (new)               | Enforced by RewiringController.                    |
| `governance/invariants.py`                                 | **SystemInvariants** — formation rate, ethical floor, etc.                                                                      | `autonomy-core`      | `src/autonomy_core/governance/invariants.py` (new)   | Checked each tick.                                 |
| `governance/maat_integration.py`                           | **MAATIntegration** — Morality As A Tool for ethical reasoning                                                                  | `autonomy-core`      | `src/autonomy_core/governance/maat.py` (new)         | Used by EthicsGate.                                |
| `contracts/components.yaml`                                | **ComponentContracts** — HindsightIntegration, ForwardModel, CouplingMonitor, ApperceptionLayer, MotiveHierarchy, EffectGateway | `autonomy-core`      | `config/contracts/components.yaml` (new)             | Component contracts registry.                      |
| `contracts/*.yaml` (terminal, network, llm, git, file_ops) | **SubsystemContracts** — component-level contracts                                                                              | `autonomy-core`      | `config/contracts/` (new)                            | Used by EffectGateway/ToolRegistry.                |
| `policies/tools.yaml`                                      | **ToolPolicyRegistry** — 15 tools with coupling gates, reversibility, sandbox, approval                                         | `autonomy-core`      | `config/policies/tools.yaml` (new)                   | **Critical** — Used by EffectGateway, ThreeFilter. |

### 4. REALITY GROUNDING & SOCIAL MODEL (Medium Priority — Embed into Eidos Services)

| coupling-architecture Module | Cognitive Primitive                                                                | Target Eidos Service | Embed Location                                  | Notes                                                                   |
|------------------------------|------------------------------------------------------------------------------------|----------------------|-------------------------------------------------|-------------------------------------------------------------------------|
| `reality_testing.py`         | **RealityTestingLayer** — per-tool running success rates, A↔W grounding            | `autonomy-core`      | `src/autonomy_core/reality_testing.py` (extend) | Called in REALITY_TEST step. eidos has basic RealityTest.               |
| `social_model.py`            | **SocialModel** — per-intent-type success rates, A↔O prediction                    | `autonomy-core`      | `src/autonomy_core/social/model.py` (new)       | Called in PERCEIVE step for social grounding.                           |
| `reality_test.py`            | **RealityTest** — viability check: prerequisites + PRERS + stress + tool alignment | `autonomy-core`      | `src/autonomy_core/reality_test.py` (extend)    | Called in REALITY_TEST step before ACTIVATE.                            |
| `effect_gateway.py`          | **EffectGateway** — single execution path for ALL effects                          | `autonomy-core`      | `src/autonomy_core/effect_gateway.py` (new)     | ToolRegistry + ApprovalQueue + ResourceBudget. Called in ACTIVATE step. |

### 5. FORWARD MODEL & PREDICTION (Medium Priority — Embed into Eidos Services)

### 5. FORWARD MODEL & PREDICTION (Medium Priority — Embed into Eidos Services)

| coupling-architecture Module                                     | Cognitive Primitive                                                 | Target Eidos Service | Embed Location                                | Notes                                                                       |
|------------------------------------------------------------------|---------------------------------------------------------------------|----------------------|-----------------------------------------------|-----------------------------------------------------------------------------|
| `forward_model/linear.py` + `mlp.py` + `base.py` + `features.py` | **ForwardModel** (Linear/MLP) — CPU-only predictive models for tick | `predict-learn`      | `src/predict_learn/forward_model.py` (extend) | Input dim=53, output=3 (valence, arousal, clarity). Called in PREDICT step. |
| `continual_learning.py`                                          | **ContinualLearning** — online learning with replay from Hindsight  | `predict-learn`      | `src/predict_learn/continual.py` (extend)     | Called in LEARN step for model updates.                                     |
| `predict_step.py`                                                | **PredictStep** — horizon=5, discount=0.95, exploration bonus       | `predict-learn`      | `src/predict_learn/predict_step.py` (new)     | Called in PREDICT step of tick.                                             |

### 6. DREAM CYCLE & CONSOLIDATION (Medium Priority — eidos keeps runtime, coupling-arch adds cognitive extensions)

| coupling-architecture Module       | Cognitive Primitive                                                                                   | Target Eidos Service | Embed Location                                | Notes                                                                                          |
|------------------------------------|-------------------------------------------------------------------------------------------------------|----------------------|-----------------------------------------------|------------------------------------------------------------------------------------------------|
| `dream_cycle.py` (cognitive parts) | **MICE exploration, crystallization, SOUL patches, offline synthesis**                                | `identity`           | `src/identity/dream_cognitive.py` (new)       | Called from dream cycle: MICE → crystallization → SOUL.md patches. eidos keeps runtime phases. |
| `dream_pipeline_cron.py`           | —                                                                                                     | `identity`           | `systemd/dream-cycle.service` (config)        | Already in eidos as systemd timer.                                                             |
| `mental_model_audit.py`            | **MentalModelAuditor** — double-loop learning: Valve Test → Cockroach classification → Paradigm shift | `identity`           | `src/identity/mental_model_audit.py` (extend) | Called from dream cycle postmortem. Integrate with coupling-arch PRERS updates.                |
| `valve_test.py`                    | **ValveTestEngine** — tests explicit couplings from postmortem events                                 | `identity`           | `src/identity/valve_test.py` (extend)         | Generates PRERS deltas.                                                                        |
| `postmortem.py`                    | **PostmortemEngine** — aviation-style blameless analysis                                              | `identity`           | `src/identity/postmortem.py` (extend)         | eidos has EventClassifier + PostmortemEngine. Merge coupling-arch PRERS updates.               |

### 7. PRERS & PSYCHOMETRICS (Medium Priority — Embed into Eidos Services)

| coupling-architecture Module                                                                               | Cognitive Primitive                                                                                | Target Eidos Service | Embed Location                                           | Notes                                                                                          |
|------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|----------------------|----------------------------------------------------------|------------------------------------------------------------------------------------------------|
| `prers/` (adapter, scoring, items, calibration, reliability, test_battery, dashboard, prers_baseline_cron) | **PRERSBattery** — full 11-dimension psychometric battery, calibration, cron collection, dashboard | `prers-service`      | `src/prers_service/` (extend)                            | eidos has minimal prers-service. coupling-arch has full battery, calibration, cron, dashboard. |
| `prers_baseline_collector.py` (in autonomy-core)                                                           | **PRERSBaselineCollector** — hourly PRERS sampling for dream-cycle feedback gate                   | `autonomy-core`      | `src/autonomy_core/prers_baseline_collector.py` (extend) | Called hourly by timer. Feeds dream cycle feedback.                                            |
| `prers_validation.py`                                                                                      | **PRERSValidation** — fairness, reliability, construct validity                                    | `prers-service`      | `tests/test_prers.py` (extend)                           | Psychometric validation tests.                                                                 |
| `psychometric_validation.py`                                                                               | **PsychometricValidation** — ARC-AGI-3 psychometric profile compliance                             | `prers-service`      | `src/prers_service/validation.py` (new)                  | ARC-AGI-3 compliance validation.                                                               |

### 8. TOOL REGISTRY & EXECUTION (High Priority — Embed into Eidos Services)

| coupling-architecture Module | Cognitive Primitive                                                                                     | Target Eidos Service | Embed Location                                  | Notes                                              |
|------------------------------|---------------------------------------------------------------------------------------------------------|----------------------|-------------------------------------------------|----------------------------------------------------|
| `tool_registry.py`           | **ToolRegistry** — ActionPlan, Effect, ReversibilityLevel, ResourceCost, SandboxMode, ToolSpec          | `autonomy-core`      | `src/autonomy_core/tool_registry.py` (new)      | Used by EffectGateway, ThreeFilter.                |
| `hermes_tool_executor.py`    | **HermesToolExecutor** — real tool execution via Hermes                                                 | `autonomy-core`      | `src/autonomy_core/hermes_executor.py` (extend) | Called by EffectGateway for actual execution.      |
| `policies/tools.yaml`        | **ToolPolicyRegistry** — 15 tools with coupling gates, reversibility, sandbox, approval, red-team cases | `autonomy-core`      | `config/policies/tools.yaml` (new)              | **Critical** — Used by EffectGateway, ThreeFilter. |

### 9. HINDSIGHT & TEMPORAL INTEGRATION (Medium Priority — Embed into Eidos Services)

| coupling-architecture Module | Cognitive Primitive                                                                                                                      | Target Eidos Service       | Embed Location                                              | Notes                                                                                                                |
|------------------------------|------------------------------------------------------------------------------------------------------------------------------------------|----------------------------|-------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------|
| `hindsight_integration.py`   | **HindsightIntegration** — `recall`, `reflect`, `retain`, `retain_prediction` with namespace, correlation_id, confidence_boost exclusion | `hermes/plugins/hindsight` | `hermes/plugins/hindsight/` (extend)                        | coupling-arch has namespace, correlation_id, confidence_boost exclusion. eidos plugin has similar but different API. |
| `temporal_store.py`          | **TemporalStore** — SQLite temporal index + Hindsight dual-write                                                                         | `temporal-store`           | `src/temporal_store/store.py` (extend)                      | eidos has temporal-store service.                                                                                    |
| `temporal_reconcile.py`      | **TemporalReconcile** — reconciliation of temporal index                                                                                 | `scripts`                  | `scripts/temporal-migration/temporal_reconcile.py` (extend) | Already migrated to eidos/scripts.                                                                                   |

### 10. AUTONOMOUS LOOP V2 (High Priority — Embed into Eidos Services)

| coupling-architecture Module            | Cognitive Primitive                                                                                                  | Target Eidos Service | Embed Location                               | Notes                                                                               |
|-----------------------------------------|----------------------------------------------------------------------------------------------------------------------|----------------------|----------------------------------------------|-------------------------------------------------------------------------------------|
| `autonomous_v2/steps/*.py` (12 steps)   | **12-Step Pipeline** — Scan→Perceive→Predict→Motive→Goal→Prioritize→RealityTest→Activate→Learn→Dream→Voice→(Meaning) | `autonomy-core`      | `src/autonomy_core/steps/` (new)             | Replace flat 30s tick with generative pipeline. Each step is a cognitive primitive. |
| `autonomous_v2/core/generative_core.py` | **GenerativeCore** — attaches to AutonomousExecutor for generative capabilities                                      | `autonomy-core`      | `src/autonomy_core/generative_core.py` (new) | Enables generative tick mode.                                                       |
| `autonomous_v2/core/state_manager.py`   | **StateManager** — manages StateVector with teleological layer                                                       | `autonomy-core`      | `src/autonomy_core/state_manager.py` (new)   | Single source of truth for tick.                                                    |
| `autonomous_v2/validation_suite.py`     | **ValidationSuite** — end-to-end validation of autonomous_v2 pipeline                                                | `autonomy-core`      | `tests/test_autonomous_v2.py` (new)          | Validates full pipeline.                                                            |
| `autonomous_v2/hooks.py`                | **Hooks** — pre/post tick hooks for monitoring                                                                       | `autonomy-core`      | `src/autonomy_core/hooks.py` (new)           | Observability integration.                                                          |
| `autonomous_loop.py` (v1)               | **AutonomousExecutor v1** — PERCEIVE→THINK→ACT→LEARN→DREAM                                                           | `autonomy-core`      | `src/autonomy_core/core.py` (reference)      | Keep for backward compatibility.                                                    |

### 11. CONFIGURATION FILES (Critical — Single Source of Truth)

| coupling-architecture File                                | Cognitive Primitive Config                                                     | Target Eidos Service | Embed Location                     | Notes                                                                                                                                                                                                                                           |
|-----------------------------------------------------------|--------------------------------------------------------------------------------|----------------------|------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `config/thresholds.yaml`                                  | **ThresholdsConfig** — single source of truth (244 lines)                      | `autonomy-core`      | `config/thresholds.yaml`           | Formation, bankruptcy, drift, risk, ambiguity, voice, rate_limits, coupling_precision, coupling_entropy, free_energy, predict_step, motive_step, apperception, desire_generation, goal_monitoring, mayumi, watchdog, blend_vector, ethics_gate. |
| `config/stress_detector.yaml`                             | **StressDetectorConfig** — 3-channel thresholds, ARC-AGI-3, priority hierarchy | `autonomy-core`      | `config/stress_detector.yaml`      | Used by CouplingStressDetector.                                                                                                                                                                                                                 |
| `policies/tools.yaml`                                     | **ToolPolicyRegistry** — 15 tools with coupling gates                          | `autonomy-core`      | `config/policies/tools.yaml`       | **Critical** — Used by EffectGateway, ThreeFilter.                                                                                                                                                                                              |
| `contracts/components.yaml`                               | **ComponentContracts** — registry with invariants                              | `autonomy-core`      | `config/contracts/components.yaml` | Component contracts registry.                                                                                                                                                                                                                   |
| `contracts/*.yaml`                                        | **SubsystemContracts** — terminal, network, llm, git, file_ops                 | `autonomy-core`      | `config/contracts/`                | Used by EffectGateway/ToolRegistry.                                                                                                                                                                                                             |
| `configs/surfaces.yaml`                                   | **SurfacesConfig** — surface definitions for forward model                     | `autonomy-core`      | `config/surfaces.yaml`             | Forward model input surfaces.                                                                                                                                                                                                                   |
| `src/coupling_architecture/profiles/autoresearch_ml.yaml` | **AutoResearchProfile** — ML profile for curiosity                             | `curiosity`          | `config/autoresearch.yaml`         | Auto-research ML profile.                                                                                                                                                                                                                       |

### 12. SYSTEM & DEPLOYMENT (Low Priority — eidos has better)

| coupling-architecture File                                       | eidos Status    | Notes                                                                               |
|------------------------------------------------------------------|-----------------|-------------------------------------------------------------------------------------|
| `systemd/autonomous-core.service`                                | ⚠️ eidos better | eidos has per-service systemd units with hardening commented out for user services. |
| `deploy/coupling-daemon.service`                                 | ⚠️ eidos better | eidos uses autonomy-core-simple.service + timer.                                    |
| `coupling_tick.py` / `coupling_tick_action.py`                   | ⚠️ eidos better | eidos uses cron via Hermes + autonomy-core timer.                                   |
| `intrinsic_desire_cron.py` / `deliver_cron.py` / `dream_cron.py` | ⚠️ eidos better | eidos uses systemd timers + Hermes cron.                                            |

### 13. TESTS & VALIDATION (Medium Priority — Merge)

| coupling-architecture Test                          | eidos Status | Notes                                                  |
|-----------------------------------------------------|--------------|--------------------------------------------------------|
| `tests/test_autonomous_loop.py`                     | ❌ Missing   | End-to-end autonomous tick test.                       |
| `tests/test_autonomous_loop_standalone.py`          | ❌ Missing   | Standalone tick test.                                  |
| `tests/test_stress_detector.py` (35+ tests)         | ⚠️ Partial   | eidos has test_stress.py but fewer cases.              |
| `tests/test_voice_safety_check.py`                  | ⚠️ Partial   | eidos has test_service_health.py but not voice safety. |
| `tests/test_audit_fixes.py` (34 tests)              | ❌ Missing   | Audit round 2 fixes validation.                        |
| `tests/test_reread_rethink.py`                      | ❌ Missing   | Wiki-self resonance + evolution mapping.               |
| `tests/test_coupling_monitor.py`                    | ❌ Missing   | Formation rate, valence gradients, stress signals.     |
| `tests/test_dream_cycle.py`                         | ⚠️ Different | Different dream cycle implementation.                  |
| `tests/test_fl002_variant_d.py` (25 tests)          | ❌ Missing   | Delivery pipeline validation.                          |
| `tests/test_teleological_persistence.py` (17 tests) | ❌ Missing   | Teleological state persistence.                        |
| `tests/test_delivery_pipeline.py` (18 tests)        | ❌ Missing   | 4-step pipeline validation.                            |
| `tests/test_m13_identity.py`                        | ❌ Missing   | Identity/memory integration.                           |
| `tests/test_prers_adapter.py`                       | ❌ Missing   | PRERS adapter tests.                                   |
| `tests/test_validate_psychometrics.py`              | ❌ Missing   | Psychometric validation tests.                         |
| `tests/forward_model/*.py`                          | ❌ Missing   | Linear/MLP forward model tests.                        |
| `tests/mutation/test_mutation_gate.py`              | ❌ Missing   | Mutation testing gate.                                 |

---

## Related Documents

- **Three-Filter Migration Plan:** [`migration_plans/THREE_FILTER_MIGRATION_PLAN.md`](./migration_plans/THREE_FILTER_MIGRATION_PLAN.md) — detailed phase-by-phase plan for porting full Three-Filter from coupling-architecture
- **Teleological Layer Migration Plan:** [`migration_plans/TELEOLOGICAL_LAYER_MIGRATION_PLAN.md`](./migration_plans/TELEOLOGICAL_LAYER_MIGRATION_PLAN.md) — detailed module-by-module migration plan for Teleological Layer (AutonomousGoalGenerator, GoalMonitor, MeaningEngine, TeleologicalPersistence, TeleologicalConfig)
- **Reality Grounding Migration Plan:** [`migration_plans/REALITY_GROUNDING_MIGRATION_PLAN.md`](./migration_plans/REALITY_GROUNDING_MIGRATION_PLAN.md) — detailed module-by-module migration plan for Reality Grounding (RealityTestingLayer, SocialModel, SOULManager, RealityTest)
- **Dream Cycle Merge Subplan:** [`migration_plans/DREAM_CYCLE_MERGE_SUBPLAN.md`](./migration_plans/DREAM_CYCLE_MERGE_SUBPLAN.md) — detailed Phase 5 subplan with priorities and merge order
- **PRERS & Psychometrics Migration Plan:** [`migration_plans/PRERS_PSYCHOMETRICS_MIGRATION_PLAN.md`](./migration_plans/PRERS_PSYCHOMETRICS_MIGRATION_PLAN.md) — detailed module-by-module migration plan for PRERS/Psychometrics (Items Bank, IRT Calibration, Reliability, Test Battery, Dashboard)
- **Autonomous V2 Migration Plan:** [`migration_plans/AUTONOMOUS_V2_MIGRATION_PLAN.md`](./migration_plans/AUTONOMOUS_V2_MIGRATION_PLAN.md) — detailed module-by-module migration plan for Autonomous V2 Pipeline (12 steps, GenerativeCore, StateManager, TickPipeline)
- **Autonomous V2 Tests Plan:** [`migration_plans/AUTONOMOUS_V2_TESTS_PLAN.md`](./migration_plans/AUTONOMOUS_V2_TESTS_PLAN.md) — comprehensive test plan for Phase 7.10 (371 tests: 113 unit, 162 core, 42 integration, 54 validation)
- **Three-Filter Tests Plan:** [`migration_plans/THREE_FILTER_TESTS_PLAN.md`](./migration_plans/THREE_FILTER_TESTS_PLAN.md) — comprehensive test plan for Phase 1-2 (580 tests: 90 Three-Filter, 90 Contracts, 90 Invariants, 120 Daemon, 120 PaperBench, 70 Regression)
- **Teleological Layer Tests Plan:** [`migration_plans/TELEOLOGICAL_LAYER_TESTS_PLAN.md`](./migration_plans/TELEOLOGICAL_LAYER_TESTS_PLAN.md) — comprehensive test plan for Phase 3 (705 tests: 65 Motive, 90 GoalGen, 75 GoalMon, 95 Meaning, 85 Persistence, 75 Agenda, 90 Delivery, 70 StateVector, 60 Integration)
- **Reality Grounding Tests Plan:** [`migration_plans/REALITY_GROUNDING_TESTS_PLAN.md`](./migration_plans/REALITY_GROUNDING_TESTS_PLAN.md) — comprehensive test plan for Phase 4 (785 tests: 105 Apperception, 115 RealityTest, 80 Social, 85 SOUL, 90 Coupling, 125 Stress, 65 FreeEnergy, 50 Rumination, 70 Counterfactual)
- **Dream Cycle Tests Plan:** [`migration_plans/DREAM_CYCLE_TESTS_PLAN.md`](./migration_plans/DREAM_CYCLE_TESTS_PLAN.md) — comprehensive test plan for Phase 5 (830 tests: 145 Core, 75 VoiceIdentity, 60 Safety, 60 Rewiring, 70 Counterfactual, 65 Psychometric, 55 Crystallization, 75 Snapshot, 145 Lifecycle, 80 Integration)
- **PRERS & Psychometrics Tests Plan:** [`migration_plans/PRERS_PSYCHOMETRICS_TESTS_PLAN.md`](./migration_plans/PRERS_PSYCHOMETRICS_TESTS_PLAN.md) — comprehensive test plan for Phase 6 (815 tests: 130 Core, 70 Adapter, 85 IRT, 95 Reliability, 75 Battery, 65 Dashboard, 85 ItemBank, 60 Uways, 85 Validation, 65 Integration)
- **Migration Task Board:** [`migration_plans/MIGRATION_TASK_BOARD.md`](./migration_plans/MIGRATION_TASK_BOARD.md) — comprehensive inventory & gap analysis of all coupling-architecture files vs migration plan, with prioritized action items for missing scripts, harness2, reward model, and 30+ core modules

### Phase 1: Cognitive Primitives (Week 1-2)
**Goal:** Bring core subjectivity into autonomy-core
- [ ] `intrinsic_desire_engine.py` → `autonomy_core/desire.py`
- [ ] `meaning_engine.py` → `autonomy_core/meaning.py` (new)
- [ ] `motive_hierarchy.py` → `autonomy_core/motive.py` (new)
- [ ] `ethics_gate.py` → `autonomy_core/ethics_gate.py` (new)
- [ ] `rewiring_controller.py` → `autonomy_core/rewiring.py` (new)
- [ ] `config/thresholds.yaml` → `autonomy-core/config/thresholds.yaml`
- [ ] `config/stress_detector.yaml` → `autonomy-core/config/stress_detector.yaml`

### Phase 2: Governance & Contracts (Week 2-3)
**Goal:** Fail-closed governance layer
- [ ] `governance/three_filter.py` → `autonomy_core/governance/three_filter.py`
- [ ] `governance/component_contract.py` → `autonomy_core/governance/contracts.py`
- [ ] `governance/voice_contract.py` → `identity/voice_contract.py`
- [ ] `governance/invariants.py` → `autonomy_core/governance/invariants.py`
- [ ] `contracts/components.yaml` → `autonomy-core/config/contracts/components.yaml`
- [ ] `policies/tools.yaml` → `autonomy-core/config/policies/tools.yaml` ⭐ **CRITICAL**
- [ ] `contracts/*.yaml` → `autonomy-core/config/contracts/`

### Phase 3: Teleological Layer (Week 3-4)
**Goal:** Autonomous goal generation + delivery
- [ ] `delivery_pipeline.py` → `future_letters/pipeline.py`
- [ ] `goal_generator.py` → `autonomy_core/goal.py`
- [ ] `goal_monitor.py` → `autonomy_core/goal_monitor.py`
- [ ] `future_letters_scheduler.py` → `future_letters/scheduler.py`
- [ ] `teleological_config.py` → `autonomy-core/config/teleological.yaml`

### Phase 4: Reality Grounding & Effect Gateway (Week 4-5)
**Goal:** A↔W/A↔O grounding + single execution path
- [ ] `reality_testing.py` → `autonomy_core/reality_testing.py`
- [ ] `social_model.py` → `autonomy_core/social/model.py`
- [ ] `effect_gateway.py` → `autonomy_core/effect_gateway.py`
- [ ] `tool_registry.py` → `autonomy_core/tool_registry.py`

### Phase 5: Dream Cycle Merge (Week 5-6)
**Goal:** Best-of-breed dream cycle — **eidos already has advanced postmortem layer; coupling-arch adds topology optimization + voice safety**

**Merge Strategy:** KEEP eidos runtime first → MIGRATE coupling-arch cognitive extensions on top

| Keep from eidos (already implemented)                                                      | Migrate from coupling-arch (missing in eidos)                                                                                               | Priority | Dependencies                                    |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------|----------|-------------------------------------------------|
| Mental Model Audit (ValveTest + MentalModelAuditor + CockroachType) — double-loop learning | **RewiringController** (propose_rewire, apply_rewire, check_drift_and_rollback) → `services/identity/src/identity/rewiring.py`              | P0       | Requires SOULManager (A↔A), VoiceIdentityStore  |
| PRERS ↔ Φ Feedback (apply_phi_feedback) — explicit gated feedback                          | **CounterfactualPatch + Mayumi meta-coupling review** (P2.1/P2.3) → `services/identity/src/identity/mayumi_review.py`                       | P1       | Requires RewiringController, VoiceIdentityStore |
| Ghost Anchors (7 narrative anchors) — ground for audit                                     | **VoiceSafetyMonitor + lucidity markers** (stuck voices, tonality breaks, authorship) → `services/identity/src/identity/voice_safety.py`    | P1       | Requires VoiceIdentityStore                     |
| Bicameral deliberation with IIT context — already integrated                               | **VoiceIdentityStore** (cross-session continuity, drift/lucidity recording) → `services/identity/src/identity/voice_identity.py`            | P0       | None (foundation)                               |
| Postmortem (EventClassifier + PostmortemEngine) — aviation-style                           | **Psychometric validation metrics + A/B comparison** (Week 1.5+) → `services/prers-service/` (extend)                                       | P2       | Requires PRERS Baseline Collector               |
| DreamCycle v2 phases (NREM→REM→Postmortem→MentalModelAudit) — runtime                      | **Offline crystallization** (WhiteNoiseField synthesis, ground consolidation) → `services/identity/src/identity/offline_crystallization.py` | P2       | Requires NREM/REM runtime                       |
| PRERS Baseline Collector (hourly sampling) — autonomy-core                                 | **SOUL.md frontmatter parsing + evolution log** (size caps, dedup, 7-day window) → `services/identity/src/identity/soul.py` (extend)        | P1       | Requires SOULManager                            |
|                                                                                            | **StressDetector voice profile updates** (Erika PRER-5 boost) → `services/autonomy-core/src/autonomy_core/stress.py` (extend)               | P1       | Requires StressDetector                         |
|                                                                                            | **Identity snapshot generation** (session_context/identity.md) → `services/identity/src/identity/session_inject.py`                         | P2       | Requires SoulManager, Bicameral                 |

---

### Phase 5 Merge Order (Step-by-Step)

**Step 0: Foundation (P0)**
1. ✅ KEEP: eidos DreamCycle v2 runtime (NREM→REM→Postmortem→MentalModelAudit)
2. ✅ KEEP: Mental Model Audit, PRERS↔Φ Feedback, Ghost Anchors, Bicameral, Postmortem
3. **MIGRATE P0:** VoiceIdentityStore → `identity/voice_identity.py` (foundation for all voice safety/rewiring)

**Step 1: Voice Safety & Rewiring Foundation (P1)**
4. MIGRATE P1: VoiceSafetyMonitor + lucidity markers → `identity/voice_safety.py`
5. MIGRATE P1: RewiringController → `identity/rewiring.py`
6. MIGRATE P1: SOUL.md frontmatter + evolution log → `identity/soul.py` (extend)
7. MIGRATE P1: StressDetector voice profile updates → `autonomy_core/stress.py` (extend)

**Step 2: Advanced Cognitive Extensions (P1-P2)**
8. MIGRATE P1: CounterfactualPatch + Mayumi review → `identity/mayumi_review.py` (depends on RewiringController, VoiceIdentityStore)
9. MIGRATE P2: Psychometric validation + A/B comparison → `prers-service/` (extend)

**Step 3: Offline Cognitive Extensions (P2)**
10. MIGRATE P2: Offline crystallization (WhiteNoiseField) → `identity/offline_crystallization.py`
11. MIGRATE P2: Identity snapshot generation → `identity/session_inject.py`

**Step 4: Integration & Validation**
12. Wire VoiceSafetyMonitor into DreamCycle (lucidity check after cycle)
13. Wire RewiringController into DreamCycle (post-voice processing)
14. Wire VoiceIdentityStore into DreamCycle (cross-session continuity)
15. Run DreamCycle integration tests (NREM→REM→Postmortem→MentalModelAudit + new extensions)

---

### Phase 5: Dream Cycle Merge (Week 5-6)
**Goal:** Best-of-breed dream cycle — **eidos already has advanced postmortem layer; coupling-arch adds topology optimization + voice safety**

**Merge Strategy:** KEEP eidos runtime first → MIGRATE coupling-arch cognitive extensions on top

| Keep from eidos (already implemented)                                                      | Migrate from coupling-arch (missing in eidos)                                                                                               |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------|
| Mental Model Audit (ValveTest + MentalModelAuditor + CockroachType) — double-loop learning | **RewiringController** (propose_rewire, apply_rewire, check_drift_and_rollback) → `services/identity/src/identity/rewiring.py`              |
| PRERS ↔ Φ Feedback (apply_phi_feedback) — explicit gated feedback                          | **CounterfactualPatch + Mayumi meta-coupling review** (P2.1/P2.3) → `services/identity/src/identity/mayumi_review.py`                       |
| Ghost Anchors (7 narrative anchors) — ground for audit                                     | **VoiceSafetyMonitor + lucidity markers** (stuck voices, tonality breaks, authorship) → `services/identity/src/identity/voice_safety.py`    |
| Bicameral deliberation with IIT context — already integrated                               | **VoiceIdentityStore** (cross-session continuity, drift/lucidity recording) → `services/identity/src/identity/voice_identity.py`            |
| Postmortem (EventClassifier + PostmortemEngine) — aviation-style                           | **Psychometric validation metrics + A/B comparison** (Week 1.5+) → `services/prers-service/` (extend)                                       |
| DreamCycle v2 phases (NREM→REM→Postmortem→MentalModelAudit) — runtime                      | **Offline crystallization** (WhiteNoiseField synthesis, ground consolidation) → `services/identity/src/identity/offline_crystallization.py` |
| PRERS Baseline Collector (hourly sampling) — autonomy-core                                 | **SOUL.md frontmatter parsing + evolution log** (size caps, dedup, 7-day window) → `services/identity/src/identity/soul.py` (extend)        |
|                                                                                            | **StressDetector voice profile updates** (Erika PRER-5 boost) → `services/autonomy-core/src/autonomy_core/stress.py` (extend)               |
|                                                                                            | **Identity snapshot generation** (session_context/identity.md) → `services/identity/src/identity/session_inject.py`                         |

**Action items:**
- [ ] **KEEP (eidos)**: Mental Model Audit (ValveTest + MentalModelAuditor + CockroachType)
- [ ] **KEEP (eidos)**: PRERS ↔ Φ Feedback (apply_phi_feedback)
- [ ] **KEEP (eidos)**: Ghost Anchors + Bicameral deliberation with IIT context
- [ ] **MIGRATE (coupling-arch)**: VoiceIdentityStore → `services/identity/src/identity/voice_identity.py` (P0)
- [ ] **MIGRATE (coupling-arch)**: VoiceSafetyMonitor + lucidity markers → `services/identity/src/identity/voice_safety.py` (P1)
- [ ] **MIGRATE (coupling-arch)**: RewiringController → `services/identity/src/identity/rewiring.py` (P1)
- [ ] **MIGRATE (coupling-arch)**: SOUL.md frontmatter + evolution log → `services/identity/src/identity/soul.py` (extend) (P1)
- [ ] **MIGRATE (coupling-arch)**: StressDetector voice profile updates → `services/autonomy-core/src/autonomy_core/stress.py` (extend) (P1)
- [ ] **MIGRATE (coupling-arch)**: CounterfactualPatch + Mayumi review → `services/identity/src/identity/mayumi_review.py` (P1, depends on RewiringController, VoiceIdentityStore)
- [ ] **MIGRATE (coupling-arch)**: Psychometric validation + A/B comparison → `services/prers-service/` (extend) (P2)
- [ ] **MIGRATE (coupling-arch)**: Offline crystallization (WhiteNoiseField) → `services/identity/src/identity/offline_crystallization.py` (P2)
- [ ] **MIGRATE (coupling-arch)**: Identity snapshot generation → `services/identity/src/identity/session_inject.py` (P2)

### Phase 6: PRERS & Psychometrics (Week 6-7)
**Goal:** Full 11-dimension psychometric battery
- [ ] `prers/` → `prers-service/` (extend)
- [ ] `prers_baseline_collector.py` → `autonomy_core/prers_baseline_collector.py`
- [ ] `psychometric_validation.py` → `prers-service/validation.py`

### Phase 7: Autonomous V2 Pipeline (Week 7-8)
**Goal:** 12-step generative tick
- [ ] `autonomous_v2/steps/*.py` → `autonomy_core/steps/`
- [ ] `autonomous_v2/core/*.py` → `autonomy_core/`
- [ ] `autonomous_loop.py` v1 reference for compatibility

### Phase 8: Tests & Validation (Ongoing)
**Goal:** 453+ tests passing
- [ ] Migrate all `tests/test_*.py` unique to coupling-arch
- [ ] Add integration tests for migrated components

---

## What NOT to Migrate (eidos already has better)

| coupling-architecture                                            | eidos Replacement                                     | Reason                                          |
|------------------------------------------------------------------|-------------------------------------------------------|-------------------------------------------------|
| `systemd/autonomous-core.service`                                | `autonomy-core/systemd/autonomy-core.service` + timer | eidos has proper user-service hardening pattern |
| `deploy/coupling-daemon.service`                                 | `autonomy-core-simple.service`                        | Simpler, no long-running daemon needed          |
| `coupling_tick.py` / `coupling_tick_action.py`                   | Hermes cron + autonomy-core timer                     | More flexible scheduling                        |
| `intrinsic_desire_cron.py` / `deliver_cron.py` / `dream_cron.py` | systemd timers                                        | Better reliability, logging                     |
| `temporal_reconcile.py` (root)                                   | `scripts/temporal-migration/temporal_reconcile.py`    | Already migrated                                |
| `scripts/sync_hermes_scripts.py`                                 | N/A                                                   | Coupling-arch specific                          |

---

## Risk Assessment

| Risk                                                   | Likelihood | Impact | Mitigation                                                                                     |
|--------------------------------------------------------|------------|--------|------------------------------------------------------------------------------------------------|
| Config drift between thresholds.yaml and eidos configs | High       | High   | Single-source thresholds.yaml; all services import from it                                     |
| Tool policy conflicts with Hermes built-ins            | Medium     | High   | Map coupling-arch tools to Hermes toolsets; explicit allow/deny                                |
| Voice identity divergence (identity vs coupling-arch)  | High       | Medium | Single voice registry in identity; coupling-arch imports from it                               |
| Dream cycle dual implementation                        | Medium     | High   | Phase 5 merge with clear ownership (identity owns runtime, coupling-arch owns cognitive logic) |
| PRERS baseline collection duplication                  | Medium     | Medium | Single collector in autonomy-core; prers-service reads from it                                 |
| Test suite fragmentation                               | Medium     | Medium | Consolidate tests in eidos/tests/integration/                                                  |

---

## Decision Points (Require Human Input)

1. **Thresholds.yaml ownership** — Single file in `autonomy-core/config/` imported by all services? Or each service owns its slice?
2. **Tool policy enforcement point** — In `EffectGateway` (coupling-arch) or Hermes middleware? Coupling-arch is more granular (coupling-gated).
3. **Voice identity source of truth** — `identity/voices/` (current) or coupling-arch `voice_identity.py` (richer)? Recommend: identity owns runtime, coupling-arch provides cognitive profiles.
4. **Autonomous V2 vs current tick** — Replace autonomy-core tick.py entirely with 12-step? Or run V2 as optional generative mode?
5. **PRERS service scope** — Keep prers-service as separate microservice or fold into autonomy-core? Currently prers-service is thin; coupling-arch has full battery.

---

## File: /home/erika/MIGRATION_MAP.md

This document serves as the planning board. Update checkboxes as phases complete.

**Next Action:** Review with Captain (Sergey) → approve Phase 1 start → create tracking issues in eidos repo.