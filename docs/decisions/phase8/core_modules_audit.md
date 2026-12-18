# Core Modules Audit — 30+ Modules from coupling-architecture Root

**Phase:** 8B — Gap Closure
**Owner:** Pixie (Exploratory_A_W)
**Status:** PENDING — Awaits Phase 8A completion
**Source:** `/home/erika/projects/tmp/coupling-architecture/` root modules
**Protocol:** Three-Filter per module

---

## Audit Methodology

For each module in coupling-architecture root:
1. **Check Duplicate** — Already migrated in Phases 1-7?
2. **Check Replaced** — Replaced by eidos infrastructure?
3. **Assess Gap** — Genuine gap → assign to service or deprecate
4. **Record Decision** — With Three-Filter rationale

---

## Module Inventory

| Module | Duplicate? | Replaced by eidos? | Assessment | Target Service | Decision |
|--------|------------|-------------------|------------|----------------|----------|
| `autonomy.py` | ❌ | ❓ | Core autonomy types — check eidos_shared | autonomy-core | TBD |
| `autonomous_constants.py` | ❌ | ✅ Likely | Constants → config YAMLs (thresholds, stress, surfaces) | — | TBD |
| `budget.py` / `budget_manager.py` | ❌ | ❓ | Resource budget → EffectGateway uses ResourceBudget? | autonomy-core | TBD |
| `body_autonomy.py` | ❌ | ❓ | Body autonomy → `body_expression_bridge` plugin? | stackchan-gateway | TBD |
| `decision_log.py` | ❌ | ❓ | Decision logging → observability/temporal store? | temporal-store | TBD |
| `deliver.py` | ❌ | ✅ Likely | Delivery → future_letters has pipeline | future-letters | TBD |
| `embedding_model.py` | ❌ | ❓ | Embedding model → predict-learn? | predict-learn | TBD |
| `llm_gateway.py` | ❌ | ✅ Yes | LLM gateway → Hermes LLM Gateway (port 8768) | eidos-gateway | **DEPRECATE** |
| `label_ui.py` | ❌ | ❓ | Label UI → evals/annotation? | evals | TBD |
| `outcome_ledger.py` | ✅ Yes | — | **DUPLICATE** — Phase 7 OutcomeLedger exists | autonomy-core | **DEPRECATE** |
| `reward_model.py` | ❌ | ❓ | Reward model → Decision 1 (Reward Model) | predict-learn / reward-model | TBD |
| `safety_monitor.py` | ❌ | ❓ | Safety monitor → voice_safety_check? | identity | TBD |
| `skill_validate_lesson.py` | ❌ | ❓ | Skill validation → autonomy-core? | autonomy-core | TBD |
| `state_store.py` | ❌ | ✅ Yes | State store → temporal_store (episodic) | temporal-store | **DEPRECATE** |
| `statistical_tests.py` | ❌ | ❓ | Statistical tests → prers-service? | prers-service | TBD |
| `subjectivity_report.py` | ❌ | ❓ | Subjectivity report → reporting? | autonomy-core | TBD |
| `uways_profiling.py` | ❌ | ❓ | Uways profiling → PRERS? | prers-service | TBD |
| `validation_living_docs.py` | ❌ | ❓ | Living docs validation → docs? | docs | TBD |
| `validation_metrics.py` | ❌ | ❓ | Validation metrics → test infra? | CI | TBD |
| `validation_phase_4.py` | ❌ | ❓ | Phase 4 validation → test infra? | CI | TBD |
| `validation_report.py` | ❌ | ❓ | Validation report → test infra? | CI | TBD |
| `write_queue.py` | ❌ | ❓ | Write queue → future_letters/temporal? | future-letters | TBD |
| `coupling_log.py` | ❌ | ❓ | Coupling log → observability? | autonomy-core | TBD |
| `daemon.py` | ❌ | ✅ Yes | Daemon → systemd service pattern | autonomy-core | **DEPRECATE** |
| `agenda.py` | ❌ | ❓ | Agenda → autonomy-core tick (GoalStep)? | autonomy-core | TBD |
| `autoresearch.py` | ❌ | ❓ | AutoResearch → curiosity service? | curiosity-daemon | TBD |
| `types.py` | ❌ | ❓ | Types → shared types (eidos_shared)? | eidos_shared | TBD |
| `generative_types.py` | ✅ Yes | — | **DUPLICATE** — Phase 7 has it | autonomy-core | **DEPRECATE** |

---

## Confirmed Duplicates (Deprecate)

| Module | Phase Migrated | Evidence |
|--------|----------------|----------|
| `outcome_ledger.py` | Phase 7 (Epic 7.6) | `26b8265` — OutcomeLedger in autonomy-core |
| `generative_types.py` | Phase 7 (Epic 7.1/7.5) | `d30c41e`, `aeda396` — in autonomy-core |
| `llm_gateway.py` | Runtime | Hermes LLM Gateway on port 8768 |
| `state_store.py` | Runtime | Temporal Store (episodic) + Hindsight (semantic) |
| `daemon.py` | Runtime | Systemd user services (no long-running daemon) |

