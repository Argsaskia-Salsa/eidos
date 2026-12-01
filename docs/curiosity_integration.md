# Curiosity Service Integration Guide

This document describes how to integrate the Curiosity Service with Autonomy Core and other Eidos services.

## Architecture Overview

```
┌──────────────────┐     MCP      ┌──────────────────┐
│  Autonomy Core   │─────────────▶│ Curiosity Service│
│  (every 15min)   │◀─────────────│  (every 60s)     │
└──────────────────┘  curiosity_  └──────────────────┘
        │              tick
        ▼
┌──────────────────┐
│  LLM Gateway     │  (temperature modulation)
│  Bicameral       │  (Pixie weight modulation)
│  Goal Generator  │  (spawn threshold modulation)
└──────────────────┘
```

## Required Changes

### 1. Autonomy Core Config (`autonomy-core/config.yaml`)

Add curiosity MCP endpoint:

```yaml
autonomy:
  # ... existing config ...
  curiosity_mcp_url: "http://localhost:8790"
  curiosity_tick_interval: 60  # seconds (or every N autonomy ticks)
  curiosity_enabled: true
```

### 2. Autonomy Core State (`autonomy-core/src/autonomy_core/state.py`)

Add curiosity drive fields to `StateVector`:

```python
@dataclass
class StateVector:
    # ... existing fields ...
    curiosity_drive: float = 0.3
    curiosity_components: dict[str, float] = field(default_factory=dict)
    curiosity_safety_gate: bool = True
    curiosity_modulations: dict[str, float] = field(default_factory=dict)
    last_curiosity_tick: datetime | None = None
```

Add to `to_system_state()`:

```python
def to_system_state(self) -> SystemState:
    return SystemState(
        # ... existing ...
        curiosity_drive=self.curiosity_drive,
        curiosity_safety_gate=self.curiosity_safety_gate,
    )
```

### 3. Autonomy Core SystemState (`shared/src/eidos_shared/types.py`)

Add curiosity fields to `SystemState`:

```python
@dataclass
class SystemState:
    # ... existing ...
    curiosity_drive: float = 0.3
    curiosity_safety_gate: bool = True
```

### 4. Autonomy Core Client (`autonomy-core/src/autonomy_core/mcp_client.py`)

Add CuriosityClient:

```python
class CuriosityClient:
    def __init__(self, base_url: str, timeout: float = 30.0, max_retries: int = 3):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._client: httpx.AsyncClient | None = None

    async def _ensure_client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None

    async def tick(self, system_state: dict, world_model_data: dict = None,
                   relational_data: dict = None, competence_data: dict = None) -> dict:
        await self._ensure_client()
        payload = {
            "system_state": system_state,
            "world_model_data": world_model_data or {},
            "relational_data": relational_data or {},
            "competence_data": competence_data or {},
        }
        response = await self._client.post(
            f"{self.base_url}/mcp/call",
            json={"tool": "curiosity_tick", "arguments": payload}
        )
        response.raise_for_status()
        return response.json()

    async def get_drive(self) -> dict:
        await self._ensure_client()
        response = await self._client.post(
            f"{self.base_url}/mcp/call",
            json={"tool": "curiosity_get_drive", "arguments": {}}
        )
        response.raise_for_status()
        return response.json()

    async def generate_goals(self, max_goals: int = 3) -> dict:
        await self._ensure_client()
        response = await self._client.post(
            f"{self.base_url}/mcp/call",
            json={"tool": "curiosity_generate_goals", "arguments": {"max_goals": max_goals}}
        )
        response.raise_for_status()
        return response.json()
```

### 5. Autonomy Core Factory (`autonomy-core/src/autonomy_core/tick.py`)

Add curiosity client to `create_core`:

```python
# In imports
from autonomy_core.mcp_client import CuriosityClient

# In create_core
curiosity_client = CuriosityClient(
    base_url=config.curiosity_mcp_url,
    timeout=config.mcp_timeout,
    max_retries=config.mcp_max_retries,
)

core = AutonomousCore(
    # ... existing ...
    curiosity_client=curiosity_client,
)
```

### 6. AutonomousCore (`autonomy-core/src/autonomy_core/core.py`)

Add curiosity integration to tick loop:

