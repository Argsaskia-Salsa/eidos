# Phase 8 Master Plan — Operational Launch & Cognitive Ops Completion

**Owner:** Erika (Chiba Erika) — Tactical_A_W, Navigator/Strategist
**Date:** 2026-12-18
**Status:** ACTIVE — Gating all Phase 8 execution
**Source Audits:** Pixie (Structural, 91%), Honoka (Operational, 82%), Erika (Synthesis)
**Protocol:** Three-Filter (Carroll → Sheckley-1 → Sheckley-2) on every epic

---

## 1. Executive Summary

| Dimension | Score | Status |
|-----------|-------|--------|
| **Structural Integrity** (Pixie) | 91% | ✅ Complete — All cognitive primitives embedded, 4626+ tests, no duplicate services |
| **Operational Readiness** (Honoka) | 82% | ⚠️ Conditional — Runs well, operates blind |
| **Architectural Fidelity** | 94% | ✅ Validated — Primitives as libraries IN services; Option B confirmed |
| **Gap Coverage** | 65% | ⚠️ Partial — Critical gaps documented |

**Production Launch: BLOCKED** on 3 Launch Blockers (LB-01, LB-02, LB-03).

**Captain Decisions (2026-12-18 22:20 EET):**
- ✅ **Reward Model:** Embed in `predict-learn` (Decision 1, Option B)
- ✅ **Governance Modules:** Migrate `composition_validator.py` + `contract_loader.py` (Decision 2)
- ✅ **Launch Criteria:** Approved — LB-01/02/03 + OP-04/05/07 (Decision 3)
- ✅ **Resource Allocation:** Parallel execution approved (Decision 4)

**Phase 8 Scope:** 4 sub-phases over 6+ weeks
- **Phase 8A:** Operational Hardening — Launch Unblock (Week 1-2)
- **Phase 8B:** Gap Closure — Structural Completion (Week 2-4)
- **Phase 8C:** Resilience & Observability — Production Hardening (Week 4-6)
- **Phase 8D:** Advanced Cognitive Ops — Cognitive Primitives (Week 6+)

---

## 2. Phase 8A: Operational Hardening — LAUNCH UNBLOCK (Week 1-2)

**Goal:** Unblock production launch by resolving all 3 launch blockers + operational prerequisites.

| Epic | Owner | Dependencies | Exit Criteria | Three-Filter |
|------|-------|--------------|---------------|--------------|
| **LB-01: Config Validation CLI** | Pixie | Captain Decision #2 (Governance) | `ExecStartPre=` blocks invalid config; tests pass | C: Real Snark (config drift real). S1: Prevents Watchbird (invalid config = UB). S2: Gate before EffectGateway |
| **LB-02: Approval Flow Complete** | Pixie | — | End-to-end approval works (CLI + Hermes bridge + notification + gate cache) | C: Real Snark (approval stall real). S1: Watchbird if missing (tools stall). S2: Human-in-loop coupling |
| **LB-03: Prometheus + 3 Alerts** | Pixie (exporters) / Platform (alerts) | — | Alerts fire on injected failure; dashboard loads | C: Real Snark (blind ops real). S1: Watchbird (flying blind). S2: Observability as metacognition |
| **Runbooks (5 services)** | Honoka | LB-01/02/03 impl | All 5 reviewed + stored in `docs/runbooks/` | C: Real Snark (tribal knowledge real). S1: Watchbird (recovery = guesswork). S2: Operational primitive |
| **Backup Rotation (4 state files)** | Honoka | — | Cron active, restore tested, 7-day rotation | C: Real Snark (data loss real). S1: Watchbird (single point of failure). S2: Memory consolidation |
| **Cron Health Monitor** | Honoka | — | Monitors all 5 crons, alerts on missing heartbeat | C: Real Snark (silent cron failure real). S1: Watchbird (dream/baseline fail silently). S2: Self-monitoring |

**Parallel Tracks:**
- Track A (Pixie): LB-01, LB-02, LB-03 exporters → autonomy-core
- Track B (Honoka): Runbooks, Backup, Cron Monitor → platform/infra
- Track C (Platform): Alertmanager, Grafana, PrometheusRule → infra

