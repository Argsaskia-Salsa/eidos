import hashlib
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any
import math

import numpy as np
from numpy.typing import NDArray

from curiosity.config import CuriosityConfig


class ExplorationSource(Enum):
    MODEL_UNCERTAINTY = "model_uncertainty"
    PREDICTION_ERROR = "prediction_error"
    RELATIONAL_GAP = "relational_gap"
    COMPETENCE_PROGRESS = "competence_progress"


class GoalType(Enum):
    EXPLORE_LATENT = "explore_latent"
    RESOLVE_SURPRISE = "resolve_surprise"
    INTERACT_AGENT = "interact_agent"
    PRACTICE_SKILL = "practice_skill"


@dataclass
class NoveltyEntry:
    """An entry in the novelty buffer."""

    id: str
    embedding: NDArray[np.float32]
    context: dict[str, Any]
    surprise_score: float
    timestamp: datetime
    resolved: bool = False
    resolution_tick: int | None = None

    def age_hours(self) -> float:
        return (datetime.now(UTC) - self.timestamp).total_seconds() / 3600

    def age_decay(self, decay_rate: float, max_age_hours: float) -> float:
        """Compute decay factor based on age."""
        age = self.age_hours()
        if age >= max_age_hours:
            return 0.0
        return decay_rate ** (age / 1.0)  # per hour decay


@dataclass
class FrontierState:
    """A high-uncertainty latent state for exploration."""

    id: str
    latent_vector: NDArray[np.float32]
    uncertainty: float
    info_gain_estimate: float
    reachable: bool = False
    plan_steps: int = 0
    source: ExplorationSource = ExplorationSource.MODEL_UNCERTAINTY
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class RelationalGap:
    """Uncertainty about another agent."""

    agent_id: str
    trust_uncertainty: float
    intention_entropy: float
    importance: float
    last_interaction: datetime | None = None
    preferred_action: str = "interact"

    @property
    def epistemic_value(self) -> float:
        return (self.trust_uncertainty + self.intention_entropy) * self.importance


@dataclass
class SkillProgress:
    """Tracking learning progress for a skill."""

    name: str
    mastery: float
    learning_velocity: float
    last_practiced: datetime | None = None
    practice_count: int = 0

    @property
    def epistemic_value(self) -> float:
        if self.mastery >= 1.0:
            return 0.0
        return self.learning_velocity * (1.0 - self.mastery)


@dataclass
class ExplorationGoal:
    """A generated exploration goal."""

    id: str
    goal_type: GoalType
    source: ExplorationSource
    target: str  # latent_id, surprise_id, agent_id, or skill_name
    epistemic_value: float
    description: str
    parameters: dict[str, Any]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class CuriosityDrive:
    """Current curiosity drive state."""

    value: float
    baseline: float
    components: dict[str, float]
    timestamp: datetime
    safety_gate_open: bool

    def modulate_llm_temperature(self, base_temp: float = 0.7) -> float:
        """Modulate LLM temperature based on curiosity drive."""
        # Higher curiosity = higher temperature for more exploration
        return base_temp + (self.value - 0.5) * 0.4

    def modulate_pixie_weight(self, base_weight: float = 1.0) -> float:
        """Modulate Pixie voice weight in bicameral synthesis."""
        return base_weight * (0.5 + self.value)

    def goal_spawn_threshold(self, base_threshold: float = 0.5) -> float:
        """Modulate threshold for spawning new goals from surprise."""
        # Higher curiosity = lower threshold = more goals from surprise
        return base_threshold * (1.0 - self.value * 0.5)


