"""Teleological Persistence tests — Eidos Migration Phase 3.5.

Covers:
- TeleologicalSnapshot dataclass + to_dict/from_dict roundtrip
- Serialization roundtrips (motive hierarchy, active goals, meaning store)
- REGRESSION: ``MotiveHierarchy.signatures`` is ``dict[str, CouplingSignature]``
  (bug class fixed in commit 031d571 — list-iteration assumed dict keys)
- TeleologicalPersistence: configurable storage_path, save/load, Hindsight payload
- Session handoff: end_of_session_save / start_of_session_load /
  log_continuity_metrics
- Future-Letters integration: write_future_letters_snapshot → notes.md

All filesystem writes go to tmp_path — never real ~/.hermes state.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from eidos_shared.types import GoalPriority

from autonomy_core.goal import Goal
from autonomy_core.meaning import Meaning, MeaningGenerationEngine, MeaningType
from autonomy_core.motive import CouplingSignature, MotiveHierarchy
from autonomy_core.teleological_config import TeleologicalConfig
from autonomy_core.teleological_persistence import (
    TeleologicalPersistence,
    TeleologicalSnapshot,
    create_teleological_persistence,
    deserialize_active_goals,
    deserialize_meaning_store,
    deserialize_motive_hierarchy,
    serialize_active_goals,
    serialize_meaning_store,
    serialize_motive_hierarchy,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_signature(
    sig_id: str = "strategic_A_W",
    activation: float = 0.7,
    valence: float = 0.2,
    ethical_weight: float = 0.3,
    last_fired_hours_ago: float = 1.5,
    valence_trend: float = 0.05,
) -> CouplingSignature:
    return CouplingSignature(
        id=sig_id,
        activation=activation,
        valence=valence,
        ethical_weight=ethical_weight,
        prers_profile={"PRER-1": 0.5, "PRER-3": 0.4, "PRER-4": 0.2, "PRER-7": 0.2},
        stress_triggers={"topology_atrophy": "initiate_restructuring"},
        last_fired_hours_ago=last_fired_hours_ago,
        valence_trend=valence_trend,
    )


def make_hierarchy(*sigs: CouplingSignature) -> MotiveHierarchy:
    hierarchy = MotiveHierarchy(auto_load=False)
    for sig in sigs:
        hierarchy.signatures[sig.id] = sig
    if sigs:
        hierarchy.previous_leading = sigs[0]
    return hierarchy


def make_goal(goal_id: str = "goal_1", **overrides: Any) -> Goal:
    fields: dict[str, Any] = {
        "id": goal_id,
        "description": "Surface prediction errors via controlled perturbation",
        "motive": "strategic_A_W",
        "priority": GoalPriority.HIGH,
        "valence": "growth",
        "prers_dimensions": ["PRER-11", "PRER-7"],
        "estimated_effort": 0.5,
        "success_criteria": "Prediction error < 0.3",
        "source": "atrophy",
    }
    fields.update(overrides)
    return Goal(**fields)


def make_meaning(
    meaning_id: str = "meaning_1",
    meaning_type: MeaningType = MeaningType.STRATEGIC_INSIGHT,
) -> Meaning:
    return Meaning(
        id=meaning_id,
        type=meaning_type,
        description="Topology atrophy predicts valence collapse",
        abstraction_level=2,
        supporting_episodes=["goal_1"],
        applicable_contexts=["low_formation_rate"],
        confidence=0.8,
        valence_impact={"strategic_A_W": 0.1},
        prers_dimensions=["PRER-4"],
    )


def make_engine(
    *meanings: Meaning, generalized: list[Meaning] | None = None
) -> MeaningGenerationEngine:
    engine = MeaningGenerationEngine()
    for m in meanings:
        engine.meaning_store.append(m)
    for m in generalized or []:
        engine.generalized_meanings.append(m)
    return engine


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    return tmp_path / "teleological_state.json"


@pytest.fixture
def populated_persistence(storage: Path) -> TeleologicalPersistence:
    """Persistence instance with a fully populated teleological state."""
    hierarchy = make_hierarchy(
        make_signature("strategic_A_W", activation=0.7, valence=0.2),
        make_signature("ethical_A_O", activation=0.5, valence=-0.1, ethical_weight=0.9),
    )
    engine = make_engine(
        make_meaning("m_strategic", MeaningType.STRATEGIC_INSIGHT),
        make_meaning("m_failure", MeaningType.FAILURE_LESSON),
        generalized=[make_meaning("m_general", MeaningType.PATTERN)],
    )
    return TeleologicalPersistence(
        storage_path=storage,
        motive_hierarchy=hierarchy,
        active_goals=[make_goal("g1"), make_goal("g2", priority=GoalPriority.CRITICAL)],
        meaning_engine=engine,
    )


# ---------------------------------------------------------------------------
# 3.5.1 — TeleologicalSnapshot dataclass
# ---------------------------------------------------------------------------


class TestTeleologicalSnapshot:
    def test_default_fields(self):
        snap = TeleologicalSnapshot()
        assert isinstance(snap.timestamp, datetime)
        assert snap.timestamp.tzinfo is not None
        assert snap.motive_hierarchy == {}
        assert snap.active_goals == []
        assert snap.meaning_store == {}
        assert snap.system_state is None

    def test_to_dict_keys(self, populated_persistence: TeleologicalPersistence):
        populated_persistence.save_snapshot()
        data = json.loads(populated_persistence.storage_path.read_text())
        assert set(data) == {
            "timestamp",
            "motive_hierarchy",
            "active_goals",
            "meaning_store",
            "system_state",
        }

    def test_to_dict_from_dict_roundtrip(self):
        ts = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
        snap = TeleologicalSnapshot(
            timestamp=ts,
            motive_hierarchy={"signatures": [], "previous_leading_id": None},
            active_goals=[],
            meaning_store={"meanings": [], "generalized": []},
            system_state={"formation_rate": 0.0, "idle_hours": 0.0},
        )
        restored = TeleologicalSnapshot.from_dict(snap.to_dict())
        assert restored.timestamp == ts
        assert restored.motive_hierarchy == snap.motive_hierarchy
        assert restored.active_goals == snap.active_goals
        assert restored.meaning_store == snap.meaning_store
        assert restored.system_state == snap.system_state

    def test_from_dict_missing_optional_keys(self):
        snap = TeleologicalSnapshot.from_dict({"timestamp": "2026-12-15T12:00:00+00:00"})
        assert snap.motive_hierarchy == {}
        assert snap.active_goals == []
        assert snap.meaning_store == {}
        assert snap.system_state is None


# ---------------------------------------------------------------------------
# 3.5.2 — motive hierarchy serialization (+ dict-signature regressions)
# ---------------------------------------------------------------------------


class TestMotiveHierarchySerialization:
    def test_roundtrip_preserves_all_fields(self):
        hierarchy = make_hierarchy(
            make_signature("strategic_A_W"),
            make_signature(
                "ethical_A_O",
                activation=0.5,
                valence=-0.1,
                ethical_weight=0.9,
                valence_trend=-0.02,
            ),
        )
        data = serialize_motive_hierarchy(hierarchy)
        assert isinstance(data["signatures"], list)
        assert len(data["signatures"]) == 2
        assert data["previous_leading_id"] == "strategic_A_W"

        restored = deserialize_motive_hierarchy(data)
        # REGRESSION: signatures must come back as dict[str, CouplingSignature]
        assert isinstance(restored.signatures, dict)
        assert set(restored.signatures) == {"strategic_A_W", "ethical_A_O"}
        for orig in hierarchy.signatures.values():
            got = restored.signatures[orig.id]
            assert got.activation == orig.activation
            assert got.valence == orig.valence
            assert got.ethical_weight == orig.ethical_weight
            assert got.prers_profile == orig.prers_profile
            assert got.stress_triggers == orig.stress_triggers
            assert got.last_fired_hours_ago == orig.last_fired_hours_ago
            assert got.valence_trend == orig.valence_trend
        assert restored.previous_leading is not None
        assert restored.previous_leading.id == "strategic_A_W"

    def test_roundtrip_canonical_hierarchy(self):
        # REGRESSION: real MotiveHierarchy(auto_load=True) carries 5 canonical
        # signatures in a dict — old list-assuming code broke here.
        hierarchy = MotiveHierarchy(auto_load=True)
        assert set(hierarchy.signatures) == set(MotiveHierarchy.CANONICAL_SIGNATURES)

        data = serialize_motive_hierarchy(hierarchy)
        assert len(data["signatures"]) == 5

        restored = deserialize_motive_hierarchy(data)
        assert set(restored.signatures) == set(MotiveHierarchy.CANONICAL_SIGNATURES)
        for sig_id in MotiveHierarchy.CANONICAL_SIGNATURES:
            assert isinstance(restored.signatures[sig_id], CouplingSignature)

    def test_empty_hierarchy_roundtrip(self):
        hierarchy = MotiveHierarchy(auto_load=False)
        data = serialize_motive_hierarchy(hierarchy)
        assert data == {"signatures": [], "previous_leading_id": None}
        restored = deserialize_motive_hierarchy(data)
        assert restored.signatures == {}
        assert restored.previous_leading is None

    def test_serialize_tolerates_list_signatures(self):
        # Duck-typed test doubles may hold signatures as a plain list.
        hierarchy = MotiveHierarchy(auto_load=False)
        hierarchy.signatures = [make_signature("pattern_A_W")]  # type: ignore[assignment]
        data = serialize_motive_hierarchy(hierarchy)
        assert [s["id"] for s in data["signatures"]] == ["pattern_A_W"]

    def test_deserialize_unknown_previous_leading_is_none(self):
        data = {"signatures": [], "previous_leading_id": "ghost_signature"}
        restored = deserialize_motive_hierarchy(data)
        assert restored.previous_leading is None


# ---------------------------------------------------------------------------
# 3.5.3 — active goals serialization
# ---------------------------------------------------------------------------


class TestActiveGoalsSerialization:
    def test_roundtrip(self):
        goals = [
            make_goal("g1"),
            make_goal(
                "g2",
                priority=GoalPriority.CRITICAL,
                valence="protection",
                source="ethical_idle",
            ),
        ]
        data = serialize_active_goals(goals)
        assert len(data) == 2
        assert data[0]["priority"] == "HIGH"
        assert data[1]["priority"] == "CRITICAL"

        restored = deserialize_active_goals(data)
        assert [g.id for g in restored] == ["g1", "g2"]
        for orig, got in zip(goals, restored, strict=True):
            assert got.description == orig.description
            assert got.motive == orig.motive
            assert got.priority is orig.priority
            assert got.valence == orig.valence
            assert got.prers_dimensions == orig.prers_dimensions
            assert got.estimated_effort == orig.estimated_effort
            assert got.success_criteria == orig.success_criteria
            assert got.source == orig.source
            assert got.timestamp == orig.timestamp

    def test_empty_roundtrip(self):
        assert serialize_active_goals([]) == []
        assert deserialize_active_goals([]) == []


# ---------------------------------------------------------------------------
# 3.5.4 — meaning store serialization (Phase 1 MeaningGenerationEngine)
# ---------------------------------------------------------------------------


class TestMeaningStoreSerialization:
    def test_roundtrip(self):
        engine = make_engine(
            make_meaning("m1", MeaningType.STRATEGIC_INSIGHT),
            make_meaning("m2", MeaningType.FAILURE_LESSON),
            generalized=[make_meaning("m3", MeaningType.PATTERN)],
        )
        data = serialize_meaning_store(engine)
        assert len(data["meanings"]) == 2
        assert len(data["generalized"]) == 1

        restored = deserialize_meaning_store(data)
        assert len(restored.meaning_store) == 2
        assert len(restored.generalized_meanings) == 1

        m = restored.meaning_store[0]
        assert m.id == "m1"
        assert m.type is MeaningType.STRATEGIC_INSIGHT
        assert m.description == "Topology atrophy predicts valence collapse"
        assert m.abstraction_level == 2
        assert m.supporting_episodes == ["goal_1"]
        assert m.applicable_contexts == ["low_formation_rate"]
        assert m.confidence == 0.8
        assert m.valence_impact == {"strategic_A_W": 0.1}
        assert m.prers_dimensions == ["PRER-4"]
        assert m.timestamp.tzinfo is not None

        g = restored.generalized_meanings[0]
        assert g.type is MeaningType.PATTERN

    def test_empty_roundtrip(self):
        engine = MeaningGenerationEngine()
        data = serialize_meaning_store(engine)
        assert data == {"meanings": [], "generalized": []}
        restored = deserialize_meaning_store(data)
        assert restored.meaning_store == []
        assert restored.generalized_meanings == []


# ---------------------------------------------------------------------------
# 3.5.5 — TeleologicalPersistence: storage_path configurability
# ---------------------------------------------------------------------------


class TestStoragePathConfig:
    def test_storage_path_from_config(self, tmp_path: Path):
        config = replace(
            TeleologicalConfig(),
            TELEOLOGICAL_STORAGE_PATH=str(tmp_path / "from_config.json"),
        )
        p = TeleologicalPersistence(teleological_config=config)
        assert p.storage_path == tmp_path / "from_config.json"

    def test_explicit_storage_path_overrides_config(self, tmp_path: Path, storage: Path):
        config = replace(
            TeleologicalConfig(), TELEOLOGICAL_STORAGE_PATH=str(tmp_path / "ignored.json")
        )
        p = TeleologicalPersistence(storage_path=storage, teleological_config=config)
        assert p.storage_path == storage

    def test_default_path_under_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        p = TeleologicalPersistence()
        assert p.storage_path == tmp_path / ".hermes" / "teleological_state.json"

    def test_factory_returns_persistence(self, storage: Path):
        p = create_teleological_persistence(storage_path=storage)
        assert isinstance(p, TeleologicalPersistence)
        assert p.storage_path == storage


# ---------------------------------------------------------------------------
# 3.5.5 — save_snapshot / load_snapshot / system state
# ---------------------------------------------------------------------------


class TestSaveLoadSnapshot:
    def test_save_writes_json_with_system_state(
        self, populated_persistence: TeleologicalPersistence, storage: Path
    ):
        populated_persistence.save_snapshot()
        assert storage.exists()
        data = json.loads(storage.read_text())

        state = data["system_state"]
        # REGRESSION: valence_gradients keyed by signature id (dict iteration)
        assert set(state["valence_gradients"]) == {"strategic_A_W", "ethical_A_O"}
        assert state["valence_gradients"]["strategic_A_W"]["valence"] == 0.2
        assert state["active_goal_count"] == 2
        assert state["meaning_count"] == 2
        assert isinstance(data["motive_hierarchy"]["signatures"], list)
        assert len(data["active_goals"]) == 2

    def test_load_restores_full_state(self, storage: Path):
        p1 = TeleologicalPersistence(
            storage_path=storage,
            motive_hierarchy=make_hierarchy(make_signature()),
            active_goals=[make_goal("g1")],
            meaning_engine=make_engine(make_meaning()),
        )
        p1.save_snapshot()

        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.load_snapshot() is True
        assert set(p2.motive_hierarchy.signatures) == {"strategic_A_W"}
        assert [g.id for g in p2.active_goals] == ["g1"]
        assert len(p2.meaning_engine.meaning_store) == 1

    def test_load_missing_file_returns_false(self, tmp_path: Path):
        p = TeleologicalPersistence(storage_path=tmp_path / "nope.json")
        assert p.load_snapshot() is False

    def test_load_corrupt_file_returns_false(self, tmp_path: Path, storage: Path):
        storage.write_text("{not valid json")
        p = TeleologicalPersistence(storage_path=storage)
        assert p.load_snapshot() is False

    def test_init_autoloads_existing_snapshot(
        self, populated_persistence: TeleologicalPersistence, storage: Path
    ):
        populated_persistence.save_snapshot()
        p2 = TeleologicalPersistence(storage_path=storage)
        # __init__ auto-loaded the snapshot — state already restored
        assert [g.id for g in p2.active_goals] == ["g1", "g2"]
        assert set(p2.motive_hierarchy.signatures) == {"strategic_A_W", "ethical_A_O"}
        assert len(p2.meaning_engine.meaning_store) == 2


class TestSystemState:
    def test_valence_gradients_keyed_by_id(self, populated_persistence: TeleologicalPersistence):
        state = populated_persistence._get_system_state()
        assert set(state["valence_gradients"]) == {"strategic_A_W", "ethical_A_O"}
        grad = state["valence_gradients"]["ethical_A_O"]
        assert set(grad) == {"valence", "valence_trend", "activation"}
        assert grad["valence"] == -0.1

    def test_formation_stats_graceful_without_monitor(
        self, populated_persistence: TeleologicalPersistence
    ):
        # CouplingMonitor is not part of autonomy-core — defaults must apply
        state = populated_persistence._get_system_state()
        assert state["formation_rate"] == 0.0
        assert state["idle_hours"] == 0.0

    def test_counts(self, populated_persistence: TeleologicalPersistence):
        state = populated_persistence._get_system_state()
        assert state["active_goal_count"] == 2
        assert state["meaning_count"] == 2


# ---------------------------------------------------------------------------
# 3.5.5 — Hindsight persistence format (no real Hindsight calls)
# ---------------------------------------------------------------------------


class TestHindsightIntegration:
    def _snapshot_of(
        self, p: TeleologicalPersistence, ts: datetime | None = None
    ) -> TeleologicalSnapshot:
        return TeleologicalSnapshot(
            timestamp=ts or datetime.now(UTC),
            motive_hierarchy=serialize_motive_hierarchy(p.motive_hierarchy),
            active_goals=serialize_active_goals(p.active_goals),
            meaning_store=serialize_meaning_store(p.meaning_engine),
        )

    def test_persist_returns_structured_payload(
        self, populated_persistence: TeleologicalPersistence
    ):
        payload = populated_persistence._persist_to_hindsight(
            self._snapshot_of(populated_persistence)
        )
        assert isinstance(payload, dict)
        assert set(payload) == {"content", "tags", "context"}
        assert payload["context"] == "teleological_persistence"
        assert isinstance(payload["content"], str)
        assert isinstance(payload["tags"], list)
        assert "teleological" in payload["tags"]
        assert "snapshot" in payload["tags"]
        assert "cross_session" in payload["tags"]

    def test_payload_tags_include_snapshot_date(
        self, populated_persistence: TeleologicalPersistence
    ):
        ts = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)
        payload = populated_persistence._persist_to_hindsight(
            self._snapshot_of(populated_persistence, ts)
        )
        assert isinstance(payload, dict)
        assert "2026-12-15" in payload["tags"]

    def test_payload_content_lines(self, populated_persistence: TeleologicalPersistence):
        payload = populated_persistence._persist_to_hindsight(
            self._snapshot_of(populated_persistence)
        )
        content = payload["content"]
        assert content.startswith("Teleological State Snapshot — ")
        assert "Leading Motive: strategic_A_W" in content
        assert "Valence Gradients:" in content
        assert "Active Goals: 2" in content
        assert "Meaning Count: 2" in content
        # Per-goal lines carry description/motive/priority
        assert content.count("Goal: ") == 2
        assert "priority: CRITICAL" in content

    def test_save_snapshot_prepares_hindsight_attributes(
        self, populated_persistence: TeleologicalPersistence, storage: Path
    ):
        populated_persistence.save_snapshot()
        assert populated_persistence._hindsight_context == "teleological_persistence"
        assert "Teleological State Snapshot" in populated_persistence._hindsight_content
        assert "teleological" in populated_persistence._hindsight_tags


# ---------------------------------------------------------------------------
# 3.5.6 — session handoff
# ---------------------------------------------------------------------------


class TestSessionHandoff:
    def test_end_of_session_save_writes_file(
        self, populated_persistence: TeleologicalPersistence, storage: Path
    ):
        populated_persistence.end_of_session_save()
        assert storage.exists()
        data = json.loads(storage.read_text())
        assert data["active_goals"], "saved goals must be non-empty"

    def test_start_of_session_load_roundtrip(self, storage: Path):
        p1 = TeleologicalPersistence(
            storage_path=storage, active_goals=[make_goal("g1")]
        )
        p1.end_of_session_save()

        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True
        assert [g.id for g in p2.active_goals] == ["g1"]

    def test_start_of_session_load_no_file(self, tmp_path: Path):
        p = TeleologicalPersistence(storage_path=tmp_path / "x.json")
        assert p.start_of_session_load() is False

    def test_continuity_metrics_written(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        log = tmp_path / "continuity.jsonl"
        populated_persistence.log_continuity_metrics(log_path=log)
        lines = log.read_text().strip().splitlines()
        assert len(lines) == 1
        entry = json.loads(lines[0])
        # REGRESSION: current_signatures keyed by id (dict iteration)
        assert set(entry["current_signatures"]) == {"strategic_A_W", "ethical_A_O"}
        assert entry["current_signatures"]["strategic_A_W"]["valence"] == 0.2
        assert entry["leading_motive"] == "strategic_A_W"
        assert "drift" not in entry

    def test_continuity_metrics_drift(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        previous = make_hierarchy(
            make_signature("strategic_A_W", valence=0.0, valence_trend=0.0, activation=0.5)
        )
        log = tmp_path / "continuity.jsonl"
        populated_persistence.log_continuity_metrics(
            previous_hierarchy=previous, log_path=log
        )
        entry = json.loads(log.read_text().strip())
        assert set(entry["drift"]) == {"strategic_A_W"}
        drift = entry["drift"]["strategic_A_W"]
        assert drift["valence_delta"] == pytest.approx(0.2)
        assert drift["trend_delta"] == pytest.approx(0.05)
        assert drift["activation_delta"] == pytest.approx(0.2)

    def test_continuity_metrics_appends(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        log = tmp_path / "continuity.jsonl"
        populated_persistence.log_continuity_metrics(log_path=log)
        populated_persistence.log_continuity_metrics(log_path=log)
        assert len(log.read_text().strip().splitlines()) == 2

    def test_continuity_metrics_default_path(
        self,
        populated_persistence: TeleologicalPersistence,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        populated_persistence.log_continuity_metrics()
        default_log = tmp_path / ".hermes" / "logs" / "continuity_metrics.jsonl"
        assert default_log.exists()


# ---------------------------------------------------------------------------
# 3.5.7 — Future-Letters integration (notes.md)
# ---------------------------------------------------------------------------


class TestFutureLettersSnapshot:
    def test_writes_notes_md(self, populated_persistence: TeleologicalPersistence, tmp_path: Path):
        notes = tmp_path / "notes.md"
        populated_persistence.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "# Teleological State Snapshot — " in content
        assert "## Motive Hierarchy" in content
        # REGRESSION: dict signatures — old code did signatures[0].id (KeyError)
        assert "Leading Motive: strategic_A_W" in content
        assert '"strategic_A_W": 0.2' in content  # valence gradients JSON
        assert "## Active Goals (2 total)" in content
        assert "Surface prediction errors" in content
        assert "## Meaning Store Summary" in content
        assert "- Total Meanings: 2" in content
        assert "- Strategic Insights: 1" in content
        assert "- Failure Lessons: 1" in content
        assert "## Cross-Session Continuity" in content
        assert "Schema Version: 1.0" in content

    def test_strategic_insight_count_regression(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        # REGRESSION: MeaningType.STRATEGIC never existed (AttributeError);
        # the enum member is STRATEGIC_INSIGHT.
        notes = tmp_path / "notes.md"
        populated_persistence.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "- Strategic Insights: 1" in content
        assert "- Failure Lessons: 1" in content

    def test_appends_to_existing_notes(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        notes = tmp_path / "notes.md"
        notes.write_text("PRE-EXISTING CONTENT")
        populated_persistence.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert content.startswith("PRE-EXISTING CONTENT")
        assert "# Teleological State Snapshot" in content
        assert "---" in content

    def test_empty_hierarchy_writes_unknown(self, tmp_path: Path):
        p = TeleologicalPersistence(storage_path=tmp_path / "s.json")
        notes = tmp_path / "notes.md"
        p.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "Leading Motive: unknown" in content
        assert "## Active Goals (0 total)" in content
        assert "- Total Meanings: 0" in content

    def test_canonical_hierarchy_notes(self, tmp_path: Path):
        # Real auto-loaded hierarchy (5 canonical signatures) must not crash.
        p = TeleologicalPersistence(
            storage_path=tmp_path / "s.json",
            motive_hierarchy=MotiveHierarchy(auto_load=True),
        )
        notes = tmp_path / "notes.md"
        p.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        for sig_id in MotiveHierarchy.CANONICAL_SIGNATURES:
            assert f'"{sig_id}"' in content


# ---------------------------------------------------------------------------
# Gap coverage (audit pass): optional-key defaults, list-signature tolerance,
# drift edges, hindsight failure path, multi-session cycles
# ---------------------------------------------------------------------------


class TestMotiveHierarchyEdgeCases:
    def test_deserialize_missing_optional_signature_keys(self):
        data = {
            "signatures": [
                {
                    "id": "strategic_A_W",
                    "activation": 0.6,
                    "valence": 0.1,
                    "ethical_weight": 0.2,
                }
            ],
            "previous_leading_id": None,
        }
        restored = deserialize_motive_hierarchy(data)
        sig = restored.signatures["strategic_A_W"]
        assert sig.prers_profile == {}
        assert sig.stress_triggers == {}
        assert sig.last_fired_hours_ago == 0.0
        assert sig.valence_trend == 0.0

    def test_previous_leading_may_be_any_signature(self):
        hierarchy = make_hierarchy(
            make_signature("strategic_A_W"),
            make_signature("pattern_A_W", activation=0.3),
        )
        hierarchy.previous_leading = hierarchy.signatures["pattern_A_W"]
        restored = deserialize_motive_hierarchy(serialize_motive_hierarchy(hierarchy))
        # REGRESSION: previous_leading resolved by id lookup, not position
        assert restored.previous_leading is not None
        assert restored.previous_leading.id == "pattern_A_W"
        assert restored.signatures["pattern_A_W"].activation == 0.3

    def test_canonical_roundtrip_preserves_per_signature_values(self):
        hierarchy = MotiveHierarchy(auto_load=True)
        expected: dict[str, tuple[float, float, float, float]] = {}
        for i, sig_id in enumerate(MotiveHierarchy.CANONICAL_SIGNATURES):
            sig = hierarchy.signatures[sig_id]
            sig.activation = 0.1 * (i + 1)
            sig.valence = -0.5 + 0.25 * i
            sig.ethical_weight = 0.1 * (i + 1)
            sig.valence_trend = 0.01 * (i + 1)
            expected[sig_id] = (
                sig.activation,
                sig.valence,
                sig.ethical_weight,
                sig.valence_trend,
            )
        hierarchy.previous_leading = hierarchy.signatures["exploratory_A_W"]

        restored = deserialize_motive_hierarchy(serialize_motive_hierarchy(hierarchy))
        assert set(restored.signatures) == set(MotiveHierarchy.CANONICAL_SIGNATURES)
        for sig_id, vals in expected.items():
            got = restored.signatures[sig_id]
            assert (
                got.activation,
                got.valence,
                got.ethical_weight,
                got.valence_trend,
            ) == pytest.approx(vals)
        assert restored.previous_leading is not None
        assert restored.previous_leading.id == "exploratory_A_W"


class TestActiveGoalsEdgeCases:
    @pytest.mark.parametrize("priority", list(GoalPriority))
    def test_priority_roundtrip(self, priority: GoalPriority):
        goals = [make_goal("g_p", priority=priority)]
        restored = deserialize_active_goals(serialize_active_goals(goals))
        assert restored[0].priority is priority

    def test_deserialize_missing_optional_keys(self):
        data = [
            {
                "id": "g_min",
                "description": "d",
                "motive": "m",
                "priority": "LOW",
                "valence": "growth",
            }
        ]
        goal = deserialize_active_goals(data)[0]
        assert goal.prers_dimensions == []
        assert goal.estimated_effort == 0.5
        assert goal.success_criteria == ""
        assert goal.source == "unknown"
        assert goal.timestamp.tzinfo is not None

    def test_serialize_none_timestamp_falls_back_to_now(self):
        goal = make_goal("g_none_ts")
        goal.timestamp = None  # type: ignore[assignment]
        data = serialize_active_goals([goal])
        ts = datetime.fromisoformat(data[0]["timestamp"])
        assert ts.tzinfo is not None
        assert (datetime.now(UTC) - ts).total_seconds() < 60

    def test_unicode_and_special_chars_roundtrip(self):
        goal = make_goal(
            "g_uni",
            description="Проверка — «кавычки» & <tags> \"quoted\" ✓",
            success_criteria="PE < 0.3 & drift ≥ 0.1",
        )
        restored = deserialize_active_goals(serialize_active_goals([goal]))
        assert restored[0].description == goal.description
        assert restored[0].success_criteria == goal.success_criteria


class TestMeaningStoreEdgeCases:
    @pytest.mark.parametrize("meaning_type", list(MeaningType))
    def test_type_roundtrip(self, meaning_type: MeaningType):
        engine = make_engine(make_meaning("m_t", meaning_type))
        restored = deserialize_meaning_store(serialize_meaning_store(engine))
        assert restored.meaning_store[0].type is meaning_type

    def test_deserialize_missing_optional_keys(self):
        data = {
            "meanings": [
                {
                    "id": "m_min",
                    "type": "pattern",
                    "description": "d",
                    "abstraction_level": 1,
                }
            ],
            "generalized": [],
        }
        m = deserialize_meaning_store(data).meaning_store[0]
        assert m.supporting_episodes == []
        assert m.applicable_contexts == []
        assert m.confidence == 0.5
        assert m.valence_impact == {}
        assert m.prers_dimensions == []
        assert m.timestamp.tzinfo is not None

    def test_none_timestamp_serialize_fallback(self):
        engine = make_engine(make_meaning("m_none"))
        engine.meaning_store[0].timestamp = None  # type: ignore[assignment]
        data = serialize_meaning_store(engine)
        ts = datetime.fromisoformat(data["meanings"][0]["timestamp"])
        assert ts.tzinfo is not None

    def test_generalized_only_engine(self):
        engine = make_engine(generalized=[make_meaning("g1", MeaningType.HEURISTIC)])
        data = serialize_meaning_store(engine)
        assert data["meanings"] == []
        restored = deserialize_meaning_store(data)
        assert restored.meaning_store == []
        assert restored.generalized_meanings[0].type is MeaningType.HEURISTIC


class TestSnapshotEdgeCases:
    def test_to_dict_timestamp_isoformat(self):
        ts = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
        data = TeleologicalSnapshot(timestamp=ts).to_dict()
        assert data["timestamp"] == "2026-12-15T12:00:00+00:00"

    def test_from_dict_z_suffix_timestamp(self):
        snap = TeleologicalSnapshot.from_dict({"timestamp": "2026-12-15T12:00:00Z"})
        assert snap.timestamp == datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)

    def test_default_timestamp_is_recent_utc(self):
        before = datetime.now(UTC)
        snap = TeleologicalSnapshot()
        after = datetime.now(UTC)
        assert snap.timestamp.tzinfo is not None
        assert before <= snap.timestamp <= after


class TestSaveLoadEdgeCases:
    def test_save_creates_nested_parent_dirs(self, tmp_path: Path):
        storage = tmp_path / "deep" / "nested" / "state.json"
        p = TeleologicalPersistence(storage_path=storage)
        p.end_of_session_save()
        assert storage.exists()

    def test_second_save_overwrites_not_appends(
        self, populated_persistence: TeleologicalPersistence, storage: Path
    ):
        populated_persistence.save_snapshot()
        populated_persistence.active_goals.append(make_goal("g3"))
        populated_persistence.save_snapshot()
        # Must parse as a single JSON object (overwrite, not append)
        data = json.loads(storage.read_text())
        assert len(data["active_goals"]) == 3

    def test_three_session_cycle(self, storage: Path):
        p1 = TeleologicalPersistence(storage_path=storage, active_goals=[make_goal("g1")])
        p1.end_of_session_save()

        p2 = TeleologicalPersistence(storage_path=storage)
        p2.active_goals.append(make_goal("g2"))
        p2.end_of_session_save()

        p3 = TeleologicalPersistence(storage_path=storage)
        assert [g.id for g in p3.active_goals] == ["g1", "g2"]


class TestListSignatureTolerance:
    """Duck-typed doubles may hold signatures as a plain list everywhere."""

    @staticmethod
    def _list_hierarchy() -> MotiveHierarchy:
        h = MotiveHierarchy(auto_load=False)
        h.signatures = [  # type: ignore[assignment]
            make_signature("strategic_A_W", valence=0.3),
            make_signature("ethical_A_O", valence=-0.2),
        ]
        return h

    def test_get_system_state_keyed_by_id(self, tmp_path: Path):
        p = TeleologicalPersistence(
            storage_path=tmp_path / "s.json",
            motive_hierarchy=self._list_hierarchy(),
        )
        state = p._get_system_state()
        assert set(state["valence_gradients"]) == {"strategic_A_W", "ethical_A_O"}
        assert state["valence_gradients"]["strategic_A_W"]["valence"] == 0.3

    def test_log_continuity_metrics(self, tmp_path: Path):
        p = TeleologicalPersistence(
            storage_path=tmp_path / "s.json",
            motive_hierarchy=self._list_hierarchy(),
        )
        log = tmp_path / "c.jsonl"
        p.log_continuity_metrics(log_path=log)
        entry = json.loads(log.read_text().strip())
        assert set(entry["current_signatures"]) == {"strategic_A_W", "ethical_A_O"}

    def test_write_future_letters_snapshot(self, tmp_path: Path):
        p = TeleologicalPersistence(
            storage_path=tmp_path / "s.json",
            motive_hierarchy=self._list_hierarchy(),
        )
        notes = tmp_path / "notes.md"
        p.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "Leading Motive: strategic_A_W" in content
        assert '"strategic_A_W": 0.3' in content


class TestContinuityDriftEdges:
    def test_drift_partial_overlap(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        # previous has strategic_A_W + an obsolete sig; current has
        # strategic_A_W + ethical_A_O — drift only where ids intersect.
        previous = make_hierarchy(
            make_signature("strategic_A_W", valence=0.0),
            make_signature("obsolete_A_W", valence=0.9),
        )
        log = tmp_path / "c.jsonl"
        populated_persistence.log_continuity_metrics(
            previous_hierarchy=previous, log_path=log
        )
        entry = json.loads(log.read_text().strip())
        assert set(entry["drift"]) == {"strategic_A_W"}

    def test_drift_no_overlap_yields_empty(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        previous = make_hierarchy(make_signature("obsolete_A_W"))
        log = tmp_path / "c.jsonl"
        populated_persistence.log_continuity_metrics(
            previous_hierarchy=previous, log_path=log
        )
        entry = json.loads(log.read_text().strip())
        assert entry["drift"] == {}

    def test_metrics_timestamp_is_utc_iso(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        log = tmp_path / "c.jsonl"
        populated_persistence.log_continuity_metrics(log_path=log)
        entry = json.loads(log.read_text().strip())
        ts = datetime.fromisoformat(entry["timestamp"])
        assert ts.tzinfo is not None


class TestHindsightEdges:
    def test_persist_returns_none_on_malformed_snapshot(
        self, populated_persistence: TeleologicalPersistence
    ):
        snap = TeleologicalSnapshot(
            timestamp=datetime.now(UTC),
            motive_hierarchy={"signatures": "broken"},
        )
        assert populated_persistence._persist_to_hindsight(snap) is None

    def test_payload_empty_hierarchy(self, populated_persistence: TeleologicalPersistence):
        snap = TeleologicalSnapshot(
            timestamp=datetime.now(UTC),
            motive_hierarchy={"signatures": [], "previous_leading_id": None},
            active_goals=[],
            meaning_store={"meanings": [], "generalized": []},
        )
        payload = populated_persistence._persist_to_hindsight(snap)
        assert payload is not None
        assert "Leading Motive: unknown" in payload["content"]
        assert "Active Goals: 0" in payload["content"]
        assert "Meaning Count: 0" in payload["content"]


class TestFutureLettersEdges:
    def test_default_notes_path_under_home(
        self,
        populated_persistence: TeleologicalPersistence,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        populated_persistence.write_future_letters_snapshot()
        assert (tmp_path / ".hermes" / "skills" / "future-letters" / "notes.md").exists()

    def test_previous_leading_line(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        populated_persistence.motive_hierarchy.previous_leading = (
            populated_persistence.motive_hierarchy.signatures["ethical_A_O"]
        )
        notes = tmp_path / "notes.md"
        populated_persistence.write_future_letters_snapshot(notes_path=notes)
        assert "Previous Leading: ethical_A_O" in notes.read_text()

    def test_goals_block_is_parseable_json(
        self, populated_persistence: TeleologicalPersistence, tmp_path: Path
    ):
        notes = tmp_path / "notes.md"
        populated_persistence.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        block = (
            content.split("## Active Goals (2 total)\n", 1)[1]
            .split("## Meaning Store Summary", 1)[0]
            .strip()
        )
        goals = json.loads(block)
        assert [g["id"] for g in goals] == ["g1", "g2"]
        assert goals[1]["priority"] == "CRITICAL"
        assert goals[1]["source"] == "atrophy"

    def test_other_meaning_types_not_counted(self, tmp_path: Path):
        engine = make_engine(
            make_meaning("m1", MeaningType.HEURISTIC),
            make_meaning("m2", MeaningType.PATTERN),
        )
        p = TeleologicalPersistence(storage_path=tmp_path / "s.json", meaning_engine=engine)
        notes = tmp_path / "notes.md"
        p.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "- Total Meanings: 2" in content
        assert "- Strategic Insights: 0" in content
        assert "- Failure Lessons: 0" in content


class TestStoragePathConfigEdges:
    def test_config_path_expanduser(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        config = replace(
            TeleologicalConfig(), TELEOLOGICAL_STORAGE_PATH="~/teleo_state.json"
        )
        p = TeleologicalPersistence(teleological_config=config)
        assert p.storage_path == tmp_path / "teleo_state.json"

    def test_factory_passes_through_state(self, storage: Path):
        hierarchy = make_hierarchy(make_signature())
        engine = make_engine(make_meaning())
        p = create_teleological_persistence(
            storage_path=storage,
            motive_hierarchy=hierarchy,
            active_goals=[make_goal("g1")],
            meaning_engine=engine,
        )
        assert p.motive_hierarchy is hierarchy
        assert p.meaning_engine is engine
        assert [g.id for g in p.active_goals] == ["g1"]
