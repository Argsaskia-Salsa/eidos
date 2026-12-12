# Dream Cycle Merge Subplan (Phase 5)

**Дата:** 2026-12-12  
**Статус:** Подплан Phase 5 из MIGRATION_MAP.md  
**Источник:** coupling-architecture (`dream_cycle.py`) → eidos (`services/identity/src/identity/dream.py`)

---

## 🎯 Цель

Слияние лучших частей: **eidos runtime** (уже работает) + **coupling-arch cognitive extensions** (отсутствуют в eidos).

**Стратегия слияния:** KEEP eidos runtime first → MIGRATE coupling-arch cognitive extensions on top

---

## 📊 Сравнение: что есть в eidos vs coupling-arch

| Компонент                                     | eidos (identity/dream.py)                                       | coupling-arch (dream_cycle.py)                            | Решение        |
|-----------------------------------------------|-----------------------------------------------------------------|-----------------------------------------------------------|----------------|
| **NREM: Φ + synaptic downscaling**            | ✅ Есть                                                         | ✅ Есть                                                   | **KEEP eidos** |
| **REM: IIT MICE exploration**                 | ✅ Есть (Φ > 0.1)                                               | ✅ Есть                                                   | **KEEP eidos** |
| **Postmortem**                                | ✅ Aviation-style (EventClassifier + PostmortemEngine)          | ❌ Нет (есть rewiring вместо)                             | **KEEP eidos** |
| **Mental Model Audit**                        | ✅ ValveTest + MentalModelAuditor + CockroachType (double-loop) | ❌ Нет (есть rewiring вместо)                             | **KEEP eidos** |
| **PRERS ↔ Φ Feedback**                        | ✅ `apply_phi_feedback` (explicit gated)                        | ❌ Нет                                                    | **KEEP eidos** |
| **Ghost Anchors**                             | ✅ 7 narrative anchors                                          | ❌ Нет                                                    | **KEEP eidos** |
| **Bicameral deliberation**                    | ✅ С IIT context                                                | ❌ Нет (есть VoiceIdentityStore)                          | **KEEP eidos** |
| **PRERS Baseline Collector**                  | ✅ Hourly sampling                                              | ✅ Есть (в autonomy-core)                                 | Оба имеют      |
| **RewiringController**                        | ❌ Нет                                                          | ✅ propose_rewire, apply_rewire, check_drift_and_rollback | **MIGRATE**    |
| **CounterfactualPatch + Mayumi**              | ❌ Нет                                                          | ✅ P2.1/P2.3                                              | **MIGRATE**    |
| **VoiceSafetyMonitor + lucidity**             | ❌ Нет                                                          | ✅ stuck voices, tonality, authorship                     | **MIGRATE**    |
| **VoiceIdentityStore**                        | ❌ Нет                                                          | ✅ Cross-session continuity                               | **MIGRATE**    |
| **Psychometric validation + A/B**             | ❌ Нет                                                          | ✅ Week 1.5+                                              | **MIGRATE**    |
| **Offline crystallization (WhiteNoiseField)** | ❌ Нет                                                          | ✅ Synthesis + ground consolidation                       | **MIGRATE**    |
| **SOUL.md frontmatter + evolution log**       | ❌ Базовый                                                      | ✅ Size caps, dedup, 7-day window                         | **MIGRATE**    |
| **StressDetector voice profiles**             | ❌ Нет                                                          | ✅ Erika PRER-5 boost                                     | **MIGRATE**    |
| **Identity snapshot (identity.md)**           | ❌ Нет                                                          | ✅ Generation                                             | **MIGRATE**    |

---

## 🎯 Приоритеты миграции

