# Migration Task Board: coupling-architecture → eidos

**Created:** 2026-12-12  
**Source:** `/home/erika/projects/tmp/coupling-architecture`
**Target:** `/home/erika/projects/eidos`  
**Reference Plan:** `MIGRATION_MAP.md`

---

## 📋 Executive Checklist

| Category                           | Total Modules | Mapped in Plan | Status                  |
|------------------------------------|---------------|----------------|-------------------------|
| Core Cognitive Primitives          | 18            | 18             | ✅ Mapped                |
| Teleological Layer                 | 8             | 8              | ✅ Mapped                |
| Governance & Contracts             | 12            | 12             | ✅ Mapped                |
| Reality Grounding & Social         | 5             | 5              | ✅ Mapped                |
| Forward Model & Prediction         | 5             | 5              | ✅ Mapped                |
| Dream Cycle & Consolidation        | 7             | 7              | ✅ Mapped                |
| PRERS & Psychometrics              | 10            | 10             | ✅ Mapped                |
| Tool Registry & Execution          | 3             | 3              | ✅ Mapped                |
| Hindsight & Temporal               | 3             | 3              | ✅ Mapped                |
| Autonomous Loop V2                 | 8             | 8              | ✅ Mapped                |
| Configuration Files                | 8             | 8              | ✅ Mapped                |
| System & Deployment                | 4             | 4              | ✅ Mapped (eidos better) |
| Tests & Validation                 | 20            | 20             | ✅ Mapped                |
| **Scripts & Utilities**            | **28**        | **0**          | ⚠️ **NOT MAPPED**       |
| **Harness2 / Eval Infrastructure** | **8**         | **0**          | ⚠️ **NOT MAPPED**       |
| **Reward Model Surgery**           | **4**         | **0**          | ⚠️ **NOT MAPPED**       |
| **Configs (surfaces.yaml)**        | **1**         | **1**          | ✅ Mapped                |
| **Autonomous V2 Steps (12)**       | **12**        | **12**         | ✅ Mapped                |

---

## 🔴 CRITICAL GAPS: Not in Migration Map

### 1. Scripts & Utilities (28 files) — ⚠️ **NOT MAPPED AT ALL**

| File                                      | Purpose                      | Target Location               | Priority |
|-------------------------------------------|------------------------------|-------------------------------|----------|
| `scripts/autonomous_core_daemon.py`       | Daemon entry point           | `autonomy-core` service entry | P0       |
| `scripts/approve_decision.py`             | Approval queue CLI           | `autonomy-core` CLI tools     | P1       |
| `scripts/apply_counterfactual.py`         | Apply counterfactual patches | `identity` service            | P1       |
| `scripts/aggregate_a7_runs.py`            | A7 experiment aggregation    | `evals` / CI                  | P2       |
| `scripts/config_validate.py`              | Config validation            | `autonomy-core` startup       | P1       |
| `scripts/capture_baseline.py`             | PRERS baseline capture       | `prers-service` / cron        | P1       |
| `scripts/boost_prer5.py`                  | PRER-5 (Erika) boost         | `autonomy-core` stress        | P2       |
| `scripts/debug_hindsight_async.py`        | Hindsight debugging          | `hermes/plugins/hindsight`    | P2       |
| `scripts/dashboard.py`                    | PRERS dashboard              | `prers-service`               | P1       |
| `scripts/generate_subjectivity_report.py` | Subjectivity report          | `autonomy-core` reporting     | P2       |
| `scripts/m13_backfill.py`                 | M13 identity backfill        | `identity` migration          | P1       |
| `scripts/migrate_prer11.py`               | PRERS-11 migration           | `prers-service` migration     | P1       |
| `scripts/pre_session_inject.py`           | Session context injection    | `identity` session init       | P1       |
| `scripts/report_tests.py`                 | Test reporting               | CI / test infra               | P2       |
| `scripts/rethink.py`                      | Wiki-self resonance          | `identity` reread_rethink     | P1       |
| `scripts/reread.py`                       | Reread mechanism             | `identity` reread_rethink     | P1       |
| `scripts/smoke_b12.py`                    | B12 smoke test               | CI / smoke tests              | P1       |
| `scripts/run_harness2_paperbench.py`      | PaperBench harness runner    | `evals` / PaperBench          | P2       |
| `scripts/run_a7_pilot.py`                 | A7 pilot runner              | `evals` / A7                  | P2       |
| `scripts/sync_hermes_scripts.py`          | Hermes script sync           | `hermes` deployment           | P1       |
| `scripts/test_llm_endpoint.py`            | LLM endpoint test            | `llm-gateway` health          | P1       |
| `scripts/test_external_integration.py`    | External integration test    | CI / integration tests        | P2       |
| `scripts/train_reward_model.py`           | Reward model training        | `reward-model` service        | P2       |
| `scripts/validate_psychometrics.py`       | Psychometric validation      | `prers-service` validation    | P1       |
| `scripts/update_soul_md.py`               | SOUL.md update               | `identity` SOUL manager       | P1       |
| `scripts/b11_compare.py`                  | B11 comparison               | `evals` / B11                 | P2       |
| `scripts/cron_health_monitor.py`          | Cron health monitor          | systemd / monitoring          | P1       |
| `scripts/apply_counterfactual.py`         | Counterfactual application   | `identity` rewiring           | P1       |

