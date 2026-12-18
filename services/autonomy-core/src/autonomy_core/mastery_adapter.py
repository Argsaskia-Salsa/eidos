"""
MasteryAdapter — thin adapter bridging goal-level mastery detection to the
EXISTING :class:`~autonomy_core.self_efficacy.SelfEfficacyTracker` (Epic 7.9).

**Adapter pattern — this module owns NO efficacy state.** The tracker in
``self_efficacy.py`` remains the single source of truth for all Bandura
self-efficacy beliefs (four sources, per-domain EWMAs, decay, snapshots).
This adapter only:

1. **Detects** mastery experiences from goal-evaluation / acceptor-comparison
   signals (ported from ``coupling_architecture.autonomous_v2.steps.
   mastery_detector.MasteryDetector`` — detection logic only, no state), and
2. **Applies** them through the tracker's existing update surface, mapping
   MasteryDetector-style signals in ``[-1, +1]`` to the tracker's outcome
   contract in ``[0, 1]``.

All four Bandura sources stay functional through the adapter
(Epic 7.9.1 acceptance criterion):

* mastery experiences        → :meth:`MasteryAdapter.apply_mastery_events`
  / :meth:`MasteryAdapter.record_mastery` → ``tracker.update_mastery``
* vicarious experiences      → :meth:`MasteryAdapter.record_vicarious`
* verbal persuasion          → :meth:`MasteryAdapter.record_verbal_persuasion`
* physiological/affective    → :meth:`MasteryAdapter.record_physiological`

Coupling-specific efficacy (Epic 7.9.2/7.9.3): mastery events can be applied
under a coupling-scoped domain key (``"coupling:<motive>"`` by default), so
each coupling carries its own efficacy belief. That belief, combined with the
tracker's decay (:meth:`SelfEfficacyTracker.apply_decay`, pull-to-prior with
configurable half-life), modulates future goal generation:
:meth:`MasteryAdapter.goal_priority_multiplier` maps a coupling's (decayed)
efficacy belief to a priority multiplier in ``[floor, ceiling]`` — fresh
successes boost the coupling's goals, stale/failed ones fade toward neutral
(the multiplier is exactly 1.0 at the neutral prior).

Consumers:

* **Phase 4 GOAL step** (``phase4_tick.Phase4TickLoop._step_goal``): when a
  ``mastery_adapter`` is wired, completed/abandoned goal evaluations are fed
  into the tracker via :meth:`MasteryAdapter.feed_goal_evaluations`, decay is
  applied each GOAL step, and agenda priorities are modulated by
  coupling-specific efficacy.
* **LearnStep** (Epic 7.2.9): uses the same detection + application surface
  (``apply_acceptor_mastery``) for acceptor-comparison mastery events.

The only adapter-local state is ``event_history`` (observability); every
belief read/write goes to the wrapped tracker.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from autonomy_core.self_efficacy import SelfEfficacyTracker

#: Domain-key prefix for coupling-scoped efficacy beliefs (Epic 7.9.2).
COUPLING_DOMAIN_PREFIX = "coupling"

#: Default priority-multiplier bounds for goal-generation modulation.
#: At the neutral prior (belief 0.5) the multiplier is exactly 1.0, so an
#: unobserved coupling neither boosts nor suppresses goal generation.
DEFAULT_PRIORITY_FLOOR = 0.5
DEFAULT_PRIORITY_CEILING = 1.5

#: Axis keywords for goal/commit/pattern attribution (ported verbatim from
#: ``coupling_architecture.autonomous_v2.steps.mastery_detector``).
AXIS_KEYWORDS: dict[str, list[str]] = {
    "structure": [
        "architecture", "module", "class", "refactor", "design", "interface",
    ],
    "strategy": [
        "plan", "roadmap", "priority", "decision", "tradeoff", "strategic",
    ],
    "risk": [
        "test", "validate", "verify", "audit", "security", "risk",
    ],
    "optimization": [
        "optimize", "performance", "speed", "memory", "efficiency", "cache",
    ],
    "long_term": [
        "roadmap", "vision", "longterm", "future", "sustainable", "maintenance",
    ],
    "ethics": [
        "ethic", "value", "moral", "safety", "alignment", "responsible",
    ],
    "values": [
        "value", "principle", "belief", "mission", "purpose", "meaning",
    ],
    "human": [
        "user", "human", "ux", "experience", "accessibility", "empathy",
    ],
    "protect": [
        "protect", "guard", "secure", "defend", "preserve", "safe",
    ],
    "team": [
        "team", "collaborat", "communicat", "coordinat", "meeting", "sync",
    ],
    "cost": [
        "cost", "budget", "resource", "expense", "roi", "investment",
    ],
}

#: Fallback axis when keyword attribution finds nothing (reference parity).
DEFAULT_AXIS = "structure"

#: Tracker methods an adapter-wrapped object must expose (duck-typed so
#: test doubles can stand in; the production path is SelfEfficacyTracker).
_REQUIRED_TRACKER_METHODS = (
    "update_mastery",
    "update_vicarious",
    "update_verbal_persuasion",
    "update_physiological",
    "get_mastery",
)


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    """Clamp ``value`` into [low, high] (pure-Python parity with numpy.clip)."""
    return max(low, min(high, float(value)))


def _clamp01(value: float) -> float:
    """Clamp ``value`` into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


