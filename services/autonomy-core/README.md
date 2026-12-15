# Autonomy Core

Main tick loop for the Eidos autonomous agent. Runs every 30 seconds as a systemd service.

## Architecture

- **AutonomousCore**: Main orchestrator with dependency injection
- **AgendaEngine**: Priority-based action queue with deadline × coupling × feasibility formula
- **IntrinsicDesireEngine**: Generates desires from valence, error pressure, atrophy, continual learning, ethical drives
- **MotiveHierarchy**: Selects leading motive from competing desires
- **GovernanceEngine**: Three-Filter Protocol (Carroll, Sheckley-1, Sheckley-2) + Ethics Gate
- **StressDetector**: Three-channel stress detection (A_W, A_O, A_A)
- **StateVector**: Persistent agent state with atomic writes and backup rotation
- **MCP Clients**: Typed clients for Apperception, Predict-Learn, and Reflexd services

## Governance Infrastructure (Phase 2)

The `autonomy_core.governance` package ports the coupling-architecture
governance layer: Three-Filter pipeline with A07 gate cache, tool policy
registry (`config/policies/tools.yaml`), component/subsystem contracts,
system invariants, voice contracts, and MAAT integration. Legacy callers keep
working through compatibility adapters (`check(dict, state)` alongside the new
`evaluate(ActionPlan)` API).

- Interface reference: [docs/governance_infrastructure.md](docs/governance_infrastructure.md)
- Tests: `tests/test_governance_types.py`, `tests/test_governance.py`, `tests/test_governance_compat.py`

## Configuration Foundation (Phase 4.1)

Single-source configuration package `autonomy_core.config` (formerly `config.py`;
all `from autonomy_core.config import AutonomyConfig` imports keep working):

- **`config/thresholds.yaml`** — all numeric thresholds/weights/rates (20 sections)
- **`config/stress_detector.yaml`** — 3-channel stress thresholds (A_W, A_O, A_A), ARC-AGI-3, priority hierarchy, cooldown
- **`config/surfaces.yaml`** — forward model input surface (dim=53, 10 feature groups, 3 outputs)
- **`config/policies/tools.yaml`** — 15-tool policy registry (EffectGateway/ThreeFilter/ToolRegistry single source)
- **`AutonomyConfig.validate_configs()`** — startup validation of all four configs (`load_config()` runs it automatically)
- **`ConfigWatcher` / `watch_autonomy_config()`** — file mtime watch + SIGHUP reload with atomic parse→validate→swap (G1 §1)
- **`SurfacesConfig`** — typed loader for surfaces.yaml (`input_dim`, `feature_groups`, `feature_index()`)

Tests: `tests/reality_grounding/test_configs.py`

## Reality Testing Layer (Phase 4.2)

`autonomy_core.reality_testing` — A↔W grounding: predicts tool coupling
quality from per-tool running history and measures actual outcomes.

- **`RealityTestingLayer`** — per-tool `ToolSuccessRate` stats (EWMA, alpha=0.1),
  `predict_coupling_quality(tool, context)`, `execute_and_measure(tool, args, outcome)`,
  `get_tool_reliability(tool)` (RealityTest gating, 4.5), `get_coupling_quality_report()`
- **Confidence-weighted reliability** — `w * ewma + (1 - w) * prior`, `w = n / (n + K)`;
  zero history returns the tool prior, unknown tools return 0.5
- **Atomic snapshot persistence (G1 §7)** — `save_state()` / `load_state()` write a single
  JSON snapshot (`~/.config/eidos/reality_grounding/snapshot_<session_id>.json`, temp→rename,
  foreign sections preserved) and prepare a structured Hindsight payload
- **Config hook** — optional `reality_testing` section in `thresholds.yaml` overrides
  alpha / priors / confidence_samples / context weights (fail-soft; section not defined yet)
- Priors cover all 15 tools from `config/policies/tools.yaml`

Tests: `tests/reality_grounding/test_reality_testing.py`

## Social Model (Phase 4.3)

`autonomy_core.social_model` — A↔O grounding: predicts social interaction
quality from per-intent-type running history and measures actual outcomes.

- **`SocialModel`** — per-intent `IntentStats` tracking (EWMA, alpha=0.1) over the
  7-category `IntentType` taxonomy (`eidos_shared.types`: COORDINATE, REQUEST, INFORM,
  DELEGATE, NEGOTIATE, SOCIAL_BOND, UNKNOWN), `classify_intent(action_plan)`
  (keyword + explicit-metadata classification), `predict_coupling_quality(intent, context)`,
  `observe_outcome(intent, success, metadata)`, `get_intent_reliability(intent)`
  (RealityTest gating, 4.5), `get_social_coupling_report()`