### 2. Harness2 / Eval Infrastructure (8 files) — ⚠️ **NOT MAPPED**

| File                                                   | Purpose                 | Target Location     | Priority |
|--------------------------------------------------------|-------------------------|---------------------|----------|
| `src/coupling_architecture/harness2/executor.py`       | Harness2 executor       | `evals/harness2/`   | P1       |
| `src/coupling_architecture/harness2/composer.py`       | Harness2 composer       | `evals/harness2/`   | P1       |
| `src/coupling_architecture/harness2/candidate_pool.py` | Candidate pool          | `evals/harness2/`   | P1       |
| `src/coupling_architecture/harness2/validator.py`      | Harness2 validator      | `evals/harness2/`   | P1       |
| `src/coupling_architecture/harness2/surface.py`        | Surface definitions     | `evals/harness2/`   | P1       |
| `src/coupling_architecture/harness2/rsi_synthesis.py`  | RSI synthesis           | `evals/harness2/`   | P2       |
| `src/coupling_architecture/harness2/__init__.py`       | Package init            | `evals/harness2/`   | P1       |
| `evals/paperbench/verification.py`                     | PaperBench verification | `evals/paperbench/` | P1       |

### 3. Reward Model Surgery (4 files) — ⚠️ **NOT MAPPED**

| File                                     | Purpose                               | Target Location        | Priority |
|------------------------------------------|---------------------------------------|------------------------|----------|
| `reward_model_surgery/train.py`          | Training script                       | `reward-model-service` | P2       |
| `reward_model_surgery/multitask_loss.py` | Multi-task loss                       | `reward-model-service` | P2       |
| `reward_model_surgery/export_onnx.py`    | ONNX export                           | `reward-model-service` | P2       |
| `reward_model_surgery/heads/` (3 heads)  | Viability/Subjectivity/Conflict heads | `reward-model-service` | P2       |

### 4. Additional Core Modules — ⚠️ **PARTIALLY MAPPED**

| File                                                  | In Plan? | Notes                                     |
|-------------------------------------------------------|----------|-------------------------------------------|
| `src/coupling_architecture/autonomy.py`               | ❌        | Core autonomy types — check if in eidos   |
| `src/coupling_architecture/autonomous_constants.py`   | ❌        | Constants — may be in eidos config        |
| `src/coupling_architecture/budget.py`                 | ❌        | Resource budget — EffectGateway uses?     |
| `src/coupling_architecture/budget_manager.py`         | ❌        | Budget management — EffectGateway?        |
| `src/coupling_architecture/body_autonomy.py`          | ❌        | Body autonomy — `body_expression_bridge`? |
| `src/coupling_architecture/decision_log.py`           | ❌        | Decision logging — observability?         |
| `src/coupling_architecture/deliver.py`                | ❌        | Delivery — `future_letters` has pipeline? |
| `src/coupling_architecture/embedding_model.py`        | ❌        | Embedding model — `predict-learn`?        |
| `src/coupling_architecture/llm_gateway.py`            | ❌        | LLM gateway — eidos has Hermes LLM?       |
| `src/coupling_architecture/label_ui.py`               | ❌        | Label UI — evals/annotation?              |
| `src/coupling_architecture/outcome_ledger.py`         | ❌        | Outcome ledger — temporal store?          |
| `src/coupling_architecture/reward_model.py`           | ❌        | Reward model — `reward-model-service`?    |
| `src/coupling_architecture/safety_monitor.py`         | ❌        | Safety monitor — `voice_safety_check`?    |
| `src/coupling_architecture/skill_validate_lesson.py`  | ❌        | Skill validation — `autonomy-core`?       |
| `src/coupling_architecture/state_store.py`            | ❌        | State store — temporal store?             |
| `src/coupling_architecture/statistical_tests.py`      | ❌        | Statistical tests — `prers-service`?      |
| `src/coupling_architecture/subjectivity_report.py`    | ❌        | Subjectivity report — reporting?          |
| `src/coupling_architecture/uways_profiling.py`        | ❌        | Uways profiling — PRERS?                  |
| `src/coupling_architecture/validation_living_docs.py` | ❌        | Living docs validation — docs?            |
| `src/coupling_architecture/validation_metrics.py`     | ❌        | Validation metrics — test infra?          |
| `src/coupling_architecture/validation_phase_4.py`     | ❌        | Phase 4 validation — test infra?          |
| `src/coupling_architecture/validation_report.py`      | ❌        | Validation report — test infra?           |
| `src/coupling_architecture/write_queue.py`            | ❌        | Write queue — `future_letters`/temporal?  |
| `src/coupling_architecture/coupling_factory.py`       | ❌        | Coupling factory — `identity`?            |
| `src/coupling_architecture/coupling_log.py`           | ❌        | Coupling log — observability?             |
| `src/coupling_architecture/coupling_monitor.py`       | ❌        | Coupling monitor — `autonomy-core`?       |
| `src/coupling_architecture/daemon.py`                 | ❌        | Daemon — systemd service?                 |
| `src/coupling_architecture/agenda.py`                 | ❌        | Agenda — `autonomy-core` tick?            |
| `src/coupling_architecture/autoresearch.py`           | ❌        | AutoResearch — `curiosity` service?       |
| `src/coupling_architecture/types.py`                  | ❌        | Types — shared types?                     |
| `src/coupling_architecture/generative_types.py`       | ❌        | Generative types — `autonomous_v2`?       |

