# Decision 1: PRERDimension Single Source

**Status:** ACCEPTED
**Date:** 2026-12-17
**Deciders:** Honoka (architecture review), Erika (audit)
**Related:** PR #TBD, G1 Design Review (t_6403d0af)

## Context

Three conflicting PRERDimension schemas existed in the codebase:

1. **`eidos_shared.types.PRERS_DIMENSIONS`** — List of 11 strings: `["PRER-1", ..., "PRER-11"]` with Core Knowledge / ARC-AGI comments. Already imported by autonomy-core, identity, prers-service, apperception. **Canonical source.**

2. **`prers_service.prers.PRERDimension`** — Enum with 11 values: `PRER_1_OBJECTNESS = "PRER-1_objectness"` through `PRER_11_REFLEXIVITY = "PRER-11_reflexivity"`. Used by prers-service tests and battery generation.

3. **`autonomy_core.prers_validation.PRERSValidator.PRERS_DIMENSIONS`** — List of 8 strings with different names: `["architectural_clarity", "risk_calibration", "long_term_coherence", "exploratory_A_W", "tactical_A_W", "ethical_A_O", "pattern_A_W"]`. Used by baseline collector regression checks.

## Decision

**Adopt Option A (modified):** `eidos_shared.types.PRERS_DIMENSIONS` is the single canonical source (already has 11 dimensions). 

**Migration required:**
- **Deprecate** `prers_service.prers.PRERDimension` enum — add `@deprecated` notice, create adapter `PRERDimension.from_canonical(dim: str)` for backward compatibility during transition. Migrate prers-service internals to use canonical `PRER-1`…`PRER-11` strings; keep enum only for external API compatibility if needed.
- **Deprecate** `autonomy_core.prers_validation.PRERSValidator.PRERS_DIMENSIONS` — replace all references with `from eidos_shared.types import PRERS_DIMENSIONS`. Update regression check in `prers_baseline_collector.py:260` to iterate canonical dimensions.
- **Add** dimension metadata mapping in `eidos_shared.types` (optional): `PRER_DIMENSION_LABELS = {"PRER-1": "Objectness", ...}` for display/logging.

## Consequences

- **Positive:** Single source of truth; indices are load-bearing (per PHASE4_KANBAN.md §274); minimal churn since eidos_shared already imported everywhere.
- **Negative:** prers-service tests need updates; baseline collector regression check needs migration.
- **Risk:** Low — eidos_shared.types is already the de facto standard per Phase 4/5 migration plans.

## Implementation Notes

Files to update:
- `services/prers-service/src/prers_service/prers.py` — deprecate enum, add adapter
- `services/autonomy-core/src/autonomy_core/prers_validation.py` — replace PRERS_DIMENSIONS import
- `services/autonomy-core/src/autonomy_core/prers_baseline_collector.py:260` — iterate `PRERS_DIMENSIONS`
- All test files importing the deprecated enums

## Verification

- `grep -r "PRERDimension" --include="*.py" services/prers-service/` → only adapter/deprecation remains
- `grep -r "architectural_clarity\|risk_calibration" --include="*.py" services/autonomy-core/src/autonomy_core/prers_validation.py` → zero matches
- All tests pass: `uv run pytest services/prers-service/tests/ services/autonomy-core/tests/`