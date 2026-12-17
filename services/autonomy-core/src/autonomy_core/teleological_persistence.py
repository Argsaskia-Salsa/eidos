"""
Teleological Persistence — Cross-Session Continuity T3
Eidos Migration — Phase 3

Handles saving/restoring teleological layer state across sessions.
Integrates with future-letters, Hindsight, and Voice Identity.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autonomy_core.goal import AutonomousGoalGenerator, Goal, GoalPriority
from autonomy_core.goal_monitor import GoalPursuitMonitor
from autonomy_core.meaning import Meaning, MeaningGenerationEngine, MeaningType
from autonomy_core.motive import CouplingSignature, MotiveHierarchy

# ============================================================================
# DATA CLASSES
# ============================================================================


@dataclass
class TeleologicalSnapshot:
    """Complete snapshot of teleological layer state"""

    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    motive_hierarchy: dict = field(default_factory=dict)
    active_goals: list = field(default_factory=list)
    meaning_store: dict = field(default_factory=dict)
    system_state: dict | None = None

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp.isoformat(),
            "motive_hierarchy": self.motive_hierarchy,
            "active_goals": self.active_goals,
            "meaning_store": self.meaning_store,
            "system_state": self.system_state,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TeleologicalSnapshot":
        return cls(
            timestamp=datetime.fromisoformat(data["timestamp"]),
            motive_hierarchy=data.get("motive_hierarchy", {}),
            active_goals=data.get("active_goals", []),
            meaning_store=data.get("meaning_store", {}),
            system_state=data.get("system_state"),
        )


# ============================================================================
# SERIALIZATION FUNCTIONS
# ============================================================================


def serialize_motive_hierarchy(hierarchy: MotiveHierarchy) -> dict:
    """Serialize MotiveHierarchy to dictionary

    ``MotiveHierarchy.signatures`` is a ``dict[str, CouplingSignature]``;
    tolerate plain lists as well for duck-typed/test doubles.
    """
    signatures_data = []
    sigs = hierarchy.signatures
    if isinstance(sigs, dict):
        sigs = list(sigs.values())
    for sig in sigs:
        signatures_data.append(
            {
                "id": sig.id,
                "activation": sig.activation,
                "valence": sig.valence,
                "ethical_weight": sig.ethical_weight,
                "prers_profile": sig.prers_profile,
                "stress_triggers": sig.stress_triggers,
                "last_fired_hours_ago": sig.last_fired_hours_ago,
                "valence_trend": sig.valence_trend,
            }
        )

    return {
        "signatures": signatures_data,
        "previous_leading_id": hierarchy.previous_leading.id
        if hierarchy.previous_leading
        else None,
    }


def deserialize_motive_hierarchy(data: dict) -> MotiveHierarchy:
    """Deserialize dictionary to MotiveHierarchy"""
    # Use auto_load=False to prevent auto-loading default signatures
    hierarchy = MotiveHierarchy(auto_load=False)

    for sig_data in data.get("signatures", []):
        sig = CouplingSignature(
            id=sig_data["id"],
            activation=sig_data["activation"],
            valence=sig_data["valence"],
            ethical_weight=sig_data["ethical_weight"],
            prers_profile=sig_data.get("prers_profile", {}),
            stress_triggers=sig_data.get("stress_triggers", {}),
            last_fired_hours_ago=sig_data.get("last_fired_hours_ago", 0.0),
            valence_trend=sig_data.get("valence_trend", 0.0),
        )
        # signatures is dict[str, CouplingSignature] — key by id
        hierarchy.signatures[sig.id] = sig

    prev_id = data.get("previous_leading_id")
    if prev_id:
        sig = hierarchy.signatures.get(prev_id)
        if sig is not None:
            hierarchy.previous_leading = sig

    return hierarchy


def serialize_active_goals(goals: list[Goal]) -> list[dict]:
    """Serialize list of goals"""
    return [
        {
            "id": g.id,
            "description": g.description,
            "motive": g.motive,
            "priority": g.priority.name,
            "valence": g.valence,
            "prers_dimensions": g.prers_dimensions,
            "estimated_effort": g.estimated_effort,
            "success_criteria": g.success_criteria,
            "source": g.source,
            "timestamp": g.timestamp.isoformat()
            if hasattr(g, "timestamp") and g.timestamp
            else datetime.now(UTC).isoformat(),
        }
        for g in goals
    ]


def deserialize_active_goals(data: list[dict]) -> list[Goal]:
    """Deserialize list of goals"""
    goals = []
    for g_data in data:
        goal = Goal(
            id=g_data["id"],
            description=g_data["description"],
            motive=g_data["motive"],
            priority=GoalPriority[g_data["priority"]],
            valence=g_data["valence"],
            prers_dimensions=g_data.get("prers_dimensions", []),
            estimated_effort=g_data.get("estimated_effort", 0.5),
            success_criteria=g_data.get("success_criteria", ""),
            source=g_data.get("source", "unknown"),
        )
        if "timestamp" in g_data:
            goal.timestamp = datetime.fromisoformat(g_data["timestamp"])
        goals.append(goal)
    return goals


def serialize_meaning_store(engine: MeaningGenerationEngine) -> dict:
    """Serialize MeaningGenerationEngine state"""
    meanings_data = []
    for m in engine.meaning_store:
        meanings_data.append(
            {
                "id": m.id,
                "type": m.type.value,
                "description": m.description,
                "abstraction_level": m.abstraction_level,
                "supporting_episodes": m.supporting_episodes,
                "applicable_contexts": m.applicable_contexts,
                "confidence": m.confidence,
                "valence_impact": m.valence_impact,
                "prers_dimensions": m.prers_dimensions,
                "timestamp": m.timestamp.isoformat() if m.timestamp else datetime.now(UTC).isoformat(),
            }
        )

    generalized_data = []
    for m in engine.generalized_meanings:
        generalized_data.append(
            {
                "id": m.id,
                "type": m.type.value,
                "description": m.description,
                "abstraction_level": m.abstraction_level,
                "supporting_episodes": m.supporting_episodes,
                "applicable_contexts": m.applicable_contexts,
                "confidence": m.confidence,
                "valence_impact": m.valence_impact,
                "prers_dimensions": m.prers_dimensions,
                "timestamp": m.timestamp.isoformat() if m.timestamp else datetime.now(UTC).isoformat(),
            }
        )

    return {"meanings": meanings_data, "generalized": generalized_data}


def deserialize_meaning_store(data: dict) -> MeaningGenerationEngine:
    """Deserialize MeaningGenerationEngine state"""
    engine = MeaningGenerationEngine()

    for m_data in data.get("meanings", []):
        meaning = Meaning(
            id=m_data["id"],
            type=MeaningType(m_data["type"]),
            description=m_data["description"],
            abstraction_level=m_data["abstraction_level"],
            supporting_episodes=m_data.get("supporting_episodes", []),
            applicable_contexts=m_data.get("applicable_contexts", []),
            confidence=m_data.get("confidence", 0.5),
            valence_impact=m_data.get("valence_impact", {}),
            prers_dimensions=m_data.get("prers_dimensions", []),
            timestamp=datetime.fromisoformat(m_data["timestamp"])
            if "timestamp" in m_data
            else datetime.now(UTC),
        )
        engine.meaning_store.append(meaning)

    for m_data in data.get("generalized", []):
        meaning = Meaning(
            id=m_data["id"],
            type=MeaningType(m_data["type"]),
            description=m_data["description"],
            abstraction_level=m_data["abstraction_level"],
            supporting_episodes=m_data.get("supporting_episodes", []),
            applicable_contexts=m_data.get("applicable_contexts", []),
            confidence=m_data.get("confidence", 0.5),
            valence_impact=m_data.get("valence_impact", {}),
            prers_dimensions=m_data.get("prers_dimensions", []),
            timestamp=datetime.fromisoformat(m_data["timestamp"])
            if "timestamp" in m_data
            else datetime.now(UTC),
        )
        engine.generalized_meanings.append(meaning)

    return engine


# ============================================================================
# TELEOLOGICAL PERSISTENCE CLASS
# ============================================================================


class TeleologicalPersistence:
    """Handles saving/restoring teleological layer state across sessions"""

    def __init__(
        self,
        storage_path: Path | None = None,
        motive_hierarchy: MotiveHierarchy | None = None,
        goal_generator: Any | None = None,
        goal_monitor: GoalPursuitMonitor | None = None,
        meaning_engine: MeaningGenerationEngine | None = None,
        active_goals: list[Goal] | None = None,
        teleological_config: Any | None = None,
    ):
        from autonomy_core.teleological_config import TeleologicalConfig

        config = teleological_config or TeleologicalConfig()
        self.storage_path = storage_path or Path(config.TELEOLOGICAL_STORAGE_PATH).expanduser()
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)

        self.motive_hierarchy = motive_hierarchy or MotiveHierarchy(auto_load=False)
        self.goal_generator = goal_generator or AutonomousGoalGenerator()
        self.goal_monitor = goal_monitor or GoalPursuitMonitor()
        self.meaning_engine = meaning_engine or MeaningGenerationEngine()
        self.active_goals = active_goals or []

        # Load existing state if available
        self.load_snapshot()

    def save_snapshot(self) -> None:
        """Save current teleological state to storage"""
        snapshot = TeleologicalSnapshot(
            timestamp=datetime.now(UTC),
            motive_hierarchy=serialize_motive_hierarchy(self.motive_hierarchy),
            active_goals=serialize_active_goals(self.active_goals),
            meaning_store=serialize_meaning_store(self.meaning_engine),
            system_state=self._get_system_state(),
        )

        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(snapshot.to_dict(), indent=2))

        # Persist to Hindsight for cross-session semantic search
        self._persist_to_hindsight(snapshot)

    def _persist_to_hindsight(self, snapshot: TeleologicalSnapshot) -> dict | None:
        """Prepare teleological snapshot for Hindsight persistence.

        Hindsight integration is via the Hermes Agent tool system
        (``hindsight_retain``); this method builds the structured payload
        (content, tags, context) ready to pass to that tool, and also stashes
        it on the instance (``_hindsight_content`` / ``_hindsight_tags`` /
        ``_hindsight_context``).

        Returns:
            dict with keys ``content`` (str), ``tags`` (list[str]),
            ``context`` (str) — or None if preparation failed.
        """
        try:
            sigs = snapshot.motive_hierarchy.get("signatures", [])
            leading_id = sigs[0].get("id", "unknown") if sigs else "unknown"
            content_parts = [
                f"Teleological State Snapshot — {snapshot.timestamp.isoformat()}",
                f"Leading Motive: {leading_id}",
                f"Valence Gradients: {json.dumps({s['id']: s['valence'] for s in sigs})}",
                f"Active Goals: {len(snapshot.active_goals)}",
                f"Meaning Count: {len(snapshot.meaning_store.get('meanings', []))}",
            ]

            for goal in snapshot.active_goals:
                content_parts.append(
                    f"Goal: {goal.get('description', '')} (motive: {goal.get('motive', '')}, priority: {goal.get('priority', '')})"
                )

            # Store structured content for later tool-based persistence
            self._hindsight_content = "\n".join(content_parts)
            self._hindsight_tags = [
                "teleological",
                "snapshot",
                "cross_session",
                snapshot.timestamp.date().isoformat(),
            ]
            self._hindsight_context = "teleological_persistence"

            return {
                "content": self._hindsight_content,
                "tags": self._hindsight_tags,
                "context": self._hindsight_context,
            }
        except Exception:
            return None

    def load_snapshot(self) -> bool:
        """Load teleological state from storage"""
        if not self.storage_path.exists():
            return False

        try:
            data = json.loads(self.storage_path.read_text())
            snapshot = TeleologicalSnapshot.from_dict(data)

            self.motive_hierarchy = deserialize_motive_hierarchy(snapshot.motive_hierarchy)
            self.active_goals = deserialize_active_goals(snapshot.active_goals)
            self.meaning_engine = deserialize_meaning_store(snapshot.meaning_store)

            return True
        except Exception:
            return False

    def _get_system_state(self) -> dict:
        """Get current system state for snapshot"""
        formation_stats = {}
        try:
            from autonomy_core.coupling_monitor import CouplingMonitor

            monitor = CouplingMonitor()
            formation_stats = monitor.get_formation_rate()
        except Exception:
            pass

        valence_gradients = {}
        sigs = self.motive_hierarchy.signatures
        if isinstance(sigs, dict):
            sigs = list(sigs.values())
        for sig in sigs:
            valence_gradients[sig.id] = {
                "valence": sig.valence,
                "valence_trend": sig.valence_trend,
                "activation": sig.activation,
            }

        return {
            "formation_rate": formation_stats.get("rate_per_hour", 0.0),
            "idle_hours": formation_stats.get("idle_hours", 0.0),
            "valence_gradients": valence_gradients,
            "active_goal_count": len(self.active_goals),
            "meaning_count": len(self.meaning_engine.meaning_store) if self.meaning_engine else 0,
        }

    # ============================================================================
    # SESSION HANDOFF PROTOCOL
    # ============================================================================

    def end_of_session_save(self) -> None:
        """Save teleological state at end of session"""
        self.save_snapshot()

    def start_of_session_load(self) -> bool:
        """Load teleological state at start of session"""
        return self.load_snapshot()

    def log_continuity_metrics(
        self,
        previous_hierarchy: MotiveHierarchy | None = None,
        log_path: Path | None = None,
    ) -> None:
        """Log continuity metrics for session handoff analysis.

        Args:
            previous_hierarchy: Optional prior hierarchy for drift computation.
            log_path: JSONL destination; defaults to
                ``~/.hermes/logs/continuity_metrics.jsonl``.
        """
        if log_path is None:
            log_path = Path.home() / ".hermes" / "logs" / "continuity_metrics.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        cur_sigs = self.motive_hierarchy.signatures
        if isinstance(cur_sigs, dict):
            cur_sigs = list(cur_sigs.values())
        metrics = {
            "timestamp": datetime.now(UTC).isoformat(),
            "current_signatures": {
                s.id: {
                    "valence": s.valence,
                    "trend": s.valence_trend,
                    "activation": s.activation,
                }
                for s in cur_sigs
            },
            "leading_motive": self.motive_hierarchy.previous_leading.id
            if self.motive_hierarchy.previous_leading
            else None,
        }

        if previous_hierarchy:
            # Compute drift
            drift = {}
            prev_sigs = previous_hierarchy.signatures
            if isinstance(prev_sigs, dict):
                prev_sigs = list(prev_sigs.values())
            for sig in cur_sigs:
                prev = next((s for s in prev_sigs if s.id == sig.id), None)
                if prev:
                    drift[sig.id] = {
                        "valence_delta": sig.valence - prev.valence,
                        "trend_delta": sig.valence_trend - prev.valence_trend,
                        "activation_delta": sig.activation - prev.activation,
                    }
            metrics["drift"] = drift

        with open(log_path, "a") as f:
            f.write(json.dumps(metrics) + "\n")

    def write_future_letters_snapshot(self, notes_path: Path | None = None) -> None:
        """Write teleological snapshot to future-letters notes.md format"""
        if notes_path is None:
            notes_path = Path.home() / ".hermes" / "skills" / "future-letters" / "notes.md"

        notes_path.parent.mkdir(parents=True, exist_ok=True)

        # ``signatures`` is dict[str, CouplingSignature]; tolerate plain lists
        # for duck-typed/test doubles.
        sigs = self.motive_hierarchy.signatures
        sig_values = list(sigs.values()) if isinstance(sigs, dict) else list(sigs)

        leading_motive = sig_values[0].id if sig_values else "unknown"
        valence_gradients = {s.id: s.valence for s in sig_values}
        meaning_summary = {
            "total_meanings": len(self.meaning_engine.meaning_store),
            "strategic_insights": sum(
                1
                for m in self.meaning_engine.meaning_store
                if m.type == MeaningType.STRATEGIC_INSIGHT
            ),
            "failure_lessons": sum(
                1 for m in self.meaning_engine.meaning_store if m.type == MeaningType.FAILURE_LESSON
            ),
        }

        timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")

        content = f"""# Teleological State Snapshot — {timestamp}