- **PRER-2 / PRER-6 modulation** — predictions scale by the agent's PRERS profile
  (canonical 11-dimension source: `eidos_shared.types.PRERS_DIMENSIONS`, G1 §274);
  strict validation of dimension names and scores
- **Confidence-weighted reliability** — `w * ewma + (1 - w) * prior`, `w = n / (n + K)`;
  zero history returns the intent prior, untracked intents return 0.5
- **Context pipeline** — partner-reliability blend (`PARTNER_TRUST_WEIGHT`) plus
  ambiguity/urgency/novelty penalties, clamped to [0, 1]
- **Atomic snapshot persistence (G1 §7)** — `save_state()` / `load_state()` share the
  single JSON snapshot with the other reality-grounding modules (temp→rename, foreign
  sections preserved, validate-before-commit fail-soft) and prepare a Hindsight payload
- **Config hook** — optional `social_model` section in `thresholds.yaml` overrides
  alpha / intent_priors / confidence_samples / context_weights / prers_modulation_gain
  (fail-soft; section not defined yet)

Tests: `tests/reality_grounding/test_social_model.py`

## Reality Test — A1 Viability Gate (Phase 4.5)

`autonomy_core.reality_test` — A1 viability check before ACTIVATE step (G1 §3:
gates before `EffectGateway.execute()`; a failing factor never reaches execution).

- **`RealityTest.test(action_plan, state, ...)`** → `ViabilityResult` with the
  7-factor breakdown: prerequisites, PRERS coverage, stress (A_W/A_O/A_A),
  tool alignment, social alignment, ethical preemption, self-efficacy
- **Fail-closed gating** — missing hard dependencies (RealityTestingLayer,
  SocialModel, StressDetector, SOULManager) fail the factor; an ethical-check
  exception blocks. `blocking_factor` names the first failure in canonical
  order; `confidence` = fraction of factors passed (0.0–1.0 calibration)
- **Ethical preemption** — rewiring proposals are evaluated through the real
  `EthicsGate.evaluate()` against the current PRERS profile; general tool
  actions use a registry-based heuristic (destructive ops on ethical couplings,
  undeclared approvals, blocked couplings)
- **Gating contracts** — tool reliability via `get_tool_reliability()` (4.2),
  intent reliability via `get_intent_reliability()` (4.3), PRERS-11 signature
  via SOULManager (4.4), 3-channel stress via StressDetector (4.6)
- **Config hook** — optional `reality_test` section in `thresholds.yaml`
  overrides the 7 factor thresholds (fail-soft; section not defined yet —
  invalid values fall back per-key with a `config_warnings` entry)
- **Interim self-efficacy** — without an injected SelfEfficacyTracker (Phase
  4.8) the factor passes neutrally rather than gating out all actions

Tests: `tests/reality_grounding/test_reality_test.py`

## Coupling Stress Detector — 3-Channel (Phase 4.6)

`autonomy_core.stress` — extends the legacy variance-based `StressDetector`
(kept intact for backward compatibility) with `CouplingStressDetector`:

- **3-channel architecture** — A_W (tool), A_O (social), A_A (identity/SOUL).
  Channel levels are coupling-grounded: A_W from
  `RealityTestingLayer.get_coupling_quality_report()` (1 − min tool reliability,
  A↔W prediction error), A_O from `SocialModel.get_social_coupling_report()`
  (same shape over intents), A_A from `SOULManager.measure_signature_drift()`
  (signature cosine distance). All upstreams optional and fail-soft (missing
  module → level 0.0; with none wired the detector degrades to the legacy
  variance behavior).
- **`StressEvent` (G1 §5)** — frozen dataclass (`voice_id`, `channel`, `level`,
  `timestamp`, `context`, `source_module`) emitted when a channel crosses its
  effective threshold; appended as JSONL to `~/.config/eidos/stress_events.jsonl`
  (rotating, 10k entries) for the Phase 5 VoiceSafetyMonitor.
  `read_stress_events_file()` is the reader helper.
