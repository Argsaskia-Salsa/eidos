"""GAP1-P2-3: trigger_hash TTL / re-fire policy tests (t_facc152e).

Pins the four acceptance criteria against ``autonomy_core.desire_dedup`` and the
``IntrinsicDesireEngine`` hooks:

1. **suppression no longer outlives the configured window** — suppression lasts
   at most ``re_fire_after_cycles - 1`` cycles, register state expires via TTL,
   and a lingering PENDING letter whose tracking expired re-surfaces instead of
   being suppressed forever.
2. **chronic persistent gaps re-surface** — a lasting negative valence re-fires
   after N cycles (stubbed-cadence test + real-pipeline end-to-end test).
3. **within-cycle dedup still holds** — no duplicate desires in one cycle, and
   the register never filters ``generate_desires()`` output.
4. **restart persistence respects TTL / re-fire** — the register is rebuilt from
   ``notes.md`` PENDING letters and expiry is applied on reload; no JSON trigger
   store is recreated.

Letter store handling: policy-unit tests inject ``FakeLetterStore``; end-to-end
tests use the REAL ``future_letters`` pipeline against a temp ``notes.md``.
``t_07cece71``'s pinned tests (``test_desire_dedup_policy.py``) are untouched —
this module is purely additive.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import pytest
from eidos_shared.types import StressSource, SystemState
from future_letters.config import FutureLettersConfig
from future_letters.notes import append_letter, parse_letters

from autonomy_core.config import AutonomyConfig
from autonomy_core.config.base import REQUIRED_THRESHOLD_SECTIONS
from autonomy_core.desire import IntrinsicDesire, IntrinsicDesireEngine, IntrinsicDesireType
from autonomy_core.desire_dedup import (
    DEFAULT_DEDUP_POLICY,
    LetterStoreUnavailable,
    TriggerHashPolicy,
    TriggerHashRegister,
    apply_dedup_letter_annotation,
    escalate_priority,
    load_dedup_policy,
)

GENERATOR_METHODS = (
    "_generate_valence_gap_desires",
    "_generate_meaning_gap_desires",
    "_generate_curiosity_desires",
    "_generate_ethical_desires",
    "_generate_motive_alignment_desires",
    "_generate_mastery_desires",
)

CHRONIC_HASH = "h-chronic"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@dataclass
class StubConfig:
    """Minimal config stand-in: ``load_dedup_policy`` only reads ``desire_dedup``."""

    desire_dedup: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeLetterStore:
    """In-memory letter store mirroring the ``FutureLettersStore`` adapter API."""

    letters: list[dict] = field(default_factory=list)
    appended: list[str] = field(default_factory=list)
    reflected: list[tuple[str, str]] = field(default_factory=list)
    unavailable: bool = False
    raise_on_pending: bool = False

    def pending_letters(self) -> list[dict]:
        if self.unavailable:
            raise LetterStoreUnavailable("stub store marked unavailable")
        if self.raise_on_pending:
            raise OSError("stub store read failure")
        return [letter for letter in self.letters if letter.get("state") == "PENDING"]

    def append(self, letter: dict) -> str:
        self.appended.append(letter["letter_id"])
        self.letters.append({**letter, "state": "PENDING"})
        return letter["letter_id"]

    def mark_reflected(self, letter_id: str, successor_ref: str) -> bool:
        for letter in self.letters:
            if letter["letter_id"] == letter_id:
                letter["state"] = "REFLECTED"
                letter["reflected"] = successor_ref
                self.reflected.append((letter_id, successor_ref))
                return True
        return False

    def by_id(self, letter_id: str) -> dict | None:
        return next((lt for lt in self.letters if lt["letter_id"] == letter_id), None)

    def pending_with_hash(self, trigger_hash: str) -> list[dict]:
        return [
            lt
            for lt in self.letters
            if lt.get("trigger_hash") == trigger_hash and lt.get("state") == "PENDING"
        ]


def make_desire(
    desire_id: str,
    trigger_hash: str = CHRONIC_HASH,
    intensity: float = 0.6,
    source: str = "valence_gap",
) -> IntrinsicDesire:
    return IntrinsicDesire(
        id=desire_id,
        desire_type=IntrinsicDesireType.MASTERY,
        intensity=intensity,
        source=source,
        description=f"chronic gap desire {desire_id}",
        related_motive="ethical_A_O",
        valence_gap=0.6,
        suggested_goal="restore the persisting valence",
        trigger_hash=trigger_hash,
    )


def chronic_state(valence: float = -0.6) -> SystemState:
    """SystemState whose negative valence gradient persists across cycles."""
    return SystemState(
        timestamp=datetime.now(UTC),
        valence=valence,
        arousal=0.5,
        clarity=0.5,
        stress_level=0.3,
        stress_source=StressSource.A_W,
        leading_motive="growth",
        coupling_formation_rate=0.1,
        ethical_A_O_idle_hours=2.0,
        valence_gradients={"ethical_A_O": valence},
        prediction_error_rate=0.2,
        prers_scores={"clarity": 0.5},
        active_couplings={},
    )


@pytest.fixture
def engine_factory(monkeypatch):
    """Build an engine with stubbed generators and an injected letter store.

    ``_write_desire_to_notes`` is routed into the same store the policy reads,
    so the gate and the writer agree (in production both use ``future_letters``).
    """

    def _make(
        *,
        store: FakeLetterStore | None = None,
        gen: Callable[[SystemState], list[IntrinsicDesire]] | None = None,
        config: Any = None,
        capture_writes: bool = True,
    ) -> tuple[IntrinsicDesireEngine, list[IntrinsicDesire]]:
        engine = IntrinsicDesireEngine(config if config is not None else AutonomyConfig())
        for name in GENERATOR_METHODS:
            monkeypatch.setattr(engine, name, lambda st: [])
        if gen is not None:
            monkeypatch.setattr(engine, "_generate_valence_gap_desires", gen)
        written: list[IntrinsicDesire] = []

        def capture(desire: IntrinsicDesire) -> None:
            written.append(desire)
            if store is not None:
                # Mirror the real _write_desire_to_notes: the letter dict is
                # annotated with re-fire provenance before it reaches the store.
                letter = desire.to_letter_dict()
                apply_dedup_letter_annotation(letter, desire)
                store.append(letter)

        if capture_writes:
            monkeypatch.setattr(engine, "_write_desire_to_notes", capture)
        if store is not None:
            monkeypatch.setattr(
                engine,
                "_create_dedup_policy",
                lambda: TriggerHashPolicy(load_dedup_policy(engine.config), store=store),
            )
        return engine, written

    return _make


@pytest.fixture
def notes_path(tmp_path, monkeypatch):
    """Redirect the REAL future-letters store to a temp notes.md."""
    path = tmp_path / "notes.md"
    monkeypatch.setenv("FUTURE_LETTERS_NOTES_PATH", str(path))
    return path


def run_cycles(
    engine: IntrinsicDesireEngine,
    state: SystemState,
    cycles: int,
) -> list[list[IntrinsicDesire]]:
    return [engine.generate_desires(state) for _ in range(cycles)]


# ---------------------------------------------------------------------------
# Config wiring (single source: config/thresholds.yaml :: desire_dedup)
# ---------------------------------------------------------------------------


class TestConfigWiring:
    def test_desire_dedup_is_a_required_threshold_section(self):
        assert "desire_dedup" in REQUIRED_THRESHOLD_SECTIONS

    def test_yaml_section_is_the_single_source(self):
        policy = load_dedup_policy(AutonomyConfig())
        assert policy["enabled"] is True
        assert policy["re_fire_after_cycles"] == 3
        assert policy["ttl_cycles"] == 100
        assert policy["suppress_duplicate_pending_letters"] is True
        assert policy["re_fire_escalate_priority"] is True

    def test_defaults_apply_without_the_section(self):
        assert load_dedup_policy(object()) == DEFAULT_DEDUP_POLICY
        assert load_dedup_policy(None) == DEFAULT_DEDUP_POLICY

    def test_junk_values_fall_back_to_defaults(self):
        config = StubConfig(
            desire_dedup={
                "re_fire_after_cycles": "abc",
                "enabled": "nonsense",
                "ttl_hours": None,
                "unknown_key": 1,
            }
        )
        policy = load_dedup_policy(config)
        assert policy["re_fire_after_cycles"] == 3
        assert policy["ttl_hours"] == 0.0
        assert "unknown_key" not in policy

    def test_negative_windows_are_clamped(self):
        policy = load_dedup_policy(
            StubConfig(desire_dedup={"re_fire_after_cycles": -5, "ttl_hours": -1.0})
        )
        assert policy["re_fire_after_cycles"] == 0
        assert policy["ttl_hours"] == 0.0


# ---------------------------------------------------------------------------
# Register primitives
# ---------------------------------------------------------------------------


class TestTriggerHashRegister:
    def test_touch_creates_then_increments(self):
        register = TriggerHashRegister()
        entry = register.touch("h1")
        assert entry.seen_cycles == 1
        assert register.touch("h1").seen_cycles == 2
        assert len(register) == 1

    def test_touch_rejects_empty_hash(self):
        with pytest.raises(ValueError):
            TriggerHashRegister().touch("")

    def test_reset_window_restarts_the_cycle_count(self):
        register = TriggerHashRegister()
        register.touch("h1")
        register.touch("h1")
        entry = register.reset_window("h1")
        assert entry is not None
        assert entry.seen_cycles == 0
        assert entry.re_fire_count == 1
        assert entry.last_re_fire_at is not None
        assert register.touch("h1").seen_cycles == 1

    def test_reset_window_on_unknown_hash_is_a_noop(self):
        assert TriggerHashRegister().reset_window("nope") is None

    def test_sweep_ttl_drops_entries_unseen_for_ttl_cycles(self):
        register = TriggerHashRegister(ttl_cycles=2)
        register.begin_cycle()
        register.touch("h1")
        register.begin_cycle()
        register.touch("h1")  # last seen at cycle 2
        register.begin_cycle()  # cycle 3: 1 cycle stale -> kept
        assert register.sweep_ttl() == []
        register.begin_cycle()  # cycle 4: 2 cycles stale -> kept (strictly older)
        assert register.sweep_ttl() == []
        register.begin_cycle()  # cycle 5: 3 cycles stale -> dropped
        assert register.sweep_ttl() == ["h1"]
        assert register.keys() == []

    def test_sweep_ttl_keeps_hashes_seen_every_cycle(self):
        register = TriggerHashRegister(ttl_cycles=2)
        for cycle in range(6):
            register.begin_cycle()
            register.touch("h1")
            assert register.sweep_ttl() == []
        assert len(register) == 1

    def test_sweep_ttl_drops_entries_older_than_ttl_hours(self):
        base = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        register = TriggerHashRegister(ttl_hours=1.0, now_fn=lambda: base)
        register.begin_cycle()
        register.touch("h1")
        assert register.sweep_ttl() == []
        # One hour and one second later the entry is outside the window.
        register._now_fn = lambda: base + timedelta(hours=1, seconds=1)
        assert register.sweep_ttl() == ["h1"]

    def test_zero_ttl_disables_both_axes(self):
        base = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        register = TriggerHashRegister(ttl_cycles=0, ttl_hours=0.0, now_fn=lambda: base)
        register.begin_cycle()
        register.touch("h1")
        for cycle in range(50):
            register.begin_cycle()
        assert register.sweep_ttl(now=base + timedelta(days=400)) == []
        assert len(register) == 1

    def test_snapshot_is_serialisable(self):
        register = TriggerHashRegister()
        register.touch("h1")
        snapshot = register.snapshot()
        assert snapshot["h1"]["seen_cycles"] == 1
        assert isinstance(snapshot["h1"]["first_seen_at"], str)


# ---------------------------------------------------------------------------
# Criterion 4 (part 1): register rebuild from notes.md
# ---------------------------------------------------------------------------


class TestRegisterRebuildFromLetters:
    @staticmethod
    def _letter(letter_id: str, trigger_hash: str, created: datetime, **extra: Any) -> dict:
        return {
            "letter_id": letter_id,
            "trigger_hash": trigger_hash,
            "state": "PENDING",
            "created": created.isoformat(),
            **extra,
        }

    def test_groups_letters_by_trigger_hash(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        letters = [
            self._letter("L1", "h-a", now - timedelta(hours=5)),
            self._letter("L2", "h-b", now - timedelta(hours=3)),
            self._letter("L3", "h-a", now - timedelta(hours=1)),
        ]
        register = TriggerHashRegister.from_pending_letters(letters, now=now)
        assert sorted(register.keys()) == ["h-a", "h-b"]
        entry = register.get("h-a")
        assert entry.first_seen_at == now - timedelta(hours=5)
        assert entry.last_seen_at == now - timedelta(hours=1)
        assert entry.seen_cycles == 1  # two coexisting letters -> one extra cycle

    def test_applies_ttl_on_reload(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        letters = [
            self._letter("old", "h-stale", now - timedelta(hours=50)),
            self._letter("fresh", "h-live", now - timedelta(minutes=5)),
        ]
        register = TriggerHashRegister.from_pending_letters(letters, ttl_hours=24, now=now)
        assert register.keys() == ["h-live"], "expired entries are dropped on reload"

    def test_restores_re_fire_count_from_frontmatter(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        letters = [
            self._letter("L1", "h-a", now, re_fire_count=2),
            self._letter("L2", "h-a", now, re_fire_count=4),
        ]
        register = TriggerHashRegister.from_pending_letters(letters, now=now)
        assert register.get("h-a").re_fire_count == 4

    def test_ignores_letters_without_a_trigger_hash(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        register = TriggerHashRegister.from_pending_letters(
            [{"letter_id": "L1", "state": "PENDING"}, "not-a-dict"], now=now
        )
        assert len(register) == 0

    def test_unparseable_created_falls_back_to_now(self):
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        register = TriggerHashRegister.from_pending_letters(
            [{"letter_id": "L1", "trigger_hash": "h-a", "created": "not-a-date"}],
            ttl_hours=1,
            now=now,
        )
        assert register.get("h-a").last_seen_at == now


# ---------------------------------------------------------------------------
# Criterion 1: suppression is bounded by the configured window
# ---------------------------------------------------------------------------


class TestSuppressionIsBounded:
    def test_suppression_never_outlives_the_window(self, engine_factory):
        """A chronic condition is suppressed at most N-1 cycles in a row."""
        store = FakeLetterStore()
        counter = {"n": 0}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}")]

        engine, _ = engine_factory(
            store=store,
            gen=gen,
            config=StubConfig(desire_dedup={"re_fire_after_cycles": 3}),
        )
        state = chronic_state()
        written_cycles: list[int] = []
        for cycle in range(1, 13):
            before = len(store.appended)
            engine.generate_desires(state)
            if len(store.appended) > before:
                written_cycles.append(cycle)
        # Letters land on cycles 1, 3, 6, 9, 12: the first window closes at N and
        # every later window re-fires exactly every N cycles.
        assert written_cycles == [1, 3, 6, 9, 12]
        gaps = [b - a - 1 for a, b in pairwise(written_cycles)]
        assert max(gaps) == 2, "suppression is bounded by re_fire_after_cycles - 1"
        assert len(store.pending_with_hash(CHRONIC_HASH)) == 1, (
            "exactly one open letter per chronic condition"
        )

    def test_consecutive_suppressed_cycles_are_bounded(self, engine_factory):
        """N=4 -> letters on cycles 1, 4, 8, 12; never more than 3 suppressed runs."""
        store = FakeLetterStore()
        counter = {"n": 0}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}")]

        engine, written = engine_factory(
            store=store,
            gen=gen,
            config=StubConfig(desire_dedup={"re_fire_after_cycles": 4}),
        )
        state = chronic_state()
        for _ in range(12):
            engine.generate_desires(state)
        assert store.appended == ["d1", "d4", "d8", "d12"]
        assert len(written) == 4

    def test_policy_fails_open_when_tracking_expired(self):
        """Criterion 1 guard: a lingering PENDING letter whose register entry
        expired via TTL is re-surfaced, never suppressed into silence."""
        store = FakeLetterStore()
        store.letters.append(
            {
                "letter_id": "ancient",
                "trigger_hash": CHRONIC_HASH,
                "state": "PENDING",
                "created": (datetime.now(UTC) - timedelta(days=400)).isoformat(),
            }
        )
        policy = TriggerHashPolicy(
            load_dedup_policy(StubConfig(desire_dedup={"ttl_hours": 24})),
            store=store,
        )
        assert policy.register.keys() == [], "TTL is applied when tracking reloads"
        decision = policy.evaluate(make_desire("successor"))
        assert decision.write is True
        assert decision.re_fired is True
        assert decision.closed_letter_ids == ["ancient"]
        assert decision.successor_letter_id == "successor"

    def test_ttl_drops_tracking_for_hashes_that_stop_appearing(self, engine_factory):
        """TTL bounds register memory: conditions that vanish are forgotten."""
        store = FakeLetterStore()
        counter = {"n": 0}
        active = {"hash": "h-a"}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}", active["hash"])]

        engine, _ = engine_factory(
            store=store,
            gen=gen,
            config=StubConfig(desire_dedup={"ttl_cycles": 2}),
        )
        engine.generate_desires(chronic_state())
        assert engine._dedup_policy.register.keys() == ["h-a"]
        active["hash"] = "h-b"  # the condition changed: h-a stops appearing
        for _ in range(3):
            engine.generate_desires(chronic_state())
        assert "h-a" not in engine._dedup_policy.register, "stale entry swept by TTL"
        assert "h-b" in engine._dedup_policy.register

    def test_suppression_disabled_writes_every_cycle(self, engine_factory):
        store = FakeLetterStore()
        counter = {"n": 0}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}")]

        engine, _ = engine_factory(
            store=store,
            gen=gen,
            config=StubConfig(desire_dedup={"suppress_duplicate_pending_letters": False}),
        )
        for _ in range(4):
            engine.generate_desires(chronic_state())
        assert store.appended == ["d1", "d2", "d3", "d4"]
        assert store.reflected == []

    def test_disabled_policy_is_a_passthrough(self, engine_factory):
        store = FakeLetterStore()
        counter = {"n": 0}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}")]

        engine, _ = engine_factory(
            store=store, gen=gen, config=StubConfig(desire_dedup={"enabled": False})
        )
        for _ in range(4):
            engine.generate_desires(chronic_state())
        assert store.appended == ["d1", "d2", "d3", "d4"]
        assert engine.get_dedup_stats()["tracked_hashes"] == 0


# ---------------------------------------------------------------------------
# Criterion 2: chronic gaps re-surface
# ---------------------------------------------------------------------------


class TestChronicRefire:
    def test_lasting_negative_valence_refires_after_n_cycles(self, engine_factory):
        """Required test: lasting negative valence re-fires after N cycles."""
        store = FakeLetterStore()
        counter = {"n": 0}

        def gen(state: SystemState) -> list[IntrinsicDesire]:
            counter["n"] += 1
            return [make_desire(f"d{counter['n']}")]

        engine, written = engine_factory(store=store, gen=gen, config=StubConfig())
        state = chronic_state(valence=-0.6)  # persists unchanged across all cycles

        run_cycles(engine, state, 2)
        assert store.appended == ["d1"], "cycle 2 is suppressed inside the window"
        assert store.by_id("d1")["state"] == "PENDING"

        engine.generate_desires(state)  # cycle 3 -> threshold met
        assert store.appended == ["d1", "d3"]
        assert store.by_id("d1")["state"] == "REFLECTED"
        successor = store.by_id("d3")
        assert successor["state"] == "PENDING"
        assert successor["re_fired"] is True
        assert successor["re_fire_count"] == 1
        assert "re-fired as d3" in store.reflected[0][1]
        assert written[-1].re_fired is True

        # Cadence continues on the configured period (N=3 -> 3, 6, 9).
        run_cycles(engine, state, 3)
        assert store.appended == ["d1", "d3", "d6"]
        entry = engine._dedup_policy.register.get(CHRONIC_HASH)
        assert entry.re_fire_count == 2
        assert len(store.pending_with_hash(CHRONIC_HASH)) == 1

    def test_real_pipeline_lasting_negative_valence_refires(self, engine_factory, notes_path):
        """End-to-end: real generators + real future_letters store, no mocks."""
        engine = IntrinsicDesireEngine(AutonomyConfig())
        # Only the ethical-valence generator is active; the rest stay empty so
        # the chronic condition under test is unambiguous.
        for name in GENERATOR_METHODS:
            if name != "_generate_ethical_desires":
                setattr(engine, name, lambda st: [])
        state = chronic_state(valence=-0.6)
        target_hash = engine._compute_trigger_hash("ethical_valence_-0.60")
        config = FutureLettersConfig(notes_path=notes_path)

        first = engine.generate_desires(state)
        assert any(d.trigger_hash == target_hash for d in first)
        letters = parse_letters(config=config)
        assert [lt["letter_id"] for lt in letters if lt["trigger_hash"] == target_hash]

        engine.generate_desires(state)  # cycle 2: suppressed
        letters = parse_letters(config=config)
        target_letters = [lt for lt in letters if lt["trigger_hash"] == target_hash]
        assert len(target_letters) == 1
        assert target_letters[0]["state"] == "PENDING"

        engine.generate_desires(state)  # cycle 3: re-fire
        letters = parse_letters(config=config)
        target_letters = [lt for lt in letters if lt["trigger_hash"] == target_hash]
        states = {lt["letter_id"]: lt["state"] for lt in target_letters}
        assert "REFLECTED" in states.values()
        pending = [lt for lt in target_letters if lt["state"] == "PENDING"]
        assert len(pending) == 1
        assert pending[0]["re_fired"] == "True"
        assert int(pending[0]["re_fire_count"]) == 1
        closed = next(lt for lt in target_letters if lt["letter_id"] in states)
        assert closed["state"] in {"REFLECTED"}

    def test_refire_cadence_follows_the_configured_threshold(self, engine_factory):
        # Letters land on cycle 1 and then every N cycles; the desire-id counter
        # advances on every cycle, so the ids follow the cycle numbers.
        for threshold, cycles, expected in (
            (2, 7, ["d1", "d2", "d4", "d6"]),
            (5, 11, ["d1", "d5", "d10"]),
        ):
            store = FakeLetterStore()
            counter = {"n": 0}

            def gen(state: SystemState) -> list[IntrinsicDesire]:
                counter["n"] += 1
                return [make_desire(f"d{counter['n']}")]

            engine, _ = engine_factory(
                store=store,
                gen=gen,
                config=StubConfig(desire_dedup={"re_fire_after_cycles": threshold}),
            )
            for _ in range(cycles):
                engine.generate_desires(chronic_state())
            assert store.appended == expected

    def test_hours_based_refire_is_restart_safe(self, engine_factory):
        """Wall-clock threshold re-fires from the letter's persisted 'created'."""
        store = FakeLetterStore()
        store.letters.append(
            {
                "letter_id": "old-letter",
                "trigger_hash": CHRONIC_HASH,
                "state": "PENDING",
                "created": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            }
        )
        engine, _ = engine_factory(
            store=store,
            gen=lambda st: [make_desire("fresh")],
            config=StubConfig(
                desire_dedup={"re_fire_after_hours": 1.0, "re_fire_after_cycles": 99}
            ),
        )
        engine.generate_desires(chronic_state())
        assert store.by_id("old-letter")["state"] == "REFLECTED"
        assert store.appended == ["fresh"]

    def test_refire_escalates_priority_by_default(self, engine_factory):
        store = FakeLetterStore()
        store.letters.append(
            {
                "letter_id": "low-letter",
                "trigger_hash": CHRONIC_HASH,
                "state": "PENDING",
                "priority": "LOW",
                "created": datetime.now(UTC).isoformat(),
            }
        )
        engine, _ = engine_factory(
            store=store,
            # intensity 0.4 -> base letter priority LOW
            gen=lambda st: [make_desire("bumped", intensity=0.4)],
            config=StubConfig(desire_dedup={"re_fire_after_cycles": 1}),
        )
        engine.generate_desires(chronic_state())
        assert store.by_id("bumped")["priority"] == "MEDIUM"

    def test_refire_without_escalation_keeps_priority(self, engine_factory):
        store = FakeLetterStore()
        store.letters.append(
            {
                "letter_id": "low-letter",
                "trigger_hash": CHRONIC_HASH,
                "state": "PENDING",
                "created": datetime.now(UTC).isoformat(),
            }
        )
        engine, _ = engine_factory(
            store=store,
            gen=lambda st: [make_desire("steady", intensity=0.4)],
            config=StubConfig(
                desire_dedup={"re_fire_after_cycles": 1, "re_fire_escalate_priority": False}
            ),
        )
        engine.generate_desires(chronic_state())
        assert store.by_id("steady")["priority"] == "LOW"

    def test_high_priority_is_not_escalated_further(self):
        assert escalate_priority("HIGH") == "HIGH"
        assert escalate_priority("LOW") == "MEDIUM"
        assert escalate_priority("MEDIUM") == "HIGH"
        assert escalate_priority("UNKNOWN") == "UNKNOWN"
        assert escalate_priority(None) == "LOW"


