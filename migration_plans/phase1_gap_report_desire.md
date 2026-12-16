# Phase 1.1 Gap Analysis: `desire.py` vs `intrinsic_desire_engine.py`

**Date:** 2026-12-14  
**Status:** G1 Design Review — Erika approval required before implementation  
**Scope:** Compare eidos `autonomy_core/desire.py` with coupling-arch `intrinsic_desire_engine.py`; identify additions/changes for migration.

---

## Executive Summary

| Aspect                      | eidos `desire.py` (Current)                    | coupling-arch `intrinsic_desire_engine.py` (Target)                                      | Gap Severity                  |
|-----------------------------|------------------------------------------------|------------------------------------------------------------------------------------------|-------------------------------|
| **Core Philosophy**         | Reactive: drives triggered by state thresholds | Autonomous: intrinsic desires from internal gradients/gaps                               | **P0 — Architectural**        |
| **Desire Data Model**       | `Desire` (flat, 13 fields)                     | `IntrinsicDesire` (rich, 22 fields + metadata scores)                                    | **P0 — Data Model**           |
| **Drive Categories**        | 5 hardcoded drives                             | 6 generative methods + mastery refinement                                                | **P0 — Functionality**        |
| **Valence Model**           | Single scalar `state.valence`                  | Per-motive `valence_gradients` dict                                                      | **P0 — State Representation** |
| **PRERS Integration**       | Only `clarity` (PRER-10)                       | Full PRER-11 curiosity + 10-dim profiles                                                 | **P1 — Cognitive Depth**      |
| **Ethical Drive**           | Threshold on `ethical_A_O` coupling            | Idle hours tracking + valence + PRER-2/6/9 validation                                    | **P1 — Ethical Architecture** |
| **Motive Hierarchy**        | Simple priority map + valence/urgency boost    | `MotiveHierarchy` class with signatures, ethical urgency, atrophy factors, executor bias | **P0 — Teleological Layer**   |
| **Meaning Integration**     | None                                           | `MeaningGenerationEngine` → valence trends, PRERS boosts, cross-source synthesis         | **P1 — Constructiveness**     |
| **Future-Letters Pipeline** | `create_goal_specs()` → `GoalSpec`             | `_write_desire_to_notes()` → `INTRINSIC_DESIRE` letter type + templates                  | **P1 — Persistence**          |
| **Deduplication**           | Global `_seen_triggers` set                    | Per-trigger hash + intensity threshold (0.3) + top-5 cap                                 | **P2 — Quality Control**      |

---

## 1. Data Model Comparison

### 1.1 Current: `Desire` (eidos)

```python
@dataclass
class Desire:
    id: str                    # UUID truncated to 8 chars
    motive: str                # e.g., "recovery", "growth", "error_correction"
    trigger: str               # Human-readable trigger description
    trigger_hash: str          # SHA256[:16] for deduplication
    valence: float             # -1.0 to +1.0 (single scalar)
    urgency: float             # 0.0-1.0
    description: str           # Human-readable
    letter_type: str           # Maps to future-letters template
    prers_dimensions: list[str] # e.g., ["valence", "agency"]
    estimated_effort: float    # 0.0-1.0
    success_criteria: str      # Human-readable target
    source: str                # Drive category name
    created_at: datetime
```

**Limitations:**
- No desire type taxonomy (all desires look the same structurally)
- Single valence scalar — cannot represent per-motive gradients
- No lifecycle state (PENDING → GOAL_CREATED → ACTIVE → COMPLETED → REFLECTED)
- No linkage to created goal (`goal_id`)
- No metadata scores (curiosity, ethical_weight, novelty, protection, mastery, understanding)
- `valence_gap_addressed` missing — cannot track how much gap a desire closes

### 1.2 Target: `IntrinsicDesire` (coupling-arch)

