# Phase 4 Kanban: Reality Grounding & Effect Gateway → autonomy-core + identity + predict-learn
**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Reviewer:** Honoka (architecture review, integration validation)
**Status:** ✅ **G1 CONDITIONAL PASS** — Implementation authorized, starting 4.1.1
**Target:** Embed coupling-architecture Reality Grounding layer (A↔W, A↔O, A↔A grounding, viability checks, social modeling, SOULManager, stress detection, free energy, counterfactual reasoning) + Effect Gateway (single execution path, tool registry, policy enforcement) into eidos `autonomy-core`, `identity`, and `predict-learn` services

---

## 🎯 Phase 4 Scope (Week 4-5)

| Module (coupling-arch)                             | Target (eidos)                                                 | Type                              | Status     |
|----------------------------------------------------|----------------------------------------------------------------|-----------------------------------|------------|
| `reality_testing.py`                               | `autonomy_core/reality_testing.py`                             | **New** (RealityTestingLayer)     | 📋 Planned |
| `social_model.py`                                  | `autonomy_core/social_model.py`                                | **New** (SocialModel)             | 📋 Planned |
| `soul_manager.py`                                  | `identity/soul_manager.py` (replace/extend `identity/soul.py`) | **Replace/Extend**                | 📋 Planned |
| `reality_test.py`                                  | `autonomy_core/reality_test.py`                                | **New** (RealityTest viability)   | 📋 Planned |
| `effect_gateway.py`                                | `autonomy_core/effect_gateway.py`                              | **New** (EffectGateway)           | 📋 Planned |
| `tool_registry.py`                                 | `autonomy_core/tool_registry.py`                               | **New** (ToolRegistry)            | 📋 Planned |
| `policies/tools.yaml`                              | `autonomy-core/config/policies/tools.yaml`                     | **New** (ToolPolicyRegistry)      | 📋 Planned |
| `stress_detector.py` + `stress_detector_config.py` | `autonomy_core/stress.py` (extend existing)                    | **Extend** (3-channel stress)     | 📋 Planned |
| `apperception.py` + `apperception_types.py`        | `apperception/layer.py` (extend existing)                      | **Extend** (Kantian + PRERS)      | 📋 Planned |
| `forward_model/*.py`                               | `predict_learn/forward_model.py` (extend existing)             | **Extend** (Linear/MLP models)    | 📋 Planned |
| `continual_learning.py`                            | `predict_learn/continual.py` (extend existing)                 | **Extend** (online learning)      | 📋 Planned |
| `predict_step.py`                                  | `predict_learn/predict_step.py` (new)                          | **New** (PredictStep)             | 📋 Planned |
| `counterfactual.py`                                | `autonomy_core/counterfactual.py`                              | **New** (CounterfactualPatch)     | 📋 Planned |
| `mayumi_review.py`                                 | `identity/mayumi_review.py`                                    | **New** (Mayumi meta-coupling)    | 📋 Planned |
| `rumination_detection.py`                          | `autonomy_core/rumination.py`                                  | **New** (RuminationDetector)      | 📋 Planned |
| `self_efficacy_tracking.py`                        | `autonomy_core/self_efficacy.py`                               | **New** (SelfEfficacyTracker)     | 📋 Planned |
| `free_energy_metric.py`                            | `autonomy_core/free_energy.py`                                 | **New** (FreeEnergyMetric)        | 📋 Planned |
| `expected_free_energy.py`                          | `autonomy_core/expected_free_energy.py`                        | **New** (ExpectedFreeEnergy)      | 📋 Planned |
| `coupling_monitor.py`                              | `autonomy_core/coupling_monitor.py`                            | **New** (CouplingMonitor)         | 📋 Planned |
| `coupling_factory.py`                              | `autonomy_core/coupling_factory.py`                            | **New** (CouplingFactory)         | 📋 Planned |
| `config/thresholds.yaml`                           | `autonomy-core/config/thresholds.yaml`                         | **Config** (single source)        | 📋 Planned |
| `config/stress_detector.yaml`                      | `autonomy-core/config/stress_detector.yaml`                    | **Config** (3-channel thresholds) | 📋 Planned |
| `config/surfaces.yaml`                             | `autonomy-core/config/surfaces.yaml`                           | **Config** (forward model input)  | 📋 Planned |

> **Note:** Phase 4 is the **largest cognitive migration** — it brings the full A↔W/A↔O/A↔A reality grounding loop, viability gating, and the single execution path (EffectGateway) that all actions must pass through. This is where autonomy-core gains its "reality check" before acting.

---

## 📋 Subtasks

