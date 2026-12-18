"""
SelfEfficacyTracker — Bandura self-efficacy model (Phase 4.12).

Implements Albert Bandura's self-efficacy theory: the belief in one's
capability to execute the behaviors necessary to produce specific
attainment accomplishments. Four efficacy sources, in Bandura's canonical
potency order (most → least potent):

1. **Mastery experiences** (performance accomplishment) — the most potent
   source; direct success/failure history per domain (tool, intent, ...).
2. **Vicarious experiences** (modeling) — observing similar others succeed;
   credibility-scaled (modeling efficacy depends on perceived model
   similarity/credibility).
3. **Verbal persuasion** (social persuasion) — credible encouragement/
   dis encouragement; credibility-scaled like vicarious experience.
4. **Physiological and affective states** — arousal/stress interpreted as
   facilitative or debilitative; modeled here as a global (not per-domain)
   contribution: high arousal or stress lowers the physiological efficacy
   contribution.

Each source is tracked as a credibility/alpha-weighted exponentially
moving average seeded at a neutral prior (``DEFAULT_EFFICACY_PRIOR`` = 0.5,
so a fresh tracker neither blocks nor boosts anything). The per-domain
efficacy belief is the weighted blend

    belief = Σ_k weight_k * source_k

with :data:`DEFAULT_SOURCE_WEIGHTS` encoding Bandura's potency ordering
(mastery 0.45 > vicarious 0.25 > verbal 0.15 ≈ physiological 0.15).

Consumers:

* **RealityTest factor 7** (Phase 4.5, 4.12.5): ``RealityTest`` calls
  ``get_mastery(tool_name)`` and requires mastery ≥ ``self_efficacy_threshold``
  (default 0.3) before an action is viable. This tracker is a drop-in for the
  interim mock contract (``get_mastery(domain) -> float``).
* **CouplingStressDetector A_A channel** (4.12.5): low mastery = higher
  identity stress via :meth:`SelfEfficacyTracker.get_stress_level`.
* **StateVector** (G1 §4): :meth:`sync_to_state_vector` writes
  ``self_efficacy_scores`` (autonomy-core owns the field; readers get
  read-only copies).
* **G1 §7 Atomic Snapshot**: :meth:`save_state` / :meth:`load_state` persist
  the ``self_efficacy`` section (``mastery_scores`` mapping) of the shared
  ``~/.config/eidos/reality_grounding/snapshot_<session_id>.json`` file
  (temp file → ``os.replace``; foreign sections preserved).
* **MasteryAdapter** (Epic 7.9): ``autonomy_core.mastery_adapter`` is a thin
  adapter that lets goal-evaluations / LearnStep feed this tracker through a
  MasteryDetector-style surface. The adapter owns NO efficacy state — this
  tracker remains the single source of truth.

Decay (Epic 7.9.2): stale efficacy beliefs decay toward the neutral prior
with a configurable exponential half-life (:meth:`apply_decay`,
``decay_half_life`` / ``thresholds.yaml`` ``self_efficacy.
decay_half_life_seconds``). Decay is pull-to-prior: beliefs updated recently
barely move, while stale coupling/domain beliefs converge to neutral so they
modulate future goal generation toward neutral instead of stale extremes.
Decay is disabled by default (``None``) and only ever runs when
:meth:`apply_decay` is called explicitly (the Phase 4 GOAL step calls it via
the mastery adapter when one is wired).

Config hook (Phase 4.1 — thresholds.yaml, fail-soft): an optional
``self_efficacy`` section may override ``alpha``, ``prior``,
``source_weights`` and ``decay_half_life_seconds``; missing/invalid values
fall back per-key with a warning in :attr:`config_warnings`.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: Default snapshot directory (G1 §7 Atomic Snapshot Strategy).
DEFAULT_SNAPSHOT_DIR = Path.home() / ".config" / "eidos" / "reality_grounding"

#: Schema version of the ``self_efficacy`` snapshot section.
SNAPSHOT_VERSION = 1

#: Domain bucket used when no domain is given (``update_mastery(...)`` etc.).
GENERAL_DOMAIN = "general"

#: Default efficacy belief for unobserved sources/domains — neutral so a
#: fresh tracker neither blocks (RealityTest threshold 0.3) nor boosts.
DEFAULT_EFFICACY_PRIOR = 0.5

#: Default EWMA smoothing factor (repo convention, mirrors 4.2/4.3).
DEFAULT_ALPHA = 0.1

#: Bandura source weights (potency ordering: mastery > vicarious > verbal >
#: physiological). Must sum to a positive value; 1.0 by default.
DEFAULT_SOURCE_WEIGHTS: dict[str, float] = {
    "mastery": 0.45,
    "vicarious": 0.25,
    "verbal": 0.15,
    "physiological": 0.15,
}

#: Mastery level below which the A_A stress channel starts ramping
#: (mirrors the RealityTest factor-7 default threshold; overridable via
#: ``stress_detector.yaml`` ``self_efficacy.mastery_threshold``).
DEFAULT_MASTERY_THRESHOLD = 0.3

#: Default exponential-decay half-life for stale efficacy beliefs
#: (Epic 7.9.2), in seconds. ``None`` disables decay: beliefs then persist
#: until superseded by new evidence. Overridable via ``thresholds.yaml``
#: ``self_efficacy.decay_half_life_seconds`` and the ``decay_half_life``
#: constructor argument. Decay is pull-to-prior (see :meth:`apply_decay`).
DEFAULT_DECAY_HALF_LIFE_SECONDS: float | None = None


def _clamp01(value: float) -> float:
    """Clamp ``value`` into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


