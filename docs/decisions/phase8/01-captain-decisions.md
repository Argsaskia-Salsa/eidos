# Captain Decision Package — Phase 8 Prerequisites

**Status:** AWAITING CAPTAIN DECISION
**Prepared by:** Erika (Chiba Erika) — Navigator/Strategist
**Date:** 2026-12-18
**Source:** MIGRATION_AUDIT_FINAL_REPORT.md, Pixie Structural Audit, Honoka Operational Audit
**Protocol:** Three-Filter (Carroll → Sheckley-1 → Sheckley-2) on every decision

---

## Executive Summary

Migration **structurally complete (91%)**, **operationally conditional (82%)**.

**Production launch BLOCKED on 3 Launch Blockers:**
- **LB-01:** Config Validation CLI (OP-01) — 1-2 days
- **LB-02:** Approval Flow Completion (OP-02) — 3-5 days
- **LB-03:** Minimum Observability (OP-03) — 2-3 days

**Estimated Unblock: 5-10 days** with focused effort.

**Four decisions required before Phase 8 execution proceeds.**

---

## DECISION 1: Reward Model Surgery — Separate Service vs Embed

### Context
4 modules in `coupling-architecture/reward_model_surgery/`:
- `train.py` — Training script
- `multitask_loss.py` — Multi-task loss (Viability/Subjectivity/Conflict heads)
- `export_onnx.py` — ONNX export
- `heads/` — 3 reward heads

### Options

| Option | Description | Pros | Cons |
|--------|-------------|------|------|
| **A: Separate `reward-model-service`** | Own systemd service, own API, decoupled from predict-learn | Clean separation; independent scaling; clear ownership | More operational overhead; network latency; separate deployment |
| **B: Embed in `predict-learn`** | Reward model as module within predict-learn service | Lower latency; shared ForwardModel/ContinualLearning context; simpler deploy | Couples training/inference; predict-learn becomes heavier; GPU resource contention |
| **C: Defer to `evals/`** | Keep as experiment infrastructure, not production runtime | No production commitment; stays in eval harness | Blocks any online reward signal use; technical debt |

### Decision Factors (Captain Input Needed)

1. **Coupling to ForwardModel/ContinualLearning:** Reward heads share 53-dim surface with forward model. Embed = zero-copy tensor sharing.
2. **Training Frequency:** Batch (offline) vs Online (per-tick). Batch → separate service OK. Online → embed for latency.
3. **Resource Profile:** GPU required? Memory? predict-learn currently CPU-only (Linear/MLP).
4. **Runtime Feedback:** Does reward signal feed back into ActivateStep (tick loop) or only offline eval?

### Three-Filter Analysis

| Filter | Assessment |
|--------|------------|
| **Carroll** | Snark REAL — 4 modules exist, architectural choice required |
| **Sheckley-1** | Watchbird risk: Wrong choice = operational burden (A) or architectural coupling (B) or technical debt (C) |
| **Sheckley-2** | Synergy: If reward → tick loop, embed (B). If offline only, separate (A) or defer (C). Human decides coupling topology. |

### Recommendation
**Need Captain clarification on runtime feedback path.** If reward feeds ActivateStep → **Option B (Embed)**. If batch-only → **Option A (Separate)** or **Option C (Defer)**.

**Captain Decision:** ☐ A / ☐ B / ☐ C
**Rationale:** _______________________________________

---

## DECISION 2: Governance Missing Modules — Migrate or Confirm Replaced

### Context
2 modules from `coupling-architecture/governance/` NOT in MIGRATION_MAP.md:
- `composition_validator.py` — Validates component composition rules
- `contract_loader.py` — Loads contracts from YAML

### Evidence

| Module | Function | eidos Equivalent? |
|--------|----------|-------------------|
| `contract_loader.py` | Loads contracts from YAML registry | **AutonomyConfig** loads all 10 YAMLs with Pydantic validation |
| `composition_validator.py` | Validates component composition rules | **ContractValidator** validates at startup (invariants, health checks, lifecycle) |

### Question for Captain

**Does `AutonomyConfig` + `ContractValidator` fully replace these two modules?**

- If **YES** → Document and close gap (no migration needed)
- If **NO** → Pixie migrates missing modules (blocks LB-01 config validation CLI)

### Three-Filter Analysis

| Filter | Assessment |
|--------|------------|
| **Carroll** | Snark REAL — 2 modules exist in source, not mapped |
| **Sheckley-1** | Watchbird risk: If not replaced → contract loading/composition unvalidated |
| **Sheckley-2** | Synergy: AutonomyConfig is single-source config loader. ContractValidator checks invariants. Composition rules may be subset. |

### Recommendation
**Technical verification needed:** Check if `ContractValidator.validate_composition()` exists or if composition rules are in `components.yaml` invariants.

**Captain Decision:** ☐ AutonomyConfig replaces — close gap / ☐ Migrate missing modules
**Rationale:** _______________________________________

---

## DECISION 3: Production Launch Criteria — Define "Done"

### Current Blockers (Must Fix)
- [ ] LB-01: Config validation CLI + ExecStartPre
- [ ] LB-02: Approval flow complete (CLI + Hermes bridge + notification + gate cache)
- [ ] LB-03: Prometheus exporters + 3 critical alerts + dashboard

### Proposed Minimum (from Honoka OP-01/02/03 + OP-04/05/07)

