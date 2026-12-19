# Eidos Architecture

## Terminology

This document uses three distinct names. **Eidos LLM Gateway** (`eidos-gateway`) is the Eidos MCP server that routes LLM requests with circuit breakers (canonical port 8768). **Hermes Agent Gateway** is the platform messaging component that brokers chat-platform dialogue (Telegram, Discord, Slack); it is not an Eidos service. **StackChan Hardware Gateway** (`stackchan-gateway`) is the MCP bridge to the StackChan robot. Where older text says only "gateway", it refers to one of these based on context.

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
        EidosLLMGateway["Eidos LLM Gateway\nMCP :8768\nCircuit Breaker + Routing"]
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
    EidosLLMGateway --> LLMProviders
    Identity --> EidosLLMGateway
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
    %% EidosLLMGateway -- "HTTP/WS" --> LLMProviders
    %% Identity -- "MCP" --> EidosLLMGateway
    %% FutureLetters -- "Pre-Session" --> AutonomyCore

    %% Shared kernel dependencies
    AutonomyCore -.->|Imports| EidosShared
    Apperception -.->|Imports| EidosShared
    PredictLearn -.->|Imports| EidosShared
    TemporalStore -.->|Imports| EidosShared
    Identity -.->|Imports| EidosShared
    FutureLetters -.->|Imports| EidosShared
    EidosLLMGateway -.->|Imports| EidosShared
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
| identity           | 8785 | MCP      | SoulManager, dream cycle, bicameral  |
| future-letters     | 8786 | MCP      | Teleological delivery scheduling     |
| temporal-store     | 8782 | MCP      | SQLite event store, 6h reconcile     |
| Eidos LLM Gateway  | 8768 | MCP      | LLM tool orchestration (MCP server)  |
| StackChan Hardware Gateway | 8767 | MCP | StackChan hardware bridge (WS 8765, capture 8766) |
| hindsight          | 8888 | HTTP     | Memory bank (external)               |

### Port notes (ground truth: docs/port_audit.json, commit c0a7c53)

- **No live collisions:** every listening port in 8765–8797 has exactly one owning process (verified live with `ss -tlnp`).
- **future-letters = 8786 (not 8783):** systemd passes explicit `--port 8786`; `.env MCP_PORT=8786`; live listener on 127.0.0.1:8786 (pid 1902). 8783 survives only as a legacy code default and in stale client configs — no process owns it.
- **temporal-store = 8782, not 8888:** `.env MCP_PORT=8782`, hardcoded default, live pid 1916 on 8782. Nothing binds 8888 on this host — Hindsight is the external Hermes memory bank (default `hindsight_url=8888`), has no eidos `services/` directory or systemd unit, and was not listening at snapshot time. **No temporal-store/Hindsight collision exists.**
- **identity = 8785 (not 8782):** 8782 is temporal-store's port; identity listens on 8785 (pid 1470121).
- **Gateway ports corrected:** Eidos LLM Gateway = 8768 MCP; 8765/8766/8767 belong to StackChan Hardware Gateway (WS/capture/MCP).
- **Latent config traps (no live impact):** reflexd/.env dead keys WS_PORT=8765, CAPTURE_PORT=8766, MCP_HTTP_PORT=8767 (cloned from stackchan-gateway/.env — do not "fix" reflexd to these or it will collide with the running stackchan-gateway); curiosity/.env dead MCP_HTTP_PORT=8768 (eidos-gateway's live port).
- **predict-learn:** 8781 configured but the service is in a crash loop (restart counter 131527 at audit time) and holds no stable bind — operational issue, not a port conflict.
- **time-service:** no port by design (file-based daemon).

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
        │  reflexd  │ │ Eidos LLM │ │  identity │
        │ (MCP 8770)│ │ (LLM MCP) │ │ (dream)   │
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
