# Predict-Learn Service

Eidos Predict-Learn Service: forward model, preventive branching, action comparator, and online learning, exposed over MCP.

Source of truth: `docs/port_audit.json` (c0a7c53), live re-verified against the running service on 2026-12-19.

## Deployment

- **Entry point:** `python -m predict_learn.mcp_server`
- **Port:** 8781 (MCP)
- **Env key:** `MCP_PORT`, default `8781` — read in `src/predict_learn/mcp_server.py:356` via `os.environ.get("MCP_PORT", "8781")`.
  - `.env.example` carries `MCP_PORT=8781`, consistent with the code. There is **no** `MCP_HTTP_PORT` key in this service (zero references under `src/`).
  - The systemd unit has no `EnvironmentFile` and sets no port variable, so the effective value is the code default `8781`; `.env` is not auto-loaded by the unit.
- **systemd:** `predict-learn.service` (`Type=simple`, `Restart=on-failure`, `RestartSec=5`), installed directly in `~/.config/systemd/user/`, enabled.
  - WorkingDirectory: `%h/projects/eidos/services/predict-learn`
  - ExecStart: `%h/projects/eidos/.venv/bin/python -m predict_learn.mcp_server`
  - Environment: `PYTHONPATH`, `PREDICT_LEARN_HINDSIGHT_URL=http://localhost:8888`, `PREDICT_LEARN_HINDSIGHT_BANK=hermes`

### Live operational status (verified 2026-12-19)

- **State:** `active (running)` since 2026-12-19 22:33:09 EET, Main PID 1034775, port 8781, stable across probes.
- **Restart history:** `NRestarts=134695` — frozen historical residue from the pre-fix crash loop; the counter has not advanced since the fix. The current instance has had no new restarts; no tracebacks since 22:55:30; `/metrics` returns 200 on the ~15s external scrape. Re-verified 23:06 EET: ~33 min uptime, all HTTP probes 200.
- **Remediation applied:** root cause — `AttributeError: 'UrlDispatcher' object has no attribute 'add_websocket_route'` at `mcp_server.py:329` (Starlette WS API called on an aiohttp `web.Application`; introduced by `e076e05`, 2026-11-29) — fixed in commit `b862171` (FastMCP/Starlette `mcp.http_app()` pattern; port env key unified to `MCP_PORT`). The service self-healed via the restart loop: `active (running)` since 22:33:09 EET. The `NameError` at 22:33:04 was the last pre-fix startup residue on the superseded pid 1034727.
- **Panel guidance:** the crash loop is over — the panel should show the service **up** (active, 8781 bound, all endpoints verify). The audit-time **down/crash-loop** flag was accurate before `b862171` and is now stale. `NRestarts=134695` is a frozen counter, not an active failure signal: treat it as a crash-loop indicator only if the count is actively climbing (watch the delta over time, not the absolute value).

## Panel endpoints (verified live)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/health` | GET | 200 JSON | health probe |
| `/ready` | GET | 200 JSON | readiness probe |
| `/live` | GET | 200 JSON | liveness probe |
| `/metrics` | GET | 200 Prometheus | 15 metric families; request-counter telemetry empty (metrics middleware not attached — repo-wide pattern; only autonomy-core attaches it) |
| `/events/stream` | WebSocket | 101 | connected greeting, 8 event types; no subscribe ACK (frames consumed/ignored); MCP-tool broadcasts verified (health_check delivered within ~2s, twice) |
| `POST /mcp` | streamable-HTTP | works | initialize → predict-learn 3.4.15, 5 tools (`predict`, `learn`, `model_status`, `continual_step`, `health_check`); `tools/call health_check` isError:false |

Verification: live curl + websockets 17.4 client + MCP SDK streamable-HTTP client against `127.0.0.1:8781`; cross-checked against `src/predict_learn/mcp_server.py` and `shared/src/eidos_shared/mcp.py`.

Note: the HTTP app also conditionally mounts `/tests/debug` (static UI) when `tests/debug` exists.

Non-blocking observations:
- `hindsight_client` not connected (environmental — nothing on `:8888`); does not affect endpoint health.
- metrics request counters empty (middleware not attached — repo-wide pattern).
- Journal errors explained: `22:33:04 NameError` = pre-fix startup residue (old pid 1034727); `22:54/22:55` streamable-http `ClosedResourceError` = probe-client teardown noise; 0 tracebacks since `22:55:30`.