### 5. Config Files — ⚠️ **PARTIAL**

| File                                            | In Plan? | Notes                                |
|-------------------------------------------------|----------|--------------------------------------|
| `config/__init__.py`                            | ❌        | Python config package — may not need |
| `src/coupling_architecture/config/mappings.py`  | ❌        | Config mappings — check eidos        |
| `src/coupling_architecture/config/constants.py` | ❌        | Config constants — check eidos       |

### 6. Governance Module — ⚠️ **MISSING ONE**

| File                                                            | In Plan?         |
|-----------------------------------------------------------------|------------------|
| `src/coupling_architecture/governance/composition_validator.py` | ❌ **NOT MAPPED** |
| `src/coupling_architecture/governance/contract_loader.py`       | ❌ **NOT MAPPED** |

### 7. PRERS Module — ✅ **FULLY MAPPED**

All 8 PRERS modules are in the plan.

### 8. Autonomous V2 — ✅ **FULLY MAPPED**

All 12 steps + core + hooks + validation_suite mapped.

### 9. Forward Model — ✅ **FULLY MAPPED**

All 4 modules mapped.

### 10. Dream Cycle — ✅ **MAPPED** (but see merge subplan)

---

## ✅ VERIFICATION: Modules IN Migration Map

### Core Cognitive Primitives (18/18 ✅)
- intrinsic_desire_engine.py → autonomy_core/desire.py
- meaning_engine.py → autonomy_core/meaning.py
- motive_hierarchy.py → autonomy_core/motive.py
- ethics_gate.py → autonomy_core/ethics_gate.py
- rewiring_controller.py → identity/rewiring.py
- voice_identity.py → identity/voice_identity.py
- voice_protocol.py → identity/voice_protocol.py
- voice_safety_check.py → identity/voice_safety.py
- soul_manager.py → identity/soul.py
- stress_detector.py + stress_detector_config.py → autonomy_core/stress.py
- apperception.py + apperception_types.py → apperception/layer.py
- three_filter.py → autonomy_core/governance/three_filter.py
- effect_gateway.py → autonomy_core/effect_gateway.py
- tool_registry.py → autonomy_core/tool_registry.py
- dream_cycle.py (cognitive) → identity/dream_cognitive.py

### Teleological Layer (8/8 ✅)
- delivery_pipeline.py → future_letters/pipeline.py
- goal_generator.py → autonomy_core/goal.py
- goal_monitor.py → autonomy_core/goal_monitor.py
- future_letters_scheduler.py → future_letters/scheduler.py
- future_letters_notes.py → future_letters/notes.py
- teleological_config.py → autonomy_core/config/teleological.yaml
- teleological_persistence.py → autonomy_core/teleological_persistence.py

### Governance & Contracts (12/12 ✅ but 2 missing from source)
- three_filter.py ✅
- component_contract.py ✅
- contract_validator.py ✅
- voice_contract.py ✅
- invariants.py ✅
- maat_integration.py ✅
- components.yaml ✅
- terminal.yaml ✅
- network.yaml ✅
- llm.yaml ✅
- git.yaml ✅
- file_ops.yaml ✅
- tools.yaml ✅
- ❌ composition_validator.py — **NOT IN SOURCE LIST BUT EXISTS**
- ❌ contract_loader.py — **NOT IN SOURCE LIST BUT EXISTS**

