"""Tests for Curiosity Engine."""

import numpy as np
import pytest

from curiosity.config import CuriosityConfig
from curiosity.engine import (
    CuriosityEngine,
    NoveltyBuffer,
    WorldModelUncertainty,
    RelationalGapTracker,
    CompetenceTracker,
    ExplorationGoal,
    GoalType,
    ExplorationSource,
)


@pytest.fixture
def config():
    return CuriosityConfig(
        novelty_max_size=100,
        novelty_surprise_threshold=0.7,
        wm_uncertainty_threshold=0.6,
        rel_trust_uncertainty_threshold=0.4,
        comp_learning_velocity_threshold=0.05,
        safety_stress_threshold=0.7,
        safety_coherence_threshold=0.3,
        drive_baseline=0.3,
        drive_max=1.0,
    )


@pytest.fixture
def engine(config):
    return CuriosityEngine(config)


class TestNoveltyBuffer:
    def test_add_and_retrieve(self, config):
        buffer = NoveltyBuffer(config)
        emb = np.random.rand(384).astype(np.float32)
        entry = buffer.add(emb, {"source": "test"}, 0.8)

        assert entry.surprise_score == 0.8
        assert entry.context["source"] == "test"
        assert len(buffer) == 1

    def test_deduplication(self, config):
        buffer = NoveltyBuffer(config)
        emb = np.random.rand(384).astype(np.float32)

        e1 = buffer.add(emb, {"n": 1}, 0.5)
        e2 = buffer.add(emb + 0.001, {"n": 2}, 0.8)  # Near duplicate

        # Should update existing entry with higher surprise
        assert len(buffer) == 1
        assert buffer.buffer[0].surprise_score == 0.8

    def test_unresolved_surprises(self, config):
        buffer = NoveltyBuffer(config)
        emb = np.random.rand(384).astype(np.float32)

        buffer.add(emb, {}, 0.8)
        buffer.add(np.random.rand(384).astype(np.float32), {}, 0.3)

        unresolved = buffer.get_unresolved()
        assert len(unresolved) == 2

    def test_mark_resolved(self, config):
        buffer = NoveltyBuffer(config)
        emb = np.random.rand(384).astype(np.float32)
        entry = buffer.add(emb, {}, 0.8)

        assert buffer.mark_resolved(entry.id, 10)
        assert entry.resolved
        assert entry.resolution_tick == 10
        assert len(buffer.get_unresolved()) == 0


class TestWorldModelUncertainty:
    def test_update_and_frontier(self, config):
        wm = WorldModelUncertainty(config)

        vecs = [np.random.rand(64).astype(np.float32) for _ in range(5)]
        uncs = [0.7, 0.8, 0.5, 0.9, 0.4]
        ctxs = [{"i": i} for i in range(5)]

        wm.update_uncertainty(vecs, uncs, ctxs)

        frontier = wm.get_frontier()
        # Only 0.7, 0.8, 0.9 exceed threshold 0.6, but info_gain for 0.9 is 0.09 < 0.1
        # So only 0.7 (info_gain=0.21) and 0.8 (info_gain=0.16) pass info_gain threshold
        assert len(frontier) == 2
        assert all(f.uncertainty > 0.6 for f in frontier)
        assert all(f.info_gain_estimate >= 0.1 for f in frontier)

    def test_mark_reachable(self, config):
        wm = WorldModelUncertainty(config)

        vec = np.random.rand(64).astype(np.float32)
        wm.update_uncertainty([vec], [0.8], [{}])

        fid = list(wm.frontier.keys())[0]
        assert wm.mark_reachable(fid, 3)
        assert wm.frontier[fid].reachable
        assert wm.frontier[fid].plan_steps == 3


class TestRelationalGapTracker:
    def test_update_and_active_gaps(self, config):
        tracker = RelationalGapTracker(config)

        tracker.update_agent_model("agent1", 0.5, 0.6, 1.0)
        tracker.update_agent_model("agent2", 0.2, 0.3, 1.0)  # Below threshold

        gaps = tracker.get_active_gaps()
        assert len(gaps) == 1
        assert gaps[0].agent_id == "agent1"
        assert gaps[0].epistemic_value == (0.5 + 0.6) * 1.0


