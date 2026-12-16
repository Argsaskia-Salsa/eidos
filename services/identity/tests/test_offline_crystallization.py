"""Phase 5.7 — Offline Crystallization (WhiteNoiseField) tests (5.7.1-5.7.6).

Covers: WhiteNoiseField Ornstein-Uhlenbeck synthesis + ground consolidation
from dream outputs (5.7.1), ``crystallize()`` irreducible-core output format
and persistence scoring (5.7.2), atrophy detection with 7-day grace +
exponential decay → archived (5.7.3), SOULManager integration
(``get_irreducible_core`` / ``apply_prers_deltas`` reinforcement / archive +
reinforce APIs, 5.7.4), MCP ``crystallize_identity`` tool + runner script +
systemd timer wiring (5.7.5).
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest

from identity.config import IdentityConfig
from identity.offline_crystallization import (
    ATROPHY_THRESHOLD,
    CRYSTALLIZATION_ECHO_PREFIX,
    DEFAULT_MAX_CONCEPTS,
    OfflineCrystallizer,
    WhiteNoiseField,
    consolidate_ground,
    extract_reinforcements,
    normalize_concept_id,
    parse_dream_cycle_update,
    parse_evolution_update,
    synthesize_ground,
)
from identity.soul import SoulManager
from identity.soul_manager import PRERS_DIMENSIONS, SOULManager

DAY = 86400.0
DIM = len(PRERS_DIMENSIONS)

EIDOS_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run_crystallization.py"
SYSTEMD_DIR = Path(__file__).resolve().parents[1] / "systemd"


# ---------------------------------------------------------------------------
# Fixtures + helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def soul_path(tmp_path: Path) -> Path:
    return tmp_path / "SOUL.md"


@pytest.fixture
def config(soul_path: Path) -> IdentityConfig:
    return IdentityConfig(soul_path=soul_path)


@pytest.fixture
def manager(config: IdentityConfig) -> SOULManager:
    mgr = SOULManager(config=config)
    mgr.load()
    return mgr


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    return tmp_path / "crystallization_state.json"


def dream_entry(
    ts: float,
    insights: list[str],
    prers: dict[str, float] | None = None,
    drift: float = 0.05,
) -> dict[str, Any]:
    """Build a canonical ``dream_cycle_update`` log entry (5.4.2 format)."""
    return {
        "timestamp": ts,
        "content": (
            f"dream_cycle_update: drift={drift:.4f}; "
            f"prers={json.dumps(prers or {})}; "
            "coupling_changes={}; lucidity_markers={}; "
            f"insights={json.dumps(insights)}"
        ),
    }


def evo_entry(ts: float, **updates: float) -> dict[str, Any]:
    """Build an ``evolution_update`` log entry."""
    parts = ", ".join(f"{k}={v}" for k, v in sorted(updates.items()))
    return {"timestamp": ts, "content": f"evolution_update: {parts}"}


def manual_entry(ts: float, content: str) -> dict[str, Any]:
    return {"timestamp": ts, "content": content}


def seed_log(manager: SOULManager, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Log entries into the manager and persist them to SOUL.md."""
    for entry in entries:
        manager.log_evolution(entry["content"], timestamp=entry["timestamp"])
    manager.save({}, None)
    return manager.get_evolution_log()


def by_id(concepts: list[Any], concept_id: str) -> Any:
    for concept in concepts:
        if concept.concept_id == concept_id:
            return concept
    raise AssertionError(f"concept {concept_id!r} not found")


# ---------------------------------------------------------------------------
# 5.7.1 — WhiteNoiseField (Ornstein-Uhlenbeck) + ground consolidation
# ---------------------------------------------------------------------------


