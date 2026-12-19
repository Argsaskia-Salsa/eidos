#!/usr/bin/env bash
# Eidos daily state backup — cron entry point (0 3 * * *).
# Delegates to the Python implementation in backup_state.py.
set -euo pipefail

PY="${BACKUP_PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || PY=/usr/bin/python3

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$PY" "$SCRIPT_DIR/backup_state.py" "$@"
