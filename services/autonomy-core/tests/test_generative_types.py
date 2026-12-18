"""Unit tests for Epic 7.5 generative types (autonomy_core.generative_types).

Covers the Epic 7.5 acceptance criteria:
- 7.5.1 RhythmicState: pure ``phase(now)``, horizon modulation (phase/coherence)
- 7.5.2 AffordanceVector/AffordanceSpace: net_value, viability, projection
- 7.5.3 CognitomeMap: 3x Hindsight recall, 3x retain consolidation,
  graceful degradation on adapter failure
- 7.5.4 GenerativeFS/OutcomeRecord: lifecycle, bankruptcy, acceptor updates,
  consolidation triggers (Honoka design decision, 2026-12-18)
- 7.5.5 Factory functions

Target: >= 25 tests, 100% coverage on generative_types.py.
"""

import logging
import time
from dataclasses import fields
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from eidos_shared.types import RhythmicState as SharedRhythmicState

from autonomy_core.generative_types import (
    AffordanceSpace,
    AffordanceVector,
    CognitomeMap,
    FSState,
    GenerativeFS,
    MemoryLayer,
    OutcomeRecord,
    RhythmicState,
    _clip01,
    create_combat_fs,
    create_inner_circle_fs,
    create_learning_fs,
)

LOGGER_NAME = "autonomy_core.generative_types"


def make_vector(
    action_type: str = "act",
    valence: float = 0.5,
    clarity: float = 0.2,
    effort: float = 0.3,
    weight: float = 0.5,
    fs_id: str = "fs_test",
    layer: MemoryLayer = MemoryLayer.OPERON,
    coupling: str = "tactical_A_W",
    **metadata,
) -> AffordanceVector:
    """Build an AffordanceVector with sane defaults."""
    return AffordanceVector(
        action_type=action_type,
        coupling_target=coupling,
        valence_potential=valence,
        clarity_cost=clarity,
        effort_estimate=effort,
        spatial_weight=weight,
        source_memory=layer,
        fs_id=fs_id,
        metadata=dict(metadata),
    )


def make_outcome(
    valence: float = 0.5,
    arousal: float = 0.4,
    clarity: float = 0.6,
    pred_valence: float = 0.4,
    pred_arousal: float = 0.3,
    pred_clarity: float = 0.5,
    coherence: float = 0.7,
    fs_id: str = "fs_test",
    cycle: int = 1,
) -> OutcomeRecord:
    """Build an OutcomeRecord with sane defaults (total_error 0.1)."""
    return OutcomeRecord(
        fs_id=fs_id,
        cycle_number=cycle,
        timestamp=datetime.now(UTC),
        measured_valence=valence,
        measured_arousal=arousal,
        measured_clarity=clarity,
        predicted_valence=pred_valence,
        predicted_arousal=pred_arousal,
        predicted_clarity=pred_clarity,
        confidence=0.8,
        coherence=coherence,
    )


# ============================================================================
# 7.5.1 RHYTHMIC STATE — PURE phase(now) + HORIZON MODULATION
# ============================================================================