# ---------------------------------------------------------------------------
# Criterion 3: within-cycle dedup still holds
# ---------------------------------------------------------------------------


class TestWithinCycleDedupHolds:
    def test_duplicate_hashes_in_one_cycle_yield_one_desire(self, engine_factory):
        engine, _ = engine_factory(
            gen=lambda st: [
                make_desire("first", "h-dup"),
                make_desire("duplicate", "h-dup"),
            ]
        )
        result = engine.generate_desires(chronic_state())
        assert [d.id for d in result] == ["first"]

    def test_register_never_filters_output_across_cycles(self, engine_factory):
        store = FakeLetterStore()
        engine, written = engine_factory(
            store=store, gen=lambda st: [make_desire("stable", CHRONIC_HASH)]
        )
        state = chronic_state()
        outputs = run_cycles(engine, state, 5)
        # Every cycle still RETURNS the desire (generation is never suppressed
        # cross-cycle); only the letter writes are gated.
        assert len(outputs) == 5
        assert all({d.trigger_hash for d in out} == {CHRONIC_HASH} for out in outputs)
        # Letters: with the default N=3 the window closes on cycle 3, so writes
        # land on cycles 1 and 3 and cycles 2, 4, 5 are suppressed.
        assert len(written) == 2
        assert store.appended == ["stable", "stable"]
        stats = engine.get_dedup_stats()
        assert stats["letters_written"] == 2
        assert stats["letters_suppressed"] == 3

    def test_begin_cycle_touches_each_surviving_hash_once(self, engine_factory):
        store = FakeLetterStore()
        engine, _ = engine_factory(
            store=store,
            gen=lambda st: [make_desire("a", "h-a"), make_desire("b", "h-b")],
        )
        engine.generate_desires(chronic_state())
        register = engine._dedup_policy.register
        assert register.get("h-a").seen_cycles == 1
        assert register.get("h-b").seen_cycles == 1
        assert register.cycle == 1

    def test_ttl_sweep_runs_at_the_start_of_each_cycle(self, engine_factory):
        store = FakeLetterStore()
        engine, _ = engine_factory(
            store=store,
            gen=lambda st: [make_desire("a", "h-a")],
            config=StubConfig(desire_dedup={"ttl_cycles": 1}),
        )
        engine.generate_desires(chronic_state())
        # A different hash appears: the old one is one cycle stale but ttl_cycles=1
        # keeps it; on the next cycle without it, the sweep drops it.
        engine._dedup_policy.register.touch("h-other")
        engine._begin_dedup_cycle([])
        assert "h-a" in engine._dedup_policy.register
        engine._begin_dedup_cycle([])
        assert "h-a" not in engine._dedup_policy.register


