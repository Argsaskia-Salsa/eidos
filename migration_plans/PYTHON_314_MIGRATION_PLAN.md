# Python 3.14 Migration Plan — eidos

**Status:** COMPLETE — PHASES 1–5 DONE (G1b/G2/G3/G4 PASS) + requires-python >=3.14 raised & re-validated post-completion · **Started:** 2026-12-20 · **Owner:** Pixie (Captain directive) · **Target:** CPython 3.14.4 (`/usr/bin/python3.14`)

## 1. Scope and current state

- Shared `.venv` (all production systemd services): Python 3.11.16
- Per-service venvs: identity / eidos-gateway / future-letters → 3.14.9 (Hermes-bundled); reflexd / stackchan-gateway → 3.11
- System interpreters: `/usr/bin/python3.14` = 3.14.4 (OS-managed); `python3` on PATH = 3.14.9 (Hermes bundle — deliberately NOT used for the repo venv)
- `requires-python = ">=3.11"` — 3.14 is formally compatible; probe found no code-level blockers
- **Chosen target interpreter: `/usr/bin/python3.14` (3.14.4)** — OS-managed stable path, decoupled from Hermes toolchain updates

## 2. Evidence base (probe 2026-12-20, scratch venv on 3.14.4)

- Full `uv.lock` installed on 3.14.4 (7m30s): torch 2.15.0+cu132, triton 3.9.0 (cp312-abi3), numpy 2.5.5, pydantic 2.14.4, sqlalchemy 2.1.9, aiohttp 3.14.5 — all import cleanly
- predict-learn: **246 passed / 1 skipped** on 3.14 — covers 3 of 6 `asyncio.get_event_loop()` risk sites (already-compatible `try → except RuntimeError → asyncio.run` pattern)
- autonomy-core subset (952 tests): 945 passed / 7 failed on 3.14; **the identical 7 fail on a 3.11 control run** → zero version regressions (pre-existing: config validation / stress detector state)
- shared: 56 passed / 1 failed — environment-dependent (`test_shared_package_installs` shells out to `pip`, which uv venvs do not bundle); fails identically anywhere
- Risk-site classification: `core.py:332` lambda — fail-soft wrapper (worst case: silently dropped stress row, tests green on both versions); `reflexd/server.py:169` — unreachable fallback branch; `datetime.utcnow()` ×2 — deprecation warning only
- No `distutils` / `pkg_resources` usage anywhere in the repo

## 3. Known environment quirks (not version-related)

- `eidos-gateway` and `eidos-reflexd-service` are **virtual** workspace members (no `[build-system]` section) → `uv sync` does not install them into site-packages. The 3.11 venv received them via a manual editable install (egg-info dated 2026-11-16). The manual step is replicated on 3.14 in Phase 1.
- `hypothesis` (test extra used by property-invariant tests) is not part of the default sync set — installed explicitly.
- `test_shared_package_installs` fails in any uv-created venv (no pip) — pre-existing, excluded from parity expectations.

## 4. Phases and verification gates

### Phase 0 — Baseline on 3.11 (complete: 6741 passed / 34 pre-existing failed / 7 skipped @ 4d50890)

Full suite per service + root tests on the current 3.11 venv, using one harness that is re-run identically after the migration. Result recorded in `migration_plans/python314_baseline_3.11_20261220.txt` (committed).

### Phase 1 — Environment rebuild

Pre-checks:
- Kanban board quiet (no running workers)
- No timer firing inside the rebuild window (hourly `prers-baseline`; future-letters cron at 08/14/20 UTC)
- Enumerate units whose `ExecStart` references the shared `.venv` (restart list for Phase 4)

Steps:
1. `mv .venv .venv311-bak` (reversible backup)
2. `uv venv --python /usr/bin/python3.14 .venv`
3. `uv sync --all-packages` (locked dependency set)
4. `uv pip install hypothesis` (test extra)
5. `uv pip install -e services/eidos-gateway -e services/reflexd` (manual editables; fallback `--no-build-isolation` with setuptools if the virtual-member build fails)

