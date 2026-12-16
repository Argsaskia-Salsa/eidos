"""Session Context Auto-Loader — Phase 5.8.6.1 (port of coupling-arch Phase 3).

Loads ``~/.hermes/session_context/identity.md`` at autonomy-core tick startup
and populates :attr:`autonomy_core.state.StateVector.session_identity`; at
tick end, regenerates the snapshot when SOUL.md's mtime changed (i.e. the
dream cycle wrote new evolution-log entries since the last load).

Integration:
    * ``Phase4TickLoop`` hydrates the StateVector at tick start (SYNC-IN) and
      calls :meth:`SessionContextLoader.on_tick_end` before SYNC-OUT.
    * ``create_core`` (tick.py) wires a default loader instance.

Cross-service boundary: the snapshot *generation* lives in the identity
service (``identity.session_inject.summarize_evolution_log``); this module
imports it lazily and degrades fail-soft when the identity service is not
installed (tick startup must never break on a missing peer).

Hindsight hand-off: after a successful load/regeneration a structured
``hindsight_retain``-shaped payload is prepared on the instance
(``prepare_hindsight_payload()``) for the Hermes tool system to retain — the
same pattern as ``autonomy_core.self_efficacy`` (4.2/4.3).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Default location of the Hermes session-context directory.
DEFAULT_SESSION_CONTEXT_DIR = Path.home() / ".hermes" / "session_context"

#: Default SOUL.md location (mirrors identity.config.IdentityConfig.soul_path).
DEFAULT_SOUL_PATH = Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"

#: Identity snapshot file name inside the session-context directory.
IDENTITY_FILENAME = "identity.md"

#: Hard snapshot size cap (KB), mirroring the identity-side default.
MAX_SNAPSHOT_SIZE_KB = 8


class SessionContextLoader:
    """Loads and manages the session identity context for cross-session continuity.

    Responsibilities:
        1. Load ``identity.md`` (compressed evolution log) at tick startup.
        2. Populate ``StateVector.session_identity`` with the snapshot content
           and provenance (source path, soul path, load time, soul mtime).
        3. Regenerate the snapshot at tick end when SOUL.md's mtime changed
           (dream cycle wrote new entries) — via the identity service's
           ``summarize_evolution_log`` when available.
        4. Prepare a ``hindsight_retain`` payload for Hermes-side retention.

    All I/O is fail-soft: missing files, a missing identity service, or
    unreadable state never raise out of the public methods.
    """

    def __init__(
        self,
        session_context_dir: Path | str | None = None,
        soul_path: Path | str | None = None,
        *,
        max_size_kb: int = MAX_SNAPSHOT_SIZE_KB,
        regenerate: bool = True,
    ) -> None:
        # Defaults resolved at construction time (not import time) so tests
        # can patch Path.home without reloading the module.
        self.session_context_dir = Path(
            session_context_dir
            if session_context_dir is not None
            else Path.home() / ".hermes" / "session_context"
        )
        self.soul_path = Path(
            soul_path
            if soul_path is not None
            else Path.home() / ".config" / "eidos" / "identity" / "SOUL.md"
        )
        self.max_size_kb = max_size_kb
        self.regenerate = regenerate

        self.identity_path = self.session_context_dir / IDENTITY_FILENAME

        #: Last-known SOUL.md mtime (tick-start observation; tick-end compare).
        self._soul_mtime: float | None = None
        #: Cached identity content from the most recent load.
        self._identity_cache: str | None = None
        #: Structured hindsight_retain payload (set on load/regeneration).
        self._hindsight_payload: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Paths / helpers
    # ------------------------------------------------------------------

    def _soul_mtime_now(self) -> float | None:
        try:
            return self.soul_path.stat().st_mtime
        except OSError:
            return None

    def _identity_mtime(self) -> float | None:
        try:
            return self.identity_path.stat().st_mtime
        except OSError:
            return None

    def _needs_regeneration(self) -> bool:
        """True when SOUL.md is newer than the snapshot (or the snapshot is absent)."""
        if not self.identity_path.exists():
            return self.soul_path.exists()
        soul_mtime = self._soul_mtime_now()
        if soul_mtime is None:
            return False
        identity_mtime = self._identity_mtime()
        return identity_mtime is None or soul_mtime > identity_mtime

    def _regenerate(self) -> bool:
        """Regenerate identity.md via the identity service (fail-soft).

        Returns True when the snapshot file was (re)written this call.
        """
        if not self.regenerate or not self.soul_path.exists():
            return False
        try:
            from identity.session_inject import summarize_evolution_log
        except ImportError:
            logger.debug(
                "identity.session_inject unavailable; skipping identity.md regeneration"
            )
            return False
        try:
            # In eidos the evolution log lives inside SOUL.md itself.
            written = summarize_evolution_log(
                evolution_path=self.soul_path,
                soul_path=self.soul_path,
                output_path=self.identity_path,
                max_size_kb=self.max_size_kb,
            )
            if written:
                # Invalidate the cache so the next read picks up the new file.
                self._identity_cache = None
            return written
        except Exception:
            logger.exception("identity.md regeneration failed (fail-soft)")
            return False

    def _read_identity(self) -> str | None:
        try:
            return self.identity_path.read_text(encoding="utf-8")
        except OSError:
            return None

    # ------------------------------------------------------------------
    # MAIN ENTRY POINTS
    # ------------------------------------------------------------------

    def load_session_context(self) -> dict[str, Any]:
        """Load the session identity context (tick startup).

        Regenerates the snapshot first when SOUL.md is newer, then reads
        ``identity.md``. Returns a context dict:

        ``{"identity": str|None, "identity_path": str, "soul_path": str,
           "soul_mtime": float|None, "loaded_at": iso, "regenerated": bool}``

        Never raises; a missing snapshot yields ``identity: None``.
        """
        soul_mtime = self._soul_mtime_now()
        self._soul_mtime = soul_mtime

        regenerated = False
        if self._needs_regeneration():
            regenerated = self._regenerate()

        content = self._read_identity()
        self._identity_cache = content
        self._prepare_hindsight(content)

        return {
            "identity": content,
            "identity_path": str(self.identity_path),
            "soul_path": str(self.soul_path),
            "soul_mtime": soul_mtime,
            "loaded_at": datetime.now(UTC).isoformat(),
            "regenerated": regenerated,
        }

    def hydrate_state_vector(self, state_vector: Any) -> dict[str, Any]:
        """Populate ``StateVector.session_identity`` at tick startup (5.8.6.1).

        Calls :meth:`load_session_context` and writes the result into
        ``state_vector.session_identity`` (a JSON-safe dict). Returns the
        session-context dict. Fail-soft: never raises.
        """
        try:
            context = self.load_session_context()
            state_vector.session_identity = {
                "content": context["identity"],
                "identity_path": context["identity_path"],
                "soul_path": context["soul_path"],
                "soul_mtime": context["soul_mtime"],
                "loaded_at": context["loaded_at"],
                "regenerated": context["regenerated"],
            }
            return context
        except Exception:
            logger.exception("session identity hydration failed (fail-soft)")
            return {
                "identity": None,
                "identity_path": str(self.identity_path),
                "soul_path": str(self.soul_path),
                "soul_mtime": None,
                "loaded_at": datetime.now(UTC).isoformat(),
                "regenerated": False,
            }

    def on_tick_end(self, state_vector: Any | None = None) -> dict[str, Any]:
        """Tick-end hand-off (5.8.6.1): save the snapshot when SOUL.md changed.

        When SOUL.md's mtime changed since tick start (the dream cycle wrote
        new evolution-log entries), regenerate ``identity.md`` and refresh
        ``state_vector.session_identity`` so the next tick/session sees the
        fresh snapshot. Returns a report dict:
        ``{"soul_changed": bool, "regenerated": bool, "identity_path": str}``.
        """
        report: dict[str, Any] = {
            "soul_changed": False,
            "regenerated": False,
            "identity_path": str(self.identity_path),
        }
        try:
            current_mtime = self._soul_mtime_now()
            report["soul_changed"] = (
                current_mtime is not None and current_mtime != self._soul_mtime
            )
            if not report["soul_changed"] and self.identity_path.exists():
                return report

            # Snapshot absent or SOUL.md moved: regenerate (idempotent —
            # summarize_evolution_log only writes on content change).
            regenerated = self._regenerate()
            report["regenerated"] = regenerated

            if state_vector is not None:
                content = self._read_identity()
                self._identity_cache = content
                self._prepare_hindsight(content)
                state_vector.session_identity = {
                    "content": content,
                    "identity_path": str(self.identity_path),
                    "soul_path": str(self.soul_path),
                    "soul_mtime": current_mtime,
                    "loaded_at": datetime.now(UTC).isoformat(),
                    "regenerated": regenerated,
                }
            self._soul_mtime = current_mtime
        except Exception:
            logger.exception("session context tick-end save failed (fail-soft)")
        return report

    # ------------------------------------------------------------------
    # Identity access + Hindsight
    # ------------------------------------------------------------------

    def get_identity(self) -> str | None:
        """Cached identity content, loading it on first access."""
        if self._identity_cache is None:
            self.load_session_context()
        return self._identity_cache

    def prepare_hindsight_payload(self) -> dict[str, Any] | None:
        """Return the prepared ``hindsight_retain`` payload (or None).

        Payload shape mirrors the Hermes tool system's retain contract:
        ``{"content": str, "tags": list[str], "context": str}``.
        """
        return self._hindsight_payload

    def _prepare_hindsight(self, content: str | None) -> None:
        if not content:
            self._hindsight_payload = None
            return
        self._hindsight_payload = {
            "content": content,
            "tags": ["identity_snapshot", "session_context", "phase5.8"],
            "context": "session_identity",
        }


# ---------------------------------------------------------------------------
# Convenience functions (module-level, mirroring the coupling-arch surface)
# ---------------------------------------------------------------------------


def load_session_context(
    session_context_dir: Path | str | None = None,
    soul_path: Path | str | None = None,
) -> dict[str, Any]:
    """Convenience: load the session identity context (tick startup)."""
    loader = SessionContextLoader(session_context_dir, soul_path)
    return loader.load_session_context()


def save_session_context(
    session_context_dir: Path | str | None = None,
    soul_path: Path | str | None = None,
) -> dict[str, Any]:
    """Convenience: tick-end save (regenerate when SOUL.md changed)."""
    loader = SessionContextLoader(session_context_dir, soul_path)
    return loader.on_tick_end()


__all__ = [
    "DEFAULT_SESSION_CONTEXT_DIR",
    "DEFAULT_SOUL_PATH",
    "IDENTITY_FILENAME",
    "MAX_SNAPSHOT_SIZE_KB",
    "SessionContextLoader",
    "load_session_context",
    "save_session_context",
]
