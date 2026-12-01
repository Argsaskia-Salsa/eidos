# Curiosity Service

Epistemic drive and exploration goal generation for the Eidos cognitive architecture.

## Overview

The Curiosity Service implements a computational model of the **SEEKING system** (Panksepp, 1998) — the dopaminergic "wanting" circuitry that drives exploration, novelty-seeking, and epistemic foraging. It integrates four distinct sources of epistemic value:

| Source | Biological Analog | Implementation |
|--------|-------------------|----------------|
| **Model Uncertainty** | Hippocampal-entorhinal prediction error | Latent frontier tracking with info-gain estimation |
| **Prediction Error / Surprise** | Locus coeruleus-NE → phasic dopamine | Novelty buffer with embedding-based deduplication |
| **Relational Gaps** | Social cognition / theory of mind | Agent-specific trust uncertainty + intention entropy |
| **Competence Progress** | Learning progress / intrinsic motivation | Skill mastery + learning velocity tracking |

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    CURIOSITY ENGINE                             │
├─────────────────────────────────────────────────────────────────┤
│  NoveltyBuffer ◄── surprise embeddings                         │
│  WorldModelUncertainty ◄── latent vectors + uncertainties      │
│  RelationalGapTracker ◄── agent trust/intention models         │
│  CompetenceTracker ◄── skill mastery + velocity                │
│                           │                                     │
│                           ▼                                     │
│              CuriosityDrive Computation                         │
│  (weighted sum + safety gate + exponential decay to baseline)  │
│                           │                                     │
│                           ▼                                     │
│              Exploration Goal Generation                        │
│  (UCB + diversity bonus across sources)                        │
└─────────────────────────────────────────────────────────────────┘
                           │
          ┌────────────────┼────────────────┐
          ▼                ▼                ▼
   ┌─────────────┐  ┌─────────────┐  ┌─────────────┐
   │ Autonomy    │  │ LLM Gateway │  │ Bicameral   │
   │ Core        │  │ (temp mod)  │  │ (Pixie wt)  │
   └─────────────┘  └─────────────┘  └─────────────┘
```

## Drive Modulation Outputs

The curiosity drive modulates three key parameters in the wider architecture:

| Parameter | Formula | Effect |
|-----------|---------|--------|
| **LLM Temperature** | `base + (drive - 0.5) * 0.4` | Higher curiosity → more exploratory sampling |
| **Pixie Voice Weight** | `base * (0.5 + drive)` | Higher curiosity → more weight to exploratory voice |
| **Goal Spawn Threshold** | `base * (1 - drive * 0.5)` | Higher curiosity → lower threshold for surprise→goal |

## API

### MCP Tools (FastMCP)

| Tool | Description |
|------|-------------|
| `curiosity_tick` | Run curiosity cycle with system state |
| `curiosity_get_drive` | Get current drive state |
| `curiosity_generate_goals` | Generate exploration goals |
| `curiosity_add_surprise` | Add surprise to novelty buffer |
| `curiosity_update_world_model` | Update uncertainty frontier |
| `curiosity_update_relational` | Update agent relational model |
| `curiosity_update_competence` | Update skill progress |
| `curiosity_mark_surprise_resolved` | Mark surprise resolved |
| `curiosity_get_status` | Get service statistics |
| `health_check` | Health check |

### HTTP Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /health` | Health check |
| `GET /api/curiosity/drive` | Current drive + modulations |
| `GET /api/curiosity/goals` | Generated exploration goals |
| `GET /api/curiosity/status` | Service statistics |
| `GET /api/curiosity/novelty` | Novelty buffer contents |
| `GET /api/curiosity/frontier` | World model uncertainty frontier |
| `GET /api/curiosity/relational` | Active relational gaps |
| `GET /api/curiosity/competence` | Skill progress |
| `GET /debug/curiosity.html` | Debug UI |

## Configuration

Key settings (via `config.yaml` or `CURIOSITY_` env vars):

```yaml
curiosity:
  mcp_port: 8790
  monitor_port: 8791
  tick_interval: 60

  novelty_buffer:
    max_size: 1000
    surprise_threshold: 0.7
    decay_rate: 0.95

  world_model:
    uncertainty_threshold: 0.6
    info_gain_threshold: 0.1

  relational:
    trust_uncertainty_threshold: 0.4
    importance_weight: 1.5

  safety:
    stress_threshold: 0.7
    coherence_threshold: 0.3

  drive:
    baseline: 0.3
    decay_half_life_hours: 4.0
```

## Integration with Autonomy Core

The Autonomy Core should call `curiosity_tick` each tick (or every N ticks) with:

```python
drive = await curiosity_client.call_tool("curiosity_tick", {
    "system_state": {
        "stress_level": state.stress_level,
        "coherence": state.coherence,
    },
    "world_model_data": {
        "latent_vectors": [...],
        "uncertainties": [...],
        "contexts": [...],
    },
    "relational_data": {
        "tatsuya": {"trust_uncertainty": 0.3, "intention_entropy": 0.4, "importance": 2.0},
        ...
    },
    "competence_data": {
        "yamatsunami": {"mastery": 0.6, "learning_velocity": 0.08},
        ...
    },
})
```

Then use `drive.modulations` to adjust LLM temperature, Pixie weight, and goal spawn threshold.

## Running

```bash
# Development (both MCP + HTTP monitor)
python -m curiosity

# MCP only (stdio)
python -m curiosity --mode mcp

# HTTP monitor only
python -m curiosity --mode monitor

# Systemd (production)
systemctl enable --now curiosity.service
```

## Debug UI

Open `http://localhost:8791/debug/curiosity.html` for real-time visualization of:
- Curiosity drive + components
- Exploration goals by source
- Novelty buffer (unresolved surprises)
- World model uncertainty frontier
- Relational gaps
- Competence progress

## Tests

```bash
pytest services/curiosity/tests/ -v
```

## Dependencies

- `eidos-shared` (types, config)
- `fastmcp` (MCP server)
- `aiohttp` (HTTP monitor)
- `numpy`, `scikit-learn` (embeddings, similarity)
- `pyyaml`, `pydantic-settings` (config)
- `httpx`, `portalocker`, `tenacity` (resilience)