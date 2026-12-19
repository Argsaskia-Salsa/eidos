# Core Modules Audit — 30+ Modules from coupling-architecture Root

**Phase:** 8B — Gap Closure
**Owner:** Pixie (Exploratory_A_W)
**Status:** ✅ AUDIT EXECUTED — 2026-12-18 (all 27 modules decided; Phase 8A LB implementation delivered in commits 3e64a1f, 4c6b4c3, f5e0ea4)
**Source:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/` root modules (27 × .py, verified present)
**Protocol:** Three-Filter per module
**Evidence method:** per-module docstring + top-level symbol scan vs. full eidos source grep (services/*, shared/eidos_shared), 2026-12-18.

---

## Audit Methodology

For each module in coupling-architecture root:
1. **Check Duplicate** — Already migrated in Phases 1-7? (same-name file or same top-level symbols in eidos)
2. **Check Replaced** — Replaced by eidos infrastructure? (Hermes gateway, temporal-store, systemd, YAML configs)
3. **Assess Gap** — Genuine gap → assign to service or deprecate
4. **Record Decision** — With Three-Filter rationale

---

## Module Inventory — DECISIONS RECORDED

| # | Module | LOC | Duplicate/Replaced? | Decision | Target | Rationale (Three-Filter summary) |
|---|--------|-----|--------------------|----------|--------|----------------------------------|
| 1 | `autonomy.py` | 1151 | ✅ Migrated (Ph. 7) | **DEPRECATE** | — | `AutonomousCore` lives in `autonomy_core/core.py` + `tick.py` + `__init__.py`; Phase 7 TickPipeline supersedes the monolith. S2: primitives as libraries IN autonomy-core. |
| 2 | `autonomous_constants.py` | 167 | ✅ Replaced | **DEPRECATE** | — | Constants are mappings (`VOICE_COUPLING_MAP`, `GOAL_SOURCE_TO_COUPLING`, `COUPLING_TOOL_FAMILIES`) + config dataclass → YAML single-source configs (14 files, gated by LB-01 `config_validate.py`). 8B spot-check: confirm no constant lacks a YAML home. |
| 3 | `budget.py` | 662 | ✅ Migrated | **DEPRECATE** | — | `BudgetManager`/`ResourceBudget`/`DailyBudget`/`BudgetExhausted` present in `effect_gateway.py` + `governance/tool_registry.py`. S1: duplicate budget = confusion; EffectGateway owns budget. |
| 4 | `body_autonomy.py` | 508 | ❌ Gap | **DEFER** | stackchan-gateway | `BodyAutonomyEngine`/`BodyDesire` absent from eidos. BUT stackchan-gateway is a packaging stub (no src/). Body expression not on launch critical path → defer post-launch, revisit when service is built. |
| 5 | `decision_log.py` | 302 | ✅ Replaced | **DEPRECATE** | — | B6 experiment module (feedback loop only, no memory influence). Decision recording covered by `outcome_ledger.py` (migrated) + `prers_service/reliability.py` (voice reliability). Experiment closed → no migration. |
| 6 | `deliver.py` | 99 | ✅ Migrated | **DEPRECATE** | — | `generate_letter_content` present in `future_letters/notes.py` + `pipeline.py`. FL-002 Variant V covers delivery. |
| 7 | `embedding_model.py` | 213 | ✅ Replaced (verify) | **DEPRECATE** — verify in 8B | — | Embedding singleton + `EmbeddedApperceptionMixin` absent from predict-learn/apperception; Hindsight (ChromaDB semantic memory) owns embeddings in eidos runtime. 8B: confirm Hindsight coverage; no launch impact. |
| 8 | `llm_gateway.py` | 725 | ✅ Replaced | **DEPRECATE** | — | Hermes LLM Gateway (port 8768) + `eidos-gateway` service own routing/circuit-breaker/fallback. S2: gateway is infrastructure, not a service library. |
| 9 | `label_ui.py` | 133 | ❌ Gap | **DEFER** | evals/ | T10.3 weekly goal-labeling UI (criterion-validity study). Experiment infra, not runtime → evals track when annotation study resumes. |
| 10 | `outcome_ledger.py` | 600 | ✅ DUPLICATE | **DEPRECATE** | — | Same-name module in `autonomy_core/outcome_ledger.py` (Phase 7, Epic 7.6; `26b8265`). `PredictedOutcome`/`MeasuredOutcome`/`OutcomeComparison` all present. |
| 11 | `reward_model.py` | 542 | ✅ Migrated | **EMBEDDED (Option B)** | predict-learn | Captain Decision #1 (2026-12-18): `reward_model_surgery/` (4 modules) + `reward_model.py` embedded as the `predict_learn.reward_model` package (surgery heads, multitask loss + PCGrad, `RewardModelSurgery`, frozen-backbone runtime model, training CLI, ONNX export, 53-dim surface adapter). 72 tests TDD. S2: **OFFLINE EVAL ONLY** — reward signal deliberately NOT wired into ActivateStep; feedback path pending Captain confirmation (decision factor 4 unresolved). Card t_b4c611e5. |
| 12 | `safety_monitor.py` | 476 | ⚠️ Partial | **MIGRATE** (verify first) | autonomy-core | System-level oscillation/chaos detector (T9.2) — distinct from `identity/voice_safety.py` (voice layer, `SafetyLevel` migrated). autonomy-core `stress.py`/`phi_monitor.py` cover stress, not system oscillation alerts. 8B: verify `phi_monitor`/`stress` equivalence; if gap → migrate as P2. |
| 13 | `skill_validate_lesson.py` | 443 | ❌ Gap | **MIGRATE** | hermes/plugins/hindsight | `LessonValidator`/`validate_lesson` (quality gate for Hindsight memory writes) absent from eidos. Hindsight is a Hermes plugin → gate belongs there (consistent with P2 `debug_hindsight_async.py` mapping). S1: unvalidated memory writes = memory rot. |
| 14 | `state_store.py` | 992 | ✅ Replaced | **DEPRECATE** | — | SQLite WAL StateStore → temporal-store (episodic, `store.py`+`reconcile.py`) + Hindsight (semantic). Confirmed in audit template. |
| 15 | `statistical_tests.py` | 387 | ✅ Replaced | **DEPRECATE** — verify in 8B | — | PRERS-11 psychometric suite (`cohens_d`, bootstrap, t-tests) → `prers_service/validation.py` + `test_battery.py` + `reliability.py` (Phase 6 port; symbols confirmed present). 8B: equivalence check. |
| 16 | `subjectivity_report.py` | 626 | ❌ Gap | **MIGRATE** | autonomy-core (P2) | Bi-weekly subjectivity metrics report absent from eidos. Aligns with P2 script `generate_subjectivity_report.py` → `autonomy-core/scripts/` (scripts migration table). S2: reporting = metacognition. |
| 17 | `uways_profiling.py` | 1062 | ❌ Gap | **DEFER** (Erika confirm) | identity | `UWaysProfiler`/bifurcation candidates for dream cycle absent from eidos (zero grep hits). Identity dream pipeline (`dream.py`, `dream_phase4.py`) could consume U-Ways profiles. Defer pending Erika confirmation the U-Ways experiment is still active. |
| 18 | `validation_living_docs.py` | 274 | ❌ Gap | **MIGRATE** | evals/ (P2) | Phase 6.2 living-documentation validator absent from eidos. Validation gauntlet = experiment/CI infra → `evals/` (S2: evals separate from runtime). |
| 19 | `validation_metrics.py` | 195 | ✅ Replaced | **DEPRECATE** — verify in 8B | — | PRERS-11 metrics (entropy, valence stability/trend, goal-source entropy, PRERS balance) → prers-service validation suite (Phase 6). 8B: equivalence check. |
| 20 | `validation_phase_4.py` | 395 | ❌ Gap | **MIGRATE** | evals/ (P2) | Phase 6.1 gauntlet (`RefusalOfAttributionValidator`, `GoalGenerationValidator`, `ConflictResolutionValidator`, `ViabilityUnderLoadValidator`, `DreamConsolidationValidator`) — zero hits in eidos; distinct from 7.12 ValidationSuite (component contracts). Behavioral gauntlet → `evals/` verification infra. |
| 21 | `validation_report.py` | 312 | ✅ Replaced | **DEPRECATE** — verify in 8B | — | PRERS-11 nightly/trend report → prers-service (`dashboard.py` + `validation.py`; nightly reporting covered). 8B: equivalence check. |
| 22 | `write_queue.py` | 590 | ❌ Gap | **MIGRATE** (P1) | temporal-store | Dual-write queue + retry + dead-letter absent from temporal-store (`store.py` has no queue). S1: no queue = data loss under write failures — the strongest genuine-gap signal in this audit. P1 for 8B. |
| 23 | `coupling_log.py` | 205 | ✅ Replaced (verify) | **DEPRECATE** | — | Append-only JSONL of topology changes; `coupling_monitor.py` (migrated) + LB-03 metrics cover topology observability. 8B: confirm coupling_monitor emits change events; if not → revisit as observability gap. |
| 24 | `daemon.py` | 667 | ✅ Replaced | **DEPRECATE** | — | Continuous-loop daemon → systemd user services + `__main__.py`/`tick.py`. No long-running daemon pattern in eidos. |
| 25 | `agenda.py` | 835 | ✅ DUPLICATE | **DEPRECATE** | — | Same-name module in `autonomy_core/agenda.py`; `AgendaGoal`/`ActionType`/`AgendaAction`/`compute_deadline_urgency` all present (also re-exported in `__init__.py`). |
| 26 | `autoresearch.py` | 340 | ⚠️ Config-only | **DEFER** | evals/ or curiosity | ML research loop (`AutoresearchLoop`, `ResearchHypothesis`) absent; only `autoresearch_ml.yaml` config exists (LB-01-validated). curiosity service (`engine.py`, `daemon.py`) owns SEEKING, not the ML research loop. Eval-track infra (P2) — decide alongside harness2/evals migration. |
| 27 | `types.py` | 368 | ✅ DUPLICATE | **DEPRECATE** | — | Same-name module in `shared/src/eidos_shared/types.py`; `CouplingType`/`StressSource`/`Voice`/`StressSignal`/`clip` all present and consumed across autonomy-core. Boundary guarded by `test_shared_type_guard.py`. |

---

## Decision Summary

| Category | Count | Modules |
|----------|-------|---------|
| **DEPRECATE — duplicate/replaced** | 16 | autonomy, autonomous_constants, budget, decision_log, deliver, embedding_model*, llm_gateway, outcome_ledger, state_store, statistical_tests*, validation_metrics*, validation_report*, coupling_log*, daemon, agenda, types |
| **MIGRATE — genuine gap** | 5 | write_queue (P1, temporal-store), subjectivity_report (P2, autonomy-core), skill_validate_lesson (P2, hindsight plugin), validation_phase_4 (P2, evals), safety_monitor (P2, autonomy-core, verify-first) |
| **DEFER — post-launch / Captain / experiment-status** | 5 | body_autonomy (stackchan stub), label_ui (evals), uways_profiling (Erika confirm), autoresearch (evals track), reward_model (Captain #1) |
| *verify-in-8B* | 4 | embedding_model, statistical_tests, validation_metrics, validation_report (+coupling_log) — equivalence checks, no launch impact |
| **Total** | **27** | All modules decided. Zero unreviewed. |

\* DEPRECATE-with-verification: eidos replacement confirmed present by symbol grep; byte-level equivalence check is 8B housekeeping, not a launch gate.

---

## Three-Filter Notes on the Migration Set (8B work)

| Module | Carroll (Snark real?) | Sheckley-1 (Watchbird if skipped?) | Sheckley-2 (Synergy) |
|--------|----------------------|-----------------------------------|----------------------|
| `write_queue.py` | Yes — temporal-store writes can fail under load; dead-letter exists for a reason | Yes — silent write loss = memory corruption | temporal-store owns persistence; Pixie implements the queue there |
| `subjectivity_report.py` | Yes — P2 script already mapped in migration table | No — reporting gap, not safety | autonomy-core reporting scripts; Captain/Erika consume reports |
| `skill_validate_lesson.py` | Yes — Hindsight writes unvalidated today | Medium — memory rot degrades reasoning | hindsight plugin owns its write gate |
| `validation_phase_4.py` | Yes — behavioral gauntlet validates autonomy claims | No — but absence weakens regression evidence | evals/ infra; Honoka consumes gauntlet results |
| `safety_monitor.py` | Partial — verify phi_monitor/stress first to avoid duplicate | Medium — duplicate safety monitors = confusion | autonomy-core owns system-level safety |

---

## Governance Missing Modules (cross-ref)

- `contract_loader.py` / `composition_validator.py` — **Captain Decision #2** (t_00b40575). Verify whether `AutonomyConfig` YAML loading (LB-01) + `ContractValidator` (Epic 7.10) fully replace them before migrating. Not decided here by design: S2 requires the human driver for this scope question.

## Progress Tracking

| Category | Count | Status |
|----------|-------|--------|
| **Total Modules** | 27 | ✅ Audited |
| **Confirmed Duplicates/Replaced** | 16 | ✅ Documented (4 with 8B equivalence checks) |
| **Genuine Gaps** | 5 | ✅ Assigned (1×P1, 4×P2) |
| **Deferred** | 5 | ✅ Rationale recorded (2 Captain/experiment-gated) |
| **Decisions Recorded** | 27/27 | ✅ Complete |

---

## Next Steps

1. ~~Pixie audits each module~~ ✅ Done (this document).
2. MIGRATE decisions feed the **Phase 8B card** (scripts + harness2 + module migrations) — gated on Captain 8A Go/No-Go per PHASE8_MASTER_PLAN §2.
3. Equivalence checks (4× PRERS/embedding/coupling) ride along with 8B verification (Honoka t_8a7442c2).
4. Captain Decision #1 (reward_model) ✅ IMPLEMENTED — embedded in predict-learn as `predict_learn.reward_model` (card t_b4c611e5; offline eval only, ActivateStep feedback path pending Captain). Captain Decision #2 (governance modules) remains open — tracked in t_00b40575.

---

*Audit conducted by Pixie (Exploratory_A_W) under Erika's Phase 8 governance — executed 2026-12-18 during task t_11c413fc.*
*Three-Filter on every module. No delegation of design decisions: Captain-gated items remain Captain-gated.*