class TestWhiteNoiseField:
    def test_seeded_trajectory_reproducible(self) -> None:
        ground = np.zeros(8, dtype=np.float32)
        f1 = WhiteNoiseField(dim=8, ground=ground, temperature=0.3, seed=42)
        f2 = WhiteNoiseField(dim=8, ground=ground, temperature=0.3, seed=42)
        t1 = f1.sample_trajectory(30)
        t2 = f2.sample_trajectory(30)
        assert all(np.array_equal(a, b) for a, b in zip(t1, t2))

    def test_different_seeds_diverge(self) -> None:
        ground = np.zeros(8, dtype=np.float32)
        f1 = WhiteNoiseField(dim=8, ground=ground, seed=1)
        f2 = WhiteNoiseField(dim=8, ground=ground, seed=2)
        assert not np.array_equal(f1.sample_trajectory(10)[-1], f2.sample_trajectory(10)[-1])

    def test_initial_state_near_ground(self) -> None:
        ground = np.ones(16, dtype=np.float32)
        field = WhiteNoiseField(dim=16, ground=ground, seed=3)
        assert np.max(np.abs(field.get_current_state() - ground)) < 0.1

    def test_mean_reversion_toward_ground(self) -> None:
        ground = np.full(8, 0.5, dtype=np.float32)
        field = WhiteNoiseField(dim=8, ground=ground, temperature=0.5, momentum=0.9, seed=7)
        # Push far away, then let the OU process pull it back.
        field.state = ground + 5.0
        for _ in range(400):
            field.step()
        assert float(np.mean(np.abs(field.get_current_state() - ground))) < 0.5

    def test_temperature_clamped(self) -> None:
        field = WhiteNoiseField(dim=4, ground=np.zeros(4, dtype=np.float32))
        field.set_temperature(5.0)
        assert field.temperature == 1.0
        field.set_temperature(0.0)
        assert field.temperature == 0.01

    def test_higher_temperature_larger_variance(self) -> None:
        ground = np.zeros(8, dtype=np.float32)
        low = WhiteNoiseField(dim=8, ground=ground, temperature=0.05, seed=11)
        high = WhiteNoiseField(dim=8, ground=ground, temperature=0.9, seed=11)
        traj_low = np.stack(low.sample_trajectory(300))
        traj_high = np.stack(high.sample_trajectory(300))
        assert float(np.var(traj_high[:, 0])) > float(np.var(traj_low[:, 0]))

    def test_sample_trajectory_and_history(self) -> None:
        field = WhiteNoiseField(dim=6, ground=np.zeros(6, dtype=np.float32), seed=5)
        traj = field.sample_trajectory(25, dt=0.5)
        assert len(traj) == 25
        history = field.get_history_array()
        assert history.shape == (25, 6)

    def test_history_array_empty(self) -> None:
        field = WhiteNoiseField(dim=4, ground=np.zeros(4, dtype=np.float32))
        assert field.get_history_array().shape == (0, 4)

    def test_reset_clears_history_and_repositions(self) -> None:
        ground = np.full(4, 2.0, dtype=np.float32)
        field = WhiteNoiseField(dim=4, ground=ground, seed=9)
        field.sample_trajectory(10)
        field.reset(near_ground=True)
        assert field.get_history_array().shape == (0, 4)
        assert np.max(np.abs(field.get_current_state() - ground)) < 0.1
        field.reset(near_ground=False)
        assert np.max(np.abs(field.get_current_state())) > 0.1

    def test_step_returns_copy(self) -> None:
        field = WhiteNoiseField(dim=4, ground=np.zeros(4, dtype=np.float32), seed=2)
        state = field.step()
        state[:] = 99.0
        assert not np.allclose(field.get_current_state(), 99.0)


class TestGroundConsolidation:
    def test_synthesize_ground_from_prers_deltas(self) -> None:
        now = time.time()
        entries = [
            dream_entry(now - DAY, ["x"], prers={"PRER-1": 1.0}),
            dream_entry(now - 2 * DAY, ["y"], prers={"PRER-1": 1.0, "PRER-2": -0.5}),
        ]
        ground = synthesize_ground(entries)
        assert ground.shape == (DIM,)
        assert abs(float(np.linalg.norm(ground)) - 1.0) < 1e-5
        idx1 = PRERS_DIMENSIONS.index("PRER-1")
        assert ground[idx1] > 0

    def test_synthesize_ground_ignores_non_dream_entries(self) -> None:
        now = time.time()
        entries = [evo_entry(now - DAY, architectural_clarity=0.7), manual_entry(now - DAY, "note")]
        ground = synthesize_ground(entries)
        expected = np.ones(DIM, dtype=np.float32) / math.sqrt(DIM)
        assert np.allclose(ground, expected)

    def test_synthesize_ground_unknown_dims_skipped(self) -> None:
        now = time.time()
        entries = [dream_entry(now - DAY, ["x"], prers={"PRER-99": 1.0, "nonsense": 2.0})]
        ground = synthesize_ground(entries)
        expected = np.ones(DIM, dtype=np.float32) / math.sqrt(DIM)
        assert np.allclose(ground, expected)

    def test_consolidate_ground_slow_blend(self) -> None:
        previous = np.array([1.0, 0.0], dtype=np.float32)
        dream = np.array([0.0, 1.0], dtype=np.float32)
        blended = consolidate_ground(previous, dream, blend=0.9)
        assert abs(float(np.linalg.norm(blended)) - 1.0) < 1e-5
        # 0.9 old + 0.1 new, normalized: old dimension stays dominant.
        assert blended[0] > blended[1]

    def test_consolidate_ground_missing_inputs(self) -> None:
        dream = np.array([3.0, 4.0], dtype=np.float32)
        assert np.allclose(consolidate_ground(None, dream), dream / 5.0)
        prev = np.array([1.0, 0.0], dtype=np.float32)
        assert np.allclose(consolidate_ground(prev, None), prev)
        fallback = consolidate_ground(None, None)
        assert abs(float(np.linalg.norm(fallback)) - 1.0) < 1e-5


