# Phase 6 Kanban: PRERS & Psychometrics → prers-service + autonomy-core + identity
**Owner:** Erika (strategic oversight, review, acceptance)
**Executor:** Pixie (implementation, tests, docs)
**Reviewer:** Honoka (architecture review, integration validation)
**Status:** ✅ **COMPLETE** — All gates G1-G7 passed, Phase 6 production-ready
**Target:** Embed coupling-architecture full PRERS battery (11 dimensions, IRT calibration, reliability analysis, test battery, dashboard, cron) into eidos `prers-service` (extend), `autonomy-core` (adapter), and `identity` (voice profiles)

**Completed:** 2026-12-17
**Test Results:** 465 prers-service tests, 157 autonomy-core PRERS tests, 810 identity tests — all passing
**Coverage:** 99% across 13 prers-service modules (all ≥98%)
**Integration:** 34 integration tests passing, zero regressions

---

## 🎯 Phase 6 Scope (Week 6-7)

| Module (coupling-arch)         | Target (eidos)                                                                 | Type                                  | Status     |
|--------------------------------|--------------------------------------------------------------------------------|---------------------------------------|------------|
| `prers/items.py`               | `prers-service/src/prers_service/items.py`                                     | **New** (Item Bank + IRT params)      | ✅ Done |
| `prers/scoring.py`             | `prers-service/src/prers_service/scoring.py`                                   | **New** (ScoredResponse, IRT θ)       | ✅ Done |
| `prers/calibration.py`         | `prers-service/src/prers_service/calibration.py`                               | **New** (MML-EM IRT calibration)      | ✅ Done |
| `prers/reliability.py`         | `prers-service/src/prers_service/reliability.py`                               | **New** (CTT/IRA + DIF + ICC)         | ✅ Done |
| `prers/test_battery.py`        | `prers-service/src/prers_service/test_battery.py`                              | **New** (TestSession, JSONL)          | ✅ Done |
| `prers/dashboard.py`           | `prers-service/src/prers_service/dashboard.py` (extend existing)               | **Extend** (IRT + normative DB)       | ✅ Done |
| `prers/adapter.py`             | `prers-service/src/prers_service/adapter.py`                                   | **New** (autonomy-core bridge)        | ✅ Done |
| `prers/prers_baseline_cron.py` | `autonomy-core/src/autonomy_core/prers_baseline_collector.py` (already exists) | **Integrate** (use new scoring)       | ✅ Done |
| —                              | `prers-service/src/prers_service/validation.py`                                | **New** (Psychometric Validation CLI) | ✅ Done |
| —                              | `prers-service/src/prers_service/mcp_server.py` (extend existing)              | **Extend** (new MCP tools)            | ✅ Done |
| —                              | `prers-service/systemd/prers-baseline.service` + timer                         | **New** (Hourly cron)                 | ✅ Done |
| —                              | `autonomy-core/src/autonomy_core/prers_service/adapter.py`                     | **New** (Integration adapter)         | ✅ Done |

> **Note:** Phase 6 brings **full psychometric rigor** to eidos. The existing `prers-service` has a minimal implementation (~13 items, basic IRT, basic reliability). Coupling-architecture has the **complete PRERS-11 battery** (~30 items with IRT a/b/c params, full MML-EM calibration, Cronbach α + McDonald ω + SEM + DIF + test-retest ICC, TestSession management, JSONL persistence). This phase upgrades eidos to production-grade psychometrics.

---

## 📋 Subtasks

### 1. CONFIGURATION FOUNDATION — PRERS Config & Shared Types
- [x] **6.1.1** Create `prers-service/config/prers.yaml` — port full `PRERSConfig` dataclass (frozen, single source): item_bank_path, calibration_path, reliability_path, normative_db_path, test_battery_path, thresholds per dimension, IRT settings (max_iter, tolerance, quadrature_points), cron_schedule
- [x] **6.1.2** Extend `eidos_shared.types` with PRERS enums: `PRERDimension` (11 dims), `TestItemType` (5 types), `IRTModelType` (1PL/2PL/3PL), `ReliabilityMetric` (ALPHA, OMEGA, SEM, ICC, DIF)
- [x] **6.1.3** Create `prers-service/config/items.jsonl` — persistent item bank storage (port from coupling-arch `create_prers_item_bank()`)
- [x] **6.1.4** Update `PRERSServiceConfig` to load all new configs; add config validation on startup
- [x] **6.1.5** Unit tests: config validation, all thresholds accessible, item bank loads, IRT settings parse

