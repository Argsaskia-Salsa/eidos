# Phase 6 G1 Critical Architecture Decisions — Index

**Generated:** 2026-12-17
**Source:** G1 Design Review audit (t_6403d0af → t_da0fd436)
**Blocker for:** Pixie Week 6.1 implementation (t_6dd3fa46)

---

## Decision Summary

| # | Decision | Status | Owner | Blocking |
|---|----------|--------|-------|----------|
| 1 | PRERDimension Single Source | ✅ **ACCEPTED** | Honoka / Erika | 6.1.1 PRERSConfig |
| 2 | Baseline Collector Writer Model | ✅ **ACCEPTED** | Honoka / Erika | 6.1.1 PRERSConfig |
| 3 | Voice → PRERS Dimension Mapping | ⏳ **PENDING CAPTAIN** | Captain | 6.11.3 Adapter |
| 4 | calibration.json Schema | ✅ **ACCEPTED** (Pixie spec, 2026-12-17) | Pixie | 6.3, 6.6, 6.11 |

---

## Decision Details

### 1. PRERDimension Single Source — **ACCEPTED**
**File:** `01-prerdimension-single-source.md`

**Canonical source:** `eidos_shared.types.PRERS_DIMENSIONS` (11 dimensions, already imported everywhere)

**Migration:**
- Deprecate `prers_service.prers.PRERDimension` enum → add adapter for backward compat
- Deprecate `autonomy_core.prers_validation.PRERSValidator.PRERS_DIMENSIONS` → import from eidos_shared
- Update `prers_baseline_collector.py:260` regression check

**Verification:** All tests pass after migration; grep shows zero deprecated references.

---

### 2. Baseline Collector Writer Model — **ACCEPTED**
**File:** `02-baseline-collector-writer-model.md`

**Pattern:** Single writer via asyncio.Queue
- 5 collection sources → enqueue `PRERSSample`
- Single `_writer_task` drains queue → `_add_sample()` (serialized)
- Eliminates race conditions on shared state/validator

**Migration:**
- Add `self._ingress_queue` + `_writer_loop()` task
- Change all `collect_*_sample()` to `await queue.put()`
- Replace hardcoded `_get_current_prers()` with live system integration

**Verification:** Concurrent stress test (50 parallel collections) → no corruption.

---

### 3. Voice → PRERS Dimension Mapping — **PENDING CAPTAIN**
**File:** `03-voice-prers-mapping.md`

**Proposed primary dimensions per voice:**

| Voice | Coupling | Stress Channel | Primary PRERS |
|-------|----------|----------------|---------------|
| Tatsuya | Strategic_A_W | A_W | PRER-3, PRER-4, PRER-8, PRER-10 |
| Miyuki | Ethical_A_O | A_O | PRER-2, PRER-6, PRER-9 |
| Erika | Tactical_A_W | A_W | PRER-1, PRER-5, PRER-7 |
| Mikihiko | Pattern_A_W | A_W | PRER-3, PRER-8, PRER-10 |
| Pixie | Exploratory_A_W | A_W | PRER-4, PRER-7, PRER-11 |
| Mayumi | Coordinator_A_A | A_A | PRER-9, PRER-10, PRER-11 |

**Captain must confirm:**
1. Primary dimension assignments (narrative alignment)
2. Stress channel mapping (A_W / A_O / A_A)
3. Adapter contract: full continuous vector vs. sparse primary dims vs. both

**Recommendation:** Option C — typed struct with `primary_dims` + `full_profile` + `stress_channel`.

---

### 4. calibration.json Schema — **ACCEPTED** (Pixie spec, 2026-12-17)
**File:** `04-calibration-json-schema.md`

**Core schema:** versioned JSON with model metadata, per-item IRT params
(a,b,c + SEs), fit stats, dimension coverage, population norms.

**Pixie resolutions (full detail in the decision file):**
1. Model field: `2PL | 3PL` only (dichotomous items); default `3PL`
2. Item ID format: deterministic `PRER{n}_{nn}` (bank convention), no UUIDs
3. Standard errors: in schema, null-tolerant until 6.4 calibration fills them
4. Fit statistics: `infit_mnsq` / `outfit_mnsq` / `p_value`, null-tolerant
5. Population norms: included (`mean_theta`, `sd_theta`, `reliability`, `sem_at_theta`)
6. TIF: not precomputed in v1 (dashboard computes on demand; key reserved)
7. Linking/equating: reserved optional `linking` object, absent in v1
8. File location: config-driven via `PRERSConfig.calibration_path`

**Blocking:** 6.3 (writes), 6.6 (reads for dashboard), 6.11 (reads for adapter scoring) — unblocked for 6.3/6.4; remaining 6.4 persistence implementation lives in task t_8abdbf1f.

---

## Next Actions

1. **Captain** → Review and approve Decision 3 (voice mapping) — blocks only 6.11.3 Adapter
2. ~~**Pixie** → Design and finalize Decision 4 (calibration schema)~~ ✅ DONE 2026-12-17
3. **Erika/Honoka** → Implement Decisions 1 & 2 migrations (can start immediately)
4. ~~**All** → Once 3 & 4 approved, unblock t_6dd3fa46 (6.1.1 PRERSConfig)~~ ✅ Week 6.1 delivered (commits da0deaa, 45f68bb, 31ef9c5)

---

## File Locations

```
/home/erika/projects/eidos/docs/decisions/phase6/
├── 01-prerdimension-single-source.md
├── 02-baseline-collector-writer-model.md
├── 03-voice-prers-mapping.md
├── 04-calibration-json-schema.md
└── INDEX.md (this file)
```