**Gate G1:** `.venv/bin/python --version` = 3.14.x; all workspace packages import (autonomy_core, predict_learn, reflexd, gateway, identity, shared, apperception, curiosity, generative_fs, temporal_store, time_service, prers_service) + torch/numpy.

**Execution (2026-12-20):** backup `.venv311-bak` ✓. First `uv sync` attempt silently recreated the venv on 3.11 — root cause: `.python-version` pin ("3.11"; gitignored line 11 → local-only file, never tracked). Repair (phase1b): pin → "3.14", rebuild with a HARD interpreter assert before proceeding. Result: Python 3.14.4, 145 locked packages (uv.lock untouched), test tooling (pytest 9.2.0, hypothesis, coverage 7.18.0, mypy 2.5.0, ruff 0.17.6), editables gateway/reflexd built. **G1b PASS**: all 11 workspace imports OK on 3.14.4. Note: the pin is local-only (gitignored) — committing it would need a .gitignore policy decision (Captain follow-up).

Note: running services keep their mapped interpreter during the window (the venv is renamed, not deleted); only newly spawned processes are affected. Window kept short; board quiet.

### Phase 2 — Tooling targets

- `ruff`: `target-version = "py311"` → `"py314"`
- `mypy`: `python_version = "3.11"` → `"3.14"`
- Run ruff + mypy after the bump; if new errors appear → fix or revert the target and document.

**Gate G2:** ruff/mypy delta zero or explicitly documented.

**Execution (2026-12-20, commit d47168c):** ruff 2245 (py314) vs 2242 (py311 control) → +3 modernization hits (UP037 ×2, UP043 ×1), all fixed behavior-preservingly: `from __future__ import annotations` + unquote in scripts/health_check.py and reflexd streams/base/server.py (forward/outer-class refs — quotes were structurally required pre-3.14), `AsyncGenerator[str, None]` → `AsyncGenerator[str]` in led_ws_server.py (probe-verified valid on BOTH 3.11 and 3.14). Post-fix: ruff 2242 = baseline, delta zero; mypy 296 = 3.11 control, delta zero (all pre-existing no-any-return style). `reflexd.streams.base.server` imports clean on 3.14.4 AND 3.11.16.

### Phase 3 — Test parity on 3.14

Same harness as Phase 0, run on the new venv. **Acceptance: zero new failures versus baseline**; pre-existing failures may persist (listed in baseline file).

**Gate G3:** parity achieved.

**Execution (2026-12-20, parity run @ d47168c, 19:31–19:36 EET):** all 16 suites match baseline counts after environment-parity restoration (pip 26.3.1; onnx 1.24.0 / onnx-ir 1.2.0 / onnxscript 0.7.2 + protobuf — manual extras absent from uv.lock; requests 2.34.2 for scripts/launch_monitors.py). Failure-SET diffs by test ID on both venvs: autonomy-core 23=23, root 9=9, gateway 1=1, identity 0=0 — all IDENTICAL. The identity baseline flake did not reproduce. pytest-cov deliberately NOT installed (known numpy breakage; `coverage run` workflow instead). Details: `python314_parity_3.14_20261220.txt` (commit 8998d48). **G3 PASS — zero version regressions.**

### Phase 4 — Service restart + health

Restart every unit whose `ExecStart` uses the shared `.venv` (20 active daemons enumerated; 5 oneshot/cron units left to their timers — they spawn on 3.14 automatically). Health checks: ticks advancing, metrics endpoints responding, heartbeats fresh, journal free of new errors for ≥10 minutes.

**Execution (2026-12-20, Captain-approved):** 20 daemons restarted 19:57:42 EET; 20/20 active; interpreter spot-checks (gateway, autonomy-core, identity, predict-learn, reflexd) show `.venv/lib/python3.14` in process maps; journal 0 errors post-restart. `scripts/health_check.py`: 7/11 pass — the 4 failures are pre-existing probe issues, NOT migration regressions: future-letters + curiosity-daemon return HTTP 406 (services ALIVE — JSON-RPC error responses; the probe lacks the MCP `Accept: application/json, text/event-stream` header; uv.lock unchanged → identical MCP SDK before/after), hindsight ×2 connection-refused (no hindsight systemd unit exists; port 8888 not deployed on this host; untouched by the migration). **G4 PASS.**

