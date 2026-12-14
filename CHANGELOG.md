# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [migration-v1.0] - 2026-11-27

### Added
- **Phase 0: Foundation** - Shared kernel (`eidos-shared`) with Pydantic Settings base, shared types, MCP helpers, event definitions, structured logging
- **Phase 1: Autonomy Core** - Main tick loop (30s) as systemd service with DI, StateVector persistence, MCP clients for apperception/predict-learn/reflexd
- **Phase 2: Apperception Service** - 5-stage perception synthesis (RAW_SENSE → FILTER → SYNTHESIS → COHERENCE_CHECK → STRESS_SIGNAL) as MCP service on port 8780
- **Phase 3: Predict-Learn Service** - Forward model (MLP + online SGD), preventive branching, Acceptor Comparator, continual coupling formation as MCP service on port 8781
- **Phase 4: Temporal Store** - SQLite event store with reconciliation (6h timer), Hindsight dual-write integration
- **Phase 5: Identity Service** - SoulManager (SOUL.md), 5-voice Bicameral deliberation, DreamCycle (05:00 UTC timer)
- **Phase 6: Future-Letters Service** - Teleological delivery scheduler (08:00/14:00/20:00 UTC cron), notes management with portalocker, pre-session verification
- **Phase 7: Gateway & Reflexd Extensions** - LLMGateway circuit breaker + provider routing, EffectGateway MCP tools for T2→T1 bridge
- **Phase 8: Full Integration** - Systemd dependency graph, config/data migration scripts, performance benchmarks, smoke test CI, ADR documentation, architecture diagram

### Changed
- Migrated from monolithic `coupling-architecture` to 8 decoupled services with MCP interfaces
- Replaced global `CONFIG` dict with Pydantic Settings per service (env > YAML > defaults)
- Replaced `fcntl` file locking with cross-platform `portalocker`
- Replaced `datetime.utcnow()` with `datetime.now(UTC)` for Python 3.12+ compatibility
- Replaced `file://` dependencies with uv workspace references
- Systemd services replace daemon/cron scripts with proper dependency ordering

### Fixed
- Autonomy-core tick latency <200ms p95 (achieved ~19ms p95 with mocks)
- StateVector atomic writes with backup rotation (keep 5)
- Circuit breakers on all MCP clients with retry/timeout
- Cross-platform file locking for Windows/Linux compatibility

### Security
- Circuit breakers on all external service calls
- Non-blocking Hindsight dual-write with error logging
- Systemd service hardening (NoNewPrivileges, PrivateTmp, ProtectSystem)

### Documentation
- 7 Architecture Decision Records (ADR 002-008) in `docs/adr/`
- Complete architecture diagram in `docs/architecture.md`
- Migration scripts with validation checklists

---

## [Unreleased]

### Phase 2: Higher-Order Cognition (Planned)
- **Phase 2A: Social Cognition** ✅ COMPLETE — Theory of Mind, Mirror Neurons, Empathy, Joint Attention, Cultural Evolution
- **Phase 2B: Metacognition** ✅ COMPLETE — Monitoring, Feeling of Knowing, Agency, Error Monitoring
- **Phase 2C: Affective Neuroscience** ✅ COMPLETE — Panksepp's 7 Systems (SEEKING, RAGE, FEAR, LUST, CARE, PANIC/GRIEF, PLAY), Interoception, Allostasis

### Coupling Architecture Migration — Phase 2 Governance Layer (Integration Lane)
- **Governance package integration** ✅ COMPLETE — Three-Filter Protocol (Carroll → Sheckley-1 → Sheckley-2) with A07 gate cache, GovernanceEngine (bool + detailed tuple APIs), ToolRegistry (config/policies/tools.yaml), component contracts (config/contracts/components.yaml), InvariantRegistry/Enforcer with tick wiring, MAAT integration
- **Deferred component support** ✅ COMPLETE — `status: deferred` in component contracts (HindsightIntegration, ForwardModel, CouplingMonitor, ApperceptionLayer, EffectGateway): graph-only startup validation; fail-closed validation applies to active components (MotiveHierarchy)
- **Startup contract-validation wiring** ✅ COMPLETE — `tick.create_core` registers the real component instances (MotiveHierarchy, StateVector, ToolRegistry, ContractValidator, ThreeFilter, EthicsGate, InvariantEnforcer); "Component contract validation PASSED" logged at startup; config-driven governance paths (`AUTONOMY_TOOL_POLICY_PATH`, `AUTONOMY_CONTRACTS_DIR`)
- **Voice-contract rewire gate** ✅ COMPLETE — `IdentityVoiceContractRegistry.validate_rewire_proposal`: ethical_A_O preservation checked BEFORE `apply_rewire` (fail-closed defense-in-depth over the ARC-AGI ethics gate); new `contract_rejected` stage replaces the vacuous post-apply check in the dream-cycle path
- **Config/env alignment** ✅ COMPLETE — `.env.example` documents the `AUTONOMY_` env prefix (previous bare names were inert); `metrics_port` config field (default 9090; 0 = ephemeral for tests); `config.yaml` deduplicated
- **Build/deployment wiring** ✅ COMPLETE — identity declares the `autonomy-core` workspace dependency (voice_contract.py imports it at module level); CI runs the autonomy-core suite and surfaces the identity suite (continue-on-error; 12 pre-existing env/API-drift failures); `health_check.py` checks autonomy-core `/health` (port 8789); systemd template grants `ReadWritePaths=%h/.config/eidos` for state-vector persistence under `ProtectHome=read-only`
- **Cleanup** ✅ COMPLETE — removed the shadowed `governance.py` shim and the orphan `governance/voice_contract.py` copy (dead code; compatibility preserved through package re-exports); `FilterResultLegacy` moved to `types.py` so eager `typing.get_type_hints()` resolves

### Planned
- PRERS service (optional, feature flag) ✅ COMPLETE
- Generative FS service (optional, feature flag) ✅ COMPLETE
- Prometheus metrics / OpenTelemetry integration
- Health endpoints on all MCP servers