**Captain Go/No-Go:** Phase 8A complete → Phase 8B start

---

## 3. Phase 8B: Gap Closure — STRUCTURAL COMPLETION (Week 2-4)

**Goal:** Close all structural gaps from migration audit.

| Epic | Owner | Dependencies | Exit Criteria | Three-Filter |
|------|-------|--------------|---------------|--------------|
| **P0/P1 Scripts Migration (11)** | Pixie | Phase 8A | All CLI/tools integrated + tested in target services | C: Real Snark (28 scripts real). S1: Daemon entry, config validation = Watchbird risks. S2: CLI as tool in service |
| **Harness2 → `evals/`** | Pixie | — | Runnable via `uv run -m harness2.executor` | C: Real Snark (eval infra exists). S1: Not in services (correct). S2: Evals separate from runtime |
| **Core Modules Audit (30+)** | Pixie | — | Decision doc at `docs/decisions/phase8/core_modules_audit.md` | C: Real Snark (each module real). S1: Duplicate check prevents bloat. S2: Assign to service or deprecate |
| **Governance Missing Modules** | Pixie | Captain Decision #2 | `composition_validator.py` + `contract_loader.py` migrated (replacement by AutonomyConfig/ContractValidator NOT confirmed sufficient) | C: Real Snark (2 modules missing). S1: If not migrated → Watchbird. S2: Captain defined scope; Pixie migrates |
| **Reward Model Decision** | Pixie | Captain Decision #1 | Reward model embedded in `predict-learn`; shared ForwardModel/ContinualLearning context; training/inference coupling accepted | C: Real Snark (4 modules exist). S1: Coupling = architectural choice. S2: Embed = synergy for tick-loop feedback |

**Scripts Priority Mapping (from Pixie Audit):**

| Priority | Script | Target | Notes |
|----------|--------|--------|-------|
| **P0** | `autonomous_core_daemon.py` | `autonomy-core` entry point | systemd service entry |
| **P1** | `apply_counterfactual.py` | `identity/scripts/` | RewiringController integration |
| **P1** | `capture_baseline.py` | `prers-service/scripts/` | CLI for baseline collector |
| **P1** | `pre_session_inject.py` | `identity/scripts/` | Identity snapshot injection |
| **P1** | `update_soul_md.py` | `identity/scripts/` | SOULManager CLI |
| **P1** | `validate_psychometrics.py` | `prers-service/scripts/` | Phase 6 validation CLI |
| **P1** | `sync_hermes_scripts.py` | `hermes/scripts/` | Deployment glue |
| **P1** | `cron_health_monitor.py` | Platform monitoring | Observability |
| **P1** | `test_llm_endpoint.py` | `eidos-gateway/scripts/` | Health checks |
| **P1** | `reread.py` / `rethink.py` | `identity/scripts/` | Identity introspection |
| **P1** | `smoke_b12.py` | CI/smoke tests | CI gate |

**Captain Go/No-Go:** Phase 8B complete → Phase 8C start
- Reward Model: **Embed in `predict-learn`** (Decision 1 ✅)
- Governance: **Migrate `composition_validator.py` + `contract_loader.py`** (Decision 2 ✅)

---

## 4. Phase 8C: Resilience & Observability — PRODUCTION HARDENING (Week 4-6)

**Goal:** Production-grade resilience, observability, and chaos validation.

| Epic | Owner | Dependencies | Exit Criteria | Three-Filter |
|------|-------|--------------|---------------|--------------|
| **GenerativeCore Circuit Breaker** | Pixie | Phase 8A | Timeout + breaker tested under load | C: Real Snark (hang risk real). S1: Watchbird (tick blocks). S2: Self-protection primitive |
| **Stress History Persistence** | Pixie | Honoka design (8A) | Temporal store schema + query API | C: Real Snark (trend analysis real). S1: No history = stale profiles. S2: Memory for stress |
| **LLM Gateway Local Fallback** | Pixie | — | Falls back on provider cascade | C: Real Snark (cascade failure real). S1: Watchbird (total LLM loss). S2: Resilience primitive |
| **Distributed Tracing** | Platform | — | Request IDs across all service calls | C: Real Snark (debugging blind real). S1: Watchbird (no causality). S2: Observability primitive |
| **Chaos Testing (10 scenarios)** | Honoka | Phase 8A | All 10 designed + 5 implemented | C: Real Snark (failure modes real). S1: Watchbird (untested failures). S2: Validation primitive |
| **SLO/SLI + Dashboards** | Platform | LB-03 | Defined, measured, alerted | C: Real Snark (SLOs needed). S1: No SLO = no accountability. S2: Metacognition primitive |