```python
class IntrinsicDesireType(Enum):
    CURIOSITY = "curiosity"
    MASTERY = "mastery"
    EXPLORATION = "exploration"
    UNDERSTANDING = "understanding"
    CREATION = "creation"
    PROTECTION = "protection"
    CLARITY = "clarity"
    AUTONOMY = "autonomy"
    CONNECTION = "connection"
    MASTERY_REFINEMENT = "mastery_refinement"

@dataclass
class IntrinsicDesire:
    id: str
    desire_type: IntrinsicDesireType      # Taxonomy enables differentiated handling
    intensity: float                      # 0.0-1.0 (replaces urgency + valence)
    source: str                           # "valence_gap", "meaning_gap", "curiosity", "ethical_drive", "motive_alignment", "mastery_refinement"
    description: str
    related_motive: str                   # Which coupling motive this aligns with
    valence_gap: float                    # How much valence gap this addresses
    suggested_goal: str                   # Concrete actionable goal
    trigger_hash: str                     # Idempotency
    created_at: datetime
    state: str = "PENDING"                # Lifecycle: PENDING → GOAL_CREATED → ACTIVE → COMPLETED → REFLECTED
    goal_id: str | None = None            # Link to created goal

    # Metadata scores for ranking/analysis
    valence_gap_addressed: float = 0.0
    curiosity_score: float = 0.0
    ethical_weight: float = 0.0
    novelty_score: float = 0.0
    protection_score: float = 0.0
    mastery_score: float = 0.0
    understanding_score: float = 0.0
```

**Required Changes to `desire.py`:**
- [ ] Replace `Desire` with `IntrinsicDesire` (or extend with all new fields)
- [ ] Add `IntrinsicDesireType` enum
- [ ] Add lifecycle `state` field with transitions
- [ ] Add `goal_id` for goal linkage
- [ ] Add 7 metadata score fields
- [ ] Change `urgency` → `intensity`, `valence` → `valence_gap` + `valence_gap_addressed`
- [ ] Add `desire_type` classification

---

## 2. Drive Generation Architecture

### 2.1 Current: 5 Hardcoded Drive Methods (eidos)

| Method                       | Trigger Condition                       | Motive                         | Letter Type                               |
|------------------------------|-----------------------------------------|--------------------------------|-------------------------------------------|
| `_valence_driven_drives`     | `valence < -0.3` / `< 0.3` / `>= 0.3`   | recovery / growth / expression | SELF_CARE / EXPLORATION / CREATIVE_OUTPUT |
| `_error_pressure_drives`     | `prediction_error_rate > 0.5` / `> 0.2` | error_correction / refinement  | LEARNING / MODEL_REFINEMENT               |
| `_atrophy_drives`            | Any `CouplingType` strength `< 0.2`     | maintain_<type>                | COUPLING_MAINTENANCE                      |
| `_continual_learning_drives` | `prers_scores["clarity"] < 0.4`         | continual_learning             | CONTINUAL_LEARNING                        |
| `_ethical_drives`            | `ethical_A_O coupling < 0.3`            | ethical_alignment              | ETHICAL_REFLECTION                        |

**Problems:**
- Single global `valence` — cannot detect per-motive stagnation
- No valence gradient concept (stagnation vs negative)
- Atrophy drives: one per coupling type, no prioritization
- PRERS only checks `clarity` (PRER-10), ignores PRER-11
- Ethical drive: only coupling strength, no idle tracking
- No motive alignment (leading motive awareness)
- No mastery refinement for high-valence areas
- No meaning gap detection

### 2.2 Target: 6 Generative Methods + Mastery Refinement (coupling-arch)

| Method                               | Source                               | Key Innovations                                                                                                                              |
|--------------------------------------|--------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------|
| `_generate_valence_gap_desires`      | `valence_gap` / `valence_stagnation` | Per-motive `valence_gradients`; detects negative AND stagnating (near-zero) valence; MASTERY vs MASTERY_REFINEMENT types                     |
| `_generate_meaning_gap_desires`      | `meaning_gap`                        | Uses `MeaningGenerationEngine.get_meaning_stats()`; sparse meaning store → CURIOSITY; failure lessons → UNDERSTANDING (ethical_weight=0.8)   |
| `_generate_curiosity_desires`        | `curiosity`                          | **PRER-11 driven**: `prer11_activation > 0.5` → EXPLORATION; low `coupling_formation_rate` → UNDERSTANDING (strategic_A_W)                   |
| `_generate_ethical_desires`          | `ethical_drive`                      | **Idle hours tracking**: `ethical_A_O_idle_hours > 6h` → PROTECTION (intensity scales with idle time); negative ethical valence → PROTECTION |
| `_generate_motive_alignment_desires` | `motive_alignment`                   | **Leading motive aware**: supports leading motive if negative valence; adaptive_A_A + low formation → EXPLORATION                            |
| `_generate_mastery_desires`          | `mastery_refinement`                 | **Refinement not gap**: valence > 0.5 + 20% chance → MASTERY_REFINEMENT (intensity 0.3, valence_gap=0.0)                                     |