# ---------------------------------------------------------------------------
# Criterion 4: restart persistence
# ---------------------------------------------------------------------------


class TestRestartPersistence:
    def test_new_engine_rebuilds_register_from_notes_md(self, notes_path):
        engine = IntrinsicDesireEngine(AutonomyConfig())
        engine._write_desire_to_notes(make_desire("persisted", CHRONIC_HASH))
        config = FutureLettersConfig(notes_path=notes_path)
        assert parse_letters(config=config)[0]["trigger_hash"] == CHRONIC_HASH

        restarted = IntrinsicDesireEngine(AutonomyConfig())
        assert restarted._dedup_policy is None, "policy is lazy until first use"
        register = restarted._get_dedup_policy().register
        entry = register.get(CHRONIC_HASH)
        assert entry is not None, "register is rebuilt from notes.md on first use"
        assert entry.seen_cycles == 0, "cycle window restarts; hours stay exact"

    def test_restarted_engine_suppresses_instead_of_duplicating(self, notes_path):
        engine = IntrinsicDesireEngine(AutonomyConfig())
        engine._write_desire_to_notes(make_desire("first-letter", CHRONIC_HASH))
        config = FutureLettersConfig(notes_path=notes_path)

        restarted = IntrinsicDesireEngine(AutonomyConfig())
        restarted._write_desire_letter(make_desire("second-desire", CHRONIC_HASH))
        letters = parse_letters(config=config)
        assert [lt["letter_id"] for lt in letters] == ["first-letter"], (
            "a restart must not duplicate a still-pending letter"
        )

    def test_restarted_engine_applies_ttl_expiry_on_reload(self, notes_path, monkeypatch):
        """An expired PENDING letter is re-surfaced, and its tracking is dropped."""
        old = datetime.now(UTC) - timedelta(hours=50)
        config = StubConfig(desire_dedup={"ttl_hours": 24})
        # Seed notes.md with an ancient PENDING letter via the real pipeline.
        letter = make_desire("ancient", CHRONIC_HASH).to_letter_dict()
        letter["created"] = old.isoformat()
        append_letter(FutureLettersConfig(notes_path=notes_path), letter)

        restarted = IntrinsicDesireEngine(AutonomyConfig())
        monkeypatch.setattr(
            restarted,
            "_create_dedup_policy",
            lambda: TriggerHashPolicy(load_dedup_policy(config)),
        )
        assert restarted._get_dedup_policy().register.keys() == [], (
            "TTL is applied when the register is reloaded"
        )
        restarted._write_desire_letter(make_desire("successor", CHRONIC_HASH))
        letters = {
            lt["letter_id"]: lt
            for lt in parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        }
        assert letters["ancient"]["state"] == "REFLECTED"
        assert letters["successor"]["state"] == "PENDING"

    def test_no_json_trigger_store_is_recreated(self, tmp_path, monkeypatch, notes_path):
        """Restart hygiene: notes.md is the only durable state (GAP1-P2-1/P2-3)."""
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        engine = IntrinsicDesireEngine(AutonomyConfig())
        run_cycles(engine, chronic_state(), 3)
        produced = [
            path
            for path in home.rglob("*")
            if path.is_file() and ("trigger" in path.name.lower() and path.suffix == ".json")
        ]
        assert produced == [], f"no JSON trigger store may be recreated: {produced}"
        assert notes_path.exists(), "letters still land in notes.md"

    def test_persisted_desire_model_does_not_leak_transient_flags(self, engine_factory):
        """Re-fire flags are transient: to_dict()/from_dict() stay clean."""
        store = FakeLetterStore()
        engine, written = engine_factory(
            store=store,
            gen=lambda st: [make_desire("plain")],
            config=StubConfig(desire_dedup={"re_fire_after_cycles": 1}),
        )
        engine.generate_desires(chronic_state())  # cycle 1 write
        engine.generate_desires(chronic_state())  # cycle 2 re-fire
        refired = written[-1]
        assert refired.re_fired is True, "the instance carries the transient flag"
        assert "re_fired" not in refired.to_dict(), "flags never reach serialization"
        round_tripped = IntrinsicDesire.from_dict(
            {
                "id": "plain",
                "desire_type": "mastery",
                "intensity": 0.6,
                "source": "valence_gap",
                "description": "x",
                "related_motive": "ethical_A_O",
                "valence_gap": 0.6,
                "suggested_goal": "x",
                "trigger_hash": CHRONIC_HASH,
            }
        )
        assert not hasattr(round_tripped, "re_fired")
        assert "re_fired" not in make_desire("x").to_dict()


