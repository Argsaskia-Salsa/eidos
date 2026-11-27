# Migration Log: eidos (coupling-architecture → eidos)

## Overview
Миграция полной автономной когнитивной архитектуры `coupling-architecture` в `eidos` как набор рефакторенных сервисов с MCP-интерфейсами.

---

## Key Structural Changes

### 1. Gateway Split (2026-11-27)

**Before:** `services/gateway` — wrapper для запуска `stackchan-mcp` (hardware gateway для ESP32/StackChan K151)

**After:**

| Service                      | Purpose                                                                             | Port     | Tech                   |
|------------------------------|-------------------------------------------------------------------------------------|----------|------------------------|
| `services/gateway`           | **LLMGateway** — LLM routing (OpenRouter ↔ local Ollama), circuit breaker, fallback | —        | Python (no MCP server) |
| `services/stackchan-gateway` | **stackchan-mcp** — hardware gateway для ESP32                                      | 8767/mcp | stackchan-mcp package  |

**Files moved to `services/stackchan-gateway/`:**
- `connect_led_stream.py` — автоподключение LED stream
- `.env.example` — конфиг STACKCHAN_TOKEN, портов
- `README.md` — инструкции systemd, MCP tools
- `systemd/stackchan-gateway.service` — unit файл
- `pyproject.toml` — зависимость `stackchan-mcp`

**New `services/gateway/` (LLMGateway):**
- `src/gateway/llm_gateway.py` — LLMGateway, CircuitBreaker, provider routing
- `src/gateway/config.py` — GatewayConfig (Pydantic Settings)
- `.env.example` — OPENROUTER_API_KEY, LOCAL_LLM_URL, circuit breaker
- `README.md` — LLM routing документация
- `tests/` — 23 теста (circuit breaker, routing, fallback, integration)

---

## 2. Reflexd Extensions (Phase 7B)

**Added EffectGateway MCP tools to `services/reflexd/`:**

| Tool               | Description                                                    |
|--------------------|----------------------------------------------------------------|
| `move_head_angles` | yaw/pitch/roll в радианах                                      |
| `set_face`         | avatar (thinking/happy/sad/neutral/surprised/angry), intensity |
| `set_led_pattern`  | pattern (pulse/solid/breathe/rainbow), color, duration         |
| `speak`            | text, voice                                                    |
| `get_robot_state`  | head, face, led, battery                                       |

**Updated:** `reflexd/gateway_client.py` — circuit breakers для новых инструментов, трансформация аргументов

**Tests:** 12 новых unit тестов + 6 интеграционных тестов

---

## 3. Service Decomposition (8 Services)

| # | Service           | Path                          | Type                               |
|---|-------------------|-------------------------------|------------------------------------|
| 1 | autonomy-core     | `services/autonomy-core/`     | Core tick loop (30s)               |
| 2 | apperception      | `services/apperception/`      | MCP (8780)                         |
| 3 | predict-learn     | `services/predict-learn/`     | MCP (8781)                         |
| 4 | temporal-store    | `services/temporal-store/`    | systemd timer (6h)                 |
| 5 | identity          | `services/identity/`          | systemd timer (05:00 UTC)          |
| 6 | future-letters    | `services/future-letters/`    | systemd timer (08/14/20:00)        |
| 7 | **gateway**       | `services/gateway/`           | **LLMGateway** (NEW)               |
| 8 | **reflexd**       | `services/reflexd/`           | **Extended** (EffectGateway tools) |
| 9 | stackchan-gateway | `services/stackchan-gateway/` | **stackchan-mcp** (MOVED)          |

---

## 4. Configuration Strategy

Все сервисы используют Pydantic Settings (`BaseServiceSettings` из `eidos_shared`):

```python
class BaseServiceSettings(BaseSettings):
    log_level: str = "INFO"
    data_dir: Path = Path.home() / ".config" / "eidos"
    hindsight_url: str = "http://localhost:8888"
    hindsight_bank: str = "hermes"
    reflexd_url: str = "http://localhost:8770"
    gateway_mcp_url: str = "http://localhost:8767/mcp"  # stackchan-mcp
    apperception_mcp_url: str = "http://localhost:8780"
    predict_learn_mcp_url: str = "http://localhost:8781"
    identity_mcp_url: str = "http://localhost:8782"
```

---

## 5. Data Migration

| Data                | Source                             | Target                            |
|---------------------|------------------------------------|-----------------------------------|
| `notes.md`          | `~/.hermes/skills/future-letters/` | `~/.config/eidos/future-letters/` |
| `SOUL.md`           | `~/.hermes/SOUL.md`                | `~/.config/eidos/identity/`       |
| `state_vector.json` | `~/.hermes/state/`                 | `~/.config/eidos/`                |
| `temporal.db`       | `~/.hermes/temporal.db`            | `~/.config/eidos/`                |

---

## 6. Testing Gates (per service)

```bash
uv run pytest tests/ -v
uv run ruff check .
uv run mypy src/<service>
uv run pytest --cov=<service> --cov-report=term-missing
```

Coverage baseline: **>80%**

---

## 7. Rollout Stages

| Stage          | Services                    | Validation                                          |
|----------------|-----------------------------|-----------------------------------------------------|
| Canary         | autonomy-core, shared       | 3 ticks, state persists                             |
| Perception     | + apperception              | tick с perception, coherence                        |
| Cognition      | + predict-learn             | preventive branching, forward model                 |
| Memory         | + temporal-store, hindsight | dual-write, reconciliation                          |
| Governance     | (in autonomy-core)          | filters block unsafe actions                        |
| Identity       | + identity                  | dream cycle, SOUL.md update                         |
| Future-Letters | + future-letters            | deliveries at scheduled times                       |
| **Full**       | **All + gateway + reflexd** | **end-to-end: user msg → tick → reflex → LED/pose** |

---

## 8. Commands Reference

```bash
# Run all tests
uv run pytest services/ -v

# Lint all
uv run ruff check services/

# Typecheck all
uv run mypy services/

# Install stackchan-gateway
cd services/stackchan-gateway
uv pip install -e .

# Run LLMGateway tests
cd services/gateway
uv run pytest tests/ -v
```

---

## 9. Related Files

- `.kilo/plans/1795624056331-coupling-architecture-migration.md` — Master plan
- `.kilo/plans/migration-phases/07-gateway-reflexd.md` — Phase 7 detail
- `.kilo/plans/migration-workflow.md` — Workflow rules
- `services/stackchan-gateway/README.md` — Hardware gateway docs
- `services/gateway/README.md` — LLMGateway docs