**Required Changes to `desire.py`:**
- [ ] Replace `SystemState` dependency with coupling-arch `SystemState` (has `valence_gradients`, `prer11_activation`, `ethical_A_O_idle_hours`, `coupling_formation_rate`, `leading_motive`, `meaning_stats`)
- [ ] Add `MeaningGenerationEngine` dependency (lazy init)
- [ ] Implement all 6 generation methods
- [ ] Add intensity threshold filtering (>= 0.3)
- [ ] Add top-N limiting (5 desires max per cycle)
- [ ] Add `_write_desire_to_notes()` integration with `future_letters_notes.append_letter()`

---

## 3. SystemState Differences

### 3.1 Current (eidos `shared/types.py`)

```python
@dataclass
class SystemState:
    timestamp: datetime
    valence: float                    # SINGLE SCALAR
    arousal: float
    clarity: float
    stress_level: float
    stress_source: StressSource
    leading_motive: str
    coupling_formation_rate: float
    ethical_A_O_idle_hours: float
    valence_gradients: dict[str, float]  # EXISTS but unused in desire.py
    prediction_error_rate: float
    prers_scores: dict[str, float]       # Only "clarity" used
    active_couplings: dict[str, float]
    verification_completed: bool
    meaning_extracted: bool
    curiosity_drive: float
    curiosity_safety_gate: bool
```

### 3.2 Target (coupling-arch `types.py`)

```python
@dataclass
class SystemState:
    coupling_formation_rate: float = 1.0
    ethical_A_O_idle_hours: float = 0.0
    strategic_A_W_idle_hours: float = 0.0
    valence_gradients: dict[str, float] = field(default_factory=dict)  # PER-MOTIVE
    prediction_error_rate: float = 0.0
    leading_motive: str = "adaptive_A_A"
    active_goals: list = field(default_factory=list)
    prer11_activation: float = 1.0              # PRER-11 BASELINE
    A_W_prediction_error: float = 0.0
    A_O_prediction_error: float = 0.0
    A_A_signature_drift: float = 0.0
    actual_valence: float = 0.0                 # Acceptor comparator
    actual_arousal: float = 0.0
    actual_clarity: float = 0.0
    neuromodulator: NeuromodulatorState         # 5-HT, DA, NE
    rumination_score: float = 0.0
    self_efficacy: SelfEfficacyState            # Bandura mastery axes
    meaning_stats: dict[str, Any]               # From MeaningGenerationEngine
    rhythmic_state: RhythmicState               # Generative FS (lived time)
    affordance_space_summary: dict
    time_of_day: str
    body_state: dict
    body_desire: str | None
    timestamp: datetime
    metadata: dict  # aw_error, ao_error, aa_error, voice_attribution, prers_profile, dream_log
```

**Critical Missing Fields in eidos for Target Implementation:**
- `prer11_activation` — PRER-11 continual learning baseline
- `strategic_A_W_idle_hours` — Strategic idle tracking
- `A_W_prediction_error`, `A_O_prediction_error`, `A_A_signature_drift` — Per-source errors
- `actual_valence/arousal/clarity` — Acceptor comparator (Anokhin)
- `neuromodulator` — 5-HT/DA/NE for fine-grained control
- `rumination_score` — ACC hyperactivity detection
- `self_efficacy` — Per-axis Bandura mastery
- `meaning_stats` — Direct from MeaningGenerationEngine
- `rhythmic_state`, `affordance_space_summary` — Generative FS (lived time/space)
- `time_of_day`, `body_state`, `body_desire` — Body autonomy (Erika)

**Required Changes:**
- [ ] Extend eidos `SystemState` with all missing fields (or create adapter)
- [ ] Ensure `valence_gradients` is populated per-motive (currently exists but unused)
- [ ] Add `prer11_activation` tracking in autonomy-core tick
- [ ] Add `ethical_A_O_idle_hours` and `strategic_A_W_idle_hours` tracking
- [ ] Integrate `MeaningGenerationEngine.get_meaning_stats()` into state building

---

## 4. Motive Hierarchy Comparison