class TestRhythmicStatePurity:
    """RhythmicState.phase(now) is a pure function of injected time."""

    def test_phase_pure_with_injected_now(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        rs.anchor_ts = 1000.0
        assert rs.phase(1000.0) == 0.0
        assert rs.phase(1005.0) == 0.5
        assert rs.phase(1010.0) == 0.0  # full cycle wraps
        assert rs.phase(1035.0) == 0.5  # 3.5 cycles -> 0.5
        # deterministic: repeated identical inputs give identical outputs
        assert rs.phase(1007.5) == pytest.approx(0.75)
        assert rs.phase(1007.5) == pytest.approx(0.75)

    def test_phase_without_anchor(self):
        rs = RhythmicState()
        rs.anchor_ts = 0.0
        assert rs.phase(5.0) == 0.0
        rs.anchor_ts = -1.0
        assert rs.phase(5.0) == 0.0

    def test_phase_default_uses_wall_clock(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        rs.anchor_ts = time.time() - 5.0
        phase = rs.phase()
        assert 0.4 <= phase <= 0.6

    def test_set_phase_and_phase_value_setter(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        rs.anchor_ts = 1000.0
        rs.set_phase(0.25)
        assert rs.phase() == pytest.approx(0.25, abs=0.01)
        rs.phase_value = 0.75
        assert rs.phase() == pytest.approx(0.75, abs=0.01)
        assert rs.phase_value == pytest.approx(0.75, abs=0.01)

    def test_advance_shifts_anchor(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        rs.anchor_ts = 1000.0
        rs.advance(0.3)
        assert rs.anchor_ts == 1003.0
        assert rs.phase(1003.0) == 0.0
        assert rs.phase(1006.0) == pytest.approx(0.3)

    def test_reset_for_fs(self):
        rs = RhythmicState()
        rs.reset_for_fs("fs_x", base_horizon=12.0, interval=30.0)
        assert rs.current_fs_id == "fs_x"
        assert rs.base_horizon_hours == 12.0
        assert rs.inter_beat_interval == 30.0
        assert rs.coherence == 0.3  # starts low, builds during FORMING
        assert rs.kata_progress == 0.0
        assert rs.phase() == pytest.approx(0.0, abs=1e-6)

    def test_effective_horizon_at_pure_formula(self):
        rs = RhythmicState(
            base_horizon_hours=6.0, coherence=1.0, inter_beat_interval=10.0
        )
        rs.anchor_ts = 1000.0
        # phase 0.0 -> phase_mod 1.15, coherence_mod 1.0
        assert rs.effective_horizon_at(1000.0) == pytest.approx(6.9)
        # phase 0.5 -> phase_mod 0.9
        assert rs.effective_horizon_at(1005.0) == pytest.approx(5.4)
        # phase 0.8 -> phase_mod 0.75
        assert rs.effective_horizon_at(1008.0) == pytest.approx(4.5)
        # pure: earlier result unchanged by later calls
        assert rs.effective_horizon_at(1000.0) == pytest.approx(6.9)

    def test_effective_horizon_coherence_modulation(self):
        hi = RhythmicState(base_horizon_hours=6.0, coherence=1.0, inter_beat_interval=10.0)
        lo = RhythmicState(base_horizon_hours=6.0, coherence=0.0, inter_beat_interval=10.0)
        hi.anchor_ts = 1000.0
        lo.anchor_ts = 1000.0
        assert hi.effective_horizon_at(1000.0) == pytest.approx(6.9)
        assert lo.effective_horizon_at(1000.0) == pytest.approx(3.45)
        assert hi.effective_horizon_at(1000.0) > lo.effective_horizon_at(1000.0)

    def test_effective_horizon_property_matches_pure_variant(self):
        rs = RhythmicState(
            base_horizon_hours=6.0, coherence=1.0, inter_beat_interval=10.0
        )
        rs.anchor_ts = time.time()
        # both read the wall clock microseconds apart — allow tiny drift
        assert rs.effective_horizon_hours == pytest.approx(
            rs.effective_horizon_at(), abs=1e-3
        )

    def test_is_beat_boundaries(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        now = time.time()
        rs.anchor_ts = now
        assert rs.is_beat is True  # phase ~0.0
        rs.anchor_ts = now - 9.95
        assert rs.is_beat is True  # phase 0.995 >= 0.99
        rs.anchor_ts = now - 5.0
        assert rs.is_beat is False

    def test_planning_and_execution_flags(self):
        rs = RhythmicState(inter_beat_interval=10.0)
        now = time.time()
        rs.anchor_ts = now - 2.0  # phase 0.2
        assert rs.is_planning_phase is True
        assert rs.is_execution_phase is False
        rs.anchor_ts = now - 8.0  # phase 0.8
        assert rs.is_planning_phase is False
        assert rs.is_execution_phase is True
        rs.anchor_ts = now - 5.0  # phase 0.5
        assert rs.is_planning_phase is False
        assert rs.is_execution_phase is False

    def test_to_dict_with_injected_now_is_pure(self):
        rs = RhythmicState(
            base_horizon_hours=6.0, coherence=1.0, inter_beat_interval=10.0
        )
        rs.anchor_ts = 1000.0
        d = rs.to_dict(1005.0)
        assert d["phase"] == 0.5
        assert d["is_beat"] is False
        assert d["is_planning_phase"] is False
        assert d["is_execution_phase"] is False
        assert d["effective_horizon_hours"] == pytest.approx(5.4)
        d0 = rs.to_dict(1000.0)
        assert d0["phase"] == 0.0
        assert d0["is_beat"] is True
        assert d0["is_planning_phase"] is True


# ============================================================================
# 7.5.2 AFFORDANCE VECTOR + SPACE
# ============================================================================


class TestAffordanceVector:
    """net_value formula and viability filter."""

    def test_net_value_formula(self):
        av = make_vector(valence=0.8, clarity=0.2, effort=0.3)
        assert av.net_value == pytest.approx(0.8 - 0.5 * 0.2 - 0.3 * 0.3)

    def test_is_viable_defaults(self):
        assert make_vector(valence=0.0, clarity=0.3, effort=0.4).is_viable() is True

    def test_is_viable_boundary_equality_inclusive(self):
        av = make_vector(valence=-0.2, clarity=0.5, effort=0.7)
        assert av.is_viable() is True

    def test_is_viable_rejects_each_dimension(self):
        assert make_vector(valence=-0.5).is_viable() is False
        assert make_vector(clarity=0.8).is_viable() is False
        assert make_vector(effort=0.9).is_viable() is False

    def test_is_viable_custom_thresholds(self):
        av = make_vector(valence=0.5, clarity=0.2, effort=0.3)
        assert av.is_viable(min_valence=0.5, max_clarity_cost=0.2, max_effort=0.3) is True
        assert av.is_viable(min_valence=0.6) is False
        assert av.is_viable(max_clarity_cost=0.1) is False
        assert av.is_viable(max_effort=0.2) is False

    def test_to_dict(self):
        av = make_vector(action_type="strike", valence=0.8, tag="x")
        d = av.to_dict()
        assert d["action_type"] == "strike"
        assert d["source_memory"] == "operon"
        assert d["net_value"] == pytest.approx(av.net_value)
        assert d["is_viable"] is True
        assert d["metadata"] == {"tag": "x"}


class TestAffordanceSpace:
    """Per-FS affordance landscape: dominant, viable, projection, cleanup."""

    def test_add_and_get_per_fs(self):
        space = AffordanceSpace()
        space.add_affordance("fs_a", make_vector(action_type="one", fs_id="fs_a"))
        space.add_affordance("fs_a", make_vector(action_type="two", fs_id="fs_a"))
        space.add_affordance("fs_b", make_vector(action_type="three", fs_id="fs_b"))
        assert [v.action_type for v in space.get_affordances("fs_a")] == ["one", "two"]
        assert len(space.get_affordances("fs_b")) == 1
        assert space.get_affordances("fs_missing") == []

    def test_dominant_affordance_none_cases(self):
        space = AffordanceSpace()
        assert space.get_dominant_affordance("fs_a") is None
        space.add_affordance("fs_a", make_vector(valence=-0.9, fs_id="fs_a"))
        assert space.get_dominant_affordance("fs_a") is None  # nothing viable

    def test_dominant_affordance_highest_net_value_viable(self):
        space = AffordanceSpace()
        space.add_affordance("fs_a", make_vector(action_type="low", valence=0.1, fs_id="fs_a"))
        space.add_affordance(
            "fs_a", make_vector(action_type="high", valence=0.8, fs_id="fs_a")
        )
        # high valence but clarity cost makes it non-viable
        space.add_affordance(
            "fs_a", make_vector(action_type="toxic", valence=0.99, clarity=0.9, fs_id="fs_a")
        )
        dom = space.get_dominant_affordance("fs_a")
        assert dom is not None
        assert dom.action_type == "high"

    def test_get_all_viable_filters(self):
        space = AffordanceSpace()
        space.add_affordance("fs_a", make_vector(action_type="ok", fs_id="fs_a"))
        space.add_affordance(
            "fs_a", make_vector(action_type="bad", valence=-0.9, fs_id="fs_a")
        )
        viable = space.get_all_viable("fs_a")
        assert [v.action_type for v in viable] == ["ok"]

    def test_project_horizon_12h_decay(self):
        space = AffordanceSpace()
        space.add_affordance(
            "fs_a",
            make_vector(valence=0.8, clarity=0.2, weight=0.8, effort=0.3, fs_id="fs_a"),
        )
        projected = space.project_horizon("fs_a", 12.0)  # decay = 0.5
        assert len(projected) == 1
        p = projected[0]
        assert p.valence_potential == pytest.approx(0.8 * (1 - 0.5 * 0.5))  # 0.6
        assert p.clarity_cost == pytest.approx(0.2 * (1 + 0.5 * 0.3))  # 0.23
        assert p.spatial_weight == pytest.approx(0.8 * (1 - 0.5 * 0.2))  # 0.72
        assert p.effort_estimate == pytest.approx(0.3)  # effort unchanged
        assert p.metadata["projected_hours"] == 12.0
        assert p.metadata["decay_factor"] == pytest.approx(0.5)
        assert p.source_memory is MemoryLayer.OPERON

    def test_project_horizon_clamped_at_24h(self):
        space = AffordanceSpace()
        space.add_affordance(
            "fs_a", make_vector(valence=0.8, clarity=0.9, weight=0.8, fs_id="fs_a")
        )
        p = space.project_horizon("fs_a", 48.0)[0]  # decay clamped to 1.0
        assert p.metadata["decay_factor"] == pytest.approx(1.0)
        assert p.valence_potential == pytest.approx(0.4)  # 0.8 * 0.5
        assert p.clarity_cost == 1.0  # 0.9 * 1.3 = 1.17 capped
        assert p.spatial_weight == pytest.approx(0.64)  # 0.8 * 0.8

    def test_project_horizon_preserves_original(self):
        space = AffordanceSpace()
        original = make_vector(valence=0.8, clarity=0.2, fs_id="fs_a")
        space.add_affordance("fs_a", original)
        space.project_horizon("fs_a", 12.0)
        assert original.valence_potential == 0.8
        assert original.clarity_cost == 0.2
        assert original.metadata == {}

    def test_clear_fs(self):
        space = AffordanceSpace()
        space.add_affordance("fs_a", make_vector(fs_id="fs_a"))
        space.add_affordance("fs_b", make_vector(fs_id="fs_b"))
        space.clear_fs("fs_a")
        assert space.get_affordances("fs_a") == []
        space.clear_fs("fs_missing")  # no-op, no KeyError
        assert len(space.get_affordances("fs_b")) == 1

    def test_to_dict(self):
        space = AffordanceSpace(dominant_fs_id="fs_a")
        space.add_affordance("fs_a", make_vector(action_type="viable", fs_id="fs_a"))
        space.add_affordance(
            "fs_b", make_vector(action_type="doomed", valence=-0.9, fs_id="fs_b")
        )
        d = space.to_dict()
        assert d["dominant_fs_id"] == "fs_a"
        assert d["fs_affordance_counts"] == {"fs_a": 1, "fs_b": 1}
        assert d["dominant_affordances"]["fs_a"]["action_type"] == "viable"
        assert d["dominant_affordances"]["fs_b"] is None
        assert isinstance(d["last_updated"], str)


# ============================================================================
# 7.5.3 COGNITOME MAP — THREE MEMORIES + HINDSIGHT SEAM
# ============================================================================


class TestCognitomeMap:
    """integrate_memories 3x recall, store_episode 3x retain, degradation."""

    def test_integrate_calls_hindsight_three_times(self):
        cm = CognitomeMap()
        recall = MagicMock(return_value={"patterns": []})
        space = cm.integrate_memories("fs_x", recall)
        assert recall.call_count == 3
        queries = [c.args[0] for c in recall.call_args_list]
        assert any("procedural pattern fs_x" in q for q in queries)
        assert any("semantic concept fs_x" in q for q in queries)
        assert any("episodic trace fs_x" in q for q in queries)
        assert isinstance(space, AffordanceSpace)
        assert cm.current_fs_id == "fs_x"
        assert space.dominant_fs_id == "fs_x"

    def test_integrate_operon_patterns_create_vectors(self):
        cm = CognitomeMap()
        operon = {
            "patterns": [
                {
                    "id": "p1",
                    "action_type": "strike",
                    "coupling": "tactical_A_W",
                    "valence": 0.6,
                    "clarity_cost": 0.2,
                    "effort": 0.4,
                    "weight": 0.9,
                }
            ]
        }
        recall = MagicMock(side_effect=[operon, {"patterns": []}, {"patterns": []}])
        space = cm.integrate_memories("fs_x", recall)
        vecs = space.get_affordances("fs_x")
        assert len(vecs) == 1
        v = vecs[0]
        assert v.action_type == "strike"
        assert v.coupling_target == "tactical_A_W"
        assert v.valence_potential == pytest.approx(0.6)
        assert v.source_memory is MemoryLayer.OPERON
        assert v.metadata["pattern_id"] == "p1"
        assert v.metadata["source"] == "operon"
        assert v.fs_id == "fs_x"

    def test_integrate_funcor_modulates_and_clips(self):
        cm = CognitomeMap()
        operon = {
            "patterns": [
                {"id": "p1", "action_type": "strike", "coupling": "c1", "valence": 0.9}
            ]
        }
        funcor = {
            "patterns": [
                {"coupling": "c1", "valence_mod": 0.5},  # matches -> clip to 1.0
                {"coupling": "other", "valence_mod": -0.9},  # no match -> untouched
            ]
        }
        recall = MagicMock(side_effect=[operon, funcor, {"patterns": []}])
        space = cm.integrate_memories("fs_x", recall)
        v = space.get_affordances("fs_x")[0]
        assert v.valence_potential == pytest.approx(1.0)
        assert v.metadata["funcor_modulated"] is True

    def test_integrate_funcor_negative_clip(self):
        cm = CognitomeMap()
        operon = {
            "patterns": [{"id": "p1", "action_type": "a", "coupling": "c1", "valence": -0.1}]
        }
        funcor = {"patterns": [{"coupling": "c1", "valence_mod": -0.5}]}
        recall = MagicMock(side_effect=[operon, funcor, {"patterns": []}])
        space = cm.integrate_memories("fs_x", recall)
        assert space.get_affordances("fs_x")[0].valence_potential == 0.0

    def test_integrate_holon_phase_sync(self):
        cm = CognitomeMap()
        operon = {
            "patterns": [
                {"id": "p1", "action_type": "strike", "coupling": "c1", "weight": 0.9}
            ]
        }
        holon = {
            "patterns": [
                {"action_type": "strike", "rhythm": "yamatsunami"},  # match
                {"action_type": "other", "rhythm": "x"},  # no match
            ]
        }
        recall = MagicMock(side_effect=[operon, {"patterns": []}, holon])
        space = cm.integrate_memories("fs_x", recall)
        v = space.get_affordances("fs_x")[0]
        assert v.spatial_weight == pytest.approx(1.0)  # 0.9 + 0.2 capped at 1.0
        assert v.metadata["holon_synced"] is True
        assert v.metadata["episode_rhythm"] == "yamatsunami"

    def test_integrate_seeds_when_memories_empty(self):
        cm = CognitomeMap()
        space = cm.integrate_memories(
            "fs_inner_circle_connection", lambda q: {"patterns": []}
        )
        types = {v.action_type for v in space.get_affordances("fs_inner_circle_connection")}
        assert types == {"connection_check", "protective_presence", "shared_ritual"}

    def test_integrate_seed_variants_and_unknown_fs(self):
        combat = CognitomeMap().integrate_memories(
            "fs_combat_engagement", lambda q: {"patterns": []}
        )
        assert {
            v.action_type for v in combat.get_affordances("fs_combat_engagement")
        } == {"strike", "parry"}
        learning = CognitomeMap().integrate_memories(
            "fs_exploratory_learning", lambda q: {"patterns": []}
        )
        types = [v.action_type for v in learning.get_affordances("fs_exploratory_learning")]
        assert types == ["probe_unknown"]
        unknown = CognitomeMap().integrate_memories("fs_mystery", lambda q: {"patterns": []})
        assert unknown.get_affordances("fs_mystery") == []

    def test_integrate_graceful_degradation_on_recall_failure(self, caplog):
        cm = CognitomeMap()
        recall = MagicMock(side_effect=RuntimeError("hindsight down"))
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            space = cm.integrate_memories("fs_inner_circle_connection", recall)
        assert recall.call_count == 3  # all three layers still attempted
        # degraded to empty results -> seeded fallback keeps the cycle alive
        assert len(space.get_affordances("fs_inner_circle_connection")) == 3
        assert "Hindsight recall failed" in caplog.text

    def test_extract_patterns_variants(self):
        cm = CognitomeMap()
        assert cm._extract_patterns(None, "operon") == []
        assert cm._extract_patterns("text", "operon") == []
        assert cm._extract_patterns({}, "funcor") == []
        result = {"patterns": [None, 42, {"a": 1}]}
        assert cm._extract_patterns(result, "holon") == [{"a": 1, "memory_layer": "holon"}]

    def test_store_episode_writes_three_memories(self):
        cm = CognitomeMap()
        retain = MagicMock()
        episode = {
            "action_taken": "strike",
            "action_type": "offense",
            "outcome_valence": 0.6,
            "dominant_action": "strike",
            "outcome_clarity": 0.7,
            "final_phase": 0.95,
            "rhythm_type": "yamatsunami",
            "final_coherence": 0.8,
        }
        cm.store_episode("fs_x", episode, retain)
        assert retain.call_count == 3
        contexts = [c.kwargs["context"] for c in retain.call_args_list]
        assert contexts == ["operon_procedural", "funcor_semantic", "holon_episodic"]
        assert "Procedural: strike" in retain.call_args_list[0].kwargs["content"]
        assert "valence=0.60" in retain.call_args_list[0].kwargs["content"]
        assert "Semantic: fs_x affordance strike" in retain.call_args_list[1].kwargs["content"]
        assert "phase=0.95" in retain.call_args_list[2].kwargs["content"]
        assert "rhythm=yamatsunami" in retain.call_args_list[2].kwargs["content"]
        assert "fs_x" in retain.call_args_list[0].kwargs["tags"]

    def test_store_episode_without_action_writes_two(self):
        cm = CognitomeMap()
        retain = MagicMock()
        cm.store_episode("fs_x", {"outcome_valence": 0.1}, retain)
        assert retain.call_count == 2  # no action_taken -> no procedural memory
        contexts = [c.kwargs["context"] for c in retain.call_args_list]
        assert contexts == ["funcor_semantic", "holon_episodic"]

    def test_store_episode_retain_degradation(self, caplog):
        cm = CognitomeMap()
        retain = MagicMock(side_effect=[RuntimeError("down"), None, None])
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            cm.store_episode("fs_x", {"action_taken": "strike"}, retain)
        assert retain.call_count == 3  # one dead write never blocks the others
        assert "Hindsight retain failed" in caplog.text

    def test_to_dict(self):
        cm = CognitomeMap()
        cm.integrate_memories("fs_inner_circle_connection", lambda q: {"patterns": []})
        d = cm.to_dict()
        assert d["current_fs_id"] == "fs_inner_circle_connection"
        assert d["memory_counts"] == {"operons": 0, "funcors": 0, "holons": 0}
        counts = d["affordance_space"]["fs_affordance_counts"]
        assert counts["fs_inner_circle_connection"] == 3


# ============================================================================
# 7.5.4 OUTCOME RECORD + GENERATIVE FS LIFECYCLE
# ============================================================================


class TestOutcomeRecord:
    """Anokhin acceptor-of-results error computations."""

    def test_error_properties(self):
        o = make_outcome(
            valence=0.5,
            arousal=0.4,
            clarity=0.6,
            pred_valence=0.3,
            pred_arousal=0.6,
            pred_clarity=0.5,
        )
        assert o.valence_error == pytest.approx(0.2)
        assert o.arousal_error == pytest.approx(0.2)
        assert o.clarity_error == pytest.approx(0.1)
        assert o.total_error == pytest.approx((0.2 + 0.2 + 0.1) / 3)

    def test_defaults(self):
        o = make_outcome()
        assert o.source == "probe"
        assert o.measurement_source == "probe"


class TestGenerativeFS:
    """Lifecycle, survival score, acceptor, bankruptcy, triggers."""

    def test_default_fs_id_unique(self):
        a = GenerativeFS()
        b = GenerativeFS()
        assert a.fs_id.startswith("fs_")
        assert a.fs_id != b.fs_id

    def test_post_init_propagates_config(self):
        fs = GenerativeFS(base_horizon_hours=12.0, inter_beat_interval=30.0)
        assert fs.rhythmic_state.base_horizon_hours == 12.0
        assert fs.rhythmic_state.inter_beat_interval == 30.0

    def test_threshold_is_classvar_not_field(self):
        assert GenerativeFS.CONSOLIDATION_ERROR_THRESHOLD == 0.5
        names = [f.name for f in fields(GenerativeFS)]
        assert "CONSOLIDATION_ERROR_THRESHOLD" not in names

    def test_full_lifecycle(self):
        fs = GenerativeFS(
            fs_id="fs_t", goal="g", base_horizon_hours=12.0, inter_beat_interval=30.0
        )
        assert fs.state is FSState.FORMING
        fs.begin_cycle()
        assert fs.state is FSState.ACTIVE
        assert fs.started_at is not None
        assert fs.rhythmic_state.current_fs_id == "fs_t"
        # factory configuration survives cycle start (no default clobber)
        assert fs.rhythmic_state.base_horizon_hours == 12.0
        assert fs.rhythmic_state.inter_beat_interval == 30.0
        outcome = make_outcome(valence=0.5, clarity=0.6, coherence=0.7)
        fs.complete_cycle(outcome)
        assert fs.state is FSState.CONSOLIDATING
        assert fs.completed_at is not None
        assert fs.cycles_completed == 1
        assert fs.rhythmic_state.coherence == pytest.approx(0.7)
        assert fs.total_valence_generated == pytest.approx(0.5)
        assert fs.total_clarity_maintained == pytest.approx(0.6)
        assert fs.outcome_records == [outcome]
        fs.dissolve()
        assert fs.state is FSState.DISSOLVING

    def test_acceptor_updated_from_outcome(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=0.2, arousal=0.9, clarity=0.1))
        assert (fs.acceptor_valence, fs.acceptor_arousal, fs.acceptor_clarity) == (
            0.2,
            0.9,
            0.1,
        )

    def test_survival_score_success_and_failure(self):
        fs = GenerativeFS()
        fs.survival_score = 0.5
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=0.5, clarity=0.6))  # success
        assert fs.survival_score == pytest.approx(0.9 * 0.5 + 0.1)
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=-0.5, clarity=0.2))  # failure
        assert fs.survival_score == pytest.approx(0.9 * 0.55)

    def test_survival_success_boundaries(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=-0.2, clarity=0.41))  # valence not > -0.2
        assert fs.survival_score == pytest.approx(0.9)
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=-0.19, clarity=0.4))  # clarity not > 0.4
        assert fs.survival_score == pytest.approx(0.81)
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=-0.19, clarity=0.41))  # success
        assert fs.survival_score == pytest.approx(0.81 * 0.9 + 0.1)

    def test_is_bankrupt_thresholds(self):
        fs = GenerativeFS()
        fs.survival_score = 0.29
        fs.cycles_completed = 4
        assert fs.is_bankrupt is True
        fs.survival_score = 0.3  # boundary: not < 0.3
        assert fs.is_bankrupt is False
        fs.survival_score = 0.2
        fs.cycles_completed = 3  # boundary: not > 3
        assert fs.is_bankrupt is False
        fs.cycles_completed = 4
        assert fs.is_bankrupt is True

    def test_average_valence_per_cycle(self):
        fs = GenerativeFS()
        assert fs.average_valence_per_cycle == 0.0  # zero-cycle guard
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=0.5, clarity=0.6))
        fs.begin_cycle()
        fs.complete_cycle(make_outcome(valence=-0.1, clarity=0.6))
        assert fs.total_valence_generated == pytest.approx(0.4)
        assert fs.average_valence_per_cycle == pytest.approx(0.2)

    def test_latest_acceptor_error(self):
        fs = GenerativeFS()
        assert fs.latest_acceptor_error == 0.0  # no records yet
        fs.outcome_records.append(make_outcome())  # total_error 0.1
        assert fs.latest_acceptor_error == pytest.approx(0.1)

    def test_consolidation_trigger_state_gate(self):
        fs = GenerativeFS()
        assert fs.consolidation_trigger() is None  # FORMING gate
        fs.begin_cycle()
        assert fs.consolidation_trigger() is None  # ACTIVE, healthy
        fs.complete_cycle(make_outcome())
        assert fs.consolidation_trigger() is None  # CONSOLIDATING gate

    def test_consolidation_trigger_kata_complete(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        fs.rhythmic_state.kata_progress = 0.99
        assert fs.consolidation_trigger() is None
        fs.rhythmic_state.kata_progress = 1.0
        assert fs.consolidation_trigger() == "kata_complete"

    def test_consolidation_trigger_acceptor_error(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        diverged = make_outcome(
            valence=-0.9,
            arousal=-0.9,
            clarity=-0.9,
            pred_valence=0.9,
            pred_arousal=0.9,
            pred_clarity=0.9,
        )
        fs.complete_cycle(diverged)
        fs.begin_cycle()  # back to ACTIVE for the next cycle
        assert fs.latest_acceptor_error == pytest.approx(1.8)
        assert fs.consolidation_trigger() == "acceptor_error"

    def test_consolidation_trigger_threshold_boundary(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        # total_error exactly 0.5 -> strict > does not fire
        fs.outcome_records.append(
            make_outcome(valence=0.0, arousal=0.0, clarity=0.0, pred_valence=0.5,
                         pred_arousal=0.5, pred_clarity=0.5)
        )
        assert fs.latest_acceptor_error == pytest.approx(0.5)
        assert fs.consolidation_trigger() is None
        fs.outcome_records.append(
            make_outcome(valence=0.0, arousal=0.0, clarity=0.0, pred_valence=0.6,
                         pred_arousal=0.6, pred_clarity=0.6)
        )
        assert fs.consolidation_trigger() == "acceptor_error"

    def test_kata_complete_takes_priority_over_acceptor_error(self):
        fs = GenerativeFS()
        fs.begin_cycle()
        fs.rhythmic_state.kata_progress = 1.0
        fs.outcome_records.append(
            make_outcome(valence=-0.9, clarity=-0.9, pred_valence=0.9, pred_clarity=0.9)
        )
        assert fs.consolidation_trigger() == "kata_complete"

    def test_to_dict_with_injected_now(self):
        fs = GenerativeFS(
            fs_id="fs_t", goal="g", base_horizon_hours=12.0, inter_beat_interval=30.0
        )
        fs.begin_cycle()
        fs.rhythmic_state.anchor_ts = 1000.0  # fixed clock for pure serialization
        d = fs.to_dict(now=1005.0)
        assert d["fs_id"] == "fs_t"
        assert d["goal"] == "g"
        assert d["state"] == "active"
        assert d["rhythmic_state"]["phase"] == pytest.approx(5.0 / 30.0)
        phase = 5.0 / 30.0
        expected_horizon = 12.0 * (1.0 + 0.5 * (0.3 - phase)) * (0.5 + 0.5 * 0.3)
        assert d["rhythmic_state"]["effective_horizon_hours"] == pytest.approx(
            expected_horizon
        )
        assert d["cycles_completed"] == 0
        assert d["survival_score"] == 1.0
        assert d["average_valence"] == 0.0
        assert d["acceptor"] == {"valence": 0.5, "arousal": 0.4, "clarity": 0.8}
        assert d["is_bankrupt"] is False


# ============================================================================
# 7.5.5 FACTORY FUNCTIONS
# ============================================================================


class TestFactories:
    """PoC FS configurations with correct horizons/intervals/acceptors."""

    def test_inner_circle_fs(self):
        fs = create_inner_circle_fs()
        assert fs.fs_id == "fs_inner_circle_connection"
        assert fs.goal == "maintain_connection_with_inner_circle"
        assert fs.state is FSState.FORMING
        assert fs.base_horizon_hours == 12.0  # longer horizon — social maintenance
        assert fs.inter_beat_interval == 30.0  # slower rhythm — social breathing
        assert fs.rhythmic_state.base_horizon_hours == 12.0
        assert fs.rhythmic_state.inter_beat_interval == 30.0
        assert (fs.acceptor_valence, fs.acceptor_arousal, fs.acceptor_clarity) == (
            0.6,
            0.3,
            0.7,
        )

    def test_combat_fs(self):
        fs = create_combat_fs()
        assert fs.fs_id == "fs_combat_engagement"
        assert fs.goal == "engage_threat_protect_own"
        assert fs.base_horizon_hours == 1.0  # short horizon — immediate
        assert fs.inter_beat_interval == 5.0  # fast rhythm — combat tempo
        assert (fs.acceptor_valence, fs.acceptor_arousal, fs.acceptor_clarity) == (
            0.3,
            0.7,
            0.9,
        )

    def test_learning_fs(self):
        fs = create_learning_fs()
        assert fs.fs_id == "fs_exploratory_learning"
        assert fs.goal == "explore_unknown_extract_meaning"
        assert fs.base_horizon_hours == 24.0  # long horizon — exploration
        assert fs.inter_beat_interval == 60.0  # slow rhythm — contemplation
        assert (fs.acceptor_valence, fs.acceptor_arousal, fs.acceptor_clarity) == (
            0.4,
            0.4,
            0.6,
        )

    def test_factories_are_independent(self):
        a = create_inner_circle_fs()
        b = create_inner_circle_fs()
        assert a is not b
        assert a.rhythmic_state is not b.rhythmic_state
        assert a.affordance_space is not b.affordance_space


# ============================================================================
# MODULE-LEVEL: ENUMS, RE-EXPORTS, HELPERS
# ============================================================================


class TestEnumsAndReexports:
    """StrEnum values and shared-type re-exports."""

    def test_memory_layer_values(self):
        assert MemoryLayer.OPERON == "operon"
        assert MemoryLayer.FUNCOR == "funcor"
        assert MemoryLayer.HOLON == "holon"

    def test_fs_state_values_in_lifecycle_order(self):
        assert [s.value for s in FSState] == [
            "forming",
            "active",
            "consolidating",
            "dissolving",
        ]

    def test_shared_types_reexported(self):
        import eidos_shared.types as shared

        from autonomy_core.generative_types import NeuromodulatorState, SelfEfficacyState

        assert issubclass(RhythmicState, SharedRhythmicState)
        assert RhythmicState is not shared.RhythmicState  # extended, not aliased
        assert NeuromodulatorState is shared.NeuromodulatorState
        assert SelfEfficacyState is shared.SelfEfficacyState

    def test_clip01_helper(self):
        assert _clip01(-0.5) == 0.0
        assert _clip01(1.5) == 1.0
        assert _clip01(0.3) == 0.3


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