### Reality Grounding (5/5 ✅)
- reality_testing.py ✅
- social_model.py ✅
- reality_test.py ✅
- effect_gateway.py ✅ (duplicate entry)
- stress_detector.py ✅ (duplicate entry)

### Forward Model (5/5 ✅)
- linear.py ✅
- mlp.py ✅
- base.py ✅
- features.py ✅
- continual_learning.py ✅
- predict_step.py ✅

### Dream Cycle (7/7 ✅)
- dream_cycle.py (cognitive) ✅
- dream_pipeline_cron.py ✅ (systemd)
- mental_model_audit.py ✅
- valve_test.py ✅
- postmortem.py ✅

### PRERS (10/10 ✅)
- adapter.py ✅
- scoring.py ✅
- items.py ✅
- calibration.py ✅
- reliability.py ✅
- test_battery.py ✅
- dashboard.py ✅
- prers_baseline_cron.py ✅
- prers_baseline_collector.py ✅
- prers_validation.py ✅
- psychometric_validation.py ✅

### Tool Registry (3/3 ✅)
- tool_registry.py ✅
- hermes_tool_executor.py ✅
- tools.yaml ✅

### Hindsight & Temporal (3/3 ✅)
- hindsight_integration.py ✅
- temporal_store.py ✅
- temporal_reconcile.py ✅

### Autonomous V2 (8/8 ✅)
- 12 steps ✅
- generative_core.py ✅
- state_manager.py ✅
- validation_suite.py ✅
- hooks.py ✅
- autonomous_loop.py (v1) ✅

### Config Files (8/8 ✅)
- thresholds.yaml ✅
- stress_detector.yaml ✅
- tools.yaml ✅
- components.yaml ✅
- subsystem contracts ✅
- surfaces.yaml ✅
- autoresearch_ml.yaml ✅

---

## 📝 ACTION ITEMS

### Immediate (Add to Migration Map)
1. **Add `scripts/` directory** — 28 utility scripts need migration targets
2. **Add `harness2/` module** — 8 files for PaperBench/eval infrastructure
3. **Add `reward_model_surgery/`** — 4 files for reward model service
4. **Add missing governance modules**: `composition_validator.py`, `contract_loader.py`
5. **Audit 30+ core modules** not in plan (autonomy.py, budget.py, decision_log.py, etc.)

### Phase 0: Inventory Completion
- [ ] Read each unmapped file to understand purpose
- [ ] Assign target eidos service for each
- [ ] Update MIGRATION_MAP.md with missing entries
- [ ] Create sub-plans for Scripts, Harness2, Reward Model

### Phase 1: Critical Path (Week 1-2)
- [ ] Migrate `scripts/autonomous_core_daemon.py` → autonomy-core entry
- [ ] Migrate `scripts/config_validate.py` → startup validation
- [ ] Migrate `scripts/migrate_prer11.py` → prers-service migration
- [ ] Migrate `scripts/pre_session_inject.py` → identity session init
- [ ] Migrate `scripts/capture_baseline.py` → prers-service cron

### Phase 2: Eval Infrastructure (Week 2-3)
- [ ] Migrate `harness2/` → `evals/harness2/`
- [ ] Migrate `evals/paperbench/` → `evals/paperbench/`
- [ ] Migrate `scripts/run_harness2_paperbench.py` → CI

### Phase 3: Reward Model (Week 3-4)
- [ ] Migrate `reward_model_surgery/` → `reward-model-service/`
- [ ] Migrate `reward_model.py` → `reward-model-service/`

### Phase 4: Remaining Core Modules (Week 4-6)
- [ ] Audit each of 30+ modules
- [ ] Assign to existing eidos services or create new
- [ ] Prioritize by dependency order

---

## 🎯 DEFINITION OF DONE

Migration Map is complete when:
- [ ] Every `.py` file in coupling-architecture has a target in eidos
- [ ] Every config/policy/contract file has a target
- [ ] Every script has a target (service, cron, CI, or deprecated)
- [ ] No orphaned functionality
- [ ] Dependency graph is explicit
- [ ] Test coverage gaps identified per module

---

## 📌 NOTES

- **eidos already has better:** systemd units, cron via Hermes, deployment
- **Key principle:** Cognitive primitives → libraries IN eidos services; NOT new services
- **Scripts are operational glue** — many become cron jobs, CLI tools, or CI steps
- **Harness2 is eval infrastructure** — belongs in `evals/` not services
- **Reward model** — may become separate `reward-model-service` or embed in `predict-learn`
