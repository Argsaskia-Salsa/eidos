"""harness2._compat — import compatibility layer for the eidos migration.

Phase 8B (card t_fc788b5c): harness2 moved from
``coupling-architecture/src/coupling_architecture/harness2/`` to
``eidos/evals/harness2/``. The legacy modules imported seven coupling-arch
runtime modules; this shim maps each to its eidos equivalent (or to a
clearly-labelled evals-local stand-in) so the whole package imports and the
self-contained pieces run offline.

Mapping table (legacy → eidos):

==============================================================================
Legacy module      Eidos resolution      Notes
==============================================================================
``types``          ``eidos_shared.types``        direct import (rewritten)
``governance.      ``autonomy_core.governance.   symbols re-exported at
 three_filter``     three_filter``                module level; direct
                                                  (rewritten)
``tool_registry``  ``autonomy_core.governance.`` all validator symbols live
                   types``                         in governance/types.py
                                                  (rewritten)
``budget``         evals-local ``BudgetManager`` runtime budget authority is
                   shim (this module)    EffectGateway (audit #3); harness2's
                                         ledger only needs rollout spend
                                         tracking, so evals stay independent
``state_vector``   ``autonomy_core.state``      StateVector re-exported here;
                   StateVector +            ``get_state_vector()`` loads via
                   ``get_state_vector()``  StateVectorPersistence, falls back
                                         to a fresh StateVector
``hindsight_       ``NullHindsight`` (default)  plug a real adapter in via
 integration``     + adapter hook         ``set_hindsight_adapter()``; the
                                         Hermes hindsight plugin API is
                                         async (``aretain_batch``) while
                                         harness2 calls sync ``retain`` /
                                         ``recall`` — adapter is a
                                         follow-up card
``llm_gateway``    ``LLMGateway`` shim          proposer-driven candidate
                   (raises on use)        generation needs a live gateway;
                                         ``reason()`` raises a clear error
                                         instead of silently misbehaving
``forward_model.   ``ForwardFeatures`` dataclass eidos predict-learn has
 base``            + ``ForwardModelRegistry``  ``ForwardModel.predict(np)``
                                         but no Registry/Features pair;
                                         registry wraps ``predict_learn.
                                         ForwardModel`` when constructible,
                                         else a neutral (1,3)-zeros stub
``autonomy``       ``AutonomousCore`` adapter   legacy kwargs are accepted
                   (lazy ``tick.create_core``) but ignored — the eidos core
                                         is built by the async DI factory;
                                         ``autonomous_tick()`` proxies to
                                         ``AutonomousCore.autonomous_tick``
==============================================================================

Sheckley-1 note: every stand-in fails LOUD or falls back to an inert
null object — none of them fabricates runtime behaviour.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from autonomy_core.governance.types import ActionType  # noqa: F401 (re-export)
from autonomy_core.state import StateVector  # noqa: F401 (re-export)

logger = logging.getLogger(__name__)

__all__ = [
    "ActionType",
    "AutonomousCore",
    "BudgetExhaustedError",
    "BudgetManager",
    "ForwardFeatures",
    "ForwardModelRegistry",
    "Harness2LLMUnavailable",
    "HindsightIntegration",
    "LLMGateway",
    "NullHindsight",
    "StateVector",
    "get_budget_manager",
    "get_hindsight",
    "get_state_vector",
    "set_hindsight_adapter",
]


# ---------------------------------------------------------------------------
# Budget — evals-local minimal accounting (runtime authority: EffectGateway)
# ---------------------------------------------------------------------------


class BudgetExhaustedError(RuntimeError):
    """Raised when a spend would exceed the daily budget."""


class BudgetManager:
    """Minimal eval-local daily budget accounting for harness rollouts.

    The production budget authority is autonomy-core's EffectGateway
    (core_modules_audit.md #3); harness2's ledger historically tracked
    rollout spend through the legacy ``BudgetManager`` singleton. This shim
    keeps evals independent of the runtime budget stack.
    """

    def __init__(self, daily_limit: float = 100.0) -> None:
        self.daily_limit = float(daily_limit)
        self.spent_today = 0.0

    def can_spend(self, amount: float) -> bool:
        return self.spent_today + float(amount) <= self.daily_limit

    def check_budget(self, amount: float) -> None:
        if not self.can_spend(amount):
            raise BudgetExhaustedError(
                f"spend {amount} exceeds daily budget remaining "
                f"{self.get_remaining():.2f}"
            )

    def record_spend(self, amount: float) -> None:
        self.spent_today += float(amount)

    def get_remaining(self) -> float:
        return self.daily_limit - self.spent_today

    def reset_daily(self) -> None:
        self.spent_today = 0.0


_budget_manager: BudgetManager | None = None


def get_budget_manager() -> BudgetManager:
    """Process-wide eval budget manager (singleton, lazy)."""
    global _budget_manager
    if _budget_manager is None:
        _budget_manager = BudgetManager()
    return _budget_manager


# ---------------------------------------------------------------------------
# State vector
# ---------------------------------------------------------------------------


def get_state_vector() -> StateVector | None:
    """Load the persisted StateVector; fall back to a fresh instance.

    Never raises: an eval must not die because the persistence layer is
    unavailable (the executor uses the vector defensively via ``getattr``).
    """
    try:
        from autonomy_core.config import AutonomyConfig
        from autonomy_core.state import StateVectorPersistence

        return StateVectorPersistence(AutonomyConfig()).load()
    except Exception as exc:
        logger.warning(
            "state vector persistence unavailable (%s); using fresh StateVector", exc
        )
    try:
        return StateVector()
    except Exception:  # pragma: no cover - dataclass with defaults
        return None


# ---------------------------------------------------------------------------
# Hindsight — null sink + adapter hook
# ---------------------------------------------------------------------------


class NullHindsight:
    """Inert hindsight sink: retain is a no-op, recall returns no facts.

    Keeps harness2 modules importable and testable offline. A real adapter
    (wrapping the Hermes hindsight plugin's async client) can be plugged in
    via :func:`set_hindsight_adapter`.
    """

    def retain(self, **kwargs: Any) -> None:
        logger.debug("NullHindsight.retain (no-op): %s", kwargs.get("content", "")[:80])

    def recall(self, query: str = "", **kwargs: Any) -> dict[str, Any]:
        return {"facts": []}


class HindsightIntegration(NullHindsight):
    """Legacy-named placeholder; see :func:`get_hindsight` for resolution."""


_hindsight_adapter: Any | None = None


def set_hindsight_adapter(adapter: Any | None) -> None:
    """Install a hindsight adapter (anything with retain/recall)."""
    global _hindsight_adapter
    _hindsight_adapter = adapter


def get_hindsight() -> Any:
    """Return the installed adapter, or the inert null sink."""
    return _hindsight_adapter if _hindsight_adapter is not None else HindsightIntegration()


# ---------------------------------------------------------------------------
# Forward model — features + registry
# ---------------------------------------------------------------------------


@dataclass
class ForwardFeatures:
    """Forward-model feature vector (probe_scorer contract).

    Field order and names mirror the coupling-architecture reference so
    ``to_array()`` projections stay comparable across the migration.
    ``leading_motive`` is categorical and excluded from the numeric array.
    """

    valence: float = 0.0
    arousal: float = 0.5
    clarity: float = 0.5
    stress_level: float = 0.0
    formation_rate: float = 1.0
    hours_ahead: float = 6.0
    valence_mean: float = 0.0
    valence_std: float = 0.0
    valence_trend: float = 0.0
    valence_skew: float = 0.0
    leading_motive: str = "adaptive_A_A"
    active_goals_count: float = 0.0
    goals_valence: float = 0.0
    goals_intrinsic: float = 0.0
    goals_error: float = 0.0
    goals_prer11: float = 0.0
    goals_ethical: float = 0.0
    goals_atrophy: float = 0.0
    stress_source: float = 0.0
    couplings_affected: float = 0.0
    action_type: float = 0.0
    action_coupling: float = 0.0

    def to_array(self) -> np.ndarray:
        """Numeric projection (categorical ``leading_motive`` excluded)."""
        return np.array(
            [
                self.valence,
                self.arousal,
                self.clarity,
                self.stress_level,
                self.formation_rate,
                self.hours_ahead,
                self.valence_mean,
                self.valence_std,
                self.valence_trend,
                self.valence_skew,
                self.active_goals_count,
                self.goals_valence,
                self.goals_intrinsic,
                self.goals_error,
                self.goals_prer11,
                self.goals_ethical,
                self.goals_atrophy,
                self.stress_source,
                self.couplings_affected,
                self.action_type,
                self.action_coupling,
            ],
            dtype=np.float64,
        )


class NeutralForwardModel:
    """Stub predictor: neutral (valence/arousal/clarity) zeros output."""

    def predict(self, features: np.ndarray) -> np.ndarray:
        batch = features.shape[0] if features.ndim >= 1 else 1
        return np.zeros((batch, 3), dtype=np.float64)


class ForwardModelRegistry:
    """Registry shim: wraps ``predict_learn.ForwardModel`` when possible."""

    _instance: Any | None = None

    @classmethod
    def get(cls) -> Any:
        if cls._instance is None:
            try:
                from predict_learn.forward_model import ForwardModel

                cls._instance = ForwardModel()
            except Exception as exc:
                logger.warning(
                    "predict_learn.ForwardModel unavailable (%s); using neutral stub", exc
                )
                cls._instance = NeutralForwardModel()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        cls._instance = None


# ---------------------------------------------------------------------------
# LLM gateway — loud shim (proposer candidate generation)
# ---------------------------------------------------------------------------


class Harness2LLMUnavailable(RuntimeError):
    """Raised when a proposer needs an LLM and no gateway adapter is installed."""


class LLMGateway:
    """Shim for the legacy ``LLMGateway``.

    Proposer-driven harness-edit generation requires a live LLM. The eidos
    gateway (``gateway.llm_gateway.LLMGateway``) is async and session-based;
    wiring it as a sync ``reason()`` provider is a follow-up card. Until then
    this shim raises a clear error instead of fabricating completions.
    """

    def __init__(self, **kwargs: Any) -> None:
        self._kwargs = kwargs

    def reason(self, prompt: str, **kwargs: Any) -> str:
        raise Harness2LLMUnavailable(
            "harness2 proposers need an LLM gateway; install an adapter or run "
            "rollouts against a configured eidos-gateway (follow-up card)"
        )


# ---------------------------------------------------------------------------
# AutonomousCore — lazy DI adapter
# ---------------------------------------------------------------------------


class AutonomousCore:
    """Adapter: legacy constructor kwargs → eidos DI core (lazy).

    The legacy executor built ``AutonomousCore(tick_interval=...,
    enable_action=..., human_in_loop=...)``; the eidos core is assembled by
    the async dependency-injection factory ``autonomy_core.tick.create_core``
    from YAML config. This adapter accepts (and ignores) the legacy kwargs,
    builds the real core lazily on first tick, and proxies
    ``autonomous_tick()`` / attribute access to it. Rollout fast-tick tuning
    is a config concern in eidos (``config/autonomy.yaml``), not a kwarg.
    """

    def __init__(self, **legacy_kwargs: Any) -> None:
        self._legacy_kwargs = legacy_kwargs
        self._core: Any | None = None

    async def _ensure_core(self) -> Any:
        if self._core is None:
            from autonomy_core.tick import create_core

            self._core = await create_core()
        return self._core

    @property
    def core(self) -> Any:
        return self._core

    async def autonomous_tick(self, external_input: dict[str, Any] | None = None) -> Any:
        core = await self._ensure_core()
        return await core.autonomous_tick(external_input)

    async def stop(self) -> None:
        core = self._core
        if core is not None:
            stop = getattr(core, "stop", None)
            if stop is not None:
                try:
                    result = stop()
                    if hasattr(result, "__await__"):
                        await result
                except Exception as exc:  # pragma: no cover - shutdown best-effort
                    logger.warning("core stop failed: %s", exc)

    def __getattr__(self, name: str) -> Any:
        # Proxy agenda / desire_engine / stress_detector / state etc. to the
        # built core (executor's snapshot code uses hasattr guards).
        core = object.__getattribute__(self, "_core")
        if core is not None:
            return getattr(core, name)
        raise AttributeError(
            f"{type(self).__name__} has no attribute {name!r} (core not built yet)"
        )