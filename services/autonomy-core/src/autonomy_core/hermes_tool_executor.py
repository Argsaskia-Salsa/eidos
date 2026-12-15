#!/usr/bin/env python3
"""
Hermes Tool Executor — in-process bridge to the Hermes Agent tool system.

Phase 4.9 (G1 §2): EffectGateway executes tools IN-PROCESS via the Hermes
Agent tool library (``tools.registry`` from the hermes-agent tree), not via
RPC. No network hop, no serialization overhead; the gateway enforces the
per-tool timeout via ``asyncio.wait_for()``.

Fail-closed contract (Watchbird-safe):
- If the Hermes tool library cannot be resolved or imported (missing root,
  missing dependencies, interpreter mismatch), the backend reports itself
  unavailable and every dispatch returns an error dict. The EffectGateway
  converts that into a DENIED result — never a silent no-op, never an
  emulated success.
- Tool names without a registered in-process handler are rejected
  (``no_handler``), never guessed or substituted.

The eidos tool registry names are mapped onto Hermes handler names via
``TOOL_NAME_MAP`` (file_read -> read_file, file_write -> write_file, ...).
Only the EffectGateway (and its ``GatewayToolExecutor`` adapter) are
legitimate consumers of this bridge (single execution path, Phase 4.9).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

# ============================================================================
# TOOL NAME MAPPING (eidos ToolRegistry name -> Hermes Agent handler name)
# ============================================================================

#: Eidos registry tools that have an in-process Hermes handler. Tools absent
#: from this map (git_push, http_request, llm_*, python_exec, ...) have no
#: in-process execution path yet and are DENIED by the gateway — fail-closed.
TOOL_NAME_MAP: dict[str, str] = {
    "terminal": "terminal",
    "file_read": "read_file",
    "file_write": "write_file",
    "read_file": "read_file",
    "write_file": "write_file",
}

#: Hermes tool modules imported (registering handlers) when the backend is
#: initialized. Kept minimal: terminal + file tools cover the mapped names.
CORE_TOOL_MODULES: tuple[str, ...] = (
    "tools.terminal_tool",
    "tools.builtin.files.tool",
)


def map_handler(tool_name: str) -> str | None:
    """Map an eidos registry tool name onto its Hermes handler name."""
    return TOOL_NAME_MAP.get(tool_name)


# ============================================================================
# BACKEND PROTOCOL
# ============================================================================


@runtime_checkable
class ToolBackend(Protocol):
    """Minimal in-process tool dispatch backend.

    Implementations must never raise: every failure is returned as a dict
    with an ``error`` key (the dispatcher contract of
    ``hermes_agent tools.registry.dispatch``).
    """

    @property
    def available(self) -> bool:
        """True when the backend can dispatch tools right now."""
        ...

    def dispatch(self, name: str, args: dict) -> Any:
        """Execute tool *name* with *args*; return str/dict (or {"error": ...})."""
        ...


# ============================================================================
# HERMES AGENT BACKEND (in-process, G1 §2)
# ============================================================================


class HermesAgentToolBackend:
    """In-process backend backed by the Hermes Agent tool library.

    Resolution order for the hermes-agent root:
    1. explicit ``hermes_root`` argument
    2. ``HERMES_AGENT_HOME`` environment variable
    3. ``~/.hermes/hermes-agent``

    The root is added to ``sys.path`` on first use and the core tool modules
    are imported (they self-register into ``tools.registry``). Import failure
    is captured once and reported by :attr:`available` / dispatch errors —
    the gateway then fails closed.
    """

    def __init__(self, hermes_root: str | Path | None = None):
        self.hermes_root: Path = self._resolve_root(hermes_root)
        self._registry: Any | None = None
        self._import_error: str | None = None
        self._initialized: bool = False

    @staticmethod
    def _resolve_root(explicit: str | Path | None) -> Path:
        if explicit is not None:
            return Path(explicit)
        env_root = os.environ.get("HERMES_AGENT_HOME")
        if env_root:
            return Path(env_root)
        return Path.home() / ".hermes" / "hermes-agent"

    @property
    def available(self) -> bool:
        """True when the Hermes tool library imported and can dispatch."""
        return self._ensure_backend()

    @property
    def import_error(self) -> str | None:
        """Human-readable import failure reason (None when available)."""
        return self._import_error

    def _ensure_backend(self) -> bool:
        """Idempotently import the Hermes tool library. Captures failures."""
        if self._initialized:
            return True
        if self._import_error is not None:
            return False
        if not self.hermes_root.exists():
            self._import_error = f"hermes-agent root not found: {self.hermes_root}"
            logger.warning("Hermes tool backend unavailable: %s", self._import_error)
            return False

        root_str = str(self.hermes_root)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)

        try:
            from tools.registry import registry

            for module_name in CORE_TOOL_MODULES:
                __import__(module_name)
            self._registry = registry
            self._initialized = True
            logger.info(
                "Hermes tool backend initialized in-process from %s", self.hermes_root
            )
            return True
        except Exception as e:  # dependency/import/interpreter mismatch
            self._import_error = f"{type(e).__name__}: {e}"
            logger.warning(
                "Hermes tool backend unavailable (%s): %s", type(e).__name__, e
            )
            return False

    def dispatch(self, name: str, args: dict) -> Any:
        """Dispatch a tool call in-process via ``tools.registry``.

        Never raises — failures are returned as ``{"error": ...}`` dicts so
        the gateway can surface them as ERROR/DENIED results.
        """
        if not self._ensure_backend():
            return {
                "error": (
                    "executor_unavailable: Hermes tool library not importable "
                    f"({self._import_error})"
                )
            }
        registry = self._registry
        if registry is None:  # defensive: _ensure_backend() returned True
            return {"error": "executor_unavailable: tool registry not initialized"}
        try:
            return registry.dispatch(name, dict(args))
        except Exception as e:  # dispatcher contract: errors as dicts
            logger.warning("Hermes dispatch error for %s: %s", name, e)
            return {"error": f"{type(e).__name__}: {e}"}


# ============================================================================
# EXECUTOR (gateway-facing bridge)
# ============================================================================


def _normalize_dispatch_result(result: Any) -> dict:
    """Normalize a Hermes dispatch result into the executor dict contract.

    Hermes ``registry.dispatch`` returns ``str | dict`` on success and
    ``{"error": ...}`` on failure. The executor contract used by the
    EffectGateway is ``{"success": bool, "output": ..., "error": ...,
    "metadata": {...}}`` — ``metadata`` carries A12 token-usage overrides
    when the handler reports actual usage.
    """
    if isinstance(result, dict):
        error = result.get("error")
        if error:
            return {"success": False, "error": str(error), "output": result, "metadata": {}}
        return {
            "success": True,
            "output": result,
            "error": None,
            "metadata": result.get("metadata") or {},
        }
    return {"success": True, "output": result, "error": None, "metadata": {}}


class HermesToolExecutor:
    """Executes eidos tool calls in-process via the Hermes Agent tool system.

    The EffectGateway is the intended (and only governed) consumer: the
    executor performs NO policy/approval/budget checks itself — those live in
    the gateway. This class only maps names, resolves the backend, and
    normalizes results.
    """

    def __init__(self, backend: ToolBackend | None = None):
        self._backend: ToolBackend = backend if backend is not None else HermesAgentToolBackend()

    @property
    def backend(self) -> ToolBackend:
        """The dispatch backend (injectable for tests / alternative runtimes)."""
        return self._backend

    @property
    def available(self) -> bool:
        """True when the backend can execute tools right now."""
        return bool(self._backend.available)

    @staticmethod
    def map_handler(tool_name: str) -> str | None:
        """Map an eidos tool name onto its Hermes handler name (or None)."""
        return map_handler(tool_name)

    async def execute_async(self, tool_name: str, params: dict) -> dict:
        """Execute one tool call. Returns the executor dict contract.

        Never raises: backend unavailability, unknown handlers, and dispatch
        exceptions all come back as ``{"success": False, "error": ...}``.
        """
        handler = map_handler(tool_name)
        if handler is None:
            return {
                "success": False,
                "error": (
                    f"no_handler: {tool_name} has no in-process Hermes handler "
                    "(gateway must fail closed)"
                ),
                "output": None,
            }

        if not self.available:
            reason = getattr(self._backend, "import_error", None) or "backend unavailable"
            return {
                "success": False,
                "error": f"executor_unavailable: {reason}",
                "output": None,
            }

        try:
            # Sync dispatch in a worker thread: keeps the gateway event loop
            # responsive and lets asyncio.wait_for() in the gateway abandon
            # the wait on timeout (kill-switch semantics, T4.1).
            result = await asyncio.to_thread(self._backend.dispatch, handler, dict(params))
        except Exception as e:
            logger.warning("Tool execution failed for %s: %s", tool_name, e)
            return {"success": False, "error": f"{type(e).__name__}: {e}", "output": None}

        return _normalize_dispatch_result(result)


__all__ = [
    "CORE_TOOL_MODULES",
    "TOOL_NAME_MAP",
    "HermesAgentToolBackend",
    "HermesToolExecutor",
    "ToolBackend",
    "map_handler",
]
