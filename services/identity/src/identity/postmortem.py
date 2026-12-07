"""Postmortem Engine — Aviation-style blameless postmortems for dream cycle."""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Optional
from typing import List, Dict

logger = logging.getLogger(__name__)


class EventType(Enum):
    INCIDENT = "incident"           # System failure, error, breach
    NEAR_MISS = "near_miss"         # Almost failed, caught in time
    ANOMALY = "anomaly"             # Unexpected behavior, no harm yet
    SUCCESS = "success"             # Notable success, worth learning from


class EventSeverity(Enum):
    CRITICAL = 4
    HIGH = 3
    MEDIUM = 2
    LOW = 1

    def __ge__(self, other):
        if isinstance(other, EventSeverity):
            return self.value >= other.value
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, EventSeverity):
            return self.value > other.value
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, EventSeverity):
            return self.value <= other.value
        return NotImplemented

    def __lt__(self, other):
        if isinstance(other, EventSeverity):
            return self.value < other.value
        return NotImplemented


@dataclass
class Event:
    """Classified event for postmortem analysis."""
    event_id: str
    event_type: EventType
    severity: EventSeverity
    timestamp: datetime
    description: str
    source: str  # which component/voice detected it
    affected_voices: List[str]
    coupling_types: List[str]
    metrics: Dict[str, float] = field(default_factory=dict)
    context: Dict[str, Any] = field(default_factory=dict)
    raw_logs: List[str] = field(default_factory=list)


@dataclass
class VoicePostmortem:
    """Blameless postmortem from a single voice perspective."""
    voice: str
    event_id: str
    timestamp: datetime
    # Blameless analysis structure
    what_happened: str
    what_was_expected: str
    what_actually_happened: str
    root_cause: str
    contributing_factors: List[str] = field(default_factory=list)
    # Systemic factors (not voice-specific)
    systemic_factors: List[str] = field(default_factory=list)
    # Lessons learned
    lessons_learned: List[str] = field(default_factory=list)
    # Procedural changes this voice recommends
    procedural_changes: List[Dict[str, Any]] = field(default_factory=list)
    # Confidence in analysis (0-1)
    confidence: float = 0.7


@dataclass
class CrossVoiceSynthesis:
    """Cross-voice synthesis by Coordinator (Mayumi)."""
    event_id: str
    timestamp: datetime
    coordinator: str = "mayumi"
    # Cross-voice patterns
    cross_voice_patterns: List[str] = field(default_factory=list)
    # Systemic root causes (not voice-specific)
    systemic_root_causes: List[str] = field(default_factory=list)
    # Procedural updates needed
    procedural_updates: List[Dict[str, Any]] = field(default_factory=list)
    # Skills/prompts/configs to update
    skills_to_update: List[str] = field(default_factory=list)
    prompts_to_update: List[str] = field(default_factory=list)
    configs_to_update: List[str] = field(default_factory=list)
    # Confidence
    confidence: float = 0.8


@dataclass
class PostmortemRecord:
    """Complete postmortem record for persistence."""
    event: Event
    voice_postmortems: Dict[str, VoicePostmortem]
    cross_voice_synthesis: CrossVoiceSynthesis
    timestamp: datetime
    # Artifacts produced
    artifacts: Dict[str, str] = field(default_factory=dict)
    # Hindsight record IDs
    hindsight_ids: List[str] = field(default_factory=list)
    # Wiki pages created
    wiki_pages: List[str] = field(default_factory=list)
    # Future letters created
    future_letter_ids: List[str] = field(default_factory=list)
    # SOUL.md deltas applied
    soul_deltas: Dict[str, float] = field(default_factory=dict)
    # Procedural updates applied
    procedural_updates_applied: List[str] = field(default_factory=list)


class EventClassifier:
    """Classifies events from logs and system state."""

    def __init__(self):
        # Keywords for event type classification
        self.incident_keywords = [
            "error", "failure", "crash", "exception", "timeout", "breach",
            "corruption", "loss", "deadlock", "overflow", "exhaustion"
        ]
        self.near_miss_keywords = [
            "near miss", "almost", "caught", "recovered", "retry succeeded",
            "fallback", "circuit breaker", "timeout averted", "degraded"
        ]
        self.anomaly_keywords = [
            "anomaly", "unexpected", "unusual", "deviation", "drift",
            "spike", "drop", "unexpected behavior", "strange", "odd"
        ]
        self.success_keywords = [
            "success", "achieved", "breakthrough", "completed", "resolved",
            "optimized", "improved", "breakthrough", "validated"
        ]

    def classify(self, event_id: str, description: str, source: str,
                 affected_voices: List[str], coupling_types: List[str],
                 metrics: Dict[str, float], context: Dict[str, Any],
                 raw_logs: List[str]) -> Event:
        """Classify event based on description and context."""
        desc_lower = description.lower()
        combined_text = (description + " " + " ".join(raw_logs)).lower()

        # Determine event type
        event_type = EventType.ANOMALY  # default
        severity = EventSeverity.MEDIUM

        # Check for incident indicators
        for kw in self.incident_keywords:
            if kw in combined_text:
                event_type = EventType.INCIDENT
                severity = EventSeverity.HIGH
                break

        # Check for near miss
        if event_type == EventType.ANOMALY:
            for kw in self.near_miss_keywords:
                if kw in combined_text:
                    event_type = EventType.NEAR_MISS
                    severity = EventSeverity.HIGH
                    break

        # Check for success
        if event_type == EventType.ANOMALY:
            for kw in self.success_keywords:
                if kw in combined_text:
                    event_type = EventType.SUCCESS
                    severity = EventSeverity.LOW
                    break

        # Adjust severity based on metrics
        if metrics.get("stress_level", 0) > 0.7:
            severity = EventSeverity.CRITICAL
        elif metrics.get("stress_level", 0) > 0.5:
            severity = max(severity, EventSeverity.HIGH)

        return Event(
            event_id=event_id,
            event_type=event_type,
            severity=severity,
            timestamp=datetime.now(UTC),
            description=description,
            source=source,
            affected_voices=affected_voices,
            coupling_types=coupling_types,
            metrics=metrics,
            context=context,
            raw_logs=raw_logs
        )


