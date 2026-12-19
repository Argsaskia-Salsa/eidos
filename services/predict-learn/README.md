# Predict-Learn Service

Eidos Predict-Learn Service: Forward Model + Preventive Branching + Acceptor
Comparator.

## Deployment

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified in
`docs/VERIFICATION_REPORT.md` (snapshot 2026-12-19T17:38+02:00).

- **Entry point:** `python -m predict_learn.mcp_server`
- **Port:** 8781 (MCP, configured). Read from env key `MCP_HTTP_PORT`
  (`mcp_server.py:346`, default `8781`).
  - ⚠️ `.env` carries `MCP_PORT=8781` — a **dead key**: the code reads
    `MCP_HTTP_PORT`, and the unit has no `EnvironmentFile`, so the effective
    value is the code default 8781. Same number, mismatched key — fix the key
    before relying on `.env` for this service.
- **systemd:** `predict-learn.service` (`Type=simple`, no
  `EnvironmentFile`), installed directly in `~/.config/systemd/user/`.
- **Live state (snapshot 2026-12-19):** 🔴 **CRASH LOOP** —
  `activating/auto-restart`, NRestarts=131764 (~+240 restarts/hour). Port
  8781 holds **no stable bind**. The panel must surface this service as
  *down/crash-loop*, not as *missing port*. Fixing the crash is the
  highest-priority operational follow-up from the port audit.

### Panel endpoints (intended, from code)

The server is an aiohttp app with the shared `add_metrics_routes`
composition, so when running it exposes:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/health`, `/ready`, `/live` | GET | health probes |
| `/metrics` | GET | Prometheus metrics (service label `predict-learn`) |
| `/events/stream` | WebSocket | event stream (panel-readable) |
| `/tests/debug` | GET | debug UI static route (when `tests/debug` exists) |

Note: the HTTP app does **not** mount an `/mcp` route — the FastMCP tool
surface (`FastMCP("predict-learn")`) is defined in the module, but
`create_app()` serves only the routes above.

None of these are probeable right now — the service never holds a stable
bind while crash-looping.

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