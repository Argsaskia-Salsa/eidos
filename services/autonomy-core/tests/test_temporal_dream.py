"""
Tests for Temporal Dream Integration.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, UTC

from autonomy_core.temporal_dream import (
    TemporalStoreConfig,
    DreamEvent,
    TemporalEventStoreClient,
    DreamCycleTemporalIntegration,
)


class TestTemporalStoreConfig:
    """Tests for TemporalStoreConfig."""
    
    def test_default_config(self):
        """Test default configuration values."""
        config = TemporalStoreConfig()
        assert config.base_url == "http://localhost:8769"
        assert config.timeout_seconds == 10.0
        assert config.batch_size == 100
        assert config.flush_interval_seconds == 5.0
        assert config.max_retries == 3
        assert config.retry_backoff == 1.0


class TestDreamEvent:
    """Tests for DreamEvent."""
    
    def test_event_creation(self):
        """Test creating a dream event."""
        event = DreamEvent(
            event_id="test-123",
            event_type="nrem_phase",
            timestamp=datetime.now(UTC),
            cycle_number=1,
            payload={"phi": 0.5},
            metadata={"source": "test"},
        )
        assert event.event_id == "test-123"
        assert event.event_type == "nrem_phase"
        assert event.cycle_number == 1
        assert event.payload["phi"] == 0.5
        assert event.metadata["source"] == "test"


class TestTemporalEventStoreClient:
    """Tests for TemporalEventStoreClient."""
    
    @pytest.fixture
    def config(self):
        return TemporalStoreConfig(
            base_url="http://localhost:8769",
            batch_size=2,
            flush_interval_seconds=1.0,
        )
    
    @pytest.fixture
    def client(self, config):
        return TemporalEventStoreClient(config)
    
    @pytest.mark.asyncio
    async def test_start_stop(self, client):
        """Test starting and stopping client."""
        await client.start()
        assert client._running is True
        assert client._client is not None
        
        await client.stop()
        assert client._running is False
    
    @pytest.mark.asyncio
    async def test_record_event_buffers(self, client):
        """Test events are buffered and flush on batch size."""
        await client.start()
        
        # Mock the HTTP client to avoid actual network calls
        client._client = AsyncMock()
        client._client.post = AsyncMock()
        
        event1 = DreamEvent(
            event_id="1", event_type="test", timestamp=datetime.now(UTC),
            cycle_number=1, payload={}
        )
        event2 = DreamEvent(
            event_id="2", event_type="test", timestamp=datetime.now(UTC),
            cycle_number=1, payload={}
        )
        
        await client.record_event(event1)
        assert len(client._buffer) == 1
        
        await client.record_event(event2)
        # Should trigger flush at batch_size=2
        assert len(client._buffer) == 0
        
        await client.stop()
    
    @pytest.mark.asyncio
    async def test_record_event_no_auto_flush(self, client):
        """Test events buffer until batch size."""
        await client.start()
        
        event = DreamEvent(
            event_id="1", event_type="test", timestamp=datetime.now(UTC),
            cycle_number=1, payload={}
        )
        
        await client.record_event(event)
        assert len(client._buffer) == 1
        
        await client.stop()
    
    @pytest.mark.asyncio
    async def test_flush_buffer_empty(self, client):
        """Test flushing empty buffer does nothing."""
        await client.start()
        await client._flush_buffer()  # Should not error
        await client.stop()


class TestDreamCycleTemporalIntegration:
    """Tests for DreamCycleTemporalIntegration."""
    
    @pytest.fixture
    def mock_dream_cycle(self):
        """Create a mock DreamCycle."""
        dream = MagicMock()
        dream.config = MagicMock()
        dream.soul_manager = MagicMock()
        dream.bicameral = MagicMock()
        dream._cycle_counter = 0
        
        # Mock NREM phase result
        nrem_result = MagicMock()
        nrem_result.phi_result = MagicMock()
        nrem_result.phi_result.phi = 0.5
        nrem_result.phi_result.mice = []
        nrem_result.phi_result.computation_time_ms = 5.0
        nrem_result.duration_ms = 10.0
        nrem_result.success = True
        
        # Mock REM phase result
        rem_result = MagicMock()
        rem_result.mice_explored = 0
        rem_result.concepts_crystallized = 0
        rem_result.duration_ms = 5.0
        rem_result.success = True
        
        dream._run_nrem_phase = AsyncMock(return_value=nrem_result)
        dream._run_rem_phase = AsyncMock(return_value=rem_result)
        dream._apply_phi_feedback = AsyncMock()
        dream._collect_logs = AsyncMock(return_value=[])
        dream._recall_hypotheses = AsyncMock(return_value=[])
        dream._calculate_stress_level = MagicMock(return_value=0.0)
        dream.bicameral.run_deliberation = AsyncMock(return_value=MagicMock(evolution_updates={}))
        dream._generate_identity_md = AsyncMock(return_value="# Identity")
        dream._compact_future_letters = AsyncMock()
        dream._retain_dream_results = AsyncMock()
        
        return dream
    
    @pytest.mark.asyncio
    async def test_integration_creation(self, mock_dream_cycle):
        """Test creating integration."""
        config = TemporalStoreConfig()
        client = TemporalEventStoreClient(config)
        
        integration = DreamCycleTemporalIntegration(mock_dream_cycle, client)
        
        assert integration.dream_cycle == mock_dream_cycle
        assert integration.temporal_client == client
        assert integration._cycle_counter == 0
    
    @pytest.mark.asyncio
    async def test_run_dream_cycle_with_temporal(self, mock_dream_cycle):
        """Test running dream cycle with temporal logging."""
        config = TemporalStoreConfig()
        client = TemporalEventStoreClient(config)
        
        integration = DreamCycleTemporalIntegration(mock_dream_cycle, client)
        
        # Mock the temporal client's record_event
        client.record_event = AsyncMock()
        
        result = await integration.run_dream_cycle_with_temporal()
        
        # Verify cycle counter incremented
        assert integration._cycle_counter == 1
        
        # Verify events were recorded
        assert client.record_event.call_count >= 4  # start, nrem, rem, complete at minimum
        
        # Verify result structure
        assert result is not None
        assert hasattr(result, 'mice_explored')


if __name__ == "__main__":
    pytest.main([__file__, "-v"])