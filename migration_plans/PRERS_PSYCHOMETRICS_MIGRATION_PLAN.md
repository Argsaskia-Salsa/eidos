# План миграции PRERS/Psychometrics: coupling-architecture → eidos

**Дата:** 2026-12-12  
**Фаза:** 6 (PRERS & Psychometrics)  
**Источник:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/prers/`  
**Цель:** Перенести полную PRERS батарею (10+1 измерений), IRT калибровку, reliability анализ, дашборд и cron в eidos  
**Статус:** Анализ завершён — eidos имеет минимальный `prers-service` (базовый), coupling-architecture имеет полную батарею

---

## 📊 PRERS/Psychometrics: coupling-architecture vs eidos

| Компонент                              | coupling-architecture                                                                   | eidos (prers-service)                            | Статус         |
|----------------------------------------|-----------------------------------------------------------------------------------------|--------------------------------------------------|----------------|
| **Item Bank** (`items.py`)             | 10 измерений × 3-4 item = ~30 items с IRT параметрами (a,b,c), метаданными, scoring_key | ✅ Есть (в `prers.py`) но другая структура       | 🟡 Частично    |
| **IRT Calibration** (`calibration.py`) | Полный MML-EM (2PL/3PL), quadrature, standard errors, session-based calibration         | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Reliability** (`reliability.py`)     | Cronbach α, McDonald ω, SEM, item-total corr, DIF (Mantel-Haenszel), test-retest ICC    | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Scoring** (`scoring.py`)             | `ScoredResponse`, автоматизированный scoring по dimension, IRT theta estimation         | 🟡 Частично (в `prers.py` простой scoring)       | 🟡 Частично    |
| **Test Battery** (`test_battery.py`)   | `TestSession`, `TestSessionResult`, JSONL persistence, session management               | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Dashboard** (`dashboard.py`)         | Real-time PRERS dashboard, agent assessment, normative database, IRT integration        | 🟡 Частично (в `prers.py` есть `PRERSDashboard`) | 🟡 Частично    |
| **Calibration** (`calibration.py`)     | MML-EM IRT calibration (2PL/3PL), quadrature, standard errors, session-based            | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Reliability** (`reliability.py`)     | Cronbach α, McDonald ω, SEM, item-total corr, DIF (Mantel-Haenszel), test-retest ICC    | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Items** (`items.py`)                 | 10 dimensions × 3-4 items = ~30 items с IRT params (a,b,c), metadata, scoring_key       | 🟡 Частично (в `prers.py` hardcoded)             | 🟡 Частично    |
| **Adapter** (`adapter.py`)             | Адаптер для интеграции с autonomy-core, stress_detector, reality_testing                | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Dashboard** (`dashboard.py`)         | Real-time PRERS dashboard, agent assessment, normative database, IRT integration        | 🟡 Частично (есть `PRERSDashboard`)              | 🟡 Частично    |
| **Cron** (`prers_baseline_cron.py`)    | Hourly PRERS baseline collection for dream cycle feedback gate                          | ❌ Отсутствует (есть в autonomy-core)            | 🟡 Частично    |
| **Test Battery** (`test_battery.py`)   | `TestSession`, `TestSessionResult`, JSONL persistence, session management               | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **Psychometric Validation**            | IRT calibration, DIF analysis, CTT/IRA reliability, normative baselines                 | ❌ Отсутствует                                   | 🔴 Отсутствует |

---

## 🎯 Что отсутствует в eidos (по приоритету)

| #  | Компонент                                   | Целевое расположение                                     | Приоритет      |
|----|---------------------------------------------|----------------------------------------------------------|----------------|
| 1  | **IRT Calibration** (`calibration.py`)      | `prers-service/src/prers_service/calibration.py`         | 🔴 Критический |
| 2  | **Reliability Analysis** (`reliability.py`) | `prers-service/src/prers_service/reliability.py`         | 🔴 Критический |
| 3  | **Test Battery** (`test_battery.py`)        | `prers-service/src/prers_service/test_battery.py`        | 🔴 Критический |
| 4  | **Items Bank** (`items.py`)                 | `prers-service/src/prers_service/items.py`               | 🔴 Критический |
| 5  | **Scoring** (`scoring.py`)                  | `prers-service/src/prers_service/scoring.py`             | 🔴 Критический |
| 6  | **Calibration CLI/Service**                 | `prers-service/src/prers_service/calibration.py` + CLI   | 🟠 Высокий     |
| 6  | **Reliability Service**                     | `prers-service/src/prers_service/reliability.py`         | 🟠 Высокий     |
| 7  | **Test Battery Runner**                     | `prers-service/src/prers_service/test_battery.py`        | 🟠 Высокий     |
| 8  | **Dashboard Enhancement**                   | `prers-service/src/prers_service/dashboard.py`           | 🟠 Высокий     |
| 9  | **Items Bank**                              | `prers-service/src/prers_service/items.py`               | 🟠 Высокий     |
| 10 | **Adapter**                                 | `prers-service/src/prers_service/adapter.py`             | 🟡 Средний     |
| 11 | **Psychometric Validation CLI**             | `prers-service/src/prers_service/validation.py`          | 🟡 Средний     |
| 12 | **Dashboard API**                           | `prers-service/src/prers_service/mcp_server.py` (extend) | 🟡 Средний     |
| 13 | **Cron Integration**                        | `prers-service/systemd/prers-baseline.service` + timer   | 🟡 Средний     |
| 14 | **Adapter Integration**                     | `autonomy-core/src/prers_service/adapter.py`             | 🟡 Средний     |

---

## 🔧 Точки интеграции

| eidos компонент                 | Требует интеграции с                                            |
|---------------------------------|-----------------------------------------------------------------|
| `autonomy-core`                 | `prers_baseline_collector.py` → использует PRERS items, scoring |
| `prers-service`                 | MCP server для dashboard, calibration, reliability API          |
| `autonomy-core` stress detector | PRERS profile для stress estimation                             |
| `identity` dream cycle          | PRERS deltas → SOUL.md, PRERS baseline для dream cycle feedback |
| `identity` voices               | Voice-specific PRERS profiles                                   |
| `apperception`                  | PRERS-1, PRER-3, PRER-4 items из apperception_layer             |
| `reality_testing`               | PRER-1, PRER-3, PRER-4, PRER-5 items                            |
| `social_model`                  | PRER-2, PRER-6 items                                            |
| `dream_cycle`                   | PRER-7, PRER-8, PRER-9, PRER-10, PRER-11 items                  |

---

## 📋 План миграции: Фаза 6 (PRERS & Psychometrics)

| Шаг  | Задача                          | Цель                                                        | Зависимости |
|------|---------------------------------|-------------------------------------------------------------|-------------|
| 6.1  | **Items Bank**                  | `prers-service/src/prers_service/items.py`                  | Нет         |
| 6.2  | **Scoring**                     | `prers-service/src/prers_service/scoring.py`                | 6.1         |
| 6.3  | **IRT Calibration**             | `prers-service/src/prers_service/calibration.py`            | 6.1, 6.2    |
| 6.4  | **Reliability Analysis**        | `prers-service/src/prers_service/reliability.py`            | 6.1, 6.2    |
| 6.5  | **Test Battery**                | `prers-service/src/prers_service/test_battery.py`           | 6.1, 6.2    |
| 6.6  | **Dashboard Enhancement**       | `prers-service/src/prers_service/dashboard.py`              | 6.1-6.5     |
| 6.7  | **MCP Server Extend**           | `prers-service/src/prers_service/mcp_server.py` (extend)    | 6.1-6.6     |
| 6.8  | **CLI / Service**               | `prers-service/src/prers_service/main.py` (extend), systemd | 6.1-6.7     |
| 6.9  | **Cron Integration**            | `prers-service/systemd/prers-baseline.service` + timer      | 6.1-6.8     |
| 6.10 | **Adapter for autonomy-core**   | `autonomy-core/src/prers_service/adapter.py`                | 6.1-6.8     |
| 6.10 | **Psychometric Validation CLI** | `prers-service/src/prers_service/validation.py`             | 6.1-6.7     |
| 6.11 | **Tests**                       | `prers-service/tests/` (port from coupling-arch)            | 6.1-6.10    |

---

## 📁 Маппинг файлов

| coupling-architecture          | eidos Target                                                                   |
|--------------------------------|--------------------------------------------------------------------------------|
| `prers/items.py`               | `prers-service/src/prers_service/items.py`                                     |
| `prers/scoring.py`             | `prers-service/src/prers_service/scoring.py`                                   |
| `prers/calibration.py`         | `prers-service/src/prers_service/calibration.py`                               |
| `prers/reliability.py`         | `prers-service/src/prers_service/reliability.py`                               |
| `prers/test_battery.py`        | `prers-service/src/prers_service/test_battery.py`                              |
| `prers/dashboard.py`           | `prers-service/src/prers_service/dashboard.py` (extend)                        |
| `prers/adapter.py`             | `prers-service/src/prers_service/adapter.py`                                   |
| `prers/prers_baseline_cron.py` | `autonomy-core/src/autonomy_core/prers_baseline_collector.py` (already exists) |
| `prers/test_battery.py`        | `prers-service/src/prers_service/test_battery.py`                              |
| `prers/calibration.py`         | `prers-service/src/prers_service/calibration.py`                               |
| `prers/reliability.py`         | `prers-service/src/prers_service/reliability.py`                               |
| `prers/scoring.py`             | `prers-service/src/prers_service/scoring.py`                                   |
| `prers/items.py`               | `prers-service/src/prers_service/items.py`                                     |
| `prers/dashboard.py`           | `prers-service/src/prers_service/dashboard.py` (extend)                        |
| `prers/prers_baseline_cron.py` | `autonomy-core/src/autonomy_core/prers_baseline_collector.py`                  |

---

## 🎯 Детальный план Phase 6.1-6.5 (Core Components)

### 6.1: Items Bank (`items.py`)
- [ ] Портировать `PRERSDimension` enum (10 dimensions)
- [ ] Портировать `PRERSItem` dataclass с IRT параметрами (a,b,c)
- [ ] Портировать `create_prers_item_bank()` — 30+ items с IRT параметрами
- [ ] Портировать `get_item_bank()`, `get_items_by_dimension()`, `get_dimension_item_counts()`
- [ ] Добавить JSONL persistence для item bank

### 6.2: Scoring (`scoring.py`)
- [ ] Портировать `ScoredResponse` dataclass
- [ ] Портировать `PRERSScorer` class с scoring functions per dimension
- [ ] Портировать IRT theta estimation
- [ ] Интеграция с `items.py` для automated scoring

### 6.3: IRT Calibration (`calibration.py`)
- [ ] Портировать `IRTcalibrator` class (MML-EM algorithm)
- [ ] Портировать `CalibrationResult` dataclass
- [ ] Портировать `_e_step`, `_m_step`, `_irt_probability`
- [ ] Портировать `calibrate_from_sessions()`, `save_calibration()`, `load_calibration`
- [ ] Добавить CLI: `python -m prers_service.calibration --sessions <paths> --output <path>`

### 6.4: Reliability Analysis (`reliability.py`)
- [ ] Портировать `ReliabilityAnalyzer` class
- [ ] Cronbach α, McDonald ω, SEM, item-total correlations
- [ ] DIF analysis (Mantel-Haenszel)
- [ ] Test-retest reliability (ICC)
- [ ] Per-dimension reliability (α, ω per dimension)
- [ ] CLI: `python -m prers_service.reliability --sessions <paths> --dimension <dim>`

### 6.5: Test Battery (`test_battery.py`)
- [ ] Портировать `TestSession`, `TestSessionResult` dataclasses
- [ ] Портировать `PRERSTestBattery` class с `generate_test_battery()`, `administer_test()`
- [ ] Портировать JSONL persistence для sessions
- [ ] Портировать `compute_reliability_from_sessions()`

---

## 6.6-6.7: Dashboard & MCP Server (Extend Existing)

### Dashboard (`dashboard.py`)
- [ ] Портировать `PRERSDashboard` class
- [ ] `assess_agent()` с simulated responses
- [ ] `get_dashboard_data()` для MCP
- [ ] `NormativeDatabase` для percentile ranks
- [ ] `IRTModel` integration для ability estimation

### MCP Server (`mcp_server.py` - extend existing)
- [ ] `run_prers_assessment` tool
- [ ] `get_prers_dashboard` tool
- [ ] `run_reliability_analysis` tool
- [ ] `run_irt_calibration` tool
- [ ] `run_test_battery` tool

---

## 6.8-6.11: CLI, Cron, Adapter, Tests

### CLI / Service
- [ ] `main.py` с subcommands: `assess`, `calibrate`, `reliability`, `dashboard`, `test`
- [ ] Systemd service: `prers-service.service`
- [ ] Systemd timer: `prers-baseline.timer` (hourly)

### Adapter for autonomy-core
- [ ] `autonomy-core/src/autonomy_core/prers_service/adapter.py`
- [ ] Интеграция с `prers_baseline_collector.py`
- [ ] Integration с `stress_detector.py` для PRERS profile

### Tests
- [ ] Портировать `test_battery.py` tests
- [ ] Портировать `test_calibration.py`
- [ ] Портировать `test_reliability.py`
- [ ] Портировать `test_scoring.py`
- [ ] Integration tests для MCP tools

---

## 📋 Риски и митигация

| Риск                                    | Вероятность | Влияние | Митигация                                          |
|-----------------------------------------|-------------|---------|----------------------------------------------------|
| IRT calibration too slow for production | Medium      | High    | Кэшировать калибровку, batch mode, GPU опционально |
| Item bank слишком большой для real-time | Low         | Medium  | Lazy loading, кэширование scored responses         |
| IRT calibration не сходится             | Medium      | High    | Fallback на 2PL, увеличить iterations, damping     |
| DIF analysis требует много данных       | Medium      | Low     | Сделать опциональным, minimum 100 sessions         |
| PRERS dashboard performance             | Low         | Medium  | Кэширование profiles, background updates           |

---

## 📋 Связанные документы

- **MIGRATION_MAP.md** — общий план миграции
- **THREE_FILTER_MIGRATION_PLAN.md** — план миграции Three-Filter
- **TELEOLOGICAL_LAYER_MIGRATION_PLAN.md** — план миграции Teleological Layer
- **REALITY_GROUNDING_MIGRATION_PLAN.md** — план миграции Reality Grounding
- **DREAM_CYCLE_MIGRATION_PLAN.md** — план миграции Dream Cycle Merge
- **DREAM_CYCLE_MERGE_SUBPLAN.md** — подплан Phase 5 с приоритетами

---

## 🎯 Следующие шаги

1. **Начать с 6.1-6.2** (Items + Scoring) — фундамент
2. **Параллельно 6.3-6.4** (Calibration + Reliability) — core psychometrics
3. **Затем 6.5** (Test Battery) — validation framework
4. **Потом 6.6-6.7** (Dashboard + MCP) — API exposure
5. **Финал 6.8-6.11** — CLI, Cron, Adapter, Tests

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 6*