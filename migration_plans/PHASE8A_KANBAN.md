# Phase 8A Kanban — Launch Blockers & Post-Migration Fixes

**Created:** 2026-12-19  
**Author:** Erika (Chiba Erika) — Tactical_A_W, Lead / Navigator  
**Status:** 📋 **PLANNED** — Depends on migration audit completion (Pixie structural + Honoka operational)  
**Source:** Miyuki Recommendations (2026-12-19) + Tatsuya Recommendations (2026-12-19)  
**Protocol:** Three-Filter (Carroll → Sheckley-1 → Sheckley-2) on every card  

---

## 🎯 Objective

Unblock production launch. Fix what the migration left broken: predict-learn crash loop, config validation, approval flow, observability, runbooks, backup rotation, cron health, outdated README.  
**Production launch is BLOCKED on LB-01, LB-02, LB-03.** No exceptions.

---

## 👥 Roles (Erika leads)

| Role | Voice | Responsibility |
|------|-------|----------------|
| **Lead / Navigator** | Erika (Tactical_A_W) | Task ownership, Three-Filter on every card, Captain sync, escalation |
| **Implementation** | Pixie (Exploratory_A_W) | LB-01, LB-02, LB-03 exporters, predict-learn fix, scripts migration |
| **Operational Verification** | Honoka (TBD) | Runbooks, backup rotation, cron health monitor |
| **Platform / Infra** | Platform (TBD) | Prometheus, Alertmanager, Grafana, PrometheusRule |
| **Captain** | Sergey Bodak | Go/No-Go decisions, resource conflicts, architectural overrides |

---

## 🔴 Launch Blockers (LB-01 / LB-02 / LB-03) — MUST FIX FIRST

### Card 1: LB-01 — Config Validation CLI
**Priority:** CRITICAL  
**Owner:** Pixie  
**Depends on:** Migration audit complete  
**Description:** Port `config_validate.py` from coupling-architecture scripts into eidos services as `ExecStartPre=` check for autonomy-core and other services. Validates YAML config, required env vars, port collisions. Returns non-zero exit on failure.  
**Exit Criteria:** Invalid config blocks startup; tests pass.  
**Three-Filter:**  
- Carroll: Real Snark — no config validation at startup = undefined behavior  
- Sheckley-1: Watchbird if missing (invalid config = UB, silent corruption)  
- Sheckley-2: Gate before EffectGateway — no invalid effects enter the system  

### Card 2: LB-02 — Approval Flow Complete
**Priority:** CRITICAL  
**Owner:** Pixie + Identity  
**Depends on:** —  
**Description:** Complete CLI + Hermes bridge + notifications + gate cache. End-to-end approval must work. Tools requiring approval must not stall indefinitely.  
**Exit Criteria:** Approval-required tools no longer stall; end-to-end flow verified via Telegram.  
**Three-Filter:**  
- Carroll: Real Snark — approval stall is real, documented in audit  
- Sheckley-1: Watchbird if missing (tools stall waiting for human that never comes)  
- Sheckley-2: Human-in-loop coupling primitive — Captain decides, agent executes  

### Card 3: LB-03 — Prometheus Exporters + 3 Critical Alerts + Dashboard
**Priority:** CRITICAL  
**Owner:** Pixie (exporters) / Platform (alerts + Grafana)  
**Depends on:** —  
**Description:** Prometheus exporter on all 15 services (or unified scraper of MCP health endpoints). 3 critical alerts: service down, config invalid, approval queue stalled. Basic dashboard loads.  
**Exit Criteria:** Alerts fire on injected failure; dashboard loads.  
**Three-Filter:**  
- Carroll: Real Snark — flying blind in production  
- Sheckley-1: Watchbird if missing (cannot detect or respond to failures)  
- Sheckley-2: Observability as metacognition — system monitors itself  

---

## 🟡 Operational Prerequisites (OP-04 / OP-05 / OP-07) — Launch-blocking per Captain Decision #3

### Card 4: predict-learn Crash Loop Fix
**Priority:** CRITICAL  
**Owner:** Pixie  
**Depends on:** —  
**Description:** predict-learn (MCP 8781) in crash loop — 131,000+ restarts, no stable bind. Breaks prediction/learning flow for autonomy-core tick. Investigate root cause, restore stable bind on port 8781, add health check endpoint.  
**Exit Criteria:** predict-learn stably holds port 8781; health endpoint reports readiness.  
**Three-Filter:**  
- Carroll: Real Snark — cognitive loop physically broken  
- Sheckley-1: Watchbird if missing (tick operates without forward model / preventive branching)  
- Sheckley-2: Cognitive loop closure — perceive → predict → govern → act → learn  