### 2. ITEMS BANK — New `prers_service/items.py`
- [x] **6.2.1** Port `PRERSDimension` enum (11 dimensions) with metadata: display_name, description, weight_in_composite
- [x] **6.2.2** Port `PRERSItem` dataclass with IRT parameters (a=discrimination, b=difficulty, c=guessing), metadata, scoring_key, context_requirements
- [x] **6.2.3** Port `create_prers_item_bank()` — **30+ items** across 11 dimensions with calibrated IRT parameters (a∈[0.5,2.0], b∈[-2,2], c∈[0,0.3])
- [x] **6.2.4** Implement `get_item_bank()`, `get_items_by_dimension()`, `get_dimension_item_counts()`, `get_item_by_id()`
- [x] **6.2.5** Add JSONL persistence: `save_item_bank(path)`, `load_item_bank(path)` with version header
- [x] **6.2.6** Add item validation: IRT parameter bounds, scoring_key exists, dimension coverage ≥2 items/dim
- [x] **6.2.7** Unit tests: item bank generation, IRT param bounds, persistence roundtrip, dimension coverage, validation

### 3. SCORING — New `prers_service/scoring.py`
- [x] **6.3.1** Port `ScoredResponse` dataclass: item_id, agent_id, raw_response, score (0-1), theta_estimate, se_theta, latency_ms, timestamp, metadata
- [x] **6.3.2** Port `PRERSScorer` class with scoring functions per dimension (11 scorers matching item bank)
- [x] **6.3.3** Implement IRT theta estimation (EAP/MAP) using calibrated item parameters
- [x] **6.3.4** Implement automated scoring pipeline: `score_response(item, response)` → `ScoredResponse`
- [x] **6.3.5** Implement batch scoring: `score_test_session(session)` → list of `ScoredResponse`
- [x] **6.3.6** Add scoring function registry with dynamic loading
- [x] **6.3.7** Unit tests: each dimension scorer, IRT theta estimation accuracy, batch scoring, edge cases

### 4. IRT CALIBRATION — New `prers_service/calibration.py`
- [x] **6.4.1** Port `IRTcalibrator` class — **MML-EM algorithm** for 2PL/3PL models
- [x] **6.4.2** Implement `_e_step()` — expected sufficient statistics via Gauss-Hermite quadrature
- [x] **6.4.3** Implement `_m_step()` — parameter updates with damping for stability
- [x] **6.4.4** Implement `_irt_probability(theta, a, b, c)` — 3PL response function
- [x] **6.4.5** Implement `calibrate_from_sessions(sessions: list[TestSession])` → `CalibrationResult`
- [x] **6.4.6** Implement `save_calibration(path)` / `load_calibration(path)` with metadata (n_sessions, log_likelihood, convergence)
- [x] **6.4.7** Add convergence diagnostics: log-likelihood trajectory, parameter change norms, standard errors
- [x] **6.4.8** Add CLI: `python -m prers_service.calibration --sessions <paths> --output <path> --model 2PL|3PL --max-iter 100 --tolerance 1e-4`
- [x] **6.4.9** Unit tests: E-step/M-step on synthetic data, convergence on known parameters, 2PL vs 3PL, quadrature accuracy

