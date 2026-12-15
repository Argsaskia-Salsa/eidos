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

## Configuration Foundation (Phase 4.1)

Single-source configuration package `autonomy_core.config` (formerly `config.py`;
all `from autonomy_core.config import AutonomyConfig` imports keep working):

- **`config/thresholds.yaml`** — all numeric thresholds/weights/rates (20 sections)
- **`config/stress_detector.yaml`** — 3-channel stress thresholds (A_W, A_O, A_A), ARC-AGI-3, priority hierarchy, cooldown
- **`config/surfaces.yaml`** — forward model input surface (dim=53, 10 feature groups, 3 outputs)
- **`config/policies/tools.yaml`** — 15-tool policy registry (EffectGateway/ThreeFilter/ToolRegistry single source)
- **`AutonomyConfig.validate_configs()`** — startup validation of all four configs (`load_config()` runs it automatically)
- **`ConfigWatcher` / `watch_autonomy_config()`** — file mtime watch + SIGHUP reload with atomic parse→validate→swap (G1 §1)
- **`SurfacesConfig`** — typed loader for surfaces.yaml (`input_dim`, `feature_groups`, `feature_index()`)

Tests: `tests/reality_grounding/test_configs.py`

## Reality Testing Layer (Phase 4.2)

`autonomy_core.reality_testing` — A↔W grounding: predicts tool coupling
quality from per-tool running history and measures actual outcomes.

- **`RealityTestingLayer`** — per-tool `ToolSuccessRate` stats (EWMA, alpha=0.1),
  `predict_coupling_quality(tool, context)`, `execute_and_measure(tool, args, outcome)`,
  `get_tool_reliability(tool)` (RealityTest gating, 4.5), `get_coupling_quality_report()`
- **Confidence-weighted reliability** — `w * ewma + (1 - w) * prior`, `w = n / (n + K)`;
  zero history returns the tool prior, unknown tools return 0.5
- **Atomic snapshot persistence (G1 §7)** — `save_state()` / `load_state()` write a single
  JSON snapshot (`~/.config/eidos/reality_grounding/snapshot_<session_id>.json`, temp→rename,
  foreign sections preserved) and prepare a structured Hindsight payload
- **Config hook** — optional `reality_testing` section in `thresholds.yaml` overrides
  alpha / priors / confidence_samples / context weights (fail-soft; section not defined yet)
- Priors cover all 15 tools from `config/policies/tools.yaml`

Tests: `tests/reality_grounding/test_reality_testing.py`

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