# ---------------------------------------------------------------------------
# Entry parsing + reinforcement extraction
# ---------------------------------------------------------------------------


class TestEntryParsing:
    def test_parse_dream_cycle_update_full(self) -> None:
        body = (
            "drift=0.1234; "
            'prers={"PRER-1": 0.5, "PRER-4": -0.2}; '
            'coupling_changes={"added": ["A_W"]}; '
            'lucidity_markers={"score": 0.8}; '
            'insights=["alpha", "beta"]'
        )
        parsed = parse_dream_cycle_update(body)
        assert parsed["drift"] == pytest.approx(0.1234)
        assert parsed["prers"] == {"PRER-1": 0.5, "PRER-4": -0.2}
        assert parsed["insights"] == ["alpha", "beta"]
        assert parsed["coupling_changes"] == {"added": ["A_W"]}

    def test_parse_dream_cycle_update_semicolons_in_json_survive(self) -> None:
        # Plain semicolons inside JSON string values survive the field-boundary
        # split; a literal "; <fieldkey>=" inside a value would mis-split
        # (documented limitation — never produced by the reference formatter).
        body = (
            "drift=0.0500; prers={}; coupling_changes={}; lucidity_markers={}; "
            'insights=["note; still one insight", "second"]'
        )
        parsed = parse_dream_cycle_update(body)
        assert parsed["insights"] == ["note; still one insight", "second"]

    def test_parse_dream_cycle_update_malformed_json_failsoft(self) -> None:
        body = "drift=oops; prers={broken; coupling_changes={}; lucidity_markers={}; insights=[x]"
        parsed = parse_dream_cycle_update(body)
        assert parsed["drift"] == 0.0
        assert parsed["prers"] == {}
        assert parsed["insights"] == []

    def test_parse_evolution_update(self) -> None:
        assert parse_evolution_update("architectural_clarity=0.7, risk_calibration=0.2") == {
            "architectural_clarity": 0.7,
            "risk_calibration": 0.2,
        }
        assert parse_evolution_update("bad=value, ok=1") == {"ok": 1.0}

    def test_normalize_concept_id(self) -> None:
        assert normalize_concept_id("Memory Consolidation!") == "memory_consolidation"
        assert normalize_concept_id("  ") == "concept"
        assert len(normalize_concept_id("x" * 100)) == 64

    def test_extract_reinforcements_kinds(self) -> None:
        now = time.time()
        entries = [
            dream_entry(now - DAY, ["alpha idea"], prers={"PRER-1": 0.1}),
            evo_entry(now - DAY, clarity=0.5),
            manual_entry(now - DAY, "free form note"),
            {
                "timestamp": now - DAY,
                "content": "crystallization_run: concepts=1, archived=0",
            },
            {
                "timestamp": now - DAY,
                "content": (
                    "dream_cycle_update: drift=0.0100; prers={}; coupling_changes={}; "
                    "lucidity_markers={}; "
                    f"insights={json.dumps([CRYSTALLIZATION_ECHO_PREFIX + 'alpha_idea'])}"
                ),
            },
        ]
        events = extract_reinforcements(entries)
        ids = [e.concept_id for e in events]
        assert "alpha_idea" in ids
        assert "clarity" in ids
        assert "free_form_note" in ids
        # crystallization_run echo + prers reinforcement echo are skipped
        assert ids.count("alpha_idea") == 1
        prers_event = by_id(events, "alpha_idea")
        assert prers_event.prers == {"prer-1": 0.1}
        assert prers_event.kind == "dream_cycle_update"


# ---------------------------------------------------------------------------
# 5.7.2 — crystallize() output format + persistence scoring
# ---------------------------------------------------------------------------