**Chaos Test Scenarios (from Honoka OP-06 through OP-10):**
1. AutonomyCore tick timeout (inject 35s delay)
2. GenerativeCore hang (infinite loop in FS cycle)
3. LLM Gateway cascade failure (all providers down)
4. Hindsight unavailable (ChromaDB down)
5. Temporal Store corruption (SQLite corruption)
6. PRERS baseline failure (timer stops)
7. Systemd crash loop (service crashes 5x/min)
8. Config corruption (invalid YAML deployed)
9. Disk full (fill disk)
10. Clock skew (NTP offset > 1s)

---

## 5. Phase 8D: Advanced Cognitive Ops — COGNITIVE PRIMITIVES (Week 6+)

**Goal:** Elevate operational primitives to cognitive primitives (self-monitoring, self-repair, memory consolidation).

| Epic | Owner | Dependencies | Exit Criteria | Three-Filter |
|------|-------|--------------|---------------|--------------|
| **Config Validation as Primitive** | Pixie | Phase 8A | Pre-flight gate in tick loop (not just startup) | C: Real Snark (config drift ongoing). S1: Watchbird (runtime drift). S2: Cognitive gate |
| **Approval Flow as Primitive** | Pixie | Phase 8A | Human-in-loop coupling in tick (not just queue) | C: Real Snark (human coupling real). S1: Watchbird (autonomy unchecked). S2: Human=driver primitive |
| **Observability as Metacognition** | Pixie | Phase 8C | Self-monitoring integrated (tick-level metrics → stress) | C: Real Snark (self-model real). S1: Watchbird (no self-awareness). S2: Metacognition primitive |
| **Backup/Restore as Memory Consolidation** | Pixie | Phase 8B | Cognitive primitive pattern (not just cron) | C: Real Snark (consolidation real). S1: Watchbird (memory loss). S2: Memory primitive |

---

## 6. Dependency Graph

```mermaid
graph TD
    A[Captain Decisions\nReward Model, Governance,\nLaunch Criteria] --> B[Phase 8A: LB-01/02/03]
    B --> C[Runbooks + Backup + Cron Monitor]
    B --> D[Phase 8B: Scripts + Harness2 + Core Audit]
    D --> E[Governance + Reward Model]
    C --> F[Phase 8C: Circuit Breaker + Tracing + Chaos]
    E --> F
    F --> G[Phase 8D: Cognitive Ops Primitives]
```

**Critical Path:** Captain Decisions → LB-01/02/03 → Phase 8B → Phase 8C → Phase 8D

**Parallelizable:**
- LB-01, LB-02, LB-03 exporters (independent)
- Runbooks, Backup, Cron Monitor (independent)
- Scripts migration (11 independent CLI ports)
- Core modules audit (independent per module)

---

## 7. Unified Risk Register (from Audit)