### 4.1 Current: `MotiveHierarchy` (eidos)

```python
class MotiveHierarchy:
    MOTIVE_PRIORITIES: ClassVar[dict[str, int]] = {
        "error_correction": 10,
        "ethical_alignment": 9,
        "recovery": 8,
        "continual_learning": 7,
        "maintain_ethical_A_O": 7,
        # ... coupling maintenance motives ...
        "growth": 4,
        "refinement": 3,
        "expression": 2,
    }

    def select_leading(self, system_state: SystemState, desires: list[Desire]) -> LeadingMotiveResult:
        # Score = base_priority + valence*2 + urgency*3
        # Pick highest
```

**Limitations:**
- Static priority map — no dynamic context
- No ethical urgency multiplier (idle hours)
- No atrophy factor from coupling formation rate
- No executor bias (Erika vs Tatsuya vs Miyuki)
- No valence momentum (trend)
- No hard architectural overrides (ethical >12h, formation <0.1/hr)
- No shift detection/rationale generation
- Operates on `Desire` list, not coupling signatures

### 4.2 Target: `MotiveHierarchy` + `select_leading_motive` (coupling-arch)

**Core Scoring Function:**
```python
score = base × ethical_urgency × (1 + error_pressure) × atrophy_factor × executor_bias × valence_momentum
base = activation × max(valence, 0.01)
```

**Components:**
1. **Ethical Urgency**: ethical_weight > 0.7 + idle > 12h → 2.0x; > 6h → 1.5x
2. **Error Pressure**: prediction_error_rate × 2.0
3. **Atrophy Factor**: formation_rate < 0.1 → 3.0x; < 0.5 → 1.5x
4. **Executor Bias**: adaptive_A_A + immediate_action → 1.3x (Erika); strategic_A_W + long_horizon → 1.2x (Tatsuya); ethical_A_O + immediate → 0.9x (Miyuki)
5. **Valence Momentum**: 1.0 + valence_trend × 0.5

**Hard Overrides (Invariants):**
- ethical_A_O idle > 12h + ethical_weight > 0.7 → ethical_A_O leads
- formation_rate < 0.1/hr → strategic_A_W leads

**Shift Detection & Rationale:**
- Tracks `previous_leading` → generates `MotiveShift` with reason
- Human-readable rationale: "Ethical urgency: ethical_A_O idle 14.2h (multiplier 2.0); margin over strategic_A_W: 0.0342"

**Integration:**
- `CouplingSignature` with activation, valence, ethical_weight, prers_profile, stress_triggers, last_fired_hours_ago, valence_trend
- Loads from `SOULManager` + `CouplingMonitor`
- `reconfigure_on_error()` adjusts valence trends per error source

**Required Changes:**
- [ ] Replace eidos `MotiveHierarchy` entirely with coupling-arch version
- [ ] Add `CouplingSignature` dataclass
- [ ] Add `Context` dataclass for selection context
- [ ] Add `MotiveShift` and `LeadingMotiveResult` (richer than eidos version)
- [ ] Implement `compute_leading_score()`, `check_hard_overrides()`, `generate_rationale()`
- [ ] Add `SOULManager` and `CouplingMonitor` dependencies
- [ ] Add `reconfigure_on_error()` for prediction error feedback

---

## 5. MeaningGenerationEngine Integration

### 5.1 Current: None in eidos

No meaning extraction, no constructiveness, no valence gradient updates from experience.

### 5.2 Target: `MeaningGenerationEngine` (coupling-arch)

**Key Capabilities:**
- `process_episode(Episode)` → extracts `Meaning` (PATTERN, HEURISTIC, VALUE_CLARIFICATION, STRATEGIC_INSIGHT, FAILURE_LESSON, LETTER_DELIVERY, LETTER_REFLECTION)
- Cross-episode `generalize_patterns()` → higher abstraction (level 2-3)
- `synthesize_cross_source()` → ethical vs strategic tension resolution
- `integrate_meaning_into_hierarchy()` → updates `CouplingSignature.valence_trend` and `valence`, boosts PRERS profiles
- **T7.7 Invariant**: `meaning_extraction_rate == 0` → NO_SELF_MODIFICATION alert

