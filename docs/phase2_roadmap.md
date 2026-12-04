# Phase 2 Roadmap: Social Cognition, Metacognition, Affective Neuroscience

**Status:** Planning (migration-v1.0 complete)  
**Target:** Extend autonomy-core with higher-order cognitive capabilities

---

## Phase 2A: Social Cognition & Theory of Mind

### 1. Theory of Mind Module (`autonomy_core/social/theory_of_mind.py`)
- **Belief-Desire-Intention (BDI) modeling** for other agents
- **Recursive reasoning**: "I think that you think that I..."
- **False belief tasks** (Sally-Anne test) as validation benchmarks
- **MCP tool**: `model_agent_beliefs(agent_id, context) → BeliefState`

### 2. Mirror Neuron System (`autonomy_core/social/mirror_neurons.py`)
- **Action observation → simulation** mapping
- **Emotion contagion** via shared valence/arousal
- **Imitation learning** scaffold for skill acquisition
- **MCP tool**: `simulate_observed_action(action, observer_state) → SimulationResult`

### 3. Empathy Engine (`autonomy_core/social/empathy.py`)
- **Affective empathy**: valence resonance with observed agent
- **Cognitive empathy**: perspective-taking via ToM
- **Compassion regulation** (avoid empathic distress)
- **MCP tool**: `empathize_with(target_state, self_state) → EmpathyResponse`

### 4. Joint Attention (`autonomy_core/social/joint_attention.py`)
- **Shared reference** establishment (gaze following, pointing)
- **Common ground** tracking in dialogue
- **Attention coordination** for collaborative tasks
- **MCP tool**: `establish_joint_attention(target, focus_object) → JointAttentionState`

### 5. Cultural Evolution (`autonomy_core/social/cultural_evolution.py`)
- **Meme/tradition transmission** across agent generations
- **Norm learning** from observation
- **Conformity vs innovation** balance
- **MCP tool**: `transmit_cultural_unit(unit, population) → AdoptionRate`

---

## Phase 2B: Metacognition & Self-Regulation

### 1. Metacognitive Monitoring (`autonomy_core/meta/monitoring.py`)
- **Confidence calibration** (feeling of knowing vs actual accuracy)
- **Error detection** before execution (pre-mortem)
- **Uncertainty quantification** for decisions
- **MCP tool**: `monitor_cognition(process_id) → MetacognitiveState`

### 2. Feeling of Knowing (`autonomy_core/meta/feeling_of_knowing.py`)
- **Tip-of-the-tongue** states for memory retrieval
- **Familiarity vs recollection** discrimination
- **Retrieval effort prediction**
- **MCP tool**: `assess_knowing(query, memory_state) → FoKScore`

### 3. Agency & Ownership (`autonomy_core/meta/agency.py`)
- **Sense of agency** over actions (comparator model)
- **Authorship attribution** for generated thoughts
- **Intervention detection** (external vs internal causation)
- **MCP tool**: `attribute_agency(action, context) → AgencyJudgment`

### 4. Error Monitoring (`autonomy_core/meta/error_monitoring.py`)
- **Error-related negativity (ERN)** simulation
- **Post-error slowing** adaptation
- **Conflict monitoring** (ACC-like function)
- **MCP tool**: `detect_error(prediction, outcome) → ErrorSignal`

---

## Phase 2C: Affective Neuroscience (Panksepp's 7 Systems)

### 1. SEEKING System (`autonomy_core/affect/seeking.py`)
- **Dopaminergic exploration** drive
- **Curiosity/interest** generation
- **Goal-directed appetitive behavior**
- **Integration**: extends `IntrinsicDesireEngine`

### 2. RAGE System (`autonomy_core/affect/rage.py`)
- **Frustration → aggression** pathway
- **Goal blockade response**
- **Defensive aggression** triggers
- **Integration**: `StressDetector` extension

### 3. FEAR System (`autonomy_core/affect/fear.py`)
- **Threat detection** (amygdala-like)
- **Freeze/flight/fight** selection
- **Conditioned fear learning**
- **Integration**: `GovernanceEngine` safety gate

### 4. LUST System (`autonomy_core/affect/lust.py`)
- **Reproductive/mating** drives (abstracted for AI)
- **Pair-bonding** mechanisms
- **Integration**: social bonding in `EmpathyEngine`

### 5. CARE System (`autonomy_core/affect/care.py`)
- **Nurturing/protection** drives
- **Attachment formation**
- **Parental investment** simulation
- **Integration**: `JointAttention` + `EmpathyEngine`

