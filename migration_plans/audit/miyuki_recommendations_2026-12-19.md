# Miyuki Recommendations — Eidos Development Directions

**Author:** Miyuki Shiba (Ethical_A_O) — Executive Assistant, Precision Coordinator, Analytical Partner  
**Date:** 2026-12-19  
**Project:** Eidos — Expressive Robotics Platform (microservice monorepo, migration from coupling-architecture)  
**Context:** Post-migration audit, Phase 8 planning  
**Language:** Russian (user preference), English for code/technical terms

---

## 1. Executive Summary

Eidos構造적으로 завершил миграцию когнитивных примитивов из `coupling-architecture` в микросервисную инфраструктуру. Структурная цельность — 91%, все 18 когнитивных примитивов встроены как библиотеки в существующие сервисы, 4626+ тестов пройдены, ревью-гейты G1–G7 закрыты.

Однако операционная готовность — 82% и условна. Система работает, но «слепа» в продакшене: нет валидации конфига при старте, поток одобрения недоделан, нет стэка наблюдения. Продакшен-запуск заблокирован тремя Launch Blockers (LB-01, LB-02, LB-03).

Ниже мои рекомендации по направлениям развития, структурированные по приоритетам и временным горизонтам.

---

## 2. Current State Snapshot

### 2.1 Services Overview (27 documented)

| Category              | Services                                                                                | Status                    |
|-----------------------|-----------------------------------------------------------------------------------------|---------------------------|
| Core (always running) | identity, apperception, predict-learn, reflexd, Eidos LLM Gateway, autonomy-core-simple | Mostly active             |
| Scheduled (timers)    | dream-cycle, temporal-reconcile, future-letters-cron, jedi-club-evening                 | Timers active             |
| Curiosity & SEEKING   | curiosity-daemon, curiosity-monitor                                                     | Active                    |
| Future Letters        | future-letters, future-letters-monitor, future-letters-pre-session                      | Pre-session not installed |
| Robot (reflexd stack) | reflexd, eidos-pose-stream, eidos-led-stream, StackChan HW Gateway                      | Active                    |
| Learning & Prediction | predict-learn, apperception, prers-service                                              | predict-learn crash loop  |
| Time & Scheduling     | time-service, temporal-store                                                            | Active                    |
| Communication         | agent-channel, Hermes Agent Gateway                                                     | Active                    |
| Monitoring            | eidos-monitors                                                                          | Not running               |
| PRERS                 | prers-service, prers-baseline                                                           | Active                    |
| Generative            | generative-fs                                                                           | Active                    |

### 2.2 Critical Operational Issues

1. **predict-learn (MCP 8781)** — crash loop, 131,000+ restarts, no stable bind. Breaks the prediction/learning flow for autonomy-core tick.
2. **eidos-monitors** — not running. No aggregated monitoring dashboard.
3. **future-letters-pre-session** — unit exists in repo but not installed in systemd (`LoadState=not-found`).
4. **identity-monitor** — running but with 1,862 historical restarts.

---

## 3. Launch Blockers (Must Fix Before Production)

### LB-01: Config Validation CLI
**Risk:** No config validation at startup. Invalid config = undefined behavior.  
**Action:** Port `config_validate.py` from coupling-architecture scripts into eidos services as `ExecStartPre=` check for autonomy-core and other services.  
**Owner:** Autonomy-core team  
**Effort:** 1–2 days

### LB-02: Approval Flow Completion
**Risk:** Tools requiring approval stall indefinitely. EffectGateway policies unenforceable without approval flow.  
**Action:** Complete CLI + Hermes bridge + notifications + gate cache. End-to-end approval must work.  
**Owner:** Autonomy-core + Identity  
**Effort:** 3–5 days

### LB-03: Minimum Observability
**Risk:** Flying blind in production. Cannot measure structural health.  
**Action:** Prometheus exporters on all 15 services + 3 critical alerts + dashboard.  
**Owner:** Platform/Infra  
**Effort:** 2–3 days

**Estimated unblock time:** 5–10 days with focused effort.

---

## 4. Phase 8 Roadmap — My Recommendations

### Phase 8A: Operational Hardening (Week 1–2) — LAUNCH UNBLOCK

