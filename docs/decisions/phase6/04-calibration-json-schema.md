# Decision 4: calibration.json Schema

**Status:** ✅ ACCEPTED (decided by Pixie, 2026-12-17; architecture review by Honoka via G2 gate t_839cc062)
**Date:** 2026-12-17
**Deciders:** Pixie (technical spec), Honoka (architecture review)
**Related:** PR #TBD, IRT Calibration (6.3), Dashboard (6.6), Adapter (6.11.3), G1 Design Review (t_6403d0af)

## Context

**IRT (Item Response Theory) calibration** produces item parameters (discrimination `a`, difficulty `b`, guessing `c`) per PRERS test item. These must be persisted in a stable `calibration.json` schema so that:

- **6.3 IRT Calibration** writes the file
- **6.6 Dashboard** reads for visualization (item characteristic curves, test information functions)
- **6.11 Adapter** reads for `get_voice_prers_profile()` → stress channel routing

The calibration runs on ~1000+ samples across 11 dimensions using 2PL or 3PL model.

## Requirements

1. **Versioned** — schema version for forward compatibility
2. **Model metadata** — 2PL vs 3PL, convergence diagnostics
3. **Per-item parameters** — with standard errors for uncertainty quantification
4. **Dimension coverage** — items per PRER dimension
5. **Extensible** — future: DIF analysis, linking constants, population norms

## Proposed Schema (from G1 audit)

```json
{
  "version": 1,
  "created": "2026-12-17T10:30:00Z",
  "model": "3PL",
  "n_sessions": 1000,
  "convergence": {
    "log_likelihood": -1234.5,
    "iterations": 47,
    "converged": true,
    "max_gradient": 0.001,
    "hessian_condition": 12.3
  },
  "items": {
    "prer1_obj_001": {
      "dimension": "PRER-1",
      "a": 1.2,
      "b": -0.3,
      "c": 0.15,
      "se_a": 0.05,
      "se_b": 0.04,
      "se_c": 0.02,
      "n_responses": 847,
      "fit_statistics": {
        "infit_mnsq": 0.98,
        "outfit_mnsq": 1.02,
        "p_value": 0.45
      }
    },
    "prer2_agn_002": { ... }
  },
  "dimension_coverage": {
    "PRER-1": 8,
    "PRER-2": 7,
    "PRER-3": 6,
    "PRER-4": 6,
    "PRER-5": 5,
    "PRER-6": 7,
    "PRER-7": 9,
    "PRER-8": 8,
    "PRER-9": 5,
    "PRER-10": 4,
    "PRER-11": 3
  },
  "population_norms": {
    "mean_theta": 0.0,
    "sd_theta": 1.0,
    "reliability": 0.87,
    "sem_at_theta": { "-2.0": 0.45, "-1.0": 0.32, "0.0": 0.28, "1.0": 0.31, "2.0": 0.41 }
  }
}
```

## Design Decisions Needed (Pixie)

1. **Model field** — `"2PL" | "3PL" | "PCM" | "GPCM"`? (PRERS uses dichotomous items → 2PL/3PL)
2. **Item ID format** — `{dimension}_{type}_{num}` (e.g., `PRER-1_behavioral_001`) or UUID?
3. **Standard errors** — include `se_a`, `se_b`, `se_c` for all? (3PL needs all three)
4. **Fit statistics** — infit/outfit MNSQ, chi-square p-values? (essential for dashboard QC)
5. **Population norms** — include theta distribution stats? (needed for percentile conversion)
6. **Test information function** — precompute TIF per dimension? (dashboard optimization)
7. **Linking/equating** — fields for future horizontal/vertical linking?
8. **File location** — `/home/erika/.local/share/prers/calibration.json` or config-driven?

## Resolutions (Pixie, 2026-12-17)

1. **Model field:** `"model": "2PL" | "3PL"` only. PRERS items are dichotomous
   graded responses collapsed to scored proportions; PCM/GPCM are polytomous
   models and out of Phase 6 scope. Default is `3PL` (guessing parameter
   matters for reflective/categorical items); `2PL` valid when all items have
   `c = 0`. The field stays a plain string so future models can be added
   without a schema bump within v1.
2. **Item ID format:** `PRER{n}_{nn}` (e.g., `PRER1_01`) — the existing
   deterministic bank convention from `prers_service.items` (34 items,
   `config/items.jsonl`). Deterministic IDs keep calibration files diffable
   and joinable with the item bank; UUIDs rejected.
3. **Standard errors:** `se_a`, `se_b`, `se_c` are part of the schema but may
   be `null` until MML-EM calibration (6.4) supplies them. Loaders must
   tolerate `null`; dashboards must render uncertainty only when present.
4. **Fit statistics:** `fit_statistics` with `infit_mnsq`, `outfit_mnsq`,
   `p_value` included in the schema, `null`-tolerant. Required for dashboard
   QC (6.6) and DIF screening (6.5); calibration fills them per item.
5. **Population norms:** included — `population_norms` carries `mean_theta`,
   `sd_theta`, `reliability`, and `sem_at_theta` (bucketed). Needed for
   percentile conversion in the dashboard and adapter profile export.
6. **Test information function:** NOT precomputed in v1. TIF is a pure
   function of item parameters + quadrature grid; the dashboard (6.6)
   computes it on demand. An optional `"tif"` key is reserved for a future
   version if caching proves necessary.
7. **Linking/equating:** reserved optional `"linking"` object
   (`{constants: {...}, method: ...}`), absent in v1. No migration impact.
8. **File location:** config-driven. Path comes from `PRERSConfig.calibration_path`
   (`prers.yaml` → default `~/.config/eidos/prers/calibration.json`, env
   override `PRERS_CALIBRATION_PATH`). No hardcoded locations.

**Persistence API (implemented in 6.4, task t_8abdbf1f):**
- `save_calibration(result, path)` — atomic write (temp file + rename),
  version header `"version": 1`.
- `load_calibration(path)` — rejects incompatible versions with a clear
  error; migration path for future bumps: version 2 loaders MUST accept v1
  via explicit upgrade function, never implicit.

**Schema compatibility rule:** additive changes (new optional keys) stay
within version 1; removing/renaming keys or changing semantics bumps
`version` and requires a migration function.

## Pixie Tasks

- [x] Finalize JSON schema (shape fixed above; JSON Schema file deferred to 6.4)
- [ ] Define `CalibrationResult` dataclass in `prers_service` (6.4)
- [ ] Implement `CalibrationPersistence` save/load with atomic write (6.4)
- [ ] Add schema validation on load, reject incompatible versions (6.4)
- [x] Document migration path for version bumps (above)

## Dependencies

- **Blocks 6.3** (IRT Calibration) — must write this schema
- **Blocks 6.6** (Dashboard) — reads for ICC/TIF plots
- **Blocks 6.11** (Adapter) — reads item params for scoring

## Verification

- `jsonschema.validate(instance, schema)` passes for produced file
- Round-trip: save → load → identical parameters
- Dashboard loads file without errors
- Adapter computes theta from response vector using loaded params