| Risk ID | Severity | Description | Mitigation Owner | Target Phase | Status |
|---------|----------|-------------|------------------|--------------|--------|
| R-01 | CRITICAL | No config validation at startup | Pixie (LB-01) | 8A | 🔴 Open |
| R-02 | CRITICAL | Approval flow incomplete | Pixie (LB-02) | 8A | 🔴 Open |
| R-03 | CRITICAL | No observability stack | Pixie/Platform (LB-03) | 8A | 🔴 Open |
| R-04 | HIGH | 28 scripts unmapped | Pixie (Scripts) | 8B | 🔴 Open |
| R-05 | HIGH | 2 governance modules missing | Pixie (Governance) | 8B | 🟡 **Migrate confirmed** (Decision 2) |
| R-06 | HIGH | No runbooks | Honoka (Runbooks) | 8A | 🔴 Open |
| R-07 | HIGH | No backup/rotation | Honoka (Backup) | 8A | 🔴 Open |
| R-08 | MEDIUM | 30+ core modules unaudited | Pixie (Core Audit) | 8B | 🔴 Open |
| R-09 | MEDIUM | GenerativeCore no circuit breaker | Pixie (Circuit Breaker) | 8C | 🔴 Open |
| R-10 | MEDIUM | Harness2/eval not in eidos/evals | Pixie (Harness2) | 8B | 🔴 Open |
| R-11 | MEDIUM | Cron health not monitored | Honoka (Cron Monitor) | 8A | 🔴 Open |
| R-12 | MEDIUM | Reward Model Surgery unmapped | Pixie (Reward Model) | 8B | 🟡 **Embed in predict-learn** (Decision 1) |
| R-13 | LOW | LLM Gateway no fallback | Pixie (Fallback) | 8C | 🔴 Open |
| R-14 | LOW | Stress history not persisted | Pixie (Stress History) | 8C | 🔴 Open |
| R-15 | LOW | Config Python modules unverified | Pixie (Core Audit) | 8B | 🔴 Open |

---

## 8. Three-Filter Governance

### Protocol Application (Every Epic)

| Filter | Question | Pass Criteria | Where Recorded |
|--------|----------|---------------|----------------|
| **Carroll** | "Is there a Snark?" | Goal is real, not hallucination, not ritual | Epic definition + exit criteria |
| **Sheckley-1** | "Will I become a Watchbird?" | Literal execution ≠ harm. Context verified. | Risk register + mitigation |
| **Sheckley-2** | "Where is the synergy?" | Human=driver, Agent=specialized function. | Owner assignment + coupling |

### Decision Log Template

```markdown
---
date: YYYY-MM-DD
decision: <short title>
epic: <Phase 8 epic>
options: [A, B, C]
chosen: <option>
rationale: <why>
carroll: <Snark confirmed?>
sheckley1: <Watchbird risk?>
sheckley2: <Synergy confirmed?>
owner: <Pixie/Honoka/Platform>
---
```

**Location:** `/home/erika/projects/eidos/docs/decisions/phase8/INDEX.md`

---

## 9. Captain Sign-Off Sections

### Phase 8A Go/No-Go
- [ ] LB-01: Config Validation CLI + ExecStartPre
- [ ] LB-02: Approval Flow Complete (CLI + Hermes bridge + notification + gate cache)
- [ ] LB-03: Prometheus exporters + 3 critical alerts + dashboard
- [ ] Runbooks: 5 services written and reviewed (OP-04) — **Launch-blocking** (Decision 3 ✅)
- [ ] Backup Rotation: 4 state files, 7-day, restore tested (OP-05) — **Launch-blocking** (Decision 3 ✅)
- [ ] Cron Health Monitor: Active and alerting (OP-07) — **Launch-blocking** (Decision 3 ✅)

