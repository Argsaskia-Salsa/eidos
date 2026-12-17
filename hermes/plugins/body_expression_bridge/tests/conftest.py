import importlib
import os
import sys
from pathlib import Path

import pytest

src_path = Path(__file__).parent.parent
sys.path.insert(0, str(src_path))


@pytest.fixture(autouse=True)
def _restore_plugin_module_defaults():
    """Restore module-level config constants after each test.

    Several tests (test_publisher.py, test_integration.py) call
    ``importlib.reload(bb)`` under a modified EVENTS_* environment to test
    env-var parsing. ``reload`` mutates the shared module object in place, so
    without this restore the mutated constants (e.g.
    ``_EVENTS_SKIP_PLATFORMS = {"local", "test"}``) leak into subsequent test
    files — the cause of the platform-filter failures when running the whole
    tests/ directory (audit 2026-12-17 §3.2 item 13).
    """
    yield
    try:
        import body_expression_bridge as bb
    except ImportError:  # pragma: no cover - module always importable here
        return
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("EVENTS_")}
    try:
        importlib.reload(bb)
    finally:
        os.environ.update(saved)