class NoveltyBuffer:
    """Ring buffer for novelty/surprise entries with embedding-based deduplication."""

    def __init__(self, config: CuriosityConfig):
        self.config = config
        self.buffer: deque[NoveltyEntry] = deque(maxlen=config.novelty_max_size)
        self._embedding_index: list[NDArray[np.float32]] = []

    def add(self, embedding: NDArray[np.float32], context: dict[str, Any], surprise_score: float) -> NoveltyEntry:
        """Add a new novelty entry."""
        # Check for near-duplicates
        if self._embedding_index:
            similarities = [self._cosine_sim(embedding, e) for e in self._embedding_index]
            max_sim = max(similarities)
            if max_sim > 0.95:
                # Update existing entry's surprise if higher
                idx = similarities.index(max_sim)
                existing = self.buffer[idx]
                if surprise_score > existing.surprise_score:
                    existing.surprise_score = surprise_score
                    existing.timestamp = datetime.now(UTC)
                return existing

        entry = NoveltyEntry(
            id=str(uuid.uuid4())[:8],
            embedding=embedding.astype(np.float32),
            context=context,
            surprise_score=surprise_score,
            timestamp=datetime.now(UTC),
        )
        self.buffer.append(entry)
        self._embedding_index.append(embedding.astype(np.float32))
        return entry

    def get_unresolved(self, max_age_hours: float | None = None) -> list[NoveltyEntry]:
        """Get unresolved surprise entries."""
        max_age = max_age_hours or self.config.novelty_max_age_hours
        now = datetime.now(UTC)
        return [
            e for e in self.buffer
            if not e.resolved and (now - e.timestamp).total_seconds() / 3600 < max_age
        ]

    def mark_resolved(self, entry_id: str, tick: int) -> bool:
        """Mark an entry as resolved."""
        for entry in self.buffer:
            if entry.id == entry_id:
                entry.resolved = True
                entry.resolution_tick = tick
                return True
        return False

    def decay_surprises(self, tick: int) -> int:
        """Apply decay to surprise scores, remove fully decayed."""
        removed = 0
        new_buffer = deque(maxlen=self.config.novelty_max_size)
        new_index = []

        for entry in self.buffer:
            decay = entry.age_decay(self.config.novelty_decay_rate, self.config.novelty_max_age_hours)
            entry.surprise_score *= decay

            if entry.surprise_score > 0.01 and not entry.resolved:
                new_buffer.append(entry)
                new_index.append(entry.embedding)
            else:
                removed += 1

        self.buffer = new_buffer
        self._embedding_index = new_index
        return removed

    def _cosine_sim(self, a: NDArray[np.float32], b: NDArray[np.float32]) -> float:
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))

    def __len__(self) -> int:
        return len(self.buffer)


class WorldModelUncertainty:
    """Track uncertainty frontier in latent space."""

    def __init__(self, config: CuriosityConfig):
        self.config = config
        self.frontier: dict[str, FrontierState] = {}
        self._tick = 0

    def update_uncertainty(self, latent_vectors: list[NDArray[np.float32]], uncertainties: list[float], contexts: list[dict]) -> None:
        """Update uncertainty estimates from world model."""
        self._tick += 1

        for i, (vec, unc, ctx) in enumerate(zip(latent_vectors, uncertainties, contexts, strict=False)):
            if unc < self.config.wm_uncertainty_threshold:
                continue

            # Estimate info gain from entropy
            info_gain = unc * (1.0 - unc)  # Max at 0.5 uncertainty

            fid = hashlib.sha256(vec.tobytes()).hexdigest()[:12]

            if fid in self.frontier:
                fs = self.frontier[fid]
                # Exponential moving average
                fs.uncertainty = 0.7 * fs.uncertainty + 0.3 * unc
                fs.info_gain_estimate = 0.7 * fs.info_gain_estimate + 0.3 * info_gain
                fs.created_at = datetime.now(UTC)
            else:
                self.frontier[fid] = FrontierState(
                    id=fid,
                    latent_vector=vec.astype(np.float32),
                    uncertainty=unc,
                    info_gain_estimate=info_gain,
                    source=ExplorationSource.MODEL_UNCERTAINTY,
                )

        # Prune old/low-uncertainty entries
        self._prune()

    def _prune(self) -> None:
        """Keep only top uncertain states."""
        if len(self.frontier) <= self.config.wm_max_frontier_states:
            return

        sorted_items = sorted(
            self.frontier.items(),
            key=lambda x: x[1].uncertainty * x[1].info_gain_estimate,
            reverse=True,
        )
        self.frontier = dict(sorted_items[: self.config.wm_max_frontier_states])

    def get_frontier(self, min_info_gain: float | None = None) -> list[FrontierState]:
        """Get current uncertainty frontier."""
        threshold = min_info_gain or self.config.wm_info_gain_threshold
        return [
            fs for fs in self.frontier.values()
            if fs.info_gain_estimate >= threshold
        ]

    def mark_reachable(self, frontier_id: str, plan_steps: int) -> bool:
        """Mark a frontier state as reachable with a plan."""
        if frontier_id in self.frontier:
            self.frontier[frontier_id].reachable = True
            self.frontier[frontier_id].plan_steps = plan_steps
            return True
        return False


