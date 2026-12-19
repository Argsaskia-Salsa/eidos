"""Pytest bootstrap: run the hindsight plugin suite outside the Hermes runtime.

The plugin package and its submodules import Hermes runtime modules that only
exist inside the Hermes agent process: ``agent.*``, ``hermes_constants``,
``hermes_cli.*``, ``hermes_time``, ``utils``, ``tools.registry``,
``tools.lazy_deps``, ``plugins.memory``. pytest's ``Package.setup()`` imports
the plugin ``__init__.py`` for any run rooted at the plugin directory, so
without synthetic stubs every test errors at setup with
``ModuleNotFoundError: No module named 'agent'``.

Stubs are installed via ``sys.modules.setdefault`` so they are no-ops inside
the real Hermes runtime, where the genuine modules win. The synthetic-entry
pattern follows the contract ``tests/test_local_runtime_install.py`` documents
("conftest registers these as synthetic sys.modules entries").

Run the suite from the repository root venv (has pytest-asyncio +
temporal-store), e.g.::

    cd hermes/plugins/hindsight
    /home/erika/projects/eidos/.venv/bin/python -m pytest tests/ -q
"""

from __future__ import annotations

import json
import os
import sys
import threading
import types
from collections import namedtuple
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

_CREATED_PARENTS: set[str] = set()


def _stub_module(name: str, **attrs) -> types.ModuleType:
    """Register a synthetic module (and missing parents) unless one already exists."""
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)

    parts = name.split(".")
    for depth in range(1, len(parts)):
        parent_name = ".".join(parts[:depth])
        if parent_name not in sys.modules:
            parent = types.ModuleType(parent_name)
            sys.modules[parent_name] = parent
            _CREATED_PARENTS.add(parent_name)

    parent_name = name.rpartition(".")[0]
    child = name.rpartition(".")[2]
    if parent_name and parent_name in _CREATED_PARENTS:
        setattr(sys.modules[parent_name], child, mod)

    sys.modules.setdefault(name, mod)
    return mod


def _read_json_or_empty(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _get_secret(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


class _UnscopedSecretError(Exception):
    """Stub for ``agent.secret_scope.UnscopedSecretError``."""


def _tool_error(message) -> str:
    return json.dumps({"error": str(message)})


def _spawn_context_thread(fn, name: str | None = None) -> threading.Thread:
    return threading.Thread(target=fn, name=name or "hindsight-stub", daemon=True)


def _get_hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))


def _hermes_now() -> datetime:
    return datetime.now(UTC)


def _cfg_get(key: str, default=None):
    return default


def _install_specs(specs, **kwargs):  # noqa: ANN001, ANN202 - stub signature mirrors tools.lazy_deps
    return namedtuple("InstallResult", "ok reason stderr")(
        ok=True, reason="stub: not inside Hermes runtime", stderr=""
    )


def _get_active_memory_provider() -> str:
    return "hindsight"


# --- Hermes runtime module stubs (import-time only; real modules win) ---------

_stub_module("agent")
_stub_module(
    "agent.async_utils",
    safe_schedule_threadsafe=MagicMock(name="safe_schedule_threadsafe"),
)
_stub_module(
    "agent.memory_provider",
    MemoryProvider=type("MemoryProvider", (), {}),
    RecallStatus=MagicMock(name="RecallStatus"),
    spawn_context_thread=_spawn_context_thread,
)
_stub_module(
    "agent.secret_scope",
    UnscopedSecretError=_UnscopedSecretError,
    get_secret=_get_secret,
)
_stub_module(
    "hermes_constants",
    get_hermes_home=_get_hermes_home,
)
_stub_module("hermes_cli")
_stub_module("hermes_cli.config", cfg_get=_cfg_get)
_stub_module(
    "hermes_cli.urllib_security",
    open_credentialed_url=MagicMock(name="open_credentialed_url"),
)
_stub_module("hermes_time", now=_hermes_now)
_stub_module("utils", read_json_or_empty=_read_json_or_empty)
_stub_module("tools")
_stub_module("tools.registry", tool_error=_tool_error)
_stub_module("tools.lazy_deps", install_specs=_install_specs)
_stub_module("plugins")
_stub_module("plugins.memory", _get_active_memory_provider=_get_active_memory_provider)
