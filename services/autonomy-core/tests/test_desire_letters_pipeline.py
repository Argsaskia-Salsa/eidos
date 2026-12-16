"""End-to-end tests: IntrinsicDesire -> INTRINSIC_DESIRE letter -> notes.md -> compaction.

Covers GAP1-P1-2 acceptance criteria with the REAL future_letters pipeline
(no mocks):

- Letter creation via ``IntrinsicDesireEngine._write_desire_to_notes()``
- ``intrinsic_desire`` template rendering from ``LETTER_TEMPLATES``
- Deduplication: trigger-hash dedup is cycle-local (GAP1-P2-1) — recurring
  conditions re-fire and append letters again; ``trigger_hash`` survives the
  parse/compact round-trip so compaction stays dedup-safe (PENDING letters
  are never dropped; long-term cleanup is compaction's job)
"""

from datetime import UTC, datetime

import pytest
from eidos_shared.types import StressSource, SystemState
from future_letters.config import FutureLettersConfig
from future_letters.notes import (
    LETTER_TEMPLATES,
    compact_notes,
    generate_letter_content,
    parse_letters,
    read_notes,
    update_letter_state,
)

from autonomy_core.config import AutonomyConfig
from autonomy_core.desire import (
    IntrinsicDesire,
    IntrinsicDesireEngine,
    IntrinsicDesireType,
)


def make_desire(
    id: str = "desire-letter-test",
    intensity: float = 0.6,
    desire_type: IntrinsicDesireType = IntrinsicDesireType.CURIOSITY,
    source: str = "curiosity",
    trigger_hash: str = "triggerhash0001",
) -> IntrinsicDesire:
    """Build a deterministic IntrinsicDesire for letter-pipeline tests."""
    return IntrinsicDesire(
        id=id,
        desire_type=desire_type,
        intensity=intensity,
        source=source,
        description="Test desire for the letters pipeline",
        related_motive="adaptive_A_A",
        valence_gap=0.3,
        suggested_goal="Validate the desire-to-letter pipeline",
        trigger_hash=trigger_hash,
        curiosity_score=0.8,
        novelty_score=0.5,
    )


@pytest.fixture
def notes_path(tmp_path, monkeypatch):
    """Redirect the future-letters notes store to a temp file.

    ``_write_desire_to_notes()`` constructs ``FutureLettersConfig()`` with no
    arguments, so the notes path must come from the environment
    (FUTURE_LETTERS_NOTES_PATH, pydantic-settings env_prefix mapping).
    """
    path = tmp_path / "notes.md"
    monkeypatch.setenv("FUTURE_LETTERS_NOTES_PATH", str(path))
    return path


@pytest.fixture
def engine(notes_path):
    """Engine writing letters to the isolated notes store (no ~/.config side effects).

    GAP1-P2-1: dedup is cycle-local, so there is no trigger store to isolate.
    """
    return IntrinsicDesireEngine(AutonomyConfig())


@pytest.fixture
def fl_state():
    """Minimal SystemState that deterministically generates desires."""
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=0.2,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.1,  # < 0.5 -> UNDERSTANDING desire
        ethical_A_O_idle_hours=2.0,
        valence_gradients={},
        prediction_error_rate=0.2,
        prers_scores={"clarity": 0.5},
        active_couplings={},
    )


class TestLetterCreation:
    """_write_desire_to_notes() produces a complete PENDING letter."""

    def test_letter_appended_with_all_required_fields(self, engine, notes_path):
        desire = make_desire()
        engine._write_desire_to_notes(desire)

        assert notes_path.exists(), "notes.md was not created"
        letters = parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        assert len(letters) == 1

        letter = letters[0]
        assert letter["letter_id"] == desire.id
        assert letter["trigger_hash"] == desire.trigger_hash
        assert letter["state"] == "PENDING"
        assert letter["letter_type"] == "INTRINSIC_DESIRE"
        assert letter["priority"] == "MEDIUM"  # 0.6 intensity
        assert letter["trigger"] == desire.source
        assert letter["created"]  # ISO timestamp present

    def test_letter_content_is_human_readable(self, engine, notes_path):
        desire = make_desire(intensity=0.75)
        engine._write_desire_to_notes(desire)

        letters = parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        content = letters[0]["content"]
        assert "Intrinsic Desire: Curiosity" in content  # title line
        assert "**Source**: curiosity" in content
        assert "**Intensity**: 0.75" in content
        assert "**Related Motive**: adaptive_A_A" in content
        assert "**Description**: Test desire for the letters pipeline" in content
        assert "**Suggested Goal**: Validate the desire-to-letter pipeline" in content

    @pytest.mark.parametrize(
        "intensity,expected",
        [
            (0.85, "HIGH"),    # > 0.7
            (0.71, "HIGH"),    # boundary just above 0.7
            (0.70, "MEDIUM"),  # exactly 0.7 is not > 0.7
            (0.60, "MEDIUM"),
            (0.51, "MEDIUM"),  # just above 0.5
            (0.50, "LOW"),     # exactly 0.5 is not > 0.5
            (0.35, "LOW"),
        ],
    )
    def test_priority_mapping_from_intensity(
        self, engine, notes_path, intensity, expected
    ):
        desire = make_desire(
            id=f"desire-{intensity}",
            intensity=intensity,
            trigger_hash=f"hash-{intensity}",
        )
        engine._write_desire_to_notes(desire)

        letters = parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        by_id = {lt["letter_id"]: lt for lt in letters}
        assert by_id[desire.id]["priority"] == expected