class RelationalGapTracker:
    """Track uncertainty about other agents."""

    def __init__(self, config: CuriosityConfig):
        self.config = config
        self.gaps: dict[str, RelationalGap] = {}

    def update_agent_model(
        self,
        agent_id: str,
        trust_uncertainty: float,
        intention_entropy: float,
        importance: float,
        last_interaction: datetime | None = None,
    ) -> None:
        """Update or create relational gap for an agent."""
        if agent_id in self.gaps:
            gap = self.gaps[agent_id]
            gap.trust_uncertainty = trust_uncertainty
            gap.intention_entropy = intention_entropy
            gap.importance = importance
            if last_interaction:
                gap.last_interaction = last_interaction
        else:
            self.gaps[agent_id] = RelationalGap(
                agent_id=agent_id,
                trust_uncertainty=trust_uncertainty,
                intention_entropy=intention_entropy,
                importance=importance,
                last_interaction=last_interaction,
            )

    def get_active_gaps(self) -> list[RelationalGap]:
        """Get gaps exceeding thresholds."""
        return [
            gap for gap in self.gaps.values()
            if gap.trust_uncertainty > self.config.rel_trust_uncertainty_threshold
            or gap.intention_entropy > self.config.rel_intention_entropy_threshold
        ]

    def mark_interaction(self, agent_id: str, action: str) -> bool:
        """Record an interaction that may reduce uncertainty."""
        if agent_id in self.gaps:
            self.gaps[agent_id].last_interaction = datetime.now(UTC)
            self.gaps[agent_id].preferred_action = action
            return True
        return False


class CompetenceTracker:
    """Track learning progress for skills."""

    def __init__(self, config: CuriosityConfig):
        self.config = config
        self.skills: dict[str, SkillProgress] = {}

    def update_skill(self, name: str, mastery: float, learning_velocity: float) -> None:
        """Update skill progress."""
        if name in self.skills:
            skill = self.skills[name]
            skill.mastery = mastery
            skill.learning_velocity = learning_velocity
            skill.last_practiced = datetime.now(UTC)
        else:
            self.skills[name] = SkillProgress(
                name=name,
                mastery=mastery,
                learning_velocity=learning_velocity,
                last_practiced=datetime.now(UTC),
            )

    def record_practice(self, name: str) -> None:
        """Record a practice session."""
        if name in self.skills:
            self.skills[name].practice_count += 1
            self.skills[name].last_practiced = datetime.now(UTC)

    def get_active_skills(self) -> list[SkillProgress]:
        """Get skills with positive learning velocity below mastery threshold."""
        return [
            skill for skill in self.skills.values()
            if skill.learning_velocity > self.config.comp_learning_velocity_threshold
            and skill.mastery < self.config.comp_mastery_threshold
        ]