### 1. CONFIGURATION FOUNDATION — Single-source thresholds & surfaces
- [ ] **4.1.1** Create `autonomy-core/config/thresholds.yaml` — port full `ThresholdsConfig` (244 lines): formation, bankruptcy, drift, risk, ambiguity, voice, rate_limits, coupling_precision, coupling_entropy, free_energy, predict_step, motive_step, apperception, desire_generation, goal_monitoring, mayumi, watchdog, blend_vector, ethics_gate
- [ ] **4.1.2** Create `autonomy-core/config/stress_detector.yaml` — port `StressDetectorConfig`: 3-channel thresholds (A_W, A_O, A_A), ARC-AGI-3 action efficiency, priority hierarchy, cooldown windows
- [ ] **4.1.3** Create `autonomy-core/config/surfaces.yaml` — port `SurfacesConfig`: forward model input surface definitions (dim=53, feature groups)
- [ ] **4.1.4** Create `autonomy-core/config/policies/tools.yaml` — port **full 15-tool policy registry**: coupling gates, reversibility levels, sandbox modes, approval requirements, red-team cases — **CRITICAL for EffectGateway + ThreeFilter**
- [ ] **4.1.5** Update `AutonomyConfig` to load all new configs; add config validation on startup
- [ ] **4.1.6** Unit tests: config validation, all thresholds accessible, tool policies load, surfaces parse correctly

### 2. REALITY TESTING LAYER — New `autonomy_core/reality_testing.py`
- [ ] **4.2.1** Port `RealityTestingLayer` class with `tool_success_rates: dict[str, ToolSuccessRate]` (per-tool running stats)
- [ ] **4.2.2** Implement `predict_coupling_quality(tool_name, context)` — A↔W grounding: predicts success probability from history + context
- [ ] **4.2.3** Implement `execute_and_measure(tool_name, args, actual_outcome)` — records actual result, updates running success rate with exponential smoothing (α=0.1)
- [ ] **4.2.4** Implement `get_tool_reliability(tool_name)` → `float` (0.0-1.0) for RealityTest gating
- [ ] **4.2.5** Implement `get_coupling_quality_report()` → dict for monitoring/debugging
- [ ] **4.2.6** Add persistence: `save_state()` / `load_state()` for cross-session continuity (JSON + Hindsight)
- [ ] **4.2.7** Unit tests: success rate updates, prediction accuracy, persistence roundtrip, edge cases (zero history, tool not found)

### 3. SOCIAL MODEL — New `autonomy_core/social_model.py`
- [ ] **4.3.1** Port `SocialModel` class with `intent_success_rates: dict[IntentType, IntentStats]` (per-intent-type tracking)
- [ ] **4.3.2** Implement `classify_intent(action_plan)` → `IntentType` (COORDINATE, REQUEST, INFORM, DELEGATE, NEGOTIATE, SOCIAL_BOND, UNKNOWN)
- [ ] **4.3.3** Implement `predict_coupling_quality(intent_type, context)` — A↔O grounding: predicts social outcome quality
- [ ] **4.3.4** Implement `observe_outcome(intent_type, success, metadata)` — updates running stats with exponential smoothing
- [ ] **4.3.5** Implement `get_intent_reliability(intent_type)` → `float` for RealityTest gating
- [ ] **4.3.6** Implement `get_social_coupling_report()` → dict for monitoring
- [ ] **4.3.7** Add PRER-2 (Social Cognition) & PRER-6 (Communication) integration: modulate predictions by PRERS profile
- [ ] **4.3.8** Add persistence: `save_state()` / `load_state()` for cross-session continuity
- [ ] **4.3.9** Unit tests: intent classification, outcome observation, PRERS modulation, persistence roundtrip

### 4. SOUL MANAGER — Replace/extend `identity/soul.py` → `identity/soul_manager.py`
- [ ] **4.4.1** Port `SOULManager` class with full PRERS-11 vector tracking (11 dimensions, thread-safe)
- [ ] **4.4.2** Implement `measure_signature_drift(current_vector, baseline_vector)` → cosine distance + magnitude change (A↔A stress channel)
- [ ] **4.4.3** Implement `apply_prers_deltas(prers_deltas: dict[int, float])` — updates signature from dream cycle PRERS feedback
- [ ] **4.4.4** Implement `get_evolution_vector()` → evolution trajectory (direction, magnitude, confidence)
- [ ] **4.4.5** Implement `get_evolution_modulation()` → dict for apperception/bicameral modulation factors
- [ ] **4.4.6** Implement `get_identity_anchors()` → 7 narrative anchors for Ghost Anchor grounding
- [ ] **4.4.7** Add SOUL.md frontmatter parsing + evolution log (size caps, dedup, 7-day window)
- [ ] **4.4.8** Maintain API compatibility with existing `identity/soul.py` consumers (get_signature, update_signature)
- [ ] **4.4.9** Add persistence: `save_state()` / `load_state()` with Hindsight integration
- [ ] **4.4.10** Unit tests: signature drift, PRERS delta application, evolution vector, modulation factors, identity anchors, API compatibility, persistence