| Priority | Компонент                           | Зависимости                            | Целевой файл                          |
|----------|-------------------------------------|----------------------------------------|---------------------------------------|
| **P0**   | VoiceIdentityStore                  | None (foundation)                      | `identity/voice_identity.py`          |
| **P1**   | VoiceSafetyMonitor + lucidity       | VoiceIdentityStore                     | `identity/voice_safety.py`            |
| **P1**   | RewiringController                  | VoiceIdentityStore, SOULManager        | `identity/rewiring.py`                |
| **P1**   | SOUL.md frontmatter + evolution log | SOULManager                            | `identity/soul.py` (extend)           |
| **P1**   | StressDetector voice profiles       | StressDetector                         | `autonomy_core/stress.py` (extend)    |
| **P1**   | CounterfactualPatch + Mayumi        | RewiringController, VoiceIdentityStore | `identity/mayumi_review.py`           |
| **P2**   | Psychometric validation + A/B       | PRERS Baseline Collector               | `prers-service/` (extend)             |
| **P2**   | Offline crystallization             | NREM/REM runtime                       | `identity/offline_crystallization.py` |
| **P2**   | Identity snapshot                   | SoulManager, Bicameral                 | `identity/session_inject.py`          |

---

## 🔄 Порядок слияния (Step-by-Step)

### Step 0: Foundation (P0)
1. ✅ KEEP: eidos DreamCycle v2 runtime (NREM→REM→Postmortem→MentalModelAudit)
2. ✅ KEEP: Mental Model Audit, PRERS↔Φ Feedback, Ghost Anchors, Bicameral, Postmortem
3. **MIGRATE P0:** VoiceIdentityStore → `identity/voice_identity.py` (foundation for all voice safety/rewiring)

### Step 1: Voice Safety & Rewiring Foundation (P1)
1. MIGRATE P1: VoiceSafetyMonitor + lucidity markers → `identity/voice_safety.py`
2. MIGRATE P1: RewiringController → `identity/rewiring.py`
3. MIGRATE P1: SOUL.md frontmatter + evolution log → `identity/soul.py` (extend)
4. MIGRATE P1: StressDetector voice profile updates → `autonomy_core/stress.py` (extend)

### Step 2: Advanced Cognitive Extensions (P1-P2)
1. MIGRATE P1: CounterfactualPatch + Mayumi DREAM_CYCLE_MERGE_SUBPLAN.mdreview → `identity/mayumi_review.py` (depends on RewiringController, VoiceIdentityStore)
2. MIGRATE P2: Psychometric validation + A/B comparison → `prers-service/` (extend)

### Step 3: Offline Cognitive Extensions (P2)
1. MIGRATE P2: Offline crystallization (WhiteNoiseField) → `identity/offline_crystallization.py`
2. MIGRATE P2: Identity snapshot generation → `identity/session_inject.py`

### Step 4: Integration & Validation
1. Wire VoiceSafetyMonitor into DreamCycle (lucidity check after cycle)
2. Wire RewiringController into DreamCycle (post-voice processing)
3. Wire VoiceIdentityStore into DreamCycle (cross-session continuity)
4. Run DreamCycle integration tests (NREM→REM→Postmortem→MentalModelAudit + new extensions)

---

## 📋 Action Items (с приоритетами)

- [ ] **KEEP (eidos)**: Mental Model Audit (ValveTest + MentalModelAuditor + CockroachType)
- [ ] **KEEP (eidos)**: PRERS ↔ Φ Feedback (apply_phi_feedback)
- [ ] **KEEP (eidos)**: Ghost Anchors + Bicameral deliberation with IIT context
- [ ] **MIGRATE (coupling-arch)**: VoiceIdentityStore → `identity/voice_identity.py` (P0)
- [ ] **MIGRATE (coupling-arch)**: VoiceSafetyMonitor + lucidity markers → `identity/voice_safety.py` (P1)
- [ ] **MIGRATE (coupling-arch)**: RewiringController → `identity/rewiring.py` (P1)
- [ ] **MIGRATE (coupling-arch)**: SOUL.md frontmatter + evolution log → `identity/soul.py` (extend) (P1)
- [ ] **MIGRATE (coupling-arch)**: StressDetector voice profile updates → `autonomy_core/stress.py` (extend) (P1)
- [ ] **MIGRATE (coupling-arch)**: CounterfactualPatch + Mayumi review → `identity/mayumi_review.py` (P1, depends on RewiringController, VoiceIdentityStore)
- [ ] **MIGRATE (coupling-arch)**: Psychometric validation + A/B comparison → `prers-service/` (extend) (P2)
- [ ] **MIGRATE (coupling-arch)**: Offline cDREAM_CYCLE_MERGE_SUBPLAN.mdrystallization (WhiteNoiseField) → `identity/offline_crystallization.py` (P2)
- [ ] **MIGRATE (coupling-arch)**: Identity snapshot generation → `identity/session_inject.py` (P2)