- **Voice attribution** — every event carries a `voice_id` (explicit argument,
  `context['voice_id']`, or the detector's default voice).
- **Priority resolution** — A_A > A_W > A_O: identity stress dominates the
  resolved source even when another channel has a higher raw level.
- **Cooldown / anti-flapping** — per-channel minimum interval between emitted
  events (`cooldown_seconds`, default 30); suppressed crossings are counted.
- **Threshold modulation** — SOULManager `get_evolution_modulation()`
  `stress_threshold_mod` (per channel, [0.8, 1.0]) and the active voice's
  `threshold_scale` scale effective thresholds.
- **ARC-AGI-3 metric** — `record_action()` / `record_valence()` feed
  `ArcAgi3Metric`; the report includes
  `actions_per_unit_valence_improvement`, `efficiency_ratio` and an
  `efficient` flag against `arc_agi3.efficiency_threshold`.
- **Voice profile updates (4.6.9)** — `voice_profiles` section in
  `config/stress_detector.yaml` (Erika PRER-5 boost, etc.) exposed via
  `get_voice_profile()` / `apply_voice_profile_update()`.
- **StateVector contract (G1 §4)** — `sync_to_state_vector()` writes
  `StateVector.stress_3channel` (levels, thresholds, active flags, dominant
  channel) plus `stress_level` / `stress_source`.
- **Legacy integration** — `get_stress_breakdown()` preserves its keys and
  overlays coupling levels into `channels[*].level` when upstreams are wired
  (consumed by RealityTest 4.5 stress factor); `detect()` falls through to the
  parent implementation with no upstreams.

Tests: `tests/reality_grounding/test_stress_detector.py`

## Rumination & Self-Efficacy (Phase 4.12)

`autonomy_core.rumination` / `autonomy_core.self_efficacy` — stuck-loop
detection and Bandura self-efficacy (PHASE4_KANBAN.md §12, 4.12.1-4.12.6):

- **RuminationDetector** — detects stuck thought loops in an apperception
  history of ThoughtVector-shaped records (duck-typed: objects or mappings;
  no cross-service import, ADR 003). A loop requires repetition (mean
  pairwise cosine similarity ≥ 0.7) **plus** a disengagement-failure signal
  (low `ground_alignment` ≤ 0.3, high `persistence` ≥ 0.7, or negative
  affect from the SystemState); a well-grounded, decaying recurrent thought
  is focused attention, not rumination. `detect(state,
  apperception_history)` → `RuminationResult(detected, severity, pattern)`
  with per-signal scores; `observe()` maintains the rolling window
  (default 10). Severity blends the signals (0.45 repetition / 0.25 ground /
  0.15 persistence / 0.15 affect).
- **SelfEfficacyTracker** — Bandura four-source efficacy model: mastery
  experiences (most potent, EWMA α=0.1), vicarious experiences and verbal
  persuasion (credibility-scaled), physiological states (global; high
  arousal/stress interpreted debilitatively). Per-domain efficacy belief =
  weighted blend (mastery 0.45 / vicarious 0.25 / verbal 0.15 /
  physiological 0.15); unobserved sources and domains hold the neutral
  prior 0.5, so a fresh tracker neither blocks nor boosts.
  `update_mastery()` / `update_vicarious()` / `update_verbal_persuasion()` /
  `update_physiological()`; `get_mastery(domain)` (RealityTest factor-7
  contract) and `get_mastery_score()` (mean across domains).
- **RealityTest factor 7 (4.12.5)** — wire via
  `RealityTest(self_efficacy_tracker=...)`: actions on domains with
  sustained negative evidence fall below `self_efficacy_threshold` (0.3)
  and are blocked; untracked tools pass on the neutral prior.
- **Stress A_A channel (4.12.5)** — `CouplingStressDetector(
  self_efficacy_tracker=..., rumination_detector=...)`: A_A level is
  max(signature drift, low-mastery ramp, rumination severity). The ramp is
  zero at/above `self_efficacy.mastery_threshold` (stress_detector.yaml)
  and 1.0 at mastery 0.0; emitted A_A events carry
  `self_efficacy_score` / `rumination_detected` / `rumination_severity` /
  `rumination_pattern` context for true-upstream attribution.
- **StateVector contract (G1 §4)** — `sync_to_state_vector()` writes
  `StateVector.rumination_status` and `StateVector.self_efficacy_scores`.
- **Persistence (G1 §7)** — `save_state()` / `load_state()` for both modules
  share the `~/.config/eidos/reality_grounding/snapshot_<session_id>.json`
  file (`rumination.history` / `self_efficacy.mastery_scores` sections,
  atomic temp → rename, foreign sections preserved, fail-soft loads) and
  prepare Hindsight payloads for `hindsight_retain`.
- **Config hooks (Phase 4.1, fail-soft)** — `rumination` and `self_efficacy`
  sections in thresholds.yaml (window/thresholds/weights; alpha/prior/
  source_weights) with per-key fallback + `config_warnings`.

Tests: `tests/reality_grounding/test_rumination.py`,
`tests/reality_grounding/test_self_efficacy.py`

## Coupling Monitor & Factory (Phase 4.13)

`autonomy_core.coupling_monitor` / `autonomy_core.coupling_factory` —
formation tracking and typed coupling creation (PHASE4_KANBAN.md §4.13):

- **CouplingMonitor** — tracks formation rate (rolling 24 h window), valence
  EWMA + gradient, and per-channel stress (A_W / A_O / A_A) for every
  coupling. `record_formation(coupling_id, valence)` /
  `record_stress(coupling_id, channel, level)` feed
  `get_leading_coupling()` → `CouplingState` — the MOTIVE-step feed
  (G1 §4, wired by 4.15.8). Stress aggregation follows the Phase 4.6
  priority resolution A_A > A_W > A_O. `get_formation_rate()` returns the
  legacy-compatible aggregate dict (`rate_per_hour` / `idle_hours` /
  `count` / `is_atrophying`) consumed by `teleological_persistence`;
  `get_coupling_formation_rate()` returns per-coupling floats.
- **Priority resolution (§4.13.4)** —
  `priority = formation_rate × |valence| × (1 − stress)`;
  `rank_couplings()` / `get_leading_coupling()` resolve deterministically
  (tie-break: rate, valence, id).
- **Formation health bands** — `classify_formation()` maps rates to
  critical / warning / stable / healthy from thresholds.yaml
  `formation_thresholds` (G1 §1 single source).
- **CouplingFactory** — creates typed couplings (`tool` → A_W, `social` →
  A_O, `identity` → A_A, `epistemic` → A_W; the 3-channel model has no
  dedicated epistemic channel) with per-kind defaults from thresholds.yaml
  `coupling_types` (new section; built-in mirrors as fail-soft fallback).
  Creation-only — execution stays with EffectGateway (4.9, G1 §2).
- **StateVector sync (G1 §4)** — `sync_to_state_vector()` writes
  `coupling_formation_rate` (aggregate) and `active_couplings`
  ({id: priority} for priority > 0).

Tests: `tests/reality_grounding/test_coupling_monitor.py`,
`tests/reality_grounding/test_coupling_factory.py`

## Tick Integration — Full Phase 4 Loop (Phase 4.15)

`autonomy_core/phase4_tick.py` wires ALL Phase 4 modules into a single
tick loop (`Phase4TickLoop.run_tick()`), wired by `tick.create_core()` and
dispatched from `tick.run_tick()` when attached to the core.

Step order and G1 §8 budgets (per-step + 36s total, abort-isolated):

| Step | Budget | Modules |
|---|---|---|
| PERCEIVE | 5000ms | `CouplingStressDetector` 3-channel (4.6), apperception vector via RPC (G1 §4, stale-vector fallback), `RealityTestingLayer` read (4.2), `SocialModel` read (4.3), `RuminationDetector` observe/detect (4.12), `SelfEfficacyTracker` physiological update |
| PREDICT | 8000ms | predict-learn service `PredictStep` RPC (horizon=5 service-side, 4.8), JSON-safe candidates from the agenda |
| MOTIVE | 2000ms | `CouplingMonitor.get_leading_coupling()` (4.13) + `MotiveHierarchy.select_leading()` |
| GOAL | 3000ms | `AutonomousGoalGenerator` + `GoalPursuitMonitor.evaluate_all` + `AgendaEngine` reprioritize/evaluate_and_decide |
| REALITY_TEST | 3000ms | `RealityTest` 7-factor A1 gate (4.5) — **before** ACTIVATE; fail = no effect execution (G1 §3) |
| ACTIVATE | 10000ms | `EffectGateway.execute()` as the mandatory single execution path (4.9/4.10); post-execution wiring: `execute_and_measure` (A↔W), `observe_outcome` (A↔O), `update_mastery` (Bandura), coupling-monitor formation |
| LEARN | 5000ms | `ContinualLearning` via predict-learn `continual_step` RPC (4.8), `MeaningEngine` episode processing, teleological tick-end snapshot (G1 §7) |
| DREAM | async | trigger + delegation to the identity service (4.15.10); deep integration is Phase 4.16 scope |

**StateVector contract (G1 §4):** every tick starts with a fresh
`StateVectorPersistence.load()` and ends with a write-back —
`stress_3channel`, `apperception_vector`, `reality_testing_state`,
`social_model_state`, `rumination_status`, `self_efficacy_scores` (all new
or existing fields), plus coupling/motive/teleological state and an atomic
persistence save (G1 §7).

**Fail-closed semantics:** actions execute ONLY through EffectGateway
(ToolRegistry → ThreeFilter → ResourceBudget → approval → Hermes bridge;
no reflexd/direct path exists on the loop). Without a SOULManager the
`prers_coverage` factor fails closed — actions stay non-viable until the
identity wiring lands (Phase 4.16). Intents without an assigned T1 tool are
skipped (no executable plan, no bypass).

**Fail-soft periphery:** apperception RPC failure keeps the last vector;
predict/continual RPC errors are recorded per-step without breaking the
tick; a failing dream handler never fails the tick.

Tests: `tests/integration/test_phase4_tick_integration.py` (29 E2E tests,
87% module coverage)

## Counterfactual Patch & Mayumi Review (Phase 4.11)

`autonomy_core/counterfactual.py` — **CounterfactualPatch**: generates
counterfactual alternatives of an action plan and ranks them by expected
free energy.

| Method | Contract |
|---|---|
| `generate_counterfactuals(action_plan, state, n=5)` | `n` deterministic variants (skip / soften / intensify / delay / reverse / sandbox / approval / selective, cycled + seeded jitter); the source plan is never mutated |
| `evaluate_counterfactual(plan, state)` | `EvaluationResult` — valence / risk / ethical scores + `ExpectedFreeEnergy` decomposition via the 4.8 forward model (`build_forward_model` + 53-dim `SurfaceEncoder`) |
| `rank_counterfactuals(plans, state)` | sorted by `G` ascending; plans below the ethical demotion floor (0.25) are pushed to the end (fail-closed); ranks assigned 0..n-1 |

Ranking uses the canonical Phase 4.14 in-service
`expected_free_energy.ExpectedFreeEnergy` (`G = pragmatic risk + epistemic
ambiguity`, ambiguity floor 0.1); a predict-learn 4.8 EFE instance is
accepted interchangeably (identical decomposition — contract-tested).
`predict_learn` is a fail-soft import: without it, built-in surrogate
forward model + 10-dim encoder stand in (standalone checkouts keep working).

`identity/mayumi_review.py` — **MayumiReview** (G1 §6): meta-coupling review
of rewiring proposals before application (Phase 5:
`RewiringController.propose_rewire()` calls `review_rewire_proposal()` first).

- `RewireProposal`: `proposal_id`, `coupling_id`, `change_type`,
  `current/proposed_strength`, `rationale`, `ethical_A_O_impact`, `voice_id`.
- `review_rewire_proposal(proposal, soul_manager, stress_detector)` →
  `ReviewResult` (`approve` / `modify` / `reject`, `modified_proposal`,
  `confidence`, `reasoning`, `prers_modulation`).
- **Hard floor:** `ethical_A_O_impact < -0.5` → reject (G4).
- **Safety rules:** strengthening `ethical_A_O` always approves; weakening it
  under high A_O stress (≥ 0.6) rejects, otherwise modifies (dampened to half
  the change).
- **Score path:** `0.5·impact + 0.25·(1-|Δ|) + 0.15·(1-stress) + 0.10·PRER-7`
  → approve ≥ 0.5, modify ≥ 0.25, else reject (thresholds mirror
  `thresholds.yaml` `mayumi:` section).
- **PRERS modulation (PRER-7 / PRER-9, indices from the canonical
  `eidos_shared.types.PRERS_DIMENSIONS`):** PRER-7 boosts approval confidence;
  PRER-9 scales thresholds (caution). Read from `SOULManager.get_signature()`
  fail-soft (neutral 1/√11); stress levels read read-only from
  `CouplingStressDetector.compute_channel_levels()`.
- **Rate limit:** ≤ 1 approval per coupling per hour (thresholds.yaml
  `mayumi.rate_limit_per_hour`); excess approvals downgrade to modify.
- The Phase 4.11 `RewireProposal` is distinct from the legacy Phase 2
  `identity.rewiring.RewireProposal` (untouched for backward compat).

Tests: `tests/reality_grounding/test_counterfactual.py` (54 tests, 96%
module coverage) + `identity/tests/test_mayumi_review.py` (49 tests, 99%
module coverage)

## Installation

```bash
uv sync --dev
```

## Running Tests

```bash
uv run pytest tests/ -v
uv run ruff check .
uv run mypy autonomy_core
```

## Systemd Service

```bash
systemctl --user enable --now autonomy-core.timer
```

The timer triggers every 30 seconds (`OnCalendar=*:0/30`).