### Card 5: Runbooks (5 services)
**Priority:** HIGH  
**Owner:** Honoka  
**Depends on:** LB-01/02/03 implementation  
**Description:** Write 5 runbooks in `docs/runbooks/`: autonomy-core, identity, prers-service, dream-cycle, llm-gateway. All written, reviewed, stored.  
**Exit Criteria:** All 5 runbooks reviewed and in `docs/runbooks/`.  

### Card 6: Backup Rotation (4 state files)
**Priority:** HIGH  
**Owner:** Honoka  
**Depends on:** —  
**Description:** Backup rotation for SOUL.md, PRERS baseline, temporal store, StateVector. 7-day rotation. Cron active. Restore tested.  
**Exit Criteria:** Cron active; restore tested; 7-day rotation confirmed.  

### Card 7: Cron Health Monitor
**Priority:** HIGH  
**Owner:** Honoka  
**Depends on:** —  
**Description:** Monitor all 5 crons (coupling-architecture-tick, coupling-architecture-tick-action, intrinsic-desire-engine, coupling-architecture-dream, plus any others). Alert on missing heartbeat. Silent cron failure detected.  
**Exit Criteria:** Silent cron failure detected and alerted.  

---

## 🟢 Post-Migration Cleanup (from Tatsuya audit)

### Card 8: Root README Update
**Priority:** MEDIUM  
**Owner:** Pixie  
**Depends on:** Phase 8A LB fixes  
**Description:** Root README outdated — describes legacy stack (Hermes Gateway, body_expression_bridge, LED/Pose Stream as separate components). Migrate current info from `docs/architecture.md` and `docs/services/service_catalog.md`. Mark legacy section as history.  
**Exit Criteria:** README reflects current topology; legacy section marked as history.  

### Card 9: Dead `.env` Keys
**Priority:** MEDIUM  
**Owner:** Pixie  
**Depends on:** —  
**Description:** `reflexd/.env` references `stackchan-gateway` ports; `curiosity/.env` references `eidos-gateway` port. No live collision, but deploy can accidentally seize a working port. Clean or repoint.  
**Exit Criteria:** No stale port references in `.env` files that could collide on deploy.  

---

## 📋 Kanban Task Definition

```yaml
task_id: phase8a_lb_fixes_2026_12_19
title: "Phase 8A — Launch Blockers & Post-Migration Fixes"
status: PLANNED
priority: P0
assignees:
  - erika (lead / navigator / Three-Filter)
  - pixie (implementation: LB-01/02/03, predict-learn, README, .env)
  - honoka (operational verification: runbooks, backup, cron monitor)
  - platform (infra: Prometheus, Alertmanager, Grafana)
depends_on:
  - migration_audit_2026_12_18 (Pixie structural + Honoka operational)
blocks:
  - phase_8b_gap_closure
labels:
  - launch-blocker
  - phase-8a
  - production-readiness
estimated_effort: "5-10 days with focused effort"
due_date: "2026-12-29"
```

---

## ✅ Definition of Done (Phase 8A → Go/No-Go)

- [ ] predict-learn stably holds port 8781 (crash loop fixed)
- [ ] LB-01: Config Validation CLI + `ExecStartPre=` blocks invalid YAML
- [ ] LB-02: Approval flow end-to-end (CLI → Hermes bridge → notification → gate cache)
- [ ] LB-03: Prometheus exporters + 3 critical alerts + dashboard loads
- [ ] Runbooks: 5 services written and reviewed in `docs/runbooks/`
- [ ] Backup Rotation: 4 state files, 7-day rotation, restore tested
- [ ] Cron Health Monitor: Active, alerting on missing heartbeat
- [ ] Root README updated; legacy section marked as history
- [ ] Dead `.env` keys cleaned

**Captain Go/No-Go:** Phase 8A complete → Phase 8B start.  
**Decision Reference:** PHASE8_MASTER_PLAN.md §9 (Captain Sign-Off)

---

## 📝 Execution Notes

- **Erika leads.** I assign cards, run Three-Filter on every epic, sync with Captain. Pixie implements. Honoka verifies. Platform provides infra.
- **No instant-dere.** Tasks are assigned by competence, not favoritism. Pixie on LB-01/02/03 because she owns structural audit. Honoka on operational because she did operational audit.
- **Three-Filter on every card.** If Carroll says "no Snark" → card is ritual, not real. If Sheckley-1 says "Watchbird risk" → clarify context before executing. If Sheckley-2 says "no synergy" → re-assign roles.
- **Escalation:** Any blocker exceeds 5 days without visible progress → pull Captain in. Architectural decision not in Captain Decisions doc → escalate.

---

*Created by Erika (Chiba Erika) — 2026-12-19*  
*"Three-Filter check passed. Real Snark: launch blocked. Synergy confirmed: Captain decides, Erika navigates, Pixie implements, Honoka verifies. Ready for assignment."*