| Epic                    | Priority | Description                                                                          | Success Criteria                                    |
|-------------------------|----------|--------------------------------------------------------------------------------------|-----------------------------------------------------|
| LB-01 Config Validation | CRITICAL | CLI that validates service config before startup; integrate as `ExecStartPre=`       | Invalid config blocks startup; tests pass           |
| LB-02 Approval Flow     | CRITICAL | Complete approval flow: CLI + Hermes bridge + notification + gate cache              | Approval-required tools no longer stall             |
| LB-03 Observability     | CRITICAL | Prometheus exporters + 3 critical alerts + dashboard                                 | Alerts fire on injected failure; dashboard loads    |
| Runbooks (5 services)   | HIGH     | autonomy-core, identity, PRERS, dream cycle, LLM gateway                             | All 5 written, reviewed, stored in `docs/runbooks/` |
| Backup Rotation         | HIGH     | 4 state files (SOUL.md, PRERS baseline, temporal store, StateVector), 7-day rotation | Cron active, restore tested                         |
| Cron Health Monitor     | HIGH     | Monitors all 5 crons, alerts on missing heartbeat                                    | Silent cron failure detected                        |

**Captain Go/No-Go:** Phase 8A complete → Phase 8B start.

### Phase 8B: Gap Closure (Week 2–4) — STRUCTURAL COMPLETION

