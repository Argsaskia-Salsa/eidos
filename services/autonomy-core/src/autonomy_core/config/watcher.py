"""Config watcher — file mtime watch + SIGHUP reload (Phase 4.1, G1 §1).

Shared utility for all eidos services (autonomy-core, identity, predict-learn,
apperception). Protocol per G1 §1:

- Each service runs a background task watching config file mtimes.
- On change: load new config, validate, atomically swap, log reload.
- SIGHUP handler triggers immediate reload (manual/emergency).

The watcher itself is service-agnostic: it takes ``{name: path}`` mappings and
an ``on_reload(name)`` callback that performs the load-validate-swap. For
autonomy-core, use :func:`watch_autonomy_config` which wires the callback to
``AutonomyConfig.reload_configs()``.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .base import AutonomyConfig

logger = logging.getLogger(__name__)

#: Acceptance criterion (G1 §1): services pick up config changes within 5s.
MAX_PICKUP_SECONDS = 5.0

ReloadCallback = Callable[[str], None]


def _file_signature(path: Path) -> tuple[int, int]:
    """(mtime_ns, size) signature of a file; (0, 0) when missing."""
    try:
        stat = path.stat()
    except OSError:
        return (0, 0)
    return (stat.st_mtime_ns, stat.st_size)


class ConfigWatcher:
    """Watches config files for changes and triggers reload callbacks.

    Attributes:
        watched: Mapping of config name -> file path.
        poll_interval: Seconds between mtime checks in the background thread.
    """

    def __init__(
        self,
        watched: Mapping[str, str | Path],
        on_reload: ReloadCallback | None = None,
        poll_interval: float = 1.0,
    ) -> None:
        if not watched:
            raise ValueError("ConfigWatcher requires at least one watched config")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self._watched: dict[str, Path] = {name: Path(path) for name, path in watched.items()}
        self._on_reload = on_reload
        self._poll_interval = poll_interval
        self._signatures: dict[str, tuple[int, int]] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.reload_count = 0
        self._snapshot_signatures()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def watched(self) -> dict[str, Path]:
        """Watched config name -> path mapping (copy)."""
        return dict(self._watched)

    def start(self) -> None:
        """Start the background mtime-watching thread (daemon)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name="config-watcher", daemon=True
        )
        self._thread.start()
        logger.info("Config watcher started for %d configs", len(self._watched))

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background thread and wait for it to exit."""
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None

    def __enter__(self) -> ConfigWatcher:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    def _run(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            try:
                self.check()
            except Exception:
                logger.exception("Config watcher check failed; continuing")

    # ------------------------------------------------------------------
    # Change detection
    # ------------------------------------------------------------------

    def _snapshot_signatures(self) -> None:
        self._signatures = {name: _file_signature(path) for name, path in self._watched.items()}

    def check(self) -> dict[str, Path]:
        """Compare current file signatures against the last snapshot.

        Returns the mapping ``{name: path}`` of configs whose file changed.
        For each changed config, invokes the ``on_reload`` callback (errors
        are logged, never raised — a broken reload must not kill the watcher).
        """
        changed: dict[str, Path] = {}
        for name, path in self._watched.items():
            signature = _file_signature(path)
            if signature != self._signatures.get(name):
                self._signatures[name] = signature
                changed[name] = path
        for name, path in changed.items():
            logger.info("Config change detected: %s (%s)", name, path)
            self._invoke_reload(name)
        return changed

    def reload_all(self) -> dict[str, Path]:
        """Force-reload every watched config (SIGHUP path / manual trigger)."""
        forced = dict(self._watched)
        self._snapshot_signatures()
        for name in forced:
            self._invoke_reload(name)
        return forced

    def _invoke_reload(self, name: str) -> None:
        if self._on_reload is None:
            return
        with self._lock:
            self.reload_count += 1
        try:
            self._on_reload(name)
        except Exception:
            logger.exception("Config reload failed for '%s'; keeping previous config", name)

    # ------------------------------------------------------------------
    # SIGHUP
    # ------------------------------------------------------------------

    def install_sighup(self) -> bool:
        """Install the SIGHUP handler (main thread only).

        Returns True when installed, False when the signal cannot be
        registered (non-main thread or unsupported platform).
        """
        if not hasattr(signal, "SIGHUP"):  # pragma: no cover — Windows
            return False
        try:
            signal.signal(signal.SIGHUP, self._sighup_handler)
        except ValueError:
            # signal.signal() only works in the main thread
            return False
        return True

    def uninstall_sighup(self) -> None:
        """Restore the default SIGHUP disposition (best effort)."""
        if not hasattr(signal, "SIGHUP"):  # pragma: no cover
            return
        try:
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
        except ValueError:  # pragma: no cover — non-main thread
            pass

    def _sighup_handler(self, signum: int, frame: object) -> None:
        logger.info("SIGHUP received — forcing config reload")
        self.reload_all()

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------

    def wait_for_change(
        self, name: str | None = None, timeout: float = MAX_PICKUP_SECONDS
    ) -> dict[str, Path]:
        """Synchronously poll until a change is seen or timeout expires.

        Used by unit tests to assert the 5s pickup criterion.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            changed = self.check()
            if name is None or name in changed:
                if changed:
                    return changed
            self._stop_event.wait(min(self._poll_interval, 0.05))
        return {}


def watch_autonomy_config(
    config: AutonomyConfig, poll_interval: float = 1.0
) -> ConfigWatcher:
    """Build a ConfigWatcher wired to an ``AutonomyConfig`` instance.

    On any watched-file change the callback runs
    ``config.reload_configs()`` — load + validate + atomic cache swap — so all
    services sharing the config instance pick up the change on next access.

    Watched configs (Phase 4.1 single sources):
    thresholds.yaml, stress_detector.yaml, surfaces.yaml, policies/tools.yaml.
    """
    watched = {
        "thresholds": config.thresholds_path,
        "stress_detector": config.stress_detector_path,
        "surfaces": config.surfaces_path,
        "tool_policies": config.effective_tool_policy_path,
    }

    def _reload(name: str) -> None:
        config.reload_configs()

    return ConfigWatcher(watched, on_reload=_reload, poll_interval=poll_interval)
