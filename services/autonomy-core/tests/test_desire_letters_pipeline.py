"""End-to-end tests: IntrinsicDesire -> INTRINSIC_DESIRE letter -> notes.md -> compaction.

Covers GAP1-P1-2 acceptance criteria with the REAL future_letters pipeline
(no mocks):

- Letter creation via ``IntrinsicDesireEngine._write_desire_to_notes()``
- ``intrinsic_desire`` template rendering from ``LETTER_TEMPLATES``
- Deduplication: trigger-hash dedup is cycle-local for desire OUTPUT
  (GAP1-P2-1) — recurring conditions re-fire every cycle; the ``notes.md``
  letter-write path is window-gated by the GAP1-P2-3 TTL / re-fire policy
  (duplicate PENDING letters suppressed, chronic gaps re-surface after
  ``re_fire_after_cycles``). ``trigger_hash`` survives the parse/compact
  round-trip so compaction stays dedup-safe (PENDING letters are never
  dropped; long-term cleanup is compaction's job)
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

    GAP1-P2-1: generation dedup is cycle-local, so there is no trigger store to
    isolate. GAP1-P2-3: the ``TriggerHashRegister`` is rebuilt from ``notes.md``
    PENDING letters on first use, which the ``notes_path`` fixture already
    redirects to a temp file.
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
    """trigger_hash dedup is cycle-local for OUTPUT; letters are window-gated.

    GAP1-P2-1 keeps ``generate_desires()`` output recurrence intact (the same
    conditions re-fire every cycle). GAP1-P2-3 governs the ``notes.md``
    letter-write path: a duplicate PENDING letter is suppressed while the
    re-fire threshold is unmet, and chronic conditions re-surface once the
    configured window elapses.
    """

    def test_same_state_twice_keeps_output_but_suppresses_duplicate_letters(
        self, engine, notes_path, fl_state
    ):
        """GAP1-P2-1 output recurrence + GAP1-P2-3 bounded letter suppression.

        The old permanent ``_seen_triggers`` suppressed *generation* across
        cycles forever. That is still gone: identical state regenerates the
        same trigger hashes every cycle. What changed in GAP1-P2-3 is the
        letter path — while a PENDING letter with the same ``trigger_hash``
        exists and the re-fire threshold is unmet, no duplicate letter is
        appended, so ``notes.md`` stays at roughly one letter per open
        condition instead of one per cycle.
        """
        first = engine.generate_desires(fl_state)
        assert first, "expected at least one desire from fl_state"
        config = FutureLettersConfig(notes_path=notes_path)
        letters_after_first = parse_letters(config=config)
        assert len(letters_after_first) == len(first)
        assert all(
            lt["letter_type"] == "INTRINSIC_DESIRE" for lt in letters_after_first
        )

        # Second cycle with identical state: triggers still recur in the OUTPUT
        # (generation is never suppressed cross-cycle), but the letters are
        # suppressed as duplicates within the re-fire window.
        second = engine.generate_desires(fl_state)
        assert {d.trigger_hash for d in second} == {d.trigger_hash for d in first}

        letters_after_second = parse_letters(config=config)
        assert len(letters_after_second) == len(first), (
            "duplicate PENDING letters are suppressed while the re-fire "
            "threshold is unmet (GAP1-P2-3)"
        )
        assert all(lt["state"] == "PENDING" for lt in letters_after_second)

    def test_chronic_state_refires_after_threshold_cycles(
        self, engine, notes_path, fl_state
    ):
        """GAP1-P2-3 criterion 2: a lasting gap re-surfaces after N cycles.

        With the configured ``re_fire_after_cycles`` (default 3) the same
        ``trigger_hash`` persists: cycle 1 writes, cycle 2 suppresses, cycle 3
        closes the stale letter as REFLECTED (with a successor reference) and
        writes a fresh PENDING letter flagged ``re_fired``.
        """
        config = FutureLettersConfig(notes_path=notes_path)
        first = engine.generate_desires(fl_state)
        assert first
        target = first[0]
        target_hash = target.trigger_hash
        # ``to_letter_dict()`` uses the desire id as the letter id.
        target_id = target.id

        engine.generate_desires(fl_state)  # cycle 2: suppressed
        letters = parse_letters(config=config)
        assert [lt["letter_id"] for lt in letters if lt["trigger_hash"] == target_hash] == [
            target_id
        ], "cycle 2 must not append a duplicate letter"

        engine.generate_desires(fl_state)  # cycle 3: re-fire threshold met
        letters = parse_letters(config=config)
        same_hash = [lt for lt in letters if lt["trigger_hash"] == target_hash]
        states = {lt["letter_id"]: lt["state"] for lt in same_hash}
        assert states[target_id] == "REFLECTED", "stale letter is closed on re-fire"
        pending = [lt for lt in same_hash if lt["state"] == "PENDING"]
        assert len(pending) == 1, "exactly one fresh PENDING letter after re-fire"
        successor = pending[0]
        assert successor["re_fired"] == "True", "re-fire letter is flagged in frontmatter"
        assert int(successor["re_fire_count"]) == 1
        assert successor["letter_id"] != target_id
        assert "re-fired as" in (
            next(lt for lt in same_hash if lt["letter_id"] == target_id).get("reflected", "")
        ), "closed letter carries the successor reference"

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
