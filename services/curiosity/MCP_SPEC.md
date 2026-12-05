# Curiosity MCP Server Specification

**Service**: `curiosity` (MCP over stdio / streamable-http)
**Ports**: MCP 8790, Monitor HTTP 8791
**Identity**: Autonomous SEEKING drive for Coupling Architecture

---

## Tools (4 core + 2 admin)

### 1. `observe` — Raw perception intake
```json
{
  "name": "observe",
  "description": "Ingest raw observation from any source (web, API, file, sensor). Returns observation_id for tracking.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "source": {"type": "string", "enum": ["web", "arxiv", "youtube", "github", "rss", "file", "custom"]},
      "uri": {"type": "string", "description": "URL, path, or identifier"},
      "query": {"type": "string", "description": "Optional search/filter query"},
      "context_tags": {"type": "array", "items": {"type": "string"}, "description": "Domain tags for routing (e.g., ['ai-safety', 'strungatsky', 'non-interference'])"},
      "priority": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5}
    },
    "required": ["source", "uri"]
  },
  "outputSchema": {
    "type": "object",
    "properties": {
      "observation_id": {"type": "string"},
      "content_preview": {"type": "string"},
      "novelty_score": {"type": "number"},
      "uncertainty_score": {"type": "number"},
      "relational_gaps": {"type": "array", "items": {"type": "string"}}
    }
  }
}
```

### 2. `hypothesize` — Generate explanatory candidates
```json
{
  "name": "hypothesize",
  "description": "Generate hypotheses explaining observations. Uses WorldModel + RelationalGapTracker.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "observation_ids": {"type": "array", "items": {"type": "string"}},
      "voice_perspective": {"type": "string", "enum": ["tatsuya", "miyuki", "erika", "mikihiko", "pixie", "synthesis"]},
      "hypothesis_count": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
      "constraint": {"type": "string", "description": "Optional: 'falsifiable', 'actionable', 'ethical', 'strategic'"}
    },
    "required": ["observation_ids"]
  },
  "outputSchema": {
    "type": "object",
    "properties": {
      "hypotheses": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "id": {"type": "string"},
            "statement": {"type": "string"},
            "confidence": {"type": "number"},
            "falsification_criteria": {"type": "string"},
            "voice": {"type": "string"},
            "prers_impact": {"type": "object"}
          }
        }
      }
    }
  }
}
```

### 3. `verify` — Test hypotheses against evidence
```json
{
  "name": "verify",
  "description": "Verify/falsify hypotheses using grounded citations, experiments, or cross-reference.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "hypothesis_ids": {"type": "array", "items": {"type": "string"}},
      "method": {"type": "string", "enum": ["citation_search", "experiment", "cross_reference", "simulation", "expert_query"]},
      "evidence_threshold": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.7}
    },
    "required": ["hypothesis_ids"]
  },
  "outputSchema": {
    "type": "object",
    "properties": {
      "results": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "hypothesis_id": {"type": "string"},
            "status": {"type": "string", "enum": ["supported", "falsified", "inconclusive", "partial"]},
            "evidence": {"type": "array", "items": {"type": "string"}},
            "confidence_delta": {"type": "number"},
            "new_gaps": {"type": "array", "items": {"type": "string"}}
          }
        }
      }
    }
  }
}
```

### 4. `consolidate` — Integrate verified knowledge
```json
{
  "name": "consolidate",
  "description": "Write verified insights to long-term memory (hindsight, wiki, SOUL.md evolution).",
  "inputSchema": {
    "type": "object",
    "properties": {
      "verified_hypotheses": {"type": "array", "items": {"type": "string"}},
      "target": {"type": "string", "enum": ["hindsight", "wiki", "soul_evolution", "voice_soul", "all"]},
      "context_note": {"type": "string"}
    },
    "required": ["verified_hypotheses"]
  },
  "outputSchema": {
    "type": "object",
    "properties": {
      "consolidated_count": {"type": "integer"},
      "evolution_deltas": {"type": "object"},
      "wiki_entries": {"type": "array", "items": {"type": "string"}},
      "hindsight_ids": {"type": "array", "items": {"type": "string"}}
    }
  }
}
```

### 5. `status` — Admin: daemon health
```json
{
  "name": "status",
  "description": "Get curiosity daemon state: buffer sizes, drive levels, recent cycles.",
  "inputSchema": {"type": "object", "properties": {}},
  "outputSchema": {
    "type": "object",
    "properties": {
      "novelty_buffer_size": {"type": "integer"},
      "hypothesis_queue_depth": {"type": "integer"},
      "verification_pending": {"type": "integer"},
      "drive_levels": {"type": "object"},
      "last_cycle_ts": {"type": "string"},
      "cycles_completed": {"type": "integer"}
    }
  }
}
```