## Module inventory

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
| `reward_model` | Embedded reward model (Captain Decision #1, Option B) — offline-only |

All 10 core modules present and implemented (audit commit `eac1685`). `config.py` is an additional support module (predict horizon, viability threshold, MLP dims, replay interval, log level).

## Reward model (embedded, Captain Decision #1 Option B)

Migrated into `predict_learn/reward_model` from coupling-architecture (`reward_model_surgery/` + `src/coupling_architecture/reward_model.py`) per Captain Decision #1 (2026-12-18 22:20 EET; `docs/decisions/phase8/01-captain-decisions.md` @ `2f92b14`, card `t_b4c611e5`). The reward model replaces `UserSatisfactionHead` (RLHF proxy gaming) with three heads:

- Runtime variant: `SubjectivityRewardHead`, `ConflictNavigationRewardHead`, `ViabilityRewardHead`
- Surgery variant: `SubjectivityHead/V2`, `ConflictNavigationHead`, `ViabilityHead`

Embed rationale (Option B): the reward heads share the 53-dim forward-model surface — zero-copy tensor sharing, lower latency, simpler deploy.

Package layout:

```
predict_learn.reward_model
├── heads/              surgery heads
├── model.py            RewardModelSurgery (base encoder + 3 heads) + SyntheticDataset
├── runtime.py          frozen-base-LM variant (RewardBackbone + runtime Reward heads)
├── multitask_loss.py   MultiTaskLoss (λ-weighted) + PCGrad gradient surgery
├── surface_adapter.py  53-dim surface → reward scoring (offline eval)
├── train.py            offline training/evaluation CLI
├── export_onnx.py      ONNX export CLI (optional onnx/onnxscript, loud-fail)
└── __init__.py         package docstring with Captain Decision #1 Option B provenance
```

### Scope guard (Sheckley-2) — offline evaluation only

The reward signal is deliberately **not wired into the runtime tick loop** (`ActivateStep`). The Captain chose Option B without resolving decision factor 4 (runtime feedback path vs offline-only eval); wiring reward feedback into `ActivateStep` requires explicit Captain confirmation first.

The guard is documented in 3 files and structurally enforced:

- `reward_model/__init__.py:22–28`
- `runtime.py:16, 555–556`
- `surface_adapter.py:9–16`

Verification: zero references to `reward_model` from any top-level runtime module or MCP tool (`runtime_imports_of_reward_model = 0`); no reward tool exposed on the MCP surface (5 tools only: `predict`, `learn`, `model_status`, `continual_step`, `health_check`).

Offline usage:

```python
from predict_learn.reward_model import build_surface_reward_model, score_surface

model = build_surface_reward_model(seed=42)            # hidden_size = 53
result = score_surface(model, surface_vector)          # offline reward scoring
```

```bash
# Offline training (synthetic validation data)
python -m predict_learn.reward_model.train --epochs 1 --hidden-size 768
python -m predict_learn.reward_model.train --eval-only

# ONNX export (requires: uv pip install onnx onnxscript)
python -m predict_learn.reward_model.export_onnx \
    --model-path ckpt.pt --output-path ckpt.onnx
```

## Tests

Run from the service directory:

```bash
cd services/predict-learn && uv run python -m pytest tests/ -q
```

(Use `env -u PYTHONPATH -u PYTHONHOME` to avoid foreign-venv leak.)

Result (verified 2026-12-19, audit commit `eac1685`):

- Full suite: **247 passed / 0 failed / 0 skipped in 5.95s, exit code 0** — matches baseline `t_7a639c64` (247 passed / 0 failed).
- Reward-model suite: **72 passed / 0 failed (4.67s)**.
- 7 non-blocking warnings only:
  - 2× `RuntimeWarning`: unawaited AsyncMock in `test_mcp_server.py::TestMCPServer` (`test_learn_tool`, `test_learn_tool_with_training_features`)
  - 5× `torch.onnx.export` warnings in `test_reward_model_export.py::TestExportOnnx::test_end_to_end_export_and_verify`

No failing tests to excerpt; full log saved as kanban artifact `pytest_predict-learn.log` (task `t_20a04133`).
