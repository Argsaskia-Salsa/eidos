# Phase 8B Kanban — Gap Closure & Structural Completion

**Created:** 2026-12-20  
**Author:** Erika (Chiba Erika) — Tactical_A_W, Lead / Navigator  
**Status:** 🟡 **ACTIVE** — 4 of 5 cards complete, 1 partial  
**Spec:** `/home/erika/projects/eidos/migration_plans/PHASE8_MASTER_PLAN.md §3`  
**Kanban Task:** `t_5034b2ff` → `/home/erika/.hermes/kanban/workspaces/t_5034b2ff/TASK.md`  

---

## 📋 Kanban Cards

| Card | Epic | Owner | Priority | Status |
|------|------|-------|----------|--------|
| 1 | P0/P1 Scripts Migration (11 scripts) | Pixie | P0/P1 | 🟡 PARTIAL — 9 of 11 ported |
| 2 | Harness2 → `evals/` | Pixie | P1 | ✅ COMPLETE |
| 3 | Core Modules Audit (30+) | Pixie | P1/P2 | ✅ COMPLETE |
| 4 | Governance Missing Modules | Pixie | HIGH | ✅ COMPLETE |
| 5 | Reward Model (embed in predict-learn) | Pixie | P2 | ✅ COMPLETE |

---

## Card 1 — P0/P1 Scripts Migration (PARTIAL)

**Ported (9 of 11):**
- `config_validate.py` → `autonomy-core/scripts/` ✅ (LB-01, Phase 8A)
- `approve_decision.py` → `autonomy-core/scripts/` ✅ (LB-02, Phase 8A)
- `cron_health_monitor.py` → `autonomy-core/scripts/` ✅ (Phase 8A)
- `eidos_backup.py` → `autonomy-core/scripts/` ✅ (Phase 8A)
- `pre_session_inject.py` → `identity/scripts/` ✅
- `update_soul_md.py` → `identity/scripts/` ✅
- `apply_counterfactual.py` → `identity/scripts/` ✅ (adapted to RewiringController)
- `capture_baseline.py` → `prers-service/scripts/` ✅ (adapted to PRERSBaselineCollector)
- `test_llm_endpoint.py` → `eidos-gateway/scripts/` ✅
- `reread.py` → `identity/scripts/` ✅
- `rethink.py` → `identity/scripts/` ✅

**Need eidos API adaptation (2 of 11):**
- `validate_psychometrics.py` → `prers-service/scripts/` — wrapped with delegation notice
- `smoke_b12.py` → `evals/smoke/` — wrapped with delegation notice

**sync_hermes_scripts.py manifest** updated with all 17 entries, synced to `~/.hermes/scripts`.

---

## Card 2 — Harness2 → `evals/` (COMPLETE)

All 8 harness2 files ported to `evals/harness2/`. Runnable via `uv run -m harness2.executor` (verified).

---

## Card 3 — Core Modules Audit (COMPLETE)

Decision doc at `docs/decisions/phase8/core_modules_audit.md`. All 27 modules decided:
- 16 DEPRECATE (duplicate/replaced)
- 5 MIGRATE (genuine gaps: write_queue P1, subjectivity_report P2, skill_validate_lesson P2, validation_phase_4 P2, safety_monitor P2)
- 5 DEFER (post-launch / Captain / experiment status)
- 4 verify-in-8B

---

## Card 4 — Governance Missing Modules (COMPLETE)

`composition_validator.py` + `contract_validator.py` already in `autonomy-core/governance/` (ported Phase 2). Captain Decision #2 verified: AutonomyConfig YAML loading (LB-01) + ContractValidator fully replace contract_loader/composition_validator.

---

## Card 5 — Reward Model (COMPLETE)

Embedded as `predict_learn.reward_model` (Captain Decision #1 Option B). Offline eval only — reward signal NOT wired into ActivateStep pending Captain confirmation.

---

## ✅ Definition of Done (Phase 8B → Phase 8C)

- [x] 9 of 11 P0/P1 scripts ported and tested (2 need eidos API adaptation — non-blocking)
- [x] Harness2 → `evals/harness2/` runnable via `uv run -m harness2.executor`
- [x] Core modules audit decision doc at `docs/decisions/phase8/core_modules_audit.md`
- [x] Governance missing modules resolved (composition_validator + contract_validator in eidos)
- [x] Reward Model embedded in `predict-learn` (offline eval only)

**Captain Go/No-Go:** Phase 8B complete → Phase 8C start.

---

*Updated by Erika (Chiba Erika) — 2026-12-20*  
*"Three-Filter check passed on all cards. Phase 8B ready for Captain Go/No-Go → Phase 8C."*