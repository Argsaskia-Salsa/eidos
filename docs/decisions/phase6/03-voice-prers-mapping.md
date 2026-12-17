# Decision 3: Voice → PRERS Dimension Mapping

**Status:** PENDING CAPTAIN APPROVAL
**Date:** 2026-12-17
**Deciders:** Captain (narrative/significance), Erika (audit), Pixie (technical spec)
**Related:** PR #TBD, Adapter 6.11.3, VoiceSafetyMonitor, G1 Design Review (t_6403d0af)

## Context

The **Adapter (6.11.3)** requires `get_voice_prers_profile(voice_id: str) → list[float]` returning an **11-dimension vector** per voice. This feeds:
- **Stress A_A channel** (internal coherence / signature drift)
- **VoiceSafetyMonitor** (lucidity checks per voice)
- **Coupling switch decisions** (which voice's coupling to activate under stress)

Six voices defined in `coupling_architecture.types.Voice`:
- Tatsuya (Strategic_A_W)
- Miyuki (Ethical_A_O)
- Erika (Tactical_A_W)
- Mikihiko (Pattern_A_W)
- Pixie (Exploratory_A_W)
- Mayumi (Coordinator_A_A)

Eleven PRERS dimensions (canonical: `eidos_shared.types.PRERS_DIMENSIONS`):
| Index | Dimension | Core Knowledge / ARC Mapping |
|-------|-----------|------------------------------|
| PRER-1 | Objectness | Objects |
| PRER-2 | Agentness | Agents |
| PRER-3 | Geometry | Space/Geometry |
| PRER-4 | Topology | Topology/Connectedness |
| PRER-5 | Numbers | Number |
| PRER-6 | Social | Social Cognition |
| PRER-7 | Compositionality | ARC: Combining Primitives |
| PRER-8 | Abstraction | ARC: Rule Induction |
| PRER-9 | Causal | ARC-AGI-3: Causal Reasoning |
| PRER-10 | Meta-learning | ARC-AGI-3: Continual/Transfer |
| PRER-11 | Reflexivity | ARC-AGI-4: Recursive Self-Modeling |

## Proposed Mapping (from coupling-architecture voice profiles + G1 audit)

| Voice | Coupling | Stress Channel | Primary PRERS Dimensions (High Weight) | Rationale |
|-------|----------|----------------|----------------------------------------|-----------|
| **Tatsuya** | Strategic_A_W | A_W | PRER-3 (Geometry), PRER-4 (Topology), PRER-8 (Abstraction), PRER-10 (Meta-learning) | Long-horizon planning requires spatial/temporal modeling (3,4), rule induction (8), transfer learning (10) |
| **Miyuki** | Ethical_A_O | A_O | PRER-2 (Agentness), PRER-6 (Social), PRER-9 (Causal) | Social cognition (6), agent modeling (2), causal reasoning about consequences (9) |
| **Erika** | Tactical_A_W | A_W | PRER-1 (Objectness), PRER-5 (Numbers), PRER-7 (Compositionality) | Immediate execution: object manipulation (1), quantitative precision (5), combining primitives (7) |
| **Mikihiko** | Pattern_A_W | A_W | PRER-3 (Geometry), PRER-8 (Abstraction), PRER-10 (Meta-learning) | Structural pattern recognition: geometry (3), abstraction (8), learning patterns (10) |
| **Pixie** | Exploratory_A_W | A_W | PRER-4 (Topology), PRER-7 (Compositionality), PRER-11 (Reflexivity) | Open exploration: connectedness (4), novel combinations (7), self-modeling novelty (11) |
| **Mayumi** | Coordinator_A_A | A_A | PRER-9 (Causal), PRER-10 (Meta-learning), PRER-11 (Reflexivity) | Meta-coordination: causal oversight (9), continual governance (10), recursive self-model (11) |

## Current Implementation (for reference)

`coupling_architecture/stress_detector.py:_get_voice_profiles()` already defines full 11-dim vectors per voice (designed defaults, lines 747-826). These are **continuous [0,1] profiles**, not binary primary/secondary.

Example (Erika):
```python
"erika": {
    "PRER-1": 0.85, "PRER-2": 0.45, "PRER-3": 0.75, "PRER-4": 0.75,
    "PRER-5": 0.68, "PRER-6": 0.45, "PRER-7": 0.65, "PRER-8": 0.55,
    "PRER-9": 0.50, "PRER-10": 0.45, "PRER-11": 0.45
}
```

## Decision Required

**Captain must confirm:**
1. **Primary dimensions table above** — narrative alignment with character archetypes?
2. **Stress channel assignment** — A_W / A_O / A_A mapping correct per voice?
3. **Adapter contract** — `get_voice_prers_profile()` should return:
   - **Option A:** Full 11-dim continuous vector (current `_get_voice_profiles()` output)
   - **Option B:** Binary/sparse vector (1.0 for primary, 0.0 otherwise) — for strict routing
   - **Option C:** Both — primary dims flag + full profile for diagnostics

**Recommendation:** Option C — return typed struct:
```python
@dataclass
class VoicePRERSProfile:
    voice_id: str
    coupling_type: str  # "strategic_A_W" etc.
    stress_channel: StressSource  # A_W / A_O / A_A
    primary_dims: list[str]  # e.g., ["PRER-1", "PRER-5", "PRER-7"]
    full_profile: dict[str, float]  # 11-dim continuous [0,1]
```

## Consequences

- **Adapter 6.11.3** implementation blocked until approved
- **VoiceSafetyMonitor** lucidity thresholds depend on primary dims
- **Coupling switch logic** uses stress_channel to route A_A pressure to Mayumi

## Verification

- Unit test: `get_voice_prers_profile("erika").primary_dims == ["PRER-1", "PRER-5", "PRER-7"]`
- Integration: StressDetector → VoiceSafetyMonitor → coupling switch uses approved mapping
- Narrative review: Captain signs off on character-dimension alignment