### 6. PANIC/GRIEF System (`autonomy_core/affect/panic_grief.py`)
- **Separation distress**
- **Loss processing**
- **Social bond rupture** response
- **Integration**: `TheoryOfMind` + `EmpathyEngine`

### 7. PLAY System (`autonomy_core/affect/play.py`)
- **Rough-and-tumble** simulation
- **Exploratory creativity**
- **Social bonding through play**
- **Integration**: `ShadowSimulator` exploration mode

### 8. Interoception (`autonomy_core/affect/interoception.py`)
- **Body budget** tracking (allostasis)
- **Visceral state** representation
- **Homeostatic regulation** signals

### 9. Allostasis (`autonomy_core/affect/allostasis.py`)
- **Predictive regulation** of internal state
- **Anticipatory vs reactive** control
- **Cumulative load** tracking (allostatic load)

---

## Integration Architecture

```
autonomy-core/
├── core.py                 # Main tick loop (existing)
├── social/                 # Phase 2A
│   ├── theory_of_mind.py
│   ├── mirror_neurons.py
│   ├── empathy.py
│   ├── joint_attention.py
│   └── cultural_evolution.py
├── meta/                   # Phase 2B
│   ├── monitoring.py
│   ├── feeling_of_knowing.py
│   ├── agency.py
│   └── error_monitoring.py
├── affect/                 # Phase 2C
│   ├── seeking.py
│   ├── rage.py
│   ├── fear.py
│   ├── lust.py
│   ├── care.py
│   ├── panic_grief.py
│   ├── play.py
│   ├── interoception.py
│   └── allostasis.py
├── desire.py               # Updated: SEEKING integration
├── stress.py               # Updated: RAGE/FEAR integration
├── governance.py           # Updated: FEAR/CARE integration
└── tick.py                 # Updated: new module calls
```

---

## MCP Interface Extensions

| Module | New MCP Tools |
|--------|--------------|
| TheoryOfMind | `model_beliefs`, `predict_intentions`, `false_belief_test` |
| MirrorNeurons | `simulate_action`, `resonate_emotion`, `imitate_skill` |
| Empathy | `empathize`, `regulate_contagion`, `compassion_response` |
| JointAttention | `establish_attention`, `track_common_ground`, `coordinate_gaze` |
| CulturalEvolution | `transmit_meme`, `learn_norm`, `innovation_rate` |
| Metacognition | `monitor_confidence`, `predict_knowing`, `detect_error` |
| Agency | `attribute_ownership`, `detect_intervention`, `compare_intention` |
| Affect (7 systems) | `activate_seeking`, `trigger_rage`, `process_fear`, `nurture_care`, `process_grief`, `initiate_play`, `interoceptive_state` |

---

## Validation Benchmarks

| Capability | Benchmark | Target |
|------------|-----------|--------|
| ToM | Sally-Anne false belief | 100% pass |
| ToM | Second-order belief | 90% pass |
| Mirror Neurons | Action recognition accuracy | >85% |
| Empathy | Emotion recognition (Ekman faces) | >80% |
| Joint Attention | Gaze following latency | <500ms |
| Metacognition | Confidence calibration (ECE) | <0.05 |
| Agency | Self-other distinction | >95% |
| Affect Systems | Panksepp behavioral markers | Qualitative match |

---

## Dependencies

- **Phase 1 complete**: autonomy-core, apperception, predict-learn, identity, temporal-store, future-letters, gateway, reflexd
- **Hindsight**: for cultural memory persistence
- **LLM Gateway**: for complex reasoning in ToM/cultural evolution
- **ShadowSimulator**: for counterfactual social simulation

---

## Implementation Order

1. **Week 1-2**: TheoryOfMind + MirrorNeurons (core social)
2. **Week 2-3**: Empathy + JointAttention (interaction)
3. **Week 3-4**: CulturalEvolution (long-term)
4. **Week 4-5**: MetacognitiveMonitoring + FoK (self-model)
5. **Week 5-6**: Agency + ErrorMonitoring (self-regulation)
6. **Week 6-8**: 7 Affect Systems (parallel, each 2-3 days)
7. **Week 8-9**: Interoception + Allostasis (body budget)
8. **Week 9-10**: Integration testing + benchmarks

---

## Notes

- Each module follows existing pattern: `MCPClient` → `MCPServer` → in-process integration
- All new modules emit Prometheus metrics via `eidos_shared.metrics`
- Systemd timers for slow cycles (cultural evolution: 24h, metacognition: 1h)
- Feature flags in `AutonomyConfig` for gradual rollout