class TestCompetenceTracker:
    def test_update_and_active_skills(self, config):
        tracker = CompetenceTracker(config)

        tracker.update_skill("sword", 0.3, 0.1)
        tracker.update_skill("cooking", 0.9, 0.01)  # High mastery, low velocity

        skills = tracker.get_active_skills()
        assert len(skills) == 1
        assert skills[0].name == "sword"
        assert skills[0].epistemic_value > 0


class TestCuriosityEngine:
    def test_tick_computes_drive(self, engine):
        system_state = {
            "stress_level": 0.2,
            "coherence": 0.8,
        }

        drive = engine.tick(system_state)

        assert 0.0 <= drive.value <= 1.0
        assert drive.safety_gate_open  # Low stress, high coherence
        assert "baseline" in drive.components
        assert "surprise" in drive.components
        assert "model_uncertainty" in drive.components
        assert "relational" in drive.components
        assert "competence" in drive.components
        assert "homeostatic" in drive.components

    def test_safety_gate_closes_on_high_stress(self, engine):
        system_state = {
            "stress_level": 0.9,  # Above threshold 0.7
            "coherence": 0.8,
        }

        drive = engine.tick(system_state)
        assert not drive.safety_gate_open
        assert drive.value == 0.0

    def test_safety_gate_closes_on_low_coherence(self, engine):
        system_state = {
            "stress_level": 0.2,
            "coherence": 0.1,  # Below threshold 0.3
        }

        drive = engine.tick(system_state)
        assert not drive.safety_gate_open
        assert drive.value == 0.0

    def test_generate_goals_from_surprise(self, engine):
        # Add some surprises
        emb = np.random.rand(384).astype(np.float32)
        engine.novelty.add(emb, {"event": "unexpected"}, 0.9)

        goals = engine.generate_exploration_goals(3)

        assert len(goals) > 0
        assert any(g.source == ExplorationSource.PREDICTION_ERROR for g in goals)

    def test_generate_goals_from_relational(self, engine):
        engine.relational.update_agent_model("tatsuya", 0.6, 0.7, 2.0)

        goals = engine.generate_exploration_goals(3)

        assert any(g.source == ExplorationSource.RELATIONAL_GAP for g in goals)
        relational_goals = [g for g in goals if g.source == ExplorationSource.RELATIONAL_GAP]
        assert relational_goals[0].target == "tatsuya"

    def test_generate_goals_from_competence(self, engine):
        engine.competence.update_skill("yamatsunami", 0.4, 0.15)

        goals = engine.generate_exploration_goals(3)

        assert any(g.source == ExplorationSource.COMPETENCE_PROGRESS for g in goals)

    def test_diverse_goal_selection(self, engine):
        # Add multiple sources
        engine.novelty.add(np.random.rand(384).astype(np.float32), {}, 0.8)
        engine.relational.update_agent_model("a1", 0.5, 0.5, 1.0)
        engine.competence.update_skill("skill1", 0.3, 0.1)
        vec = np.random.rand(64).astype(np.float32)
        engine.world_model.update_uncertainty([vec], [0.8], [{}])

        goals = engine.generate_exploration_goals(3)

        # Should select diverse sources (at most 3, one from each type ideally)
        sources = {g.source for g in goals}
        assert len(sources) >= 2  # At least 2 different sources

    def test_modulation_functions(self, engine):
        drive = engine.tick({"stress_level": 0.2, "coherence": 0.8})

        temp = drive.modulate_llm_temperature(0.7)
        assert 0.5 <= temp <= 0.9

        pixie_w = drive.modulate_pixie_weight(1.0)
        assert pixie_w >= 0.5

        threshold = drive.goal_spawn_threshold(0.5)
        assert 0.25 <= threshold <= 0.5


if __name__ == "__main__":
    pytest.main([__file__, "-v"])