**Integration Points for Desire Engine:**
- `_generate_meaning_gap_desires()` calls `meaning_engine.get_meaning_stats()`
- Sparse meaning store (<10 total) → CURIOSITY desire
- High failure_lesson count (>3) → UNDERSTANDING desire (ethical_weight=0.8)
- Meaning stats fed into `SystemState.meaning_stats`

**Required Changes:**
- [ ] Port entire `meaning_engine.py` to eidos (or shared)
- [ ] Add `Episode`, `Meaning`, `MeaningType` dataclasses
- [ ] Implement extraction, generalization, synthesis functions
- [ ] Add `MeaningGenerationEngine` class with `meaning_store`, `episode_buffer`, `generalized_meanings`
- [ ] Add `check_meaning_extraction_invariant()` (T7.7)
- [ ] Add `integrate_meaning_into_hierarchy()` hook
- [ ] Wire into autonomy-core tick: process completed goals as episodes

---

## 6. Future-Letters Pipeline Integration

### 6.1 Current: `create_goal_specs()` → `GoalSpec`

```python
def create_goal_specs(self, desires: list[Desire]) -> list[GoalSpec]:
    # Maps Desire → GoalSpec with priority, valence, PRERS dimensions
    # GoalSpec consumed by scheduler/delivery pipeline
```

### 6.2 Target: `_write_desire_to_notes()` → `INTRINSIC_DESIRE` Letter

```python
def _write_desire_to_notes(self, desire: IntrinsicDesire) -> None:
    letter = {
        "letter_id": desire.id,
        "trigger_hash": desire.trigger_hash,
        "state": "PENDING",
        "letter_type": "INTRINSIC_DESIRE",      # NEW template type
        "priority": "HIGH" if intensity > 0.7 else "MEDIUM" if > 0.5 else "LOW",
        "trigger": desire.source,
        "created": datetime.now(UTC).isoformat(),
        "title": f"Intrinsic Desire: {desire.desire_type.value.replace('_', ' ').title()}",
        "content": f"**Source**: {desire.source}\n**Intensity**: {desire.intensity:.2f}\n**Related Motive**: {desire.related_motive}\n**Valence Gap**: {desire.valence_gap_addressed:.2f}\n\n**Description**: {desire.description}\n\n**Suggested Goal**: {desire.suggested_goal}",
        "action_required": desire.suggested_goal,
    }
    append_letter(letter)
```

**Template Addition Required** (in `future_letters_notes.py`):
```python
"intrinsic_desire": """# Intrinsic Desire Letter

**Trigger**: Internal drive for growth or mastery

**Assessment**:
- Desire type and motivation
- Alignment with leading motive
- Resource requirements

**Action Required**: Pursue intrinsic desire."""
```

**Required Changes:**
- [ ] Add `INTRINSIC_DESIRE` template to `future_letters_notes.LETTER_TEMPLATES`
- [ ] Replace `create_goal_specs()` with `_write_desire_to_notes()` (or add both paths)
- [ ] Ensure `append_letter()` is available (port `future_letters_notes.py` or use eidos equivalent)
- [ ] Update cron entry point (`intrinsic_desire_engine.py:main()`) to match eidos scheduling

---

## 7. PRERS Integration Gap

### 7.1 Current: Only PRER-10 (clarity)

```python
clarity = prers_scores.get("clarity", 0.5)
if clarity < 0.4:
    # continual_learning drive
```

### 7.2 Target: Full PRERS-11 + Profiles

```python
PRERS_DIMENSIONS = [
    "PRER-1",   # Objectness
    "PRER-2",   # Agentness
    "PRER-3",   # Geometry
    "PRER-4",   # Topology
    "PRER-5",   # Numbers
    "PRER-6",   # Social
    "PRER-7",   # Compositionality
    "PRER-8",   # Abstraction
    "PRER-9",   # Causal
    "PRER-10",  # Meta-learning / Continual
    "PRER-11",  # Recursive Self-Modeling
]

# Per-coupling PRERS profiles in CouplingSignature.prers_profile
# Meaning extraction maps goal_source → PRERS dimensions
# Strategic insights boost PRERS for validated dimensions
```

**Required Changes:**
- [ ] Add PRERS-11 constants to eidos shared types
- [ ] Track `prer11_activation` in SystemState (baseline 1.0)
- [ ] Add per-motive PRERS profiles to motive hierarchy signatures
- [ ] Update meaning engine `_source_to_prers()` mappings
- [ ] Wire PRERS updates from meaning integration