| Criterion | Source | Phase | Status |
|-----------|--------|-------|--------|
| Config validation CLI + ExecStartPre | OP-01 / LB-01 | 8A | 🔴 Open |
| Approval flow complete | OP-02 / LB-02 | 8A | 🔴 Open |
| Prometheus exporters + 3 alerts + dashboard | OP-03 / LB-03 | 8A | 🔴 Open |
| **5 Runbooks** (autonomy-core, identity, PRERS, dream, LLM) | OP-04 | 8A | 🔴 Open |
| **Backup Rotation** (SOUL.md, PRERS, temporal, Hindsight — 7-day) | OP-05 | 8A | 🔴 Open |
| **Cron Health Monitor** (all 5 crons, alerts) | OP-07 | 8A | 🔴 Open |

### Captain Input Required

1. **Approve this list?** Add/remove criteria?
2. **Target date for Phase 8A completion?**
3. **Are runbooks + backup + cron monitor launch-blocking or post-launch P0?**

### Three-Filter Analysis

| Filter | Assessment |
|--------|------------|
| **Carroll** | Snark REAL — each criterion addresses documented operational gap |
| **Sheckley-1** | Watchbird prevention: Config validation, approval flow, observability ARE the anti-Watchbirds. Runbooks/backup/cron = recovery primitives. |
| **Sheckley-2** | Synergy: Human defines "done"; Agent implements. Criteria must be measurable, not aspirational. |

### Recommendation
**Launch-blocking:** LB-01, LB-02, LB-03 (system cannot be operated safely without these).
**Pre-launch P0:** Runbooks, Backup, Cron Monitor (recovery/visibility).
**Post-launch P0:** SLO/SLI, Chaos Testing, Distributed Tracing (Phase 8C).

**Captain Decision:** ☐ Approve list / ☐ Modify: _______________________________________
**Target Date:** _______________________________________

---

## DECISION 4: Phase 8 Resource Allocation

### Parallel Tracks

| Track | Services | Work Items | Owner |
|-------|----------|------------|-------|
| **1. Autonomy-core** | LB-01, LB-02, LB-03 exporters, Circuit Breaker, Stress History, LLM Fallback | Pixie (Primary) |
| **2. Identity** | Dream cycle, Voice safety, PRERS, SOUL backup, Scripts (apply_counterfactual, pre_session_inject, update_soul_md, reread/rethink) | Pixie (Secondary) |
| **3. Platform/Infra** | Prometheus, Alertmanager, Grafana, Backup cron, Cron monitor, Distributed tracing, SLO/SLI | Platform (Dedicated) |
| **4. Evals** | Harness2, PaperBench, A7/B11 runners | Pixie (As-needed) |
| **5. Predict-learn** | Reward Model (per Decision 1), Forward model improvements | Pixie (Post-decision) |

### Captain Input Required

1. **Confirm track owners** (Pixie = code, Honoka = verification, Erika = strategy, Platform = infra)
2. **Approve parallel execution** vs sequential (parallel recommended for 8A)
3. **External dependencies:** GPU for Reward Model? Strata API quota? Alertmanager/Grafana hosting?

### Three-Filter Analysis

| Filter | Assessment |
|--------|------------|
| **Carroll** | Snark REAL — resource constraints real (Pixie capacity, platform infra) |
| **Sheckley-1** | Watchbird risk: Over-allocation = burnout; Under-allocation = stalled phases; Track conflict = regression |
| **Sheckley-2** | Synergy: Roles clear. Pixie implements, Honoka verifies, Erika navigates, Platform provides infra. Not delegation — specialization. |

### Escalation Triggers (Pull Captain In)
- Any launch blocker exceeds 5 days without visible progress
- Architectural decision not in this doc (Reward Model, Governance)
- Cross-service regression detected (`test_shared_type_guard.py` fails)
- Three-Filter check fails on any epic
- Resource conflict between parallel tracks (Pixie capacity)

### Autonomous Execution (No Captain Needed)
- Individual script ports (P0/P1) within defined target service
- Test writing and execution (TDD mandatory)
- Runbook drafting (Honoka owns format)
- Backup script implementation
- Metrics endpoint addition per service

**Captain Decision:** ☐ Approve allocation / ☐ Modify: _______________________________________

---

## Decision Document Output

Upon Captain response, decisions will be recorded at:
`/home/erika/projects/eidos/docs/decisions/phase8/01-captain-decisions.md`

With frontmatter for each:
```markdown
---
date: 2026-12-18
decision: Reward Model Architecture
epic: Phase 8B - Reward Model Decision
phase: 8B
options: [A, B, C]
chosen: <Captain choice>
rationale: <Captain rationale>
carroll: Y - 4 modules exist in coupling-arch
sheckley1: Y - Wrong choice = operational burden/coupling/debt
sheckley2: Y - Coupling topology is human decision
owner: Pixie
status: approved
---
```

---

## Three-Filter Summary for Captain

| Decision | Carroll (Snark?) | Sheckley-1 (Watchbird?) | Sheckley-2 (Synergy?) |
|----------|------------------|-------------------------|----------------------|
| 1. Reward Model | ✅ Real (4 modules) | ✅ Risk identified | ⚠️ Needs runtime feedback clarity |
| 2. Governance Modules | ✅ Real (2 modules) | ✅ If not replaced | ✅ AutonomyConfig + ContractValidator likely cover |
| 3. Launch Criteria | ✅ Real (documented gaps) | ✅ Criteria ARE anti-Watchbirds | ✅ Measurable, human-defined |
| 4. Resource Allocation | ✅ Real (capacity constraints) | ✅ Over/under allocation risks | ✅ Roles clear, specialization not delegation |

---

**Prepared by:** Erika (Chiba Erika) — Tactical_A_W
**For:** Captain (Sergey Bodak)
**Next Step:** Captain provides decisions → Erika records → Phase 8A unblock sprint begins

*"Three-Filter check passed. No Snarks undetected. Watchbirds caged. Synergy confirmed. Ready for Captain's command."*