@dataclass
class MasteryEvent:
    """Record of a detected mastery experience (ported from coupling-arch).

    Attributes:
        axis: Attribution axis (e.g. ``"structure"``, ``"strategy"``).
        signal: Mastery signal in [-1, +1] (negative = failure evidence).
        source: Detection source (``"acceptor_comparison"``,
            ``"git_commit_test_pass"``, ``"hindsight_pattern"``,
            ``"goal_evaluation"``).
        timestamp: ISO-8601 UTC timestamp of detection.
        goal_id: Originating goal id (when applicable).
        total_error: Acceptor-comparison total error (when applicable).
        learning_rate_scale: Motivation-scaled learning rate (when applicable).
    """

    axis: str
    signal: float
    source: str
    timestamp: str
    goal_id: str | None = None
    total_error: float | None = None
    learning_rate_scale: float | None = None


class MasteryAdapter:
    """Thin adapter: MasteryDetector-style surface over an existing tracker.

    Args:
        tracker: The EXISTING :class:`SelfEfficacyTracker` instance that owns
            all efficacy state. Duck-typed: any object exposing the four
            ``update_*`` methods and ``get_mastery`` is accepted (test doubles
            OK); production callers pass the Phase 4 tracker.
        learning_weight: Base learning weight recorded on applied events
            (observability parity with the reference MasteryDetector).
        coupling_prefix: Domain-key prefix for coupling-scoped beliefs
            (default :data:`COUPLING_DOMAIN_PREFIX`).

    Raises:
        ValueError: If ``tracker`` does not expose the tracker surface.
    """

    def __init__(
        self,
        tracker: Any,
        *,
        learning_weight: float = 0.1,
        coupling_prefix: str = COUPLING_DOMAIN_PREFIX,
    ) -> None:
        missing = [
            name
            for name in _REQUIRED_TRACKER_METHODS
            if not callable(getattr(tracker, name, None))
        ]
        if missing:
            raise ValueError(
                "MasteryAdapter requires an existing tracker exposing "
                f"{_REQUIRED_TRACKER_METHODS} (adapter pattern: no duplicate "
                f"trackers); missing: {missing}"
            )
        if not isinstance(learning_weight, (int, float)) or isinstance(
            learning_weight, bool
        ):
            raise ValueError(
                f"learning_weight must be numeric, got {learning_weight!r}"
            )
        if not 0.0 <= float(learning_weight) <= 1.0:
            raise ValueError(
                f"learning_weight out of range [0, 1]: {learning_weight!r}"
            )
        if not coupling_prefix or not isinstance(coupling_prefix, str):
            raise ValueError(
                f"coupling_prefix must be a non-empty string, got {coupling_prefix!r}"
            )
        self.tracker = tracker
        self.learning_weight = float(learning_weight)
        self.coupling_prefix = coupling_prefix
        #: Adapter-local observability only — NOT efficacy state.
        self.event_history: list[MasteryEvent] = []

    # ------------------------------------------------------------------
    # Axis attribution (ported detection logic)
    # ------------------------------------------------------------------

    def attribute_axes(self, text: str) -> list[str]:
        """Attribute text to relevant axes by keyword; fallback ``structure``."""
        lowered = (text or "").lower()
        axes = [
            axis
            for axis, keywords in AXIS_KEYWORDS.items()
            if any(keyword in lowered for keyword in keywords)
        ]
        return axes if axes else [DEFAULT_AXIS]

    # ------------------------------------------------------------------
    # Detection (no state touched — pure signal extraction)
    # ------------------------------------------------------------------

    def detect_from_acceptor_comparison(
        self,
        acceptor_errors: dict[str, Any],
        active_goals: list[Any],
    ) -> list[MasteryEvent]:
        """Detect mastery events from AcceptorComparator (predicted vs actual).

        Mastery = low prediction error scaled by the motivation-derived
        learning rate: ``signal = clip((accuracy * lr_scale - 0.5) * 2)``
        where ``accuracy = 1 - min(total_error, 1.0)`` (reference parity).

        Args:
            acceptor_errors: ``{goal_id: {"total_error": float,
                "learning_rate_scale": float, ...}}`` as produced by the
                acceptor comparator.
            active_goals: Goal objects with ``id``/``description``/``motive``
                (optional ``name``) used for axis attribution.
        """
        events: list[MasteryEvent] = []
        for goal_id, error_data in (acceptor_errors or {}).items():
            goal = next((g for g in active_goals if getattr(g, "id", None) == goal_id), None)
            if goal is None:
                continue
            error_data = error_data if isinstance(error_data, dict) else {}
            total_error = float(error_data.get("total_error", 1.0))
            learning_rate_scale = float(error_data.get("learning_rate_scale", 1.0))
            accuracy = 1.0 - min(total_error, 1.0)
            mastery_signal = _clamp((accuracy * learning_rate_scale - 0.5) * 2)
            goal_text = " ".join(
                str(getattr(goal, attr, "") or "")
                for attr in ("name", "description", "motive")
            )
            for axis in self.attribute_axes(goal_text):
                events.append(
                    MasteryEvent(
                        axis=axis,
                        signal=mastery_signal,
                        source="acceptor_comparison",
                        timestamp=datetime.now(UTC).isoformat(),
                        goal_id=goal_id,
                        total_error=total_error,
                        learning_rate_scale=learning_rate_scale,
                    )
                )
        return events

    def detect_from_git_commit(
        self, commit_message: str, tests_passed: bool
    ) -> list[MasteryEvent]:
        """Detect mastery events from a git commit + test-pass signal.

        Only passing commits produce events (base signal +0.3, reference
        parity), attributed to axes from the commit message.
        """
        if not tests_passed:
            return []
        axes = self.attribute_axes(commit_message or "")
        return [
            MasteryEvent(
                axis=axis,
                signal=0.3,
                source="git_commit_test_pass",
                timestamp=datetime.now(UTC).isoformat(),
            )
            for axis in axes
        ]

    def detect_from_hindsight_pattern(
        self, pattern_match: dict[str, Any]
    ) -> list[MasteryEvent]:
        """Detect mastery events from a Hindsight pattern match.

        Matches below confidence 0.6 produce no events; the signal scales
        with confidence (``clip(confidence * 0.5)``, reference parity).
        """
        pattern_match = pattern_match if isinstance(pattern_match, dict) else {}
        confidence = float(pattern_match.get("confidence", 0.0))
        if confidence < 0.6:
            return []
        axes = self.attribute_axes(str(pattern_match.get("context", "")))
        return [
            MasteryEvent(
                axis=axis,
                signal=_clamp(confidence * 0.5),
                source="hindsight_pattern",
                timestamp=datetime.now(UTC).isoformat(),
            )
            for axis in axes
        ]

    # ------------------------------------------------------------------
    # Application — mastery source via the EXISTING tracker
    # ------------------------------------------------------------------

    @staticmethod
    def signal_to_outcome(signal: float) -> float:
        """Map a [-1, +1] mastery signal to the tracker's [0, 1] outcome.

        ``-1 → 0.0`` (full failure), ``0 → 0.5`` (neutral), ``+1 → 1.0``
        (full success); out-of-range signals are clamped.
        """
        return _clamp01((float(signal) + 1.0) / 2.0)

    def coupling_domain(self, coupling_id: str) -> str:
        """Coupling-scoped tracker domain key (e.g. ``"coupling:strategic_A_W"``)."""
        if not isinstance(coupling_id, str) or not coupling_id:
            raise ValueError(
                f"coupling_id must be a non-empty string, got {coupling_id!r}"
            )
        return f"{self.coupling_prefix}:{coupling_id}"

    def apply_mastery_events(
        self, events: list[MasteryEvent], coupling_id: str | None = None
    ) -> dict[str, float]:
        """Apply mastery events to the existing tracker (mastery source).

        Each event's [-1, +1] signal is mapped to a [0, 1] outcome and fed to
        ``tracker.update_mastery``. Domain selection: ``coupling:<coupling_id>``
        when ``coupling_id`` is given (coupling-specific efficacy, Epic
        7.9.2), otherwise the event's attribution axis.

        Args:
            events: Detected mastery events.
            coupling_id: Optional coupling/motive key for coupling-scoped
                domains; ``None`` → per-axis domains.

        Returns:
            ``{domain: updated_belief}`` for the touched domains.

        Raises:
            ValueError: For an invalid ``coupling_id``.
        """
        domain_key = self.coupling_domain(coupling_id) if coupling_id else None
        beliefs: dict[str, float] = {}
        for event in events or []:
            domain = domain_key if domain_key is not None else event.axis
            outcome = self.signal_to_outcome(event.signal)
            beliefs[domain] = self.tracker.update_mastery(outcome, domain=domain)
            self.event_history.append(event)
        return beliefs

    def apply_acceptor_mastery(
        self,
        acceptor_errors: dict[str, Any],
        active_goals: list[Any],
        coupling_id: str | None = None,
    ) -> list[MasteryEvent]:
        """Detect + apply acceptor-comparison mastery in one call (LearnStep surface).

        Convenience for Epic 7.2.9: detects events from acceptor-comparison
        errors and applies them to the existing tracker.
        """
        events = self.detect_from_acceptor_comparison(acceptor_errors, active_goals)
        self.apply_mastery_events(events, coupling_id=coupling_id)
        return events

    def feed_goal_evaluations(
        self,
        evaluations: list[Any],
        motive_by_goal_id: dict[str, str] | None = None,
    ) -> dict[str, float]:
        """Feed goal-evaluation outcomes into the tracker (Phase 4 GOAL step).

        Completed goals are mastery successes (outcome 1.0); abandoned goals
        are mastery failures (outcome 0.0); other statuses (active,
        progressing, stalled, modified) carry no outcome evidence yet and are
        skipped. When a goal's motive is known, the belief is recorded under
        the coupling-scoped domain ``coupling:<motive>`` (so coupling-specific
        efficacy modulates that coupling's future goal generation); otherwise
        under the general domain.

        Args:
            evaluations: Objects with ``goal_id``, ``status`` (enum or str) —
                e.g. ``goal_monitor.GoalEvaluation``.
            motive_by_goal_id: ``{goal_id: motive}`` mapping for coupling
                attribution (optional).

        Returns:
            ``{goal_id: updated_belief}`` for the goals that produced updates.
        """
        motive_by_goal_id = motive_by_goal_id or {}
        updates: dict[str, float] = {}
        for evaluation in evaluations or []:
            goal_id = getattr(evaluation, "goal_id", None)
            if goal_id is None:
                continue
            status = getattr(evaluation, "status", None)
            status_value = getattr(status, "value", status)
            motive = motive_by_goal_id.get(goal_id)
            if status_value == "completed":
                outcome, signal = 1.0, 1.0
            elif status_value == "abandoned":
                outcome, signal = 0.0, -1.0
            else:
                continue
            domain = self.coupling_domain(motive) if motive else None
            belief = self.tracker.update_mastery(outcome, domain=domain)
            self.event_history.append(
                MasteryEvent(
                    axis=motive or domain or "general",
                    signal=signal,
                    source="goal_evaluation",
                    timestamp=datetime.now(UTC).isoformat(),
                    goal_id=goal_id,
                )
            )
            updates[goal_id] = belief
        return updates

    # ------------------------------------------------------------------
    # The other three Bandura sources (pass-through, Epic 7.9.1)
    # ------------------------------------------------------------------

    def record_mastery(self, success: Any, domain: str | None = None) -> float:
        """Record a direct mastery experience (pass-through to the tracker)."""
        return self.tracker.update_mastery(success, domain=domain)

    def record_vicarious(
        self,
        observed_success: Any,
        domain: str | None = None,
        credibility: float = 1.0,
    ) -> float:
        """Record a vicarious (modeling) observation (pass-through)."""
        return self.tracker.update_vicarious(
            observed_success, domain=domain, credibility=credibility
        )

    def record_verbal_persuasion(
        self,
        persuasion: Any,
        domain: str | None = None,
        credibility: float = 1.0,
    ) -> float:
        """Record a verbal-persuasion signal (pass-through)."""
        return self.tracker.update_verbal_persuasion(
            persuasion, domain=domain, credibility=credibility
        )

    def record_physiological(
        self,
        state: Any = None,
        *,
        arousal: float | None = None,
        stress: float | None = None,
    ) -> float:
        """Record physiological/affective state (pass-through)."""
        return self.tracker.update_physiological(state, arousal=arousal, stress=stress)

    # ------------------------------------------------------------------
    # Coupling-specific efficacy + goal-generation modulation (7.9.2/7.9.3)
    # ------------------------------------------------------------------

    def get_coupling_efficacy(self, coupling_id: str) -> float:
        """Current efficacy belief for a coupling (decayed if stale)."""
        return self.tracker.get_mastery(self.coupling_domain(coupling_id))

    def goal_priority_multiplier(
        self,
        coupling_id: str,
        *,
        floor: float = DEFAULT_PRIORITY_FLOOR,
        ceiling: float = DEFAULT_PRIORITY_CEILING,
    ) -> float:
        """Map a coupling's efficacy belief to a goal-priority multiplier.

        Linear map of belief [0, 1] → [floor, ceiling]: strong (success-fed)
        coupling boosts its future goals, weak/failed coupling suppresses
        them, and the neutral prior (0.5) yields exactly 1.0 — so an unobserved
        coupling neither boosts nor suppresses goal generation. Combined with
        tracker decay, stale beliefs fade toward this neutral 1.0.

        Raises:
            ValueError: For invalid ``coupling_id`` or bounds.
        """
        if not 0.0 <= float(floor) <= float(ceiling):
            raise ValueError(
                f"priority bounds invalid: floor={floor!r}, ceiling={ceiling!r}"
            )
        belief = self.get_coupling_efficacy(coupling_id)
        return float(floor) + (float(ceiling) - float(floor)) * belief

    def apply_decay(self, now: float | None = None) -> dict[str, Any]:
        """Delegate to ``tracker.apply_decay`` (Epic 7.9.2 wiring surface)."""
        return self.tracker.apply_decay(now)

    def snapshot(self) -> dict[str, Any]:
        """Observability snapshot (adapter history + tracker summary)."""
        return {
            "tracker": type(self.tracker).__name__,
            "domains_tracked": len(getattr(self.tracker, "domains", ()) or ()),
            "events_recorded": len(self.event_history),
            "learning_weight": self.learning_weight,
            "coupling_prefix": self.coupling_prefix,
        }


def create_mastery_adapter(
    tracker: SelfEfficacyTracker, **kwargs: Any
) -> MasteryAdapter:
    """Factory convenience (reference-parity with ``create_mastery_detector``)."""
    return MasteryAdapter(tracker, **kwargs)


__all__ = [
    "AXIS_KEYWORDS",
    "COUPLING_DOMAIN_PREFIX",
    "DEFAULT_AXIS",
    "DEFAULT_PRIORITY_CEILING",
    "DEFAULT_PRIORITY_FLOOR",
    "MasteryAdapter",
    "MasteryEvent",
    "create_mastery_adapter",
]
