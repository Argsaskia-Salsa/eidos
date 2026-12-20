#!/usr/bin/env python3
"""
Circuit Breaker for GenerativeCore tick loop (Phase 8C-1).

Provides circuit breaker protection for the GenerativeCore 4-phase FS cycle
(GENERATE → ENTAIN → PROJECT → CONSOLIDATE), preventing tick loop hangs when
a phase (typically PROJECT with predict_step.execute) blocks indefinitely.

States:
    CLOSED   — Normal operation, calls pass through.
    OPEN     — Failure threshold exceeded, calls are rejected immediately.
    HALF_OPEN — Recovery probe allowed; single call tests if service recovered.

Ported from reflexd/circuit_breaker.py pattern, adapted for synchronous
tick-loop usage (no asyncio — GenerativeCore.tick() is sync single-threaded).

Usage:
    from autonomy_core.circuit_breaker import CircuitBreaker, CircuitState
    cb = CircuitBreaker(failure_threshold=3, recovery_timeout=30.0, timeout_seconds=10.0)
    
    # Wrap a call:
    if cb.can_execute():
        try:
            result = cb.execute(risky_func, *args)
        except CircuitBreakerOpenError:
            # handle degraded mode
            pass

Or as decorator:
    @cb.wrap
    def my_tick():
        ...
"""

from __future__ import annotations

import logging
import signal
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger(__name__)

__all__ = [
    "CircuitState",
    "CircuitBreakerConfig",
    "CircuitBreaker",
    "CircuitBreakerOpenError",
    "CircuitBreakerTimeoutError",
]


class CircuitState(Enum):
    """Circuit breaker states."""

    CLOSED = "closed"       # Normal operation
    OPEN = "open"           # Failing, reject calls
    HALF_OPEN = "half_open" # Recovery probe in progress


class CircuitBreakerOpenError(RuntimeError):
    """Raised when circuit breaker is OPEN and call is rejected."""


class CircuitBreakerTimeoutError(TimeoutError):
    """Raised when a protected call exceeds the configured timeout."""


@dataclass(frozen=True)
class CircuitBreakerConfig:
    """Standardized circuit breaker configuration.

    Attributes:
        failure_threshold: Number of consecutive failures before opening.
        recovery_timeout: Seconds to wait before attempting half-open probe.
        timeout_seconds: Maximum seconds a protected call may run before
            being treated as failed (timed out).
        half_open_max_calls: Max calls allowed in HALF_OPEN state before
            requiring another recovery timeout.
    """

    failure_threshold: int = 5
    recovery_timeout: float = 60.0
    timeout_seconds: float = 30.0
    half_open_max_calls: int = 1


