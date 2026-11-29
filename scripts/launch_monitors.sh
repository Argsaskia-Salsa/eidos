#!/bin/bash
# Launch Eidos monitoring dashboards
# Usage: ./launch_monitors.sh [--wait] [--force] [--list]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."

# Use the Python launcher
exec python3 scripts/launch_monitors.py "$@"
