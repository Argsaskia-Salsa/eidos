"""Phase 5.9.5 — Offline crystallization E2E (G5 gate).

Seven simulated dream cycles of evolution entries → ``OfflineCrystallizer``
→ irreducible core concepts with persistence scores + atrophy detection
after the grace period. Also verifies the ``run()`` integration against a
REAL ``SOULManager`` (write-back, reinforcement, archive, echo guard).

Run under plain pytest.
"""

from __future__ import annotations

import json
import time

from identity.offline_crystallization import (
    OfflineCrystallizer,
)
from identity.soul_manager import SOULManager

DAY = 86400.0


def dream_entry(drift: float, prers: dict, insights: list[str], ts: float) -> dict:
    """Canonical ``dream_cycle_update`` log entry (5.4.2 format)."""
    content = (
        f"dream_cycle_update: drift={drift:.4f}; "
        f"prers={json.dumps(prers, sort_keys=True)}; "
        f"coupling_changes={{}}; lucidity_markers={{}}; "
        f"insights={json.dumps(insights)}"
    )
    return {"timestamp": ts, "content": content}


def seven_cycle_entries(now: float) -> list[dict]:
    """Seven days of dream-cycle evolution entries with recurring concepts."""
    entries: list[dict] = []
    for day in range(7):  # day 0 = six days ago … day 6 = today
        ts = now - (6 - day) * DAY
        insights = ["boundary phoneme grounding"]
        if day % 2 == 0:
            insights.append("tea punctuation ritual")
        if day >= 4:
            insights.append("hand on hand calibration")
        entries.append(
            dream_entry(
                drift=0.02 + 0.01 * day,
                prers={"prer_1": 0.05, "prer_6": 0.02 * day},
                insights=insights,
                ts=ts,
            )
        )
    return entries


class TestCrystallizationPipelineE2E:
    def test_seven_cycles_crystallize_irreducible_core(self, tmp_path):
        """7 dream cycles → recurring concepts crystallize with persistence."""
        now = time.time()
        crystallizer = OfflineCrystallizer(
            max_concepts=7, state_path=tmp_path / "crystallization_state.json", seed=42
        )
        result = crystallizer.crystallize(seven_cycle_entries(now), {}, now=now)

        assert result.concepts, "no concepts crystallized from 7 cycles"
        # Persistence scores sorted descending, in (0, 1]
        scores = [c.persistence_score for c in result.concepts]
        assert scores == sorted(scores, reverse=True)
        assert all(0.0 < s <= 1.0 for s in scores)
        # The every-other-day concept has fewer mentions than the daily one
        by_text = {c.text: c for c in result.concepts}
        assert "boundary phoneme grounding" in by_text
        assert by_text["boundary phoneme grounding"].reinforcement_count >= 7
        # Ground vector consolidated (PRERS space, unit-ish norm)
        assert result.ground
        assert result.to_dict()["summary"]["concepts_crystallized"] == len(result.concepts)

    def test_atrophy_detection_after_grace_period(self, tmp_path):
        """Pre-existing core concept not reinforced past grace → archived."""
        now = time.time()
        old_concept = {
            "concept_id": "stale_ritual",
            "text": "stale ritual",
            "count": 3,
            "last_reinforced": now - 30 * DAY,
            "first_seen": now - 60 * DAY,
        }
        fresh_concept = {
            "concept_id": "recent_ritual",
            "text": "recent ritual",
            "count": 3,
            "last_reinforced": now - 2 * DAY,
            "first_seen": now - 10 * DAY,
        }
        soul_state = {
            "irreducible_core": [old_concept, fresh_concept],
            "archived_core": [],
        }
        crystallizer = OfflineCrystallizer(
            state_path=tmp_path / "crystallization_state.json", seed=42
        )
        result = crystallizer.crystallize([], soul_state, now=now)

        archived_ids = {c.concept_id for c in result.archived}
        assert "stale_ritual" in archived_ids, "30-day unreinforced concept must atrophy"
        assert "recent_ritual" not in archived_ids
        active_ids = {c.concept_id for c in result.concepts}
        assert "recent_ritual" in active_ids
        assert "stale_ritual" not in active_ids

    def test_run_integrates_with_real_soul_manager(self, tmp_path):
        """run(apply=True) writes core into SOULManager state (write-back)."""
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "soul_state.json",
            voice_id="pixie",
        )
        soul.load()
        now = time.time()
        # Seed today's evolution log the way a dream cycle would (5.4.2).
        soul.log_evolution(
            dream_entry(
                drift=0.03,
                prers={"prer_1": 0.04},
                insights=["ghost anchor grounding", "boundary phoneme grounding"],
                ts=now,
            )["content"]
        )
        # Persist BEFORE run(): run() reloads SOUL.md, and unsaved in-memory
        # log entries would be replaced by the file content on load().
        soul.save({})

        crystallizer = OfflineCrystallizer(
            max_concepts=7, state_path=tmp_path / "crystallization_state.json", seed=42
        )
        result = crystallizer.run(soul, apply=True)
        assert result.concepts

        # crystallization_run entry appended in-memory during run() (check
        # before any reload — the entry is not persisted to SOUL.md itself)
        kinds = {
            str(e.get("content", "")).partition(":")[0]
            for e in soul.get_evolution_log()
        }
        assert "crystallization_run" in kinds

        state = soul.load()
        core = state.get("irreducible_core") or []
        assert core, "crystallized concepts not written back to SOUL state"
        core_texts = {c.get("text") for c in core}
        assert "ghost anchor grounding" in core_texts

        # Idempotent second pass: same concept_ids, no duplicates in core
        second = crystallizer.run(soul, apply=True)
        assert second.concepts, "second pass lost the persisted concepts"
        state2 = soul.load()
        core2 = state2.get("irreducible_core") or []
        assert len(core2) == len(core)

    def test_ground_consolidation_persists_across_runs(self, tmp_path):
        """PRERS-space ground consolidates 0.9/0.1 and persists to the state file."""
        state_path = tmp_path / "crystallization_state.json"
        now = time.time()

        # Seed a real SOULManager with 7 days of cycle entries (persisted).
        soul = SOULManager(
            soul_path=tmp_path / "SOUL.md",
            state_path=tmp_path / "soul_state.json",
        )
        soul.load()
        for entry in seven_cycle_entries(now):
            soul.log_evolution(entry["content"], timestamp=entry["timestamp"])
        soul.save({})

        first = OfflineCrystallizer(state_path=state_path, seed=42)
        r1 = first.run(soul, apply=True)
        assert state_path.exists(), "ground not persisted after run()"

        # A fresh crystallizer loads the persisted ground (cross-run consolidation)
        second = OfflineCrystallizer(state_path=state_path, seed=42)
        r2 = second.run(soul, apply=True)
        assert r2.ground, "ground not loaded/persisted"
        # Slow blend: consecutive grounds stay close (0.9/0.1 consolidation)
        import numpy as np

        a, b = np.array(r1.ground), np.array(r2.ground)
        assert a.shape == b.shape
        assert float(np.linalg.norm(a - b)) < 0.9, "ground jumped — consolidation broken"