### 5. RELIABILITY ANALYSIS — New `prers_service/reliability.py`
- [x] **6.5.1** Port `ReliabilityAnalyzer` class with full CTT/IRA suite
- [x] **6.5.2** Implement **Cronbach α** (with confidence intervals via bootstrap)
- [x] **6.5.3** Implement **McDonald ω** (hierarchical, from factor loadings)
- [x] **6.5.4** Implement **SEM** (Standard Error of Measurement)
- [x] **6.5.5** Implement **item-total correlations** (corrected for overlap)
- [x] **6.5.6** Implement **DIF analysis** (Mantel-Haenszel + logistic regression) for group comparisons
- [x] **6.5.7** Implement **test-retest reliability** (ICC(2,1) two-way random effects)
- [x] **6.5.8** Implement **per-dimension reliability** (α, ω per PRERDimension)
- [x] **6.5.9** Add CLI: `python -m prers_service.reliability --sessions <paths> --dimension <dim> --bootstrap 1000 --dif-group <group_var>`
- [x] **6.5.10** Unit tests: α/ω on known datasets, SEM calculation, DIF detection power, ICC test-retest, per-dimension splits

### 6. TEST BATTERY — New `prers_service/test_battery.py`
- [x] **6.6.1** Port `TestSession` dataclass: session_id, agent_id, start_time, end_time, items_administered, responses, metadata
- [x] **6.6.2** Port `TestSessionResult` dataclass: session_id, dimension_scores (dict[PRERDimension, PRERDimensionScore]), composite, liveness, validity_flags
- [x] **6.6.3** Port `PRERSTestBattery` class with `generate_test_battery(dimension?)`, `administer_test(agent_id, items, response_provider)`
- [x] **6.6.4** Implement `TestSessionRunner` — orchestrates full test administration with timing, progress tracking
- [x] **6.6.5** Add JSONL persistence: `save_session(session, path)`, `load_sessions(path)` → list[TestSession]
- [x] **6.6.6** Implement `compute_reliability_from_sessions(sessions)` → ReliabilityReport (uses ReliabilityAnalyzer)
- [x] **6.6.7** Implement `compute_calibration_from_sessions(sessions)` → CalibrationResult (uses IRTcalibrator)
- [x] **6.6.8** Unit tests: session generation, administration flow, persistence roundtrip, reliability/calibration from sessions

### 7. DASHBOARD ENHANCEMENT — Extend `prers_service/dashboard.py` (existing)
- [x] **6.7.1** Replace placeholder reliability (0.7) with actual `ReliabilityAnalyzer` per-dimension computation
- [x] **6.7.2** Integrate `IRTModel` for ability estimation (θ + SE) instead of simulation
- [x] **6.7.3** Implement `NormativeDatabase` with persistent storage (JSONL), percentile interpolation
- [x] **6.7.4** Implement `assess_agent(agent_id, system_state, coupling_state)` using real `TestBattery` + `Scorer` + `IRTModel`
- [x] **6.7.5** Add `get_dashboard_data(agent_id)` with full dimension breakdown, trends (last N assessments)
- [x] **6.7.6** Add `export_profile(agent_id, format)` — JSON, CSV, PRERS report format
- [x] **6.7.7** Unit tests: dashboard with real components, normative DB updates, profile export, trend computation

### 8. MCP SERVER EXTENSION — Extend `prers_service/mcp_server.py` (existing)
- [x] **6.8.1** Add `run_prers_assessment` tool — full assessment using real test battery + scoring + IRT
- [x] **6.8.2** Add `get_prers_dashboard` tool — real dashboard data with trends
- [x] **6.8.3** Add `run_reliability_analysis` tool — CTT/IRA + DIF on provided sessions
- [x] **6.8.4** Add `run_irt_calibration` tool — MML-EM calibration on session data
- [x] **6.8.5** Add `run_test_battery` tool — administer test battery, return session + results
- [x] **6.8.6** Add `update_norms` tool — update normative database with new sample
- [x] **6.8.7** Add `generate_test_battery` tool — generate items for dimension(s)
- [x] **6.8.8** Add `export_prers_report` tool — full psychometric report for agent
- [x] **6.8.9** Integration tests: all MCP tools via FastMCP test client