def _default_snapshot_dir() -> Path:
    """Resolve the G1 §7 snapshot directory at call time (HOME-aware)."""
    return Path.home() / ".config" / "eidos" / "reality_grounding"


# ============================================================================
# DOMAIN EFFICACY STATE
# ============================================================================


@dataclass
class DomainEfficacy:
    """Per-domain Bandura efficacy state (tool name, intent, ...).

    Attributes:
        domain: Domain key (e.g. ``"terminal"``, ``"general"``).
        mastery_ewma: EWMA of mastery-experience outcomes in [0, 1].
        vicarious_ewma: Credibility-weighted EWMA of observed successes.
        verbal_ewma: Credibility-weighted EWMA of persuasion signals.
        mastery_count / vicarious_count / verbal_count: sample counts.
        last_updated: UTC epoch seconds of the most recent update (or None).
    """

    domain: str
    mastery_ewma: float = DEFAULT_EFFICACY_PRIOR
    vicarious_ewma: float = DEFAULT_EFFICACY_PRIOR
    verbal_ewma: float = DEFAULT_EFFICACY_PRIOR
    mastery_count: int = 0
    vicarious_count: int = 0
    verbal_count: int = 0
    last_updated: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "mastery_ewma": self.mastery_ewma,
            "vicarious_ewma": self.vicarious_ewma,
            "verbal_ewma": self.verbal_ewma,
            "mastery_count": self.mastery_count,
            "vicarious_count": self.vicarious_count,
            "verbal_count": self.verbal_count,
            "last_updated": self.last_updated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DomainEfficacy:
        """Rebuild from a snapshot dict.

        Raises:
            ValueError: If the payload is structurally invalid.
        """
        domain = data.get("domain")
        if not isinstance(domain, str) or not domain:
            raise ValueError("domain must be a non-empty string")
        restored = cls(domain=domain)
        for attr in ("mastery_ewma", "vicarious_ewma", "verbal_ewma"):
            value = data.get(attr, DEFAULT_EFFICACY_PRIOR)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(f"{attr} must be numeric for domain {domain!r}")
            if not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"{attr} out of range [0, 1] for domain {domain!r}")
            setattr(restored, attr, float(value))
        for attr in ("mastery_count", "vicarious_count", "verbal_count"):
            value = data.get(attr, 0)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{attr} must be a non-negative int for domain {domain!r}")
            setattr(restored, attr, value)
        last_updated = data.get("last_updated")
        if last_updated is not None and not isinstance(last_updated, (int, float)):
            raise ValueError(f"last_updated must be numeric or None for domain {domain!r}")
        restored.last_updated = (
            float(last_updated) if last_updated is not None else None
        )
        return restored


# ============================================================================
# SELF-EFFICACY TRACKER
# ============================================================================


