#!/usr/bin/env python3
"""
Coupling Factory — typed coupling creation (Phase 4.13).

PHASE4_KANBAN.md §4.13.5: creates typed couplings (``tool``, ``social``,
``identity``, ``epistemic``) with default configs from
``config/thresholds.yaml`` (``coupling_types`` section — G1 §1 single
source). Per-kind defaults fall back to built-in mirrors of the YAML when
no config is available (standalone checkouts, unit fixtures), so
``CouplingFactory()`` always works.

Typed coupling taxonomy (Phase 4.13):

    ===========  =========  ==========================================
    kind         channel    axis
    ===========  =========  ==========================================
    tool         A_W        A↔W — tool use / world interaction
    social       A_O        A↔O — social grounding / intent
    identity     A_A        A↔A — self-model / identity continuity
    epistemic    A_W        world-model refinement (information gain)
    ===========  =========  ==========================================

``priority`` is a sort key where LOWER is more important, mirroring the
3-channel stress priority A_A > A_W > A_O (Phase 4.6): identity (0) first,
then tool (1), social (2), epistemic (3).

Epistemic couplings share the A_W stress channel: the 3-channel model
(A_W/A_O/A_A, G1 §5) has no dedicated epistemic channel, and epistemic
failure surfaces as world-model prediction error.

This factory is intentionally *creation-only* — it does not execute
anything. Execution routing belongs to EffectGateway (Phase 4.9, G1 §2);
the legacy coupling-architecture factory's tool-execution half was NOT
ported (Sheckley-2: one specialized function per module).
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

logger = logging.getLogger(__name__)

# Valid stress channels (Phase 4.6 3-channel model, G1 §5).
VALID_CHANNELS: tuple[str, ...] = ("A_W", "A_O", "A_A")


class CouplingKind(StrEnum):
    """Typed coupling taxonomy (Phase 4.13)."""

    TOOL = "tool"
    SOCIAL = "social"
    IDENTITY = "identity"
    EPISTEMIC = "epistemic"


@dataclass(frozen=True)
class CouplingTypeConfig:
    """Resolved per-kind default configuration for a coupling type."""

    kind: str
    channel: str
    precision: float
    entropy_baseline: float
    priority: int
    description: str
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "channel": self.channel,
            "precision": self.precision,
            "entropy_baseline": self.entropy_baseline,
            "priority": self.priority,
            "description": self.description,
        }
        data.update(self.extra)
        return data


@dataclass
class Coupling:
    """A created coupling instance.

    Attributes:
        coupling_id: Unique identifier (explicit or factory-generated).
        kind: One of :class:`CouplingKind` values.
        channel: Stress channel the coupling feeds (A_W / A_O / A_A).
        precision: Active-inference precision weight (higher = trust
            prediction errors more). From ``coupling_types`` config.
        entropy_baseline: Entropy baseline for free-energy computation.
        priority: Sort key, LOWER is more important (identity 0 first).
        description: Human-readable purpose of the coupling.
        created_at: Unix timestamp from the factory clock.
        metadata: Free-form extra payload (e.g. factory provenance).
    """

    coupling_id: str
    kind: str
    channel: str
    precision: float
    entropy_baseline: float
    priority: int
    description: str
    created_at: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "coupling_id": self.coupling_id,
            "kind": self.kind,
            "channel": self.channel,
            "precision": self.precision,
            "entropy_baseline": self.entropy_baseline,
            "priority": self.priority,
            "description": self.description,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }


# Built-in mirrors of config/thresholds.yaml ``coupling_types`` — used only
# when no config can be loaded (standalone checkouts / no-arg fixtures).
# The YAML section remains the single source of truth (G1 §1).
DEFAULT_TYPE_CONFIGS: dict[str, dict[str, Any]] = {
    "tool": {
        "channel": "A_W",
        "precision": 1.0,
        "entropy_baseline": 0.5,
        "priority": 1,
        "description": "A<->W coupling: tool use and world interaction",
    },
    "social": {
        "channel": "A_O",
        "precision": 2.0,
        "entropy_baseline": 0.3,
        "priority": 2,
        "description": "A<->O coupling: social grounding and intent",
    },
    "identity": {
        "channel": "A_A",
        "precision": 1.2,
        "entropy_baseline": 0.6,
        "priority": 0,
        "description": "A<->A coupling: self-model and identity continuity",
    },
    "epistemic": {
        "channel": "A_W",
        "precision": 0.5,
        "entropy_baseline": 0.7,
        "priority": 3,
        "description": "Epistemic coupling: information gain and model refinement",
    },
}

_KNOWN_KEYS = ("channel", "precision", "entropy_baseline", "priority", "description")


def _normalize_kind(kind: Any) -> str:
    """Coerce a coupling kind (enum or str) to its canonical lowercase value."""
    if isinstance(kind, CouplingKind):
        return kind.value
    if isinstance(kind, str):
        normalized = kind.strip().lower()
        if normalized in DEFAULT_TYPE_CONFIGS:
            return normalized
    raise ValueError(
        f"Unknown coupling kind: {kind!r}. Supported kinds: "
        f"{sorted(DEFAULT_TYPE_CONFIGS)}"
    )


def _coerce_float(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric, got {value!r}") from exc
    return result


class CouplingFactory:
    """Creates typed couplings with per-kind default configs.

    Args:
        config: ``AutonomyConfig`` (or any object exposing
            ``load_thresholds()`` / a ``coupling_types`` mapping, or a raw
            dict of thresholds sections). ``None`` → try ``AutonomyConfig()``
            lazily, then fall back to built-in default mirrors.
        clock: Callable returning the current unix timestamp (injectable for
            deterministic tests). Defaults to ``time.time``.
        id_factory: Callable mapping kind → coupling id (injectable for
            deterministic tests). Defaults to ``"<kind>-<uuid4 hex[:8]>"``.
    """

    def __init__(
        self,
        config: Any | None = None,
        *,
        clock: Callable[[], float] | None = None,
        id_factory: Callable[[str], str] | None = None,
    ) -> None:
        self.config = config
        self._clock = clock or time.time
        self._id_factory = id_factory
        # PRERS producer state (t_42ee6cb3): created-coupling registry and
        # the composition viability counters for primitive_composition.
        self._created: deque[Coupling] = deque(maxlen=200)
        self._composition_attempts = 0
        self._composition_viable = 0

    # ------------------------------------------------------------------
    # Config resolution
    # ------------------------------------------------------------------

    def _type_section(self) -> dict[str, Any]:
        """Return the ``coupling_types`` section from config (best effort)."""
        cfg = self.config
        if cfg is None:
            try:
                from autonomy_core.config import AutonomyConfig

                cfg = AutonomyConfig()
            except Exception as exc:  # pragma: no cover - standalone fallback
                logger.debug("CouplingFactory: no config available (%s); "
                             "using built-in defaults", exc)
                cfg = None
        if cfg is None:
            return {}
        if isinstance(cfg, dict):
            section = cfg.get("coupling_types")
            return section if isinstance(section, dict) else {}
        loader = getattr(cfg, "load_thresholds", None)
        if callable(loader):
            try:
                section = (loader() or {}).get("coupling_types")
                return section if isinstance(section, dict) else {}
            except Exception as exc:  # pragma: no cover - fail-soft
                logger.debug("CouplingFactory: load_thresholds failed (%s)", exc)
                return {}
        section = getattr(cfg, "coupling_types", None)
        if isinstance(section, dict):
            return section
        return {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def supported_kinds(self) -> tuple[str, ...]:
        """All coupling kinds the factory can create."""
        return tuple(DEFAULT_TYPE_CONFIGS)

    def default_config(self, kind: Any) -> CouplingTypeConfig:
        """Resolve the default config for ``kind``.

        Config values (thresholds.yaml ``coupling_types``) override built-in
        mirrors per key; unknown extra keys are preserved in ``extra``.
        Raises ``ValueError`` for unknown kinds.
        """
        canonical = _normalize_kind(kind)
        merged: dict[str, Any] = dict(DEFAULT_TYPE_CONFIGS[canonical])
        section = self._type_section()
        overrides = section.get(canonical)
        if isinstance(overrides, dict):
            for key, value in overrides.items():
                merged[key] = value
        extra = {k: v for k, v in merged.items() if k not in _KNOWN_KEYS}
        return CouplingTypeConfig(
            kind=canonical,
            channel=str(merged["channel"]),
            precision=_coerce_float(merged["precision"], f"{canonical}.precision"),
            entropy_baseline=_coerce_float(
                merged["entropy_baseline"], f"{canonical}.entropy_baseline"
            ),
            priority=int(merged["priority"]),
            description=str(merged["description"]),
            extra=extra,
        )

    def create(
        self,
        kind: Any,
        coupling_id: str | None = None,
        *,
        channel: str | None = None,
        precision: float | None = None,
        entropy_baseline: float | None = None,
        priority: int | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Coupling:
        """Create a typed coupling instance.

        Per-call overrides win over the resolved default config. ``channel``
        must be a valid stress channel (A_W / A_O / A_A). Unknown kinds raise
        ``ValueError`` (no silent fallback — Sheckley-1).
        """
        canonical = _normalize_kind(kind)
        defaults = self.default_config(canonical)

        resolved_channel = channel if channel is not None else defaults.channel
        if resolved_channel not in VALID_CHANNELS:
            raise ValueError(
                f"Invalid stress channel {resolved_channel!r} for coupling "
                f"{canonical!r}. Valid channels: {list(VALID_CHANNELS)}"
            )

        resolved_precision = (
            _coerce_float(precision, f"{canonical}.precision")
            if precision is not None
            else defaults.precision
        )
        resolved_entropy = (
            _coerce_float(entropy_baseline, f"{canonical}.entropy_baseline")
            if entropy_baseline is not None
            else defaults.entropy_baseline
        )
        resolved_priority = (
            int(priority) if priority is not None else defaults.priority
        )
        resolved_description = (
            description if description is not None else defaults.description
        )

        if coupling_id is None:
            coupling_id = self._generate_id(canonical)
        else:
            coupling_id = str(coupling_id)
            if not coupling_id:
                raise ValueError("coupling_id must be a non-empty string")

        coupling = Coupling(
            coupling_id=coupling_id,
            kind=canonical,
            channel=resolved_channel,
            precision=resolved_precision,
            entropy_baseline=resolved_entropy,
            priority=resolved_priority,
            description=resolved_description,
            created_at=float(self._clock()),
            metadata={
                "factory": "autonomy_core.coupling_factory",
                **defaults.extra,
                **(metadata or {}),
            },
        )
        # PRERS producer input (t_42ee6cb3): registry of created couplings.
        self._created.append(coupling)
        return coupling

    def create_tool(self, coupling_id: str | None = None, **overrides: Any) -> Coupling:
        """Create a ``tool`` coupling (A↔W)."""
        return self.create(CouplingKind.TOOL, coupling_id, **overrides)

    def create_social(self, coupling_id: str | None = None, **overrides: Any) -> Coupling:
        """Create a ``social`` coupling (A↔O)."""
        return self.create(CouplingKind.SOCIAL, coupling_id, **overrides)

    def create_identity(self, coupling_id: str | None = None, **overrides: Any) -> Coupling:
        """Create an ``identity`` coupling (A↔A)."""
        return self.create(CouplingKind.IDENTITY, coupling_id, **overrides)

    def create_epistemic(self, coupling_id: str | None = None, **overrides: Any) -> Coupling:
        """Create an ``epistemic`` coupling (information gain)."""
        return self.create(CouplingKind.EPISTEMIC, coupling_id, **overrides)

    def get_priority_order(self) -> list[str]:
        """Kinds sorted by importance (lower priority value first).

        Mirrors the 3-channel stress priority A_A > A_W > A_O:
        identity → tool → social → epistemic (per thresholds.yaml defaults).
        """
        orders = {
            kind: self.default_config(kind).priority for kind in DEFAULT_TYPE_CONFIGS
        }
        return sorted(orders, key=lambda k: (orders[k], k))

    # ------------------------------------------------------------------
    # PRERS primitive composition (t_42ee6cb3, P2)
    # ------------------------------------------------------------------

    def compose(
        self,
        coupling_a: Coupling | str,
        coupling_b: Coupling | str,
    ) -> Coupling:
        """Compose two primitive couplings into a validated composite (PRER7_01).

        The composite merges the primitives' configs — channel and kind from
        the first primitive, precision averaged, entropy baseline raised to
        the max, priority lowered to the min — and is validated against the
        factory's domains (valid channel, finite positive precision, entropy
        in [0, 1]). The validation outcome feeds :meth:`prers_metrics`; the
        composite is NOT added to the created registry (it is a viability
        experiment, not a formation).

        Args:
            coupling_a: First primitive — a :class:`Coupling` or an id
                present in the created registry.
            coupling_b: Second primitive, same accepted forms.

        Returns:
            The composite :class:`Coupling`; ``metadata["composition_viable"]``
            carries the validation outcome.

        Raises:
            KeyError: when an id is not in the created registry.
            ValueError: when both primitives are the same coupling.
        """
        first = self._resolve_for_composition(coupling_a)
        second = self._resolve_for_composition(coupling_b)
        if first.coupling_id == second.coupling_id:
            raise ValueError(
                f"cannot compose a coupling with itself: {first.coupling_id!r}"
            )
        merged = Coupling(
            coupling_id=self._generate_id("composite"),
            kind=first.kind,
            channel=first.channel,
            precision=(first.precision + second.precision) / 2.0,
            entropy_baseline=max(first.entropy_baseline, second.entropy_baseline),
            priority=min(first.priority, second.priority),
            description=f"composite of {first.coupling_id} + {second.coupling_id}",
            created_at=float(self._clock()),
            metadata={
                "factory": "autonomy_core.coupling_factory",
                "composed_of": [first.coupling_id, second.coupling_id],
                "composition": True,
            },
        )
        viable = (
            merged.channel in VALID_CHANNELS
            and math.isfinite(merged.precision)
            and merged.precision > 0.0
            and 0.0 <= merged.entropy_baseline <= 1.0
        )
        merged.metadata["composition_viable"] = viable
        self._composition_attempts += 1
        if viable:
            self._composition_viable += 1
        return merged

    def _resolve_for_composition(self, ref: Coupling | str) -> Coupling:
        """Resolve a composition argument to a :class:`Coupling`."""
        if isinstance(ref, Coupling):
            return ref
        for coupling in self._created:
            if coupling.coupling_id == ref:
                return coupling
        raise KeyError(f"coupling {ref!r} not in the created registry")

    def prers_metrics(self) -> dict[str, dict[str, float] | None]:
        """PRERS item-bank metrics from the coupling factory (t_42ee6cb3, P2).

        ``primitive_composition`` (PRER7_01): viability rate of composed
        primitive couplings. None until at least one composition attempt —
        note the production tick does not wire a factory yet
        (``core.coupling_factory`` is ``None``), so the producer stays
        absent rather than fabricated until that wiring lands.
        """
        if self._composition_attempts == 0:
            return {"primitive_composition": None}
        return {
            "primitive_composition": {
                "viability_rate": self._composition_viable
                / self._composition_attempts
            }
        }

    def _generate_id(self, kind: str) -> str:
        if self._id_factory is not None:
            return str(self._id_factory(kind))
        return f"{kind}-{uuid.uuid4().hex[:8]}"


def create_coupling_factory(
    config: Any | None = None, **kwargs: Any
) -> CouplingFactory:
    """Convenience constructor matching repo factory-function convention."""
    return CouplingFactory(config, **kwargs)
