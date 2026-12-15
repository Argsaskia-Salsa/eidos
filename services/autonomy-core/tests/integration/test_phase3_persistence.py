"""Phase 3.5 integration: full session save → restart → load continuity.

Simulates two AutonomyCore sessions sharing one teleological state file:
session 1 populates hierarchy/goals/meanings and saves at end of session;
a fresh TeleologicalPersistence instance (the "restart") loads and must
restore full continuity. Also verifies on-disk JSON schema and the
continuity-metrics JSONL handoff.

Helpers are duplicated from tests/test_teleological_persistence.py on
purpose — tests/ is not a package, so cross-module test imports are
fragile under pytest's sys.path handling.
"""

import json
from pathlib import Path

import pytest
from eidos_shared.types import GoalPriority

from autonomy_core.goal import Goal
from autonomy_core.meaning import Meaning, MeaningGenerationEngine, MeaningType
from autonomy_core.motive import CouplingSignature, MotiveHierarchy
from autonomy_core.teleological_persistence import TeleologicalPersistence


def make_signature(
    sig_id: str,
    activation: float = 0.7,
    valence: float = 0.2,
    ethical_weight: float = 0.3,
    valence_trend: float = 0.0,
) -> CouplingSignature:
    return CouplingSignature(
        id=sig_id,
        activation=activation,
        valence=valence,
        ethical_weight=ethical_weight,
        prers_profile={"PRER-1": 0.5, "PRER-3": 0.4},
        stress_triggers={"topology_atrophy": "initiate_restructuring"},
        last_fired_hours_ago=1.5,
        valence_trend=valence_trend,
    )