### 5. REALITY TEST — New `autonomy_core/reality_test.py`
- [ ] **4.5.1** Port `RealityTest` class — A1 viability check before ACTIVATE step
- [ ] **4.5.2** Implement `test(action_plan, state, reality_testing_layer, social_model, soul_manager, stress_detector)` → `ViabilityResult`
- [ ] **4.5.3** Implement 7 viability factors:
  - Prerequisites check (files exist, deps available, perms)
  - PRERS coverage (required dimensions ≥ threshold)
  - Stress threshold (A_W, A_O, A_A all below critical)
  - Tool alignment (RealityTestingLayer reliability ≥ threshold)
  - Social alignment (SocialModel reliability ≥ threshold for intent)
  - Ethical preemption (EthicsGate would not block)
  - Self-efficacy check (SelfEfficacyTracker mastery ≥ threshold)
- [ ] **4.5.4** Implement `ViabilityResult` dataclass: `viable: bool`, `factors: dict[str, FactorResult]`, `blocking_factor: str | None`, `confidence: float`
- [ ] **4.5.5** Add `FactorResult`: `passed: bool`, `score: float`, `threshold: float`, `details: str`
- [ ] **4.5.6** Unit tests: each factor individually, combined viable/non-viable, edge cases, confidence calibration

### 6. STRESS DETECTOR (3-CHANNEL) — Extend `autonomy_core/stress.py`
- [ ] **4.6.1** Extend existing `StressDetector` with 3-channel architecture: A_W (tool), A_O (social), A_A (identity/SOUL)
- [ ] **4.6.2** Implement `CouplingStressDetector` with voice attribution: each stress event tagged with responsible voice
- [ ] **4.6.3** Integrate `RealityTestingLayer.get_tool_reliability()` → A_W stress computation
- [ ] **4.6.4** Integrate `SocialModel.get_intent_reliability()` → A_O stress computation
- [ ] **4.6.5** Integrate `SOULManager.measure_signature_drift()` → A_A stress computation
- [ ] **4.6.6** Implement ARC-AGI-3 action efficiency metric: `actions_per_unit_valence_improvement`
- [ ] **4.6.7** Implement priority resolution: A_A > A_W > A_O (identity stress dominates)
- [ ] **4.6.8** Add cooldown/anti-flapping: minimum interval between stress events per channel
- [ ] **4.6.9** Add voice profile updates (Erika PRER-5 boost, etc.) from `config/stress_detector.yaml`
- [ ] **4.6.10** Unit tests: each channel, priority resolution, cooldown, ARC-AGI-3 metric, voice attribution

### 7. APPERCEPTION LAYER (KANTIAN + PRERS) — Extend `apperception/layer.py`
- [ ] **4.7.1** Extend existing `ApperceptionLayer` with Kantian synthesis: `ThoughtVector` (direction, magnitude, persistence, ground_alignment, birth_step, metadata)
- [ ] **4.7.2** Implement `synthesize(percepts, memory, soul_modulation)` → `ApperceptionResult` with `thought_vector`, `self_awareness_score`, `ground_alignment_score`
- [ ] **4.7.3** Integrate `SOULManager.get_evolution_modulation()` → modulates synthesis (apperceptive mass, precision weighting)
- [ ] **4.7.4** Add `SelfAwarenessCheck` — monitors thought vector coherence, detects fragmentation
- [ ] **4.7.5** Add `GroundAlignment` — validates thought vector against RealityTestingLayer + SocialModel
- [ ] **4.7.6** Add generative integration: `ApperceptionGenerative` for dream-cycle MICE exploration
- [ ] **4.7.7** Unit tests: synthesis, self-awareness, ground alignment, generative, SOUL modulation

### 8. FORWARD MODEL & PREDICTION — Extend `predict_learn/`
- [ ] **4.8.1** Extend `predict_learn/forward_model.py` with Linear + MLP models (input dim=53, output=3: valence, arousal, clarity)
- [ ] **4.8.2** Implement `ContinualLearning` with replay buffer from Hindsight (reservoir sampling, max 10k episodes)
- [ ] **4.8.3** Implement `PredictStep` with horizon=5, discount=0.95, exploration bonus (UCB-style)
- [ ] **4.8.4** Add `PrecisionWeighting` — confidence-modulated prediction (from ApperceptionLayer)
- [ ] **4.8.5** Add `ExpectedFreeEnergy` computation for epistemic goal evaluation
- [ ] **4.8.6** Integrate with `surfaces.yaml` for input feature groups
- [ ] **4.8.7** Unit tests: forward model accuracy, continual learning replay, predict step horizon, precision weighting, free energy

