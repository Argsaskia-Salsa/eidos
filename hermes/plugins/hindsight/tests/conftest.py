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

import asyncio
import json
import os
import sys
import threading
import types
from collections import namedtuple
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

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


def _cfg_get(cfg, *keys, default=None):
    """Mirror of ``hermes_cli.config.cfg_get``: walk *keys* through nested dicts."""
    node = cfg
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def _safe_schedule_threadsafe(coro, loop):
    """Mirror of ``agent.async_utils.safe_schedule_threadsafe``: schedule *coro* on *loop*.

    A MagicMock placeholder never runs the coroutine, so the provider's async client
    calls (retain/recall/reflect) would never reach the fake client. The real
    ``run_coroutine_threadsafe`` makes ``future.result()`` block until done.
    """
    return asyncio.run_coroutine_threadsafe(coro, loop)


@dataclass
class RecallStatus:
    """Mirror of ``agent.memory_provider.RecallStatus`` (tests read .count/.provider_label)."""

    provider_label: str
    count: int
    glyph: str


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
    safe_schedule_threadsafe=_safe_schedule_threadsafe,
)
_stub_module(
    "agent.memory_provider",
    MemoryProvider=type("MemoryProvider", (), {}),
    RecallStatus=RecallStatus,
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


# --- Recording fake Hindsight SDK client ---------------------------------------
# A recording fake client stands in for the Hindsight SDK so tests assert what the
# provider actually sends (README: "A recording fake client stands in for the
# Hindsight SDK so tests assert what the provider actually sends").


class FakeResult:
    """One recalled memory. ``occurred_start`` renders the ``[YYYY-MM-DD]`` prefix."""

    def __init__(self, text: str):
        self.text = text
        self.occurred_start = "2026-01-15T10:30:00+00:00"


class FakeRecallResponse:
    def __init__(self, texts):
        self.results = [FakeResult(t) for t in texts]


class FakeReflectResponse:
    def __init__(self, text):
        self.text = text


class FakeClient:
    """Records the calls the provider makes against the Hindsight client.

    ``retains`` / ``recalls`` / ``reflects`` collect the exact kwargs the provider
    sent; recall/reflect return canned responses. Method names mirror the async
    hindsight-client surface the provider drives (``aretain_batch`` / ``arecall`` /
    ``areflect`` / ``aclose``).
    """

    def __init__(self, recall_texts=(), reflect_text=""):
        self.retains: list[dict] = []
        self.recalls: list[dict] = []
        self.reflects: list[dict] = []
        self._recall_texts = list(recall_texts)
        self._reflect_text = reflect_text

    async def aretain_batch(self, **kwargs):
        self.retains.append(kwargs)
        # No operation ids -> nothing for the writer to poll server-side.
        return types.SimpleNamespace(operations=[], operation_id=None, operation_ids=[])

    async def arecall(self, **kwargs):
        self.recalls.append(kwargs)
        return FakeRecallResponse(self._recall_texts)

    async def areflect(self, **kwargs):
        self.reflects.append(kwargs)
        return FakeReflectResponse(self._reflect_text)

    async def aclose(self):
        pass


@pytest.fixture
def hermes_env(tmp_path, monkeypatch):
    """Isolated ``HERMES_HOME`` plus a clean ``HINDSIGHT_*`` environment.

    The provider reads config from ``$HERMES_HOME/hindsight/config.json`` and falls
    back to ``HINDSIGHT_*`` env/secret-scope values; pinning both keeps each test's
    config dict the single source of truth.
    """
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for var in list(os.environ):
        if var.startswith("HINDSIGHT_"):
            monkeypatch.delenv(var, raising=False)
    return tmp_path


@pytest.fixture
def provider(hermes_env, monkeypatch):
    """Factory for an initialized cloud-mode provider wired to a recording FakeClient.

    ``provider(config_dict, client=None, **init_kwargs)`` -> ``(instance, fake)``.
    The fake is injected at the client-manager level, and the ``update_mode='append'``
    capability probe is pinned on — it is a live ``/version`` HTTP call, not a config
    key, so an unpinned probe would hit the network (and report unsupported).
    """

    def _make(config: dict | None = None, client: FakeClient | None = None, **init_kwargs):
        import hindsight as hindsight_module
        from hindsight import HindsightMemoryProvider

        config_path = hermes_env / "hindsight" / "config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps({"mode": "cloud", "apiKey": "***", **(config or {})}))

        fake = client or FakeClient()
        instance = HindsightMemoryProvider()
        # Client-manager level injection: cloud mode never resets _client during
        # initialize(), and the factory keeps _create_client() returning the fake too.
        instance._client_manager._client = fake
        monkeypatch.setattr(instance._client_manager, "_cloud_client_factory", lambda: fake)
        monkeypatch.setattr(
            hindsight_module, "_check_api_supports_update_mode_append", lambda *a, **k: True
        )
        instance.initialize(init_kwargs.pop("session_id", "session-1"), **init_kwargs)
        return instance, fake

    return _make