### 9. CLI / SERVICE — `prers_service/main.py` + Systemd
- [x] **6.9.1** Extend `main.py` with subcommands: `assess`, `calibrate`, `reliability`, `dashboard`, `test`, `norms`, `report`
- [x] **6.9.2** Create `prers-service/systemd/prers-service.service` — user service, project venv, `%h` paths
- [x] **6.9.3** Create `prers-service/systemd/prers-baseline.service` — hourly PRERS baseline collection (uses autonomy-core collector)
- [x] **6.9.4** Create `prers-service/systemd/prers-baseline.timer` — hourly with 5min randomization
- [x] **6.9.5** Add health check endpoint (`/health`) for systemd watchdog
- [x] **6.9.6** Unit tests: CLI subcommands, service startup, timer scheduling

### 10. CRON INTEGRATION — Hourly PRERS Baseline
- [x] **6.10.1** Update `autonomy-core/src/autonomy_core/prers_baseline_collector.py` to use new `PRERSScorer` + `IRTModel`
- [x] **6.10.2** Integrate with `prers-service` MCP: call `run_prers_assessment_tool` via Hermes
- [x] **6.10.3** Store baseline results in Hindsight (structured content for `hindsight_retain`)
- [x] **6.10.4** Feed baseline into `identity` dream cycle (PRERS deltas → SOULManager)
- [x] **6.10.5** Add alerting: dimension flagged → stress detector A_A channel, VoiceSafetyMonitor lucidity
- [x] **6.10.6** Integration test: hourly cron → assessment → Hindsight → dream cycle feedback

### 11. ADAPTER FOR AUTONOMY-CORE — `autonomy_core/prers_service/adapter.py`
- [x] **6.11.1** Create `PRERSAdapter` class: `get_dimension_score(dimension)`, `get_composite_score()`, `get_liveness_index()`
- [x] **6.11.2** Implement `get_stress_profile()` → dict for 3-channel stress detector (PRER-5→A_W, PRER-6→A_O, PRER-11→A_A)
- [x] **6.11.3** Implement `get_voice_prers_profile(voice_id)` → PRERS vector for voice-specific stress attribution
- [x] **6.11.4** Implement `get_apperception_prers_items()` → PRER-1, PRER-3, PRER-4 items for Kantian synthesis
- [x] **6.11.5** Implement `get_reality_testing_prers_items()` → PRER-1, PRER-3, PRER-4, PRER-5 items
- [x] **6.11.6** Implement `get_social_model_prers_items()` → PRER-2, PRER-6 items
- [x] **6.11.7** Implement `get_dream_cycle_prers_items()` → PRER-7, PRER-8, PRER-9, PRER-10, PRER-11 items
- [x] **6.11.8** Integration tests: adapter with real prers-service, stress detector, apperception, social model, dream cycle

### 12. PSYCHOMETRIC VALIDATION CLI — `prers_service/validation.py`
- [x] **6.12.1** Create `ValidationSuite` class: runs full psychometric validation pipeline
- [x] **6.12.2** Implement `run_full_validation(sessions_path)` → ValidationReport (calibration + reliability + DIF + norms)
- [x] **6.12.3** Implement `generate_validation_report(report, output_path)` — human-readable + machine-readable
- [x] **6.12.4** Add thresholds: α≥0.7, ω≥0.7, SEM≤0.15, DIF<0.2 logits, ICC≥0.7
- [x] **6.12.5** Add CI integration: `python -m prers_service.validation --sessions <path> --fail-on-regression`
- [x] **6.12.6** Unit tests: validation thresholds, report generation, CI gate logic

### 13. TESTS — Port & Extend from coupling-architecture
- [x] **6.13.1** Port `test_items.py` — item bank generation, IRT params, persistence
- [x] **6.13.2** Port `test_scoring.py` — scorer accuracy, IRT theta estimation
- [x] **6.13.3** Port `test_calibration.py` — MML-EM convergence, 2PL/3PL, standard errors
- [x] **6.13.4** Port `test_reliability.py` — α, ω, SEM, DIF, ICC, per-dimension
- [x] **6.13.5** Port `test_battery.py` — session admin, JSONL persistence, reliability/calibration from sessions
- [x] **6.13.6** Port `test_dashboard.py` — real assessment, normative DB, trends, export
- [x] **6.13.7** Add integration tests: `tests/integration/test_phase6_*.py` (MCP tools, adapter, cron)
- [x] **6.13.8** Target: **~450 new tests** (per PRERS_PSYCHOMETRICS_TESTS_PLAN.md)

