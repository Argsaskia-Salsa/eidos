# Eidos Architecture

## System Overview

```mermaid
graph TB
    subgraph External["External Systems"]
        Hindsight[("Hindsight\nMemory Bank\nlocalhost:8888")]
        StackChan[("StackChan MCP\nHardware Bridge")]
        LLMProviders["LLM Providers\n(OpenAI, Anthropic, Local)"]
    end

    subgraph Core["Core Services (Always Running)"]
        AutonomyCore["autonomy-core\nTick Loop (30s)\nMCP Client"]
        Apperception["apperception\nMCP Server :8780\n5-Stage Perception"]
        PredictLearn["predict-learn\nMCP Server :8781\nForward Model + Branching"]
        Reflexd["reflexd\nMCP Server :8770\nEvent Processor + T2→T1 Bridge"]
        Gateway["gateway\nLLM Gateway :8765/:8767\nCircuit Breaker + Routing"]
    end

    subgraph Scheduled["Scheduled Services (Systemd Timers)"]
        TemporalStore["temporal-store\nSQLite Event Store\nReconcile (6h)"]
        Identity["identity\nSoulManager + Bicameral\nDream Cycle (05:00 UTC)"]
        FutureLetters["future-letters\nTeleological Delivery\nCron (08/14/20 UTC)"]
    end

    subgraph Shared["Shared Kernel"]
        EidosShared["eidos-shared\nConfig, Types, MCP, Events, Logging"]
    end

    %% Data flow
    AutonomyCore --> Apperception
    AutonomyCore --> PredictLearn
    AutonomyCore --> Reflexd
    AutonomyCore --> Governance["Governance\n(3-Filter + EthicsGate)"]
    AutonomyCore --> Stress["StressDetector"]
    AutonomyCore --> Agenda["AgendaEngine"]
    AutonomyCore --> Desire["DesireEngine"]
    AutonomyCore --> StateVector[("StateVector\n~/.config/eidos/state_vector.json")]

    PredictLearn --> Hindsight
    TemporalStore --> Hindsight
    Identity --> Hindsight

    Reflexd --> StackChan
    Gateway --> LLMProviders
    Identity --> Gateway
    FutureLetters -.-> AutonomyCore

    %% Edge labels (for reference)
    %% AutonomyCore -- "MCP: apperceive()" --> Apperception
    %% AutonomyCore -- "MCP: predict()/learn()" --> PredictLearn
    %% AutonomyCore -- "MCP: execute_tool()" --> Reflexd
    %% AutonomyCore -- "In-process" --> Governance
    %% AutonomyCore -- "In-process" --> Stress
    %% AutonomyCore -- "In-process" --> Agenda
    %% AutonomyCore -- "In-process" --> Desire
    %% AutonomyCore -- "JSON Atomic Write" --> StateVector
    %% PredictLearn -- "Hindsight Client" --> Hindsight
    %% TemporalStore -- "Dual-Write" --> Hindsight
    %% Identity -- "Reflect/Retain" --> Hindsight
    %% Reflexd -- "MCP Tools" --> StackChan
    %% Gateway -- "HTTP/WS" --> LLMProviders
    %% Identity -- "MCP" --> Gateway
    %% FutureLetters -- "Pre-Session" --> AutonomyCore

    %% Shared kernel dependencies
    AutonomyCore -.->|Imports| EidosShared
    Apperception -.->|Imports| EidosShared
    PredictLearn -.->|Imports| EidosShared
    TemporalStore -.->|Imports| EidosShared
    Identity -.->|Imports| EidosShared
    FutureLetters -.->|Imports| EidosShared
    Gateway -.->|Imports| EidosShared
    Reflexd -.->|Imports| EidosShared

    %% Systemd dependencies
    AutonomyCore -.-> Apperception
    AutonomyCore -.-> PredictLearn
    AutonomyCore -.-> Reflexd
    AutonomyCore -.-> TemporalStore
    PredictLearn -.-> Hindsight
```

## Tick Cycle Data Flow (30s)

