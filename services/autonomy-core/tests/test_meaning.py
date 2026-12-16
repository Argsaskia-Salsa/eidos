#!/usr/bin/env python3
"""
test_meaning — Unit + integration tests for autonomy_core.meaning.

Phase 2.9 (unit tests: extraction, generalization, synthesis, confidence
scoring) and Phase 2.10 (integration: episode → meaning → hierarchy valence
update) of the coupling-architecture → eidos migration.
"""

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from autonomy_core.motive import CouplingSignature, MotiveHierarchy
from autonomy_core.meaning import (
    NO_SELF_MODIFICATION,
    Episode,
    Meaning,
    MeaningGenerationEngine,
    MeaningType,
    _compute_confidence,
    _compute_prediction_error_change,
    _determine_meaning_type,
    _generate_description,
    _source_to_prers,
    check_meaning_extraction_invariant,
    create_episode,
    create_meaning,
    create_meaning_engine,
    extract_meaning_from_episode,
    generalize_patterns,
    integrate_meaning_into_hierarchy,
    synthesize_cross_source,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BASE_START = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def make_episode(
    goal_id: str = "goal_1",
    goal_source: str = "atrophy",
    motive: str = "strategic_A_W",
    outcome: str = "completed",
    coupling_states: list[dict] | None = None,
    duration_hours: float = 2.0,
    final_progress: float = 1.0,
    success_criteria_met: bool = True,
) -> Episode:
    """Build an Episode with sane defaults."""
    if coupling_states is None:
        coupling_states = [
            {"formation_rate": 0.2, f"{motive}_valence": -0.3},
            {"formation_rate": 0.7, f"{motive}_valence": 0.2},
        ]
    return Episode(
        goal_id=goal_id,
        goal_source=goal_source,
        motive=motive,
        start_time=BASE_START,
        end_time=BASE_START + timedelta(hours=duration_hours),
        coupling_states=coupling_states,
        outcome=outcome,
        final_progress=final_progress,
        success_criteria_met=success_criteria_met,
    )


def make_meaning(
    meaning_id: str = "m1",
    mtype: MeaningType = MeaningType.PATTERN,
    motive: str = "strategic_A_W",
    valence_impact: dict[str, float] | None = None,
    confidence: float = 0.7,
    contexts: list[str] | None = None,
    episodes: list[str] | None = None,
    abstraction: int = 1,
    prers: list[str] | None = None,
) -> Meaning:
    """Build a Meaning with sane defaults."""
    return Meaning(
        id=meaning_id,
        type=mtype,
        description=f"test {mtype.value}",
        abstraction_level=abstraction,
        supporting_episodes=episodes if episodes is not None else ["ep_1"],
        applicable_contexts=contexts if contexts is not None else ["atrophy"],
        confidence=confidence,
        valence_impact=(
            valence_impact if valence_impact is not None else {motive: 0.3}
        ),
        prers_dimensions=prers if prers is not None else ["PRER-11"],
    )


class StubSignature:
    """Duck-typed coupling signature for hierarchy integration tests."""

    def __init__(
        self,
        sig_id: str,
        valence: float = 0.0,
        valence_trend: float = 0.0,
        prers_profile: dict[str, float] | None = None,
    ):
        self.id = sig_id
        self.valence = valence
        self.valence_trend = valence_trend
        self.prers_profile = prers_profile if prers_profile is not None else {}


class StubHierarchy(MotiveHierarchy):
    """Minimal hierarchy stub; signatures may be dict- or list-based.

    Subclasses the real MotiveHierarchy (bypassing its loader) so integration
    helpers can be exercised without SOULManager/CouplingMonitor.
    """

    def __init__(self, signatures):
        self.signatures = signatures


# ---------------------------------------------------------------------------
# 2.1 — MeaningType enum
# ---------------------------------------------------------------------------


class TestMeaningType:
    def test_all_seven_members_present(self):
        values = {mt.value for mt in MeaningType}
        assert values == {
            "pattern",
            "heuristic",
            "value_clarification",
            "strategic_insight",
            "failure_lesson",
            "letter_delivery",
            "letter_reflection",
        }

    def test_str_enum_behavior(self):
        assert MeaningType.PATTERN == "pattern"
        assert isinstance(MeaningType.PATTERN, str)
        assert MeaningType("pattern") is MeaningType.PATTERN


# ---------------------------------------------------------------------------
# 2.2 — Episode and Meaning dataclasses
# ---------------------------------------------------------------------------


class TestDataclasses:
    def test_episode_fields_roundtrip(self):
        ep = make_episode(goal_id="g42", goal_source="valence", motive="adaptive_A_A")
        assert ep.goal_id == "g42"
        assert ep.goal_source == "valence"
        assert ep.motive == "adaptive_A_A"
        assert len(ep.coupling_states) == 2

    def test_meaning_default_timestamp_is_utc_aware(self):
        m = create_meaning(
            id="m_t",
            type=MeaningType.HEURISTIC,
            description="d",
            abstraction_level=1,
            supporting_episodes=["e"],
            applicable_contexts=[],
            confidence=0.5,
            valence_impact={"strategic_A_W": 0.1},
            prers_dimensions=["PRER-11"],
        )
        assert m.timestamp.tzinfo is not None
        assert m.timestamp.utcoffset() == timedelta(0)

    def test_meaning_explicit_timestamp_kept(self):
        ts = datetime(2026, 1, 1, tzinfo=UTC)
        m = make_meaning()
        m.timestamp = ts
        assert m.timestamp == ts


# ---------------------------------------------------------------------------
# 2.3 — extract_meaning_from_episode
# ---------------------------------------------------------------------------


class TestFactories:
    def test_create_episode_factory(self):
        ep = create_episode(
            goal_id="f1",
            goal_source="atrophy",
            motive="strategic_A_W",
            start_time=BASE_START,
            end_time=BASE_START + timedelta(hours=1),
            coupling_states=[{"formation_rate": 0.2}, {"formation_rate": 0.5}],
            outcome="completed",
            final_progress=0.8,
            success_criteria_met=True,
        )
        assert isinstance(ep, Episode)
        assert ep.goal_id == "f1"
        assert ep.final_progress == 0.8
        assert ep.motive == "strategic_A_W"

    def test_create_meaning_factory_with_timestamp(self):
        ts = datetime(2026, 5, 1, tzinfo=UTC)
        m = create_meaning(
            id="f2",
            type=MeaningType.HEURISTIC,
            description="d",
            abstraction_level=2,
            supporting_episodes=["e1"],
            applicable_contexts=["atrophy"],
            confidence=0.6,
            valence_impact={"strategic_A_W": 0.1},
            prers_dimensions=["PRER-11"],
            timestamp=ts,
        )
        assert isinstance(m, Meaning)
        assert m.timestamp == ts
        assert m.abstraction_level == 2


class TestExtractMeaning:
    def test_returns_none_with_zero_states(self):
        ep = make_episode(coupling_states=[])
        assert extract_meaning_from_episode(ep) is None

    def test_returns_none_with_one_state(self):
        ep = make_episode(coupling_states=[{"formation_rate": 0.2}])
        assert extract_meaning_from_episode(ep) is None

    def test_valence_change_computed_from_first_to_last(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.2, "strategic_A_W_valence": -0.3},
                {"formation_rate": 0.5, "strategic_A_W_valence": 0.2},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        # atrophy + completed + fr_change 0.3 (not > 0.3) -> falls through to default
        assert m.valence_impact == {"strategic_A_W": 0.5}

    def test_valence_change_zero_without_valence_keys(self):
        ep = make_episode(
            goal_source="prer11",
            coupling_states=[{"formation_rate": 0.2}, {"formation_rate": 0.4}],
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.valence_impact == {"strategic_A_W": 0.0}

    def test_failure_lesson_valence_impact_is_negative(self):
        ep = make_episode(outcome="abandoned")
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.type == MeaningType.FAILURE_LESSON
        delta = m.valence_impact["strategic_A_W"]
        assert delta < 0
        # actual valence change was +0.5 -> impact is -abs(0.5) = -0.5
        assert delta == pytest.approx(-0.5)

    def test_failure_lesson_zero_valence_change_uses_default(self):
        ep = make_episode(
            goal_source="prer11",
            outcome="abandoned",
            coupling_states=[{"formation_rate": 0.2}, {"formation_rate": 0.4}],
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.valence_impact == {"strategic_A_W": -0.3}

    def test_abstraction_level_single_episode(self):
        m = extract_meaning_from_episode(make_episode())
        assert m is not None
        assert m.abstraction_level == 1

    def test_supporting_episode_is_goal_id(self):
        ep = make_episode(goal_id="goal_X")
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.supporting_episodes == ["goal_X"]

    def test_meaning_id_prefixed(self):
        m = extract_meaning_from_episode(make_episode())
        assert m is not None
        assert m.id.startswith("meaning_")

    def test_description_nonempty_and_references_source(self):
        ep = make_episode(goal_source="error_pressure")
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.description
        assert isinstance(m.description, str)

    def test_prediction_error_change_branches(self):
        first = {"A_W_prediction_error": 0.1, "A_O_prediction_error": 0.2, "A_A_signature_drift": 0.3}
        last = {"A_W_prediction_error": 0.4, "A_O_prediction_error": 0.5, "A_A_signature_drift": 0.6}
        assert _compute_prediction_error_change(first, last, "atrophy") == pytest.approx(0.3)
        assert _compute_prediction_error_change(first, last, "error_pressure") == pytest.approx(0.3)
        assert _compute_prediction_error_change(first, last, "ethical_idle") == pytest.approx(0.3)
        assert _compute_prediction_error_change(first, last, "valence") == pytest.approx(0.3)
        assert _compute_prediction_error_change(first, last, "unknown_source") == 0.0
        assert _compute_prediction_error_change({}, {}, "atrophy") == 0.0


# ---------------------------------------------------------------------------
# 2.3 — _generate_description template matching
# ---------------------------------------------------------------------------


class TestGenerateDescription:
    @pytest.mark.parametrize(
        ("mtype", "motive", "source", "valence_change", "fr_change", "expected_substrings"),
        [
            # PATTERN uses first template: source, motive, fr_change
            (
                MeaningType.PATTERN,
                "strategic_A_W",
                "atrophy",
                0.5,
                0.3,
                ["atrophy goal succeeded", "strategic_A_W perturbation", "0.30/hr"],
            ),
            # HEURISTIC uses first template: source, motive
            (
                MeaningType.HEURISTIC,
                "ethical_A_O",
                "error_pressure",
                -0.2,
                0.1,
                ["Heuristic: error_pressure goals require ethical_A_O valence > 0"],
            ),
            # VALUE_CLARIFICATION uses first template: motive
            (
                MeaningType.VALUE_CLARIFICATION,
                "ethical_A_O",
                "ethical_idle",
                0.3,
                0.0,
                ["Ethical insight: ethical_A_O consistency requires autonomous maintenance"],
            ),
            # STRATEGIC_INSIGHT uses first fixed template
            (
                MeaningType.STRATEGIC_INSIGHT,
                "adaptive_A_A",
                "unknown",
                0.0,
                0.0,
                ["Strategic principle: topology atrophy is exponential"],
            ),
            # FAILURE_LESSON uses first template: source, motive
            (
                MeaningType.FAILURE_LESSON,
                "pattern_A_W",
                "valence",
                -0.5,
                0.0,
                ["Failure lesson: valence goal abandoned when leading motive shifted from pattern_A_W"],
            ),
            # LETTER_DELIVERY template
            (
                MeaningType.LETTER_DELIVERY,
                "exploratory_A_W",
                "letter_scheduled",
                0.0,
                0.0,
                ["Letter delivered: letter_scheduled letter completed for exploratory_A_W"],
            ),
            # LETTER_REFLECTION template
            (
                MeaningType.LETTER_REFLECTION,
                "ethical_A_O",
                "letter_delivery",
                0.0,
                0.0,
                ["Letter reflection: letter_delivery letter reflection on ethical_A_O outcomes"],
            ),
        ],
    )
    def test_templates(
        self, mtype, motive, source, valence_change, fr_change, expected_substrings
    ):
        ep = make_episode(goal_source=source, motive=motive)
        desc = _generate_description(ep, mtype, valence_change, fr_change)
        for substr in expected_substrings:
            assert substr in desc, f"Expected '{substr}' in description: {desc}"

    def test_default_fallback_for_unknown_type(self):
        # Using a MeaningType not in templates dict (should not happen with StrEnum,
        # but testing defensive fallback)
        class FakeType(str):
            value = "fake_type"
        ep = make_episode(goal_source="custom_source", motive="custom_motive")
        desc = _generate_description(ep, FakeType(), 0.1, 0.1)
        assert "fake_type: custom_source outcome completed" in desc


# ---------------------------------------------------------------------------
# 2.4 — Meaning type determination (outcome + source based)
# ---------------------------------------------------------------------------


class TestDetermineMeaningType:
    @pytest.mark.parametrize(
        ("source", "outcome", "fr_change", "valence_change", "expected"),
        [
            ("atrophy", "completed", 0.5, 0.1, MeaningType.PATTERN),
            ("atrophy", "completed", 0.1, 0.1, MeaningType.HEURISTIC),
            ("atrophy", "modified", 0.5, 0.1, MeaningType.HEURISTIC),
            ("ethical_idle", "completed", 0.1, 0.1, MeaningType.VALUE_CLARIFICATION),
            ("ethical_idle", "modified", 0.1, 0.1, MeaningType.FAILURE_LESSON),
            ("ethical_idle", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
            ("error_pressure", "completed", 0.1, 0.1, MeaningType.HEURISTIC),
            ("error_pressure", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
            ("valence", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
            ("valence", "completed", 0.1, 0.3, MeaningType.PATTERN),
            ("prer11", "completed", 0.1, 0.1, MeaningType.PATTERN),
            ("prer11", "modified", 0.1, 0.1, MeaningType.HEURISTIC),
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
            ("unknown_source", "completed", 0.1, 0.3, MeaningType.PATTERN),
            ("unknown_source", "completed", 0.1, 0.1, MeaningType.HEURISTIC),
            ("any_source", "abandoned", 0.1, 0.1, MeaningType.FAILURE_LESSON),
        ],
    )
    def test_type_table(
        self, source, outcome, fr_change, valence_change, expected
    ):
        ep = make_episode(goal_source=source, outcome=outcome)
        result = _determine_meaning_type(ep, valence_change, fr_change)
        assert result == expected

    def test_abandoned_always_wins(self):
        ep = make_episode(goal_source="letter_delivery", outcome="abandoned")
        assert (
            _determine_meaning_type(ep, 0.5, 0.5) == MeaningType.FAILURE_LESSON
        )


# ---------------------------------------------------------------------------
# 2.3 — contexts + PRERS mapping + confidence scoring
# ---------------------------------------------------------------------------


class TestContextsAndPrers:
    def test_critical_atrophy_context(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.05, "strategic_A_W_valence": 0.0},
                {"formation_rate": 0.5, "strategic_A_W_valence": 0.1},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert "critical_atrophy" in m.applicable_contexts
        assert "atrophy" not in m.applicable_contexts

    def test_atrophy_context(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.3, "strategic_A_W_valence": 0.0},
                {"formation_rate": 0.6, "strategic_A_W_valence": 0.1},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert "atrophy" in m.applicable_contexts
        assert "critical_atrophy" not in m.applicable_contexts

    def test_negative_valence_context(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.6, "strategic_A_W_valence": -0.5},
                {"formation_rate": 0.7, "strategic_A_W_valence": 0.2},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert "negative_valence" in m.applicable_contexts

    def test_high_error_pressure_context(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.6, "strategic_A_W_valence": 0.0, "A_W_prediction_error": 0.3},
                {"formation_rate": 0.7, "strategic_A_W_valence": 0.1},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert "high_error_pressure" in m.applicable_contexts

    def test_motive_mismatch_context(self):
        ep = make_episode(
            coupling_states=[
                {"formation_rate": 0.6, "strategic_A_W_valence": 0.0, "leading_motive": "ethical_A_O"},
                {"formation_rate": 0.7, "strategic_A_W_valence": 0.1},
            ]
        )
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert "motive_mismatch" in m.applicable_contexts

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("atrophy", ["PRER-11", "PRER-7", "PRER-4"]),
            ("ethical_idle", ["PRER-2", "PRER-6", "PRER-9"]),
            ("error_pressure", ["PRER-1", "PRER-3", "PRER-4", "PRER-7"]),
            ("valence", ["PRER-11", "PRER-1", "PRER-3", "PRER-4"]),
            ("prer11", ["PRER-11", "PRER-9", "PRER-10"]),
            ("maintenance", ["PRER-4", "PRER-7"]),
            ("letter_scheduled", ["PRER-11", "PRER-7"]),  # single source: config/prers_mapping.yaml
            ("verification_report", ["PRER-2", "PRER-6", "PRER-9"]),
            ("meaning_sharing", ["PRER-11", "PRER-9", "PRER-10"]),
            ("self_diagnostic", ["PRER-2", "PRER-6", "PRER-9", "PRER-10"]),
            ("letter_delivery", ["PRER-10", "PRER-7", "PRER-4"]),
            ("letter_reflection", ["PRER-2", "PRER-6", "PRER-9", "PRER-10"]),
            ("totally_unknown", ["PRER-11"]),
        ],
    )
    def test_source_to_prers_mapping(self, source, expected):
        assert _source_to_prers(source) == expected

    def test_prers_attached_to_extracted_meaning(self):
        ep = make_episode(goal_source="ethical_idle")
        m = extract_meaning_from_episode(ep)
        assert m is not None
        assert m.prers_dimensions == ["PRER-2", "PRER-6", "PRER-9"]


class TestConfidenceScoring:
    def test_standard_episode_confidence(self):
        # 0.3 base + 0.1 states + 0.1 duration + 0.2 completed + 0.15 success + 0.1 progress
        ep = make_episode(duration_hours=2.0, final_progress=1.0, success_criteria_met=True)
        assert _compute_confidence(ep) == pytest.approx(0.95)

    def test_clamped_at_one(self):
        ep = make_episode(
            duration_hours=10.0,
            final_progress=1.0,
            success_criteria_met=True,
            coupling_states=[{"formation_rate": 0.2}] * 10,
        )
        assert _compute_confidence(ep) == pytest.approx(1.0)

    def test_short_episode_penalty(self):
        # 0.3 + 0.1 + 0.02 + 0.2 + 0.15 + 0.1 = 0.87, then * 0.5 for < 30 min
        ep = make_episode(duration_hours=0.4, final_progress=1.0, success_criteria_met=True)
        assert _compute_confidence(ep) == pytest.approx(0.435)

    def test_incomplete_episode_lower_confidence(self):
        ep = make_episode(
            duration_hours=2.0,
            final_progress=0.5,
            success_criteria_met=False,
            outcome="modified",
        )
        # 0.3 + 0.1 + 0.1 + 0 + 0 + 0.05
        assert _compute_confidence(ep) == pytest.approx(0.55)

    def test_confidence_bounded_zero_one(self):
        ep = make_episode(duration_hours=0.0)
        conf = _compute_confidence(ep)
        assert 0.0 <= conf <= 1.0


# ---------------------------------------------------------------------------
# 2.5 — Cross-episode generalization and synthesis
# ---------------------------------------------------------------------------


class TestGeneralizePatterns:
    def test_returns_empty_for_fewer_than_two(self):
        assert generalize_patterns([]) == []
        assert generalize_patterns([make_meaning()]) == []

    def test_two_same_type_motive_generalizes_to_pattern(self):
        meanings = [
            make_meaning(meaning_id="a", valence_impact={"strategic_A_W": 0.4}, confidence=0.6, episodes=["e1"]),
            make_meaning(meaning_id="b", valence_impact={"strategic_A_W": 0.2}, confidence=0.8, episodes=["e2"]),
        ]
        result = generalize_patterns(meanings)
        assert len(result) == 1
        gen = result[0]
        assert gen.type == MeaningType.PATTERN
        assert gen.abstraction_level == 2
        assert set(gen.supporting_episodes) == {"e1", "e2"}
        # avg confidence 0.7 + 0.1 * 2
        assert gen.confidence == pytest.approx(0.9)
        # mean valence impact
        assert gen.valence_impact == {"strategic_A_W": pytest.approx(0.3)}
        assert gen.id.startswith("gen_")

    def test_three_meanings_generalizes_to_strategic_insight(self):
        meanings = [
            make_meaning(meaning_id=f"m{i}", valence_impact={"strategic_A_W": 0.3}, episodes=[f"e{i}"])
            for i in range(3)
        ]
        result = generalize_patterns(meanings)
        assert len(result) == 1
        assert result[0].type == MeaningType.STRATEGIC_INSIGHT
        assert result[0].abstraction_level == 3

    def test_distinct_motives_do_not_generalize(self):
        meanings = [
            make_meaning(meaning_id="a", motive="strategic_A_W", valence_impact={"strategic_A_W": 0.3}),
            make_meaning(meaning_id="b", motive="ethical_A_O", valence_impact={"ethical_A_O": 0.3}),
        ]
        assert generalize_patterns(meanings) == []

    def test_contexts_unioned(self):
        meanings = [
            make_meaning(meaning_id="a", contexts=["atrophy"]),
            make_meaning(meaning_id="b", contexts=["negative_valence", "atrophy"]),
        ]
        result = generalize_patterns(meanings)
        assert set(result[0].applicable_contexts) == {"atrophy", "negative_valence"}

    def test_generalized_description_mentions_atrophy(self):
        meanings = [
            make_meaning(meaning_id="a", contexts=["atrophy"]),
            make_meaning(meaning_id="b", contexts=["atrophy"]),
        ]
        result = generalize_patterns(meanings)
        assert "atrophy conditions" in result[0].description

    def test_heuristic_group_description(self):
        meanings = [
            make_meaning(meaning_id="a", mtype=MeaningType.HEURISTIC),
            make_meaning(meaning_id="b", mtype=MeaningType.HEURISTIC),
        ]
        result = generalize_patterns(meanings)
        assert "Consolidated heuristic" in result[0].description

    def test_failure_lesson_group_description(self):
        meanings = [
            make_meaning(meaning_id="a", mtype=MeaningType.FAILURE_LESSON),
            make_meaning(meaning_id="b", mtype=MeaningType.FAILURE_LESSON),
        ]
        result = generalize_patterns(meanings)
        assert "Robust failure pattern" in result[0].description

    def test_other_type_group_fallback_description(self):
        meanings = [
            make_meaning(meaning_id="a", mtype=MeaningType.VALUE_CLARIFICATION),
            make_meaning(meaning_id="b", mtype=MeaningType.VALUE_CLARIFICATION),
        ]
        result = generalize_patterns(meanings)
        assert "Generalized value_clarification" in result[0].description

    def test_generalized_description_negative_valence(self):
        meanings = [
            make_meaning(meaning_id="a", contexts=["negative_valence"]),
            make_meaning(meaning_id="b", contexts=["negative_valence"]),
        ]
        result = generalize_patterns(meanings)
        assert "under negative valence" in result[0].description


class TestSynthesizeCrossSource:
    def test_returns_empty_for_fewer_than_two(self):
        assert synthesize_cross_source([]) == []
        assert synthesize_cross_source([make_meaning()]) == []

    def test_no_tension_returns_empty(self):
        meanings = [
            make_meaning(meaning_id="a", valence_impact={"strategic_A_W": 0.2}),
            make_meaning(meaning_id="b", valence_impact={"strategic_A_W": 0.3}),
        ]
        assert synthesize_cross_source(meanings) == []

    def test_ethical_strategic_tension_synthesizes_value_clarification(self):
        meanings = [
            make_meaning(meaning_id="a", valence_impact={"ethical_A_O": 0.2}, episodes=["e1"]),
            make_meaning(meaning_id="b", valence_impact={"strategic_A_W": 0.3}, episodes=["e2"]),
        ]
        result = synthesize_cross_source(meanings)
        assert len(result) == 1
        synth = result[0]
        assert synth.type == MeaningType.VALUE_CLARIFICATION
        assert synth.abstraction_level == 3
        assert synth.confidence == pytest.approx(0.8)
        assert set(synth.applicable_contexts) == {"motive_tension", "architectural_invariant"}
        assert set(synth.supporting_episodes) == {"e1", "e2"}
        assert synth.prers_dimensions == ["PRER-2", "PRER-6", "PRER-7", "PRER-11"]
        assert synth.valence_impact == {"ethical_A_O": 0.0, "strategic_A_W": 0.0}
        assert synth.id.startswith("synth_")


# ---------------------------------------------------------------------------
# 2.6 — MeaningGenerationEngine
# ---------------------------------------------------------------------------


class TestMeaningGenerationEngine:
    def test_create_engine_factory(self):
        engine = create_meaning_engine()
        assert isinstance(engine, MeaningGenerationEngine)
        assert engine.meaning_store == []
        assert engine.episode_buffer == []
        assert engine.generalized_meanings == []

    def test_process_episode_stores_meaning_and_episode(self):
        engine = MeaningGenerationEngine()
        ep = make_episode()
        m = engine.process_episode(ep)
        assert m is not None
        assert engine.meaning_store == [m]
        assert engine.episode_buffer == [ep]

    def test_process_episode_returns_none_for_insufficient_data(self):
        engine = MeaningGenerationEngine()
        ep = make_episode(coupling_states=[{"formation_rate": 0.2}])
        assert engine.process_episode(ep) is None
        assert engine.meaning_store == []
        assert engine.episode_buffer == []

    def test_episodes_seen_counts_failures_for_t77(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="good"))
        engine.process_episode(make_episode(goal_id="bad", coupling_states=[]))
        stats = engine.get_meaning_stats()
        assert stats["episodes_processed"] == 2
        assert stats["meanings_extracted"] == 1
        assert stats["meaning_extraction_rate"] == pytest.approx(0.5)

    def test_generalization_triggers_every_three_episodes(self):
        engine = MeaningGenerationEngine()
        for i in range(3):
            engine.process_episode(make_episode(goal_id=f"g{i}"))
        # 3 meanings of same type+motive -> one generalized PATTERN
        assert len(engine.generalized_meanings) >= 1
        assert engine.generalized_meanings[0].type in (
            MeaningType.PATTERN,
            MeaningType.STRATEGIC_INSIGHT,
        )

    def test_no_generalization_below_threshold(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g0"))
        engine.process_episode(make_episode(goal_id="g1"))
        assert engine.generalized_meanings == []

    def test_get_meanings_for_motive(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1", motive="strategic_A_W"))
        engine.process_episode(make_episode(goal_id="g2", motive="ethical_A_O", goal_source="ethical_idle"))
        assert len(engine.get_meanings_for_motive("strategic_A_W")) == 1
        assert len(engine.get_meanings_for_motive("ethical_A_O")) == 1
        assert engine.get_meanings_for_motive("adaptive_A_A") == []

    def test_get_meanings_for_context(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(
            make_episode(
                coupling_states=[
                    {"formation_rate": 0.2, "strategic_A_W_valence": -0.5},
                    {"formation_rate": 0.7, "strategic_A_W_valence": 0.2},
                ]
            )
        )
        matches = engine.get_meanings_for_context({"atrophy": True})
        assert len(matches) == 1
        assert engine.get_meanings_for_context({"unrelated": True}) == []

    def test_get_strategic_insights(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1"))
        engine.generalized_meanings.append(
            make_meaning(meaning_id="si", mtype=MeaningType.STRATEGIC_INSIGHT, abstraction=3)
        )
        assert len(engine.get_strategic_insights()) == 1

    def test_get_failure_lessons(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1", outcome="abandoned"))
        lessons = engine.get_failure_lessons()
        assert len(lessons) == 1
        assert lessons[0].type == MeaningType.FAILURE_LESSON

    def test_stats_structure_and_type_distribution(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1"))
        engine.process_episode(make_episode(goal_id="g2", outcome="abandoned"))
        stats = engine.get_meaning_stats()
        assert stats["total_meanings"] == 2
        assert stats["single_episode"] == 2
        assert stats["type_distribution"]["pattern"] == 1
        assert stats["type_distribution"]["failure_lesson"] == 1
        assert stats["avg_confidence"] > 0
        assert stats["meaning_extraction_rate"] == pytest.approx(1.0)

    def test_stats_failure_lesson_count_explicit_key(self):
        """GAP1-P1-1: get_meaning_stats() exposes failure_lesson_count for desire generation."""
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1"))
        engine.process_episode(make_episode(goal_id="g2", outcome="abandoned"))
        engine.process_episode(make_episode(goal_id="g3", outcome="abandoned"))
        stats = engine.get_meaning_stats()
        assert stats["failure_lesson_count"] == 2
        assert stats["failure_lesson_count"] == stats["type_distribution"].get(
            "failure_lesson", 0
        )

    def test_stats_failure_lesson_count_zero_when_no_failures(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1"))
        stats = engine.get_meaning_stats()
        assert stats["failure_lesson_count"] == 0

    def test_engine_instance_generalization_methods(self):
        engine = MeaningGenerationEngine()
        meanings = [
            make_meaning(meaning_id="a", valence_impact={"strategic_A_W": 0.3}),
            make_meaning(meaning_id="b", valence_impact={"strategic_A_W": 0.4}),
        ]
        assert len(engine.generalize_patterns(meanings)) == 1
        cross = [
            make_meaning(meaning_id="e", valence_impact={"ethical_A_O": 0.2}),
            make_meaning(meaning_id="s", valence_impact={"strategic_A_W": 0.3}),
        ]
        assert len(engine.synthesize_cross_source(cross)) == 1

    def test_run_generalization_adds_cross_source_synthesis(self):
        engine = MeaningGenerationEngine()
        # strategic, ethical, strategic -> buffer hits 3 -> generalization runs
        engine.process_episode(make_episode(goal_id="s1", motive="strategic_A_W"))
        engine.process_episode(
            make_episode(goal_id="e1", goal_source="ethical_idle", motive="ethical_A_O")
        )
        engine.process_episode(make_episode(goal_id="s2", motive="strategic_A_W"))
        synth = [m for m in engine.generalized_meanings if m.id.startswith("synth_")]
        assert len(synth) == 1
        assert synth[0].type == MeaningType.VALUE_CLARIFICATION

    def test_stats_empty_engine(self):
        stats = MeaningGenerationEngine().get_meaning_stats()
        assert stats["total_meanings"] == 0
        assert stats["avg_confidence"] == 0
        assert stats["meaning_extraction_rate"] == 0.0


# ---------------------------------------------------------------------------
# 2.8 — T7.7 meaning extraction invariant
# ---------------------------------------------------------------------------


class TestMeaningExtractionInvariant:
    def test_sentinel_exists(self):
        assert NO_SELF_MODIFICATION is not None

    def test_empty_engine_is_ok(self):
        engine = MeaningGenerationEngine()
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is True
        assert alert is None

    def test_zero_rate_triggers_violation_alert(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(coupling_states=[]))
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is False
        assert alert is not None
        assert "NO_SELF_MODIFICATION" in alert
        assert "INVARIANT VIOLATED" in alert

    def test_low_rate_alert(self):
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="good"))  # 1 meaning
        for i in range(10):  # 10 failures -> rate = 1/11 ≈ 0.09
            engine.process_episode(make_episode(goal_id=f"bad{i}", coupling_states=[]))
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is False
        assert alert is not None
        assert "RATE LOW" in alert

    def test_healthy_rate_is_ok(self):
        engine = MeaningGenerationEngine()
        for i in range(3):
            engine.process_episode(make_episode(goal_id=f"g{i}"))
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is True
        assert alert is None

    def test_low_rate_under_threshold_episodes_is_ok(self):
        # 5 episodes, 0 meanings would violate, but rate==0 branch fires first;
        # with 2 meanings over 5 episodes rate=0.4 -> no low-rate alert (<=10 episodes)
        engine = MeaningGenerationEngine()
        engine.process_episode(make_episode(goal_id="g1"))
        engine.process_episode(make_episode(goal_id="g2"))
        for i in range(3):
            engine.process_episode(make_episode(goal_id=f"bad{i}", coupling_states=[]))
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is True


# ---------------------------------------------------------------------------
# 2.7 — Hierarchy integration
# ---------------------------------------------------------------------------


class TestIntegrateMeaningIntoHierarchy:
    def test_valence_trend_ema_update(self):
        hierarchy = StubHierarchy({"strategic_A_W": StubSignature("strategic_A_W")})
        meaning = make_meaning(valence_impact={"strategic_A_W": 0.4})
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["strategic_A_W"]
        # trend = 0.7 * 0.0 + 0.3 * 0.4
        assert sig.valence_trend == pytest.approx(0.12)
        # valence = 0.0 + 0.1 * 0.4
        assert sig.valence == pytest.approx(0.04)

    def test_valence_trend_clamped(self):
        hierarchy = StubHierarchy({"strategic_A_W": StubSignature("strategic_A_W")})
        meaning = make_meaning(valence_impact={"strategic_A_W": 5.0})
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["strategic_A_W"]
        # trend = 0.7*0.0 + 0.3*5.0 = 1.5 -> clamped to 0.5
        assert sig.valence_trend == pytest.approx(0.5)
        # valence = 0.0 + 0.1*5.0 = 0.5 (within bounds, not clamped)
        assert sig.valence == pytest.approx(0.5)

    def test_negative_valence_clamped(self):
        hierarchy = StubHierarchy({"strategic_A_W": StubSignature("strategic_A_W", valence=-0.2)})
        meaning = make_meaning(valence_impact={"strategic_A_W": -20.0})
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["strategic_A_W"]
        # trend = 0.3*(-20) = -6 -> clamped to -0.5
        assert sig.valence_trend == pytest.approx(-0.5)
        # valence = -0.2 + 0.1*(-20) = -2.2 -> clamped to -1.0
        assert sig.valence == pytest.approx(-1.0)

    def test_existing_trend_decays_into_ema(self):
        hierarchy = StubHierarchy(
            {"strategic_A_W": StubSignature("strategic_A_W", valence_trend=0.4)}
        )
        meaning = make_meaning(valence_impact={"strategic_A_W": 0.0})
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["strategic_A_W"]
        # trend = 0.7 * 0.4 + 0.3 * 0.0
        assert sig.valence_trend == pytest.approx(0.28)

    def test_prers_boost_on_strategic_insight(self):
        hierarchy = StubHierarchy(
            {
                "strategic_A_W": StubSignature(
                    "strategic_A_W", prers_profile={"PRER-11": 0.5, "PRER-7": 0.4}
                )
            }
        )
        meaning = make_meaning(
            mtype=MeaningType.STRATEGIC_INSIGHT,
            valence_impact={"strategic_A_W": 0.1},
            prers=["PRER-11", "PRER-7", "PRER-99"],  # PRER-99 not in profile -> ignored
        )
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        profile = hierarchy.signatures["strategic_A_W"].prers_profile
        assert profile["PRER-11"] == pytest.approx(0.52)
        assert profile["PRER-7"] == pytest.approx(0.42)
        assert "PRER-99" not in profile

    def test_prers_boost_on_value_clarification(self):
        hierarchy = StubHierarchy(
            {"ethical_A_O": StubSignature("ethical_A_O", prers_profile={"PRER-2": 0.5})}
        )
        meaning = make_meaning(
            mtype=MeaningType.VALUE_CLARIFICATION,
            motive="ethical_A_O",
            valence_impact={"ethical_A_O": 0.1},
            prers=["PRER-2"],
        )
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        assert hierarchy.signatures["ethical_A_O"].prers_profile["PRER-2"] == pytest.approx(0.52)

    def test_prers_boost_capped_at_one(self):
        hierarchy = StubHierarchy(
            {"strategic_A_W": StubSignature("strategic_A_W", prers_profile={"PRER-11": 0.99})}
        )
        meaning = make_meaning(
            mtype=MeaningType.STRATEGIC_INSIGHT,
            valence_impact={"strategic_A_W": 0.0},
            prers=["PRER-11"],
        )
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        assert hierarchy.signatures["strategic_A_W"].prers_profile["PRER-11"] == pytest.approx(1.0)

    def test_no_prers_boost_on_pattern(self):
        hierarchy = StubHierarchy(
            {"strategic_A_W": StubSignature("strategic_A_W", prers_profile={"PRER-11": 0.5})}
        )
        meaning = make_meaning(
            mtype=MeaningType.PATTERN,
            valence_impact={"strategic_A_W": 0.1},
            prers=["PRER-11"],
        )
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        assert hierarchy.signatures["strategic_A_W"].prers_profile["PRER-11"] == pytest.approx(0.5)

    def test_unknown_motive_is_noop(self):
        hierarchy = StubHierarchy({"strategic_A_W": StubSignature("strategic_A_W")})
        meaning = make_meaning(valence_impact={"adaptive_A_A": 0.5})
        integrate_meaning_into_hierarchy(hierarchy, meaning)  # must not raise
        assert hierarchy.signatures["strategic_A_W"].valence_trend == 0.0

    def test_missing_signatures_attr_is_noop(self):
        # Defensive path: hierarchy without a usable signatures attribute.
        meaning = make_meaning(valence_impact={"strategic_A_W": 0.5})
        integrate_meaning_into_hierarchy(cast(MotiveHierarchy, object()), meaning)  # must not raise

    def test_list_based_signatures_supported(self):
        sig = StubSignature("strategic_A_W")
        hierarchy = StubHierarchy([sig])  # legacy coupling-architecture layout
        meaning = make_meaning(valence_impact={"strategic_A_W": 0.4})
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        assert sig.valence_trend == pytest.approx(0.12)
        assert sig.valence == pytest.approx(0.04)

    def test_list_based_unknown_motive_is_noop(self):
        sig = StubSignature("ethical_A_O")
        hierarchy = StubHierarchy([sig])
        meaning = make_meaning(valence_impact={"strategic_A_W": 0.5})
        integrate_meaning_into_hierarchy(hierarchy, meaning)  # motive absent from list
        assert sig.valence_trend == 0.0
        assert sig.valence == 0.0

    def test_prers_boost_skips_unknown_motive(self):
        hierarchy = StubHierarchy(
            {"strategic_A_W": StubSignature("strategic_A_W", prers_profile={"PRER-2": 0.5})}
        )
        meaning = make_meaning(
            mtype=MeaningType.VALUE_CLARIFICATION,
            motive="ethical_A_O",
            valence_impact={"ethical_A_O": 0.2},
            prers=["PRER-2"],
        )
        # ethical_A_O absent -> valence loop skips, PRERS loop skips (continue)
        integrate_meaning_into_hierarchy(hierarchy, meaning)
        assert hierarchy.signatures["strategic_A_W"].prers_profile["PRER-2"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 2.10 — Integration: episode → meaning → hierarchy valence update
# ---------------------------------------------------------------------------


def build_real_hierarchy():
    """Build a real MotiveHierarchy (auto_load off) with injected signatures."""
    from autonomy_core.motive import CouplingSignature, MotiveHierarchy

    hierarchy = MotiveHierarchy(
        soul_manager=None, coupling_monitor=None, auto_load=False
    )
    hierarchy.signatures = {
        "strategic_A_W": CouplingSignature(
            id="strategic_A_W",
            activation=0.8,
            valence=0.2,
            ethical_weight=0.3,
            prers_profile={"PRER-11": 0.5, "PRER-7": 0.4},
            stress_triggers={},
            last_fired_hours_ago=1.0,
            valence_trend=0.0,
        ),
        "ethical_A_O": CouplingSignature(
            id="ethical_A_O",
            activation=0.6,
            valence=0.1,
            ethical_weight=0.9,
            prers_profile={"PRER-2": 0.5, "PRER-6": 0.4},
            stress_triggers={},
            last_fired_hours_ago=3.0,
            valence_trend=0.0,
        ),
    }
    return hierarchy


class TestIntegrationEpisodeToHierarchy:
    def test_episode_to_meaning_to_valence_update(self):
        """Full chain: episode -> engine.process_episode -> integrate -> hierarchy."""
        engine = MeaningGenerationEngine()
        hierarchy = build_real_hierarchy()

        ep = make_episode(
            goal_id="int_1",
            goal_source="atrophy",
            motive="strategic_A_W",
            outcome="completed",
            coupling_states=[
                {"formation_rate": 0.2, "strategic_A_W_valence": -0.3},
                {"formation_rate": 0.7, "strategic_A_W_valence": 0.2},
            ],
            duration_hours=2.0,
        )
        meaning = engine.process_episode(ep)
        assert meaning is not None
        assert meaning.type == MeaningType.PATTERN  # fr_change 0.5 > 0.3
        assert meaning.valence_impact == {"strategic_A_W": pytest.approx(0.5)}

        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["strategic_A_W"]
        # trend = 0.7*0.0 + 0.3*0.5
        assert sig.valence_trend == pytest.approx(0.15)
        # valence = 0.2 + 0.1*0.5
        assert sig.valence == pytest.approx(0.25)

    def test_ethical_episode_value_clarification_prers_boost(self):
        engine = MeaningGenerationEngine()
        hierarchy = build_real_hierarchy()

        ep = make_episode(
            goal_id="int_2",
            goal_source="ethical_idle",
            motive="ethical_A_O",
            outcome="completed",
            coupling_states=[
                {"formation_rate": 0.2, "ethical_A_O_valence": -0.2},
                {"formation_rate": 0.2, "ethical_A_O_valence": 0.1},
            ],
        )
        meaning = engine.process_episode(ep)
        assert meaning is not None
        assert meaning.type == MeaningType.VALUE_CLARIFICATION

        integrate_meaning_into_hierarchy(hierarchy, meaning)
        sig = hierarchy.signatures["ethical_A_O"]
        assert sig.valence_trend == pytest.approx(0.3 * 0.3)
        assert sig.valence == pytest.approx(0.1 + 0.03)
        # PRERS boost for VALUE_CLARIFICATION on present dimensions only
        assert sig.prers_profile["PRER-2"] == pytest.approx(0.52)
        assert sig.prers_profile["PRER-6"] == pytest.approx(0.42)
        assert "PRER-9" not in sig.prers_profile  # not in profile -> not added

    def test_three_episodes_generalize_then_integrate_insight(self):
        """3 same-type episodes -> auto generalization -> STRATEGIC_INSIGHT -> PRERS boost."""
        engine = MeaningGenerationEngine()
        hierarchy = build_real_hierarchy()

        for i in range(3):
            ep = make_episode(
                goal_id=f"int_g{i}",
                goal_source="atrophy",
                motive="strategic_A_W",
                outcome="completed",
                coupling_states=[
                    {"formation_rate": 0.2, "strategic_A_W_valence": -0.3},
                    {"formation_rate": 0.7, "strategic_A_W_valence": 0.2},
                ],
            )
            assert engine.process_episode(ep) is not None

        insights = engine.get_strategic_insights()
        assert len(insights) == 1
        assert insights[0].abstraction_level == 3

        integrate_meaning_into_hierarchy(hierarchy, insights[0])
        sig = hierarchy.signatures["strategic_A_W"]
        # STRATEGIC_INSIGHT boosts PRERS for validated dimensions
        assert sig.prers_profile["PRER-11"] == pytest.approx(0.52)
        assert sig.prers_profile["PRER-7"] == pytest.approx(0.42)
        # valence trend also moved toward the generalized delta (+0.5)
        assert sig.valence_trend == pytest.approx(0.3 * 0.5)

    def test_invariant_holds_after_integration_pipeline(self):
        """T7.7 invariant stays green through a realistic episode sequence."""
        engine = MeaningGenerationEngine()
        hierarchy = build_real_hierarchy()
        for i in range(5):
            ep = make_episode(goal_id=f"pipe_{i}")
            meaning = engine.process_episode(ep)
            if meaning:
                integrate_meaning_into_hierarchy(hierarchy, meaning)
        is_ok, alert = check_meaning_extraction_invariant(engine)
        assert is_ok is True
        assert alert is None