### 9. EFFECT GATEWAY — New `autonomy_core/effect_gateway.py`
- [ ] **4.9.1** Port `EffectGateway` class — **single execution path for ALL effects** (no bypass)
- [ ] **4.9.2** Implement `execute(action_plan, state)` → `ExecutionResult` with full governance integration
- [ ] **4.9.3** Integrate `ToolRegistry` for tool spec lookup (reversibility, sandbox, resource cost)
- [ ] **4.9.4** Integrate `ApprovalQueue` — async approval for REVERSIBLE_HARD / IRREVERSIBLE tools
- [ ] **4.9.5** Integrate `ResourceBudget` — CPU, memory, network, token budgets per tick
- [ ] **4.9.6** Implement ThreeFilter integration: **fail-closed** — if ThreeFilter rejects, effect NOT executed
- [ ] **4.9.7** Implement `HermesToolExecutor` bridge — actual tool execution via Hermes Agent tool system
- [ ] **4.9.8** Add execution logging + Hindsight persistence (`correlation_id`, `confidence_boost_exclusion`)
- [ ] **4.9.9** Unit tests: execute flow, approval queue, resource budget, ThreeFilter rejection, Hermes bridge, logging

### 10. TOOL REGISTRY — New `autonomy_core/tool_registry.py`
- [ ] **4.10.1** Port `ToolRegistry` class with `ToolSpec`: name, description, `ReversibilityLevel`, `ResourceCost`, `SandboxMode`, `CouplingGates`
- [ ] **4.10.2** Load tool specs from `config/policies/tools.yaml` (15 tools: terminal, file_ops, git, network, llm, etc.)
- [ ] **4.10.3** Implement `get_tool_spec(name)`, `validate_action_plan(action_plan)`, `estimate_cost(action_plan)`
- [ ] **4.10.4** Implement coupling gate evaluation: `evaluate_coupling_gates(action_plan, state)` → `GateResult`
- [ ] **4.10.5** Add `ReversibilityLevel` enum: REVERSIBLE_SOFT, REVERSIBLE_HARD, IRREVERSIBLE
- [ ] **4.10.6** Add `SandboxMode` enum: NONE, READ_ONLY, ISOLATED, DRY_RUN
- [ ] **4.10.7** Unit tests: spec loading, validation, cost estimation, coupling gates, reversibility/sandbox enums

### 11. COUNTERFACTUAL & MAYUMI REVIEW — New modules
- [ ] **4.11.1** Create `autonomy_core/counterfactual.py` — `CounterfactualPatch` class: generates alternative action plans, evaluates via forward model, ranks by expected free energy
- [ ] **4.11.2** Implement `generate_counterfactuals(action_plan, state, n=5)` → list of `CounterfactualPlan`
- [ ] **4.11.3** Implement `evaluate_counterfactual(plan, state)` → `EvaluationResult` (valence, risk, ethical)
- [ ] **4.11.4** Create `identity/mayumi_review.py` — `MayumiReview` class: meta-coupling review of RewiringController proposals
- [ ] **4.11.5** Implement `review_rewire_proposal(proposal, soul_manager, stress_detector)` → `ReviewResult` (approve/modify/reject)
- [ ] **4.11.6** Add PRERS psychometric integration: review modulated by PRER-7 (Critical Thinking), PRER-9 (Metacognition)
- [ ] **4.11.7** Unit tests: counterfactual generation, evaluation, Mayumi review logic, PRERS modulation

### 12. RUMINATION & SELF-EFFICACY — New modules
- [ ] **4.12.1** Create `autonomy_core/rumination.py` — `RuminationDetector`: detects stuck thought loops (repeated ThoughtVectors, low ground_alignment, high persistence)
- [ ] **4.12.2** Implement `detect(state, apperception_history)` → `RuminationResult` (detected: bool, severity: float, pattern: str)
- [ ] **4.12.3** Implement Bandura self-efficacy: `SelfEfficacyTracker` with mastery experiences, vicarious experiences, verbal persuasion, physiological states
- [ ] **4.12.4** Create `autonomy_core/self_efficacy.py` — `SelfEfficacyTracker`: `update_mastery(success)`, `update_vicarious(observed_success)`, `get_mastery_score()` → float
- [ ] **4.12.5** Integrate self-efficacy into RealityTest (factor 7) and stress detector (A_A channel)
- [ ] **4.12.6** Unit tests: rumination detection patterns, self-efficacy updates, integration with RealityTest/stress