class CuriosityEngine:
    """Main curiosity engine integrating all components."""

    def __init__(self, config: CuriosityConfig):
        self.config = config
        self.novelty = NoveltyBuffer(config)
        self.world_model = WorldModelUncertainty(config)
        self.relational = RelationalGapTracker(config)
        self.competence = CompetenceTracker(config)

        self._tick = 0
        self._drive_history: deque[float] = deque(maxlen=1000)
        self._last_drive = config.drive_baseline

    def tick(
        self,
        system_state: dict[str, Any],
        world_model_data: dict[str, Any] | None = None,
        relational_data: dict[str, Any] | None = None,
        competence_data: dict[str, Any] | None = None,
    ) -> CuriosityDrive:
        """Main curiosity cycle tick."""
        self._tick += 1

        # 1. Decay novelty buffer
        self.novelty.decay_surprises(self._tick)

        # 2. Update world model uncertainty
        if world_model_data:
            self.world_model.update_uncertainty(
                world_model_data.get("latent_vectors", []),
                world_model_data.get("uncertainties", []),
                world_model_data.get("contexts", []),
            )

        # 3. Update relational gaps
        if relational_data:
            for agent_id, data in relational_data.items():
                self.relational.update_agent_model(
                    agent_id=agent_id,
                    trust_uncertainty=data.get("trust_uncertainty", 0.0),
                    intention_entropy=data.get("intention_entropy", 0.0),
                    importance=data.get("importance", 1.0),
                    last_interaction=data.get("last_interaction"),
                )

        # 4. Update competence
        if competence_data:
            for skill_name, data in competence_data.items():
                self.competence.update_skill(
                    name=skill_name,
                    mastery=data.get("mastery", 0.0),
                    learning_velocity=data.get("learning_velocity", 0.0),
                )

        # 5. Compute curiosity drive components
        components = self._compute_drive_components(system_state)

        # 6. Compute total drive with decay
        drive_value = self._compute_total_drive(components)

        # 7. Safety gate
        safety_open = self._check_safety_gate(system_state)

        drive = CuriosityDrive(
            value=drive_value if safety_open else 0.0,
            baseline=self.config.drive_baseline,
            components=components,
            timestamp=datetime.now(UTC),
            safety_gate_open=safety_open,
        )

        self._drive_history.append(drive_value)
        self._last_drive = drive_value

        return drive

    def _compute_drive_components(self, system_state: dict[str, Any]) -> dict[str, float]:
        """Compute individual drive components."""
        components = {}

        # Tonic baseline
        components["baseline"] = self.config.drive_baseline

        # Novelty/Surprise drive
        unresolved = self.novelty.get_unresolved()
        if unresolved:
            max_surprise = max(e.surprise_score for e in unresolved)
            avg_surprise = sum(e.surprise_score for e in unresolved) / len(unresolved)
            components["surprise"] = min(1.0, (max_surprise + avg_surprise) / 2.0)
        else:
            components["surprise"] = 0.0

        # Model uncertainty drive
        frontier = self.world_model.get_frontier()
        if frontier:
            avg_uncertainty = sum(f.uncertainty for f in frontier) / len(frontier)
            avg_info_gain = sum(f.info_gain_estimate for f in frontier) / len(frontier)
            components["model_uncertainty"] = min(1.0, (avg_uncertainty + avg_info_gain) / 2.0)
        else:
            components["model_uncertainty"] = 0.0

        # Relational gap drive
        gaps = self.relational.get_active_gaps()
        if gaps:
            total_epistemic = sum(g.epistemic_value for g in gaps)
            components["relational"] = min(1.0, total_epistemic / len(gaps))
        else:
            components["relational"] = 0.0

        # Competence progress drive
        skills = self.competence.get_active_skills()
        if skills:
            avg_progress = sum(s.epistemic_value for s in skills) / len(skills)
            components["competence"] = min(1.0, avg_progress)
        else:
            components["competence"] = 0.0

        # Homeostatic deficit (from system state)
        stress = system_state.get("stress_level", 0.0)
        coherence = system_state.get("coherence", 1.0)
        # Low coherence + moderate stress = exploration drive (but high stress = freeze)
        if stress < self.config.safety_stress_threshold:
            components["homeostatic"] = (1.0 - coherence) * (1.0 - stress)
        else:
            components["homeostatic"] = 0.0

        return components

    def _compute_total_drive(self, components: dict[str, float]) -> float:
        """Compute total curiosity drive with decay toward baseline."""
        # Weighted sum of components
        weights = {
            "baseline": 1.0,
            "surprise": 2.0,
            "model_uncertainty": 1.5,
            "relational": 2.5,  # High weight for Erika's relational focus
            "competence": 1.0,
            "homeostatic": 1.0,
        }

        weighted_sum = sum(components.get(k, 0) * w for k, w in weights.items())
        total_weight = sum(weights.values())
        raw_drive = weighted_sum / total_weight

        # Apply decay toward baseline (half-life)
        elapsed_hours = 1.0 / 3600.0  # Assuming 1 second per tick for decay calc
        # Actually, decay should be based on real time between ticks
        # For now, use a simple exponential decay toward baseline
        decay_factor = 0.5 ** (1.0 / (self.config.drive_decay_half_life_hours * 3600.0))
        drive = self.config.drive_baseline + (raw_drive - self.config.drive_baseline) * (1 - decay_factor)

        return max(0.0, min(self.config.drive_max, drive))

    def _check_safety_gate(self, system_state: dict[str, Any]) -> bool:
        """Check if safety conditions allow exploration."""
        stress = system_state.get("stress_level", 0.0)
        coherence = system_state.get("coherence", 1.0)

        if stress >= self.config.safety_stress_threshold:
            return False
        if coherence <= self.config.safety_coherence_threshold:
            return False

        # Need some safety margin
        stress_margin = self.config.safety_stress_threshold - stress
        coherence_margin = coherence - self.config.safety_coherence_threshold

        return stress_margin >= self.config.safety_min_margin and coherence_margin >= self.config.safety_min_margin

    def generate_exploration_goals(self, max_goals: int | None = None) -> list[ExplorationGoal]:
        """Generate exploration goals from all sources."""
        max_g = max_goals or self.config.goals_max_selected
        candidates = []

        # 1. Model uncertainty frontier
        for fs in self.world_model.get_frontier():
            if fs.reachable and fs.info_gain_estimate > self.config.wm_info_gain_threshold:
                candidates.append(ExplorationGoal(
                    id=str(uuid.uuid4())[:8],
                    goal_type=GoalType.EXPLORE_LATENT,
                    source=ExplorationSource.MODEL_UNCERTAINTY,
                    target=fs.id,
                    epistemic_value=fs.uncertainty * fs.info_gain_estimate,
                    description=f"Explore uncertain latent region {fs.id[:8]} (uncertainty={fs.uncertainty:.2f}, info_gain={fs.info_gain_estimate:.3f})",
                    parameters={
                        "latent_id": fs.id,
                        "plan_steps": fs.plan_steps,
                        "target_uncertainty": fs.uncertainty,
                    },
                ))

        # 2. Unresolved surprises
        for entry in self.novelty.get_unresolved():
            age_decay = entry.age_decay(self.config.novelty_decay_rate, self.config.novelty_max_age_hours)
            epistemic = entry.surprise_score * age_decay
            if epistemic > 0.1:
                candidates.append(ExplorationGoal(
                    id=str(uuid.uuid4())[:8],
                    goal_type=GoalType.RESOLVE_SURPRISE,
                    source=ExplorationSource.PREDICTION_ERROR,
                    target=entry.id,
                    epistemic_value=epistemic,
                    description=f"Resolve surprise {entry.id[:8]} (surprise={entry.surprise_score:.2f}, age={entry.age_hours():.1f}h)",
                    parameters={
                        "surprise_id": entry.id,
                        "context": entry.context,
                        "surprise_score": entry.surprise_score,
                    },
                ))

        # 3. Relational gaps
        for gap in self.relational.get_active_gaps():
            epistemic = gap.epistemic_value * self.config.rel_importance_weight
            candidates.append(ExplorationGoal(
                id=str(uuid.uuid4())[:8],
                goal_type=GoalType.INTERACT_AGENT,
                source=ExplorationSource.RELATIONAL_GAP,
                target=gap.agent_id,
                epistemic_value=epistemic,
                description=f"Resolve uncertainty about {gap.agent_id} (trust_unc={gap.trust_uncertainty:.2f}, intent_ent={gap.intention_entropy:.2f})",
                parameters={
                    "agent_id": gap.agent_id,
                    "preferred_action": gap.preferred_action,
                    "trust_uncertainty": gap.trust_uncertainty,
                    "intention_entropy": gap.intention_entropy,
                },
            ))

        # 4. Competence progress
        for skill in self.competence.get_active_skills():
            epistemic = skill.epistemic_value * self.config.comp_progress_weight
            candidates.append(ExplorationGoal(
                id=str(uuid.uuid4())[:8],
                goal_type=GoalType.PRACTICE_SKILL,
                source=ExplorationSource.COMPETENCE_PROGRESS,
                target=skill.name,
                epistemic_value=epistemic,
                description=f"Practice {skill.name} (mastery={skill.mastery:.2f}, velocity={skill.learning_velocity:.3f})",
                parameters={
                    "skill_name": skill.name,
                    "mastery": skill.mastery,
                    "learning_velocity": skill.learning_velocity,
                },
            ))

        # Select diverse top goals using UCB-like scoring
        return self._select_diverse_goals(candidates, max_g)

    def _select_diverse_goals(self, candidates: list[ExplorationGoal], n: int) -> list[ExplorationGoal]:
        """Select diverse goals using UCB with diversity bonus."""
        if not candidates:
            return []

        # Score = epistemic_value + UCB_exploration * sqrt(log(total) / count) + diversity_bonus
        # For simplicity, use epistemic_value with diversity penalty for same source
        source_counts: dict[ExplorationSource, int] = {}

        scored = []
        for c in candidates:
            source_count = source_counts.get(c.source, 0)
            diversity_bonus = self.config.goals_diversity_weight * (1.0 / (1.0 + source_count))
            ucb_bonus = self.config.goals_ucb_exploration * math.sqrt(math.log(len(candidates) + 1) / (source_count + 1))
            score = c.epistemic_value + diversity_bonus + ucb_bonus
            scored.append((score, c))
            source_counts[c.source] = source_count + 1

        scored.sort(key=lambda x: x[0], reverse=True)
        return [c for _, c in scored[:n]]

    def get_drive(self) -> CuriosityDrive:
        """Get current drive state (for external queries)."""
        return CuriosityDrive(
            value=self._last_drive,
            baseline=self.config.drive_baseline,
            components={},
            timestamp=datetime.now(UTC),
            safety_gate_open=self._last_drive > 0,
        )

    @property
    def tick_count(self) -> int:
        return self._tick