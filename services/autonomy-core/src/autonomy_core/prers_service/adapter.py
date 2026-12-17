"""PRERS adapter for autonomy-core (Phase 6.11 — 6.11.1..6.11.7).

Thin per-tick facade over the prers-service stack. The adapter holds one
cached assessment profile per tick; every consumer read (stress detector,
voice safety, apperception, social model, reality testing, dream cycle)
resolves against that cache — one assessment per tick, consistent dimension
vectors across all consumers.

``service`` is anything implementing ``assess_agent(agent_id,
system_state, coupling_state)`` returning a ``PRERProfile`` (or a dict
payload with ``to_dict``-compatible shape):

- default: a real :class:`prers_service.dashboard.DashboardService` built
  from :class:`prers_service.config.PRERSConfig` (in-process library mode);
- tests: a real DashboardService on an isolated tmp config;
- deployments: an MCP bridge whose ``assess_agent`` wraps the
  ``run_prers_assessment`` tool (see :class:`PRERSMCPBridge`).

Dimension scores are the canonical ``PRER-1..PRER-11`` ids
(:data:`eidos_shared.types.PRERS_DIMENSIONS`, Decision 1). Item-level
consumer methods return committed item-bank payloads — consumers receive
the sub-batteries they are entitled to, scores come from the tick profile.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

try:  # optional dependency — standalone autonomy-core checkouts may lack prers-service
    from prers_service.config import PRERSConfig
    from prers_service.dashboard import DashboardService
    from prers_service.items import get_item_bank

    _PRERS_AVAILABLE = True
except ImportError:  # pragma: no cover
    _PRERS_AVAILABLE = False

#: Consumer → canonical dimension mapping (PHASE6_KANBAN.md §11, 6.11.4..6.11.7).
CONSUMER_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "apperception": ("PRER-1", "PRER-3", "PRER-4"),
    "reality_testing": ("PRER-1", "PRER-3", "PRER-4", "PRER-5"),
    "social_model": ("PRER-2", "PRER-6"),
    "dream_cycle": ("PRER-7", "PRER-8", "PRER-9", "PRER-10", "PRER-11"),
}

#: 3-channel stress mapping (6.11.2): PRER-5→A_W, PRER-6→A_O, PRER-11→A_A.
STRESS_CHANNEL_DIMENSIONS: dict[str, str] = {
    "A_W": "PRER-5",
    "A_O": "PRER-6",
    "A_A": "PRER-11",
}


def _validate_dimension(dimension: str) -> str:
    if dimension not in PRERS_DIMENSIONS:
        raise ValueError(
            f"unknown dimension {dimension!r}; expected PRER-1..PRER-11"
        )
    return dimension


def _require_prers() -> None:
    if not _PRERS_AVAILABLE:  # pragma: no cover
        raise RuntimeError(
            "prers-service is not importable from this environment; pass an "
            "explicit service/bridge or install prers-service"
        )


class PRERSAdapter:
    """Thin per-tick facade over prers-service (6.11.1).

    The first consumer access lazily triggers one assessment; :meth:`tick`
    refreshes the cached profile explicitly. All ``get_*`` reads within a
    tick resolve from the cache — instrumented services verify exactly one
    assessment per tick however many consumers read.
    """

    def __init__(
        self,
        service: Any = None,
        *,
        agent_id: str = "autonomy_core",
    ) -> None:
        self.agent_id = agent_id
        self._service = service
        self._cache: dict[str, Any] | None = None
        #: Total assessments run through this adapter (cache oracle).
        self.assessments = 0

    # -- tick lifecycle -------------------------------------------------------

    def tick(
        self,
        system_state: dict[str, Any] | None = None,
        coupling_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one assessment and cache it as the tick profile."""
        service = self._service
        if service is None:
            _require_prers()
            service = DashboardService(PRERSConfig())
        profile = service.assess_agent(self.agent_id, system_state, coupling_state)
        self.assessments += 1
        self._cache = (
            profile.to_dict() if hasattr(profile, "to_dict") else dict(profile)
        )
        return self._cache

    def _profile(self) -> dict[str, Any]:
        if self._cache is None:
            self.tick()
        assert self._cache is not None  # tick() always populates the cache
        return self._cache

    def invalidate(self) -> None:
        """Drop the cached profile (next access re-assesses)."""
        self._cache = None

    # -- 6.11.1 scores ----------------------------------------------------------

    def get_dimension_score(self, dimension: str) -> float:
        """Raw 0-1 score for one canonical dimension (tick cache)."""
        _validate_dimension(dimension)
        scores = self._profile()["dimension_scores"]
        return float(scores[dimension]["raw_score"])

    def get_composite_score(self) -> float:
        """Session-derived composite score (0-1)."""
        return float(self._profile()["composite_score"])

    def get_liveness_index(self) -> float:
        """Liveness index from the session result."""
        return float(self._profile()["liveness_index"])

    def get_prers_vector(self) -> dict[str, float]:
        """The consistent per-tick dimension vector (all 11 canonical ids)."""
        scores = self._profile()["dimension_scores"]
        return {
            dim: float(scores[dim]["raw_score"]) for dim in PRERS_DIMENSIONS
        }

    def get_flagged_dimensions(self) -> list[str]:
        """Canonical dimensions the assessment flagged (alerting input, 6.10.5)."""
        scores = self._profile()["dimension_scores"]
        return [
            dim for dim in PRERS_DIMENSIONS if scores[dim].get("flagged")
        ]

    # -- 6.11.2 stress profile ----------------------------------------------------

    def get_stress_profile(self) -> dict[str, float]:
        """3-channel stress dict: ``{"A_W": PRER-5, "A_O": PRER-6, "A_A": PRER-11}``."""
        vector = self.get_prers_vector()
        return {
            channel: vector[dim]
            for channel, dim in STRESS_CHANNEL_DIMENSIONS.items()
        }

    # -- 6.11.3 voice attribution ----------------------------------------------------

    def get_voice_prers_profile(self, voice_id: str) -> dict[str, Any]:
        """PRERS vector attributed to one voice (VoiceSafetyMonitor lucidity)."""
        profile = self._profile()
        return {
            "voice_id": voice_id,
            "agent_id": profile["agent_id"],
            "prers": self.get_prers_vector(),
        }

    # -- 6.11.4..6.11.7 consumer item sets --------------------------------------------

    def _items_for(self, consumer: str) -> list[dict[str, Any]]:
        _require_prers()
        dims = set(CONSUMER_DIMENSIONS[consumer])
        return [
            item.to_dict()
            for item in get_item_bank()
            if str(item.dimension) in dims
        ]

    def get_apperception_prers_items(self) -> list[dict[str, Any]]:
        """PRER-1/3/4 bank items for Kantian synthesis (6.11.4)."""
        return self._items_for("apperception")

    def get_reality_testing_prers_items(self) -> list[dict[str, Any]]:
        """PRER-1/3/4/5 bank items for reality testing (6.11.5)."""
        return self._items_for("reality_testing")

    def get_social_model_prers_items(self) -> list[dict[str, Any]]:
        """PRER-2/6 bank items for the social model (6.11.6)."""
        return self._items_for("social_model")

    def get_dream_cycle_prers_items(self) -> list[dict[str, Any]]:
        """PRER-7..11 bank items for the dream cycle (6.11.7)."""
        return self._items_for("dream_cycle")


