# План миграции Reality Grounding: coupling-architecture → eidos

**Дата:** 2026-12-12  
**Источник:** `/home/erika/projects/tmp/coupling-architecture/src/coupling_architecture/`  
**Цель:** Перенести полный слой Reality Grounding (A↔W, A↔O, A↔A) в eidos  
**Статус:** Анализ завершён — 4 компонента полностью отсутствуют в eidos

---

## 📊 Reality Grounding: coupling-architecture vs eidos

| Компонент                                      | coupling-architecture                                                                                                                         | eidos                                            | Статус         |
|------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------|----------------|
| **RealityTestingLayer** (`reality_testing.py`) | A↔W Grounding: per-tool success rates, `predict_coupling_quality()`, `execute_and_measure()`                                                  | ❌ Отсутствует                                   | 🔴 Отсутствует |
| **SocialModel** (`social_model.py`)            | A↔O Prediction: per-intent-type success rates, `predict_coupling_quality()`, `observe_outcome()`                                              | ❌ Отсутствует (eidos имеет `social/` но другое) | 🔴 Отсутствует |
| **SOULManager** (`soul_manager.py`)            | A↔A Signature Tracking: PRERS-11 vector, signature drift (cosine), thread-safe, evolution vector, dream cycle integration, modulation factors | ❌ Отсутствует (identity/soul.py — базовый)      | 🔴 Отсутствует |
| **RealityTest** (`reality_test.py`)            | A1 Viability Check: prerequisites, PRERS profile, stress threshold, tool alignment, ethical preemption → `ViabilityResult`                    | ❌ Отсутствует                                   | 🔴 Отсутствует |

---

## 🎯 Что отсутствует в eidos (4 компонента)

| # | Компонент               | Целевое расположение                                             | Приоритет      |
|---|-------------------------|------------------------------------------------------------------|----------------|
| 1 | **RealityTestingLayer** | `autonomy_core/reality_testing.py`                               | 🔴 Критический |
| 2 | **SocialModel**         | `autonomy_core/social_model.py`                                  | 🔴 Критический |
| 3 | **SOULManager**         | `identity/soul_manager.py` (заменить/расширить identity/soul.py) | 🔴 Критический |
| 4 | **RealityTest**         | `autonomy_core/reality_test.py`                                  | 🔴 Критический |

---

## 🔧 Точки интеграции с существующим eidos

| eidos компонент                 | Требует интеграции с                                                                                                                                         |
|---------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `autonomy-core` tick loop       | `RealityTestingLayer.execute_and_measure()` в ACTIVATE шаге, `SocialModel.observe_outcome()` в PERCEIVE, `RealityTest.test()` в GOVERNANCE/REALITY_TEST шаге |
| `autonomy-core` stress detector | `SOULManager.measure_signature_drift()` → A↔A stress channel                                                                                                 |
| `autonomy-core` governance      | `RealityTest.test()` в GOVERNANCE/REALITY_TEST шаге                                                                                                          |
| `identity` dream cycle          | `SOULManager.apply_prers_deltas()` в dream cycle, `measure_signature_drift()` для lucidity markers                                                           |
| `identity` bicameral            | `SOULManager.get_evolution_modulation()` для modulation factors                                                                                              |
| `autonomy-core` stress detector | `RealityTestingLayer.execute_and_measure()` → A↔W stress, `SocialModel.observe_outcome()` → A↔O stress                                                       |
| `apperception`                  | `SOULManager.get_evolution_modulation()` → apperception modulation                                                                                           |

---

## 📋 План миграции: Фаза 4 (Reality Grounding)

| Шаг | Задача                                       | Цель                                                          | Зависимости   |
|-----|----------------------------------------------|---------------------------------------------------------------|---------------|
| 4.1 | **RealityTestingLayer**                      | `autonomy_core/reality_testing.py`                            | Нет           |
| 4.2 | **SocialModel**                              | `autonomy_core/social_model.py`                               | Нет           |
| 4.3 | **SOULManager**                              | `identity/soul_manager.py` (заменить identity/soul.py)        | Нет           |
| 4.4 | **RealityTest**                              | `autonomy_core/reality_test.py`                               | 4.1, 4.2, 4.3 |
| 4.5 | Интеграция в `autonomy-core` tick loop       | `core.py` (PERCEIVE, ACTIVATE, GOVERNANCE, REALITY_TEST шаги) | 4.1-4.4       |
| 4.6 | Интеграция в `identity` dream cycle          | `dream.py` (SOULManager updates)                              | 4.3           |
| 4.7 | Интеграция в `autonomy-core` stress detector | `stress.py` (A↔W, A↔O, A↔A channels)                          | 4.1, 4.2, 4.3 |

---

## 📁 Маппинг файлов

| coupling-architecture | eidos Target                                           |
|-----------------------|--------------------------------------------------------|
| `reality_testing.py`  | `autonomy_core/reality_testing.py`                     |
| `social_model.py`     | `autonomy_core/social_model.py`                        |
| `soul_manager.py`     | `identity/soul_manager.py` (заменить identity/soul.py) |
| `reality_test.py`     | `autonomy_core/reality_test.py`                        |

---

## 🎯 Принципы миграции

1. **Не дублировать** — eidos уже имеет `social/` но для других целей; создаём `SocialModel` отдельно в `autonomy_core/`
2. **Заменить** — `identity/soul.py` заменить на полноценный `SOULManager` (сохранив API совместимость)
3. **Интегрировать** — все компоненты вызываются из `autonomy-core` tick loop и `identity` dream cycle
4. **PRERS-11** — единая размерность (11) везде, согласовать с `PRERS_DIMENSIONS` в `eidos_shared.types`

---

## 📁 Маппинг файлов

| coupling-architecture | eidos Target                                             |
|-----------------------|----------------------------------------------------------|
| `reality_testing.py`  | `autonomy_core/reality_testing.py`                       |
| `social_model.py`     | `autonomy_core/social_model.py`                          |
| `soul_manager.py`     | `identity/soul_manager.py` (заменить `identity/soul.py`) |
| `reality_test.py`     | `autonomy_core/reality_test.py`                          |

---

## 📋 Связанные документы

- **MIGRATION_MAP.md** — общий план миграции
- **THREE_FILTER_MIGRATION_PLAN.md** — план миграции Three-Filter
- **TELEOLOGICAL_LAYER_MIGRATION_PLAN.md** — план миграции Teleological Layer
- **REALITY_GROUNDING_MIGRATION_PLAN.md** — этот документ

---

## 🎯 Следующие шаги

1. **Начать с 4.1** — RealityTestingLayer (самый простой, нет зависимостей)
2. **Параллельно 4.2** — SocialModel (независимый)
3. **Затем 4.3** — SOULManager (замена identity/soul.py, требует осторожности для совместимости)
4. **Затем 4.4** — RealityTest (зависит от 4.1, 4.2, 4.3)
5. **Интеграция** — 4.5, 4.6, 4.7

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Анализ завершён — готов к реализации Phase 4*