---

## 8. Ethical_A_O Idle Tracking

### 8.1 Current: Only coupling strength threshold

```python
ethical_coupling = state.active_couplings.get("ethical_A_O", 0.0)
if ethical_coupling < 0.3:
    # ethical_alignment desire
```

### 8.2 Target: Idle hours + valence + PRER validation

```python
ethical_valence = state.valence_gradients.get("ethical_A_O", 0.0)
ethical_idle = state.ethical_A_O_idle_hours

# Idle > 6h → PROTECTION desire (intensity scales with idle)
# Negative valence → PROTECTION desire
# Suggested goal: "Re-engage ethical coupling through PRER-2/6/9 validation"
# Hard override in motive hierarchy: idle > 12h + ethical_weight > 0.7 → ethical_A_O leads
```

**Required Changes:**
- [ ] Add `ethical_A_O_idle_hours` tracking in autonomy-core (increment each tick when ethical_A_O not fired)
- [ ] Add `strategic_A_W_idle_hours` for symmetry
- [ ] Update ethical drive generation to use idle hours
- [ ] Add PRER-2/6/9 references in suggested goals

---

## 9. Mastery Refinement (Novel Capability)

### 9.1 Current: None

No mechanism for refining already-strong areas.

### 9.2 Target: Probabilistic mastery refinement

```python
def _generate_mastery_desires(self, state: SystemState) -> list[IntrinsicDesire]:
    for motive_id, valence in state.valence_gradients.items():
        if valence > 0.5:                    # Already strong
            if random.random() < 0.2:        # 20% chance per cycle
                # MASTERY_REFINEMENT desire
                # valence_gap = 0.0 (not a gap, but refinement)
                # intensity = 0.3 (low priority)
                # mastery_score = 0.9
```

**Purpose:** Prevents over-optimization on weaknesses only; maintains excellence in strengths.

**Required Changes:**
- [ ] Add `_generate_mastery_desires()` method
- [ ] Add `MASTERY_REFINEMENT` to `IntrinsicDesireType`
- [ ] Ensure valence_gradients tracks positive valence per motive

---

## 10. Deduplication & Quality Control

### 10.1 Current: Global `_seen_triggers` set

```python
def _deduplicate(self, desires: list[Desire]) -> list[Desire]:
    unique = []
    for desire in desires:
        if desire.trigger_hash not in self._seen_triggers:
            self._seen_triggers.add(desire.trigger_hash)
            unique.append(desire)
    return unique
```

**Problem:** Permanent memory — once a trigger is seen, never generated again, even if conditions recur.

### 10.2 Target: Intensity threshold + top-N cap (no permanent memory)

```python
# Filter by intensity threshold
filtered = [d for d in desires if d.intensity >= 0.3]

# Sort by intensity (highest first)
filtered.sort(key=lambda d: d.intensity, reverse=True)

# Limit to top N to avoid flooding
filtered = filtered[:5]
```

**Trigger hash still used** for idempotency within a single generation cycle (via `future_letters_notes` compaction), but not permanent suppression.

**Required Changes:**
- [ ] Remove `_seen_triggers` permanent set
- [ ] Add intensity threshold (0.3)
- [ ] Add top-N limit (5)
- [ ] Keep `trigger_hash` for letter deduplication via `future_letters_notes.compact_notes()`

---

## 11. Cron Entry Point Differences

### 11.1 Current: `intrinsic_desire_wrapped.py` (eidos)

Runs every 6 hours (`0 */6 * * *`), calls `IntrinsicDesireEngine.generate_desires()` with state from MCP services, creates `GoalSpec`s.

### 11.2 Target: `intrinsic_desire_engine.py:main()` (coupling-arch)

```python
def main():
    executor = AutonomousExecutor()
    executor.autonomous_tick()  # Full autonomous cycle
    
    formation_stats = executor.coupling_monitor.get_formation_rate()
    formation_rate = formation_stats.get("rate_per_hour", 1.0)
    
    leading_motive = "adaptive_A_A"
    if hasattr(executor, "motive_hierarchy") and executor.motive_hierarchy.previous_leading:
        leading_motive = executor.motive_hierarchy.previous_leading.id
    
    # Build valence gradients from motive hierarchy signatures
    valence_gradients = {}
    for sig in executor.motive_hierarchy.signatures:
        valence_gradients[sig.id] = sig.valence
    
    state = SystemState(
        coupling_formation_rate=formation_rate,
        ethical_A_O_idle_hours=0.0,  # Would need tracking
        strategic_A_W_idle_hours=0.0,
        valence_gradients=valence_gradients,
        prediction_error_rate=0.0,
        leading_motive=leading_motive,
        prer11_activation=1.0,
    )
    
    engine = IntrinsicDesireEngine()
    desires = engine.generate_desires(state)
    # Desires written to notes.md via _write_desire_to_notes()
```