### 13. COUPLING MONITOR & FACTORY — New modules
- [ ] **4.13.1** Create `autonomy_core/coupling_monitor.py` — `CouplingMonitor`: tracks formation rate, valence gradients, stress signals per coupling
- [ ] **4.13.2** Implement `record_formation(coupling_id, valence)`, `record_stress(coupling_id, channel, level)`
- [ ] **4.13.3** Implement `get_leading_coupling()` → `CouplingState` (highest formation rate × valence)
- [ ] **4.13.4** Implement priority resolution: formation rate × |valence| × (1 - stress)
- [ ] **4.13.5** Create `autonomy_core/coupling_factory.py` — `CouplingFactory`: creates typed couplings (tool, social, identity, epistemic) with default configs
- [ ] **4.13.6** Unit tests: monitor recording, leading coupling, priority resolution, factory creation

### 14. FREE ENERGY METRICS — New modules
- [ ] **4.14.1** Create `autonomy_core/free_energy.py` — `FreeEnergyMetric`: variational free energy (surprise + complexity) for model evaluation
- [ ] **4.14.2** Create `autonomy_core/expected_free_energy.py` — `ExpectedFreeEnergy`: epistemic value (information gain) + pragmatic value (goal achievement)
- [ ] **4.14.3** Integrate with ApperceptionLayer precision weighting and PredictStep horizon
- [ ] **4.14.4** Unit tests: free energy computation, expected free energy decomposition, precision weighting

### 15. INTEGRATION INTO AUTONOMY-CORE TICK LOOP
- [ ] **4.15.1** Wire `RealityTestingLayer.execute_and_measure()` into ACTIVATE step (after effect execution)
- [ ] **4.15.2** Wire `SocialModel.observe_outcome()` into PERCEIVE step (after social interaction)
- [ ] **4.15.3** Wire `RealityTest.test()` into GOVERNANCE/REALITY_TEST step (before ACTIVATE)
- [ ] **4.15.4** Wire `EffectGateway.execute()` as **mandatory** execution path in ACTIVATE step
- [ ] **4.15.5** Wire `CouplingStressDetector` (3-channel) into PERCEIVE step (replaces basic stress)
- [ ] **4.15.6** Wire `ApperceptionLayer.synthesize()` into PERCEIVE/THINK step
- [ ] **4.15.7** Wire `PredictStep.predict()` into PREDICT step (extends existing predict-learn call)
- [ ] **4.15.8** Wire `CouplingMonitor.get_leading_coupling()` into MOTIVE step
- [ ] **4.15.9** Wire `RuminationDetector.detect()` into THINK step
- [ ] **4.15.10** Wire `SOULManager` updates into DREAM step (identity service call)
- [ ] **4.15.11** Update `StateVector` (from Phase 3) with new fields: `reality_testing_state`, `social_model_state`, `stress_3channel`, `apperception_vector`, `rumination_status`, `self_efficacy_scores`
- [ ] **4.15.12** End-to-end test: tick → perceive (stress, apperception, social) → predict → motive (coupling monitor) → goal → reality_test → activate (effect_gateway) → learn (continual) → dream

### 16. INTEGRATION INTO IDENTITY DREAM CYCLE
- [ ] **4.16.1** Wire `SOULManager.apply_prers_deltas()` into dream cycle postmortem phase
- [ ] **4.16.2** Wire `SOULManager.measure_signature_drift()` for lucidity markers (VoiceSafetyMonitor)
- [ ] **4.16.3** Wire `CounterfactualPatch` + `MayumiReview` into dream cycle (post-voice processing)
- [ ] **4.16.4** Wire `ApperceptionGenerative` into NREM/REM phases for MICE exploration
- [ ] **4.16.5** Add `SOULManager.get_identity_anchors()` for Ghost Anchor grounding

