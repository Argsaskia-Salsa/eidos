"""
Dream Cycle v2 — Temporal Event Store Integration

Phase 6: Persist dream cycles to temporal event store for history, replay, and analysis.
"""

import asyncio
import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Optional

import httpx
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class TemporalStoreConfig:
    """Configuration for temporal event store integration."""
    base_url: str = "http://localhost:8769"
    timeout_seconds: float = 10.0
    batch_size: int = 100
    flush_interval_seconds: float = 5.0
    max_retries: int = 3
    retry_backoff: float = 1.0


@dataclass
class DreamEvent:
    """Dream cycle event for temporal storage."""
    event_id: str
    event_type: str  # "dream_cycle_start", "dream_cycle_complete", "nrem_phase", "rem_phase", "mice_crystallized", "phi_feedback"
    timestamp: datetime
    cycle_number: int
    payload: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)


class TemporalEventStoreClient:
    """Client for storing dream cycle events in temporal event store."""
    
    def __init__(self, config: TemporalStoreConfig = None):
        self.config = config or TemporalStoreConfig()
        self._client: Optional[httpx.AsyncClient] = None
        self._buffer: list[DreamEvent] = []
        self._flush_task: Optional[asyncio.Task] = None
        self._running = False
    
    async def start(self) -> None:
        """Start the client and background flush task."""
        self._client = httpx.AsyncClient(timeout=self.config.timeout_seconds)
        self._running = True
        self._flush_task = asyncio.create_task(self._periodic_flush())
        logger.info("TemporalEventStoreClient started")
    
    async def stop(self) -> None:
        """Stop the client and flush remaining events."""
        self._running = False
        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        await self._flush_buffer()
        if self._client:
            await self._client.aclose()
        logger.info("TemporalEventStoreClient stopped")
    
    async def record_event(self, event: DreamEvent) -> None:
        """Add event to buffer for batch writing."""
        self._buffer.append(event)
        if len(self._buffer) >= self.config.batch_size:
            await self._flush_buffer()
    
    async def _periodic_flush(self) -> None:
        """Periodically flush buffer."""
        while self._running:
            await asyncio.sleep(self.config.flush_interval_seconds)
            if self._buffer:
                await self._flush_buffer()
    
    async def _flush_buffer(self) -> None:
        """Flush buffer to temporal store."""
        if not self._buffer or not self._client:
            return
        
        events = self._buffer.copy()
        self._buffer.clear()
        
        # Convert to temporal store format
        records = []
        for event in events:
            records.append({
                "event_id": event.event_id,
                "event_type": event.event_type,
                "timestamp": event.timestamp.isoformat(),
                "cycle_number": event.cycle_number,
                "payload": event.payload,
                "metadata": event.metadata,
            })
        
        # Write to temporal store
        for attempt in range(self.config.max_retries):
            try:
                resp = await self._client.post(
                    f"{self.config.base_url}/events/batch",
                    json={"records": records},
                )
                resp.raise_for_status()
                logger.debug(f"Flushed {len(events)} dream events to temporal store")
                return
            except Exception as e:
                logger.warning(f"Temporal store write attempt {attempt + 1} failed: {e}")
                if attempt < self.config.max_retries - 1:
                    await asyncio.sleep(self.config.retry_backoff * (attempt + 1))
                else:
                    logger.error(f"Failed to flush {len(events)} events after {self.config.max_retries} attempts")
                    # Re-add to buffer for retry
                    self._buffer = events + self._buffer
    
    async def query_cycle_history(
        self,
        cycle_number: Optional[int] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        event_types: Optional[list[str]] = None,
        limit: int = 100,
    ) -> list[DreamEvent]:
        """Query dream cycle history."""
        if not self._client:
            return []
        
        params = {"limit": limit}
        if cycle_number is not None:
            params["cycle_number"] = cycle_number
        if start_time:
            params["start_time"] = start_time.isoformat()
        if end_time:
            params["end_time"] = end_time.isoformat()
        if event_types:
            params["event_types"] = ",".join(event_types)
        
        try:
            resp = await self._client.get(
                f"{self.config.base_url}/events/query",
                params=params,
            )
            resp.raise_for_status()
            data = resp.json()
            
            events = []
            for record in data.get("records", []):
                events.append(DreamEvent(
                    event_id=record["event_id"],
                    event_type=record["event_type"],
                    timestamp=datetime.fromisoformat(record["timestamp"]),
                    cycle_number=record["cycle_number"],
                    payload=record["payload"],
                    metadata=record.get("metadata", {}),
                ))
            return events
        except Exception as e:
            logger.error(f"Query failed: {e}")
            return []
    
    async def get_cycle_summary(self, cycle_number: int) -> Optional[dict]:
        """Get complete summary of a dream cycle."""
        events = await self.query_cycle_history(cycle_number=cycle_number, limit=1000)
        
        if not events:
            return None
        
        summary = {
            "cycle_number": cycle_number,
            "events": [],
            "nrem_phase": None,
            "rem_phase": None,
            "phi_result": None,
            "mice_explored": 0,
            "concepts_crystallized": 0,
            "feedback_applied": [],
        }
        
        for event in events:
            summary["events"].append({
                "type": event.event_type,
                "timestamp": event.timestamp.isoformat(),
                "payload": event.payload,
            })
            
            if event.event_type == "nrem_phase":
                summary["nrem_phase"] = event.payload
            elif event.event_type == "rem_phase":
                summary["rem_phase"] = event.payload
            elif event.event_type == "phi_result":
                summary["phi_result"] = event.payload
            elif event.event_type == "mice_crystallized":
                summary["mice_explored"] = event.payload.get("mice_explored", 0)
                summary["concepts_crystallized"] = event.payload.get("concepts_crystallized", 0)
            elif event.event_type == "phi_feedback":
                summary["feedback_applied"].append(event.payload)
        
        return summary
    
    async def get_phi_trend(self, cycles: int = 10) -> list[dict]:
        """Get Φ trend over recent cycles."""
        events = await self.query_cycle_history(
            event_types=["phi_result", "nrem_phase"],
            limit=cycles * 2,
        )
        
        trends = []
        for event in events:
            if event.event_type in ("phi_result", "nrem_phase") and "phi" in event.payload:
                trends.append({
                    "cycle_number": event.cycle_number,
                    "phi": event.payload["phi"],
                    "timestamp": event.timestamp.isoformat(),
                })
        
        # Sort by cycle number
        trends.sort(key=lambda x: x["cycle_number"])
        return trends[-cycles:]