**Required Changes:**
- [ ] Update eidos cron wrapper to build full coupling-arch `SystemState`
- [ ] Integrate `CouplingMonitor` for formation rate
- [ ] Integrate `MotiveHierarchy` for leading motive and valence gradients
- [ ] Track idle hours for ethical_A_O and strategic_A_W
- [ ] Ensure `prer11_activation` is available

---

## 12. Migration Priority Matrix

| Priority | Item                                                                | Effort | Dependencies                                        |
|----------|---------------------------------------------------------------------|--------|-----------------------------------------------------|
| **P0**   | Replace `Desire` → `IntrinsicDesire` data model                     | High   | None                                                |
| **P0**   | Replace `MotiveHierarchy` with coupling-arch version                | High   | `CouplingMonitor`, `SOULManager`                    |
| **P0**   | Implement 6 generative desire methods                               | High   | `MeaningGenerationEngine`, `SystemState` extensions |
| **P0**   | Extend `SystemState` with all required fields                       | Medium | Autonomy-core tick integration                      |
| **P1**   | Port `MeaningGenerationEngine` + `Episode`/`Meaning`                | High   | `future_letters_notes`, goal completion tracking    |
| **P1**   | Add `INTRINSIC_DESIRE` letter template + `_write_desire_to_notes()` | Low    | `future_letters_notes` port                         |
| **P1**   | Add `ethical_A_O_idle_hours` / `strategic_A_W_idle_hours` tracking  | Medium | Autonomy-core tick                                  |
| **P1**   | Add PRERS-11 constants + `prer11_activation` tracking               | Low    | Shared types                                        |
| **P2**   | Replace deduplication with intensity threshold + top-N              | Low    | None                                                |
| **P2**   | Add mastery refinement desires                                      | Low    | Valence gradients                                   |
| **P2**   | Update cron wrapper to build full SystemState                       | Medium | `CouplingMonitor`, `MotiveHierarchy`                |

---

## 13. Integration Point Summary

```
┌─────────────────────────────────────────────────────────────────┐
│                    AUTONOMY-CORE TICK (30s)                     │
├─────────────────────────────────────────────────────────────────┤
│  1. Apperception (8780) → SystemState building                 │
│  2. Predict-Learn (8781) → prediction_error_rate, PRERS        │
│  3. Reflexd (8770) → coupling formation, valence_gradients     │
│  4. Temporal Store (8782) → episode history                    │
│  5. Curiosity (8790) → prer11_activation, novelty              │
│  6. CouplingMonitor → formation_rate, idle_hours, signatures   │
│  7. MotiveHierarchy → leading_motive, valence_trends           │
│  8. MeaningGenerationEngine → meaning_stats, valence_impacts   │
│  9. IntrinsicDesireEngine (every 6h) → desires → notes.md      │
│ 10. Future-Letters Scheduler → delivery → goal creation        │
└─────────────────────────────────────────────────────────────────┘
```

---

## 14. Recommendation

**G1 Design Review Decision Required:**

1. **Approve full migration** — Replace eidos `desire.py` with coupling-arch `intrinsic_desire_engine.py` adapted to eidos service patterns (config, MCP clients, SystemState adapter)
2. **Phase approach** — 
   - Phase 1A: Data model + SystemState extensions + 6 generative methods
   - Phase 1B: MotiveHierarchy + MeaningGenerationEngine
   - Phase 1C: Future-Letters integration + cron update
3. **Hybrid** — Keep eidos `MotiveHierarchy` for now, only upgrade desire generation

**Erika's Call:** The coupling-arch version is architecturally superior (autonomous, teleological, constructive) but requires significant dependency additions. The P0 items are blockers for any meaningful upgrade.

---

*Report generated for G1 Design Review. Awaiting Erika approval before implementation begins.*