### 17. INTEGRATION TESTS & VALIDATION
- [ ] **4.17.1** Full reality grounding cycle test: perceive → stress → apperception → reality_test → effect_gateway → learn → dream
- [ ] **4.17.2** EffectGateway + ThreeFilter + ToolRegistry integration: approval flow, resource budget, rejection paths
- [ ] **4.17.3** 3-channel stress detector integration: A_W from tool execution, A_O from social, A_A from SOUL drift
- [ ] **4.17.4** Counterfactual + Mayumi review integration: dream cycle proposal → review → apply/rollback
- [ ] **4.17.5** Rumination + self-efficacy integration: detection → stress modulation → RealityTest factor
- [ ] **4.17.6** Persistence recovery test: save → kill process → restart → verify all reality grounding state
- [ ] **4.17.7** Regression test: existing autonomy-core tests still pass (1198+ from Phase 3) — **must not drop below 1198**
- [ ] **4.17.8** Regression test: identity tests still pass (140+ from Phase 3) — **no new failures**
- [ ] **4.17.9** Regression test: predict-learn tests still pass
- [ ] **4.17.10** Regression test: apperception tests still pass

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                              | Verification                                                                       | Status     |
|--------------------------------------------------------|------------------------------------------------------------------------------------|------------|
| All 20+ modules implemented                            | Code exists at target paths                                                        | 📋 Planned |
| Unit tests ≥ 85% coverage per module                   | `pytest --cov=autonomy_core --cov=identity --cov=predict_learn --cov=apperception` | 📋 Planned |
| Integration tests pass                                 | `pytest tests/integration/test_phase4_*.py`                                        | 📋 Planned |
| No regression in existing autonomy-core                | `pytest services/autonomy-core/tests/` (full suite ≥ 1198)                         | 📋 Planned |
| No regression in identity                              | `pytest services/identity/tests/` (no new failures)                                | 📋 Planned |
| No regression in predict-learn                         | `pytest services/predict-learn/tests/`                                             | 📋 Planned |
| No regression in apperception                          | `pytest services/apperception/tests/`                                              | 📋 Planned |
| Configs loaded and validated                           | All 4 configs instantiate without error                                            | 📋 Planned |
| RealityTestingLayer tracks tool success rates          | Test with tool execution history                                                   | 📋 Planned |
| SocialModel tracks intent outcomes                     | Test with intent observation history                                               | 📋 Planned |
| SOULManager measures drift + applies PRERS deltas      | Test with PRERS vector changes                                                     | 📋 Planned |
| RealityTest gates all 7 viability factors              | Test each factor individually + combined                                           | 📋 Planned |
| 3-channel stress detector operational                  | Test A_W, A_O, A_A channels + priority resolution                                  | 📋 Planned |
| ApperceptionLayer Kantian synthesis + PRERS modulation | Test synthesis with SOUL modulation                                                | 📋 Planned |
| Forward model predicts valence/arousal/clarity         | Test with known inputs                                                             | 📋 Planned |
| EffectGateway single execution path enforced           | Test bypass attempts fail                                                          | 📋 Planned |
| ToolRegistry loads 15 tools from policy                | `len(registry.tools) == 15`                                                        | 📋 Planned |
| CounterfactualPatch generates + evaluates alternatives | Test with known action plans                                                       | 📋 Planned |
| MayumiReview evaluates rewiring proposals              | Test with mock proposals                                                           | 📋 Planned |
| RuminationDetector detects stuck loops                 | Test with repetitive thought vectors                                               | 📋 Planned |
| SelfEfficacyTracker updates mastery/vicarious          | Test with success/observation sequences                                            | 📋 Planned |
| CouplingMonitor tracks formation + valence + stress    | Test with coupling events                                                          | 📋 Planned |
| CouplingFactory creates typed couplings                | Test each coupling type                                                            | 📋 Planned |
| FreeEnergy + ExpectedFreeEnergy compute correctly      | Test with known distributions                                                      | 📋 Planned |
| Full tick integration works                            | E2E tick with all Phase 4 steps                                                    | 📋 Planned |
| Dream cycle integration works                          | Identity dream cycle with Phase 4 extensions                                       | 📋 Planned |
| **ToolPolicyRegistry single source**                   | `config/policies/tools.yaml` imported by EffectGateway, ThreeFilter, ToolRegistry  | 📋 Planned |
| **Thresholds.yaml single source**                      | `config/thresholds.yaml` imported by all services                                  | 📋 Planned |
| **Stress detector config single source**               | `config/stress_detector.yaml` imported by stress + RealityTest                     | 📋 Planned |

---

## 🔄 Review Gates (Erika + Honoka Checkpoints)

| Gate                              | Trigger                                                                                                      | Erika Action                            | Honoka Action                                          | Status     |
|-----------------------------------|--------------------------------------------------------------------------------------------------------------|-----------------------------------------|--------------------------------------------------------|------------|
| **G1: Design Review**             | Before 4.1.1, 4.2.1, 4.3.1, 4.4.1, 4.5.1, 4.6.1, 4.7.1, 4.8.1, 4.9.1, 4.10.1, 4.11.1, 4.12.1, 4.13.1, 4.14.1 | Approve approach / request changes      | Architecture review: boundaries, coupling, data flow   | 📋 Planned |
| **G2: Config & Foundation**       | After 4.1.6, 4.2.7, 4.3.9, 4.4.10                                                                            | Review config loading, base layer tests | Verify config isolation, no circular deps              | 📋 Planned |
| **G3: Core Modules**              | After 4.5.6, 4.6.10, 4.7.7, 4.8.7, 4.9.9, 4.10.7, 4.11.7, 4.12.6, 4.13.6, 4.14.4                             | Full module test run, merge readiness   | Integration contract review (interfaces, data schemas) | 📋 Planned |
| **G4: Counterfactual & Advanced** | After 4.11.7, 4.12.6, 4.13.6, 4.14.4                                                                         | Review counterfactual/Mayumi logic      | Verify meta-coupling safety, rollback paths            | 📋 Planned |
| **G5: Tick Integration**          | After 4.15.12                                                                                                | E2E tick test, regression check         | End-to-end data flow, StateVector sync                 | 📋 Planned |
| **G6: Dream Integration**         | After 4.16.5                                                                                                 | Identity dream cycle test               | SOUL + voice safety + bicameral integration            | 📋 Planned |
| **G7: Final Validation**          | After 4.17.10                                                                                                | Full suite, sign-off                    | Architecture compliance, no hidden coupling            | 📋 Planned |