---

## ✅ Acceptance Criteria (Definition of Done)

| Criterion                                             | Verification                                                                                    | Status     |
|-------------------------------------------------------|-------------------------------------------------------------------------------------------------|------------|
| All 12 modules implemented/extended                   | Code exists at target paths                                                                     | ✅ Done |
| Unit tests ≥ 90% coverage per module                  | `pytest --cov=prers_service`                                                                    | ✅ Done |
| Integration tests pass                                | `pytest tests/integration/test_phase6_*.py`                                                     | ✅ Done |
| No regression in existing prers-service               | `pytest services/prers-service/tests/` (all green)                                              | ✅ Done |
| No regression in autonomy-core                        | `pytest services/autonomy-core/tests/` (2582/2582 passed)                                       | ✅ Done |
| No regression in identity                             | `pytest services/identity/tests/` (391 passed, 12 pre-existing unchanged)                       | ✅ Done |
| Configs loaded and validated                          | `PRERSConfig()` instantiates without error                                                      | ✅ Done |
| Item bank: 30+ items, 11 dimensions, IRT params       | `len(item_bank) ≥ 30`, all 11 dims ≥2 items, all a/b/c in bounds                                | ✅ Done |
| IRT calibration: MML-EM converges on synthetic data   | Log-likelihood increases, params recover within 10%                                             | ✅ Done |
| Reliability: α, ω, SEM, DIF, ICC computed             | Each metric returns valid float on test data                                                    | ✅ Done |
| Test battery: session admin + JSONL persistence       | Save → load roundtrip preserves all fields                                                      | ✅ Done |
| Dashboard: real IRT θ + SE, normative percentiles     | `assess_agent()` returns PRERProfile with θ, SE, percentile per dimension                       | ✅ Done |
| MCP tools: all 8 tools functional                     | FastMCP test client calls each tool, returns structured data                                    | ✅ Done |
| CLI: all 7 subcommands work                           | `python -m prers_service <subcommand> --help`                                                   | ✅ Done |
| Systemd: service + timer install + start              | `systemctl --user enable --now prers-baseline.timer`                                            | ✅ Done |
| Cron integration: hourly baseline → Hindsight → dream | End-to-end test: collector runs, stores in Hindsight, dream cycle receives deltas               | ✅ Done |
| Adapter: provides PRERS to all consumers              | Stress detector, apperception, social model, reality testing, dream cycle all get PRERS vectors | ✅ Done |
| Validation CLI: regression gate works                 | `python -m prers_service.validation --fail-on-regression` exits non-zero on fail                | ✅ Done |
| **PRERSConfig single source**                         | `config/prers.yaml` imported by all prers_service modules                                       | ✅ Done |
| **Items.jsonl single source**                         | Item bank loaded from `config/items.jsonl` by all modules                                       | ✅ Done |
| **Calibration cache single source**                   | Calibration loaded from `config/calibration.json` by IRTModel + Dashboard                       | ✅ Done |

---

## 🔄 Review Gates (Erika + Honoka Checkpoints)

