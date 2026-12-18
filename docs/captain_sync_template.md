# Weekly Captain Sync Template — Phase 8 Execution

**Cadence:** Weekly (Mondays, 30 min)
**Participants:** Captain (Sergey), Erika (Navigator), Pixie (Implementation), Honoka (Verification)
**Format:** Async written update + sync call if blockers

---

## Template

### 📅 Week of YYYY-MM-DD

#### 🎯 Phase Status
| Phase | Status | Target Completion | Blocker? |
|-------|--------|-------------------|----------|
| 8A: Operational Hardening | 🔴 Not Started / 🟡 In Progress / ✅ Complete | Week 2 | [ ] Yes / [ ] No |
| 8B: Gap Closure | 🔴 Not Started / 🟡 In Progress / ✅ Complete | Week 4 | [ ] Yes / [ ] No |
| 8C: Resilience & Observability | 🔴 Not Started / 🟡 In Progress / ✅ Complete | Week 6 | [ ] Yes / [ ] No |
| 8D: Advanced Cognitive Ops | 🔴 Not Started / 🟡 In Progress / ✅ Complete | Week 6+ | [ ] Yes / [ ] No |

#### ✅ What Shipped This Week
- **Autonomy-core:** [commits, features, tests]
- **Identity:** [commits, features, tests]
- **Platform/Infra:** [Prometheus, alerts, dashboards, backup, cron]
- **Evals:** [Harness2, runners, CI]
- **Predict-learn:** [Reward Model, forward model]

#### 🚫 What Blocked This Week
| Blocker | Owner | Days Stuck | Escalation? | Captain Input Needed? |
|---------|-------|------------|-------------|----------------------|
| [Description] | [Pixie/Honoka/Platform] | [N] | [ ] Yes / [ ] No | [ ] Yes / [ ] No |

#### ⚖️ What Decided This Week
| Decision | Phase | Options | Chosen | Three-Filter | Link |
|----------|-------|---------|--------|--------------|------|
| [Title] | 8A/8B/8C/8D | [A, B, C] | [X] | C/S1/S2 | [decision log] |

#### 📊 Metrics
| Metric | Current | Target | Trend |
|--------|---------|--------|-------|
| Tests Passing | [N] | >4626 | ↗️/↘️/→ |
| Tick Latency p99 | [ms] | <30s (0.0074×) | ↗️/↘️/→ |
| Launch Blockers Resolved | [0-3] | 3 | ↗️/→ |
| Runbooks Complete | [0-5] | 5 | ↗️/→ |
| Backup Rotation Active | [Y/N] | Y | → |
| Prometheus Services | [0-15] | 15 | ↗️/→ |
| Alerts Firing Correctly | [0-3] | 3 | ↗️/→ |

#### ⚠️ Risks Escalated
| Risk ID | Severity | Description | Mitigation | Owner |
|---------|----------|-------------|------------|-------|
| R-XX | CRITICAL/HIGH/MEDIUM | [Description] | [Action] | [Owner] |

#### 🎯 Next Week Focus
- [ ] Priority 1: [Specific deliverable]
- [ ] Priority 2: [Specific deliverable]
- [ ] Priority 3: [Specific deliverable]

#### 🤝 Captain Decisions Needed
- [ ] Decision: [Title] — [Context] — [Options] — [Deadline]

---

## Example Filled Template (Reference)

### 📅 Week of 2026-12-22

#### 🎯 Phase Status
| Phase | Status | Target Completion | Blocker? |
|-------|--------|-------------------|----------|
| 8A: Operational Hardening | 🟡 In Progress | Week 2 (2026-12-25) | [ ] No |
| 8B: Gap Closure | 🔴 Not Started | Week 4 | [ ] No |
| 8C: Resilience & Observability | 🔴 Not Started | Week 6 | [ ] No |
| 8D: Advanced Cognitive Ops | 🔴 Not Started | Week 6+ | [ ] No |

#### ✅ What Shipped This Week
- **Autonomy-core:** `config_validate.py` ported, unit tests passing (12/12), ExecStartPre integration tested
- **Identity:** `pre_session_inject.py` migrated, session injection working in dream cycle
- **Platform/Infra:** Prometheus exporters on autonomy-core, identity, prers-service; Alertmanager configured
- **Evals:** Harness2 migration started (executor.py, composer.py ported)
- **Predict-learn:** Awaiting Reward Model decision

#### 🚫 What Blocked This Week
| Blocker | Owner | Days Stuck | Escalation? | Captain Input Needed? |
|---------|-------|------------|-------------|----------------------|
| Approval flow Hermes bridge incomplete | Pixie | 3 | [ ] No | [ ] No — design in progress |
| Grafana dashboard datasource config | Platform | 2 | [ ] No | [ ] No |

#### ⚖️ What Decided This Week
| Decision | Phase | Options | Chosen | Three-Filter | Link |
|----------|-------|---------|--------|--------------|------|
| Config validation strict mode | 8A | [strict/lenient] | strict | C:Y S1:Y S2:Y | decisions/phase8/02-config-validation-mode.md |
| Backup retention 7-day | 8A | [7/14/30] | 7-day | C:Y S1:Y S2:Y | decisions/phase8/03-backup-retention.md |

#### 📊 Metrics
| Metric | Current | Target | Trend |
|--------|---------|--------|-------|
| Tests Passing | 4650 | >4626 | ↗️ |
| Tick Latency p99 | 0.912ms | <30s | → |
| Launch Blockers Resolved | 1/3 | 3 | ↗️ |
| Runbooks Complete | 2/5 | 5 | ↗️ |
| Backup Rotation Active | Y | Y | → |
| Prometheus Services | 3/15 | 15 | ↗️ |
| Alerts Firing Correctly | 1/3 | 3 | ↗️ |

#### ⚠️ Risks Escalated
| Risk ID | Severity | Description | Mitigation | Owner |
|---------|----------|-------------|------------|-------|
| R-02 | CRITICAL | Approval flow incomplete | Hermes bridge design review | Pixie |
| R-03 | CRITICAL | Observability partial | Exporters on remaining 12 services | Platform |

#### 🎯 Next Week Focus
- [ ] Priority 1: Complete LB-02 approval flow (CLI + Hermes bridge + notification + cache)
- [ ] Priority 2: Deploy Prometheus exporters on all 15 services
- [ ] Priority 3: Complete 3 remaining runbooks (PRERS, dream, LLM)

#### 🤝 Captain Decisions Needed
- [ ] Decision: Reward Model Architecture — Need runtime feedback clarity — [A: Separate, B: Embed, C: Defer] — Deadline: 2026-12-24

---

## Sync Protocol

1. **Monday 09:00 EET:** Erika posts async update to Captain (this template filled)
2. **Captain reviews by 12:00:** Comments on blockers, decisions, escalations
3. **If blockers/escalations:** 15-min sync call (Captain + Erika + relevant owner)
4. **Decisions recorded** in `/docs/decisions/phase8/` with Three-Filter
5. **Kanban updated** — task status, dependencies, blockers

---

## Escalation Triggers (Auto-Sync Call)

- Any launch blocker > 5 days without visible progress
- Three-Filter check fails on any epic
- Cross-service regression (`test_shared_type_guard.py` fails)
- Pixie capacity conflict between parallel tracks
- Captain decision deadline missed

---

*Template maintained by Erika. Weekly sync = Captain steering, not micromanagement.*
*Three-Filter on every decision. Precision over speed.*