---

## Likely Replaced by eidos Infra (Verify)

| Module | eidos Replacement | Verification Needed |
|--------|-------------------|---------------------|
| `autonomous_constants.py` | YAML configs (thresholds.yaml, stress_detector.yaml, surfaces.yaml, tools.yaml, teleological.yaml, generative.yaml, rhythmic.yaml, autoresearch_ml.yaml) | Check if any constants not in YAML |
| `deliver.py` | future_letters pipeline + scheduler | FL-002 Variant V covers delivery |
| `autoresearch.py` | curiosity-daemon service | curiosity service runs AutoResearch |

---

## Genuine Gaps Requiring Decision

| Module | Likely Target | Three-Filter Notes |
|--------|---------------|-------------------|
| `autonomy.py` | autonomy-core / eidos_shared | Carroll: Core types real. S1: If missing → type drift. S2: Shared types = synergy |
| `budget.py` / `budget_manager.py` | autonomy-core (EffectGateway) | Carroll: ResourceBudget exists. S1: Duplicate budget = confusion. S2: EffectGateway owns budget |
| `body_autonomy.py` | stackchan-gateway | Carroll: Body expression real. S1: If plugin covers → duplicate. S2: Plugin = synergy |
| `decision_log.py` | temporal-store / observability | Carroll: Decision audit real. S1: No log = no accountability. S2: Temporal = episodic memory |
| `embedding_model.py` | predict-learn | Carroll: Embeddings for forward model? S1: Duplicate embedding = waste. S2: predict-learn owns surfaces |
| `label_ui.py` | evals | Carroll: Annotation UI real. S1: Not runtime. S2: Evals = separate |
| `reward_model.py` | Decision 1 | Carroll: Reward model real. S1: Coupling to ForwardModel. S2: Decision 1 determines |
| `safety_monitor.py` | identity (voice_safety) | Carroll: Safety real. S1: VoiceSafetyMonitor exists. S2: Voice safety = identity primitive |
| `skill_validate_lesson.py` | autonomy-core | Carroll: Skill validation real. S1: No validation = skill rot. S2: Autonomy = skill owner |
| `statistical_tests.py` | prers-service | Carroll: Stats for PRERS real. S1: PRERS has reliability.py. S2: PRERS owns psychometrics |
| `subjectivity_report.py` | autonomy-core reporting | Carroll: Subjectivity reporting real. S1: No report = blind. S2: Reporting = metacognition |
| `uways_profiling.py` | prers-service | Carroll: Uways = PRERS dims? S1: Duplicate profiling. S2: PRERS = calibration |
| `validation_*.py` (4 modules) | CI / test infra | Carroll: Validation gates real. S1: No gates = regression. S2: CI = quality gate |
| `write_queue.py` | future-letters / temporal | Carroll: Write queue real. S1: No queue = data loss. S2: Temporal = persistence |
| `coupling_log.py` | autonomy-core observability | Carroll: Coupling observability real. S1: No log = blind. S2: Metrics = observability |
| `agenda.py` | autonomy-core (GoalStep) | Carroll: Agenda = goal pursuit. S1: GoalStep exists. S2: GoalStep = agenda |
| `types.py` | eidos_shared | Carroll: Shared types real. S1: Duplicate types = drift. S2: Shared = synergy |

---

## Three-Filter Audit Template (Per Module)

```markdown
### Module: <name>

**Carroll Filter** — Is there a Snark?
- [ ] Module exists in coupling-arch source
- [ ] Function is real (not ritual)
- [ ] Evidence: <path, LOC, purpose>

**Sheckley-1 Filter** — Will I become a Watchbird?
- [ ] If not migrated: what harm?
- [ ] If duplicate: confusion/maintenance burden?
- [ ] If replaced: eidos infra covers fully?

**Sheckley-2 Filter** — Where is the synergy?
- [ ] Target service owns this domain?
- [ ] Human=driver (Captain decides), Agent=accelerator (Pixie implements)
- [ ] Cognitive primitive → library IN service?

**Decision:** MIGRATE to <service> / DEPRECATE (replaced by <eidos component>) / DEFER
**Owner:** Pixie
**Target Phase:** 8B
```

---

## Progress Tracking

| Category | Count | Status |
|----------|-------|--------|
| **Total Modules** | 30+ | 🔴 Not Started |
| **Confirmed Duplicates** | 5 | ✅ Documented |
| **Likely Replaced** | 3 | 🟡 Verify |
| **Genuine Gaps** | 20+ | 🔴 Audit Needed |
| **Decisions Recorded** | 0 | 🔴 Pending |

---

## Next Steps

1. **Pixie** audits each module using template above
2. **Record decision** in this file with Three-Filter rationale
3. **Create implementation tasks** for MIGRATE decisions
4. **Close** when all modules have decision recorded

---

*Audit conducted by Pixie (Exploratory_A_W) under Erika's Phase 8 governance.*
*Three-Filter on every module. No delegation of design decisions.*