### 6. `configure` — Admin: tune parameters
```json
{
  "name": "configure",
  "description": "Adjust curiosity drive parameters at runtime.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "novelty_threshold": {"type": "number"},
      "uncertainty_weight": {"type": "number"},
      "relational_gap_weight": {"type": "number"},
      "competence_weight": {"type": "number"},
      "safety_gate_stress_threshold": {"type": "number"},
      "safety_gate_coherence_threshold": {"type": "number"},
      "cycle_interval_sec": {"type": "integer"}
    }
  },
  "outputSchema": {
    "type": "object",
    "properties": {
      "updated": {"type": "object"},
      "effective": {"type": "object"}
    }
  }
}
```

---

## Data Structures (internal)

### NoveltyBuffer Entry
```python
@dataclass
class NoveltyEntry:
    observation_id: str
    timestamp: datetime
    content: str
    source: str
    novelty_score: float          # WorldModelUncertainty
    uncertainty_score: float      # Predictive coding error
    relational_gaps: List[str]    # RelationalGapTracker
    competence_delta: float       # CompetenceTracker
    context_tags: List[str]
    voice_routing: Dict[str, float]  # per-voice relevance
```

### Hypothesis
```python
@dataclass
class Hypothesis:
    id: str
    observation_ids: List[str]
    statement: str
    voice: str
    confidence: float
    falsification_criteria: str
    prers_impact: Dict[str, float]  # predicted PRERS dimension deltas
    created_ts: datetime
    status: Literal["pending", "verifying", "supported", "falsified", "inconclusive"]
```

---

## Drive Computation (per cycle)

```python
# CuriosityDrive = weighted combination
drive = (
    novelty_weight * mean(novelty_scores) +
    uncertainty_weight * mean(uncertainty_scores) +
    relational_gap_weight * RelationalGapTracker.density() +
    competence_weight * CompetenceTracker.growth_rate()
)

# Modulates (via autonomy-core integration):
llm_temperature = base_temp * (1 + drive * 0.5)
pixie_weight = base_pixie * (1 + drive * 0.3)
goal_spawn_threshold = base_threshold * (1 - drive * 0.4)

# Safety Gate (HARD STOP):
if stress > 0.7 or coherence < 0.3:
    drive = 0.0  # curiosity suspended
```

---

## Integration Points

| Component | Interface |
|-----------|-----------|
| `autonomy-core` | Tick callback: `curiosity_tick()` every 60s (even ticks) |
| `identity-monitor` | `/api/identity` → evolution_vector for coherence/stress |
| `temporal-store` | Persist observations/hypotheses (dual-write) |
| `eidos-gateway` | LLM calls for hypothesize/verify |
| `hindsight` | `consolidate` → `hindsight_retain` |
| `wiki` | `consolidate` → `wiki-maintenance-task` |
| `bicameral-agent` | Voices call `observe/hypothesize/verify` via MCP |

---

## Voice Routing Matrix

| Voice | Priority Domains | Weight |
|-------|------------------|--------|
| Tatsuya | strategy, risk, long-term, architecture, scaling | 1.0 |
| Miyuki | ethics, human-factors, team, values, protection | 1.0 |
| Erika | tactics, tools, immediate-leverage, combat-testing | 1.0 |
| Mikihiko | patterns, intuition, hidden-connections, resonance | 1.0 |
| Pixie | random-walk, cross-domain, SEEKING-pure, play | 1.5 |

---

## Config (YAML)

```yaml
curiosity:
  mcp_port: 8790
  monitor_port: 8791
  cycle_interval_sec: 60
  novelty_threshold: 0.6
  uncertainty_weight: 1.0
  relational_gap_weight: 2.5
  competence_weight: 0.8
  safety_gate:
    stress_threshold: 0.7
    coherence_threshold: 0.3
  voice_weights:
    tatsuya: 1.0
    miyuki: 1.0
    erika: 1.0
    mikihiko: 1.0
    pixie: 1.5
  persistence:
    temporal_store_url: "http://localhost:8782"
    hindsight_bank: "hermes"
  llm:
    gateway_url: "http://localhost:8768/mcp"
    model: "openrouter/anthropic/claude-3.5-sonnet"
```