---

## 🔧 Integration Points в identity/dream.py

### VoiceSafetyMonitor integration
```python
# В run_dream_cycle(), после compute_lucidity_markers:
safety_report = self.voice_safety_monitor.check_lucidity(report)
report.safety_report = safety_report
```

### RewiringController integration
```python
# В _process_voice(), после patch generation:
proposal = self.rewiring_controller.propose_rewire(
    voice=voice,
    trigger_error=trigger_error,
    prers_profile=prers_profile,
    current_cycle=cycle,
)
if proposal and proposal.confidence > 0.7:
    result = self.rewiring_controller.apply_rewire(proposal)
    report.rewiring_results.append(result)
```

### VoiceIdentityStore integration
```python
# В начале run_dream_cycle:
for voice_name, vlogs in voice_logs.items():
    if vlogs:
        voice = Voice(voice_name)
        self.identity_store.start_session(voice)

# В конце run_dream_cycle:
for voice_name, vlogs in voice_logs.items():
    if vlogs:
        voice = Voice(voice_name)
        time_span = (max(l.timestamp for l in vlogs) - min(l.timestamp for l in vlogs)).total_seconds() / 3600
        self.identity_store.end_session(voice, time_span, len(vlogs))
self.identity_store.flush()
```

---

## 📁 Файлы для миграции

| coupling-architecture                      | eidos Target                                | Priority |
|--------------------------------------------|---------------------------------------------|----------|
| `dream_cycle.py` (cognitive parts)         | `identity/dream_cognitive.py` (new)         | P2       |
| `voice_identity.py`                        | `identity/voice_identity.py` (new)          | P0       |
| `voice_safety_check.py`                    | `identity/voice_safety.py` (extend)         | P1       |
| `rewiring_controller.py`                   | `identity/rewiring.py` (new)                | P1       |
| `soul_manager.py` (dream parts)            | `identity/soul.py` (extend)                 | P1       |
| `stress_detector.py` (voice updates)       | `autonomy_core/stress.py` (extend)          | P1       |
| `mental_model_audit.py` (coupling parts)   | `identity/mayumi_review.py` (new)           | P1       |
| `dream_cycle.py` (offline crystallization) | `identity/offline_crystallization.py` (new) | P2       |
| `identity_summarize.py`                    | `identity/session_inject.py` (new)          | P2       |

---

## ✅ Definition of Done для Phase 5

- [ ] VoiceIdentityStore мигрирован и интегрирован в DreamCycle
- [ ] VoiceSafetyMonitor мигрирован, lucidity check работает после DreamCycle
- [ ] RewiringController мигрирован, работает в post-voice processing
- [ ] SOUL.md frontmatter + evolution log работает (size caps, dedup, 7-day)
- [ ] StressDetector voice profile updates работают (Erika PRER-5 boost)
- [ ] CounterfactualPatch + Mayumi review работают
- [ ] Psychometric validation + A/B comparison интегрированы в prers-service
- [ ] Offline crystallization (WhiteNoiseField) работает
- [ ] Identity snapshot generation (session_context/identity.md) работает
- [ ] Все integration tests проходят: NREM→REM→Postmortem→MentalModelAudit + новые расширения

---

*Файл создан: 2026-12-12*  
*Автор: Erika (Chiba Erika)*  
*Статус: Подплан готов — готов к реализации Step 0 (VoiceIdentityStore P0)*