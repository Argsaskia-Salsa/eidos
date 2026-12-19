# Phase 8B Gap Closure — Decision Record & Delivery Report

**Phase:** 8B — Gap Closure (card t_fc788b5c)
**Owner:** Pixie (Exploratory_A_W)
**Status:** ✅ DELIVERED — P0/P1 scripts, write_queue (P1), Harness2 → evals/, equivalence checks; P2 tier + residuals routed to follow-up cards
**Executed:** 2026-12-19
**Gate verification:** (a) Honoka operational verification t_8a7442c2 — done, all 3 launch blockers verified operationally (commit 737ed73); (b) Captain launch-criteria approval — recorded 2026-12-18 22:20 EET (t_00b40575 done, doc @ 2f92b14); card received explicit operator unblock (status todo → promoted → claimed, run 523). Three-Filter applied per epic.

---

## 1. P0/P1 Scripts Migration — verdicts

Source: `/home/erika/projects/tmp/coupling-architecture/scripts/`. Method per row: audit overlap against eidos target FIRST (Sheckley-1), then port-with-TDD or record a documented verdict. No literal copies of legacy imports/paths.

| Priority | Script | Verdict | Evidence / delivery |
|----------|--------|---------|---------------------|
| P0 | autonomous_core_daemon.py | **COVERED — no port** | `autonomy-core.service` ExecStart=`python -m autonomy_core` → `tick.main()` + `autonomy-core.timer`; audit #24 (daemon DEPRECATE/replaced). Legacy file is a thin shim over the deprecated monolith with hardcoded legacy sys.path — no genuine entry gap. |
| P1 | apply_counterfactual.py | **COVERED — no port** | eidos apply path = `identity/rewire_integration.py` (propose → ARC-AGI ethics gate → apply, dream-cycle driven, Phase 7.4/7.5). The legacy CLI applied pending counterfactual proposals UNGATED to SOUL.md + VOICE_COUPLING_MAP — porting it as-is would bypass the ethics gate (Sheckley-1 violation). Manual gated-apply CLI, if wanted, is a new scoped request. |
| P1 | capture_baseline.py | **COVERED — no port** | `autonomy_core.prers_baseline_collector --once/--daemon` + `prers-baseline.timer` (hourly) + state file + backups + LB-03 `PRERS_BASELINE_LAST_UPDATE` metric. Legacy script captured AutonomousExecutor A/B-comparison metrics — that experiment is closed. |
| P1 | pre_session_inject.py | **PORTED** ✅ `ad0cef0` | `services/identity/scripts/pre_session_inject.py` — merged multi-voice identity.md for `~/.hermes/session_context/`. Deviations: deterministic header (session_inject idempotency invariant), UTF-8-safe cap, /11 PRERS coverage, six voices (Mayumi included), eidos_shared Voice. 12 tests. |
| P1 | pre_session_inject overlap check | session_inject.py = per-voice Phase 5.8 summarization; the ACROSS-voice merge was the genuine gap — port complements, does not duplicate. |
| P1 | update_soul_md.py | **PORTED** ✅ `ad0cef0` | `services/identity/scripts/update_soul_md.py` — SOUL.md nightly refresh CLI via SOULManager (day-stable `soul_refresh:` entries, dedup-by-day, read-only dry-run, fail-soft drift). Dream cycle already applies evolution updates (dream.py `soul_manager.save`); this is the operational refresh/recovery path. 7 tests. |
| P1 | validate_psychometrics.py | **COVERED — no port** | `python -m prers_service.validation --sessions … --fail-on-regression` (6.12.5 CI gate: α/ω/SEM/IRT/DIF/ICC + md/json reports) + `python -m autonomy_core.psychometric weekly-run` + `psychometric-validation.timer`. Legacy 41KB script's standard-by-standard surface is superseded by the Phase 6 port (audit #15 equivalence confirmed below). |
| P1 | sync_hermes_scripts.py | **PORTED (adapted)** ✅ `ad0cef0` | `hermes/scripts/sync_scripts.py` — eidos manifest (service scripts → `~/.hermes/scripts`), working `--dry-run`/`--check` (legacy silently ignored `--dry-run`, making the cron drift check vacuous), `--list`, drift gate exit 1. 14 tests (`tests/hermes/`). |
| P1 | cron_health_monitor.py | **DELIVERED by Honoka** | `services/autonomy-core/scripts/cron_health_monitor.py` + systemd service/timer/check, `cron_job_health` on :9092/metrics (commit 737ed73, cards t_8a7442c2/t_1d4283cc). Legacy root script deprecated. |
| P1 | test_llm_endpoint.py | **PORTED (adapted)** ✅ `ad0cef0` | `services/eidos-gateway/scripts/health_check.py` — gateway `/health` + `/metrics` probe, optional `--upstream` provider check (legacy .env parity), exit 0/1/2, env validated before any network call. 13 tests. |
| P1 | reread.py / rethink.py | **NOT PORTABLE — wiki-self practice deprecated** | Gate verdict recorded by t_77190372 (2026-12-19): wiki-self introspection dormant ~7 weeks (last diary 2026-10-17, last commit 2026-10-31 "Session save: Phase F complete"); source project archived (repo moved to `projects/tmp/`, main dir is an installed-package layout, `coupling-architecture.7z` exists); zero consumers (no cron/eidos/hermes references — wiki crons target `~/wiki` via development-wiki-okf, not `~/wiki-self`); eidos-native introspection covers the role (`identity/postmortem.py` `_format_for_wiki`, `dream.py`, `offline_crystallization.py`, `mental_model_audit.py`, `soul_manager.py`). Porting dead CLIs into launch-critical identity = Watchbird. Reversal path: if Captain revives the practice, reopen t_77190372 — sources are stdlib-only, port remains cheap. |
| P1 | smoke_b12.py | **NOT PORTABLE — documented** | Tests the B6 deliberation→decision_log flow; audit #5: decision_log experiment CLOSED (DEPRECATE). eidos equivalent coverage exists: LB-02 approval flow (32 unit tests + Honoka 16 CLI checks) + `.github/workflows/smoke.yml` CI gate. Porting a smoke test for a deprecated subsystem = Watchbird. |