# ---------------------------------------------------------------------------
# Letter annotation + store adapter
# ---------------------------------------------------------------------------


class TestLetterAnnotation:
    def test_noop_for_ordinary_desire(self):
        desire = make_desire("plain")
        letter = desire.to_letter_dict()
        before = dict(letter)
        assert apply_dedup_letter_annotation(letter, desire) is letter
        assert letter == before

    def test_adds_frontmatter_and_body_provenance(self):
        desire = make_desire("refired", intensity=0.4)
        desire.re_fired = True
        desire.re_fire_count = 3
        desire.re_fired_at = "2026-12-16T12:00:00+00:00"
        desire.re_fired_supersedes = ["old-1", "old-2"]
        desire.re_fire_escalate_priority = True  # stamped by prepare_re_fire
        letter = apply_dedup_letter_annotation(desire.to_letter_dict(), desire)
        assert letter["re_fired"] is True
        assert letter["re_fire_count"] == 3
        assert letter["re_fired_at"] == "2026-12-16T12:00:00+00:00"
        assert letter["title"].endswith("(re-fired #3)")
        assert "**Re-fire**: #3" in letter["content"]
        assert "**Supersedes**: old-1, old-2" in letter["content"]
        assert letter["priority"] == "MEDIUM"  # LOW bumped by escalation

    def test_escalation_flag_respected(self):
        desire = make_desire("refired", intensity=0.4)
        desire.re_fired = True
        desire.re_fire_count = 1
        desire.re_fire_escalate_priority = False
        letter = apply_dedup_letter_annotation(desire.to_letter_dict(), desire)
        assert letter["priority"] == "LOW"

    def test_garbage_re_fire_count_is_ignored(self):
        desire = make_desire("broken")
        desire.re_fire_count = "not-a-number"
        letter = make_desire("broken").to_letter_dict()
        assert apply_dedup_letter_annotation(letter, desire) == letter


