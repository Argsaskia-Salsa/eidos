# План миграции Teleological Layer: coupling-architecture → eidos

**Дата:** 2026-12-12  
**Источник:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/`  
**Цель:** Перенести полный телеологический слой в eidos как когнитивные примитивы  
**Статус:** Анализ завершён — готов к планированию

---

## 📊 Сравнение: coupling-architecture vs eidos (Текущее состояние)

| Компонент                         | coupling-architecture                                                                     | eidos (текущее)                                           | Статус         |
|-----------------------------------|-------------------------------------------------------------------------------------------|-----------------------------------------------------------|----------------|
| **AutonomousGoalGenerator**       | Полный с 12 источниками целей                                                             | ❌ Отсутствует (только IntrinsicDesireEngine в desire.py) | 🔴 Отсутствует |
| **GoalSpec / Goal**               | Полные dataclasses с source, trigger_hash, PRERS mapping                                  | GoalSpec в eidos_shared.types (частичный)                 | 🟡 Частично    |
| **GoalMonitor**                   | Полный с прогрессом, валентностью, abandon/modify логикой                                 | ❌ Отсутствует                                            | 🔴 Отсутствует |
| **TeleologicalConfig**            | Единый источник истины (все пороги, кулдауны, PRERS mapping)                              | ❌ Отсутствует (разбросано в config.yaml)                 | 🔴 Отсутствует |
| **TeleologicalPersistence**       | Полный cross-session save/load (motive_hierarchy, active_goals, meaning_store, Hindsight) | ❌ Отсутствует                                            | 🔴 Отсутствует |
| **MeaningEngine**                 | Извлечение смыслов, кристаллизация, PRERS-11 интеграция                                   | ❌ Отсутствует                                            | 🔴 Отсутствует |
| **DeliveryPipeline**              | 4 шага: CreateGoal → GenerateContent → WriteNotes → RecordDelivery                        | ✅ Существует (pipeline.py)                               | ✅ Есть        |
| **TeleologicalDeliveryScheduler** | Мотив-драйвенные решения о доставке (critical, priority, scheduled, anti-starvation)      | ✅ Существует (scheduler.py)                              | ✅ Есть        |
| **Notes/Letters**                 | Шаблоны, LLM генерация, append/compact, отслеживание состояния                            | ✅ Существует (notes.py)                                  | ✅ Есть        |
| **TeleologicalPersistence**       | Cross-session save/load (motive_hierarchy, goals, meanings, Hindsight)                    | ❌ Отсутствует                                            | 🔴 Отсутствует |

---

## 🎯 Что отсутствует в eidos (по приоритету)

| # | Отсутствующий компонент       | Целевое расположение                                                | Приоритет      |
|---|-------------------------------|---------------------------------------------------------------------|----------------|
| 1 | **TeleologicalConfig**        | `autonomy_core/config/teleological.py` + `config/teleological.yaml` | 🔴 Критический |
| 2 | **AutonomousGoalGenerator**   | `autonomy_core/goal.py` (новый)                                     | 🔴 Критический |
| 3 | **GoalMonitor**               | `autonomy_core/goal_monitor.py` (новый)                             | 🔴 Критический |
| 4 | **TeleologicalPersistence**   | `autonomy_core/teleological_persistence.py` (новый)                 | 🟠 Высокий     |
| 5 | **MeaningEngine**             | `autonomy_core/meaning.py` (новый)                                  | 🟠 Высокий     |
| 6 | **PRERS Mapping**             | `config/prers_mapping.yaml` (из teleological_config)                | 🟠 Высокий     |
| 6 | **GoalSpec/Goal dataclasses** | Расширить `eidos_shared.types`                                      | 🟠 Высокий     |

---

## 🔧 Точки интеграции с существующим eidos

| eidos компонент             | Требует интеграции с                                                                                    |
|-----------------------------|---------------------------------------------------------------------------------------------------------|
| `autonomy-core` tick loop   | Вызов `GoalGenerator.generate_goals()` в DESIRE SYNC (>6h), `GoalMonitor.evaluate_all()` в MONITOR шаге |
| `future-letters` scheduler  | Уже использует `TeleologicalDeliveryScheduler` ✅                                                       |
| `future-letters` pipeline   | Нужен `GoalGenerator` для `CreateGoalStep` ✅                                                           |
| `identity` dream cycle      | `MeaningEngine` → `MentalModelAudit` → `SOUL.md` патчи                                                  |
| `autonomy-core` StateVector | Добавить поля: `active_goals`, `valence_gradients`, `meaning_stats`                                     |
| `Hindsight`                 | `TeleologicalPersistence` → `hindsight_retain` снапшоты                                                 |

---

## 📋 План миграции: Фаза 3 (Teleological Layer)

| Шаг | Задача                                         | Цель                                                                | Зависимости   |
|-----|------------------------------------------------|---------------------------------------------------------------------|---------------|
| 3.1 | Создать `TeleologicalConfig`                   | `autonomy_core/config/teleological.py` + `config/teleological.yaml` | Нет           |
| 3.2 | Перенести `GoalSpec`, `Goal`, `GoalPriority`   | `eidos_shared.types` (расширить)                                    | 3.1           |
| 3.3 | Перенести `AutonomousGoalGenerator`            | `autonomy_core/goal.py`                                             | 3.1, 3.2      |
| 3.4 | Перенести `GoalMonitor` + `GoalPursuitMonitor` | `autonomy_core/goal_monitor.py`                                     | 3.1, 3.2      |
| 3.5 | Создать `MeaningEngine`                        | `autonomy_core/meaning.py`                                          | 3.1           |
| 3.5 | Перенести `TeleologicalPersistence`            | `autonomy_core/teleological_persistence.py`                         | 3.2, 3.3, 3.4 |
| 3.6 | Интегрировать в `autonomy-core` tick loop      | `core.py` (DESIRE SYNC, MONITOR шаги)                               | 3.3, 3.4      |
| 3.7 | Обновить `future-letters` pipeline             | Использовать `AutonomousGoalGenerator` в `CreateGoalStep`           | 3.3           |

---

## 📁 Маппинг файлов

| coupling-architecture                           | eidos Target                                                        |
|-------------------------------------------------|---------------------------------------------------------------------|
| `teleological_config.py`                        | `autonomy_core/config/teleological.py` + `config/teleological.yaml` |
| `goal_generator.py`                             | `autonomy_core/goal.py` (AutonomousGoalGenerator)                   |
| `goal_monitor.py`                               | `autonomy_core/goal_monitor.py` (GoalPursuitMonitor)                |
| `teleological_persistence.py`                   | `autonomy_core/teleological_persistence.py`                         |
| `meaning_engine.py`                             | `autonomy_core/meaning.py`                                          |
| `teleological_persistence.py` → `PRERS_MAPPING` | `config/prers_mapping.yaml`                                         |
| `types.py` → `GoalSpec`, `Goal`, `GoalPriority` | `eidos_shared.types` (расширить)                                    |

---

## ⚙️ Решения по архитектуре (согласовано)

| Вопрос                         | Решение                                                                   |
|--------------------------------|---------------------------------------------------------------------------|
| **ToolRegistry location**      | `autonomy_core/tool_registry.py` (shared для EffectGateway + ThreeFilter) |
| **A07 cache TTL**              | ASK=1hr, DEFER=5min; in-memory OK для MVP                                 |
| **ThreeFilter scope**          | На каждое действие (pre-execution gate)                                   |
| **Упрощённая версия фильтров** | **Удалить** — полная версия строго лучше                                  |

---

## 📁 Маппинг файлов (детально)

| coupling-architecture                           | eidos Target                                                        |
|-------------------------------------------------|---------------------------------------------------------------------|
| `teleological_config.py`                        | `autonomy_core/config/teleological.py` + `config/teleological.yaml` |
| `goal_generator.py`                             | `autonomy_core/goal.py` (AutonomousGoalGenerator)                   |
| `goal_monitor.py`                               | `autonomy_core/goal_monitor.py` (GoalPursuitMonitor)                |
| `teleological_persistence.py`                   | `autonomy_core/teleological_persistence.py`                         |
| `meaning_engine.py`                             | `autonomy_core/meaning.py`                                          |
| `teleological_persistence.py` → `PRERS_MAPPING` | `config/prers_mapping.yaml`                                         |
| `types.py` → `GoalSpec`, `Goal`, `GoalPriority` | `eidos_shared.types` (расширить)                                    |

---

## 📋 Связанные документы

- **MIGRATION_MAP.md** — общий план миграции
- **THREE_FILTER_MIGRATION_PLAN.md** — план миграции Three-Filter
- **TELEOLOGICAL_LAYER_MIGRATION_PLAN.md** — этот документ

---

## 🎯 Следующие шаги

1. **Согласовать** Phase 3.1 (TeleologicalConfig)
2. **Создать** структуру конфига и типов
3. **Начать** реализацию с AutonomousGoalGenerator (самый независимый компонент)

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 3*