class TestCrystallizeOutput:
    def test_crystallize_empty_inputs(self) -> None:
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize([], {}, now=time.time())
        assert result.concepts == []
        assert result.archived == []
        assert len(result.ground) == DIM
        assert abs(float(np.linalg.norm(result.ground)) - 1.0) < 1e-5

    def test_crystallize_output_format(self) -> None:
        now = time.time()
        entries = [dream_entry(now - DAY, ["alpha idea"], prers={"PRER-1": 0.1})]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, {}, now=now)
        assert len(result.concepts) == 1
        concept = result.concepts[0]
        assert concept.concept_id == "alpha_idea"
        assert concept.text == "alpha idea"
        assert 0.0 <= concept.persistence_score <= 1.0
        assert 0.0 <= concept.resonance <= 1.0
        assert concept.reinforcement_count == 1
        assert concept.status == "active"
        assert concept.first_seen <= concept.last_reinforced <= now
        assert "dream_cycle_update" in concept.source_kinds

    def test_to_dict_is_json_safe(self) -> None:
        now = time.time()
        entries = [dream_entry(now - DAY, ["alpha"], prers={"PRER-2": 0.3})]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, {"irreducible_core": []}, now=now)
        payload = result.to_dict()
        roundtrip = json.loads(json.dumps(payload))
        assert roundtrip == payload
        assert payload["summary"]["concepts_crystallized"] == 1
        assert payload["concepts"][0]["concept_id"] == "alpha"
        assert "crystallized_at" not in payload["concepts"][0]  # stamped by SOULManager.save

    def test_crystallize_max_concepts_cap(self) -> None:
        now = time.time()
        entries = [
            dream_entry(now - DAY, [f"concept_{i}"], drift=0.01 * (i + 1)) for i in range(10)
        ]
        cryst = OfflineCrystallizer(max_concepts=4, state_path=None)
        result = cryst.crystallize(entries, {}, now=now)
        assert len(result.concepts) <= 4
        result2 = cryst.crystallize(entries, {}, max_concepts=2, now=now)
        assert len(result2.concepts) <= 2

    def test_crystallize_sorted_by_persistence(self) -> None:
        now = time.time()
        entries = [
            dream_entry(now - DAY, ["weak idea"]),
            dream_entry(now - DAY, ["strong idea"], drift=0.09),
            dream_entry(now - 2 * DAY, ["strong idea"], drift=0.08),
            dream_entry(now - 3 * DAY, ["strong idea"], drift=0.07),
        ]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, {}, now=now)
        scores = [c.persistence_score for c in result.concepts]
        assert scores == sorted(scores, reverse=True)
        assert result.concepts[0].concept_id == "strong_idea"

    def test_crystallize_result_metadata(self) -> None:
        now = time.time()
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize([], {}, now=now)
        assert result.timestamp == now
        assert result.window_days == 7.0
        assert result.temperature == 0.15
        assert result.momentum == 0.95

    def test_window_filter_excludes_old_entries(self) -> None:
        now = time.time()
        entries = [dream_entry(now - 10 * DAY, ["ancient idea"])]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, {}, now=now)
        assert result.concepts == []


class TestPersistenceScoring:
    def test_frequency_saturation(self) -> None:
        now = time.time()
        many = [
            dream_entry(now - (i + 1) * DAY, ["repeated theme"], drift=0.01 * (i + 1))
            for i in range(6)
        ]
        few = [dream_entry(now - DAY, ["rare theme"])]
        cryst = OfflineCrystallizer(state_path=None)
        r_many = cryst.crystallize(many, {}, now=now)
        r_few = cryst.crystallize(few, {}, now=now)
        repeated = by_id(r_many.concepts, "repeated_theme")
        rare = by_id(r_few.concepts, "rare_theme")
        assert repeated.reinforcement_count == 6
        assert rare.reinforcement_count == 1
        assert repeated.persistence_score > rare.persistence_score

    def test_decay_grace_then_half_life(self) -> None:
        cryst = OfflineCrystallizer(state_path=None)
        assert cryst.decay_factor(0.0) == 1.0
        assert cryst.decay_factor(7.0) == 1.0  # grace boundary
        assert cryst.decay_factor(14.0) == pytest.approx(0.5)
        assert cryst.decay_factor(21.0) == pytest.approx(0.25)
        assert cryst.decay_factor(28.0) == pytest.approx(0.125)

    def test_persistence_within_resonance_band(self) -> None:
        """persistence = clamp01(base*decay) * (0.8 + 0.2*resonance)."""
        now = time.time()
        entries = [
            dream_entry(now - DAY, ["banded"], drift=0.05),
            dream_entry(now - 2 * DAY, ["banded"], drift=0.04),
        ]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, {}, now=now)
        concept = by_id(result.concepts, "banded")
        base = min(1.0, concept.reinforcement_count / 5.0)
        decay = cryst.decay_factor((now - concept.last_reinforced) / DAY)
        expected = max(0.0, min(1.0, base * decay)) * (0.8 + 0.2 * concept.resonance)
        assert concept.persistence_score == pytest.approx(expected, abs=1e-3)

    def test_resonance_sustained_beats_burst(self) -> None:
        now = time.time()
        # Sustained: one mention every day of the window (daily forcing).
        sustained = [
            dream_entry(now - (i + 1) * DAY, ["steady theme"], drift=0.01 * (i + 1))
            for i in range(7)
        ]
        # Burst: a single one-off mention mid-window.
        burst = [dream_entry(now - 3 * DAY, ["spike theme"], drift=0.05)]
        cryst = OfflineCrystallizer(seed=17, state_path=None)
        result = cryst.crystallize(sustained + burst, {}, now=now)
        steady = by_id(result.concepts, "steady_theme")
        spike = by_id(result.concepts, "spike_theme")
        assert steady.reinforcement_count == 7
        assert spike.reinforcement_count == 1
        assert steady.resonance > spike.resonance + 0.2

    def test_deterministic_with_seed(self) -> None:
        now = time.time()
        entries = [
            dream_entry(now - DAY, ["deterministic"], drift=0.05),
            dream_entry(now - 2 * DAY, ["deterministic"], drift=0.04),
        ]
        r1 = OfflineCrystallizer(seed=99, state_path=None).crystallize(entries, {}, now=now)
        r2 = OfflineCrystallizer(seed=99, state_path=None).crystallize(entries, {}, now=now)
        assert [c.to_dict() for c in r1.concepts] == [c.to_dict() for c in r2.concepts]

    def test_core_cumulative_counting_no_double_count(self) -> None:
        """Core concept count = core field + mentions after last_reinforced."""
        now = time.time()
        state = {
            "irreducible_core": [
                {
                    "concept_id": "old_theme",
                    "text": "old theme",
                    "crystallized_at": now - 10 * DAY,
                    "last_reinforced": now - 5 * DAY,
                    "reinforcement_count": 4,
                }
            ]
        }
        entries = [
            dream_entry(now - 4 * DAY, ["old theme"], drift=0.05),  # after last_reinforced
            dream_entry(now - 3 * DAY, ["old theme"], drift=0.04),
        ]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, state, now=now)
        concept = by_id(result.concepts, "old_theme")
        assert concept.reinforcement_count == 6  # 4 core + 2 fresh mentions