```mermaid
sequenceDiagram
    participant AC as autonomy-core
    participant AP as apperception:8780
    participant PL as predict-learn:8781
    participant RD as reflexd:8770
    participant SV as StateVector
    participant GOV as Governance (in-process)
    participant STR as StressDetector (in-process)

    Note over AC: TICK START
    AC->>STR: detect(system_state)
    STR-->>AC: StressSignal
    AC->>AP: MCP apperceive(mass)
    AP-->>AC: ApperceptionResult{coherence, mode}
    AC->>AC: desire_cycle (every 6h)
    AC->>PL: MCP predict(candidates, state)
    PL-->>AC: PreventivePlans[]
    AC->>AC: goal_generation + prioritize
    AC->>GOV: check(action, state, goal)
    GOV-->>AC: pass/block
    alt pass
        AC->>RD: MCP execute_tool()
        RD-->>AC: result
    end
    AC->>PL: MCP learn(prediction, actual)
    AC->>SV: save() [atomic JSON]
    AC->>AC: dream_check (every 24h)
    Note over AC: TICK END (<200ms p95)
```

## Service Ports

| Service            | Port | Protocol | Purpose                              |
|--------------------|------|----------|--------------------------------------|
| reflexd            | 8770 | MCP      | T2→T1 bridge, event processing       |
| apperception       | 8780 | MCP      | 5-stage perception synthesis         |
| predict-learn      | 8781 | MCP      | Forward model, preventive branching  |
| identity           | 8782 | MCP      | SoulManager, dream cycle, bicameral  |
| future-letters     | 8783 | MCP      | Teleological delivery scheduling     |
| gateway (LLM WS)   | 8765 | WS       | LLM streaming                        |
| gateway (LLM MCP)  | 8767 | MCP      | LLM tool orchestration               |
| stackchan-gateway  | 8766 | MCP      | StackChan hardware bridge (MCP)      |
| hindsight          | 8888 | HTTP     | Memory bank (external)               |

## Data Directories

```
~/.config/eidos/
├── state_vector.json          # Autonomy core state (atomic writes)
├── temporal.db                # SQLite temporal fact store
├── future-letters/
│   ├── notes.md              # Teleological letters (portalocker)
│   └── sessions/             # Pre-session verification
└── identity/
    ├── SOUL.md               # Identity document
    └── anchors/              # Entity soul anchors
```

## Systemd Dependency Graph

```
                    ┌─────────────────┐
                    │   hindsight     │  (external or systemd)
                    └────────┬────────┘
                             │
          ┌──────────────────┼──────────────────┐
          ▼                  ▼                  ▼
┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
│  temporal-store │ │  predict-learn  │ │  apperception   │
│  (reconcile 6h) │ │    (MCP 8781)   │ │    (MCP 8780)   │
└────────┬────────┘ └────────┬────────┘ └────────┬────────┘
         │                   │                   │
         └───────────────────┼───────────────────┘
                             ▼
                    ┌─────────────────┐
                    │  autonomy-core  │  (tick 30s, MCP client)
                    │  (MCP 8770)     │
                    └────────┬────────┘
                             │
               ┌─────────────┼─────────────┐
               ▼             ▼             ▼
        ┌───────────┐ ┌───────────┐ ┌───────────┐
        │  reflexd  │ │  gateway  │ │  identity │
        │ (MCP 8770)│ │ (LLM)     │ │ (dream)   │
        └───────────┘ └───────────┘ └───────────┘
               │
               ▼
        ┌───────────┐
        │future-let │  (cron 8/14/20, pre-session)
        └───────────┘
```

## Configuration Strategy

All services use Pydantic Settings (`BaseServiceSettings` from `eidos-shared`):
- Priority: Environment variables > YAML config > Defaults
- Env prefix per service (e.g., `AUTONOMY_`, `APPERCEPTION_`)
- Shared base: `data_dir`, `hindsight_url`, `reflexd_url`, MCP service URLs

## Deployment

1. Run config migration: `uv run python scripts/migrate_config.py`
2. Run data migration: `uv run python scripts/migrate_data.py`
3. Install systemd units: `cp services/*/systemd/*.service ~/.config/systemd/user/`
4. Enable timers: `systemctl --user enable --now autonomy-core.timer apperception.service predict-learn.service reflexd.service temporal-reconcile.timer dream-cycle.timer future-letters-cron.timer`
5. Verify: `systemctl --user status autonomy-core`