class CircuitBreaker:
    """Circuit breaker with CLOSED → OPEN → HALF_OPEN → CLOSED state machine.

    Thread-safe via threading.Lock (GenerativeCore.tick() is single-threaded
    sync, but the breaker may be shared across threads in future parallel
    execution).

    Failure counting:
        - Each failed call (exception or timeout) increments failure_count.
        - When failure_count >= failure_threshold and state is CLOSED,
          transition to OPEN.
        - Each successful call in CLOSED resets failure_count to 0.
        - A successful HALF_OPEN probe transitions back to CLOSED.
        - A failed HALF_OPEN probe transitions back to OPEN.

    Timeout enforcement:
        - Uses signal.SIGALRM for per-call timeout (Unix only, main thread).
        - Falls back to no timeout enforcement if signal unavailable
          (e.g. Windows or non-main thread) — logged as warning.
    """

    def __init__(
        self,
        config: CircuitBreakerConfig | None = None,
    ) -> None:
        self.config = config or CircuitBreakerConfig()

        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time: float | None = None
        self._half_open_calls = 0

        import threading

        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._state

    @property
    def failure_count(self) -> int:
        with self._lock:
            return self._failure_count

    @property
    def last_failure_time(self) -> float | None:
        with self._lock:
            return self._last_failure_time

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._state == CircuitState.OPEN

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._state == CircuitState.CLOSED

    @property
    def is_half_open(self) -> bool:
        with self._lock:
            return self._state == CircuitState.HALF_OPEN

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def can_execute(self) -> bool:
        """Return True if a call may be attempted right now.

        If OPEN and recovery_timeout has elapsed, transition to HALF_OPEN.
        If HALF_OPEN and no probe calls remaining, reject.
        """
        now = time.monotonic()
        with self._lock:
            if self._state == CircuitState.OPEN:
                if (
                    self._last_failure_time is not None
                    and now - self._last_failure_time
                    >= self.config.recovery_timeout
                ):
                    logger.info(
                        "Circuit breaker transitioning OPEN → HALF_OPEN "
                        "(recovery timeout elapsed)"
                    )
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_calls = 0
                    return True
                return False

            if self._state == CircuitState.HALF_OPEN:
                if self._half_open_calls >= self.config.half_open_max_calls:
                    return False
                self._half_open_calls += 1
                return True

            return True

    def record_success(self) -> None:
        """Record a successful call — reset failure count, close if probing."""
        with self._lock:
            self._failure_count = 0
            if self._state == CircuitState.HALF_OPEN:
                logger.info(
                    "Circuit breaker transitioning HALF_OPEN → CLOSED "
                    "(successful probe)"
                )
                self._state = CircuitState.CLOSED
                self._half_open_calls = 0

    def record_failure(self, exc: BaseException | None = None) -> None:
        """Record a failed call — may open the circuit."""
        now = time.monotonic()
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = now

            if self._state == CircuitState.HALF_OPEN:
                logger.warning(
                    "Circuit breaker transitioning HALF_OPEN → OPEN "
                    "(probe failed)"
                )
                self._state = CircuitState.OPEN
                self._half_open_calls = 0
            elif (
                self._state == CircuitState.CLOSED
                and self._failure_count >= self.config.failure_threshold
            ):
                logger.warning(
                    "Circuit breaker transitioning CLOSED → OPEN "
                    "after %d failures",
                    self._failure_count,
                )
                self._state = CircuitState.OPEN

    def execute(
        self,
        func: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Execute *func* under circuit breaker protection.

        Enforces:
            - can_execute() check (raises CircuitBreakerOpenError if blocked)
            - timeout_seconds per call (raises CircuitBreakerTimeoutError)
            - Automatic success/failure recording

        Args:
            func: Callable to execute.
            *args, **kwargs: Passed to *func*.

        Returns:
            The return value of *func*.

        Raises:
            CircuitBreakerOpenError: If circuit is OPEN.
            CircuitBreakerTimeoutError: If call exceeds timeout_seconds.
            Any exception raised by *func* (recorded as failure).
        """
        if not self.can_execute():
            raise CircuitBreakerOpenError(
                f"Circuit breaker is {self._state.value}; "
                f"failure_count={self._failure_count}"
            )

        # Timeout enforcement via SIGALRM (Unix, main thread)
        old_handler = None
        old_alarm = 0
        try:
            old_handler = signal.signal(signal.SIGALRM, self._on_timeout)
            old_alarm = signal.alarm(0)  # cancel any pending alarm
            signal.alarm(int(self.config.timeout_seconds))
            try:
                result = func(*args, **kwargs)
            finally:
                signal.alarm(0)  # cancel alarm
                if old_handler is not None:
                    signal.signal(signal.SIGALRM, old_handler)
                if old_alarm > 0:
                    signal.alarm(int(old_alarm))
        except (OSError, ValueError):
            # signal not available (non-main thread, Windows) — run unprotected
            logger.warning(
                "Circuit breaker timeout enforcement unavailable "
                "(SIGALRM not supported in this context); running unprotected"
            )
            try:
                result = func(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 — record failure, re-raise
                self.record_failure()
                raise
        except CircuitBreakerTimeoutError:
            self.record_failure()
            raise
        except Exception as exc:  # noqa: BLE001 — record failure, re-raise
            self.record_failure()
            raise

        self.record_success()
        return result

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _on_timeout(self, _signum: int, _frame: Any) -> None:
        raise CircuitBreakerTimeoutError(
            f"Call exceeded {self.config.timeout_seconds}s timeout"
        )

    def reset(self) -> None:
        """Force circuit breaker to CLOSED state (manual reset)."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._last_failure_time = None
            self._half_open_calls = 0
        logger.info("Circuit breaker manually reset to CLOSED")


# ---------------------------------------------------------------------------
# Module-level convenience instances (for backwards-compat / quick use)
# ---------------------------------------------------------------------------

_default_breaker: CircuitBreaker | None = None


def get_default_breaker() -> CircuitBreaker:
    """Return a module-level default circuit breaker (lazy singleton)."""
    global _default_breaker
    if _default_breaker is None:
        _default_breaker = CircuitBreaker()
    return _default_breaker


def wrap(
    config: CircuitBreakerConfig | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator factory: wrap a function with circuit breaker protection.

    Example:
        @wrap(CircuitBreakerConfig(failure_threshold=3, timeout_seconds=10.0))
        def my_tick():
            ...
    """
    cb = CircuitBreaker(config)

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return cb.execute(func, *args, **kwargs)

        wrapper.__name__ = func.__name__
        wrapper.__doc__ = func.__doc__
        wrapper._circuit_breaker = cb  # type: ignore[attr-defined]
        return wrapper

    return decorator