class TestTemplateRendering:
    """The intrinsic_desire template is registered and renders."""

    def test_intrinsic_desire_template_registered(self):
        assert "intrinsic_desire" in LETTER_TEMPLATES

    def test_intrinsic_desire_template_renders_all_sections(self):
        content = generate_letter_content("intrinsic_desire")
        assert "# Intrinsic Desire Letter" in content
        assert "**Trigger**: Internal drive for growth or mastery" in content
        assert "**Assessment**:" in content
        assert "- Desire type and motivation" in content
        assert "- Alignment with leading motive" in content
        assert "- Resource requirements" in content
        assert "**Action Required**: Pursue intrinsic desire." in content

    def test_unknown_type_falls_back(self):
        content = generate_letter_content("not_a_real_type")
        assert "No template defined" in content


class TestDeduplication:
    """trigger_hash dedup is cycle-local; compaction stays dedup-safe."""

    def test_same_state_twice_recreates_letters(self, engine, notes_path, fl_state):
        """GAP1-P2-1: recurring conditions re-fire — letters are appended again.

        The old permanent ``_seen_triggers`` suppressed repeated triggers
        across cycles forever. Now the same state regenerates the same
        triggers each cycle; long-term dedup is compaction's job on the
        letters side (resolved letters get trimmed, PENDING ones survive).
        """
        first = engine.generate_desires(fl_state)
        assert first, "expected at least one desire from fl_state"
        config = FutureLettersConfig(notes_path=notes_path)
        letters_after_first = parse_letters(config=config)
        assert len(letters_after_first) == len(first)
        assert all(
            lt["letter_type"] == "INTRINSIC_DESIRE" for lt in letters_after_first
        )

        # Second cycle with identical state: triggers recur (no permanent
        # suppression), so the same trigger hashes must come back.
        second = engine.generate_desires(fl_state)
        assert {d.trigger_hash for d in second} == {d.trigger_hash for d in first}

        letters_after_second = parse_letters(config=config)
        assert len(letters_after_second) == 2 * len(first), (
            "recurring cycles append letters again; compaction handles long-term dedup"
        )

    def test_novel_trigger_writes_new_letter(self, engine, notes_path):
        engine._write_desire_to_notes(make_desire(id="d1", trigger_hash="hash-a"))
        engine._write_desire_to_notes(
            make_desire(id="d2", trigger_hash="hash-b", intensity=0.9)
        )

        letters = parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        assert {lt["letter_id"] for lt in letters} == {"d1", "d2"}

    def test_compact_notes_keeps_pending_and_trigger_hash(self, engine, notes_path):
        engine._write_desire_to_notes(make_desire(id="keep-pending", trigger_hash="h1"))
        engine._write_desire_to_notes(
            make_desire(id="resolve-me", trigger_hash="h2", intensity=0.9)
        )

        # Note: compact_max_delivered_keep=0 must be set on the config — the
        # compact_notes() parameter uses `or` fallback, so a 0 argument would
        # silently revert to the config default (50).
        config = FutureLettersConfig(
            notes_path=notes_path, compact_max_delivered_keep=0
        )
        assert update_letter_state(config, "resolve-me", "REFLECTED")

        # State change persists before compaction.
        states = {
            lt["letter_id"]: lt["state"]
            for lt in parse_letters(config=config)
        }
        assert states == {"keep-pending": "PENDING", "resolve-me": "REFLECTED"}

        compact_notes(config)

        letters = parse_letters(config=config)
        ids = {lt["letter_id"] for lt in letters}
        assert ids == {"keep-pending"}, "PENDING letters must survive compaction"
        # trigger_hash survives the round-trip -> compaction stays dedup-safe
        assert letters[0]["trigger_hash"] == "h1"
        assert letters[0]["state"] == "PENDING"

    def test_full_pipeline_desire_to_notes_to_compaction(
        self, engine, notes_path, fl_state
    ):
        """desire -> letter -> notes.md -> compaction, end to end, unmocked."""
        desires = engine.generate_desires(fl_state)
        assert desires

        config = FutureLettersConfig(notes_path=notes_path)
        raw = read_notes(config)
        assert "INTRINSIC_DESIRE" in raw

        letters = parse_letters(config=config)
        assert len(letters) == len(desires)
        desire_hashes = {d.trigger_hash for d in desires}
        letter_hashes = {lt["trigger_hash"] for lt in letters}
        assert letter_hashes == desire_hashes

        # Compaction never drops PENDING letters.
        compact_notes(config)
        letters_after = parse_letters(config=config)
        assert len(letters_after) == len(desires)
        assert all(lt["state"] == "PENDING" for lt in letters_after)