class PRERSMCPBridge:
    """``assess_agent`` bridge over an MCP tool invoker (6.10.2).

    ``invoker(tool_name, arguments) -> dict`` is a synchronous callable that
    routes to the prers-service MCP — the Hermes Agent tool system in
    production, or a FastMCP client (``call_tool`` wrapped with
    ``asyncio.run``) in tests. :meth:`assess_agent` calls the
    ``run_prers_assessment`` tool and tags the returned payload with
    ``assessment_source="mcp"`` so consumers can tell the assessment
    travelled the MCP path.
    """

    def __init__(
        self, invoker: Callable[[str, dict], dict], *, agent_id: str = "autonomy_core"
    ) -> None:
        self._invoker = invoker
        self.agent_id = agent_id

    def assess_agent(
        self,
        agent_id: str,
        system_state: dict[str, Any] | None = None,
        coupling_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Assess through the ``run_prers_assessment`` MCP tool."""
        payload = self._invoker(
            "run_prers_assessment",
            {
                "agent_id": agent_id,
                "system_state": system_state,
                "coupling_state": coupling_state,
            },
        )
        if not isinstance(payload, dict):
            raise RuntimeError(
                "run_prers_assessment returned a non-dict payload: "
                f"{type(payload).__name__}"
            )
        if "error" in payload:
            raise RuntimeError(f"run_prers_assessment failed: {payload['error']}")
        payload["assessment_source"] = "mcp"
        return payload
