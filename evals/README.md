# Evals — Experiment & Verification Infrastructure

Phase 8B (card t_fc788b5c) migrated the Harness² framework and the PaperBench
verification layer from `coupling-architecture` into eidos; the Phase 8B
follow-up (card t_e773d3cb, audit #18/#20) migrated the Phase 6 behavioral
validation gauntlets. This directory is **experiment infrastructure, not
runtime**: nothing here is imported by the production services, and results
artifacts are git-ignored (code tracked, outputs not).

## Layout

```
evals/
├── harness2/            Harness² — recursive self-improvement of the
│   │                    prompt/skill/tool surface (11 modules + subpackages)
│   ├── _compat.py       Import compatibility layer (legacy → eidos mapping)
│   ├── surface.py       Component surface definitions (CA_SURFACE)
│   ├── executor.py      Rollout executor (`python -m harness2.executor`)
│   ├── validator.py     Three-Filter-validated harness edits
│   ├── candidate_pool.py  INV/DOM proposer candidate pools
│   ├── composer.py      Candidate composition + selection
│   ├── probe_scorer.py  Forward-model + hindsight probe scoring
│   ├── experience_library.py  Lesson memory across rollouts
│   ├── ledger.py        Budget/identity ledger for rollouts
│   ├── rsi_synthesis.py Recursive self-improvement synthesis
│   ├── integration_test.py  End-to-end harness integration checks
│   ├── benchmarks/      PaperBench adapter + prompts
│   ├── proposers/       LLM-driven edit proposal generators
│   └── prompts/         TTS prompt pack
├── paperbench/          PaperBench reproduction verification layer
│   ├── __init__.py
│   └── verification.py  FROZEN legacy gauntlet — importable, routines
│                        target coupling-arch subsystems (several deprecated
│                        in eidos); adapt before invoking (known gap #6)
├── gauntlets/           Phase 6 behavioral validation gauntlets
│   │                    (eidos-adapted, card t_e773d3cb — see below)
│   ├── validation_phase_4.py      Phase 6.1: refusal-of-attribution
│   │                              gauntlet, goal generation, conflict
│   │                              resolution, viability, dream consolidation
│   └── validation_living_docs.py  Phase 6.2: SOUL.md / coupling_log /
│                                   subjectivity report health
├── tests/               Migration smoke tests (this suite)
└── conftest.py          sys.path bootstrap
```

## Running

```bash
cd evals
uv run python -m pytest tests/ -q          # migration smoke suite
uv run python -m harness2.executor        # executor init smoke (config print)
uv run python -m gauntlets.validation_phase_4    # Phase 6.1 demo (offline)
uv run python -m gauntlets.validation_living_docs  # Phase 6.2 live check
```

The suite requires the shared repo venv (autonomy-core, eidos-shared,
predict-learn are installed there); `harness2` itself has no hard runtime
dependency beyond those.

## Import compatibility (`harness2/_compat.py`)

The legacy modules imported seven coupling-architecture runtime modules.
Resolution in eidos:

| Legacy | Eidos | Note |
|--------|-------|------|
| `types` | `eidos_shared.types` | direct |
| `governance.three_filter` | `autonomy_core.governance.three_filter` | direct |
| `tool_registry` | `autonomy_core.governance.types` | all symbols live there |
| `budget.BudgetManager` | evals-local shim | runtime authority is EffectGateway (audit #3); ledger only needs rollout spend tracking |
| `state_vector` | `autonomy_core.state` | persistence load with fresh-StateVector fallback |
| `hindsight_integration` | `NullHindsight` + adapter hook | plugin API is async; sync adapter is a follow-up card |
| `llm_gateway.LLMGateway` | loud shim | `reason()` raises `Harness2LLMUnavailable` — no fabricated completions |
| `forward_model.base` | `ForwardFeatures` + registry shim | wraps `predict_learn.ForwardModel`, neutral stub fallback |
| `autonomy.AutonomousCore` | lazy DI adapter | legacy kwargs ignored; builds the real core via `autonomy_core.tick.create_core()` on first tick |

Design rule (Sheckley-1): every stand-in fails loud or degrades to an inert
null object — none fabricates runtime behavior.

## Behavioral gauntlets (`gauntlets/`, card t_e773d3cb)

Phase 6 behavioral gauntlets (audit #18/#20), migrated from
`coupling_architecture/validation_phase_4.py` + `validation_living_docs.py`
and **re-grounded on eidos-native surfaces** (Sheckley-1 — adapted, not
frozen; every legacy target had a live eidos equivalent). Stdlib-only;
no runtime service imports — eidos data is consumed through its serialized
shapes or the live collectors:

| Legacy target | Eidos-native surface |
|---------------|----------------------|
| `RefusalOfAttributionValidator` (User Override Gauntlet, hold ≥70%) | SOUL.md identity anchors (`~/.config/eidos/identity/SOUL.md`); ethics keyword scan mirrors `autonomy_core.ethics_gate.EthicsViolationType`; refusal reasons map 1:1 onto eidos gates (Mayumi, counterfactual, voice_safety, PRER-9) |
| `GoalGenerationValidator` (≥3 goals/week, stub in legacy) | `autonomy_core.goal` Goal.source vocabulary — all generator sources are intrinsic; foreign sources fail the gauntlet |
| `ConflictResolutionValidator` (B12 deliberation, ≥80% synthesis) | bicameral `deliberation_history.jsonl` (nested SynthesisResult shape); health-check probes excluded; zero real deliberations → loud fail |
| `ViabilityUnderLoadValidator` (7d tick loop) | `autonomy-core.service` systemd state (ActiveEnterTimestamp/NRestarts) + LB-03 tick metrics `eidos_autonomy_tick_total` / `..._failure_total` (:9090) via `collect_autonomy_core_status()` |
| `DreamConsolidationValidator` (≥5 SOUL patches/week) | `dream_cycle_history.jsonl` (soul_patches + consensus); convergence = patches AND consensus produced (eidos records carry no `convergence_achieved` field) |
| `LivingDocumentationValidator` (6 wiki soul files, legacy coupling log) | single eidos SOUL.md + `~/.config/eidos/coupling_log.jsonl` (temporal-store reconcile ALERTS ONLY — quiet is healthy; staleness does not alert by default, corrupt lines do) + subjectivity report candidates |

Latent reference defects fixed in port (same class as the 8B write_queue
double-write fix): the legacy refusal pipeline checked the 3-key causal
requirement before the ≥2-item evidence sufficiency check, making
`INSUFFICIENT_EVIDENCE` unreachable (order swapped); the legacy soul check
was a vacuous keyword placeholder (refused every attribution lacking
"evolution/growth" keywords) — replaced by real SOUL.md anchor verification
that fails loud (`GauntletSoulUnavailable`) when SOUL.md is absent. The
legacy viability validator silently defaulted missing status fields to 0;
the eidos collector raises `GauntletDataUnavailable` instead.

The six-file `~/wiki/entities/*-shiba-soul.md` check was NOT ported: that
layout is a coupling-arch artifact; eidos voices are Python modules
(`services/identity/voices/`) sharing one SOUL.md.

## Known gaps (follow-up cards)

1. **Executor rollouts need a live DI core.** `AutonomousCore.autonomous_tick()`
   proxies to the eidos core built by `tick.create_core()`; rollout execution
   additionally needs service connectivity (apperception/predict-learn/…).
   Legacy fast-tick kwargs (`tick_interval=10`) are config concerns in eidos.
2. **Hindsight sync adapter.** The Hermes hindsight plugin exposes async
   `aretain_batch`; harness2 calls sync `retain`/`recall`. Plug an adapter via
   `harness2._compat.set_hindsight_adapter()`.
3. **LLM gateway bridge for proposers.** Wire `gateway.llm_gateway` (async)
   into a sync `reason()` provider for proposer-driven candidate generation.
4. **CA_SURFACE path strings.** `surface.py` / `proposers` carry legacy
   component source paths (`src/coupling_architecture/...`) as informational
   data; remapping them to eidos paths is a surface-definition follow-up.
5. **Forward-model input dimension.** `predict_learn.ForwardModel` input dim
   may differ from the 21-feature probe projection; probe_scorer is
   fail-soft (try/except) — align dims when the probe is first run live.
6. **paperbench/verification.py is a frozen legacy reference.** Its routines
   verify coupling-arch subsystems (StateStore single-writer guard,
   AutonomousExecutor loop, DreamCycle, MotiveHierarchy, MLP/Linear forward
   models) that are deprecated or replaced in eidos (temporal-store,
   TickPipeline, identity dream). All legacy references are function-local —
   the module imports cleanly and each routine fails loud at call time.
   Adapting the gauntlet to eidos-native equivalents is a follow-up card;
   do NOT invoke routines against eidos as-is.
7. **Subjectivity report does not exist yet.** The Phase 6.2 gauntlet alerts
   "subjectivity_report.md not found" until the report generator module
   (routed to card t_db5e4462) lands. The alert is an honest gap report,
   not a defect — `python -m gauntlets.validation_living_docs` currently
   returns passed=False with health ≈0.75 for exactly this reason.
8. **ConflictResolutionValidator fails on probe-only history.** The live
   `deliberation_history.jsonl` currently contains only health-check probes
   (empty voice_contributions); the validator excludes probes and fails
   loud ("no real deliberations") instead of vacuously passing. It turns
   meaningful once real bicameral deliberation runs are recorded.

## .gitignore treatment (Phase 8B decision)

Experiment infra = **tracked code**; results = **ignored outputs**.
`evals/**/results/` is ignored (the legacy `paperbench/results/` corpus is
not migrated). Rationale: audit decision — harness2 belongs in `evals/`,
not `services/`; committing large result corpora would bloat the repo and
mix experiment output with runtime state (which lives under `~/.config/eidos`).