class PostmortemEngine:
    """Aviation-style blameless postmortem engine for dream cycle."""

    def __init__(self, hindsight_client, future_letters_client, wiki_client):
        self.classifier = EventClassifier()
        self.hindsight = hindsight_client
        self.future_letters = future_letters_client
        self.wiki = wiki_client

    async def run_postmortems(self, events: List[Event]) -> List[PostmortemRecord]:
        """Run postmortems for all classified events."""
        records = []

        for event in events:
            logger.info(f"Running postmortem for event {event.event_id} ({event.event_type.value})")

            # Phase 1: Voice-level postmortems (parallel)
            voice_postmortems = await self._run_voice_postmortems(
                event, affected_voices=[v for v in event.affected_voices]
            )

            # Phase 2: Cross-voice synthesis (Coordinator/Mayumi)
            cross_voice_synthesis = await self._run_cross_voice_synthesis(
                event, voice_postmortems
            )

            # Phase 3: Persist artifacts
            record = await self._persist_postmortem(
                event, voice_postmortems, cross_voice_synthesis
            )

            records.append(record)

        return records

    async def _run_voice_postmortems(self, event: Event,
                                      affected_voices: List[str]) -> Dict[str, VoicePostmortem]:
        """Run blameless postmortems for each affected voice (parallel)."""
        # In practice, this would call each voice's LLM with a blameless prompt
        # For now, we generate structured postmortems based on event data

        postmortems = {}

        for voice_name in affected_voices:
            # This is where each voice's LLM would be called with a blameless prompt
            # For now, we generate a structured postmortem based on the event
            postmortem = self._generate_voice_postmortem(voice_name, event)
            postmortems[voice_name] = postmortem

        return postmortems

    def _generate_voice_postmortem(self, voice_name: str, event: Event) -> VoicePostmortem:
        """Generate a blameless postmortem from a voice's perspective."""
        # This would be replaced by actual LLM call per voice
        # For now, generate structured analysis based on event data

        return VoicePostmortem(
            voice=voice_name,
            event_id=event.event_id,
            timestamp=datetime.now(UTC),
            what_happened=event.description,
            what_was_expected="System should maintain stability and safety",
            what_actually_happened=event.description,
            root_cause="Under analysis - to be determined by voice-specific analysis",
            contributing_factors=[
                "System complexity",
                "Coupling density",
                "Resource constraints"
            ],
            systemic_factors=[
                "Coupling density",
                "Resource constraints",
                "Temporal pressure"
            ],
            lessons_learned=[
                "Need better early detection",
                "Need more robust coupling monitoring"
            ],
            procedural_changes=[
                {
                    "type": "monitoring",
                    "description": "Add earlier detection for this event type",
                    "priority": "high"
                }
            ],
            confidence=0.7
        )

    async def _run_cross_voice_synthesis(self, event: Event,
                                          voice_postmortems: Dict[str, VoicePostmortem]) -> CrossVoiceSynthesis:
        """Synthesize cross-voice patterns (Coordinator/Mayumi)."""
        # Aggregate lessons across voices
        all_lessons = []
        all_factors = []
        all_procedural = []

        for vm in voice_postmortems.values():
            all_lessons.extend(vm.lessons_learned)
            all_factors.extend(vm.contributing_factors)
            all_factors.extend(vm.systemic_factors)
            all_procedural.extend(vm.procedural_changes)

        # Deduplicate
        unique_lessons = list(dict.fromkeys(all_lessons))
        unique_factors = list(dict.fromkeys(all_factors))

        return CrossVoiceSynthesis(
            event_id=event.event_id,
            timestamp=datetime.now(UTC),
            cross_voice_patterns=unique_factors[:10],
            systemic_root_causes=unique_factors[:5],
            procedural_updates=all_procedural[:5],
            skills_to_update=[],
            prompts_to_update=[],
            configs_to_update=[],
            confidence=0.8
        )

    async def _persist_postmortem(self, event: Event,
                                   voice_postmortems: Dict[str, VoicePostmortem],
                                   synthesis: CrossVoiceSynthesis) -> PostmortemRecord:
        """Persist postmortem artifacts to all storage systems."""
        record = PostmortemRecord(
            event=event,
            voice_postmortems=voice_postmortems,
            cross_voice_synthesis=synthesis,
            timestamp=datetime.now(UTC)
        )

        # 1. Persist to Hindsight
        try:
            content = self._format_for_hindsight(event, synthesis)
            result = await self.hindsight.retain({
                "items": [
                    {
                        "content": content,
                        "context": "postmortem",
                        "document_id": f"postmortem_{event.event_id}",
                    }
                ],
                "async": False
            })
            if result and "items_count" in result:
                record.hindsight_ids.append(event.event_id)
                logger.info(f"Persisted postmortem {event.event_id} to hindsight")
            else:
                logger.warning(f"Hindsight retain returned unexpected result: {result}")
        except Exception as e:
            logger.warning(f"Failed to persist to hindsight: {type(e).__name__}: {e}")

        # 2. Persist to Wiki (lessons learned)
        try:
            wiki_content = self._format_for_wiki(event, synthesis)
            await self.wiki.create_page(
                title=f"postmortem_{event.event_id}",
                content=wiki_content,
                tags=["postmortem", event.event_type.value, "lessons"]
            )
            record.wiki_pages.append(f"postmortem_{event.event_id}")
        except Exception as e:
            logger.warning(f"Failed to persist to wiki: {e}")

        # 3. Create Future Letter for future self
        try:
            letter_content = self._format_for_future_letter(event, synthesis)
            await self.future_letters.add({
                "content": letter_content,
                "tags": ["postmortem", "lessons", event.event_type.value],
                "priority": 0.8
            })
            record.future_letter_ids.append(event.event_id)
        except Exception as e:
            logger.warning(f"Failed to create future letter: {e}")

        # 4. Apply procedural updates to SOUL.md (evolution deltas)
        try:
            for update in synthesis.procedural_updates:
                # Apply to SOUL.md via evolution_vector
                pass
        except Exception as e:
            logger.warning(f"Failed to apply procedural updates: {e}")

        return record

    def _format_for_hindsight(self, event: Event, synthesis: CrossVoiceSynthesis) -> str:
        import json
        content = {
            "type": "postmortem",
            "event_id": event.event_id,
            "event_type": event.event_type.value,
            "severity": event.severity.value,
            "description": event.description,
            "root_causes": synthesis.systemic_root_causes,
            "lessons": synthesis.cross_voice_patterns,
            "procedural_updates": synthesis.procedural_updates,
            "timestamp": datetime.now(UTC).isoformat()
        }
        return json.dumps(content, ensure_ascii=False)

    def _format_for_wiki(self, event: Event, synthesis: CrossVoiceSynthesis) -> str:
        lines = [
            f"# Postmortem: {event.event_id}",
            f"**Event Type:** {event.event_type.value}",
            f"**Severity:** {event.severity.value}",
            f"**Timestamp:** {datetime.now(UTC).isoformat()}",
            "",
            "## Description",
            event.description,
            "",
            "## Systemic Root Causes",
        ]
        for cause in synthesis.systemic_root_causes:
            lines.append(f"- {cause}")
        lines.extend([
            "",
            "## Cross-Voice Patterns",
        ])
        for pattern in synthesis.cross_voice_patterns:
            lines.append(f"- {pattern}")
        lines.extend([
            "",
            "## Lessons Learned",
        ])
        for lesson in synthesis.cross_voice_patterns:
            lines.append(f"- {lesson}")
        lines.extend([
            "",
            "## Procedural Updates",
        ])
        for update in synthesis.procedural_updates:
            lines.append(f"- {update.get('description', update)}")
        return "\n".join(lines)

    def _format_for_future_letter(self, event: Event, synthesis: CrossVoiceSynthesis) -> str:
        return f"""## Postmortem Lesson - {event.event_id}

**Event:** {event.description}
**Type:** {event.event_type.value} ({event.severity.value})

**Key Lessons:**
{chr(10).join(f"- {l}" for l in synthesis.cross_voice_patterns)}

**Procedural Updates to Apply:**
{chr(10).join(f"- {u.get('description', u)}" for u in synthesis.procedural_updates)}

**Systemic Root Causes:**
{chr(10).join(f"- {c}" for c in synthesis.systemic_root_causes)}

*Auto-generated from postmortem {event.event_id} on {datetime.now(UTC).strftime('%Y-%m-%d %H:%M')}*
"""


async def create_postmortem_engine(hindsight_client, future_letters_client, wiki_client) -> PostmortemEngine:
    """Factory to create PostmortemEngine with dependencies."""
    return PostmortemEngine(hindsight_client, future_letters_client, wiki_client)