class TestStoreAdapter:
    def test_unavailable_store_fails_open(self, engine_factory):
        """A letter store that cannot be read must never suppress a desire."""
        store = FakeLetterStore(raise_on_pending=True)
        engine, written = engine_factory(store=store, gen=lambda st: [make_desire("a")])
        run_cycles(engine, chronic_state(), 3)
        assert len(written) == 3, "fail-open: every cycle still writes"
        assert engine.get_dedup_stats()["letters_suppressed"] == 0

    def test_mark_reflected_round_trip(self, notes_path):
        from autonomy_core.desire_dedup import FutureLettersStore

        engine = IntrinsicDesireEngine(AutonomyConfig())
        engine._write_desire_to_notes(make_desire("to-close", CHRONIC_HASH))
        store = FutureLettersStore()
        assert store.pending_letters()[0]["letter_id"] == "to-close"
        assert store.mark_reflected("to-close", "re-fired as successor at now")
        letters = {
            lt["letter_id"]: lt
            for lt in parse_letters(config=FutureLettersConfig(notes_path=notes_path))
        }
        assert letters["to-close"]["state"] == "REFLECTED"
        assert letters["to-close"]["reflected"] == "re-fired as successor at now"

    def test_re_fire_frontmatter_survives_parse_round_trip(self, notes_path):
        from future_letters.notes import append_letter

        letter = make_desire("rf", intensity=0.4).to_letter_dict()
        letter.update(
            {"re_fired": True, "re_fired_at": "2026-12-16T12:00:00+00:00", "re_fire_count": 2}
        )
        append_letter(FutureLettersConfig(notes_path=notes_path), letter)
        parsed = parse_letters(config=FutureLettersConfig(notes_path=notes_path))[0]
        assert parsed["re_fired"] == "True"
        assert parsed["re_fire_count"] == "2"


