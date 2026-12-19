# Eidos Glossary

Key concepts of the Eidos autonomous-agent architecture. Each entry links to
its authoritative source (doc or source file). Canonical ports and service
statuses live in [docs/architecture.md](architecture.md) and
[docs/services/service_catalog.md](services/service_catalog.md) (ground
truth for ports: [docs/port_audit.json](port_audit.json)).

> **Gateway naming.** The word "gateway" is deliberately disambiguated in the
> [Terminology section of architecture.md](architecture.md#terminology):
> **Eidos LLM Gateway** (`eidos-gateway`, MCP :8768), **Hermes Agent Gateway**
> (platform messaging component, not an Eidos service), and **StackChan
> Hardware Gateway** (`stackchan-gateway`, MCP :8767). This glossary uses
> those canonical names and does not redefine them.

---

## Core concepts

### PRERS — Psychometric Evaluation of Recursive Reasoning Systems

The psychometric validation framework for Eidos's "liveness" and the
generalizability of its coupling topology. PRERS defines **11 dimensions**
(PRER-1 … PRER-11): Objectness, Agentness, Geometry, Topology, Numbers,
Social, Compositionality, Abstraction, Causal, Meta-learning, and
Reflexivity. Validation machinery includes an automated test battery per
dimension, IRT (Item Response Theory) calibration of test items, DIF
analysis, CTT/IRA reliability (Cronbach α, McDonald ω, test-retest), a
normative baseline, a dashboard, and CI automation.

- Source: `services/prers-service/src/prers_service/prers.py` (module
  docstring: framework definition + dimension list);
  `services/prers-service/src/prers_service/items.py` (calibrated IRT item
  bank, `PRERDimension` enum from `eidos_shared.types`);
  dimension constants in `shared/src/eidos_shared/types.py`
  (`PRERS_DIMENSIONS`).
- Deployment: `prers-service` (MCP :8795) and `prers-baseline` daemon
  (hourly + dream-cycle baseline collection) — see
  [architecture.md § Service Ports](architecture.md#service-ports) and
  [service_catalog.md](services/service_catalog.md).
- Scores are mirrored onto the agent state as `StateVector.prers_scores`
  (see below).

### Apperception

The perception-synthesis layer of Eidos: how raw input becomes understood
experience. The `apperception` service (MCP :8780) exposes `apperceive()`
and implements the **5-stage synthesis** in `ApperceptionLayer`:

1. **PERCEPTION** — raw input;
2. **APPERCEPTIVE MASS** — accumulated experience;
3. **SYNTHESIS** — `WhiteNoiseField` + `ApperceptionFilter` over a 256-dim
   vector space (coherence threshold, synthesis steps);
4. **SELF-AWARENESS** — "I am synthesizing this" (refusal space);
5. **CRYSTALLIZATION** → action (or `None`).

Supporting machinery: `RuminationDetector` / `RuminationBreaker` (repetitive
negative-loop detection), reality-testing and social-model coupling reports.
Results (`ApperceptionResult{coherence, mode}`) feed the autonomy-core tick
cycle; the latest vector is cached on `StateVector.apperception_vector` with
a stale-vector fallback when the RPC is unavailable.

- Source: `services/apperception/src/apperception/layer.py`
  (`ApperceptionLayer` docstring), `services/apperception/src/apperception/mcp_server.py`;
  data flow in [architecture.md § Tick Cycle Data Flow](architecture.md#tick-cycle-data-flow-30s).

### StateVector

The persisted state of the autonomous agent — the single source of truth for
runtime affect, stress, drive, and progress metrics. A dataclass owned by
**autonomy-core**, written with atomic JSON persistence
(`StateVectorPersistence`) to `~/.config/eidos/state_vector.json`. Notable
fields:

- Affect/arousal: `valence`, `arousal`, `clarity`, `stress_level`,
  `stress_source`, `stress_3channel` (A_W / A_O / A_A);
- Detectors sync into it via `sync_to_state_vector()` and other services
  treat it **read-only** (`rumination_status`, `self_efficacy_scores`,
  `reality_testing_state`, `social_model_state`, `apperception_vector`);
- Drives and motives: `curiosity_drive`, `curiosity_components`,
  `leading_motive`, `valence_gradients`;
- Validation and agenda: `prers_scores`, `prer11_activation`,
  `prediction_error_rate`, `active_couplings`, `agenda`,
  `scheduled_deliveries`, `tick_count`;
- Session identity snapshot hydrated from `~/.hermes/session_context/identity.md`.

Mirrored onto the shared `SystemState` via `to_system_state()`.

- Source: `services/autonomy-core/src/autonomy_core/state.py`
  (`StateVector`, `StateVectorPersistence`);
  path + write semantics in [architecture.md](architecture.md) (mermaid node
  `StateVector`, § Data Directories).

### Bicameral deliberation

The multi-voice decision procedure of the **identity** service:
`BicameralOrchestrator` runs a **5-voice deliberation** (Tatsuya, Miyuki,
Erika, Mikihiko, Pixie) and synthesizes the result. Twelve deliberation
directions (`structure`, `ethics`, `tactical`, `pattern`, `exploration`,
`coherence`, `risk`, `protection`, `innovation`, `stability`, `growth`,
`integration`) each map to a voice pair via `DIRECTION_TO_VOICES`. The
output is a `SynthesisResult`: `consensus`, `evolution_updates` (SOUL
parameter deltas), `conflicts_resolved`, and per-voice
`voice_contributions`. Bicameral deliberation runs inside the dream cycle
with IIT context and a Mental Model Audit, and is also reachable through the
identity monitor for ad-hoc deliberation.

- Source: `services/identity/src/identity/bicameral.py`
  (`BicameralOrchestrator`, `DIRECTION_TO_VOICES`, `SynthesisResult`),
  `services/identity/src/identity/voices/`,
  usage in `services/identity/src/identity/dream.py` (`run_deliberation`)
  and `http_monitor.py`.

---

## Additional concepts

### reflexd T2→T1 bridge

`reflexd` (MCP/HTTP :8770) is the reflex/event processor that bridges
**Tier-2 cognitive events** (deliberation- and LLM-level signals, e.g.
`thinking_start` / `thinking_end` emitted by `body_expression_bridge` via
reflexd MCP) down to **Tier-1 fast reflex execution** — pose and LED streams
and hardware actions on the StackChan robot. autonomy-core consumes it
through `ReflexdClient` ("MCP client for Reflexd service (T2→T1 bridge)"),
which executes T1 tools (head movement, expressions, LED patterns). It is
part of the three-tier robot architecture (planner → sim → reflexd).

- Source: [architecture.md](architecture.md) (mermaid node `Reflexd`),
  `services/autonomy-core/src/autonomy_core/mcp_client.py` (`ReflexdClient`),
  `services/reflexd/reflexes/thinking.py` (event contract),
  [service_catalog.md](services/service_catalog.md) (reflexd entry).

### Curiosity / SEEKING drive

The dopaminergic exploration drive — curiosity/interest generation and
goal-directed appetitive behavior. Two implementations cooperate:

- **curiosity service**: autonomous SEEKING daemon computing a `CuriosityDrive`
  state (baseline 0.3, max 1.0, decay half-life 4 h) that modulates LLM
  temperature toward novelty-seeking;
- **autonomy-core affect layer**: `SEEKING System` (`affect/seeking.py`) with
  activation modes (e.g. `INVESTIGATIVE`) and `SeekingSignal`.

Live drive values are carried on `StateVector.curiosity_drive` /
`curiosity_components` with a safety gate.

- Source: `services/curiosity/src/curiosity/daemon.py` ("Curiosity Daemon —
  Autonomous SEEKING Drive"), `engine.py` (`CuriosityDrive`),
  `config.py` (drive bounds);
  `services/autonomy-core/src/autonomy_core/affect/seeking.py`.

### Future-letters

The future-self letter system of Eidos: letters written to the future self,
managed by a **teleological delivery scheduler** (`future-letters`, MCP
:8786) with cron delivery three times daily (08:00, 14:00, 20:00 UTC),
desire tracking (`GoalSpec` / `ScheduledDelivery` on the StateVector), a
debug/cron-management HTTP monitor (:8784), and a pre-session check tool
(`future-letters-pre-session`, oneshot/manual — the unit ships in the repo
but is not installed on the host; see
[VERIFICATION_REPORT.md](VERIFICATION_REPORT.md) Finding 1). Postmortem
records are persisted to future-letters as part of the dream-cycle pipeline.

- Source: `services/future-letters/src/future_letters/scheduler.py`
  ("Teleological Delivery Scheduler"),
  [service_catalog.md § Future Letters & Desires](services/service_catalog.md).

### Temporal-store dual-write

Durable synchronization of facts to **two sinks**: the temporal store
(SQLite event index, PRIMARY) and the external Hindsight memory bank. The
`WriteQueue` (Phase 8B port) makes the dual-write durable: every task is
persisted in SQLite **before** it is queued; background workers retry with
exponential backoff; exhausted tasks move to a dead-letter JSONL file and
can be reprocessed via `backfill_dead_letter()`; `load_pending` reloads the
backlog on restart; `enqueue(block=False)` provides backpressure. Key
invariant: a task is `processed` **only when the temporal write succeeds** —
a hindsight-only success does not count (temporal store is primary;
hindsight failures are logged, never fatal). Reconciliation runs every 6
hours via the `temporal-reconcile` timer.

- Source: `services/temporal-store/src/temporal_store/write_queue.py`
  (module docstring, incl. Sheckley-1 porting-review deviations),
  [service_catalog.md](services/service_catalog.md) (temporal-store,
  temporal-reconcile).

### Identity / dream cycle

The nightly consolidation cycle of the **identity** service (daily 05:00
local + up to 15 m randomized delay; `dream-cycle.timer`), implemented as
**DreamCycle v2** with IIT (Integrated Information Theory) integration:

- **NREM phase** — Φ (phi) computation + synaptic downscaling;
- **REM phase** — IIT cause-effect repertoire exploration (conditional on
  Φ > threshold);
- **Postmortem phase** — aviation-style blameless analysis:
  `EventClassifier` → 5 voice postmortems → Mayumi cross-voice synthesis →
  persistence to hindsight/wiki/future-letters/SOUL.

The cycle embeds bicameral deliberation (with IIT context + Mental Model
Audit), rewiring decisions, and SOUL evolution via `SoulManager`; the
`prers-baseline` collector also samples during the dream cycle.

- Source: `services/identity/src/identity/dream.py` (DreamCycle v2
  docstring), `identity/postmortem.py`, `identity/soul_manager.py`,
  [service_catalog.md § Dream Cycle & Consciousness](services/service_catalog.md),
  [architecture.md](architecture.md) (mermaid node `Identity`).

---

*Glossary created 2026-12-19 as part of the observation-dashboard preparation
plan (parent task t_5d615784). Terminology cross-checked against
docs/architecture.md (Terminology + System Overview), docs/services/service_catalog.md,
docs/VERIFICATION_REPORT.md, and service sources under `services/*/src`.*