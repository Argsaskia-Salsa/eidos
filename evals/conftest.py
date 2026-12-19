"""Shared pytest configuration for the eidos evals suite.

Ensures ``evals/`` is on ``sys.path`` so ``harness2`` and ``paperbench``
resolve regardless of how pytest is invoked (bare ``pytest``, ``python -m
pytest``, or CI). Run the suite from this directory:

    cd evals && uv run python -m pytest tests/ -q
"""

import sys
from pathlib import Path

EVALS_ROOT = Path(__file__).resolve().parent
if str(EVALS_ROOT) not in sys.path:
    sys.path.insert(0, str(EVALS_ROOT))