```python
class AutonomousCore:
    def __init__(self, ..., curiosity_client: CuriosityClient | None = None, **kwargs):
        # ... existing ...
        self.curiosity_client = curiosity_client
        self._curiosity_tick_counter = 0

    async def autonomous_tick(self, external_input: dict | None = None) -> TickResult:
        # ... existing setup ...
        
        # Run curiosity tick (every N autonomy ticks)
        curiosity_interval = getattr(self.config, 'curiosity_tick_interval', 60) // self.config.tick_interval
        self._curiosity_tick_counter += 1
        
        if self._curiosity_tick_counter >= curiosity_interval and self.curiosity_client:
            self._curiosity_tick_counter = 0
            await self._run_curiosity_tick(system_state)

        # ... rest of tick ...

    async def _run_curiosity_tick(self, system_state: SystemState) -> None:
        """Run curiosity cycle and apply modulations."""
        try:
            # Build relational data from state
            relational_data = {}
            # TODO: Get from identity service or relational memory
            # For now, use coupling strengths as proxy
            for coupling_type, strength in system_state.active_couplings.items():
                if strength < 0.4:  # Weak coupling = high uncertainty
                    agent_id = coupling_type  # Map coupling to agent
                    relational_data[agent_id] = {
                        "trust_uncertainty": 1.0 - strength,
                        "intention_entropy": 0.5,
                        "importance": 2.0 if "A_O" in coupling_type else 1.0,
                    }

            # Build competence data from PRERS scores
            competence_data = {}
            for dim, score in system_state.prers_scores.items():
                if score < 0.7:  # Room for improvement
                    competence_data[dim] = {
                        "mastery": score,
                        "learning_velocity": 0.05,  # TODO: track actual velocity
                    }

            # Call curiosity service
            result = await self.curiosity_client.tick(
                system_state={
                    "stress_level": system_state.stress_level,
                    "coherence": system_state.coherence,
                },
                relational_data=relational_data or None,
                competence_data=competence_data or None,
            )

            # Parse result
            drive_data = result.get("result", {}).get("structuredContent", {})
            if not drive_data and "structured_content" in result:
                drive_data = result["structured_content"]
            
            if drive_data:
                # Store in state
                self.state.curiosity_drive = drive_data.get("drive_value", 0.3)
                self.state.curiosity_components = drive_data.get("components", {})
                self.state.curiosity_safety_gate = drive_data.get("safety_gate_open", True)
                self.state.curiosity_modulations = drive_data.get("modulations", {})
                self.state.last_curiosity_tick = datetime.now(UTC)

                # Apply modulations
                self._apply_curiosity_modulations(drive_data.get("modulations", {}))

        except Exception as e:
            logger.warning("curiosity_tick_failed", error=str(e))

    def _apply_curiosity_modulations(self, modulations: dict[str, float]) -> None:
        """Apply curiosity modulations to system parameters."""
        # LLM temperature modulation
        if "llm_temperature" in modulations:
            self.config.llm_temperature = modulations["llm_temperature"]
        
        # Pixie weight modulation - store for bicameral
        if "pixie_weight" in modulations:
            self.state.pixie_weight_modulation = modulations["pixie_weight"]
        
        # Goal spawn threshold - store for desire engine
        if "goal_spawn_threshold" in modulations:
            self.state.goal_spawn_threshold = modulations["goal_spawn_threshold"]
```

### 7. Bicameral Integration (`identity/bicameral.py`)

Modify voice weight calculation:

```python
def synthesize(self, deliberations: list[Deliberation]) -> Synthesis:
    # Get Pixie modulation from state
    pixie_mod = getattr(state, 'pixie_weight_modulation', 1.0)
    
    # Apply to voice weights
    for vid, contrib in voice_contributions.items():
        if vid == "pixie":
            contrib.confidence *= pixie_mod
            # Or multiply weight in aggregation
    
    # ... rest of synthesis
```

### 8. Desire Engine Integration (`autonomy-core/src/autonomy_core/desire.py`)

Modify goal spawn threshold:

```python
class IntrinsicDesireEngine:
    def create_goal_specs(self, desires: list[Desire]) -> list[GoalSpec]:
        # Get threshold modulation
        threshold = getattr(state, 'goal_spawn_threshold', 0.5)
        
        # Filter desires below modulated threshold
        filtered = [d for d in desires if d.urgency >= threshold]
        
        # ... rest of conversion
```

### 9. LLM Gateway Integration

The LLM Gateway should read `config.llm_temperature` which is modulated by curiosity drive.

## Deployment

### Systemd Service Order

```ini
# curiosity.service
After=network.target identity.service predict-learn.service autonomy-core.service
Requires=identity.service predict-learn.service autonomy-core.service

# autonomy-core.service (add curiosity dependency)
After=network.target curiosity.service
Requires=curiosity.service
```

### Environment Variables

```bash
# .env for curiosity
CURIOSITY_MCP_PORT=8790
CURIOSITY_MONITOR_PORT=8791
CURIOSITY_AUTONOMY_CORE_MCP_URL=http://localhost:8783
CURIOSITY_IDENTITY_MCP_URL=http://localhost:8776
CURIOSITY_PREDICT_LEARN_MCP_URL=http://localhost:8781

# .env for autonomy-core
AUTONOMY_CURIOSITY_MCP_URL=http://localhost:8790
AUTONOMY_CURIOSITY_TICK_INTERVAL=60
AUTONOMY_CURIOSITY_ENABLED=true
```

## Testing Integration

```bash
# 1. Start curiosity service
systemctl start curiosity

# 2. Verify health
curl http://localhost:8791/health

# 3. Test curiosity tick
curl -X POST http://localhost:8790/mcp/call \
  -H "Content-Type: application/json" \
  -d '{"tool": "curiosity_tick", "arguments": {"system_state": {"stress_level": 0.2, "coherence": 0.8}}}'

# 4. Start autonomy-core
systemctl start autonomy-core

# 5. Check autonomy-core logs for curiosity integration
journalctl -u autonomy-core -f | grep curiosity
```

## Debug UI

- Curiosity: `http://localhost:8791/debug/curiosity.html`
- Autonomy Core: `http://localhost:8784/tests/debug/` (port + 1)

## Key Design Decisions

1. **Separate Service**: Curiosity runs as independent service with its own tick loop (60s) to avoid blocking autonomy-core (15s).

2. **MCP Interface**: Uses FastMCP for tool-based interaction, consistent with other Eidos services.

3. **Modulation Not Control**: Curiosity *modulates* parameters (temperature, weights, thresholds) but doesn't *directly control* actions. Autonomy Core remains the decision authority.

4. **Safety Gate**: Curiosity drive drops to 0 when stress > 0.7 or coherence < 0.3, preventing exploration during crisis.

5. **Relational Weight**: Relational gaps get 2.5x weight in drive computation, reflecting Erika's social-first epistemology.

6. **Diversity in Goals**: UCB + diversity bonus ensures goals from multiple sources (not just highest epistemic value).

## Future Extensions

- [ ] World model latent vectors from predict-learn
- [ ] Actual learning velocity tracking per skill
- [ ] Surprise resolution feedback to predict-learn
- [ ] Dream cycle integration for offline curiosity consolidation
- [ ] Cross-agent curiosity sharing via identity service