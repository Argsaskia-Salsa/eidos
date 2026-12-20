#!/usr/bin/env bash
#
# run_all_tests.sh — canonical full-suite test runner for the Eidos monorepo.
#
# Why this script exists (audit 2026-12-17 §6, card t_bf90eead R0-16):
#   The repo shares one virtualenv at the root (.venv, Python 3.14). Most
#   services are editable-installed into it (uv workspace), so their tests run
#   from the service dir with no extra setup. BUT a few packages are NOT
#   installed and must be put on PYTHONPATH=src explicitly, or their imports
#   fail at collection time. This script encodes the exact, reproducible way to
#   run every suite.
#
# Environment requirements:
#   - Shared venv:  <repo>/.venv  (created via `uv sync` / `uv pip install -e ...`)
#   - time-service additionally needs `ntplib` and `tzdata` in the shared venv:
#         ~/.hermes/bin/uv pip install --python .venv/bin/python ntplib tzdata
#     (installed 2026-12-17). Without them, test_time_sync errors on import.
#
# Packages NOT editable-installed (need PYTHONPATH=src):
#   curiosity, prers-service, time-service, generative-fs, reflexd,
#   stackchan-gateway.
#   (temporal-store IS installed — no PYTHONPATH needed, contrary to an early
#    note in the audit card.)
#
# Excluded suites:
#   - hermes/plugins/hindsight: requires the live Hermes runtime (3 collection
#     errors otherwise). Run inside a Hermes session instead.
#   - services/stackchan-gateway: has no tests (audit §6.3); R3 candidate.
#
# Usage:
#   scripts/run_all_tests.sh          # run every suite, print summary
#   scripts/run_all_tests.sh -x       # stop on first failing suite
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
STOP_ON_FAIL=0
[ "${1:-}" = "-x" ] && STOP_ON_FAIL=1

if [ ! -x "$PY" ]; then
  echo "ERROR: shared venv not found at $PY — run 'uv sync' at the repo root first." >&2
  exit 2
fi

PASS=0
FAIL=0
FAILED_SUITES=()

# run_suite <label> <dir> <pythonpath-src-or-empty> [pytest-args...]
run_suite() {
  local label="$1" dir="$2" pp="$3"; shift 3
  local target="${1:-tests}"
  echo ""
  echo "=============================================================="
  echo ">> $label"
  echo "=============================================================="
  local out
  if [ -n "$pp" ]; then
    out="$(cd "$ROOT/$dir" && PYTHONPATH="$pp" "$PY" -m pytest "$target" -q --no-cov -p no:cacheprovider 2>&1)"
  else
    out="$(cd "$ROOT/$dir" && "$PY" -m pytest "$target" -q --no-cov -p no:cacheprovider 2>&1)"
  fi
  echo "$out" | tail -3
  if echo "$out" | tail -5 | grep -qE "failed|error"; then
    FAIL=$((FAIL+1)); FAILED_SUITES+=("$label")
    echo "RESULT: FAIL ($label)"
    if [ "$STOP_ON_FAIL" = "1" ]; then
      echo "Stopping on first failure (-x)."; exit 1
    fi
  else
    PASS=$((PASS+1))
    echo "RESULT: PASS ($label)"
  fi
}

# --- Services editable-installed in the shared venv (no PYTHONPATH needed) ---
run_suite "autonomy-core"    services/autonomy-core    ""
run_suite "identity"         services/identity         ""
run_suite "predict-learn"    services/predict-learn    ""
run_suite "apperception"     services/apperception     ""
run_suite "shared"           shared                    ""
run_suite "future-letters"   services/future-letters   ""
run_suite "temporal-store"   services/temporal-store   ""
run_suite "eidos-gateway"    services/eidos-gateway    ""

# --- Services NOT installed (PYTHONPATH=src) ---
run_suite "curiosity"        services/curiosity        "src"
run_suite "prers-service"    services/prers-service    "src"
run_suite "time-service"     services/time-service     "src"
run_suite "generative-fs"    services/generative-fs    "src"

# --- reflexd (own package tree; run from its dir so reflexd/ + reflexes/ import) ---
run_suite "reflexd"          services/reflexd          ""

# --- hermes plugin: body_expression_bridge ---
run_suite "body_expression plugin" hermes/plugins/body_expression_bridge ""

# --- Root integration + streams (streams need reflexd on the path) ---
# NOTE: on a deployed checkout that has services/reflexd/.env setting
# STACKCHAN_TOKEN, tests/unit/streams/pose/test_pose_client.py::
# test_require_token_raises fails (it asserts the token is unset; the deployed
# .env loads it via load_dotenv). This is a pre-existing, machine-specific
# environment failure — NOT present on a clean clone (the .env is gitignored)
# and unrelated to card t_bf90eead. See card comment for details.
echo ""
echo "=============================================================="
echo ">> root integration (test_*.py + tests/, PYTHONPATH=services/reflexd)"
echo "=============================================================="
out="$(cd "$ROOT" && PYTHONPATH="services/reflexd" "$PY" -m pytest \
  test_e2e_integration.py test_phase3_feedback.py test_phase4_validation.py \
  test_final_integration.py tests/ -q --no-cov -p no:cacheprovider 2>&1)"
echo "$out" | tail -3
if echo "$out" | tail -5 | grep -qE "failed|error"; then
  FAIL=$((FAIL+1)); FAILED_SUITES+=("root-integration")
  echo "RESULT: FAIL (root-integration)"
  [ "$STOP_ON_FAIL" = "1" ] && { echo "Stopping on first failure (-x)."; exit 1; }
else
  PASS=$((PASS+1)); echo "RESULT: PASS (root-integration)"
fi

# --- Summary ---
echo ""
echo "=============================================================="
echo "SUMMARY: $PASS suite(s) passed, $FAIL suite(s) failed"
echo "=============================================================="
if [ "$FAIL" -gt 0 ]; then
  printf '  failed: %s\n' "${FAILED_SUITES[@]}"
  exit 1
fi
exit 0