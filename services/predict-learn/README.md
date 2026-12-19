# Predict-Learn Service

Eidos Predict-Learn Service: Forward Model + Preventive Branching + Acceptor
Comparator.

## Modules

| Module | Role |
|--------|------|
| `forward_model` | 53-dim surface → (valence, arousal, clarity) predictor (MLP / linear), online SGD + replay |
| `surfaces` | Single source for the 53-dim forward-model input layout (G1 §1, surfaces.yaml) |
| `predict_step` | Trajectory rollout / preventive branching |
| `acceptor` | Action comparator |
| `learn_step` | Online learning step |
| `continual` | Continual learning (reservoir replay) |
| `free_energy` | Expected free energy (pragmatic + epistemic) |
| `hindsight_client` | Hindsight recall integration |
| `mcp_server` | MCP server interface (port 8781) |
| `reward_model` | **Embedded reward model** (Captain Decision #1, Option B) — see below |

## Reward Model (embedded, Captain Decision #1 Option B)

Migrated 2026-12-19 from coupling-architecture
(`reward_model_surgery/` + `src/coupling_architecture/reward_model.py`) per
Captain Decision #1 recorded 2026-12-18 22:20 EET
(`docs/decisions/phase8/01-captain-decisions.md` @ 2f92b14, card t_b4c611e5).
The reward model replaces UserSatisfactionHead (RLHF proxy gaming) with three
heads: **Subjectivity**, **ConflictNavigation**, **Viability**.

Embed rationale (Option B): the reward heads share the 53-dim forward-model
surface — the same surface vector feeds the forward model and the reward model
(zero-copy tensor sharing), lower latency, simpler deploy.

```
predict_learn.reward_model
├── heads/              Surgery heads (valence/arousal/clarity; synthesis
│                       quality/type/alignments; survival/risk/time/class)
├── multitask_loss.py   MultiTaskLoss (λ-weighted) + PCGrad gradient surgery
├── model.py            RewardModelSurgery (base encoder + 3 heads) + SyntheticDataset
├── runtime.py          Frozen-base-LM variant (RewardBackbone + runtime reward
│                       heads; names with a Reward suffix to avoid collision)
├── train.py            Offline training/evaluation CLI
├── export_onnx.py      ONNX export CLI (optional `onnx` dependency, loud-fail)
└── surface_adapter.py  53-dim surface → reward scoring (offline eval)
```

### Usage

```python
from predict_learn.reward_model import build_surface_reward_model, score_surface

model = build_surface_reward_model(seed=42)          # hidden_size = 53
result = score_surface(model, surface_vector)        # offline reward scoring
```

```bash
# Offline training (synthetic validation data)
python -m predict_learn.reward_model.train --epochs 1 --hidden-size 768
python -m predict_learn.reward_model.train --eval-only

# ONNX export (requires: uv pip install onnx onnxscript)
python -m predict_learn.reward_model.export_onnx \
    --model-path ckpt.pt --output-path ckpt.onnx
```

### Scope guard (Sheckley-2)

**Offline evaluation only.** The reward signal is deliberately NOT wired into
the tick loop (ActivateStep): the Captain chose Option B without resolving
decision factor 4 (runtime feedback path vs offline-only eval). Wiring reward
feedback into ActivateStep requires explicit Captain confirmation first.

## Tests

```bash
cd services/predict-learn && uv run python -m pytest tests/ -q
```