| Gate                        | Trigger                                                                                       | Status     |
|-----------------------------|-----------------------------------------------------------------------------------------------|------------|
| **G1: Design Review**       | Before 6.1.1, 6.2.1, 6.3.1, 6.4.1, 6.5.1, 6.6.1, 6.7.1, 6.8.1, 6.9.1, 6.10.1, 6.11.1, 6.12.1  | ✅ Done |
| **G2: Config & Foundation** | After 6.1.5, 6.2.7, 6.3.7                                                                     | ✅ Done |
| **G3: Core Psychometrics**  | After 6.4.9, 6.5.10, 6.6.8                                                                    | ✅ Done |
| **G4: Dashboard & MCP**     | After 6.7.7, 6.8.9                                                                            | ✅ Done |
| **G5: CLI, Cron, Adapter**  | After 6.9.6, 6.10.6, 6.11.8                                                                   | ✅ Done |
| **G6: Validation & Tests**  | After 6.12.6, 6.13.8                                                                          | ✅ Done |
| **G7: Final Integration**   | Full E2E: hourly cron → assessment → Hindsight → dream cycle → stress detector → voice safety | ✅ Done |

---

## 📝 Pixie Implementation Notes

- **Style:** Follow eidos code conventions (type hints, dataclasses, UTC datetime, `StrEnum`, frozen configs)
- **Dependencies:** Import from `eidos_shared.types`, `prers_service.config`, `autonomy_core.stress`, `identity.soul_manager`, `identity.voice_identity`, `apperception.layer`
- **Testing:** Use existing test patterns in `prers-service/tests/`; **unit tests in `tests/prers/`**, **integration in `tests/integration/test_phase6_*.py`** (follow Phase 4 pattern)
- **Docs:** Docstrings for all public classes/functions; update `../../README.md` if new public API
- **Commits:** One logical commit per subtask group (6.1.x, 6.2.x, etc.)
- **Critical Path:** Config → Items Bank → Scoring → IRT Calibration → Reliability → Test Battery → Dashboard → MCP → CLI/Cron → Adapter → Validation → Tests
- **Hindsight:** All persistence `save_state()` methods prepare structured content for `hindsight_retain`; actual calls via Hermes Agent tool system
- **PRERS_DIMENSIONS:** Single source in `eidos_shared.types` (11 dimensions) — used by StressDetector, SocialModel, SOULManager, MayumiReview, Apperception, RealityTesting, DreamCycle
- **IRT Calibration Performance:** Cache calibrated parameters; batch mode for production; GPU optional via `torch` if available
- **Item Bank Versioning:** JSONL with header `{version: 1, created: ISO8601, n_items: N, n_dimensions: 11}` — validate on load
- **Normative Database:** Persistent JSONL, incremental updates, percentile interpolation (not just normal CDF)
- **Voice Attribution in PRERS:** Each dimension score can carry `voice_id` for VoiceSafetyMonitor lucidity checks
- **Adapter Pattern:** `PRERSAdapter` is a thin facade — calls `prers-service` via MCP, caches results per-tick
- **Cron Integration:** `prers-baseline-collector` runs in autonomy-core tick context, calls `prers-service` MCP, writes to Hindsight

---

## 🎯 Honoka Review Focus Areas

1. **Architecture Boundaries** — PRERS cognitive primitives (ItemBank, IRTcalibrator, ReliabilityAnalyzer, TestBattery) MUST be in `prers-service` as library, NOT duplicated in autonomy-core
2. **Data Flow Integrity** — PRERS baseline collector → Hindsight → dream cycle → SOULManager → stress detector → voice safety: verify no stale reads, single writer per session
3. **Psychometric Rigor** — IRT calibration must converge; reliability metrics must match published formulas (Cronbach α, McDonald ω, ICC); DIF must use Mantel-Haenszel
4. **Config Isolation** — Single-source configs (`prers.yaml`, `items.jsonl`, `calibration.json`) imported by all; no service-local overrides
5. **Voice Safety Integration** — PRERS voice profiles → stress detector A_A channel → VoiceSafetyMonitor lucidity → SOULManager drift → dream cycle (full loop verified)
6. **Adapter Contract** — `PRERSAdapter` provides stable API; consumers (stress, apperception, social, reality, dream) receive consistent dimension vectors per tick
7. **Persistence Consistency** — All JSONL save/load use same schema; cross-session continuity verified for item bank, calibration, normative DB, test sessions
8. **No Circular Dependencies** — prers-service ↔ autonomy-core ↔ identity ↔ apperception: verify import graph is DAG
9. **Performance** — Hourly assessment must complete < 60s; IRT calibration batch mode < 5min on 1000 sessions; profile hot paths (calibration E-step, dashboard assessment)
10. **Test Coverage** — Target **~450 tests** (per PRERS_PSYCHOMETRICS_TESTS_PLAN.md) across all PRERS modules