## Motive Hierarchy
- Leading Motive: {leading_motive}
- Valence Gradients: {json.dumps(valence_gradients)}
- Previous Leading: {self.motive_hierarchy.previous_leading.id if self.motive_hierarchy.previous_leading else "none"}

## Active Goals ({len(self.active_goals)} total)
{json.dumps([{"id": g.id, "description": g.description, "motive": g.motive, "priority": g.priority.name, "source": g.source} for g in self.active_goals], indent=2)}

## Meaning Store Summary
- Total Meanings: {meaning_summary.get("total_meanings", 0)}
- Strategic Insights: {meaning_summary.get("strategic_insights", 0)}
- Failure Lessons: {meaning_summary.get("failure_lessons", 0)}

## Cross-Session Continuity
- Timestamp: {datetime.now(UTC).isoformat()}
- Schema Version: 1.0
"""

        existing = ""
        if notes_path.exists():
            existing = notes_path.read_text()

        notes_path.write_text(existing + "\n\n---\n\n" + content)


# ============================================================================
# FACTORY
# ============================================================================


def create_teleological_persistence(
    storage_path: Path | None = None,
    motive_hierarchy: MotiveHierarchy | None = None,
    goal_generator: Any | None = None,
    goal_monitor: GoalPursuitMonitor | None = None,
    meaning_engine: MeaningGenerationEngine | None = None,
    active_goals: list[Goal] | None = None,
    teleological_config: Any | None = None,
) -> TeleologicalPersistence:
    """Factory function"""
    return TeleologicalPersistence(
        storage_path=storage_path,
        motive_hierarchy=motive_hierarchy,
        goal_generator=goal_generator,
        goal_monitor=goal_monitor,
        meaning_engine=meaning_engine,
        active_goals=active_goals,
        teleological_config=teleological_config,
    )
