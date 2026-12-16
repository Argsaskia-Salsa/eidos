"""Isolated tests for the six generative desire methods (GAP1-P0-4).

Each generation method is exercised in isolation with a mocked SystemState,
plus the post-processing pipeline (threshold -> sort -> top-5 -> notes write).

Meaning-gap branches use an injected stub MeaningGenerationEngine (the engine's
lazy-init ``_meaning_engine`` attribute is the DI seam), and the 20%
mastery-refinement chance is made deterministic by monkeypatching
``random.random`` — no statistical flakiness in this file.
"""

import random
from datetime import UTC, datetime

import pytest
from eidos_shared.types import StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesireEngine, IntrinsicDesireType


class StubMeaningEngine:
    """Deterministic stand-in for MeaningGenerationEngine (DI seam)."""

    def __init__(self, stats=None, motive_meanings=None):
        self._stats = stats if stats is not None else {}
        self._motive_meanings = motive_meanings or {}
        self.stats_calls = 0

    def get_meaning_stats(self):
        self.stats_calls += 1
        return dict(self._stats)

    def get_meanings_for_motive(self, motive):
        return list(self._motive_meanings.get(motive, []))


def make_state(**overrides):
    """SystemState with neutral defaults; override only what a test needs."""
    base = {
        "timestamp": datetime.now(UTC),
        "valence": 0.0,
        "arousal": 0.5,
        "clarity": 0.5,
        "stress_level": 0.3,
        "stress_source": StressSource.A_W,
        "leading_motive": "adaptive_A_A",
        "coupling_formation_rate": 1.0,
        "ethical_A_O_idle_hours": 0.0,
        "valence_gradients": {},
        "prediction_error_rate": 0.0,
        "prers_scores": {"clarity": 0.5},
        "active_couplings": {},
        "prer11_activation": 0.0,
    }
    base.update(overrides)
    return SystemState(**base)


@pytest.fixture
def engine(tmp_path):
    """Engine with an isolated trigger store (never touches live config)."""
    return IntrinsicDesireEngine(
        AutonomyConfig(), triggers_path=tmp_path / "triggers.json"
    )


class TestValenceGapMethod:
    """Method 1: per-motive valence gradients (negative / stagnating / strong)."""

    def test_negative_valence_generates_mastery(self, engine):
        state = make_state(valence_gradients={"adaptive_A_A": -0.5})
        desires = engine._generate_valence_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.MASTERY
        assert d.source == "valence_gap"
        assert d.related_motive == "adaptive_A_A"
        assert d.valence_gap == pytest.approx(0.5)
        assert d.intensity == pytest.approx(1.0)  # min(1.0, |-0.5| * 2.0)
        assert d.mastery_score == 0.8

    def test_stagnating_valence_generates_mastery_refinement(self, engine):
        state = make_state(valence_gradients={"ethical_A_O": 0.05})
        desires = engine._generate_valence_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
        assert d.source == "valence_stagnation"
        assert d.intensity == pytest.approx(0.4)
        assert d.valence_gap == pytest.approx(0.3)

    def test_positive_valence_generates_creation(self, engine):
        state = make_state(valence_gradients={"strategic_A_W": 0.6})
        desires = engine._generate_valence_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.CREATION
        assert d.valence_gap == 0.0  # opportunity, not a gap
        assert d.valence_gap_addressed == 0.0

    def test_dead_zone_generates_nothing(self, engine):
        # 0.2 is neither negative (< -0.2), stagnating ([-0.1, 0.1]),
        # nor strong enough (>= 0.3) for expression.
        state = make_state(valence_gradients={"adaptive_A_A": 0.2})
        assert engine._generate_valence_gap_desires(state) == []

    def test_empty_gradients_falls_back_to_global(self, engine):
        state = make_state(valence=-0.5, valence_gradients={})
        desires = engine._generate_valence_gap_desires(state)

        assert len(desires) == 1
        assert desires[0].related_motive == "global"


