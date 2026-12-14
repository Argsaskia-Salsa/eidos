#!/usr/bin/env python3
"""
meaning — Teleological Layer P3: Meaning Generation Engine
Coupling Architecture v2 → Eidos Migration — Phase 2.1-2.10

Extraction of abstract meaning from goal pursuit episodes,
cross-episode generalization, integration into the motive hierarchy,
and valence gradient updates. Constructiveness (Чебунин).

Subtasks: 2.1 types, 2.2 dataclasses, 2.3-2.4 extraction, 2.5
generalization/synthesis, 2.6 engine, 2.7 hierarchy integration,
2.8 T7.7 meaning-extraction invariant.

Dependencies: autonomy_core.motive (TYPE_CHECKING only, hierarchy integration)
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .motive import MotiveHierarchy  # noqa: F401


class MeaningType(StrEnum):
    """Types of extracted meaning from goal pursuit episodes."""

    PATTERN = "pattern"  # recurring pattern discovered
    HEURISTIC = "heuristic"  # practical rule learned
    VALUE_CLARIFICATION = "value_clarification"  # ethical insight
    STRATEGIC_INSIGHT = "strategic_insight"  # long-term principle
    FAILURE_LESSON = "failure_lesson"  # what not to do
    # Future-Letters specific
    LETTER_DELIVERY = "letter_delivery"  # letter was delivered
    LETTER_REFLECTION = "letter_reflection"  # reflection on delivered letter


@dataclass
class Episode:
    """Episode of goal pursuit for meaning extraction."""

    goal_id: str
    goal_source: str
    motive: str
    start_time: datetime
    end_time: datetime
    coupling_states: list[dict]  # snapshots of CouplingState
    outcome: str  # "completed" | "abandoned" | "modified"
    final_progress: float
    success_criteria_met: bool


@dataclass
class Meaning:
    """Extracted meaning from episode(s)."""

    id: str
    type: MeaningType
    description: str
    abstraction_level: int  # 1=specific, 2=generalized, 3=principle
    supporting_episodes: list[str]  # goal_ids
    applicable_contexts: list[str]  # situation patterns
    confidence: float  # 0.0-1.0
    valence_impact: dict[str, float]  # motive -> valence delta
    prers_dimensions: list[str]
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


# =============================================================================
# MEANING EXTRACTION
# =============================================================================


def extract_meaning_from_episode(episode: Episode) -> Meaning | None:
    """
    Extract meaning from a single episode.
    Returns Meaning or None if insufficient data.
    """
    if not episode.coupling_states or len(episode.coupling_states) < 2:
        return None

    # Analyze trajectory
    first = episode.coupling_states[0]
    last = episode.coupling_states[-1]

    # Compute changes
    valence_change = _compute_valence_change(first, last, episode.motive)
    formation_rate_change = last.get("formation_rate", 0) - first.get("formation_rate", 0)
    _compute_prediction_error_change(first, last, episode.goal_source)

    # Determine meaning type based on outcome and source
    meaning_type = _determine_meaning_type(episode, valence_change, formation_rate_change)

    # Generate description
    description = _generate_description(
        episode, meaning_type, valence_change, formation_rate_change
    )

    # Determine applicable contexts
    contexts = _extract_contexts(episode, first, last)

    # Valence impact: for failure lessons, impact is negative regardless of actual valence change
    if meaning_type == MeaningType.FAILURE_LESSON:
        valence_impact = {episode.motive: -abs(valence_change) if valence_change != 0 else -0.3}
    else:
        valence_impact = {episode.motive: valence_change}

    # PRERS dimensions from goal source
    prers_dims = _source_to_prers(episode.goal_source)

    # Confidence based on episode quality
    confidence = _compute_confidence(episode)

    # Abstraction level: 1 for single episode
    abstraction_level = 1

    return Meaning(
        id=f"meaning_{uuid.uuid4().hex[:8]}",
        type=meaning_type,
        description=description,
        abstraction_level=abstraction_level,
        supporting_episodes=[episode.goal_id],
        applicable_contexts=contexts,
        confidence=confidence,
        valence_impact=valence_impact,
        prers_dimensions=prers_dims,
    )


def _compute_valence_change(first: dict[str, float], last: dict[str, float], motive: str) -> float:
    """Compute valence change for motive"""
    valence_map: dict[str, str] = {
        "strategic_A_W": "strategic_A_W_valence",
        "ethical_A_O": "ethical_A_O_valence",
        "adaptive_A_A": "adaptive_A_A_valence",
        "pattern_A_W": "pattern_A_W_valence",
        "exploratory_A_W": "exploratory_A_W_valence",
    }
    key = valence_map.get(motive)
    if key and key in first and key in last:
        return last[key] - first[key]
    return 0.0


def _compute_prediction_error_change(first: dict[str, float], last: dict[str, float], source: str) -> float:
    """Compute prediction error change relevant to goal source"""
    if source in ("atrophy", "error_pressure"):
        return last.get("A_W_prediction_error", 0.0) - first.get("A_W_prediction_error", 0.0)
    if source == "ethical_idle":
        return last.get("A_O_prediction_error", 0.0) - first.get("A_O_prediction_error", 0.0)
    if source == "valence":
        return last.get("A_A_signature_drift", 0.0) - first.get("A_A_signature_drift", 0.0)
    return 0.0


def _determine_meaning_type(
    episode: Episode, valence_change: float, formation_rate_change: float
) -> MeaningType:
    """Determine meaning type from episode characteristics"""

    if episode.outcome == "abandoned":
        # For abandoned goals, the lesson is about failure conditions
        return MeaningType.FAILURE_LESSON

    if episode.goal_source == "ethical_idle":
        if episode.outcome == "completed":
            return MeaningType.VALUE_CLARIFICATION
        return MeaningType.FAILURE_LESSON

    if episode.goal_source == "atrophy":
        if episode.outcome == "completed" and formation_rate_change > 0.3:
            return MeaningType.PATTERN
        if episode.outcome == "modified":
            return MeaningType.HEURISTIC

    if episode.goal_source == "error_pressure" and episode.outcome == "completed":
        return MeaningType.HEURISTIC

    if episode.goal_source == "valence" and episode.outcome == "modified":
        return MeaningType.HEURISTIC

    if episode.goal_source == "prer11" and episode.outcome == "completed":
        return MeaningType.PATTERN

    # Letter sources
    if episode.goal_source == "letter_scheduled":
        if episode.outcome == "completed":
            return MeaningType.PATTERN
        if episode.outcome == "modified":
            return MeaningType.HEURISTIC
        if episode.outcome == "abandoned":
            return MeaningType.FAILURE_LESSON

    if episode.goal_source == "verification_report":
        if episode.outcome == "completed":
            return MeaningType.VALUE_CLARIFICATION
        if episode.outcome == "abandoned":
            return MeaningType.FAILURE_LESSON

    if episode.goal_source == "meaning_sharing":
        if episode.outcome == "completed":
            return MeaningType.PATTERN
        if episode.outcome == "modified":
            return MeaningType.HEURISTIC

    if episode.goal_source == "self_diagnostic":
        if episode.outcome == "completed":
            return MeaningType.VALUE_CLARIFICATION
        if episode.outcome == "abandoned":
            return MeaningType.FAILURE_LESSON

    # LETTER_REFLECTION for completed letter_delivery episodes
    if episode.goal_source == "letter_delivery" and episode.outcome == "completed":
        return MeaningType.LETTER_REFLECTION

    # Default
    if valence_change > 0.2:
        return MeaningType.PATTERN
    return MeaningType.HEURISTIC


def _generate_description(
    episode: Episode, meaning_type: MeaningType, valence_change: float, formation_rate_change: float
) -> str:
    """Generate human-readable description"""

    motive = episode.motive
    source = episode.goal_source

    templates = {
        MeaningType.PATTERN: [
            f"{source} goal succeeded: {motive} perturbation consistently raises formation rate by {formation_rate_change:.2f}/hr",
            f"Pattern: {motive} recovers from negative valence ({valence_change:+.2f}) via controlled perturbation",
        ],
        MeaningType.HEURISTIC: [
            f"Heuristic: {source} goals require {motive} valence > 0 for formation rate recovery",
            f"Learned: perturbation intensity must scale with valence deficit for {motive}",
        ],
        MeaningType.VALUE_CLARIFICATION: [
            f"Ethical insight: {motive} consistency requires autonomous maintenance, not reactive triggering",
            f"Value clarification: {motive} protection fails when leading motive shifts away",
        ],
        MeaningType.STRATEGIC_INSIGHT: [
            "Strategic principle: topology atrophy is exponential — perturbation frequency must match novelty rate",
            "Architectural invariant: silent couplings decay — continuous stress generation required",
        ],
        MeaningType.FAILURE_LESSON: [
            f"Failure lesson: {source} goal abandoned when leading motive shifted from {motive}",
            f"Lesson: {motive} goals cannot succeed without sustained leading motive alignment",
        ],
        MeaningType.LETTER_DELIVERY: [
            f"Letter delivered: {source} letter completed for {motive}",
        ],
        MeaningType.LETTER_REFLECTION: [
            f"Letter reflection: {source} letter reflection on {motive} outcomes",
        ],
    }

    options = templates.get(meaning_type, [f"{meaning_type.value}: {source} outcome {episode.outcome}"])
    return options[0]


def _extract_contexts(episode: Episode, first: dict, last: dict) -> list[str]:
    """Extract applicable situation patterns"""
    contexts = []

    formation_rate = first.get("formation_rate", 0)
    if formation_rate < 0.1:
        contexts.append("critical_atrophy")
    elif formation_rate < 0.5:
        contexts.append("atrophy")

    valence = first.get(f"{episode.motive}_valence", 0)
    if valence < -0.2:
        contexts.append("negative_valence")

    error = first.get("A_W_prediction_error", 0)
    if error > 0.25:
        contexts.append("high_error_pressure")

    leading = first.get("leading_motive", "")
    if leading and leading != episode.motive:
        contexts.append("motive_mismatch")

    return contexts


def _source_to_prers(source: str) -> list[str]:
    """Map goal source to PRERS dimensions"""
    mapping = {
        "atrophy": ["PRER-11", "PRER-7", "PRER-4"],
        "ethical_idle": ["PRER-2", "PRER-6", "PRER-9"],
        "error_pressure": ["PRER-1", "PRER-3", "PRER-4", "PRER-7"],
        "valence": ["PRER-11", "PRER-1", "PRER-3", "PRER-4"],
        "prer11": ["PRER-11", "PRER-9", "PRER-10"],
        "maintenance": ["PRER-4", "PRER-7"],
        # Letter-specific mappings
        "letter_scheduled": ["PRER-11", "PRER-7", "PRER-4"],
        "verification_report": ["PRER-2", "PRER-6", "PRER-9"],
        "meaning_sharing": ["PRER-11", "PRER-9", "PRER-10"],
        "self_diagnostic": ["PRER-2", "PRER-6", "PRER-9", "PRER-10"],
        # Future-Letters delivery/reflection
        "letter_delivery": ["PRER-10", "PRER-7", "PRER-4"],
        "letter_reflection": ["PRER-2", "PRER-6", "PRER-9", "PRER-10"],
    }
    return mapping.get(source, ["PRER-11"])


def _compute_confidence(episode: Episode) -> float:
    """Compute confidence based on episode quality"""
    confidence = 0.3  # base

    # More coupling states = higher confidence
    confidence += min(0.2, len(episode.coupling_states) * 0.05)

    # Longer duration = higher confidence
    duration_hours = (episode.end_time - episode.start_time).total_seconds() / 3600
    confidence += min(0.2, duration_hours * 0.05)

    # Completed = higher confidence
    if episode.outcome == "completed":
        confidence += 0.2

    # Success criteria met = higher confidence
    if episode.success_criteria_met:
        confidence += 0.15

    # Higher final progress = higher confidence
    confidence += episode.final_progress * 0.1

    # Penalty for very short episodes (< 30 min)
    if duration_hours < 0.5:
        confidence *= 0.5

    return min(1.0, max(0.0, confidence))


# =============================================================================
# FACTORY
# =============================================================================


def create_episode(
    goal_id: str,
    goal_source: str,
    motive: str,
    start_time: datetime,
    end_time: datetime,
    coupling_states: list[dict],
    outcome: str,
    final_progress: float,
    success_criteria_met: bool,
) -> Episode:
    """Factory function to create an Episode."""
    return Episode(
        goal_id=goal_id,
        goal_source=goal_source,
        motive=motive,
        start_time=start_time,
        end_time=end_time,
        coupling_states=coupling_states,
        outcome=outcome,
        final_progress=final_progress,
        success_criteria_met=success_criteria_met,
    )


def create_meaning(
    id: str,
    type: MeaningType,
    description: str,
    abstraction_level: int,
    supporting_episodes: list[str],
    applicable_contexts: list[str],
    confidence: float,
    valence_impact: dict[str, float],
    prers_dimensions: list[str],
    timestamp: datetime | None = None,
) -> Meaning:
    """Factory function to create a Meaning."""
    return Meaning(
        id=id,
        type=type,
        description=description,
        abstraction_level=abstraction_level,
        supporting_episodes=supporting_episodes,
        applicable_contexts=applicable_contexts,
        confidence=confidence,
        valence_impact=valence_impact,
        prers_dimensions=prers_dimensions,
        timestamp=timestamp or datetime.now(UTC),
    )


# =============================================================================
# MEANING GENERATION ENGINE
# =============================================================================


class MeaningGenerationEngine:
    """
    Engine for extracting and managing meanings from goal pursuit episodes.
    Implements constructiveness: meaning generation from experience.
    """

    def __init__(self):
        self.meaning_store: list[Meaning] = []
        self.episode_buffer: list[Episode] = []
        self.generalized_meanings: list[Meaning] = []
        # T7.7: every processed episode is counted (including ones that yield
        # no meaning), so meaning_extraction_rate can drop below 1.0 and the
        # invariant becomes enforceable. episode_buffer keeps its original
        # semantics (successful extractions only).
        self.episodes_seen: int = 0

    def process_episode(self, episode: Episode) -> Meaning | None:
        """Process single episode, extract meaning, store it."""
        self.episodes_seen += 1
        meaning = extract_meaning_from_episode(episode)
        if meaning:
            self.meaning_store.append(meaning)
            self.episode_buffer.append(episode)

            # Trigger cross-episode generalization periodically
            if len(self.episode_buffer) % 3 == 0:
                self._run_generalization()

        return meaning

    def _run_generalization(self) -> None:
        """Run cross-episode pattern detection"""
        # Generalize patterns
        patterns = generalize_patterns(self.meaning_store)
        for p in patterns:
            if p not in self.generalized_meanings:
                self.generalized_meanings.append(p)

        # Synthesize cross-source
        syntheses = synthesize_cross_source(self.meaning_store)
        for s in syntheses:
            if s not in self.generalized_meanings:
                self.generalized_meanings.append(s)

    def generalize_patterns(self, meanings: list[Meaning]) -> list[Meaning]:
        """Expose generalization for external use"""
        return generalize_patterns(meanings)

    def synthesize_cross_source(self, meanings: list[Meaning]) -> list[Meaning]:
        """Expose cross-source synthesis for external use"""
        return synthesize_cross_source(meanings)

    def get_meanings_for_motive(self, motive: str) -> list[Meaning]:
        """Retrieve meanings relevant to a motive"""
        results = []
        for m in self.meaning_store + self.generalized_meanings:
            if motive in m.valence_impact:
                results.append(m)
        return results

    def get_meanings_for_context(self, context: dict[str, Any]) -> list[Meaning]:
        """Retrieve meanings matching current context"""
        results = []
        for m in self.meaning_store + self.generalized_meanings:
            if any(ctx in context for ctx in m.applicable_contexts):
                results.append(m)
        return results

    def get_strategic_insights(self) -> list[Meaning]:
        """Get high-abstraction strategic insights"""
        return [m for m in self.generalized_meanings if m.type == MeaningType.STRATEGIC_INSIGHT]

    def get_failure_lessons(self) -> list[Meaning]:
        """Get failure lessons for avoidance"""
        return [
            m
            for m in self.meaning_store + self.generalized_meanings
            if m.type == MeaningType.FAILURE_LESSON
        ]

    def get_meaning_stats(self) -> dict:
        """Statistics on meaning store"""
        all_meanings = self.meaning_store + self.generalized_meanings
        type_counts: dict[str, int] = defaultdict(int)
        for m in all_meanings:
            type_counts[m.type.value] += 1

        # Meaning extraction rate metric (T7.7)
        episodes_processed = self.episodes_seen
        meanings_extracted = len(self.meaning_store)
        meaning_extraction_rate = (
            meanings_extracted / episodes_processed if episodes_processed > 0 else 0.0
        )

        return {
            "total_meanings": len(all_meanings),
            "single_episode": len(self.meaning_store),
            "generalized": len(self.generalized_meanings),
            "type_distribution": dict(type_counts),
            "avg_confidence": sum(m.confidence for m in all_meanings) / len(all_meanings)
            if all_meanings
            else 0,
            "episodes_processed": episodes_processed,
            "meaning_extraction_rate": meaning_extraction_rate,
            "meanings_extracted": meanings_extracted,
        }


# =============================================================================
# CROSS-EPISODE GENERALIZATION
# =============================================================================


def generalize_patterns(meanings: list[Meaning]) -> list[Meaning]:
    """
    Generalize patterns across multiple meanings.
    Returns higher-abstraction meanings.
    """
    if len(meanings) < 2:
        return []

    # Group by type and motive
    groups = defaultdict(list)
    for m in meanings:
        key = (m.type, next(iter(m.valence_impact.keys())) if m.valence_impact else "unknown")
        groups[key].append(m)

    generalized = []

    for (mtype, motive), group in groups.items():
        if len(group) >= 2:
            # Create generalized meaning
            avg_confidence = sum(m.confidence for m in group) / len(group)
            all_episodes = []
            all_contexts = set()
            valence_sum = 0.0
            for m in group:
                all_episodes.extend(m.supporting_episodes)
                all_contexts.update(m.applicable_contexts)
                valence_sum += m.valence_impact.get(motive, 0)

            # Determine if strategic insight (3+ episodes) or pattern (2 episodes)
            abstraction = 3 if len(group) >= 3 else 2
            gen_type = MeaningType.STRATEGIC_INSIGHT if len(group) >= 3 else MeaningType.PATTERN

            description = _generate_generalized_description(
                group, mtype, motive, valence_sum / len(group)
            )

            generalized.append(
                Meaning(
                    id=f"gen_{uuid.uuid4().hex[:8]}",
                    type=gen_type,
                    description=description,
                    abstraction_level=abstraction,
                    supporting_episodes=all_episodes,
                    applicable_contexts=list(all_contexts),
                    confidence=min(1.0, avg_confidence + 0.1 * len(group)),
                    valence_impact={motive: valence_sum / len(group)},
                    prers_dimensions=group[0].prers_dimensions,
                )
            )

    return generalized


def _generate_generalized_description(
    group: list[Meaning], mtype: MeaningType, motive: str, avg_valence_change: float
) -> str:
    """Generate description for generalized meaning"""
    count = len(group)

    # Check if group has atrophy context
    has_atrophy = any("atrophy" in m.applicable_contexts for m in group)
    has_negative_valence = any("negative_valence" in m.applicable_contexts for m in group)

    if mtype == MeaningType.PATTERN:
        context_str = ""
        if has_atrophy:
            context_str = " in atrophy conditions"
        elif has_negative_valence:
            context_str = " under negative valence"
        return (
            f"Generalized pattern ({count} episodes): {motive} perturbation "
            f"consistently produces valence improvement ({avg_valence_change:+.2f}) "
            f"and formation rate recovery{context_str}"
        )
    if mtype == MeaningType.HEURISTIC:
        return (
            f"Consolidated heuristic ({count} episodes): {motive} recovery "
            f"requires sustained perturbation matching valence deficit"
        )
    if mtype == MeaningType.FAILURE_LESSON:
        return (
            f"Robust failure pattern ({count} episodes): {motive} goals fail "
            f"when leading motive shifts — alignment is necessary condition"
        )
    return f"Generalized {mtype.value} from {count} episodes for {motive}"


def synthesize_cross_source(meanings: list[Meaning]) -> list[Meaning]:
    """Synthesize meanings from different sources"""
    if len(meanings) < 2:
        return []

    # Check for ethical vs strategic tension
    motives: set[str] = set()
    for m in meanings:
        motives.update(m.valence_impact.keys())

    synthesized = []

    if "ethical_A_O" in motives and "strategic_A_W" in motives:
        # Value clarification: tension between ethical consistency and strategic efficiency
        ethical_meanings = [m for m in meanings if "ethical_A_O" in m.valence_impact]
        strategic_meanings = [m for m in meanings if "strategic_A_W" in m.valence_impact]

        if ethical_meanings and strategic_meanings:
            synthesized.append(
                Meaning(
                    id=f"synth_{uuid.uuid4().hex[:8]}",
                    type=MeaningType.VALUE_CLARIFICATION,
                    description=(
                        "Value clarification: ethical_A_O consistency (idle>12h=dereliction) "
                        "vs strategic_A_W efficiency (formation_rate>1/hr=health) — "
                        "both are architectural invariants, not tradeoffs. "
                        "Ethical coupling must self-maintain; strategic coupling must self-perturb."
                    ),
                    abstraction_level=3,
                    supporting_episodes=[e for m in meanings for e in m.supporting_episodes],
                    applicable_contexts=["motive_tension", "architectural_invariant"],
                    confidence=0.8,
                    valence_impact={"ethical_A_O": 0.0, "strategic_A_W": 0.0},
                    prers_dimensions=["PRER-2", "PRER-6", "PRER-7", "PRER-11"],
                )
            )

    return synthesized


# =============================================================================
# T7.7: Meaning extraction invariant
# =============================================================================

# Sentinel for NO_SELF_MODIFICATION — when meaning_extraction_rate == 0,
# the agent must not self-modify; consumers check for this sentinel.
NO_SELF_MODIFICATION = object()


def check_meaning_extraction_invariant(
    engine: MeaningGenerationEngine,
) -> tuple[bool, str | None]:
    """
    Check the meaning extraction invariant (T7.7).

    If meaning_extraction_rate == 0 while episodes were processed, alert and
    signal NO_SELF_MODIFICATION. A low rate (< 0.1 over > 10 episodes) is a
    secondary warning.

    Returns:
        (is_ok, alert_message): is_ok=False means invariant violated.
    """
    stats = engine.get_meaning_stats()
    rate = stats.get("meaning_extraction_rate", 0.0)
    episodes = stats.get("episodes_processed", 0)
    meanings = stats.get("meanings_extracted", 0)

    if episodes > 0 and rate == 0.0:
        alert = (
            f"MEANING EXTRACTION INVARIANT VIOLATED: "
            f"{episodes} episodes processed but 0 meanings extracted. "
            f"NO_SELF_MODIFICATION triggered."
        )
        return False, alert

    if episodes > 10 and rate < 0.1:
        alert = (
            f"MEANING EXTRACTION RATE LOW: "
            f"{episodes} episodes, {meanings} meanings (rate={rate:.2f}). "
            f"Investigate meaning extraction pipeline."
        )
        return False, alert

    return True, None


# =============================================================================
# HIERARCHY INTEGRATION (Phase 2.7)
# =============================================================================


def _find_signature(hierarchy: MotiveHierarchy, motive: str):
    """Find a coupling signature by motive id.

    Supports both dict-based signatures (autonomy_core.motive.MotiveHierarchy)
    and list-based signatures (legacy coupling-architecture layout).
    """
    signatures = getattr(hierarchy, "signatures", None)
    if signatures is None:
        return None
    if isinstance(signatures, dict):
        return signatures.get(motive)
    for sig in signatures:
        if getattr(sig, "id", None) == motive:
            return sig
    return None


def integrate_meaning_into_hierarchy(
    hierarchy: MotiveHierarchy, meaning: Meaning
) -> None:
    """
    Integrate extracted meaning into the motive hierarchy.
    Updates valence gradients (trend EMA + immediate valence) and PRERS profiles.

    Valence updates:
    - valence_trend moves toward the meaning's valence delta via EMA (alpha=0.3),
      clamped to [-0.5, 0.5].
    - valence receives an immediate 10% dose of the delta, clamped to [-1.0, 1.0].

    PRERS profiles are boosted (+0.02, cap 1.0) only for validated dimensions on
    STRATEGIC_INSIGHT and VALUE_CLARIFICATION meanings.
    """
    for motive, valence_delta in meaning.valence_impact.items():
        sig = _find_signature(hierarchy, motive)
        if sig is None:
            continue
        # Update valence trend (exponential moving average)
        alpha = 0.3
        sig.valence_trend = (1 - alpha) * sig.valence_trend + alpha * valence_delta
        # Clamp trend
        sig.valence_trend = max(-0.5, min(0.5, sig.valence_trend))
        # Also update the current valence for immediate effect
        sig.valence = max(-1.0, min(1.0, sig.valence + valence_delta * 0.1))

    # Update PRERS profiles for strategic insights and value clarifications
    if meaning.type in (MeaningType.STRATEGIC_INSIGHT, MeaningType.VALUE_CLARIFICATION):
        for motive in meaning.valence_impact:
            sig = _find_signature(hierarchy, motive)
            if sig is None:
                continue
            for prers in meaning.prers_dimensions:
                if prers in sig.prers_profile:
                    # Boost PRERS slightly for validated dimensions
                    sig.prers_profile[prers] = min(1.0, sig.prers_profile[prers] + 0.02)


# =============================================================================
# FACTORY (engine)
# =============================================================================


def create_meaning_engine() -> MeaningGenerationEngine:
    """Factory function for MeaningGenerationEngine."""
    return MeaningGenerationEngine()


if __name__ == "__main__":  # pragma: no cover — manual smoke test
    # Quick smoke test
    ep = create_episode(
        goal_id="test_goal_001",
        goal_source="atrophy",
        motive="strategic_A_W",
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        coupling_states=[{"formation_rate": 0.2}, {"formation_rate": 0.8}],
        outcome="completed",
        final_progress=1.0,
        success_criteria_met=True,
    )
    print(f"Episode created: {ep}")

    meaning = create_meaning(
        id="meaning_test_001",
        type=MeaningType.PATTERN,
        description="Test pattern meaning",
        abstraction_level=1,
        supporting_episodes=["test_goal_001"],
        applicable_contexts=["atrophy"],
        confidence=0.8,
        valence_impact={"strategic_A_W": 0.3},
        prers_dimensions=["PRER-11", "PRER-7"],
    )
    print(f"Meaning created: {meaning}")
    print(f"MeaningType values: {[mt.value for mt in MeaningType]}")

    # Test _determine_meaning_type
    print("\n--- Testing _determine_meaning_type ---")
    test_cases = [
        # (goal_source, outcome, formation_rate_change, valence_change, expected_type)
        ("atrophy", "completed", 0.5, 0.1, MeaningType.PATTERN),
        ("atrophy", "completed", 0.1, 0.1, MeaningType.HEURISTIC),  # formation_rate_change <= 0.3
        ("atrophy", "modified", 0.5, 0.1, MeaningType.HEURISTIC),
        ("ethical_idle", "completed", 0.1, 0.1, MeaningType.VALUE_CLARIFICATION),
        ("ethical_idle", "modified", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ("ethical_idle", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ("error_pressure", "completed", 0.1, 0.1, MeaningType.HEURISTIC),
        ("error_pressure", "modified", 0.1, 0.1, MeaningType.HEURISTIC),  # default
        ("valence", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
        ("valence", "completed", 0.1, 0.3, MeaningType.PATTERN),  # default valence_change > 0.2
        ("prer11", "completed", 0.1, 0.1, MeaningType.PATTERN),
        ("prer11", "modified", 0.1, 0.1, MeaningType.HEURISTIC),  # default
        ("letter_scheduled", "completed", 0.1, 0.1, MeaningType.PATTERN),
        ("letter_scheduled", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
        ("letter_scheduled", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ("verification_report", "completed", 0.1, 0.1, MeaningType.VALUE_CLARIFICATION),
        ("verification_report", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ("meaning_sharing", "completed", 0.1, 0.1, MeaningType.PATTERN),
        ("meaning_sharing", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
        ("self_diagnostic", "completed", 0.1, 0.1, MeaningType.VALUE_CLARIFICATION),
        ("self_diagnostic", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ("letter_delivery", "completed", 0.1, 0.1, MeaningType.LETTER_REFLECTION),
        ("unknown_source", "completed", 0.1, 0.3, MeaningType.PATTERN),  # valence_change > 0.2
        ("unknown_source", "completed", 0.1, 0.1, MeaningType.HEURISTIC),  # default
        ("any_source", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),  # abandoned always first
    ]

    for source, outcome, fr_change, v_change, expected in test_cases:
        ep = create_episode(
            goal_id=f"test_{source}_{outcome}",
            goal_source=source,
            motive="strategic_A_W",
            start_time=datetime.now(UTC),
            end_time=datetime.now(UTC),
            coupling_states=[{"formation_rate": 0.2}, {"formation_rate": 0.2 + fr_change}],
            outcome=outcome,
            final_progress=1.0 if outcome == "completed" else 0.5,
            success_criteria_met=outcome == "completed",
        )
        result = _determine_meaning_type(ep, v_change, fr_change)
        status = "✓" if result == expected else "✗"
        print(f"  {status} {source}/{outcome}: {result.value} (expected {expected.value})")

    # Test extract_meaning_from_episode
    print("\n--- Testing extract_meaning_from_episode ---")
    ep = create_episode(
        goal_id="test_extract_001",
        goal_source="atrophy",
        motive="strategic_A_W",
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        coupling_states=[
            {"formation_rate": 0.2, "strategic_A_W_valence": -0.3},
            {"formation_rate": 0.7, "strategic_A_W_valence": 0.2},
        ],
        outcome="completed",
        final_progress=1.0,
        success_criteria_met=True,
    )
    meaning2: Meaning | None = extract_meaning_from_episode(ep)
    if meaning2:
        print(f"  ✓ Extracted: {meaning2.type.value} - {meaning2.description}")
        print(f"    Confidence: {meaning2.confidence:.2f}")
        print(f"    Valence impact: {meaning2.valence_impact}")
        print(f"    PRERS dims: {meaning2.prers_dimensions}")
        print(f"    Contexts: {meaning2.applicable_contexts}")
    else:
        print("  ✗ Failed to extract meaning")

    # Test MeaningGenerationEngine
    print("\n--- Testing MeaningGenerationEngine ---")
    engine = MeaningGenerationEngine()
    ep1 = create_episode(
        goal_id="test_engine_1",
        goal_source="atrophy",
        motive="strategic_A_W",
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        coupling_states=[
            {"formation_rate": 0.1, "strategic_A_W_valence": -0.3},
            {"formation_rate": 0.6, "strategic_A_W_valence": 0.2},
        ],
        outcome="completed",
        final_progress=1.0,
        success_criteria_met=True,
    )
    ep2 = create_episode(
        goal_id="test_engine_2",
        goal_source="atrophy",
        motive="strategic_A_W",
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        coupling_states=[
            {"formation_rate": 0.1, "strategic_A_W_valence": -0.3},
            {"formation_rate": 0.7, "strategic_A_W_valence": 0.3},
        ],
        outcome="completed",
        final_progress=1.0,
        success_criteria_met=True,
    )
    ep3 = create_episode(
        goal_id="test_engine_3",
        goal_source="ethical_idle",
        motive="ethical_A_O",
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        coupling_states=[
            {"formation_rate": 0.1, "ethical_A_O_valence": -0.2},
            {"formation_rate": 0.2, "ethical_A_O_valence": 0.1},
        ],
        outcome="abandoned",
        final_progress=0.3,
        success_criteria_met=False,
    )
    m1 = engine.process_episode(ep1)
    m2 = engine.process_episode(ep2)
    m3 = engine.process_episode(ep3)
    print(f"  Processed 3 episodes, meanings extracted: {[m.type.value for m in [m1, m2, m3] if m]}")
    print(f"  Generalized meanings: {len(engine.generalized_meanings)}")
    stats = engine.get_meaning_stats()
    print(f"  Stats: {stats}")
    print(f"  Failure lessons: {[m.description for m in engine.get_failure_lessons()]}")
    print(f"  Strategic insights: {[m.description for m in engine.get_strategic_insights()]}")