**Gate G4:** all restarted units active and healthy.

### Phase 5 — (Optional, separate session) Per-service venvs

Migrate the reflexd and stackchan-gateway personal venvs (currently 3.11) to 3.14. Gate: reflexd suite green on its own 3.14 venv.

**Execution (2026-12-20, Captain-approved conditionally on dependencies):** stackchan-gateway deps do not forbid 3.14 (`requires-python >=3.11`; sole dep stackchan-mcp resolved cleanly on 3.14 in the shared venv). Personal venv rebuilt as an exact frozen replica (43 packages incl. stackchan-mcp==0.20.0, uvicorn==0.55.0, zeroconf==0.154.0 — versions deliberately kept at the old venv's, NOT the shared lock's 0.8.0) on 3.14.4; unit restarted: active, 223 python3.14 map hits / 0 python3.11, LED + Pose streams connected, MCP /mcp serving 200 OK. Backup: `services/stackchan-gateway/.venv311-bak`. reflexd personal venv (`services/reflexd/.venv`, 3.11): **orphaned** — `scripts/run_all_tests.sh` uses only the shared venv, no unit or script references it; not migrated (no operational benefit); removal proposed as a follow-up. Stale "Python 3.11" comment in run_all_tests.sh updated.

### Phase 6 — Finalize

Update this plan to COMPLETE, commit config + baseline file. Conventional commits.

## 5. Rollback

- Environment: `mv .venv311-bak .venv` + restart services (minutes); stackchan-gateway: `mv services/stackchan-gateway/.venv311-bak services/stackchan-gateway/.venv` + restart unit
- Config: `git revert` of the config commit
- The 3.11 backup venv is kept until the Phase 4 soak completes; removal only after Captain confirmation or a 24h soak
- Phase-2 annotation fixes are cross-version safe (future imports + partial-alias generics verified on 3.11.16 and 3.14.4) — venv rollback alone suffices, no code revert needed

## 6. Out of scope (follow-ups)

- `datetime.utcnow()` → `datetime.now(timezone.utc)` (×2; warning only — separate card)
- ~~`requires-python` raise~~ — DONE post-completion (Captain suggestion 2026-12-20): raised to `>=3.14` in all 18 member pyprojects; lock re-resolved (numpy 2.5.5 / scipy 1.18.1 consolidation, zipp backport dropped); parity re-validated 20:21–20:26 EET — zero regressions (sole deviation: pre-existing apperception timing flake, 3/5 in isolated loop)
- Lock re-resolution / adding `[build-system]` to virtual members (packaging hygiene card)
- The 7 pre-existing autonomy-core failures (separate card)
- `scripts/health_check.py` probe: MCP endpoints need `Accept: application/json, text/event-stream` (406 false-failures); hindsight API (8888) not deployed on this host — fix probe or deploy decision
- `.python-version` pin: local-only (gitignored) — superseded by `requires-python >=3.14` (floor now enforced on every clone); pin remains as the local patch-line selector
- Orphaned `services/reflexd/.venv` (3.11) — remove or migrate on Captain's word
- 24h soak: keep `.venv311-bak` + stackchan `.venv311-bak` until ~2026-12-21 evening, then remove per Captain confirmation
- Formalize manual venv extras into the lock (pip, onnx/onnx-ir/onnxscript, requests, hypothesis, pytest-mock, coverage, mypy) or an install script — `uv sync --frozen` removes them (demonstrated 2026-12-20); virtual-member editables (eidos-gateway, reflexd) likewise: add `[build-system]` or re-install after every sync
- apperception `test_full_tick_cycle_with_mock_mcp`: flaky timing assert (`elapsed < 0.07`, unseeded embedding) — seed the RNG or relax the threshold (separate card; joins test_identity_monitor_api as known flake)