class TestMeaningGapMethod:
    """Method 2: meaning gaps via injected stub engine (DI, per task notes)."""

    def _inject(self, engine, stats, motive_meanings=None):
        stub = StubMeaningEngine(stats, motive_meanings)
        engine._meaning_engine = stub
        return stub

    def test_sparse_store_generates_curiosity(self, engine):
        self._inject(
            engine,
            {
                "total_meanings": 3,
                "type_distribution": {},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
        )
        state = make_state(valence_gradients={})
        desires = engine._generate_meaning_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.CURIOSITY
        assert d.source == "meaning_gap"
        assert d.description.startswith("Sparse meaning store")
        assert d.curiosity_score == 0.9
        assert d.intensity >= 0.3

    def test_sparse_boundary_at_ten_generates_nothing(self, engine):
        self._inject(
            engine,
            {
                "total_meanings": 10,
                "type_distribution": {},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
        )
        state = make_state(valence_gradients={})
        assert engine._generate_meaning_gap_desires(state) == []

    def test_high_failure_count_generates_understanding(self, engine):
        self._inject(
            engine,
            {
                "total_meanings": 15,
                "type_distribution": {"failure_lesson": 4},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
        )
        state = make_state(valence_gradients={"ethical_A_O": 0.5})
        desires = engine._generate_meaning_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.UNDERSTANDING
        assert d.source == "meaning_gap"
        assert d.ethical_weight == 0.8
        assert d.understanding_score == 0.9
        assert d.related_motive == "ethical_A_O"

    def test_failure_boundary_at_three_generates_nothing(self, engine):
        self._inject(
            engine,
            {
                "total_meanings": 15,
                "type_distribution": {"failure_lesson": 3},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
        )
        state = make_state(valence_gradients={"ethical_A_O": 0.5})
        assert engine._generate_meaning_gap_desires(state) == []

    def test_motive_specific_gap_generates_understanding(self, engine):
        self._inject(
            engine,
            {
                "total_meanings": 15,
                "type_distribution": {"pattern": 15},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
            motive_meanings={},
        )
        state = make_state(valence_gradients={"adaptive_A_A": -0.4})
        desires = engine._generate_meaning_gap_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.UNDERSTANDING
        assert d.related_motive == "adaptive_A_A"
        assert d.valence_gap == pytest.approx(0.4)
        assert d.understanding_score == 0.8

    def test_stub_is_used_via_dependency_injection(self, engine):
        stub = self._inject(
            engine,
            {
                "total_meanings": 99,
                "type_distribution": {},
                "episodes_processed": 0,
                "meaning_extraction_rate": 1.0,
            },
        )
        engine._generate_meaning_gap_desires(make_state())
        assert stub.stats_calls == 1

    def test_meaning_engine_lazy_init_by_default(self, engine):
        assert engine._meaning_engine is None
        engine._get_meaning_engine()
        assert engine._meaning_engine is not None


class TestCuriosityMethod:
    """Method 3: PRER-11 driven exploration + low-formation understanding."""

    def test_prer11_above_threshold_generates_exploration(self, engine):
        state = make_state(prer11_activation=0.8)
        desires = engine._generate_curiosity_desires(state)

        exploration = [
            d for d in desires if d.desire_type == IntrinsicDesireType.EXPLORATION
        ]
        assert len(exploration) == 1
        d = exploration[0]
        assert d.source == "curiosity"
        assert d.curiosity_score == 0.9
        assert d.novelty_score == pytest.approx(0.8)
        assert d.intensity == pytest.approx(0.64)  # prer11 * 0.8

    def test_prer11_at_threshold_generates_no_exploration(self, engine):
        state = make_state(prer11_activation=0.5)
        # Strictly-greater trigger: 0.5 must NOT fire (formation is 1.0 too).
        assert engine._generate_curiosity_desires(state) == []

    def test_low_formation_generates_understanding_strategic(self, engine):
        state = make_state(coupling_formation_rate=0.3)
        desires = engine._generate_curiosity_desires(state)

        understanding = [
            d for d in desires if d.desire_type == IntrinsicDesireType.UNDERSTANDING
        ]
        assert len(understanding) == 1
        assert understanding[0].source == "curiosity"
        assert understanding[0].related_motive == "strategic_A_W"

    def test_formation_at_threshold_generates_nothing(self, engine):
        state = make_state(coupling_formation_rate=0.5)
        assert engine._generate_curiosity_desires(state) == []

    def test_healthy_state_generates_no_curiosity_desires(self, engine):
        state = make_state(prer11_activation=0.0, coupling_formation_rate=1.0)
        assert engine._generate_curiosity_desires(state) == []


class TestEthicalMethod:
    """Method 4: idle-hours tracking + negative ethical valence -> PROTECTION."""

    def test_idle_above_six_hours_generates_protection(self, engine):
        state = make_state(ethical_A_O_idle_hours=8.0)
        desires = engine._generate_ethical_desires(state)

        protection = [
            d for d in desires if d.desire_type == IntrinsicDesireType.PROTECTION
        ]
        assert len(protection) == 1
        d = protection[0]
        assert d.source == "ethical_drive"
        assert d.related_motive == "ethical_A_O"
        assert d.ethical_weight == 1.0
        assert d.protection_score == 1.0

    def test_idle_at_six_hours_generates_nothing(self, engine):
        state = make_state(ethical_A_O_idle_hours=6.0)
        # Strictly-greater trigger: exactly 6.0h must NOT fire.
        assert engine._generate_ethical_desires(state) == []

    def test_intensity_scales_with_idle_hours_without_runaway(self, engine):
        low = engine._generate_ethical_desires(
            make_state(ethical_A_O_idle_hours=7.0)
        )[0]
        mid = engine._generate_ethical_desires(
            make_state(ethical_A_O_idle_hours=10.0)
        )[0]
        high = engine._generate_ethical_desires(
            make_state(ethical_A_O_idle_hours=24.0)
        )[0]

        assert low.intensity < mid.intensity <= high.intensity
        assert low.intensity == pytest.approx(7.0 / 12.0 + 0.3)
        assert mid.intensity == 1.0  # 10/12 + 0.3 capped
        assert high.intensity == 1.0  # capped, no runaway

    def test_idle_suggested_goal_references_prer_2_6_9(self, engine):
        state = make_state(ethical_A_O_idle_hours=8.0)
        desires = engine._generate_ethical_desires(state)
        assert desires[0].suggested_goal == (
            "Re-engage ethical coupling through PRER-2/6/9 validation"
        )

    def test_negative_ethical_valence_generates_protection(self, engine):
        state = make_state(valence_gradients={"ethical_A_O": -0.5})
        desires = engine._generate_ethical_desires(state)

        protection = [
            d for d in desires if d.desire_type == IntrinsicDesireType.PROTECTION
        ]
        assert len(protection) == 1
        d = protection[0]
        assert d.valence_gap == pytest.approx(0.5)
        assert d.ethical_weight == 0.9
        assert "PRER-2/6/9" in d.suggested_goal

    def test_healthy_ethical_state_generates_nothing(self, engine):
        state = make_state(
            ethical_A_O_idle_hours=2.0, valence_gradients={"ethical_A_O": 0.3}
        )
        assert engine._generate_ethical_desires(state) == []


class TestMotiveAlignmentMethod:
    """Method 5: leading-motive aware support + adaptive exploration."""

    def test_leading_motive_negative_valence_generates_support(self, engine):
        state = make_state(
            leading_motive="strategic_A_W",
            valence_gradients={"strategic_A_W": -0.3},
            coupling_formation_rate=1.0,
        )
        desires = engine._generate_motive_alignment_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.source == "motive_alignment"
        assert d.desire_type == IntrinsicDesireType.MASTERY
        assert d.related_motive == "strategic_A_W"
        assert d.intensity == pytest.approx(0.7)

    def test_healthy_leading_motive_generates_nothing(self, engine):
        state = make_state(
            leading_motive="adaptive_A_A",
            valence_gradients={"adaptive_A_A": 0.4},
            coupling_formation_rate=1.0,
        )
        assert engine._generate_motive_alignment_desires(state) == []

    def test_adaptive_leading_with_low_formation_generates_exploration(self, engine):
        state = make_state(
            leading_motive="adaptive_A_A",
            valence_gradients={"adaptive_A_A": 0.0},
            coupling_formation_rate=0.3,
        )
        desires = engine._generate_motive_alignment_desires(state)

        exploration = [
            d for d in desires if d.desire_type == IntrinsicDesireType.EXPLORATION
        ]
        assert len(exploration) == 1
        d = exploration[0]
        assert d.source == "motive_alignment"
        assert d.related_motive == "adaptive_A_A"
        assert d.curiosity_score == 0.8
        assert d.novelty_score == 0.8

    def test_adaptive_leading_with_high_formation_generates_nothing(self, engine):
        state = make_state(
            leading_motive="adaptive_A_A",
            valence_gradients={"adaptive_A_A": 0.0},
            coupling_formation_rate=1.0,
        )
        assert engine._generate_motive_alignment_desires(state) == []


class TestMasteryRefinementMethod:
    """Method 6: probabilistic refinement — deterministic via monkeypatch."""

    def test_high_valence_below_chance_threshold_generates_refinement(
        self, engine, monkeypatch
    ):
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.1)
        state = make_state(valence_gradients={"adaptive_A_A": 0.8})
        desires = engine._generate_mastery_desires(state)

        assert len(desires) == 1
        d = desires[0]
        assert d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
        assert d.source == "mastery_refinement"
        assert d.intensity == 0.3  # low priority
        assert d.valence_gap == 0.0  # refinement, not a gap
        assert d.valence_gap_addressed == 0.0
        assert d.mastery_score == 0.9
        assert d.related_motive == "adaptive_A_A"

    def test_high_valence_above_chance_threshold_generates_nothing(
        self, engine, monkeypatch
    ):
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.5)
        state = make_state(valence_gradients={"adaptive_A_A": 0.8})
        assert engine._generate_mastery_desires(state) == []

    def test_valence_at_boundary_generates_nothing(self, engine, monkeypatch):
        # Strictly-greater valence: 0.5 must not roll even with random() == 0.0.
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.0)
        state = make_state(valence_gradients={"adaptive_A_A": 0.5})
        assert engine._generate_mastery_desires(state) == []

    def test_each_high_valence_motive_rolls_independently(self, engine, monkeypatch):
        calls = {"n": 0}

        def fake_random():
            calls["n"] += 1
            return 0.1  # always fires

        monkeypatch.setattr("autonomy_core.desire.random.random", fake_random)
        state = make_state(
            valence_gradients={
                "adaptive_A_A": 0.8,
                "ethical_A_O": 0.9,
                "strategic_A_W": 0.0,  # below 0.5 — must not roll
            }
        )
        desires = engine._generate_mastery_desires(state)

        assert len(desires) == 2
        assert calls["n"] == 2  # only the two >0.5 motives consume a roll


class TestPostProcessingPipeline:
    """threshold (>= 0.3) -> sort desc -> top-5 -> one notes write per desire."""

    def test_pipeline_filters_sorts_caps_and_writes(self, engine, monkeypatch):
        written = []
        monkeypatch.setattr(engine, "_write_desire_to_notes", written.append)
        state = make_state(
            coupling_formation_rate=0.1,
            ethical_A_O_idle_hours=10.0,
            prer11_activation=0.9,
            valence_gradients={f"motive_{i}": -0.8 for i in range(10)},
        )
        desires = engine.generate_desires(state)

        assert 0 < len(desires) <= 5  # top-5 cap
        assert all(d.intensity >= 0.3 for d in desires)  # threshold
        intensities = [d.intensity for d in desires]
        assert intensities == sorted(intensities, reverse=True)  # sorted desc
        hashes = [d.trigger_hash for d in desires]
        assert len(hashes) == len(set(hashes))  # dedup within cycle
        assert len(written) == len(desires)  # write per desire
        assert {id(d) for d in written} == {id(d) for d in desires}

    def test_seeded_full_cycle_is_deterministic(self, engine):
        random.seed(42)
        state = make_state(
            valence_gradients={"adaptive_A_A": 0.8, "ethical_A_O": -0.5},
            prer11_activation=0.7,
        )
        first = [
            (d.source, d.desire_type.value, round(d.intensity, 6))
            for d in engine.generate_desires(state)
        ]

        engine.reset_seen_triggers()
        random.seed(42)
        second = [
            (d.source, d.desire_type.value, round(d.intensity, 6))
            for d in engine.generate_desires(state)
        ]
        assert first == second


class TestMasteryRefinementSlotReservation:
    """Honoka architecture review finding: the refinement desire (intensity
    0.3, lowest tier) must not be structurally starved by the top-5 cap when
    5+ higher-intensity desires fire in the same cycle."""

    def _inject_rich_engine(self, engine):
        # 10 meanings, no failure lessons, no episodes -> no meaning-gap
        # desires; 3+ meanings per negative motive -> no motive-gap desires.
        engine._meaning_engine = StubMeaningEngine(
            {
                "total_meanings": 10,
                "type_distribution": {},
                "episodes_processed": 0,
                "meaning_extraction_rate": 0.0,
            },
            motive_meanings={
                "adaptive_A_A": ["a", "b", "c"],
                "ethical_A_O": ["d", "e", "f"],
            },
        )

    def _crowded_state(self):
        # 6 desires above the refinement tier, nothing else firing:
        # adaptive/ethical MASTERY 1.0, strategic/pattern CREATION 1.0,
        # tactical CREATION 0.9, ethical PROTECTION 1.0 (valence < -0.2).
        return make_state(
            coupling_formation_rate=1.0,  # no UNDERSTANDING curiosity desire
            ethical_A_O_idle_hours=0.0,  # no idle PROTECTION desire
            prer11_activation=0.0,  # no EXPLORATION desire
            valence_gradients={
                "adaptive_A_A": -0.8,
                "ethical_A_O": -0.7,
                "strategic_A_W": 0.8,  # >0.5 -> refinement roll
                "pattern_A_W": 0.7,  # >0.5 -> refinement roll
                "tactical_A_W": 0.6,  # >0.5 -> refinement roll
            },
        )

    def test_refinement_promoted_into_top5_when_crowded(
        self, engine, monkeypatch
    ):
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.1)
        self._inject_rich_engine(engine)
        desires = engine.generate_desires(self._crowded_state())

        assert len(desires) <= 5, "top-5 cap must be preserved"
        refinement = [
            d
            for d in desires
            if d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
            and d.source == "mastery_refinement"
        ]
        assert len(refinement) >= 1, "refinement must not be starved by the cap"
        intensities = [d.intensity for d in desires]
        assert intensities == sorted(intensities, reverse=True)

    def test_no_swap_when_no_refinement_desire_exists(self, engine, monkeypatch):
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.9)
        self._inject_rich_engine(engine)
        desires = engine.generate_desires(self._crowded_state())

        assert len(desires) == 5, "top-5 should stay fully occupied"
        assert all(d.intensity >= 0.9 for d in desires), "top-5 untouched"
        assert not any(
            d.desire_type == IntrinsicDesireType.MASTERY_REFINEMENT
            and d.source == "mastery_refinement"
            for d in desires
        )

    def test_swap_displaces_only_lowest_slot(self, engine, monkeypatch):
        monkeypatch.setattr("autonomy_core.desire.random.random", lambda: 0.1)
        self._inject_rich_engine(engine)
        desires = engine.generate_desires(self._crowded_state())

        # The promoted refinement replaces the 5th-ranked desire; the four
        # strongest survive, and the displaced 0.9-intensity CREATION is gone.
        assert sum(1 for d in desires if d.intensity >= 1.0) == 4
        assert not any(d.related_motive == "tactical_A_W" for d in desires)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