**Wave 1 commit:** `ad0cef0` (8 files, +1902; 52 new tests: identity 25, gateway 13, sync 14).

---

## 2. Harness2 → evals/ — DELIVERED ✅ `d579ed7`

- `evals/harness2/` — full package (11 modules + `benchmarks/`, `proposers/`, `prompts/`), internal imports rewritten `harness2.*`; zero legacy imports remain (lint-tested).
- `evals/harness2/_compat.py` — import compatibility layer. Mapping: `types`→eidos_shared; `governance.three_filter`/`tool_registry`→`autonomy_core.governance` (types.py holds all validator symbols); `budget`→evals-local BudgetManager shim (runtime authority = EffectGateway, audit #3); `state_vector`→`autonomy_core.state` (persistence load, fresh-StateVector fallback); `hindsight_integration`→NullHindsight + `set_hindsight_adapter()` hook (plugin API is async; sync adapter = follow-up); `llm_gateway`→loud shim (`Harness2LLMUnavailable` — no fabricated completions); `forward_model.base`→ForwardFeatures dataclass (22 fields, 21-numeric `to_array()`) + registry wrapping `predict_learn.ForwardModel` with neutral stub fallback; `autonomy.AutonomousCore`→lazy adapter over `autonomy_core.tick.create_core()` (legacy kwargs ignored; `autonomous_tick()` proxies to the real DI core).
- Sheckley-1 rule enforced in _compat: every stand-in fails loud or degrades to an inert null object.
- `evals/paperbench/verification.py` — migrated as **FROZEN legacy reference** (39 function-local legacy imports; module imports cleanly; routines verify coupling-arch subsystems several of which are deprecated in eidos — adapting the gauntlet is a follow-up; README known-gap #6).
- Runnable: `cd evals && uv run python -m harness2.executor` (init smoke verified in tests).
- **.gitignore decision:** experiment infra = tracked code; result corpora ignored (`evals/**/results/`, `evals/**/runs/`). Legacy results corpus not migrated.
- Tests: 30 (`evals/tests/test_harness2_migration.py`).

---

## 3. Module migrations (audit 8487d2f)

| Module | Audit decision | 8B outcome |
|--------|----------------|------------|
| `write_queue.py` (590, P1) | MIGRATE → temporal-store | **DELIVERED** ✅ `e8457ec` — `temporal_store/write_queue.py` + 17 tests (suite 48/48). SQLite persistence-before-queue, exponential-backoff retry, dead-letter JSONL + `backfill_dead_letter()`, `load_pending()` backlog reload, backpressure with stranded-row removal. Deviations: temporal store is PRIMARY (hindsight-only success ≠ processed — legacy "at least one sink" semantics silently lost the temporal fact); `load_pending` dedup vs in-memory queue (**fixes latent double-write bug in the reference**); ISO `occurred_at` → datetime for eidos `write_fact`; `correlation_id` stays in the queue row; paths `~/.config/eidos/{write_queue.db,dead_letter.jsonl}` with `EIDOS_*` env overrides (COUPLING_* fallback). Follow-up: hindsight plugin may adopt the queue to replace its fire-and-forget `retain_with_dual_write`. |
| `subjectivity_report.py` (626, P2) | MIGRATE → autonomy-core/scripts | ROUTINED → t_db5e4462 |
| `skill_validate_lesson.py` (443, P2) | MIGRATE → hermes/plugins/hindsight | **DELIVERED** ✅ `31b205e` — `hermes/plugins/hindsight/lesson_gate.py`: 5-check quality gate (citations, falsifiability, non-triviality, consistency, actionability) + weighted score + rejected-lessons JSONL audit trail. Integration: `hindsight_validate_lesson` dry-run tool + opt-in `validate` flag on `hindsight_retain` (turn-level auto-retain deliberately NOT gated — Sheckley-1). Adaptations: SOULManager → optional `evolution_provider`; `file:line` citation bug fixed; `$HINDSIGHT_REJECTED_LESSONS_LOG` override. Also repaired the plugin test suite (was unrunnable in every venv): lost conftest stub contract recreated, dual-write fact_id/hash mixup fixed. 30 new tests, suite 55 passed. Residual: `test_provider.py` FakeClient harness never committed → follow-up card. |
| `validation_phase_4.py` (395) + `validation_living_docs.py` (274) (P2) | MIGRATE → evals/ | ROUTINED → t_e773d3cb (card carries Sheckley-1 instruction: adapt routines to eidos-native behavior or mark frozen-with-loud-failure; paperbench precedent) |
| `safety_monitor.py` (476, P2) | MIGRATE — verify phi_monitor/stress equivalence FIRST | **GAP CONFIRMED** → t_51b81c57 (priority 65). Verification: `phi_monitor.py` = φ computation; `stress.py` = stress channels; grep oscillation/coherence_collapse/goal_explosion/ADVISORY_ONLY across services/+shared/ → zero real hits (only vendored scipy). The external oscillation/chaos observer (T9.2) is genuinely absent. Migration must keep the observe-only boundary and wire alerts into LB-03 metrics. |

---

## 4. Equivalence checks (audit verify-in-8B set)

| Legacy module | eidos replacement | Verdict |
|---------------|-------------------|---------|
| `statistical_tests.py` (387) | `prers_service/reliability.py` (ReliabilityAnalyzer, bootstrap CI), `test_battery.py`, `validation.py` (α/ω/SEM/IRT/DIF/ICC superset) | **EQUIVALENT** — DEPRECATE confirmed |
| `validation_metrics.py` (195) | prers-service suite: entropy (`items.py` formation_entropy), trends (`dashboard.py` 6.7.5 assessment-history JSONL), dimension validation (`validation.py`) | **PARTIAL** — residual: goal-source entropy + PRERS-balance metrics not ported. No launch impact (audit); recorded as residual, DEPRECATE acceptable for operational metrics |
| `validation_report.py` (312) | `dashboard.py` trend store + `validation.py generate_validation_report` (md+json, CI-friendly exit codes) | **EQUIVALENT** — DEPRECATE confirmed |
| `embedding_model.py` (213) | Hindsight plugin owns embeddings (embedded client, `client.py`/`config_schema.py`/`embedded.py`) | **EQUIVALENT for runtime** — `EmbeddedApperceptionMixin` unused in eidos runtime (PerceiveStep uses apperception RPC); DEPRECATE confirmed |
| `coupling_log.py` (205) | `coupling_monitor.py` (rolling formation-event buffer, formation_rate/count/last) + LB-03 metrics | **PARTIAL** — formation telemetry present; durable append-only topology CHANGE log not migrated. Audit instruction "if not → revisit as observability gap": recorded as residual (no launch impact); revisit only if a consumer needs the change log |

---

## 5. Out-of-scope items → routed (Captain decisions now resolved)

| Item | Decision status | Routing |
|------|-----------------|---------|
| `reward_model.py` (Decision #1) | **B — embed in predict-learn** (2026-12-18, owner Pixie) | t_b4c611e5 |
| `contract_loader.py` + `composition_validator.py` (Decision #2) | **MIGRATE** (replacement NOT confirmed — verify gaps first) | t_29656bcd |
| Deferred with rationale (audit): body_autonomy (stackchan stub), label_ui, uways_profiling (Erika confirm), autoresearch | remain deferred | no action |

---

## 6. Follow-up cards created (parents = t_fc788b5c)

| Card | Scope | Priority |
|------|-------|----------|
| t_db5e4462 | subjectivity_report → autonomy-core/scripts (P2) | 60 |
| t_6f2c86e1 | skill_validate_lesson → hermes/plugins/hindsight (P2) | 60 ✅ DELIVERED `31b205e` |
| t_e773d3cb | validation_phase_4 + validation_living_docs → evals/ (P2) | 60 |
| t_51b81c57 | safety_monitor → autonomy-core (P2, gap confirmed) | 65 |
| t_77190372 | reread/rethink → identity/scripts (P1 residual, wiki-self verify-first) | 65 |
| t_b4c611e5 | reward_model → predict-learn embed (Captain #1) | 70 |
| t_29656bcd | contract_loader + composition_validator → governance (Captain #2) | 70 |

> **Follow-up status (2026-12-19):** `t_51b81c57` DELIVERED — safety_monitor ported as
> `autonomy_core/safety_monitor.py` (T9.2 external observer: oscillation / prolonged stress /
> goal explosion / rejection escalation / coherence collapse / ethical decay; observe-only S2
> boundary — legacy state_store write dropped; injectable clock + letter-writer adapting
> `future_letters.notes.append_letter`; CLI `python -m autonomy_core.safety_monitor` runs
> outside the tick loop). LB-03 wiring: `eidos_safety_alerts_total` / `eidos_safety_level` /
> `eidos_safety_letters_total` + `eidos-safety` alert group (SafetyMonitorEscalation) in
> platform/prometheus/alerts.yml. 42 new tests; autonomy-core suite green at delivery.

## 7. Commits

| Commit | Content | Tests |
|--------|---------|-------|
| `ad0cef0` | scripts wave 1: identity CLIs (pre_session_inject, update_soul_md), gateway health_check, hermes sync_scripts | 52 new |
| `e8457ec` | write_queue → temporal-store (P1) | 17 new (suite 48/48) |
| `d579ed7` | harness2 → evals/ + paperbench frozen reference + .gitignore + README | 30 new |
| (this doc) | 8B closure decision record | — |

**Suite status at completion:** temporal-store 48/48, eidos-gateway 36/36, evals 30/30, identity new tests 25/25 (suite has 12 pre-existing failures tracked outside CI per ci.yml comment).

---

*Executed by Pixie (Exploratory_A_W) under Phase 8B governance — 2026-12-19. Three-Filter on every epic; Sheckley-1 verify-before-port on every script; no legacy imports or hardcoded legacy paths in any delivered file.*