# ADR 002: Autonomy Core - Main Tick Loop Architecture

## Status
Accepted

## Context
The eidos system requires a central autonomous agent loop that runs every 30 seconds, orchestrating perception, desire, prediction, governance, action, and learning. This replaces the monolithic `coupling-architecture` autonomous loop with a clean, dependency-injected service.

## Decision
Create `autonomy-core` as a systemd service with:
- **Dependency Injection**: All components (AgendaEngine, DesireEngine, GovernanceEngine, StressDetector, StateVector, MCP clients) injected via constructor
- **10-Step Tick Pipeline**: PERCEIVE → DESIRE → PREDICT → GOAL → PRIORITIZE → GOVERNANCE → ACTIVATE → LEARN → PERSIST → DREAM_CHECK
- **In-Process Components**: Governance (Three-Filter + EthicsGate), StressDetector, AgendaEngine, DesireEngine run in-process for latency
- **MCP Client Calls**: Apperception, Predict-Learn, Reflexd called via async MCP clients with circuit breakers
- **State Persistence**: Atomic JSON write with backup rotation (keep 5)
- **Systemd Timer**: 30-second interval with `AccuracySec=1s`

## Consequences
- **Positive**: Clear separation of concerns, testable with mocks, latency budget met (<200ms p95), graceful degradation when MCP services unavailable
- **Negative**: Added complexity of MCP client management, requires all dependent services running
- **Risks**: MCP latency spikes could exceed tick budget; mitigated by circuit breakers and async ACTIVATE step

## Alternatives Considered
- Keep monolithic loop: Rejected - tight coupling, hard to test, deployment inflexibility
- All components as separate services: Rejected - excessive latency for governance/stress/desire
- Synchronous ACTIVATE: Rejected - blocks tick loop on physical actuation

## Implementation Notes
- `tick.py` orchestrates the pipeline
- `core.py` contains `AutonomousCore` with DI constructor
- `mcp_client.py` provides typed clients with retry/circuit breaker
- `config.py` uses Pydantic Settings with env override