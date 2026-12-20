# Phase 8 Decision Log Index

**Location:** `/home/erika/projects/eidos/docs/decisions/phase8/INDEX.md`
**Created:** 2026-12-18
**Updated:** 2026-12-20 — register synced with 01-captain-decisions.md (all four DECIDED, sign-off 2026-12-18 22:20 EET); decommission record added
**Owner:** Erika (Chiba Erika) — Navigator/Strategist
**Protocol:** Three-Filter (Carroll → Sheckley-1 → Sheckley-2) on every decision

---

## Decision Log Format

Each decision entry follows this frontmatter:

```markdown
---
date: YYYY-MM-DD
decision: <short title>
epic: <Phase 8 epic reference>
phase: 8A|8B|8C|8D
options: [A, B, C]
chosen: <option letter>
rationale: <why this option>
carroll: <Snark confirmed? Y/N + evidence>
sheckley1: <Watchbird risk? Y/N + mitigation>
sheckley2: <Synergy confirmed? Y/N + coupling>
owner: <Pixie|Honoka|Platform|Captain>
status: proposed|approved|implemented|deferred
---
```

---

## Decision Register

| # | Date | Decision | Phase | Chosen | Owner | Status | Link |
|---|------|----------|-------|--------|-------|--------|------|
| 01 | 2026-12-18 | Reward Model: Separate Service vs Embed | 8B | B — embed in predict-learn | Captain | **DECIDED** (sign-off 2026-12-18 22:20 EET) | `01-captain-decisions.md` |
| 02 | 2026-12-18 | Governance: Migrate Missing Modules? | 8B | migrate | Captain | **DECIDED** (sign-off 2026-12-18 22:20 EET) | `01-captain-decisions.md` |
| 03 | 2026-12-18 | Launch Criteria: Minimum Viable Production | 8A | approve | Captain | **DECIDED** (sign-off 2026-12-18 22:20 EET) | `01-captain-decisions.md` |
| 04 | 2026-12-18 | Phase 8 Resource Allocation | 8A | parallel | Captain | **DECIDED** (sign-off 2026-12-18 22:20 EET) | `01-captain-decisions.md` |

---

## Three-Filter Audit Trail

### Carroll Filter (Snark Reality)
- [x] Decision 01: Reward Model modules exist in coupling-arch (4 files) → Snark real
- [x] Decision 02: composition_validator.py, contract_loader.py exist in source → Snark real
- [x] Decision 03: Launch blockers documented with evidence → Snark real
- [x] Decision 04: Resource constraints real (Pixie capacity, parallel tracks) → Snark real

### Sheckley-1 Filter (Watchbird Prevention)
- [x] Decision 01: Separate service = operational overhead; Embed = coupling risk; Defer = technical debt
- [x] Decision 02: If AutonomyConfig doesn't replace → contract loading unvalidated = Watchbird
- [x] Decision 03: Launch without config validation/approval/observability = Watchbird (blind ops)
- [x] Decision 04: Over-allocation = burnout; Under-allocation = stalled phases

### Sheckley-2 Filter (Synergy)
- [x] Decision 01: Reward signal → ActivateStep? If yes, embed in predict-learn for latency. If offline only, separate service.
- [x] Decision 02: ContractValidator already validates at startup. Does it cover composition rules?
- [x] Decision 03: Captain = driver (defines done), Agent = accelerator (implements)
- [x] Decision 04: Pixie=code, Honoka=verify, Erika=strategy, Platform=infra — roles clear

---

## Upcoming Decisions (Phase 8B+)

> **Resolution note (2026-12-20):** all anticipated decisions were resolved through Phase 8B–8D execution — see `8b_gap_closure.md`, `core_modules_audit.md`, `02-governance-migration.md`, and the decommission record `03-coupling-architecture-decommission.md`. The table below is retained as a historical planning record.

| Epic | Anticipated Decisions |
|------|----------------------|
| **Scripts Migration** | Deprecate vs migrate per P2 script |
| **Core Modules Audit** | Assign each of 30+ modules: service / deprecate / duplicate |
| **Harness2** | CI integration pattern (GitHub Actions vs local) |
| **Circuit Breaker** | Timeout values, breaker thresholds |
| **Stress History** | Retention period (30 days default?), schema |
| **LLM Fallback** | Local model choice (llama.cpp? ollama?) |
| **Chaos Testing** | Scope: 5 implemented vs 10 designed |
| **Cognitive Primitives** | Integration points in tick loop |

---

## Navigation

- **Captain Decisions (Decided 2026-12-18 22:20 EET):** [`01-captain-decisions.md`](01-captain-decisions.md)
- **Core Modules Audit:** [`core_modules_audit.md`](core_modules_audit.md)
- **Phase 8B Closure:** [`8b_gap_closure.md`](8b_gap_closure.md)
- **Governance Migration:** [`02-governance-migration.md`](02-governance-migration.md)
- **Decommission Record:** [`03-coupling-architecture-decommission.md`](03-coupling-architecture-decommission.md)
- **Phase 8 Master Plan:** [`../../migration_plans/PHASE8_MASTER_PLAN.md`](../../migration_plans/PHASE8_MASTER_PLAN.md)
- **Runbooks:** [`../../runbooks/`](../../runbooks/)

---

*Decision log maintained by Erika. Every architectural choice recorded with Three-Filter rationale.*
*No delegation of design decisions. Captain decides; Erika navigates; Pixie implements; Honoka verifies.*