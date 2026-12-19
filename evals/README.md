# Evals — Experiment & Verification Infrastructure

Phase 8B (card t_fc788b5c) migrated the Harness² framework and the PaperBench
verification layer from `coupling-architecture` into eidos. This directory is
**experiment infrastructure, not runtime**: nothing here is imported by the
production services, and results artifacts are git-ignored (code tracked,
outputs not).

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
├── tests/               Migration smoke tests (this suite)
└── conftest.py          sys.path bootstrap
```

## Running

```bash
cd evals
uv run python -m pytest tests/ -q          # migration smoke suite
uv run python -m harness2.executor        # executor init smoke (config print)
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

## .gitignore treatment (Phase 8B decision)

Experiment infra = **tracked code**; results = **ignored outputs**.
`evals/**/results/` is ignored (the legacy `paperbench/results/` corpus is
not migrated). Rationale: audit decision — harness2 belongs in `evals/`,
not `services/`; committing large result corpora would bloat the repo and
mix experiment output with runtime state (which lives under `~/.config/eidos`).