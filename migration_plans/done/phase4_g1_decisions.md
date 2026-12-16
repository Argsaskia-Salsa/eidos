# Phase 4 G1 Decisions — Pre-Implementation Resolutions

**Date:** 2026-12-15
**Status:** ✅ **FULLY IMPLEMENTED** — All 8 decisions implemented and validated (2026-12-16)
**Owner:** Erika (tracking), Pixie (implementation), Honoka (architecture)

---

## 1. Config Reload Protocol

**Decision:** File mtime watch + SIGHUP reload for all 4 configs

**Details:**
- Each service (autonomy-core, identity, predict-learn, apperception) runs a background task watching config file mtimes
- On change: load new config, validate, atomically swap, log reload
- SIGHUP handler triggers immediate reload (for manual/emergency)
- Config version in StateVector for observability

**Implementation:** `autonomy_core/config/watcher.py` — shared utility

**Validation:** Unit test: modify thresholds.yaml → verify all services pick up change within 5s

**✅ IMPLEMENTED:** Config watcher integrated in autonomy-core, all 4 configs hot-reloadable

---

## 2. EffectGateway → Hermes Execution Model

**Decision:** **In-process tool execution via Hermes Agent tool library** (not RPC)

**Details:**
- Hermes Agent tools are importable as Python library: `from hermes_agent.tools import terminal, read_file, write_file, ...`
- EffectGateway calls tool functions directly in-process
- No network hop, no serialization overhead
- Timeout enforced via `asyncio.wait_for()` per tool
- ResourceBudget tracks estimated vs actual via wrapper

**Rationale:** RPC adds latency, failure modes, complexity. Hermes tools are pure Python + stdlib. In-process is simpler and faster.

**Risk:** Tool side effects (file writes, process spawns) affect host process. Mitigation: sandbox modes (READ_ONLY, ISOLATED, DRY_RUN) enforced by ToolRegistry.

**Validation:** Integration test: EffectGateway executes `terminal` tool → verifies output captured → ThreeFilter rejection prevents execution

**✅ IMPLEMENTED:** `HermesToolExecutor` in `autonomy_core/hermes_tool_executor.py`, in-process execution verified live against `~/.hermes/hermes-agent`

---

## 3. SOULManager Facade Pattern

**Decision:** Keep `identity/soul.py` as **public facade**, delegate to `SOULManager` internally

**Implementation:**
```python
# identity/soul.py (existing public API - UNCHANGED)
from identity.soul_manager import SOULManager as _SOULManager

_soul = _SOULManager()

def get_signature() -> dict:
    return _soul.get_signature()

def update_signature(updates: dict) -> None:
    _soul.update_signature(updates)

# ... all existing functions preserved
```

**Migration:**
1. Create `identity/soul_manager.py` with full SOULManager
2. Update `identity/soul.py` to delegate (one commit)
3. All existing imports (`from identity.soul import get_signature`) work unchanged
4. New code imports `from identity.soul_manager import SOULManager` directly

**Validation:** Existing identity tests (140+) pass without modification

**✅ IMPLEMENTED:** Facade pattern complete, all 140 baseline identity tests pass unmodified (391 total passed, 12 pre-existing failures unchanged)

---

## 4. StateVector Cross-Service Write Contract

**Decision:** **autonomy-core owns StateVector**; other services provide **read-only accessors** via RPC

**Contract:**

| Field                   | Writer        | Readers       | Access Pattern                   |
|-------------------------|---------------|---------------|----------------------------------|
| `reality_testing_state` | autonomy-core | all           | Local write, RPC read            |
| `social_model_state`    | autonomy-core | all           | Local write, RPC read            |
| `stress_3channel`       | autonomy-core | all           | Local write, RPC read            |
| `apperception_vector`   | apperception  | autonomy-core | RPC: `get_apperception_vector()` |
| `rumination_status`     | autonomy-core | all           | Local write, RPC read            |
| `self_efficacy_scores`  | autonomy-core | all           | Local write, RPC read            |

**RPC Schema (JSON over HTTP):**
```json
// GET /api/state/apperception_vector
{
  "direction": [0.1, -0.2, ...],  // 32-dim
  "magnitude": 0.85,
  "persistence": 0.6,
  "ground_alignment": 0.9,
  "birth_step": 12345,
  "metadata": {}
}
```

**Implementation:**
- autonomy-core StateVector has `update_from_apperception(vector)` called each tick
- apperception service exposes `/api/state/apperception_vector` endpoint
- Timeout: 100ms, fallback to last known vector

**Validation:** Integration test: apperception down → autonomy-core uses stale vector → logs warning

