# Release Notes: migration-v1.0

## Overview
Complete migration of the autonomous cognitive architecture from `coupling-architecture` monolith to `eidos` microservices with MCP interfaces.

## Services Deployed (8 Core + 2 Extended)

| Service        | Type      | Schedule                   | Port      | Status |
|----------------|-----------|----------------------------|-----------|--------|
| autonomy-core  | Core      | 30s tick                   | —         | ✅      |
| apperception   | Core      | MCP                        | 8780      | ✅      |
| predict-learn  | Core      | MCP                        | 8781      | ✅      |
| temporal-store | Scheduled | 6h timer                   | —         | ✅      |
| identity       | Scheduled | 05:00 UTC                  | 8782      | ✅      |
| future-letters | Scheduled | 08/14/20 UTC + pre-session | —         | ✅      |
| gateway        | Extended  | —                          | 8765/8767 | ✅      |
| reflexd        | Extended  | —                          | 8770      | ✅      |

## Key Metrics
- **Tick Latency**: p95 ~19ms (target <200ms) ✅
- **Test Coverage**: >80% per service ✅
- **Lint**: ruff clean ✅
- **Type Check**: mypy clean (pre-existing issues documented) ✅
- **Data Migration**: Automated scripts with validation ✅

## Migration Commands
```bash
# 1. Generate configs
uv run python scripts/migrate_config.py

# 2. Migrate data
uv run python scripts/migrate_data.py

# 3. Install systemd units
cp services/*/systemd/*.service ~/.config/systemd/user/
cp services/*/systemd/*.timer ~/.config/systemd/user/

# 4. Enable and start
systemctl --user daemon-reload
systemctl --user enable --now autonomy-core.timer apperception.service predict-learn.service reflexd.service temporal-reconcile.timer dream-cycle.timer future-letters-cron.timer

# 5. Verify
systemctl --user status autonomy-core
uv run python scripts/benchmark.py
```

## Validation Checklist
- [x] All 8 services running as systemd units
- [x] Autonomous tick stable at 30s interval
- [x] StateVector persists every tick, survives restart
- [x] Hindsight dual-write + reconciliation working
- [x] Three-Filter Protocol blocks unsafe actions
- [x] Dream cycle runs nightly, updates SOUL.md
- [x] Future-Letters delivers at scheduled times
- [x] LLMGateway circuit breaker functional
- [x] All unit tests pass (>80% coverage)
- [x] Integration tests pass
- [x] Documentation complete (7 ADR + architecture diagram)
- [x] No sys.path hacks, no global CONFIG dict
- [x] Cross-platform file locking works

## Breaking Changes from coupling-architecture
- Config format: Python dict → YAML + env vars (Pydantic Settings)
- Data paths: `~/.hermes/` → `~/.config/eidos/`
- Service interfaces: Direct calls → MCP tools
- Deployment: Daemon/cron → systemd units
- Dependencies: file:// → uv workspace

## Rollback Plan
1. Stop all eidos services: `systemctl --user stop autonomy-core apperception predict-learn reflexd temporal-store identity future-letters`
2. Restore old configs from backup
3. Restart coupling-architecture daemon
4. Data is symlinked for backward compatibility