# ---------------------------------------------------------------------------
# 5.7.3 — atrophy detection
# ---------------------------------------------------------------------------


class TestAtrophy:
    def test_stale_core_concept_archived(self) -> None:
        now = time.time()
        state = {
            "irreducible_core": [
                {
                    "concept_id": "stale_theme",
                    "text": "stale theme",
                    "crystallized_at": now - 40 * DAY,
                    "last_reinforced": now - 40 * DAY,
                    "reinforcement_count": 5,
                }
            ]
        }
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize([], state, now=now)
        assert result.concepts == []
        assert len(result.archived) == 1
        archived = result.archived[0]
        assert archived.concept_id == "stale_theme"
        assert archived.status == "archived"
        # base 1.0 * decay(40d) ~ 0.038 * 0.8 < threshold
        assert archived.persistence_score < ATROPHY_THRESHOLD

    def test_fresh_core_concept_stays_active(self) -> None:
        now = time.time()
        state = {
            "irreducible_core": [
                {
                    "concept_id": "fresh_theme",
                    "text": "fresh theme",
                    "crystallized_at": now - 2 * DAY,
                    "last_reinforced": now - 2 * DAY,
                    "reinforcement_count": 5,
                }
            ]
        }
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize([], state, now=now)
        assert result.archived == []
        assert len(result.concepts) == 1
        assert result.concepts[0].concept_id == "fresh_theme"

    def test_high_threshold_archives_marginal_core_concept(self) -> None:
        now = time.time()
        state = {
            "irreducible_core": [
                {
                    "concept_id": "marginal",
                    "text": "marginal theme",
                    "crystallized_at": now - DAY,
                    "reinforcement_count": 1,
                }
            ]
        }
        cryst = OfflineCrystallizer(atrophy_threshold=0.25, state_path=None)
        result = cryst.crystallize([], state, now=now)
        assert result.concepts == []
        assert [c.concept_id for c in result.archived] == ["marginal"]

    def test_new_candidate_below_threshold_not_archived(self) -> None:
        """Fresh candidates below threshold are excluded, not archived."""
        now = time.time()
        cryst = OfflineCrystallizer(atrophy_threshold=0.5, state_path=None)
        result = cryst.crystallize([], {}, now=now)
        assert result.concepts == []
        assert result.archived == []

    def test_archived_concept_revival(self) -> None:
        now = time.time()
        state = {
            "irreducible_core": [],
            "archived_core": [
                {
                    "concept_id": "revived_theme",
                    "text": "revived theme",
                    "crystallized_at": now - 30 * DAY,
                    "archived_at": now - 10 * DAY,
                }
            ],
        }
        entries = [dream_entry(now - DAY, ["revived theme"], drift=0.05)]
        cryst = OfflineCrystallizer(state_path=None)
        result = cryst.crystallize(entries, state, now=now)
        assert result.archived == []
        assert [c.concept_id for c in result.concepts] == ["revived_theme"]