class DreamCycleTemporalIntegration:
    """Integrates DreamCycle with temporal event store."""
    
    def __init__(
        self,
        dream_cycle,  # DreamCycle instance
        temporal_client: TemporalEventStoreClient,
    ):
        self.dream_cycle = dream_cycle
        self.temporal_client = temporal_client
        self._cycle_counter = 0
    
    async def run_dream_cycle_with_temporal(self) -> Any:
        """Run dream cycle with full temporal event logging."""
        self._cycle_counter += 1
        cycle_number = self._cycle_counter
        
        # Record start
        await self.temporal_client.record_event(DreamEvent(
            event_id=str(uuid.uuid4()),
            event_type="dream_cycle_start",
            timestamp=datetime.now(UTC),
            cycle_number=cycle_number,
            payload={"config": str(self.dream_cycle.config)},
        ))
        
        # Run NREM phase with logging
        nrem_result = await self.dream_cycle._run_nrem_phase()
        
        if nrem_result.phi_result:
            await self.temporal_client.record_event(DreamEvent(
                event_id=str(uuid.uuid4()),
                event_type="phi_result",
                timestamp=datetime.now(UTC),
                cycle_number=cycle_number,
                payload={
                    "phi": nrem_result.phi_result.phi,
                    "mice_count": len(nrem_result.phi_result.mice),
                    "computation_time_ms": nrem_result.phi_result.computation_time_ms,
                },
            ))
        
        await self.temporal_client.record_event(DreamEvent(
            event_id=str(uuid.uuid4()),
            event_type="nrem_phase",
            timestamp=datetime.now(UTC),
            cycle_number=cycle_number,
            payload={
                "phi": nrem_result.phi_result.phi if nrem_result.phi_result else 0,
                "duration_ms": nrem_result.duration_ms,
                "success": nrem_result.success,
            },
        ))
        
        # Run REM phase with logging
        rem_result = await self.dream_cycle._run_rem_phase(nrem_result)
        
        await self.temporal_client.record_event(DreamEvent(
            event_id=str(uuid.uuid4()),
            event_type="rem_phase",
            timestamp=datetime.now(UTC),
            cycle_number=cycle_number,
            payload={
                "mice_explored": rem_result.mice_explored,
                "concepts_crystallized": rem_result.concepts_crystallized,
                "duration_ms": rem_result.duration_ms,
                "success": rem_result.success,
            },
        ))
        
        if rem_result.concepts_crystallized > 0:
            await self.temporal_client.record_event(DreamEvent(
                event_id=str(uuid.uuid4()),
                event_type="mice_crystallized",
                timestamp=datetime.now(UTC),
                cycle_number=cycle_number,
                payload={
                    "mice_explored": rem_result.mice_explored,
                    "concepts_crystallized": rem_result.concepts_crystallized,
                },
            ))
        
        # Apply phi feedback with logging
        if nrem_result.phi_result:
            await self.dream_cycle._apply_phi_feedback(nrem_result.phi_result, rem_result.mice_explored)
            
            # Get feedback details from state vector
            feedback_details = {}
            if hasattr(self.dream_cycle, '_last_state_vector') and self.dream_cycle._last_state_vector:
                sv = self.dream_cycle._last_state_vector
                if hasattr(sv, 'phi_history') and sv.phi_history:
                    feedback_details = sv.phi_history[-1] if sv.phi_history else {}
            
            await self.temporal_client.record_event(DreamEvent(
                event_id=str(uuid.uuid4()),
                event_type="phi_feedback",
                timestamp=datetime.now(UTC),
                cycle_number=cycle_number,
                payload=feedback_details,
            ))
        
        # Complete the rest of the dream cycle
        logs = await self.dream_cycle._collect_logs()
        hypotheses = await self.dream_cycle._recall_hypotheses()
        
        context = {
            "evolution_vector": self.dream_cycle.soul_manager.get_evolution_vector(),
            "identity_anchors": self.dream_cycle.soul_manager.get_identity_anchors(),
            "recent_logs": logs,
            "hypotheses": hypotheses,
            "stress_level": self.dream_cycle._calculate_stress_level(logs),
            "phi_result": nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
        }
        
        synthesis = await self.dream_cycle.bicameral.run_deliberation(context)
        
        self.dream_cycle.soul_manager.save(synthesis.evolution_updates)
        
        identity_md = await self.dream_cycle._generate_identity_md(synthesis, context)
        
        await self.dream_cycle._compact_future_letters()
        await self.dream_cycle._retain_dream_results(synthesis, identity_md, nrem_result, rem_result)
        
        # Record completion
        from identity.dream import DreamResult
        result = DreamResult(
            logs_processed=len(logs),
            patterns_found=self.dream_cycle._count_patterns(logs),
            hypotheses_generated=len(hypotheses),
            soul_patches=synthesis.evolution_updates,
            identity_md=identity_md,
            synthesis=synthesis,
            phi_result=nrem_result.phi_result if hasattr(nrem_result, 'phi_result') else None,
            mice_explored=rem_result.mice_explored,
            concepts_crystallized=rem_result.concepts_crystallized,
        )
        
        await self.temporal_client.record_event(DreamEvent(
            event_id=str(uuid.uuid4()),
            event_type="dream_cycle_complete",
            timestamp=datetime.now(UTC),
            cycle_number=cycle_number,
            payload={
                "logs_processed": result.logs_processed,
                "patterns_found": result.patterns_found,
                "hypotheses_generated": result.hypotheses_generated,
                "mice_explored": result.mice_explored,
                "concepts_crystallized": result.concepts_crystallized,
            },
        ))
        
        return result


async def create_temporal_integration(dream_cycle, config: TemporalStoreConfig = None) -> tuple:
    """Create and start temporal integration."""
    temporal_client = TemporalEventStoreClient(config)
    await temporal_client.start()
    
    integration = DreamCycleTemporalIntegration(dream_cycle, temporal_client)
    
    return integration, temporal_client


if __name__ == "__main__":
    async def test():
        config = TemporalStoreConfig()
        client = TemporalEventStoreClient(config)
        
        # Test event creation
        event = DreamEvent(
            event_id=str(uuid.uuid4()),
            event_type="test",
            timestamp=datetime.now(UTC),
            cycle_number=1,
            payload={"test": "data"},
        )
        
        print(f"DreamEvent: {event.event_type} cycle={event.cycle_number}")
        print("TemporalEventStoreClient created successfully")
    
    asyncio.run(test())