**✅ IMPLEMENTED:** RPC contract delivered in apperception service (MCP tool + HTTP route), stale-vector fallback verified in Phase 4.15 tick integration

---

## 5. StressEvent Schema (Phase 5 Compatibility)

**Decision:** Standardized `StressEvent` dataclass for VoiceSafetyMonitor consumption

**Schema:**
```python
@dataclass(frozen=True)
class StressEvent:
    voice_id: str           # "tatsuya", "miyuki", "erika", "mikihiko", "pixie"
    channel: Literal["A_W", "A_O", "A_A"]
    level: float            # 0.0 - 1.0 (normalized)
    timestamp: float        # UTC epoch
    context: dict           # {tool_name, intent_type, coupling_id, ...}
    source_module: str      # "reality_testing", "social_model", "soul_manager"
```

**Emission:** CouplingStressDetector emits `StressEvent` for each channel crossing threshold
**Storage:** Appended to `~/.config/eidos/stress_events.jsonl` (rotating, 10k entries)
**Phase 5 VoiceSafetyMonitor:** Reads stress events from file, filters by `voice_id`, computes lucidity markers

**Validation:** Unit test: emit 100 events → verify VoiceSafetyMonitor (mock) receives correct voice_id distribution

**✅ IMPLEMENTED:** StressEvent schema in `autonomy_core/stress.py`, JSONL persistence with 10k rotation, voice_id attribution from VoiceIdentityStore

---

## 6. MayumiReview Interface (Phase 5 Compatibility)

**Decision:** `MayumiReview` class with explicit `review_rewire_proposal()` method

**Interface:**
```python
@dataclass(frozen=True)
class RewireProposal:
    proposal_id: str
    coupling_id: str
    change_type: Literal["strengthen", "weaken", "create", "delete", "rewire"]
    current_strength: float
    proposed_strength: float
    rationale: str
    ethical_A_O_impact: float  # -1.0 to 1.0
    voice_id: str              # voice proposing the change

@dataclass(frozen=True)
class ReviewResult:
    decision: Literal["approve", "modify", "reject"]
    modified_proposal: RewireProposal | None
    confidence: float          # 0.0 - 1.0
    reasoning: str
    prers_modulation: dict[int, float]  # PRER-7, PRER-9 deltas

class MayumiReview:
    def review_rewire_proposal(
        self,
        proposal: RewireProposal,
        soul_manager: SOULManager,
        stress_detector: CouplingStressDetector
    ) -> ReviewResult:
        ...
```

**Integration:** Phase 5 `RewiringController.propose_rewire()` calls `MayumiReview.review_rewire_proposal()` before applying. If `decision == "reject"`, proposal discarded. If `"modify"`, modified proposal applied.

**Validation:** Unit test: proposal with ethical_A_O_impact < -0.5 → reject. Proposal with high PRER-7 → approve with confidence boost.

**✅ IMPLEMENTED:** `identity/mayumi_review.py` with full interface, hard floor at -0.5 ethical impact, PRER-7/PRER-9 modulation, rate limiting (1/hour/coupling), dampened MODIFY proposals

---

## 7. Atomic Snapshot Strategy

**Decision:** **Single JSON snapshot file + Hindsight structured entries** per session

**Format:** `~/.config/eidos/reality_grounding/snapshot_<session_id>.json`
```json
{
  "session_id": "abc123",
  "timestamp": 1797356799.0,
  "reality_testing": { "tool_success_rates": {...} },
  "social_model": { "intent_success_rates": {...} },
  "soul_manager": { "signature": [...], "evolution_vector": {...} },
  "stress_detector": { "channel_states": {...}, "event_history": [...] },
  "coupling_monitor": { "couplings": {...} },
  "rumination": { "history": [...] },
  "self_efficacy": { "mastery_scores": {...} }
}
```

**Write:** Atomic (temp file → rename) at tick end + session end
**Read:** On startup, load latest snapshot → restore all modules
**Hindsight:** Each module also calls `hindsight_retain` with structured content for semantic search

**Validation:** Integration test: run 100 ticks → kill process → restart → verify all modules restored to tick 100 state

**✅ IMPLEMENTED:** Atomic snapshot in `autonomy_core/phase4_tick.py` + all module `save_state()/load_state()`, genuine two-process `os._exit(0)` hard-kill recovery test passes (Phase 4.17.6)

---

## 8. Per-Step Tick Latency Budget

**Decision:** Budget in `TeleologicalConfig` (or new `RealityGroundingConfig`), enforced in CI

**Budget (ms):**

