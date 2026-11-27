# ADR 004: Predict-Learn Service - Forward Model + Preventive Branching + Acceptor Comparator

## Status
Accepted

## Context
The system needs predictive capabilities to evaluate action consequences before execution (preventive branching) and online learning from prediction errors. This was previously in `coupling-architecture/forward_model/`, `predict_step.py`, `learn_step.py`.

## Decision
Create `predict-learn` as an MCP service (port 8781) with:
- **ForwardModel**: MLP with online SGD updates, experience replay from Hindsight
- **PredictStep**: Preventive branching - generates action plans with predicted states and acceptor scores
- **LearnStep**: Acceptor Comparator - computes learning signal from prediction vs actual (valence/arousal/clarity)
- **Acceptor**: Evaluates predicted state viability (valence, arousal, clarity thresholds)
- **ContinualCouplingFormation**: Forms new couplings under stress/prediction error
- **Hindsight Integration**: Dual-write predictions/outcomes, replay for training
- **MCP Tools**: `predict(candidates, state)`, `learn(prediction, actual)`, `model_status()`

## Consequences
- **Positive**: Prevents harmful actions via prediction, continuous learning, Hindsight-backed replay
- **Negative**: ML model adds latency (~50ms), requires Hindsight for replay; circuit breaker mitigates
- **Risks**: Model drift over time; mitigated by replay_interval and Hindsight reconciliation

## Alternatives Considered
- In-process in autonomy-core: Rejected - MLP training blocks tick, GPU/CPU resource contention
- Separate predict and learn services: Rejected - tight coupling, shared model state
- Rule-based prediction: Rejected - insufficient for novel situations, no learning

## Implementation Notes
- `forward_model.py`: MLP with online SGD, `_maybe_replay_from_hindsight()`
- `predict_step.py`: `preventive_branching()` with Hindsight confidence boost
- `learn_step.py`: AcceptorComparator with motivation-index scaled learning rate
- `acceptor.py`: Viability evaluation (valence/arousal/clarity)
- `continual.py`: Novelty detection and meaning extraction
- `hindsight_client.py`: Async Hindsight client for retain/recall
- Config: predict_horizon_hours, learning_rate, replay_interval, mlp_hidden_dims