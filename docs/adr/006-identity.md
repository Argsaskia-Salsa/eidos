# ADR 006: Identity Service - SoulManager + Bicameral Deliberation + DreamCycle

## Status
Accepted

## Context
The system needs a nightly identity evolution process that updates SOUL.md through 5-voice deliberation and generates identity anchors. This was previously in `coupling-architecture/soul_manager.py`, `dream_cycle.py`, `voice_*.py`.

## Decision
Create `identity` as a scheduled service (systemd timer, 05:00 UTC) with:
- **SoulManager**: Loads/saves SOUL.md, tracks evolution_vector, manages identity anchors
- **Bicameral Deliberation**: 5 voices (tatsuya/strategic, miyuki/ethical, erika/tactical, mikihiko/pattern, pixie/exploratory)
- **DreamCycle**: Collects logs → spawns voices → deliberates → synthesizes → updates SOUL.md → updates PRERS → generates identity.md → compacts future-letters
- **Hindsight Integration**: Uses `hindsight.reflect()` for hypotheses, `retain()` for results
- **Voice Contract**: Each voice implements `deliberate(context) -> DeliberationResult`

## Consequences
- **Positive**: Structured identity evolution, audit trail in SOUL.md, voice diversity for robust decisions
- **Negative**: LLM calls in dream cycle add latency/cost; runs offline at 05:00 UTC
- **Risks**: Voice consensus failure; mitigated by synthesis conflict resolution

## Alternatives Considered
- Single LLM call for identity update: Rejected - no deliberation structure, single point of failure
- Continuous identity updates: Rejected - too frequent, disrupts autonomy-core tick
- Hardcoded identity: Rejected - no adaptation, no growth

## Implementation Notes
- `soul.py`: SoulManager with load/save/evolution_vector
- `voices/`: 5 voice implementations with distinct perspectives
- `bicameral.py`: spawn_voices, synthesize with consensus building
- `dream.py`: run_dream_cycle() orchestrating full pipeline
- Systemd: `dream-cycle.timer` (OnCalendar=05:00 UTC)
- Config: soul_path, dream_hour, consolidation_window_days, voice_configs, llm_gateway_url