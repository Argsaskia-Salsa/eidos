"""GAP1-P2-1: dedup policy tests — threshold, sort, top-N, cycle-local dedup.

Pins the post-processing contract of ``IntrinsicDesireEngine.generate_desires()``:

1. within-cycle ``trigger_hash`` dedup — duplicates inside ONE cycle are
   suppressed, but recurrence ACROSS cycles is allowed (the old permanent
   ``_seen_triggers`` set meant "once seen, never again"; long-term dedup now
   lives letter-side in ``future_letters.compact_notes()``)
2. intensity threshold filter (``>= 0.3``)
3. sort by intensity descending
4. top-N cap (5 desires max per cycle)

The generators are stubbed on the engine instance so the policy assertions are
deterministic and independent of drive heuristics; ``_write_desire_to_notes``
is captured so no real letters are written.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from eidos_shared.types import StressSource, SystemState

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import IntrinsicDesire, IntrinsicDesireEngine, IntrinsicDesireType

GENERATOR_METHODS = (
    "_generate_valence_gap_desires",
    "_generate_meaning_gap_desires",
    "_generate_curiosity_desires",
    "_generate_ethical_desires",
    "_generate_motive_alignment_desires",
    "_generate_mastery_desires",
)


def make_desire(desire_id: str, intensity: float, trigger_hash: str) -> IntrinsicDesire:
    return IntrinsicDesire(
        id=desire_id,
        desire_type=IntrinsicDesireType.CURIOSITY,
        intensity=intensity,
        source="valence_gap",
        description=f"policy test desire {desire_id}",
        related_motive="adaptive_A_A",
        valence_gap=0.4,
        suggested_goal="validate the dedup policy contract",
        trigger_hash=trigger_hash,
    )


@pytest.fixture
def state():
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={"clarity": 0.5},
        active_couplings={},
    )


@dataclass
class StubbedEngine:
    engine: IntrinsicDesireEngine
    written: list[IntrinsicDesire] = field(default_factory=list)
    stub: Callable[[str, list], None] = field(default=lambda *_: None)


@pytest.fixture
def stubbed_engine(monkeypatch):
    """Engine whose six generators return empty lists; notes writes are captured.

    Tests install their own generator stubs via ``stubbed_engine.stub(...)``.
    """
    engine = IntrinsicDesireEngine(AutonomyConfig())
    written: list[IntrinsicDesire] = []

    def capture(desire: IntrinsicDesire) -> None:
        written.append(desire)

    monkeypatch.setattr(engine, "_write_desire_to_notes", capture)
    for name in GENERATOR_METHODS:
        monkeypatch.setattr(engine, name, lambda st: [])

    def stub(method: str, desires) -> None:
        monkeypatch.setattr(engine, method, lambda st: list(desires))

    return StubbedEngine(engine=engine, written=written, stub=stub)


class TestIntensityThreshold:
    def test_desires_below_threshold_are_filtered(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [
                make_desire("strong", 0.9, "h-strong"),
                make_desire("boundary", 0.3, "h-boundary"),  # >= 0.3 kept
                make_desire("just-below", 0.29, "h-below"),  # filtered
                make_desire("zero", 0.0, "h-zero"),  # filtered
            ],
        )
        result = stubbed_engine.engine.generate_desires(state)
        ids = {d.id for d in result}
        assert ids == {"strong", "boundary"}

    def test_threshold_boundary_is_inclusive(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [make_desire("exactly-03", 0.3, "h-03")],
        )
        result = stubbed_engine.engine.generate_desires(state)
        assert [d.id for d in result] == ["exactly-03"]


class TestSortingAndTopN:
    def test_sorted_by_intensity_descending(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [
                make_desire("mid", 0.5, "h-mid"),
                make_desire("high", 0.9, "h-high"),
                make_desire("low", 0.35, "h-low"),
            ],
        )
        result = stubbed_engine.engine.generate_desires(state)
        intensities = [d.intensity for d in result]
        assert intensities == sorted(intensities, reverse=True)
        assert [d.id for d in result] == ["high", "mid", "low"]

    def test_top_n_caps_at_five(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [make_desire(f"d{i}", 0.9 - i * 0.1, f"h{i}") for i in range(8)],
        )
        result = stubbed_engine.engine.generate_desires(state)
        assert len(result) == 5
        # Highest intensities survive the cut.
        assert [d.id for d in result] == ["d0", "d1", "d2", "d3", "d4"]

    def test_top_n_caps_across_generators(self, stubbed_engine, state):
        # 4 from one generator + 3 from another: still capped at 5 overall.
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [make_desire(f"v{i}", 0.95 - i * 0.05, f"v{i}") for i in range(4)],
        )
        stubbed_engine.stub(
            "_generate_curiosity_desires",
            [make_desire(f"c{i}", 0.8 - i * 0.1, f"c{i}") for i in range(3)],
        )
        result = stubbed_engine.engine.generate_desires(state)
        assert len(result) == 5


class TestCycleLocalDedup:
    def test_duplicate_trigger_hash_suppressed_within_one_cycle(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [make_desire("first", 0.7, "h-dup")],
        )
        stubbed_engine.stub(
            "_generate_curiosity_desires",
            # Same trigger_hash from a different generator -> suppressed.
            [make_desire("duplicate", 0.6, "h-dup")],
        )
        result = stubbed_engine.engine.generate_desires(state)
        assert [d.id for d in result] == ["first"]

    def test_recurrence_allowed_across_cycles(self, stubbed_engine, state):
        """GAP1-P2-1 core UX change: the same conditions re-fire every cycle."""
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [make_desire("only", 0.7, "h-rec")],
        )
        first = stubbed_engine.engine.generate_desires(state)
        second = stubbed_engine.engine.generate_desires(state)
        assert {d.trigger_hash for d in first} == {d.trigger_hash for d in second}
        assert {d.id for d in first} == {d.id for d in second}, (
            "no state accumulates between cycles"
        )

    def test_engine_has_no_persistent_trigger_store(self):
        """The permanent _seen_triggers machinery must be gone."""
        engine = IntrinsicDesireEngine(AutonomyConfig())
        for attr in (
            "_seen_triggers",
            "_triggers_path",
            "reset_seen_triggers",
            "_load_seen_triggers",
            "_save_seen_triggers",
        ):
            assert not hasattr(engine, attr), f"{attr} must be removed (GAP1-P2-1)"


class TestTriggerHashForLetterCompaction:
    def test_trigger_hash_preserved_in_letter_dict(self):
        """trigger_hash must survive to_letter_dict() so compact_notes()
        round-trips stay dedup-safe (PENDING letters are never dropped)."""
        desire = make_desire("letter-check", 0.6, "h-compact")
        letter = desire.to_letter_dict()
        assert letter["trigger_hash"] == "h-compact"
        assert letter["letter_id"] == "letter-check"

    def test_letters_written_for_each_filtered_desire(self, stubbed_engine, state):
        stubbed_engine.stub(
            "_generate_valence_gap_desires",
            [
                make_desire("keep1", 0.8, "h1"),
                make_desire("keep2", 0.6, "h2"),
                make_desire("drop", 0.1, "h3"),  # below threshold -> no letter
            ],
        )
        result = stubbed_engine.engine.generate_desires(state)
        assert len(result) == 2
        assert {d.id for d in stubbed_engine.written} == {"keep1", "keep2"}
