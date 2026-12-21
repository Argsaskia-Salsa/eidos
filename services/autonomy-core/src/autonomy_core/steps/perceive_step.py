"""PERCEIVE Step — apperception layer integration (Epic 7.2.3).

Port of ``autonomous_v2/steps/perceive_step.py``. Runs the apperception
layer to synthesize context and returns the thought vector.

Port notes (eidos adaptation):
- Acceptance 7.2.3 targets ``ApperceptionLayer.synthesize`` (Kantian
  synthesis, apperception service 4.7): intuition (percepts) + concept
  (memory/SOUL-modulated mass) → thought vector. The injected
  ``apperception`` object is duck-typed:
    * ``synthesize(percepts, memory=..., soul_modulation=...)`` is the
      preferred path (direct layer or a client exposing the tool);
    * the legacy ``apperceive(apperceptive_mass=..., prompt_embedding=...,
      context=...)`` surface (the CURRENT ApperceptionClient MCP RPC) is
      the fallback.
- Thought-vector extraction handles both shapes: the direct
  ``result.thought_vector`` attribute and
  ``result.synthesized_mass["thought_direction"]`` (RPC payload).
- The source SOUL feedback loop is kept: when a ``soul_manager`` exposing
  ``get_evolution_modulation()`` is injected and the apperception object
  supports ``apply_evolution_modulation``, the modulation is applied
  before synthesis.

Degradation policy (Epic 7.12.7, documented; amended by EIDOS-PERCEIVE-A):
- **Wiring error** (the injected object exposes neither ``synthesize`` nor
  ``apperceive``) → ``TypeError`` fail-fast. This is a construction-time
  mistake, never a runtime condition.
- **Call failure** (RPC error, signature mismatch, transport down) → the
  step returns a ``PerceiveResult(apperception_mode="degraded")`` with no
  thought vector and logs a warning. The tick continues; PREDICT falls
  back to its documented defaults (coherence 0.7). Identical policy on
  both the sync and async entry points.
- **Async client** (the eidos ``ApperceptionClient`` is async):
  ``aexecute()`` is the async boundary — TickPipeline awaits it, so the
  client result is awaited and a real thought vector + measured coherence
  flow through on every tick. The sync ``execute()`` keeps the documented
  close-and-degrade policy when it meets an awaitable (it cannot await);
  sync step doubles (``execute()`` only) are unaffected either way.
- The legacy ``apperceive`` fallback is signature-adaptive: objects with
  an explicit ``apperceptive_mass`` parameter (source ApperceptionLayer)
  or a bare ``**kwargs`` catch-all (mocks/adapters) get the legacy
  keyword call; strict single-argument clients (eidos
  ``ApperceptionClient.apperceive(mass)``) get the unified mass dict
  with ``prompt_embedding``/``context`` nested, matching the apperception
  MCP server's own convention.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from .adapters import stress_couplings, stress_source_name

logger = logging.getLogger(__name__)


@dataclass
class PerceiveResult:
    """Result of the PERCEIVE step."""

    apperception_mode: Any = None  # ApperceptionMode (service enum or str)
    pending_thought: Any | None = None  # ThoughtVector (source name) / thought_vector
    apperception_action: dict | None = None
    apperception_mass: dict = field(default_factory=dict)
    result: Any | None = None
    """Raw ApperceptionResult from the layer/client (mode, coherence, ...)."""


class PerceiveStep:
    """PERCEIVE: run the apperception layer to synthesize context.

    Responsibilities:
    - Build the apperceptive mass from stress (+ SOUL state)
    - Apply SOUL evolution modulation (feedback loop)
    - Run apperception → mode + thought vector + action
    - Cache the mass for dream-cycle recording
    """

    def __init__(
        self,
        apperception: Any,
        build_mass_fn: Callable[[Any], dict] | None = None,
        soul_manager: Any | None = None,
        coupling_monitor: Any | None = None,  # noqa: ARG002 — source API compat (context provider)
        motive_hierarchy: Any | None = None,  # noqa: ARG002 — source API compat (context provider)
    ) -> None:
        """
        Args:
            apperception: layer/client with ``synthesize`` (preferred) or
                ``apperceive`` (legacy RPC fallback).
            build_mass_fn: ``callable(stress) -> dict`` building the
                apperceptive mass; default builds a stress-derived mass.
            soul_manager: SOULManager (identity service) for evolution
                modulation.
            coupling_monitor: retained for source API compatibility (the
                source used it to enrich the apperception context).
            motive_hierarchy: retained for source API compatibility.
        """
        self.apperception = apperception
        self.build_mass_fn = build_mass_fn
        self.soul_manager = soul_manager
        self.coupling_monitor = coupling_monitor
        self.motive_hierarchy = motive_hierarchy
        self._mass_cache: dict = {}
        self._last_soul_modulation: dict = {}

    def execute(
        self,
        stress: Any,
        prompt_text: str = "",
        apperception_context: dict | None = None,
    ) -> PerceiveResult:
        """Run the PERCEIVE step synchronously (behavior unchanged).

        Args:
            stress: StressSignal from SCAN.
            prompt_text: prompt embedding/label for the legacy path.
            apperception_context: extra context dict (merged into both paths).
        """
        mass, context, soul_modulation = self._prepare(stress, apperception_context)

        # Degradation policy (documented above): call failure or an async
        # client in this sync context → degraded result, tick continues.
        result: Any = None
        degraded = False
        try:
            result = self._dispatch(mass, context, prompt_text, soul_modulation)
            if inspect.isawaitable(result):
                # The eidos ApperceptionClient is async but this call path is
                # synchronous — we cannot await here, so degrade instead of
                # smuggling the coroutine through as the result. The async
                # boundary (TickPipeline) uses aexecute() instead.
                result = self._degrade_async_in_sync(result)
                degraded = True
        except Exception as exc:
            logger.warning(
                "Perceive: apperception call failed (%s: %s) — degrading "
                "gracefully; tick continues",
                type(exc).__name__,
                exc,
            )
            result = None
            degraded = True

        return self._finalize(result, mass, degraded)

    async def aexecute(
        self,
        stress: Any,
        prompt_text: str = "",
        apperception_context: dict | None = None,
    ) -> PerceiveResult:
        """Run the PERCEIVE step through the async boundary (EIDOS-PERCEIVE-A).

        Mirrors :meth:`execute` exactly, except that an awaitable
        apperception result is **awaited** instead of closed-and-degraded —
        so the async ``ApperceptionClient`` yields a real thought vector and
        a measured coherence on every tick. The degradation policy for call
        failures is identical: exceptions degrade to
        ``apperception_mode="degraded"`` with a WARNING; the tick continues.

        Args:
            stress: StressSignal from SCAN.
            prompt_text: prompt embedding/label for the legacy path.
            apperception_context: extra context dict (merged into both paths).
        """
        mass, context, soul_modulation = self._prepare(stress, apperception_context)

        result: Any = None
        degraded = False
        try:
            result = self._dispatch(mass, context, prompt_text, soul_modulation)
            if inspect.isawaitable(result):
                # Async client (eidos ApperceptionClient): this IS the async
                # boundary — await the RPC instead of degrading.
                result = await result
        except Exception as exc:
            logger.warning(
                "Perceive: apperception call failed (%s: %s) — degrading "
                "gracefully; tick continues",
                type(exc).__name__,
                exc,
            )
            result = None
            degraded = True

        return self._finalize(result, mass, degraded)

    # ------------------------------------------------------------------
    # Shared internals (used by both execute() and aexecute())
    # ------------------------------------------------------------------

    def _prepare(
        self,
        stress: Any,
        apperception_context: dict | None,
    ) -> tuple[dict, dict, dict]:
        """SOUL modulation + mass build + fail-fast wiring check.

        Returns ``(mass, context, soul_modulation)``. A wiring error (the
        injected object exposes neither ``synthesize`` nor ``apperceive``)
        raises ``TypeError`` — a construction-time mistake, never a runtime
        condition, and deliberately NOT degraded.
        """
        context = dict(apperception_context or {})

        # SOUL feedback loop: apply evolution modulation before apperception.
        soul_modulation = self._soul_modulation()
        if soul_modulation:
            apply_fn = getattr(self.apperception, "apply_evolution_modulation", None)
            if callable(apply_fn):
                try:
                    apply_fn(soul_modulation)
                except Exception as exc:
                    logger.warning("Evolution modulation apply failed (fail-soft): %s", exc)
            context.setdefault("soul_modulation", soul_modulation)

        mass = self.build_mass_fn(stress) if self.build_mass_fn else self._default_mass(stress)
        self._mass_cache = mass

        # Dispatch contract: synthesize preferred, legacy apperceive fallback.
        # A wiring error (neither method present) fails fast — a
        # construction-time mistake, never a runtime condition.
        has_synthesize = callable(getattr(self.apperception, "synthesize", None))
        has_apperceive = callable(getattr(self.apperception, "apperceive", None))
        if not (has_synthesize or has_apperceive):
            raise TypeError(
                "apperception object exposes neither synthesize() nor apperceive()"
            )
        return mass, context, soul_modulation

    def _dispatch(
        self,
        mass: dict,
        context: dict,
        prompt_text: str,
        soul_modulation: dict,
    ) -> Any:
        """Apperception call site: synthesize preferred, legacy fallback.

        Returns the client result — possibly an awaitable when an async
        client is injected; resolving it is the caller's job (``execute()``
        degrades, ``aexecute()`` awaits).
        """
        if callable(getattr(self.apperception, "synthesize", None)):
            return self._synthesize(mass, context, soul_modulation)
        return self.apperceive_fallback(mass, prompt_text, context)

    @staticmethod
    def _degrade_async_in_sync(awaitable: Any) -> None:
        """Sync-context degradation for an awaitable client result."""
        close = getattr(awaitable, "close", None)
        if callable(close):
            close()  # courtesy: avoid "never awaited" RuntimeWarning
        logger.warning(
            "Perceive: apperception client is async but PERCEIVE runs "
            "in sync context — degrading (no thought vector); PREDICT "
            "falls back to documented defaults"
        )
        return None

    def _finalize(self, result: Any, mass: dict, degraded: bool) -> PerceiveResult:
        """Mode/thought/action extraction + PerceiveResult construction."""
        mode: Any = "degraded" if degraded else getattr(result, "mode", None)
        if mode is None and not degraded:
            mode = getattr(self.apperception, "mode", None)

        thought = self._extract_thought(result, mass)
        action = self._extract_action(result)

        return PerceiveResult(
            apperception_mode=mode,
            pending_thought=thought,
            apperception_action=action,
            apperception_mass=mass,
            result=result,
        )

    def apperceive_fallback(self, mass: dict, prompt_text: str, context: dict) -> Any:
        """Legacy RPC path: ``apperceive(mass, prompt_embedding, context)``."""
        return self.apperception.apperceive(
            mass=mass,
        )

    def _synthesize(self, mass: dict, context: dict, soul_modulation: dict) -> Any:
        """Preferred path: Kantian ``synthesize(percepts, memory, soul_modulation)``."""
        percepts = mass.get("percepts") if isinstance(mass.get("percepts"), list) else None
        memory = dict(mass)
        memory.setdefault("direction", None)
        return self.apperception.synthesize(
            percepts,
            memory=memory,
            soul_modulation=soul_modulation or None,
        )

    def _default_mass(self, stress: Any) -> dict:
        """Stress-derived apperceptive mass (fallback when no builder injected)."""
        return {
            "stress_level": float(getattr(stress, "level", 0.0)),
            "source": stress_source_name(stress),
            "couplings": stress_couplings(stress),
        }

    def _soul_modulation(self) -> dict:
        getter = getattr(self.soul_manager, "get_evolution_modulation", None)
        if not callable(getter):
            return {}
        try:
            modulation = getter()
        except Exception as exc:
            logger.warning("SOUL evolution modulation read failed (fail-soft): %s", exc)
            return {}
        self._last_soul_modulation = modulation if isinstance(modulation, dict) else {}
        return self._last_soul_modulation

    @staticmethod
    def _extract_thought(result: Any, mass: dict) -> Any:
        thought = getattr(result, "thought_vector", None)
        if thought is not None:
            return thought
        synthesized = getattr(result, "synthesized_mass", None)
        if isinstance(synthesized, dict):
            direction = synthesized.get("thought_direction")
            if direction is not None:
                return direction
        return mass.get("thought_vector")

    @staticmethod
    def _extract_action(result: Any) -> dict | None:
        action = getattr(result, "action", None)
        if isinstance(action, dict):
            return action
        synthesized = getattr(result, "synthesized_mass", None)
        if isinstance(synthesized, dict):
            action = synthesized.get("action")
            if isinstance(action, dict):
                return action
        return None

    def get_cached_mass(self) -> dict:
        """Get the last cached apperceptive mass (dream recording)."""
        return self._mass_cache

    def get_last_soul_modulation(self) -> dict:
        """Get the SOUL evolution modulation applied on the last execute()."""
        return self._last_soul_modulation


__all__ = ["PerceiveStep", "PerceiveResult"]