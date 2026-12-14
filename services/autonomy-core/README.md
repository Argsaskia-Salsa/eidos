# Autonomy Core

Main tick loop for the Eidos autonomous agent. Runs every 30 seconds as a systemd service.

## Architecture

- **AutonomousCore**: Main orchestrator with dependency injection
- **AgendaEngine**: Priority-based action queue with deadline × coupling × feasibility formula
- **IntrinsicDesireEngine**: Generates desires from valence, error pressure, atrophy, continual learning, ethical drives
- **MotiveHierarchy**: Selects leading motive from competing desires
- **GovernanceEngine**: Three-Filter Protocol (Carroll, Sheckley-1, Sheckley-2) + Ethics Gate
- **StressDetector**: Three-channel stress detection (A_W, A_O, A_A)
- **StateVector**: Persistent agent state with atomic writes and backup rotation
- **MCP Clients**: Typed clients for Apperception, Predict-Learn, and Reflexd services

## Governance Infrastructure (Phase 2)

The `autonomy_core.governance` package ports the coupling-architecture
governance layer: Three-Filter pipeline with A07 gate cache, tool policy
registry (`config/policies/tools.yaml`), component/subsystem contracts,
system invariants, voice contracts, and MAAT integration. Legacy callers keep
working through compatibility adapters (`check(dict, state)` alongside the new
`evaluate(ActionPlan)` API).

- Interface reference: [docs/governance_infrastructure.md](docs/governance_infrastructure.md)
- Tests: `tests/test_governance_types.py`, `tests/test_governance.py`, `tests/test_governance_compat.py`

## Installation

```bash
uv sync --dev
```

## Running Tests

```bash
uv run pytest tests/ -v
uv run ruff check .
uv run mypy autonomy_core
```

## Systemd Service

```bash
systemctl --user enable --now autonomy-core.timer
```

The timer triggers every 30 seconds (`OnCalendar=*:0/30`).