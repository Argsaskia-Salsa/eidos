#!/usr/bin/env python3
"""
Tests for Time Service.
"""

import asyncio
import pytest
from pathlib import Path
import sys

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src" / "time_service"))

from time_service import TimeService, TimeConfig, TimeState


@pytest.fixture
def temp_state_file(tmp_path):
    return tmp_path / "test_time_state.json"


@pytest.fixture
def config(temp_state_file):
    return TimeConfig(
        state_file=temp_state_file,
        ntp_servers=["time.google.com", "time.cloudflare.com"],
    )


@pytest.fixture
def service(config):
    return TimeService(config)


class TestTimeState:
    """Test TimeState dataclass."""

    def test_to_dict(self):
        state = TimeState(
            current_time_iso="2026-12-12T12:00:00+00:00",
            timezone="EET",
            source="ntp",
            last_ntp_sync="2026-12-12T11:00:00+00:00",
            last_update="2026-12-12T12:00:00+00:00",
            ntp_offset_ms=15.5,
        )
        d = state.to_dict()
        assert d["current_time_iso"] == "2026-12-12T12:00:00+00:00"
        assert d["timezone"] == "EET"
        assert d["source"] == "ntp"
        assert d["ntp_offset_ms"] == 15.5

    def test_from_dict(self):
        data = {
            "current_time_iso": "2026-12-12T12:00:00+00:00",
            "timezone": "UTC",
            "source": "system",
            "ntp_offset_ms": 0.0,
        }
        state = TimeState.from_dict(data)
        assert state.timezone == "UTC"
        assert state.source == "system"

    def test_current_time_property(self):
        state = TimeState(
            current_time_iso="2026-12-12T12:00:00+00:00",
            timezone="EET",
            source="ntp",
        )
        dt = state.current_time
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 12


class TestTimeConfig:
    """Test TimeConfig dataclass."""

    def test_defaults(self):
        config = TimeConfig()
        assert config.ntp_servers == ["pool.ntp.org", "time.google.com", "time.cloudflare.com"]
        assert config.ntp_timeout == 5.0
        assert config.update_interval_seconds == 60
        assert config.timezone == "EET"


class TestTimeService:
    """Test TimeService class."""

    def test_initialization(self, service):
        assert service._state is not None
        assert service.config is not None
        assert not service._running

    def test_now_before_sync(self, service):
        """Time should be available even before NTP sync (system time fallback)."""
        now = service.now()
        assert now is not None

    def test_now_iso(self, service):
        iso = service.now_iso()
        assert "T" in iso
        assert "+" in iso or "Z" in iso

    def test_get_formatted_time(self, service):
        formatted = service.get_formatted_time()
        assert isinstance(formatted, str)
        assert len(formatted) > 0

    def test_get_state(self, service):
        state = service.get_state()
        assert "current_time_iso" in state
        assert "timezone" in state
        assert "source" in state
        assert "ntp_offset_ms" in state

    def test_is_synced_property(self, service):
        # Initially not synced (source is "system")
        assert not service.is_synced

    def test_ntp_offset_ms_property(self, service):
        assert service.ntp_offset_ms == 0.0

    def test_state_persistence(self, service, temp_state_file):
        """Test that state can be saved and loaded."""
        service._save_state()
        assert temp_state_file.exists()

        # Create new service with same state file
        new_service = TimeService(service.config)
        assert new_service._state.current_time_iso == service._state.current_time_iso


class TestTimeServiceIntegration:
    """Integration tests (require network)."""

    @pytest.mark.asyncio
    async def test_ntp_sync(self, service):
        """Test NTP sync (requires internet)."""
        result = await service._sync_ntp()
        # Should succeed or fail gracefully
        assert isinstance(result, bool)
        if result:
            assert service.is_synced
            assert service._state.source == "ntp"
        else:
            assert service._state.source == "system"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])