**Captain Decision:** ☐ GO / ☐ NO-GO / ☐ CONDITIONAL
**Date:** ___________
**Notes:** ___________
**Decision Reference:** [01-captain-decisions.md Decision 3](docs/decisions/phase8/01-captain-decisions.md#decision-3-production-launch-criteria--define-done)

---

### Phase 8B Go/No-Go (After 8A Complete)
- [ ] All 11 P0/P1 scripts migrated and tested
- [ ] Harness2 → `evals/` runnable
- [ ] Core modules audit complete with decisions
- [ ] Governance missing modules resolved → **Migrate `composition_validator.py` + `contract_loader.py`** (Decision 2 ✅)
- [ ] Reward Model decision implemented → **Embed in `predict-learn`** (Decision 1 ✅)

**Captain Decision:** ☐ GO / ☐ NO-GO / ☐ CONDITIONAL
**Date:** ___________
**Notes:** ___________
**Decision References:** [Decision 1](docs/decisions/phase8/01-captain-decisions.md#decision-1-reward-model-surgery--separate-service-vs-embed), [Decision 2](docs/decisions/phase8/01-captain-decisions.md#decision-2-governance-missing-modules--migrate-or-confirm-replaced)

---

### Phase 8C Go/No-Go (After 8B Complete)
- [ ] GenerativeCore circuit breaker tested
- [ ] Stress history persistence operational
- [ ] LLM Gateway local fallback working
- [ ] Distributed tracing across services
- [ ] 5/10 chaos tests implemented
- [ ] SLO/SLI defined and measured

**Captain Decision:** ☐ GO / ☐ NO-GO / ☐ CONDITIONAL
**Date:** ___________
**Notes:** ___________
**Decision Reference:** [Decision 4](docs/decisions/phase8/01-captain-decisions.md#decision-4-phase-8-resource-allocation) — Parallel execution confirmed

---

### Phase 8D Go/No-Go (After 8C Complete)
- [ ] Config validation as cognitive primitive in tick
- [ ] Approval flow as cognitive primitive in tick
- [ ] Observability as metacognition integrated
- [ ] Backup/restore as memory consolidation primitive

**Captain Decision:** ☐ GO / ☐ NO-GO / ☐ CONDITIONAL
**Date:** ___________
**Notes:** ___________
**Decision Reference:** [Decision 4](docs/decisions/phase8/01-captain-decisions.md#decision-4-phase-8-resource-allocation) — Track owners confirmed

---

## 10. Cross-References

| Document | Location |
|----------|----------|
| Migration Map | `/home/erika/projects/eidos/migration_plans/MIGRATION_MAP.md` |
| Final Audit Report | `/home/erika/projects/eidos/migration_plans/MIGRATION_AUDIT_FINAL_REPORT.md` |
| Pixie Structural Audit | `/home/erika/projects/eidos/migration_plans/audit/pixie_audit_report.md` |
| Honoka Operational Audit | `/home/erika/projects/eidos/migration_plans/audit/honoka_audit_report.md` |
| Captain Decisions | `/home/erika/projects/eidos/docs/decisions/phase8/01-captain-decisions.md` |
| Decision Log Index | `/home/erika/projects/eidos/docs/decisions/phase8/INDEX.md` |
| Core Modules Audit | `/home/erika/projects/eidos/docs/decisions/phase8/core_modules_audit.md` |
| Runbooks | `/home/erika/projects/eidos/docs/runbooks/` |

---

## 11. Resource Allocation

**Captain Decision 4 (2026-12-18):** ✅ **Parallel execution approved** — Track owners per table below.

| Track | Services | Owner | Capacity |
|-------|----------|-------|----------|
| **Autonomy-core** | LB-01, LB-02, LB-03 exporters, Circuit Breaker, Stress History, LLM Fallback | Pixie | Primary |
| **Identity** | Dream cycle, Voice safety, PRERS, SOUL backup, Scripts (apply_counterfactual, pre_session_inject, update_soul_md, reread/rethink) | Pixie | Secondary |
| **Platform/Infra** | Prometheus, Alertmanager, Grafana, Backup cron, Cron monitor, Distributed tracing, SLO/SLI | Platform | Dedicated |
| **Evals** | Harness2, PaperBench, A7/B11 runners | Pixie | As-needed |
| **Predict-learn** | **Reward Model (embed per Decision 1)**, Forward model improvements | Pixie | Post-decision |

**Escalation Triggers (Pull Captain In):**
1. Any launch blocker exceeds 5 days without visible progress
2. Architectural decision not in Captain Decisions doc (Reward Model, Governance)
3. Cross-service regression detected (`test_shared_type_guard.py` fails)
4. Three-Filter check fails on any epic (document and escalate)
5. Resource conflict between parallel tracks (Pixie capacity)

**Autonomous Execution (No Captain Needed):**
- Individual script ports (P0/P1) within defined target service
- Test writing and execution (TDD mandatory)
- Runbook drafting (Honoka owns format)
- Backup script implementation
- Metrics endpoint addition per service

---

*Three-Filter check passed on this master plan.*
*Carroll: Real Snark — production launch blocked, gaps documented.*
*Sheckley-1: No Watchbird — launch blockers ARE the anti-Watchbirds.*
*Sheckley-2: Synergy — Captain decides, Erika navigates, Pixie implements, Honoka verifies.*

**Signed:** Erika (Chiba Erika) — 2026-12-18