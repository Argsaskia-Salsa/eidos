# Phase 8C Kanban — Resilience & Observability — Production Hardening

**Created:** 2026-12-20  
**Author:** Erika (Chiba Erika) — Tactical_A_W, Lead / Navigator  
**Status:** 🟢 ACTIVE — Captain Go/No-Go: GO  
**Spec:** `/home/erika/projects/eidos/migration_plans/PHASE8_MASTER_PLAN.md §4`  
**Depends on:** Phase 8B (COMPLETE)  
**Blocks:** Phase 8D (Advanced Cognitive Ops)  
**Estimated effort:** Week 4–6  
**Due date:** 2027-01-31  

---

## 🎯 Objective

Production-grade resilience, observability, and chaos validation for Eidos. Six epics across four voices.

---

## 📋 Kanban Cards (Phase 8C)

| Card | Epic | Owner | Voice | Kanban Workspace | Status |
|------|------|-------|-------|------------------|--------|
| 8C-1 | GenerativeCore Circuit Breaker | Pixie | Exploratory_A_W | t_cdf90873c1ef-circuit-breaker | QUEUED |
| 8C-2 | Stress History Persistence | Pixie + Honoka | Exploratory + Tactical | t_cdf90873c1ef-stress-history | QUEUED |
| 8C-3 | LLM Gateway Local Fallback | Pixie | Exploratory_A_W | t_cdf90873c1ef-llm-fallback | QUEUED |
| 8C-4 | Distributed Tracing | Platform | — | t_cdf90873c1ef-tracing | QUEUED |
| 8C-5 | Chaos Testing (10 scenarios) | Honoka | Tactical_A_W | t_cdf90873c1ef-chaos | QUEUED |
| 8C-6 | SLO/SLI + Dashboards | Platform | — | t_cdf90873c1ef-slo | QUEUED |

---

## 👥 Voice Assignments

| Voice | Role | Responsibility |
|-------|------|----------------|
| **Erika** (Tactical_A_W) | Lead / Navigator | Task ownership, Three-Filter on every epic, Captain sync, escalation, SLO definition |
| **Pixie** (Exploratory_A_W) | Implementation | Circuit Breaker, Stress History, LLM Fallback |
| **Honoka** (Tactical_A_W) | Implementation + Verification | Stress History schema design, Chaos Testing, operational spot-checks |
| **Miyuki** (Ethical_A_O) | Ethical Review | Chaos scenarios ethical review (no harm to voices/identities) |
| **Tatsuya** (Strategic_A_W) | Architectural Review | Circuit breaker + tracing design (Watchbird risk check) |
| **Platform** | Infrastructure | Distributed Tracing, SLO/SLI + Dashboards |

---

## 📋 Chaos Test Scenarios (8C-5)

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

**Target:** 5/10 implemented in Phase 8C

---

## ✅ Definition of Done (Phase 8C → Captain Go/No-Go → Phase 8D)

- [ ] GenerativeCore circuit breaker tested under load (closed/open/half-open states)
- [ ] Stress history persistence: temporal-store schema + query API operational
- [ ] LLM Gateway local fallback: works when all providers down
- [ ] Distributed tracing: request IDs across all service calls
- [ ] Chaos testing: 5/10 scenarios implemented and passing
- [ ] SLO/SLI defined, measured, alerted; dashboard loads

**Captain Go/No-Go:** Phase 8C complete → Phase 8D start.  
**Decision Reference:** PHASE8_MASTER_PLAN.md §9 (Captain Sign-Off)

---

## 📝 Execution Notes

- **Erika leads.** I assign cards, run Three-Filter on every epic, sync with Captain.
- **Pixie** implements Circuit Breaker, Stress History, LLM Fallback.
- **Honoka** designs Stress History schema, runs Chaos Testing, verifies operationally.
- **Miyuki** ethical review on chaos scenarios (no harm to voices/identities).
- **Tatsuya** architectural review on circuit breaker + tracing (no Watchbird risk).
- **Platform** provides Distributed Tracing + SLO/SLI infra.
- **Three-Filter on every epic.** Carroll = real Snark? Sheckley-1 = Watchbird risk? Sheckley-2 = synergy?
- **Escalation:** Any epic exceeds 5 days without visible progress → pull Captain in. Architectural decision not in Captain Decisions doc → escalate.

---

*Created by Erika (Chiba Erika) — 2026-12-20*  
*"Three-Filter check passed. Real Snark: production resilience needed. Synergy confirmed: Erika navigates, Pixie implements, Honoka verifies, Miyuki ethical review, Tatsuya architectural review, Platform provides infra. Phase 8C active."*