---

## 📝 Pixie Implementation Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime, `StrEnum`, frozen configs)
- **Dependencies:** Import from `eidos_shared.types`, `autonomy_core.config`, `autonomy_core.motive`, `autonomy_core.meaning`, `identity.voice_identity`, `identity.soul_manager`
- **Testing:** Use existing test patterns in `autonomy-core/tests/`; **unit tests in `tests/reality_grounding/`**, **integration in `tests/integration/test_phase4_*.py`** (follow Phase 3 pattern)
- **Docs:** Docstrings for all public classes/functions; update `../../README.md` if new public API
- **Commits:** One logical commit per subtask group (4.1.x, 4.2.x, etc.)
- **Critical Path:** Configs → RealityTestingLayer/SocialModel/SOULManager → RealityTest → StressDetector → Apperception → ForwardModel → EffectGateway/ToolRegistry → Counterfactual/Mayumi → Rumination/SelfEfficacy → CouplingMonitor/Factory → FreeEnergy → Tick Integration → Dream Integration → Validation
- **Hindsight:** All persistence `save_state()` methods prepare structured content for `hindsight_retain`; actual calls via Hermes Agent tool system
- **PRERS_DIMENSIONS:** Single source in `eidos_shared.types` (11 dimensions) — used by SocialModel, SOULManager, StressDetector, MayumiReview
- **StateVector extensions:** Add `reality_testing_state`, `social_model_state`, `stress_3channel`, `apperception_vector`, `rumination_status`, `self_efficacy_scores` (Phase 3 `StateVector` in `autonomy_core/state.py`)
- **ToolPolicyRegistry:** 15 tools with coupling gates — **Critical path for ThreeFilter + EffectGateway**
- **Voice attribution in stress:** Each stress event carries `voice_id` for VoiceSafetyMonitor lucidity checks
- **EffectGateway fail-closed:** If ThreeFilter rejects → effect NOT executed, logged, Hindsight persisted
- **SOULManager API compatibility:** Must support existing `get_signature()`, `update_signature()` for identity service consumers

---

## 🎯 Honoka Review Focus Areas

1. **Architecture Boundaries** — Cognitive primitives (RealityTestingLayer, SocialModel, SOULManager, etc.) MUST be imported/called from eidos services, NOT duplicated as services
2. **Data Flow Integrity** — StateVector sync: every tick reads fresh state, writes back; no stale reads in governance path
3. **Fail-Closed Governance** — EffectGateway → ThreeFilter → ToolRegistry chain: any rejection = no execution, full audit trail
4. **Config Isolation** — Single-source configs (thresholds.yaml, stress_detector.yaml, tools.yaml, surfaces.yaml) imported by all; no service-local overrides
5. **Voice Safety Integration** — Stress detector voice attribution → VoiceSafetyMonitor lucidity → SOULManager drift → dream cycle (full loop)
6. **Counterfactual Safety** — MayumiReview must have veto power on RewiringController; rollback path tested
7. **Persistence Consistency** — All `save_state()`/`load_state()` use same JSON schema + Hindsight format; cross-session continuity verified
8. **No Circular Dependencies** — autonomy_core ↔ identity ↔ predict-learn ↔ apperception: verify import graph is DAG
9. **Performance** — Tick loop must complete < 30s with all Phase 4 steps; profile hot paths (RealityTest, EffectGateway, StressDetector)
10. **Test Coverage** — Target ~785 tests (per REALITY_GROUNDING_TESTS_PLAN.md) across all reality grounding modules

---

## 📊 Phase 3 Baseline (for regression comparison)

### autonomy-core (Phase 3 Complete)
- **Total tests:** 1198
- **Passed:** 1198
- **Coverage:** All Phase 1 + Phase 2 + Phase 3 modules covered

### identity (Phase 3 Baseline)
- **Total tests:** 152
- **Passed:** 140
- **Failed:** 12 (pre-existing, connection-related — **zero new failures allowed**)

### predict-learn (baseline)
- **Total tests:** TBD (run `pytest services/predict-learn/tests/`)

### apperception (baseline)
- **Total tests:** TBD (run `pytest services/apperception/tests/`)