def make_goal(goal_id: str, **overrides) -> Goal:
    fields: dict = {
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


def make_meaning(meaning_id: str, meaning_type: MeaningType) -> Meaning:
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


def build_session_1_state(tmp_path: Path):
    """Construct a populated session-1 persistence + its storage paths."""
    storage = tmp_path / "teleological_state.json"
    log = tmp_path / "continuity.jsonl"

    sig_aw = make_signature("strategic_A_W", activation=0.72, valence=0.25, valence_trend=0.04)
    sig_ao = make_signature("ethical_A_O", activation=0.5, valence=-0.12, ethical_weight=0.9)
    hierarchy = MotiveHierarchy(auto_load=False)
    hierarchy.signatures[sig_aw.id] = sig_aw
    hierarchy.signatures[sig_ao.id] = sig_ao
    hierarchy.previous_leading = sig_aw

    engine = MeaningGenerationEngine()
    engine.meaning_store.append(make_meaning("m_strategic", MeaningType.STRATEGIC_INSIGHT))
    engine.generalized_meanings.append(make_meaning("m_pattern", MeaningType.PATTERN))

    p1 = TeleologicalPersistence(
        storage_path=storage,
        motive_hierarchy=hierarchy,
        active_goals=[
            make_goal("g1"),
            make_goal("g2", priority=GoalPriority.CRITICAL, source="ethical_idle"),
        ],
        meaning_engine=engine,
    )
    return p1, storage, log


class TestSessionRestartContinuity:
    def test_full_save_restart_load_continuity(self, tmp_path: Path):
        p1, storage, log = build_session_1_state(tmp_path)

        # --- Session 1: end-of-session save + metrics ---
        p1.end_of_session_save()
        p1.log_continuity_metrics(log_path=log)
        assert storage.exists()

        # On-disk schema check
        on_disk = json.loads(storage.read_text())
        assert set(on_disk) == {
            "timestamp",
            "motive_hierarchy",
            "active_goals",
            "meaning_store",
            "system_state",
        }
        assert len(on_disk["motive_hierarchy"]["signatures"]) == 2
        assert on_disk["motive_hierarchy"]["previous_leading_id"] == "strategic_A_W"
        assert len(on_disk["active_goals"]) == 2
        assert len(on_disk["meaning_store"]["meanings"]) == 1

        # --- Restart: fresh instance, same storage ---
        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True

        # Motive hierarchy continuity (values + previous_leading)
        assert set(p2.motive_hierarchy.signatures) == {"strategic_A_W", "ethical_A_O"}
        aw = p2.motive_hierarchy.signatures["strategic_A_W"]
        assert aw.valence == pytest.approx(0.25)
        assert aw.valence_trend == pytest.approx(0.04)
        assert aw.activation == pytest.approx(0.72)
        ao = p2.motive_hierarchy.signatures["ethical_A_O"]
        assert ao.valence == pytest.approx(-0.12)
        assert ao.ethical_weight == pytest.approx(0.9)
        assert p2.motive_hierarchy.previous_leading is not None
        assert p2.motive_hierarchy.previous_leading.id == "strategic_A_W"

        # Active goals continuity (ids, order, priorities, sources)
        assert [g.id for g in p2.active_goals] == ["g1", "g2"]
        assert p2.active_goals[1].priority is GoalPriority.CRITICAL
        assert p2.active_goals[1].source == "ethical_idle"

        # Meaning store continuity (store + generalized)
        assert len(p2.meaning_engine.meaning_store) == 1
        assert len(p2.meaning_engine.generalized_meanings) == 1
        assert p2.meaning_engine.meaning_store[0].type is MeaningType.STRATEGIC_INSIGHT
        assert p2.meaning_engine.generalized_meanings[0].type is MeaningType.PATTERN

        # Continuity metrics recorded for session 1
        entry = json.loads(log.read_text().strip().splitlines()[-1])
        assert entry["leading_motive"] == "strategic_A_W"
        assert set(entry["current_signatures"]) == {"strategic_A_W", "ethical_A_O"}

    def test_second_session_drift_against_first(self, tmp_path: Path):
        p1, storage, log = build_session_1_state(tmp_path)
        p1.end_of_session_save()

        # Session 1 hierarchy kept for drift comparison
        previous_hierarchy = p1.motive_hierarchy

        # --- Restart and evolve state (valence drift) ---
        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True
        p2.motive_hierarchy.signatures["strategic_A_W"].valence -= 0.05
        p2.end_of_session_save()
        p2.log_continuity_metrics(
            previous_hierarchy=previous_hierarchy, log_path=log
        )

        entries = [json.loads(line) for line in log.read_text().strip().splitlines()]
        assert len(entries) == 1
        drift = entries[0]["drift"]["strategic_A_W"]
        assert drift["valence_delta"] == pytest.approx(-0.05)
        # ethical_A_O unchanged → zero drift
        assert entries[0]["drift"]["ethical_A_O"]["valence_delta"] == pytest.approx(0.0)

    def test_restart_without_save_starts_fresh(self, tmp_path: Path):
        # No session-1 file: restart must not fail, just start empty.
        storage = tmp_path / "never_written.json"
        p = TeleologicalPersistence(storage_path=storage)
        assert p.start_of_session_load() is False
        assert p.active_goals == []
        assert p.motive_hierarchy.signatures == {}

        # And it can save a fresh snapshot afterwards
        p.active_goals.append(make_goal("g_new"))
        p.end_of_session_save()
        assert storage.exists()

        p2 = TeleologicalPersistence(storage_path=storage)
        assert [g.id for g in p2.active_goals] == ["g_new"]


class TestCanonicalAndMultiSessionRestart:
    def test_canonical_hierarchy_survives_restart(self, tmp_path: Path):
        # REGRESSION lane: full dict-signature path through save → restart.
        storage = tmp_path / "state.json"
        hierarchy = MotiveHierarchy(auto_load=True)
        for i, sig_id in enumerate(MotiveHierarchy.CANONICAL_SIGNATURES):
            hierarchy.signatures[sig_id].valence = 0.1 * (i + 1)
        hierarchy.previous_leading = hierarchy.signatures["pattern_A_W"]

        p1 = TeleologicalPersistence(storage_path=storage, motive_hierarchy=hierarchy)
        p1.end_of_session_save()

        p2 = TeleologicalPersistence(storage_path=storage)
        assert set(p2.motive_hierarchy.signatures) == set(MotiveHierarchy.CANONICAL_SIGNATURES)
        assert p2.motive_hierarchy.signatures["pattern_A_W"].valence == pytest.approx(0.4)
        assert p2.motive_hierarchy.signatures["strategic_A_W"].valence == pytest.approx(0.1)
        assert p2.motive_hierarchy.previous_leading is not None
        assert p2.motive_hierarchy.previous_leading.id == "pattern_A_W"
        # valence_gradients keyed by all 5 canonical ids (dict regression)
        state = p2._get_system_state()
        assert set(state["valence_gradients"]) == set(MotiveHierarchy.CANONICAL_SIGNATURES)

    def test_three_session_accumulation(self, tmp_path: Path):
        storage = tmp_path / "state.json"

        p1 = TeleologicalPersistence(storage_path=storage, active_goals=[make_goal("g1")])
        p1.meaning_engine.meaning_store.append(
            make_meaning("m1", MeaningType.STRATEGIC_INSIGHT)
        )
        p1.end_of_session_save()

        p2 = TeleologicalPersistence(storage_path=storage)
        p2.active_goals.append(make_goal("g2", priority=GoalPriority.MEDIUM))
        p2.end_of_session_save()

        p3 = TeleologicalPersistence(storage_path=storage)
        assert [g.id for g in p3.active_goals] == ["g1", "g2"]
        assert len(p3.meaning_engine.meaning_store) == 1
        assert p3.meaning_engine.meaning_store[0].type is MeaningType.STRATEGIC_INSIGHT

    def test_drift_ignores_signature_added_after_save(self, tmp_path: Path):
        p1, storage, log = build_session_1_state(tmp_path)
        p1.end_of_session_save()
        previous_hierarchy = p1.motive_hierarchy

        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True
        # New signature with no baseline in the previous hierarchy
        p2.motive_hierarchy.signatures["exploratory_A_W"] = make_signature(
            "exploratory_A_W", valence=0.5
        )
        p2.end_of_session_save()
        p2.log_continuity_metrics(
            previous_hierarchy=previous_hierarchy, log_path=log
        )

        entry = json.loads(log.read_text().strip().splitlines()[-1])
        assert set(entry["drift"]) == {"strategic_A_W", "ethical_A_O"}
        assert entry["current_signatures"]["exploratory_A_W"]["valence"] == 0.5

    def test_future_letters_after_restart(self, tmp_path: Path):
        p1, storage, _ = build_session_1_state(tmp_path)
        p1.end_of_session_save()

        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True
        notes = tmp_path / "notes.md"
        p2.write_future_letters_snapshot(notes_path=notes)
        content = notes.read_text()
        assert "Leading Motive: strategic_A_W" in content
        assert '"id": "g1"' in content  # restored goals present
        assert '"id": "g2"' in content
        assert "- Total Meanings: 1" in content
        assert "- Strategic Insights: 1" in content

    def test_hindsight_payload_after_session_save(self, tmp_path: Path):
        p1, storage, _ = build_session_1_state(tmp_path)
        p1.end_of_session_save()
        assert p1._hindsight_context == "teleological_persistence"
        assert "Leading Motive: strategic_A_W" in p1._hindsight_content

        p2 = TeleologicalPersistence(storage_path=storage)
        assert p2.start_of_session_load() is True
        p2.end_of_session_save()
        # Payload reflects restored state, not just in-memory session state
        assert "Active Goals: 2" in p2._hindsight_content
        assert p2._hindsight_content.count("Goal: ") == 2
        assert "teleological" in p2._hindsight_tags