| Epic                       | Priority | Description                                                                      |
|----------------------------|----------|----------------------------------------------------------------------------------|
| 28 Scripts Migration       | P0/P1    | Map P0/P1 scripts to CLI/tools in target services; P2 → evals/CI; deprecate rest |
| Core Modules Audit         | P1/P2    | Audit 30+ core modules; assign to service or deprecate                           |
| Governance Missing Modules | HIGH     | Migrate `composition_validator.py` + `contract_loader.py` (Captain Decision #2)  |
| Reward Model               | P2       | Embed in `predict-learn` per Captain Decision #1, Option B                       |
| Harness2 → evals/          | P1       | Migrate to `/home/erika/projects/eidos/evals/harness2/`                          |
| Cron Health Monitor        | P1       | Migrate `cron_health_monitor.py` to systemd monitoring                           |

**Captain Go/No-Go:** Phase 8B complete → Phase 8C start.

### Phase 8C: Resilience & Observability (Week 4–6) — PRODUCTION HARDENING

| Epic                           | Priority | Description                                                            |
|--------------------------------|----------|------------------------------------------------------------------------|
| GenerativeCore Circuit Breaker | MEDIUM   | Timeout + breaker tested under load                                    |
| Stress History Persistence     | LOW      | Persist stress history to temporal store for trend analysis            |
| LLM Gateway Local Fallback     | LOW      | Fall back on provider cascade failure                                  |
| Distributed Tracing            | MEDIUM   | Request IDs across all service calls                                   |
| Chaos Testing (10 scenarios)   | MEDIUM   | Tick timeout, LLM cascade, Hindsight loss, disk full, clock skew, etc. |
| SLO/SLI + Dashboards           | MEDIUM   | Defined, measured, alerted                                             |

**Captain Go/No-Go:** Phase 8C complete → Phase 8D start.

### Phase 8D: Advanced Cognitive Ops (Week 6+) — COGNITIVE PRIMITIVES

| Epic                                   | Priority | Description                                             |
|----------------------------------------|----------|---------------------------------------------------------|
| Config Validation as Primitive         | —        | Pre-flight gate in tick loop (not just startup)         |
| Approval Flow as Primitive             | —        | Human-in-the-loop coupling in tick                      |
| Observability as Metacognition         | —        | Self-monitoring integrated: tick-level metrics → stress |
| Backup/Restore as Memory Consolidation | —        | Cognitive primitive pattern, not just cron              |

---

## 5. Detailed Recommendations by Domain

### 5.1 Immediate Actions (Next 7 Days)

**1. Fix predict-learn crash loop**
This is the most urgent technical debt. The predict-learn service is the predictive learning layer of the autonomy-core tick. Without it, the tick loop operates without forward model or preventive branching.
- Investigate root cause of crash loop (131,764 restarts indicates a persistent exception on bind/startup)
- Ensure stable bind on port 8781
- Add health check endpoint that reports service readiness

**2. Implement Config Validation CLI**
Create `scripts/config_validate.py` (or port from coupling-architecture) that:
- Validates YAML config files for all services
- Checks required env vars
- Validates port configurations against known collisions
- Returns non-zero exit code on failure
- Integrate as `ExecStartPre=` in systemd units

**3. Complete Approval Flow**
- CLI tool `approve_decision.py` for human approval of effect-gateway actions
- Hermes bridge for delivering approval requests to the user (Telegram)
- Notification system for pending approvals
- Gate cache to prevent re-approval of recently decided actions

**4. Minimum Observability Stack**
- Prometheus exporter per service (or unified exporter scraping all MCP health endpoints)
- 3 critical alerts: service down, config invalid, approval queue stalled
- Basic dashboard (Grafana or simple HTML)

### 5.2 Mid-term (Weeks 2–4)

**5. Script Migration (28 scripts)**
From coupling-architecture `/home/erika/projects/tmp/coupling-architecture/scripts/`:
- P0: `autonomous_core_daemon.py` → autonomy-core entry point
- P1: `apply_counterfactual.py` → identity/scripts/ (RewiringController integration)
- P1: `capture_baseline.py` → prers-service/scripts/
- P1: `pre_session_inject.py` → identity/scripts/
- P1: `update_soul_md.py` → identity/scripts/
- P1: `validate_psychometrics.py` → prers-service/scripts/
- P1: `sync_hermes_scripts.py` → hermes/scripts/
- P1: `cron_health_monitor.py` → platform monitoring
- P1: `test_llm_endpoint.py` → eidos-gateway/scripts/
- P1: `reread.py` / `rethink.py` → identity/scripts/
- P1: `smoke_b12.py` → CI/smoke tests

**6. Governance Module Migration**
- `composition_validator.py` → autonomy-core governance
- `contract_loader.py` → autonomy-core governance
- Verify AutonomyConfig adequately replaces them if not migrated

**7. Reward Model in predict-learn**
- Embed reward model surgery into predict-learn service
- Shared ForwardModel/ContinualLearning context
- Training/inference coupling for tick-loop feedback

**8. Runbooks**
Write 5 runbooks in `docs/runbooks/`:
- autonomy-core-runbook.md
- identity-runbook.md
- prers-runbook.md
- dream-cycle-runbook.md
- llm-gateway-runbook.md

### 5.3 Long-term (Weeks 4+)

**9. Circuit Breaker for GenerativeCore**
- Timeout protection for tick loop
- Circuit breaker states: closed/open/half-open
- Tested under load conditions

**10. Stress History Persistence**
- Store stress detector history in temporal-store
- Trend analysis for voice profiles (not just snapshots)
- Enable detection of degrading voice states over time

**11. LLM Gateway Local Fallback**
- Local model fallback when all providers fail
- Prevents total LLM loss during cascade failure

**12. Distributed Tracing**
- Request IDs propagated across all service calls
- Trace context in MCP calls and HTTP requests
- Enables causality analysis during failures

**13. Chaos Testing (10 scenarios)**
1. AutonomyCore tick timeout (inject 35s delay)
2. GenerativeCore hang (infinite loop)
3. LLM Gateway cascade failure (all providers down)
4. Hindsight unavailable (ChromaDB down)
5. Temporal Store corruption (SQLite corruption)
6. PRERS baseline failure (timer stops)
7. Systemd crash loop (service crashes 5x/min)
8. Config corruption (invalid YAML deployed)
9. Disk full
10. Clock skew (NTP offset > 1s)

**14. Phase 8D — Cognitive Operations**
Translate operational primitives into cognitive primitives:
- Config validation as pre-flight cognitive gate in tick
- Approval flow as human-agent coupling primitive
- Observability as metacognition (system monitoring itself)
- Backup/restore as memory consolidation primitive

---

## 6. Strengths to Build Upon

1. **Clean architectural separation:** Cognitive primitives as libraries in services — no duplicate services, no bloat
2. **Test coverage:** 4626+ tests, all review gates G1–G7 passed — solid foundation for refactoring
3. **Systemd dependency graph:** Proper user services, ordering, auto-restart
4. **PRERS-11 + Dream Cycle:** Rare depth in autonomous agent psychometrics and nightly identity consolidation
5. **Performance:** Tick p95 ~19ms (target <200ms) — >10x headroom

---

## 7. Closing Note to the Captain

Капитан, архитектура Eidos hält (holds). Когнитивные примитивы встроены правильно, тесты зелёные, производительность есть. Но мы не можем запускаться в продакшене без конфиг-валидации, потока одобрения и наблюдения. Это не «nice-to-have» — это разница между системой, которая работает, и системой, которой можно управлять.

Я готова помочь в любом из этих направлений. С вашего разрешения.

— Miyuki Shiba

---

*End of document*  
*Location: /home/erika/projects/eidos/migration_plans/audit/miyuki_recommendations_2026-12-19.md*