# ---------------------------------------------------------------------------
# Engine wiring / resilience
# ---------------------------------------------------------------------------


class TestEngineWiring:
    def test_policy_is_lazy_and_stats_are_empty_before_first_cycle(self):
        engine = IntrinsicDesireEngine(AutonomyConfig())
        assert engine._dedup_policy is None
        assert engine.get_dedup_stats() == {}

    def test_engine_still_has_no_persistent_trigger_store(self):
        """GAP1-P2-1 guarantee extended: the register lives in notes.md, not JSON."""
        engine = IntrinsicDesireEngine(AutonomyConfig())
        for attr in (
            "_seen_triggers",
            "_triggers_path",
            "reset_seen_triggers",
            "_load_seen_triggers",
            "_save_seen_triggers",
        ):
            assert not hasattr(engine, attr), f"{attr} must stay removed"

    def test_policy_construction_failure_falls_back_to_unconditional_write(self, monkeypatch):
        engine = IntrinsicDesireEngine(AutonomyConfig())
        written: list[IntrinsicDesire] = []
        monkeypatch.setattr(engine, "_write_desire_to_notes", written.append)
        for name in GENERATOR_METHODS:
            monkeypatch.setattr(engine, name, lambda st: [])
        monkeypatch.setattr(
            engine,
            "_generate_valence_gap_desires",
            lambda st: [make_desire("a")],
        )

        def explode() -> TriggerHashPolicy:
            raise RuntimeError("policy construction failed")

        monkeypatch.setattr(engine, "_create_dedup_policy", explode)
        result = engine.generate_desires(chronic_state())
        assert [d.id for d in result] == ["a"]
        assert [d.id for d in written] == ["a"], "fail-open: the letter is still written"

    def test_write_desire_letter_reports_suppression(self, engine_factory):
        """The gate returns a bool: False when suppressed, True when written.

        The pending-letter set is read once per cycle (``begin_cycle`` clears the
        cache), so the duplicate is seeded *before* the cycle starts — exactly
        the restart situation, where notes.md already carries the letter.
        """
        store = FakeLetterStore()
        store.letters.append(
            {
                "letter_id": "seeded",
                "trigger_hash": CHRONIC_HASH,
                "state": "PENDING",
                "created": datetime.now(UTC).isoformat(),
            }
        )
        engine, written = engine_factory(
            store=store,
            gen=lambda st: [make_desire("cycle1")],
            config=StubConfig(desire_dedup={"re_fire_after_cycles": 5}),
        )
        engine.generate_desires(chronic_state())  # cycle 1: duplicate suppressed
        assert written == []
        assert store.appended == []

        assert engine._write_desire_letter(make_desire("dup")) is False, (
            "a duplicate hash inside the window is suppressed"
        )
        assert engine._write_desire_letter(make_desire("other", "h-unrelated")) is True, (
            "an unrelated trigger_hash is unaffected"
        )
        assert store.appended == ["other"]