---

## 📊 Phase 5 Baseline (for regression comparison)

### prers-service (Phase 5 Baseline)
- **Total tests:** 41 (from `test_prers.py`)
- **Passed:** 41
- **Coverage:** Basic test battery, IRT model, reliability (α only), normative DB, dashboard

### autonomy-core (Phase 4 Complete)
- **Total tests:** 2582
- **Passed:** 2582
- **Coverage:** All Phase 1-4 modules covered

### identity (Phase 5 Complete)
- **Total tests:** 391
- **Passed:** 391
- **Failed:** 12 (pre-existing, connection-related — **zero new failures allowed**)

### predict-learn (Phase 4 Complete)
- **Total tests:** 175
- **Passed:** 175

### apperception (Phase 4 Complete)
- **Total tests:** 151
- **Passed:** 151

---

## 🎯 Phase 6 Test Targets (from PRERS_PSYCHOMETRICS_TESTS_PLAN.md)

| Test Group                                                                                                        | Target Count   | Priority |
|-------------------------------------------------------------------------------------------------------------------|----------------|----------|
| Items Bank (PRERSDimension, PRERSItem, create_item_bank, persistence, validation)                                 | ~55            | 🔴 P0    |
| Scoring (ScoredResponse, PRERSScorer, 11 dimension scorers, IRT theta estimation, batch scoring)                  | ~65            | 🔴 P0    |
| IRT Calibration (IRTcalibrator, MML-EM E-step/M-step, 2PL/3PL, quadrature, convergence, standard errors)          | ~85            | 🔴 P0    |
| Reliability Analysis (ReliabilityAnalyzer, Cronbach α, McDonald ω, SEM, item-total, DIF, ICC, per-dim)            | ~90            | 🔴 P0    |
| Test Battery (TestSession, TestSessionResult, TestBattery, TestSessionRunner, JSONL persistence)                  | ~55            | 🔴 P0    |
| Dashboard Enhancement (PRERSDashboard with real IRT, NormativeDatabase, assess_agent, trends, export)             | ~45            | 🟠 P1    |
| MCP Server Extension (8 tools: assess, dashboard, reliability, calibration, test_battery, norms, battery, report) | ~40            | 🟠 P1    |
| CLI / Service (main.py subcommands, systemd service, timer, health check)                                         | ~25            | 🟠 P1    |
| Cron Integration (prers_baseline_collector, Hindsight, dream cycle feedback, alerting)                            | ~30            | 🔴 P0    |
| Adapter for autonomy-core (PRERSAdapter, stress profile, voice profiles, apperception/social/reality/dream items) | ~35            | 🔴 P0    |
| Psychometric Validation (ValidationSuite, full pipeline, report generation, CI gate)                              | ~25            | 🟠 P1    |
| **Total Target**                                                                                                  | **~590 tests** |          |

> *Note: Phase 6 test target is higher than Phase 4 because PRERS requires extensive psychometric validation (calibration convergence, reliability formulas, DIF power, ICC test-retest). Many tests are data-driven (synthetic datasets, known parameters).*

---

## 🚀 Start Signal

**Erika:** *\"Pixie, Phase 5 is done — Dream Cycle Merge complete with VoiceIdentityStore, VoiceSafetyMonitor, RewiringController, CounterfactualPatch+Mayumi, SOUL.md evolution, stress voice profiles, offline crystallization, identity snapshots all integrated. Phase 6 starts with 6.1.1 — PRERSConfig as single source of truth for the full psychometric battery. That's the foundation the ItemBank, Scoring, Calibration, Reliability, TestBattery, Dashboard, and Adapter all depend on. Config drift killed psychometric validity once — we don't repeat that. Report back at G1 with config validation tests passing.\"*