class SelfEfficacyTracker:
    """Bandura self-efficacy tracker with four efficacy sources (4.12.3/4.12.4).

    Args:
        alpha: EWMA smoothing factor in (0, 1] (default 0.1).
        prior: Neutral efficacy prior for unobserved sources/domains,
            in [0, 1] (default 0.5).
        source_weights: Optional overrides for :data:`DEFAULT_SOURCE_WEIGHTS`
            (each weight must be in [0, 1]; the sum must be positive).
        state_dir: Snapshot directory (default ``~/.config/eidos/
            reality_grounding`` per G1 §7).
        session_id: Session identifier used in the snapshot file name.
        config: Optional :class:`~autonomy_core.config.AutonomyConfig`; an
            optional ``self_efficacy`` section of ``thresholds.yaml``
            overrides ``alpha`` / ``prior`` / ``source_weights`` /
            ``decay_half_life_seconds`` (fail-soft: missing/invalid →
            defaults + ``config_warnings``).
        decay_half_life: Exponential-decay half-life in seconds (Epic
            7.9.2); ``None`` disables decay. Stale beliefs decay toward
            :attr:`prior` when :meth:`apply_decay` is called. Must be a
            positive finite number when set.
    """

    def __init__(
        self,
        alpha: float = DEFAULT_ALPHA,
        prior: float = DEFAULT_EFFICACY_PRIOR,
        source_weights: Mapping[str, float] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
        session_id: str | None = None,
        config: Any | None = None,
        decay_half_life: float | None = DEFAULT_DECAY_HALF_LIFE_SECONDS,
    ) -> None:
        if not isinstance(alpha, (int, float)) or isinstance(alpha, bool):
            raise ValueError(f"alpha must be numeric, got {alpha!r}")
        if not 0.0 < float(alpha) <= 1.0:
            raise ValueError(f"alpha must be within (0, 1], got {alpha!r}")
        self.alpha: float = float(alpha)

        if not isinstance(prior, (int, float)) or isinstance(prior, bool):
            raise ValueError(f"prior must be numeric, got {prior!r}")
        if not 0.0 <= float(prior) <= 1.0:
            raise ValueError(f"prior must be within [0, 1], got {prior!r}")
        self.prior: float = float(prior)

        self.source_weights: dict[str, float] = dict(DEFAULT_SOURCE_WEIGHTS)
        if source_weights:
            if not isinstance(source_weights, Mapping):
                raise ValueError("source_weights must be a mapping")
            for key, value in source_weights.items():
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f"source weight {key!r} must be numeric, got {value!r}")
                if not 0.0 <= float(value) <= 1.0:
                    raise ValueError(
                        f"source weight {key!r} out of range [0, 1]: {value!r}"
                    )
            self.source_weights.update({k: float(v) for k, v in source_weights.items()})
        if sum(self.source_weights.values()) <= 0.0:
            raise ValueError("source_weights must sum to a positive value")

        # Epic 7.9.2: exponential decay of stale beliefs (config may override).
        if decay_half_life is not None:
            if (
                not isinstance(decay_half_life, (int, float))
                or isinstance(decay_half_life, bool)
                or not math.isfinite(float(decay_half_life))
                or float(decay_half_life) <= 0.0
            ):
                raise ValueError(
                    f"decay_half_life must be a positive finite number or None, "
                    f"got {decay_half_life!r}"
                )
        self.decay_half_life: float | None = (
            float(decay_half_life) if decay_half_life is not None else None
        )

        self._state_dir = (
            Path(state_dir) if state_dir is not None else _default_snapshot_dir()
        )
        self.session_id = session_id or "default"

        #: Per-domain efficacy states (updated by the update_* methods).
        self.domains: dict[str, DomainEfficacy] = {}

        # Physiological/affective state is global (Bandura: interpretation of
        # arousal is not domain-specific). Unobserved → neutral prior.
        self.physio_ewma: float = self.prior
        self.physio_count: int = 0
        #: Epoch seconds of the most recent physiological update (decay clock,
        #: Epic 7.9.2); None while unobserved.
        self.physio_last_updated: float | None = None

        #: Warnings accumulated while applying config overrides (fail-soft).
        self.config_warnings: list[str] = []
        self._load_error: str | None = None

        # Hindsight payload stashed by save_state() (Hermes tool system
        # consumes it via hindsight_retain — same pattern as 4.2/4.3).
        self._hindsight_content: str | None = None
        self._hindsight_tags: list[str] = []
        self._hindsight_context: str | None = None

        self._apply_config_overrides(config)

    # ------------------------------------------------------------------
    # Config integration (Phase 4.1 — thresholds.yaml hook, fail-soft)
    # ------------------------------------------------------------------

    def _apply_config_overrides(self, config: Any | None) -> None:
        """Apply optional ``self_efficacy`` thresholds section, fail-soft."""
        if config is None:
            return
        try:
            thresholds = config.load_thresholds()
        except Exception:  # fail-soft by design
            self.config_warnings.append("thresholds load failed; using defaults")
            return
        section = (thresholds or {}).get("self_efficacy") or {}
        if not isinstance(section, Mapping):
            self.config_warnings.append("self_efficacy section invalid; using defaults")
            return

        alpha = section.get("alpha")
        if alpha is not None:
            if (
                isinstance(alpha, (int, float))
                and not isinstance(alpha, bool)
                and 0.0 < float(alpha) <= 1.0
            ):
                self.alpha = float(alpha)
            else:
                self.config_warnings.append("self_efficacy.alpha invalid; using default")

        prior = section.get("prior")
        if prior is not None:
            if (
                isinstance(prior, (int, float))
                and not isinstance(prior, bool)
                and 0.0 <= float(prior) <= 1.0
            ):
                self.prior = float(prior)
                # Re-seed unobserved physiological state from the new prior.
                if self.physio_count == 0:
                    self.physio_ewma = self.prior
            else:
                self.config_warnings.append("self_efficacy.prior invalid; using default")

        weights = section.get("source_weights")
        if weights is not None:
            if isinstance(weights, Mapping) and weights:
                try:
                    candidate = dict(self.source_weights)
                    for key, value in weights.items():
                        if (
                            not isinstance(value, (int, float))
                            or isinstance(value, bool)
                            or not 0.0 <= float(value) <= 1.0
                        ):
                            raise ValueError(f"invalid weight {key!r}: {value!r}")
                        candidate[str(key)] = float(value)
                    if sum(candidate.values()) <= 0.0:
                        raise ValueError("weights sum to zero")
                    self.source_weights = candidate
                except (TypeError, ValueError) as exc:
                    self.config_warnings.append(
                        f"self_efficacy.source_weights invalid; using defaults ({exc})"
                    )
            else:
                self.config_warnings.append(
                    "self_efficacy.source_weights invalid; using defaults"
                )

        # Epic 7.9.2: decay half-life (explicit null disables decay).
        if "decay_half_life_seconds" in section:
            half_life = section["decay_half_life_seconds"]
            if half_life is None:
                self.decay_half_life = None
            elif (
                isinstance(half_life, (int, float))
                and not isinstance(half_life, bool)
                and math.isfinite(float(half_life))
                and float(half_life) > 0.0
            ):
                self.decay_half_life = float(half_life)
            else:
                self.config_warnings.append(
                    "self_efficacy.decay_half_life_seconds invalid; using default"
                )

    # ------------------------------------------------------------------
    # Outcome normalization
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_outcome(value: Any) -> float:
        """Normalize a success payload to a float in [0, 1].

        Accepts bool (True/False) and numeric partial outcomes in [0, 1]
        (out-of-range numerics are clamped). Raises:
            ValueError: For unrecognized outcome types.
        """
        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if isinstance(value, (int, float)):
            return _clamp01(float(value))
        raise ValueError(f"unrecognized outcome type: {type(value).__name__}")

    @staticmethod
    def _validate_credibility(credibility: Any) -> float:
        """Validate a model/source credibility multiplier in [0, 1]."""
        if not isinstance(credibility, (int, float)) or isinstance(credibility, bool):
            raise ValueError(f"credibility must be numeric, got {credibility!r}")
        if not 0.0 <= float(credibility) <= 1.0:
            raise ValueError(f"credibility out of range [0, 1]: {credibility!r}")
        return float(credibility)

    def _get_or_create_domain(self, domain: str | None) -> DomainEfficacy:
        key = domain if domain else GENERAL_DOMAIN
        if key not in self.domains:
            self.domains[key] = DomainEfficacy(domain=key)
        return self.domains[key]

    # ------------------------------------------------------------------
    # Efficacy source updates (4.12.3 / 4.12.4)
    # ------------------------------------------------------------------

    def update_mastery(
        self, success: bool | int | float, domain: str | None = None
    ) -> float:
        """Record a mastery experience (Bandura's most potent source).

        Args:
            success: ``True``/``False`` for a binary outcome, or a numeric
                partial outcome in [0, 1] (clamped).
            domain: Domain key (tool/intent/...); None →
                :data:`GENERAL_DOMAIN`.

        Returns:
            The updated efficacy belief for the domain.

        Raises:
            ValueError: For unrecognized outcome types.
        """
        value = self._normalize_outcome(success)
        entry = self._get_or_create_domain(domain)
        entry.mastery_ewma += self.alpha * (value - entry.mastery_ewma)
        entry.mastery_count += 1
        entry.last_updated = time.time()
        return self.get_mastery(entry.domain)

    def update_vicarious(
        self,
        observed_success: bool | int | float,
        domain: str | None = None,
        credibility: float = 1.0,
    ) -> float:
        """Record a vicarious experience (modeling) observation.

        The EWMA step is scaled by ``credibility`` (Bandura: modeling effects
        depend on perceived model similarity/credibility; a non-credible
        model barely moves the belief).

        Args:
            observed_success: Outcome observed in the model (bool or numeric
                partial outcome in [0, 1]).
            domain: Domain key; None → :data:`GENERAL_DOMAIN`.
            credibility: Model credibility multiplier in [0, 1].

        Returns:
            The updated efficacy belief for the domain.

        Raises:
            ValueError: For unrecognized outcome types or bad credibility.
        """
        value = self._normalize_outcome(observed_success)
        credibility = self._validate_credibility(credibility)
        entry = self._get_or_create_domain(domain)
        entry.vicarious_ewma += self.alpha * credibility * (value - entry.vicarious_ewma)
        entry.vicarious_count += 1
        entry.last_updated = time.time()
        return self.get_mastery(entry.domain)

    def update_verbal_persuasion(
        self,
        persuasion: bool | int | float,
        domain: str | None = None,
        credibility: float = 1.0,
    ) -> float:
        """Record a verbal persuasion signal (social persuasion source).

        Args:
            persuasion: Persuasion signal — ``True`` (encouraging),
                ``False`` (discouraging), or a numeric valence in [0, 1].
            domain: Domain key; None → :data:`GENERAL_DOMAIN`.
            credibility: Source credibility multiplier in [0, 1] (Bandura:
                persuasion from credible/expert sources is more effective).

        Returns:
            The updated efficacy belief for the domain.

        Raises:
            ValueError: For unrecognized signal types or bad credibility.
        """
        value = self._normalize_outcome(persuasion)
        credibility = self._validate_credibility(credibility)
        entry = self._get_or_create_domain(domain)
        entry.verbal_ewma += self.alpha * credibility * (value - entry.verbal_ewma)
        entry.verbal_count += 1
        entry.last_updated = time.time()
        return self.get_mastery(entry.domain)

    def update_physiological(
        self,
        state: Any | None = None,
        *,
        arousal: float | None = None,
        stress: float | None = None,
    ) -> float:
        """Record physiological/affective state (fourth efficacy source).

        High arousal or stress is interpreted as debilitative: the
        physiological efficacy contribution is
        ``1 - (0.5 * arousal + 0.5 * stress)`` (clamped to [0, 1]) and
        EWMA-smoothed into :attr:`physio_ewma`.

        Args:
            state: Either a numeric arousal level in [0, 1], or a mapping
                with optional ``arousal`` / ``stress`` keys (e.g. a
                ``SystemState``-like dict). Explicit keyword arguments take
                precedence over mapping entries.
            arousal: Explicit arousal override in [0, 1].
            stress: Explicit stress override in [0, 1].

        Returns:
            The current physiological efficacy contribution.

        A no-op call (no state, arousal, or stress given) returns the
        current contribution without updating. Missing components default
        to the neutral baseline (arousal 0.5, stress 0.0).

        Raises:
            ValueError: For non-numeric or out-of-range values.
        """
        mapping: Mapping[str, Any] | None = None
        if isinstance(state, Mapping):
            mapping = state
        elif state is not None:
            if isinstance(state, bool) or not isinstance(state, (int, float)):
                raise ValueError(
                    f"state must be numeric, a mapping, or None, got {type(state).__name__}"
                )
            arousal = float(state) if arousal is None else arousal

        if mapping is None and arousal is None and stress is None:
            return self.physio_ewma

        if mapping is not None:
            if arousal is None:
                arousal = mapping.get("arousal")
            if stress is None:
                stress = mapping.get("stress")

        if arousal is None:
            arousal = 0.5  # neutral baseline
        if stress is None:
            stress = 0.0

        if isinstance(arousal, bool) or not isinstance(arousal, (int, float)):
            raise ValueError(f"arousal must be numeric, got {arousal!r}")
        if not 0.0 <= float(arousal) <= 1.0:
            raise ValueError(f"arousal out of range [0, 1]: {arousal!r}")
        if isinstance(stress, bool) or not isinstance(stress, (int, float)):
            raise ValueError(f"stress must be numeric, got {stress!r}")
        if not 0.0 <= float(stress) <= 1.0:
            raise ValueError(f"stress out of range [0, 1]: {stress!r}")

        contribution = _clamp01(1.0 - (0.5 * float(arousal) + 0.5 * float(stress)))
        self.physio_ewma += self.alpha * (contribution - self.physio_ewma)
        self.physio_count += 1
        self.physio_last_updated = time.time()
        return self.physio_ewma

    # ------------------------------------------------------------------
    # Efficacy queries
    # ------------------------------------------------------------------

    def _composite(
        self,
        mastery: float,
        vicarious: float,
        verbal: float,
        physiological: float | None = None,
    ) -> float:
        """Weighted blend of the four efficacy sources, clamped to [0, 1]."""
        physio = self.physio_ewma if physiological is None else physiological
        weights = self.source_weights
        total = (
            weights.get("mastery", 0.0) * mastery
            + weights.get("vicarious", 0.0) * vicarious
            + weights.get("verbal", 0.0) * verbal
            + weights.get("physiological", 0.0) * physio
        )
        return _clamp01(total)

    def get_mastery(self, domain: str | None = None) -> float:
        """Efficacy belief for ``domain`` (RealityTest factor-7 contract).

        Untracked domains fall back to the neutral prior blend (so a fresh
        tracker passes the default 0.3 RealityTest threshold — new tools are
        not blocked). ``domain=None`` returns :meth:`get_mastery_score`.
        """
        if domain is None:
            return self.get_mastery_score()
        entry = self.domains.get(domain)
        if entry is None:
            return self._composite(self.prior, self.prior, self.prior)
        return self._composite(
            entry.mastery_ewma, entry.vicarious_ewma, entry.verbal_ewma
        )

    def get_mastery_score(self) -> float:
        """Overall efficacy belief: mean composite across tracked domains.

        With no tracked domains, returns the neutral prior blend (includes
        the current physiological contribution).
        """
        if not self.domains:
            return self._composite(self.prior, self.prior, self.prior)
        beliefs = [
            self._composite(
                entry.mastery_ewma, entry.vicarious_ewma, entry.verbal_ewma
            )
            for entry in self.domains.values()
        ]
        return _clamp01(sum(beliefs) / len(beliefs))

    def get_stress_level(self, threshold: float = DEFAULT_MASTERY_THRESHOLD) -> float:
        """A_A stress contribution from low self-efficacy (4.12.5).

        Zero when ``get_mastery_score()`` ≥ ``threshold``; otherwise a
        linear ramp ``(threshold - score) / threshold`` reaching 1.0 at
        score 0.0. Consumed by :class:`~autonomy_core.stress.
        CouplingStressDetector`'s A_A channel.

        Raises:
            ValueError: For a non-positive threshold.
        """
        if not isinstance(threshold, (int, float)) or isinstance(threshold, bool):
            raise ValueError(f"threshold must be numeric, got {threshold!r}")
        threshold = float(threshold)
        if threshold <= 0.0:
            raise ValueError(f"threshold must be positive, got {threshold!r}")
        score = self.get_mastery_score()
        if score >= threshold:
            return 0.0
        return _clamp01((threshold - score) / threshold)

    def get_domain_breakdown(self) -> dict[str, Any]:
        """Per-domain efficacy report for monitoring/state sync."""
        breakdown: dict[str, Any] = {}
        for name, entry in self.domains.items():
            breakdown[name] = {
                "belief": self.get_mastery(name),
                "mastery_ewma": entry.mastery_ewma,
                "vicarious_ewma": entry.vicarious_ewma,
                "verbal_ewma": entry.verbal_ewma,
                "mastery_count": entry.mastery_count,
                "vicarious_count": entry.vicarious_count,
                "verbal_count": entry.verbal_count,
            }
        return breakdown

    # ------------------------------------------------------------------
    # Decay (Epic 7.9.2 — configurable half-life, pull-to-prior)
    # ------------------------------------------------------------------

    def apply_decay(self, now: float | None = None) -> dict[str, Any]:
        """Exponentially decay stale efficacy beliefs toward the prior.

        Each EWMA is pulled toward :attr:`prior` by the factor
        ``0.5 ** (elapsed / decay_half_life)``, where ``elapsed`` is the
        time since the belief was last updated. Fresh beliefs barely move;
        stale coupling/domain beliefs converge to the neutral prior, so
        coupling-specific self-efficacy that is no longer reinforced
        modulates future goal generation toward neutral instead of stale
        extremes (Epic 7.9.2 acceptance criterion).

        Decay is **pull-to-prior** (not toward 0): an unobserved coupling is
        neutral (prior), which matches the untracked-domain fallback in
        :meth:`get_mastery`. Domains updated after ``now`` (clock skew) or
        never updated are left untouched; each decayed entry's clock is
        advanced to ``now`` so repeated calls compose continuously.

        The physiological contribution decays on the same schedule via
        :attr:`physio_last_updated`.

        Args:
            now: Current epoch seconds (default ``time.time()``).

        Returns:
            ``{"applied": False, "reason": ...}`` when no half-life is set;
            otherwise ``{"applied": True, "half_life_seconds": float,
            "domains_decayed": int, "factors": {domain: factor},
            "physiological_decayed": bool}``.
        """
        if self.decay_half_life is None:
            return {"applied": False, "reason": "decay disabled (no half-life)"}
        now = time.time() if now is None else float(now)
        half_life = self.decay_half_life
        factors: dict[str, float] = {}
        for name, entry in self.domains.items():
            if entry.last_updated is None:
                continue
            elapsed = now - entry.last_updated
            if elapsed <= 0.0:
                continue
            factor = 0.5 ** (elapsed / half_life)
            entry.mastery_ewma = self.prior + (entry.mastery_ewma - self.prior) * factor
            entry.vicarious_ewma = (
                self.prior + (entry.vicarious_ewma - self.prior) * factor
            )
            entry.verbal_ewma = self.prior + (entry.verbal_ewma - self.prior) * factor
            entry.last_updated = now
            factors[name] = factor
        physiological_decayed = False
        if self.physio_last_updated is not None:
            elapsed = now - self.physio_last_updated
            if elapsed > 0.0:
                factor = 0.5 ** (elapsed / self.decay_half_life)
                self.physio_ewma = self.prior + (self.physio_ewma - self.prior) * factor
                self.physio_last_updated = now
                physiological_decayed = True
        return {
            "applied": True,
            "half_life_seconds": half_life,
            "domains_decayed": len(factors),
            "factors": factors,
            "physiological_decayed": physiological_decayed,
        }

    # ------------------------------------------------------------------
    # StateVector contract (G1 §4)
    # ------------------------------------------------------------------

    def sync_to_state_vector(self, state_vector: Any) -> dict[str, Any]:
        """Write ``self_efficacy_scores`` into the StateVector (G1 §4).

        Returns the written mapping (also stored on the instance for
        observability). autonomy-core owns the field; other services read
        read-only copies.
        """
        scores = {
            "global": self.get_mastery_score(),
            "mastery_scores": self.get_domain_breakdown(),
            "physiological": {"ewma": self.physio_ewma, "count": self.physio_count},
            "updated_at": datetime.now(UTC).isoformat(),
        }
        state_vector.self_efficacy_scores = scores
        return scores

    # ------------------------------------------------------------------
    # Persistence (G1 §7 Atomic Snapshot)
    # ------------------------------------------------------------------

    def save_state(self, path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        """Atomically persist state as the ``self_efficacy`` snapshot section.

        The snapshot follows G1 §7: a single JSON file shared by all
        reality-grounding modules. Existing sections written by other
        modules (``reality_testing``, ``social_model``, ...) are preserved —
        this method only replaces the ``self_efficacy`` key. Writes are
        atomic (temp file in the target directory → ``os.replace``).

        A structured Hindsight payload is prepared on the instance
        (``_hindsight_content`` / ``_hindsight_tags`` / ``_hindsight_context``)
        for the Hermes Agent tool system (``hindsight_retain``).

        Args:
            path: Explicit snapshot path; defaults to
                ``<state_dir>/snapshot_<session_id>.json``.

        Returns:
            Dict with ``path``, ``written_at``, ``domains_tracked`` and the
            prepared ``hindsight`` payload (or None).

        Raises:
            OSError: If the atomic write fails (disk errors must be visible).
        """
        target = self._resolve_save_path(path)
        section = self.to_dict()
        section["version"] = SNAPSHOT_VERSION
        section["saved_at"] = datetime.now(UTC).isoformat()

        snapshot: dict[str, Any] = {}
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    snapshot = loaded
            except (json.JSONDecodeError, OSError):
                # Unreadable/corrupt foreign snapshot: start fresh rather
                # than failing the whole save (our section is authoritative).
                snapshot = {}
        snapshot["session_id"] = self.session_id
        snapshot["timestamp"] = time.time()
        snapshot["self_efficacy"] = section

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".snapshot_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

        hindsight = self._prepare_hindsight(section)
        return {
            "path": str(target),
            "written_at": section["saved_at"],
            "domains_tracked": len(self.domains),
            "hindsight": hindsight,
        }

    def load_state(self, path: str | os.PathLike[str] | None = None) -> bool:
        """Restore state from a ``self_efficacy`` snapshot section.

        Resolution order: explicit ``path`` → this tracker's default target →
        the newest ``snapshot_*.json`` in the state directory (G1 §7 "load
        latest snapshot on startup").

        Fail-soft: a missing, unreadable or structurally invalid snapshot
        leaves the current state untouched, records the reason in
        :attr:`load_error` and returns False.

        Args:
            path: Explicit snapshot path (optional).

        Returns:
            True if state was restored, False otherwise.
        """
        target = self._resolve_load_path(path)
        if target is None or not target.exists():
            self._load_error = f"no snapshot found (looked in {self._state_dir})"
            return False
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            self._load_error = f"snapshot unreadable: {exc}"
            return False
        if not isinstance(data, dict):
            self._load_error = "snapshot is not a JSON object"
            return False
        section = data.get("self_efficacy")
        if not isinstance(section, dict):
            self._load_error = "snapshot has no self_efficacy section"
            return False
        try:
            restored = self._restore_section(section)
        except (ValueError, TypeError, AttributeError) as exc:
            self._load_error = f"self_efficacy section invalid: {exc}"
            return False
        self.domains = restored
        self._load_error = None
        return True

    def _restore_section(self, section: Mapping[str, Any]) -> dict[str, DomainEfficacy]:
        """Rebuild the domain map from a snapshot section (raises on invalid)."""
        raw = section.get("mastery_scores", {})
        if not isinstance(raw, Mapping):
            raise ValueError("mastery_scores must be a mapping")
        restored: dict[str, DomainEfficacy] = {}
        for name, entry_data in raw.items():
            if not isinstance(entry_data, Mapping):
                raise ValueError(f"domain entry {name!r} must be a mapping")
            entry = DomainEfficacy.from_dict(entry_data)
            restored[entry.domain] = entry
        # Physiological state (optional; backward compatible).
        physio = section.get("physiological")
        if isinstance(physio, Mapping):
            ewma = physio.get("ewma")
            if ewma is not None:
                if not isinstance(ewma, (int, float)) or isinstance(ewma, bool):
                    raise ValueError("physiological.ewma must be numeric")
                if not 0.0 <= float(ewma) <= 1.0:
                    raise ValueError("physiological.ewma out of range [0, 1]")
                self.physio_ewma = float(ewma)
            count = physio.get("count")
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                self.physio_count = count
            last_updated = physio.get("last_updated")
            if (
                last_updated is not None
                and isinstance(last_updated, (int, float))
                and not isinstance(last_updated, bool)
            ):
                self.physio_last_updated = float(last_updated)
        return restored

    @property
    def load_error(self) -> str | None:
        """Reason of the most recent failed :meth:`load_state` (or None)."""
        return self._load_error

    def to_dict(self) -> dict[str, Any]:
        """Export the tracker state (also the snapshot ``self_efficacy`` body).

        The ``mastery_scores`` mapping follows the G1 §7 snapshot schema
        (``"self_efficacy": { "mastery_scores": {...} }``).
        """
        return {
            "alpha": self.alpha,
            "prior": self.prior,
            "source_weights": dict(self.source_weights),
            "decay_half_life_seconds": self.decay_half_life,
            "physiological": {
                "ewma": self.physio_ewma,
                "count": self.physio_count,
                "last_updated": self.physio_last_updated,
            },
            "mastery_scores": {
                name: {**entry.to_dict(), "belief": self.get_mastery(name)}
                for name, entry in self.domains.items()
            },
        }

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        state_dir: str | os.PathLike[str] | None = None,
        session_id: str | None = None,
        config: Any | None = None,
    ) -> SelfEfficacyTracker:
        """Rebuild a tracker from an exported state dict.

        Invalid payloads raise ValueError.
        """
        tracker = cls(state_dir=state_dir, session_id=session_id, config=config)
        alpha = data.get("alpha")
        if (
            isinstance(alpha, (int, float))
            and not isinstance(alpha, bool)
            and 0.0 < float(alpha) <= 1.0
        ):
            tracker.alpha = float(alpha)
        prior = data.get("prior")
        if (
            isinstance(prior, (int, float))
            and not isinstance(prior, bool)
            and 0.0 <= float(prior) <= 1.0
        ):
            tracker.prior = float(prior)
        weights = data.get("source_weights")
        if isinstance(weights, Mapping) and weights:
            candidate = dict(tracker.source_weights)
            for key, value in weights.items():
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not 0.0 <= float(value) <= 1.0
                ):
                    raise ValueError(f"invalid source weight {key!r}: {value!r}")
                candidate[str(key)] = float(value)
            if sum(candidate.values()) <= 0.0:
                raise ValueError("source_weights must sum to a positive value")
            tracker.source_weights = candidate
        physio = data.get("physiological")
        if isinstance(physio, Mapping):
            ewma = physio.get("ewma")
            if (
                isinstance(ewma, (int, float))
                and not isinstance(ewma, bool)
                and 0.0 <= float(ewma) <= 1.0
            ):
                tracker.physio_ewma = float(ewma)
            count = physio.get("count")
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                tracker.physio_count = count
            last_updated = physio.get("last_updated")
            if (
                last_updated is not None
                and isinstance(last_updated, (int, float))
                and not isinstance(last_updated, bool)
            ):
                tracker.physio_last_updated = float(last_updated)
        # Epic 7.9.2: decay half-life round-trip (invalid → constructor default).
        if "decay_half_life_seconds" in data:
            half_life = data["decay_half_life_seconds"]
            if half_life is None:
                tracker.decay_half_life = None
            elif (
                isinstance(half_life, (int, float))
                and not isinstance(half_life, bool)
                and math.isfinite(float(half_life))
                and float(half_life) > 0.0
            ):
                tracker.decay_half_life = float(half_life)
        raw = data.get("mastery_scores", {})
        if not isinstance(raw, Mapping):
            raise ValueError("mastery_scores must be a mapping")
        for name, entry_data in raw.items():
            if not isinstance(entry_data, Mapping):
                raise ValueError(f"domain entry {name!r} must be a mapping")
            entry = DomainEfficacy.from_dict(entry_data)
            tracker.domains[entry.domain] = entry
        return tracker

    def reset(self) -> None:
        """Drop all domain/physiological state (params and config are kept)."""
        self.domains.clear()
        self.physio_ewma = self.prior
        self.physio_count = 0
        self.physio_last_updated = None
        self._load_error = None

    def __len__(self) -> int:
        return len(self.domains)

    def __contains__(self, domain: object) -> bool:
        return domain in self.domains

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolve_save_path(self, path: str | os.PathLike[str] | None) -> Path:
        if path is not None:
            return Path(path)
        return self._state_dir / f"snapshot_{self.session_id}.json"

    def _resolve_load_path(self, path: str | os.PathLike[str] | None) -> Path | None:
        if path is not None:
            return Path(path)
        default = self._resolve_save_path(None)
        if default.exists():
            return default
        if not self._state_dir.exists():
            return None
        candidates = sorted(
            self._state_dir.glob("snapshot_*.json"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        return candidates[0] if candidates else None

    def _prepare_hindsight(self, section: dict[str, Any]) -> dict[str, Any] | None:
        """Build the structured Hindsight payload (hindsight_retain format).

        Mirrors :meth:`autonomy_core.reality_testing.RealityTestingLayer
        ._prepare_hindsight`: the payload is stashed on the instance and
        returned; the actual retain call happens via the Hermes Agent tool
        system, not in-process.
        """
        try:
            scores: dict[str, DomainEfficacy] = {
                name: DomainEfficacy.from_dict(data)
                for name, data in section["mastery_scores"].items()
            }
            content_parts = [
                f"Self-Efficacy Snapshot — {section.get('saved_at', 'unknown')}",
                f"Domains tracked: {len(scores)}",
                f"Overall efficacy belief: {self.get_mastery_score():.3f}",
                f"Physiological contribution: {self.physio_ewma:.3f}",
            ]
            for name, entry in sorted(scores.items()):
                content_parts.append(
                    f"Domain {name}: belief {self.get_mastery(name):.3f} "
                    f"(mastery {entry.mastery_count} samples, "
                    f"vicarious {entry.vicarious_count}, verbal {entry.verbal_count})"
                )
            self._hindsight_content = "\n".join(content_parts)
            self._hindsight_tags = [
                "self_efficacy",
                "bandura",
                "snapshot",
                "cross_session",
                section.get("saved_at", "")[:10],
            ]
            self._hindsight_context = "self_efficacy"
            return {
                "content": self._hindsight_content,
                "tags": self._hindsight_tags,
                "context": self._hindsight_context,
            }
        except Exception:  # Hindsight prep must never break save
            return None


# ============================================================================
# Module exports
# ============================================================================

__all__ = [
    "DEFAULT_ALPHA",
    "DEFAULT_DECAY_HALF_LIFE_SECONDS",
    "DEFAULT_EFFICACY_PRIOR",
    "DEFAULT_MASTERY_THRESHOLD",
    "DEFAULT_SNAPSHOT_DIR",
    "DEFAULT_SOURCE_WEIGHTS",
    "GENERAL_DOMAIN",
    "DomainEfficacy",
    "SelfEfficacyTracker",
]