# ---------------------------------------------------------------------------
# 5.7.4 — SOULManager integration
# ---------------------------------------------------------------------------


class TestSOULIntegration:
    def test_run_writes_new_concepts(self, manager: SOULManager, state_path: Path) -> None:
        now = time.time()
        seed_log(
            manager,
            [
                dream_entry(now - DAY, ["alpha theme"], prers={"PRER-1": 0.2}),
                dream_entry(now - 2 * DAY, ["alpha theme"], prers={"PRER-1": 0.1}),
                dream_entry(now - DAY, ["beta theme"]),
            ],
        )
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        result = cryst.run(manager=manager)
        assert len(result.concepts) == 2
        core = manager.get_irreducible_core()
        assert {c["concept_id"] for c in core} == {"alpha_theme", "beta_theme"}
        assert all("crystallized_at" in c for c in core)
        assert all(c["status"] == "active" for c in core)

    def test_run_persists_across_reload(self, config: IdentityConfig, state_path: Path) -> None:
        now = time.time()
        manager = SOULManager(config=config)
        manager.load()
        seed_log(manager, [dream_entry(now - DAY, ["persist theme"], drift=0.05)])
        OfflineCrystallizer(seed=5, state_path=state_path).run(manager=manager)
        reloaded = SOULManager(config=config)
        reloaded.load()
        core = reloaded.get_irreducible_core()
        assert [c["concept_id"] for c in core] == ["persist_theme"]

    def test_run_reinforces_existing_concept(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(
            manager,
            [
                dream_entry(now - 2 * DAY, ["grow theme"], drift=0.05),
                dream_entry(now - DAY, ["grow theme"], drift=0.04),
            ],
        )
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        cryst.run(manager=manager)
        core = manager.get_irreducible_core()
        concept = next(c for c in core if c["concept_id"] == "grow_theme")
        first_count = concept["reinforcement_count"]
        first_score = concept["persistence_score"]

        # A fresh mention on a later day reinforces the core concept.
        manager.log_evolution(
            dream_entry(now - 0.5 * DAY, ["grow theme"], drift=0.03)["content"],
            timestamp=now - 0.5 * DAY,
        )
        manager.save({}, None)
        cryst.run(manager=manager)
        core2 = manager.get_irreducible_core()
        concept2 = next(c for c in core2 if c["concept_id"] == "grow_theme")
        assert concept2["reinforcement_count"] == first_count + 1
        assert concept2["last_reinforced"] > concept["last_reinforced"]
        assert concept2["persistence_score"] >= first_score

    def test_run_archives_stale_concept(self, manager: SOULManager, state_path: Path) -> None:
        now = time.time()
        manager.save(
            {},
            [
                {
                    "concept_id": "forgotten_theme",
                    "text": "forgotten theme",
                    "reinforcement_count": 5,
                }
            ],
        )
        # Backdate the crystallization (save() stamps crystallized_at=now).
        manager._irreducible_core[0]["crystallized_at"] = now - 40 * DAY
        manager._irreducible_core[0]["last_reinforced"] = now - 40 * DAY
        manager.save({}, None)

        seed_log(manager, [dream_entry(now - DAY, ["fresh theme"], drift=0.05)])
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        cryst.run(manager=manager)

        core_ids = {c["concept_id"] for c in manager.get_irreducible_core()}
        archived = manager.get_archived_core()
        assert "forgotten_theme" not in core_ids
        assert "fresh_theme" in core_ids
        assert [c["concept_id"] for c in archived] == ["forgotten_theme"]
        assert archived[0]["status"] == "archived"
        assert "archived_at" in archived[0]
        # Archive survives reload (frontmatter roundtrip).
        reloaded = SOULManager(config=manager.config)
        reloaded.load()
        assert [c["concept_id"] for c in reloaded.get_archived_core()] == ["forgotten_theme"]

    def test_run_revives_archived_concept(self, manager: SOULManager, state_path: Path) -> None:
        now = time.time()
        manager.save({}, [{"concept_id": "zombie_theme", "text": "zombie theme"}])
        manager._irreducible_core[0]["crystallized_at"] = now - 40 * DAY
        manager._irreducible_core[0]["last_reinforced"] = now - 40 * DAY
        manager.save({}, None)
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        cryst.run(manager=manager)  # archives zombie_theme
        assert [c["concept_id"] for c in manager.get_archived_core()] == ["zombie_theme"]

        # Re-reinforcement revives it: back out of the archive into the core.
        manager.log_evolution(
            dream_entry(now - DAY, ["zombie theme"], drift=0.05)["content"],
            timestamp=now - DAY,
        )
        manager.save({}, None)
        cryst.run(manager=manager)
        core_ids = {c["concept_id"] for c in manager.get_irreducible_core()}
        assert "zombie_theme" in core_ids
        assert manager.get_archived_core() == []

    def test_run_logs_crystallization_entry_deduped(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(manager, [dream_entry(now - DAY, ["logged theme"], drift=0.05)])
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        cryst.run(manager=manager)
        cryst.run(manager=manager)  # same UTC day -> day-dedup replaces
        run_entries = [
            e
            for e in manager.get_evolution_log()
            if e["content"].startswith("crystallization_run:")
        ]
        assert len(run_entries) == 1
        assert "concepts=" in run_entries[0]["content"]

    def test_run_applies_prers_reinforcement(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(
            manager,
            [
                dream_entry(now - DAY, ["resonant theme"], prers={"PRER-1": 0.4}),
                dream_entry(now - 2 * DAY, ["resonant theme"], prers={"PRER-1": 0.2}),
            ],
        )
        sig_before = manager.get_signature().copy()
        OfflineCrystallizer(seed=5, state_path=state_path).run(manager=manager)
        sig_after = manager.get_signature()
        assert not np.allclose(sig_before, sig_after)
        # The reinforcement is recorded as a dream_cycle_update echo entry.
        echoes = [
            e
            for e in manager.get_evolution_log()
            if CRYSTALLIZATION_ECHO_PREFIX in e["content"]
        ]
        assert echoes, "expected at least one PRERS-reinforcement echo entry"

    def test_echo_guard_prevents_self_reinforcement(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(
            manager,
            [dream_entry(now - DAY, ["solo theme"], prers={"PRER-2": 0.3})],
        )
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        cryst.run(manager=manager)
        result2 = cryst.run(manager=manager)
        ids = [c.concept_id for c in result2.concepts]
        assert "solo_theme" in ids
        assert not any(cid.startswith("crystallized_concept_reinforcement") for cid in ids)

    def test_run_dry_run_no_writes(
        self, manager: SOULManager, soul_path: Path, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(manager, [dream_entry(now - DAY, ["dry theme"], drift=0.05)])
        content_before = soul_path.read_text(encoding="utf-8")
        result = OfflineCrystallizer(seed=5, state_path=state_path).run(
            manager=manager, apply=False
        )
        assert len(result.concepts) == 1
        assert soul_path.read_text(encoding="utf-8") == content_before
        assert manager.get_irreducible_core() == []
        assert not state_path.exists()

    def test_run_state_file_ground_consolidation(
        self, manager: SOULManager, state_path: Path
    ) -> None:
        now = time.time()
        seed_log(
            manager,
            [dream_entry(now - DAY, ["grounded theme"], prers={"PRER-1": 0.5})],
        )
        cryst = OfflineCrystallizer(seed=5, state_path=state_path)
        result1 = cryst.run(manager=manager)
        assert state_path.exists()
        persisted = json.loads(state_path.read_text(encoding="utf-8"))
        assert persisted["version"] == 1
        assert len(persisted["ground"]) == DIM

        # A fresh crystallizer picks the persisted ground up and consolidates.
        cryst2 = OfflineCrystallizer(seed=5, state_path=state_path)
        loaded = cryst2.load_ground()
        assert loaded is not None
        assert np.allclose(loaded, np.asarray(result1.ground), atol=1e-6)
        result2 = cryst2.crystallize([], {}, now=now)
        # Consolidated ground stays unit-norm and blends old + new.
        assert abs(float(np.linalg.norm(result2.ground)) - 1.0) < 1e-5

    def test_run_via_facade(self, config: IdentityConfig, state_path: Path) -> None:
        now = time.time()
        facade = SoulManager(config)
        facade.load()
        facade.log_evolution(
            dream_entry(now - DAY, ["facade theme"], drift=0.05)["content"],
            timestamp=now - DAY,
        )
        facade.save({}, None)
        result = OfflineCrystallizer(seed=5, state_path=state_path).run(manager=facade)
        assert len(result.concepts) == 1
        assert [c["concept_id"] for c in facade.get_irreducible_core()] == ["facade_theme"]

    def test_soul_manager_new_apis(self, manager: SOULManager) -> None:
        manager.save({}, [{"concept_id": "api_theme", "text": "api theme"}])
        assert manager.reinforce_irreducible_concept(
            "api_theme", {"reinforcement_count": 9, "persistence_score": 0.5}
        )
        concept = manager.get_irreducible_core()[0]
        assert concept["reinforcement_count"] == 9
        assert concept["persistence_score"] == 0.5
        assert "concept_id" in concept  # never overwritten
        assert manager.archive_irreducible_concept("api_theme")
        assert manager.get_irreducible_core() == []
        assert manager.get_archived_core()[0]["concept_id"] == "api_theme"
        # Unknown ids are no-ops.
        assert manager.reinforce_irreducible_concept("nope", {"x": 1}) is False
        assert manager.archive_irreducible_concept("nope") is False


# ---------------------------------------------------------------------------
# 5.7.5 — MCP tool + runner script + systemd wiring
# ---------------------------------------------------------------------------


class TestMCPCrystallizeTool:
    @pytest.mark.asyncio
    async def test_crystallize_identity_tool_registered(self, tmp_path: Path) -> None:
        from identity.mcp_server import create_mcp_server

        config = IdentityConfig(soul_path=tmp_path / "SOUL.md")
        facade = SoulManager(config)
        with (
            patch("identity.mcp_server.DreamCycle"),
            patch("identity.mcp_server.BicameralOrchestrator"),
            patch("identity.mcp_server.SoulManager", return_value=facade),
        ):
            mcp = await create_mcp_server()
        tools = await mcp.list_tools()
        assert "crystallize_identity" in {tool.name for tool in tools}

    @pytest.mark.asyncio
    async def test_crystallize_identity_tool_dry_run(self, tmp_path: Path) -> None:
        from identity.mcp_server import create_mcp_server

        soul_path = tmp_path / "SOUL.md"
        config = IdentityConfig(soul_path=soul_path)
        facade = SoulManager(config)
        facade.load()
        now = time.time()
        facade.log_evolution(
            dream_entry(now - DAY, ["tool theme"], drift=0.05)["content"],
            timestamp=now - DAY,
        )
        facade.save({}, None)

        with (
            patch("identity.mcp_server.DreamCycle"),
            patch("identity.mcp_server.BicameralOrchestrator"),
            patch("identity.mcp_server.SoulManager", return_value=facade),
        ):
            mcp = await create_mcp_server()
        result = await mcp.call_tool(
            "crystallize_identity", {"max_concepts": 3, "apply": False}
        )
        payload = result.structured_content
        assert payload is not None
        assert payload["summary"]["concepts_crystallized"] == 1
        assert payload["concepts"][0]["concept_id"] == "tool_theme"
        # Dry run: nothing written to SOUL.md.
        assert facade.get_irreducible_core() == []


class TestRunnerScript:
    def _load_script(self):
        sys.path.insert(0, str(EIDOS_ROOT))
        spec = importlib.util.spec_from_file_location("run_crystallization", SCRIPT_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_runner_main_dry_run(self, tmp_path: Path) -> None:
        module = self._load_script()
        soul_path = tmp_path / "SOUL.md"
        # Seed an entry through a direct manager so the run has input.
        mgr = SOULManager(config=IdentityConfig(soul_path=soul_path))
        mgr.load()
        now = time.time()
        mgr.log_evolution(
            dream_entry(now - DAY, ["script theme"], drift=0.05)["content"],
            timestamp=now - DAY,
        )
        mgr.save({}, None)

        exit_code = module.main(
            [
                "--soul-path", str(soul_path),
                "--state-path", str(tmp_path / "state.json"),
                "--dry-run",
            ]
        )
        assert exit_code == 0
        # Dry run wrote no core concepts.
        assert mgr.get_irreducible_core() == []

    def test_runner_main_failure_returns_1(self, tmp_path: Path) -> None:
        module = self._load_script()
        not_a_file = tmp_path / "adir"
        not_a_file.mkdir()
        exit_code = module.main(
            ["--soul-path", str(not_a_file), "--state-path", str(tmp_path / "state.json")]
        )
        assert exit_code == 1


class TestSystemdWiring:
    def test_timer_scheduled_0630(self) -> None:
        timer = SYSTEMD_DIR / "identity-crystallization.timer"
        assert timer.exists()
        content = timer.read_text(encoding="utf-8")
        assert "OnCalendar=06:30" in content
        assert "Persistent=true" in content
        assert "WantedBy=timers.target" in content

    def test_service_runs_crystallization_script(self) -> None:
        service = SYSTEMD_DIR / "identity-crystallization.service"
        assert service.exists()
        content = service.read_text(encoding="utf-8")
        assert "Type=oneshot" in content
        assert "scripts/run_crystallization.py" in content
        assert "SyslogIdentifier=identity-crystallization" in content

    def test_default_max_concepts_matches_ghost_anchor_count(self) -> None:
        assert DEFAULT_MAX_CONCEPTS == 7