---

## 🎯 Phase 4 Test Targets (from REALITY_GROUNDING_TESTS_PLAN.md)

| Test Group                                                                                                 | Target Count   | Priority |
|------------------------------------------------------------------------------------------------------------|----------------|----------|
| Apperception Layer (ThoughtVector, ApperceptionLayer, Self-Awareness, Ground Alignment, Generative)        | ~105           | 🔴 P0    |
| Reality Testing Layer (RealityTest, ViabilityCheck, Prerequisites, PRERS, Stress, Tool Alignment, Ethical) | ~115           | 🔴 P0    |
| Social Model (SocialModel, Intent Classification, Outcome Observation, A↔O Coupling, PRER-2/6)             | ~80            | 🔴 P0    |
| SOUL Manager (SOULManager, Signature Drift, Evolution Vector, PRERS Modulation, Identity Anchors)          | ~85            | 🔴 P0    |
| Coupling Monitor & Factory (CouplingMonitor, Formation Rate, Priority Resolution, CouplingFactory)         | ~90            | 🔴 P0    |
| Stress Detector 3 Channels (StressDetector, A_W, A_O, A_A, ARC-AGI-3, Cooldown, Priority)                  | ~125           | 🔴 P0    |
| Free Energy & Predictive (FreeEnergy, ExpectedFreeEnergy, Precision Weighting, PredictStep)                | ~65            | 🔴 P0    |
| Rumination & Self-Efficacy (RuminationDetection, SelfEfficacy, Bandura Mastery)                            | ~50            | 🟠 P1    |
| Counterfactual & Validation (CounterfactualPatch, Mayumi Review, ValidationSuite)                          | ~70            | 🔴 P0    |
| **Total Target**                                                                                           | **~785 tests** |          |

---

## 🚀 Start Signal

**Erika:** *"Pixie, Phase 3 is done — 1198/1198 autonomy-core tests passing. Phase 4 starts with 4.1.1 — ThresholdsConfig as single source of truth for ALL reality grounding thresholds. That's the foundation the RealityTestingLayer, SocialModel, StressDetector, RealityTest, and EffectGateway all depend on. Config drift killed Phase 1 once — we don't repeat that. Report back at G1 with config validation tests passing."*

**Honoka:** *"Architecture review at G1 will focus on: config isolation boundaries, EffectGateway fail-closed guarantee, StateVector sync contract, and voice attribution data flow from stress detector through SOULManager to dream cycle. No implementation before G1 pass."*

---

## 📈 Implementation Order (Week-by-Week)

| Week    | Focus                                           | Subtasks               | Key Deliverables                                                                    |
|---------|-------------------------------------------------|------------------------|-------------------------------------------------------------------------------------|
| **4.1** | **Configs + Foundation Layer**                  | 4.1, 4.2, 4.3, 4.4     | 4 configs, RealityTestingLayer, SocialModel, SOULManager                            |
| **4.2** | **Core Governance + Stress + Apperception**     | 4.5, 4.6, 4.7          | RealityTest, 3-channel Stress, ApperceptionLayer                                    |
| **4.3** | **Prediction + Execution Path**                 | 4.8, 4.9, 4.10         | ForwardModel/Continual/PredictStep, EffectGateway, ToolRegistry                     |
| **4.4** | **Advanced Cognitive + Coupling + Free Energy** | 4.11, 4.12, 4.13, 4.14 | Counterfactual/Mayumi, Rumination/SelfEfficacy, CouplingMonitor/Factory, FreeEnergy |
| **4.5** | **Integration + Validation**                    | 4.15, 4.16, 4.17       | Full tick integration, dream integration, E2E tests, regression                     |

---

## 📋 Dependencies on Prior Phases

| Phase | Required Deliverable                                                                                                            | Used By (Phase 4)                                                      |
|-------|---------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------|
| 1     | `IntrinsicDesireEngine`, `MeaningGenerationEngine`, `MotiveHierarchy`, `config/thresholds.yaml` (partial)                       | RealityTest factor 7, StressDetector, Apperception                     |
| 2     | `ThreeFilter`, `EthicsGate`, `ComponentContracts`, `VoiceContract`, `ToolPolicyRegistry` (partial)                              | EffectGateway, RealityTest (ethical preemption), ToolRegistry          |
| 3     | `TeleologicalConfig`, `AutonomousGoalGenerator`, `GoalPursuitMonitor`, `TeleologicalPersistence`, `AgendaEngine`, `StateVector` | StateVector extensions, RealityTest (goal alignment), tick integration |

---

*Created: 2026-12-15*  
*Author: Erika (Chiba Erika)*  
*Status: 📋 **PLANNED** — Awaiting G1 Design Review approval to begin implementation*