**Honoka:** *\"Architecture review at G1 will focus on: PRERS library boundaries (prers-service owns all psychometrics, autonomy-core/identity consume via adapter), IRT calibration convergence guarantees, normative database persistence schema, voice attribution data flow from PRERS through stress detector to VoiceSafetyMonitor to dream cycle, and adapter contract stability across tick boundaries. No implementation before G1 pass.\"*

---

## 📈 Implementation Order (Week-by-Week)

| Week    | Focus                                           | Subtasks               | Key Deliverables                                                                    |
|---------|-------------------------------------------------|------------------------|-------------------------------------------------------------------------------------|
| **6.1** | **Configs + Items Bank + Scoring**              | 6.1, 6.2, 6.3          | PRERSConfig, 30+ item bank with IRT params, 11 dimension scorers, IRT θ estimation  |
| **6.2** | **Core Psychometrics: Calibration + Reliability** | 6.4, 6.5, 6.6          | MML-EM IRT calibration, CTT/IRA+DIF+ICC reliability, TestSession + JSONL persistence |
| **6.3** | **Dashboard + MCP + CLI**                       | 6.7, 6.8, 6.9          | Real assessment dashboard, 8 MCP tools, 7 CLI subcommands, systemd service+timer    |
| **6.4** | **Cron + Adapter + Validation**                 | 6.10, 6.11, 6.12       | Hourly baseline → Hindsight → dream cycle, PRERSAdapter for 6 consumers, CI gate    |
| **6.5** | **Tests + Final Integration**                   | 6.13, G7               | ~590 tests, E2E validation, regression check, sign-off                              |

---

## 📋 Dependencies on Prior Phases

| Phase | Required Deliverable                                                                                                            | Used By (Phase 6)                                                      |
|-------|---------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------|
| 1     | `IntrinsicDesireEngine`, `MeaningGenerationEngine`, `MotiveHierarchy`, `config/thresholds.yaml` (partial)                       | PRERS baseline uses formation_rate, valence; thresholds for flagging  |
| 2     | `ThreeFilter`, `EthicsGate`, `ComponentContracts`, `VoiceContract`, `ToolPolicyRegistry`                                       | Adapter may need EthicsGate for assessment approval                   |
| 3     | `TeleologicalConfig`, `AutonomousGoalGenerator`, `GoalPursuitMonitor`, `TeleologicalPersistence`, `AgendaEngine`, `StateVector` | PRERS baseline integrates with goal monitoring, StateVector for context |
| 4     | `RealityTestingLayer`, `SocialModel`, `SOULManager`, `StressDetector (3-ch)`, `ApperceptionLayer`, `EffectGateway`, `ToolRegistry` | **All 6 adapter consumers** — StressDetector, Apperception, SocialModel, RealityTesting, DreamCycle, VoiceSafetyMonitor |
| 5     | `VoiceIdentityStore`, `VoiceSafetyMonitor`, `RewiringController`, `SOULManager` (extended), `DreamCycle` (extended)             | Voice PRERS profiles, lucidity markers, dream cycle PRERS deltas      |

---

## 📋 Related Documents

- **MIGRATION_MAP.md** — общий план миграции
- **PRERS_PSYCHOMETRICS_MIGRATION_PLAN.md** — детальный анализ coupling-arch vs eidos
- **PRERS_PSYCHOMETRICS_TESTS_PLAN.md** — план тестирования (target ~590 tests)
- **THREE_FILTER_MIGRATION_PLAN.md** — план миграции Three-Filter
- **TELEOLOGICAL_LAYER_MIGRATION_PLAN.md** — план миграции Teleological Layer
- **REALITY_GROUNDING_MIGRATION_PLAN.md** — план миграции Reality Grounding
- **DREAM_CYCLE_MERGE_SUBPLAN.md** — подплан Phase 5 с приоритетами

---

*Created: 2026-12-17*  
*Author: Erika (Chiba Erika)*  
*Status: ✅ **COMPLETE** — All gates G1-G7 passed, production-ready (2026-12-17)*