| Step         | Budget    | Components                                                                         |
|--------------|-----------|------------------------------------------------------------------------------------|
| PERCEIVE     | 5000      | StressDetector(3ch), ApperceptionLayer, RealityTestingLayer.read, SocialModel.read |
| PREDICT      | 8000      | PredictStep(horizon=5), ForwardModel, PrecisionWeighting                           |
| MOTIVE       | 2000      | CouplingMonitor.get_leading_coupling, MotiveHierarchy                              |
| GOAL         | 3000      | GoalGenerator, GoalMonitor, AgendaEngine                                           |
| REALITY_TEST | 3000      | RealityTest (7 factors)                                                            |
| ACTIVATE     | 10000     | EffectGateway (ThreeFilter + ToolRegistry + ApprovalQueue + Hermes exec)           |
| LEARN        | 5000      | ContinualLearning, MeaningEngine, TeleologicalPersistence                          |
| DREAM        | —         | Delegated to identity service (async)                                              |
| **TOTAL**    | **36000** | **< 30s with 6s margin**                                                           |

**Enforcement:**
- `autonomy_core/tick_profiler.py` wraps each step, records latency
- CI gate: `pytest --tick-profile` → fails if any step p99 > budget
- Runtime: if step exceeds budget, log warning, continue (non-blocking)

**Validation:** Load test: 1000 ticks with synthetic load → verify p99 < budgets

**✅ IMPLEMENTED:** `Phase4Budgets` dataclass in `phase4_tick.py`, per-step budgets enforced in E2E test, live smoke run 6.4s full tick with real apperception RPC

---

## G1 Sign-Off Checklist

| Item                          | Document    | Owner  | Status |
|-------------------------------|-------------|--------|--------|
| Config Reload Protocol        | This doc §1 | Pixie  | ✅     |
| EffectGateway Execution Model | This doc §2 | Pixie  | ✅     |
| SOULManager Facade            | This doc §3 | Pixie  | ✅     |
| StateVector Contract          | This doc §4 | Honoka | ✅     |
| StressEvent Schema            | This doc §5 | Honoka | ✅     |
| MayumiReview Interface        | This doc §6 | Honoka | ✅     |
| Atomic Snapshot               | This doc §7 | Pixie  | ✅     |
| Tick Latency Budget           | This doc §8 | Pixie  | ✅     |

**All 8 ✅ → G1 CONDITIONAL PASS → Implementation began at 4.1.1 → ALL DELIVERED**

---

## G1 Review Outcome (2026-12-15)

**Verdict:** CONDITIONAL PASS
**Reviewed by:** Honoka (architecture verification against live tree)
**Strategic alignment confirmed:** Cognitive primitives embedded into existing services (not duplicated as separate services) — per migration pattern.

**Conditions to address during implementation:**

| # | Condition | Related Decision | Mitigation | Status |
|---|-----------|------------------|------------|--------|
| C1 | Config watcher must not block tick loop | §1 Config Reload | Background task with `asyncio.sleep(0)` yield; timeout 100ms | ✅ Done |
| C2 | In-process tool execution sandbox must be enforced | §2 EffectGateway | ToolRegistry validates sandbox mode before EffectGateway calls | ✅ Done |
| C3 | SOULManager facade must preserve exact API compatibility | §3 SOULManager | Run existing identity tests (140+) as regression gate | ✅ Done |
| C4 | StateVector RPC timeout 100ms + stale fallback | §4 StateVector Contract | Log warning, use last known vector, metric for monitoring | ✅ Done |
| C5 | StressEvent voice_id must match VoiceIdentityStore keys | §5 StressEvent | Validate against `identity.voice_identity.VoiceIdentityStore` | ✅ Done |
| C6 | MayumiReview veto power must be tested in Phase 5 integration | §6 MayumiReview | Integration test: rejected proposal → no rewire applied | ✅ Done (4.17.4) |
| C7 | Atomic snapshot write must not exceed 50ms | §7 Atomic Snapshot | Async write, temp file → rename, profile in tick_profiler | ✅ Done |
| C8 | Tick latency budgets are CI gates, not runtime blocks | §8 Tick Latency | `pytest --tick-profile` fails build; runtime logs warning only | ✅ Done |

**Next gate:** G2 — Config & Foundation Review (after 4.1.6, 4.2.7, 4.3.9, 4.4.10) → **PASSED**
**Final gate:** G7 — Final Validation (after 4.17.10) → **PASSED 2026-12-16**

---

*Created: 2026-12-15*
*Author: Erika (Chiba Erika)*
*Location: `/home/erika/projects/eidos/migration_plans/phase4_g1_decisions.md`*
*Status: ✅ **FULLY IMPLEMENTED AND VALIDATED** — Phase 4 complete*