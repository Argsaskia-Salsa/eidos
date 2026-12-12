#!/usr/bin/env python3
"""
Time Service - Internal clock for the agent.
Provides current time without subprocess calls, syncs with NTP on startup,
updates StateVector every minute.
"""

import asyncio
import json
import logging
import os
import signal
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import ntplib

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

logger = logging.getLogger(__name__)


@dataclass
class TimeConfig:
    """Configuration for Time Service."""
    # NTP settings
    ntp_servers: list[str] = field(default_factory=lambda: ["pool.ntp.org", "time.google.com", "time.cloudflare.com"])
    ntp_timeout: float = 5.0
    ntp_retry_attempts: int = 3
    ntp_retry_delay: float = 2.0
    
    # State persistence
    state_file: Path = Path("/home/erika/.hermes/state/time_state.json")
    
    # Update settings
    update_interval_seconds: int = 60  # Every minute
    ntp_sync_interval_hours: int = 24  # Daily NTP sync
    
    # Timezone
    timezone: str = "EET"
    
    # Fallback
    use_system_time_fallback: bool = True


@dataclass
class TimeState:
    """Persistent time state."""
    current_time_iso: str
    timezone: str
    source: str  # "ntp" | "system" | "manual"
    last_ntp_sync: Optional[str] = None
    last_update: Optional[str] = None
    ntp_offset_ms: float = 0.0  # Offset from system time in milliseconds
    
    def to_dict(self) -> dict:
        return {
            "current_time_iso": self.current_time_iso,
            "timezone": self.timezone,
            "source": self.source,
            "last_ntp_sync": self.last_ntp_sync,
            "last_update": self.last_update,
            "ntp_offset_ms": self.ntp_offset_ms,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "TimeState":
        return cls(
            current_time_iso=data.get("current_time_iso", datetime.now(UTC).isoformat()),
            timezone=data.get("timezone", "EET"),
            source=data.get("source", "system"),
            last_ntp_sync=data.get("last_ntp_sync"),
            last_update=data.get("last_update"),
            ntp_offset_ms=data.get("ntp_offset_ms", 0.0),
        )
    
    @property
    def current_time(self) -> datetime:
        return datetime.fromisoformat(self.current_time_iso.replace('Z', '+00:00'))


class TimeService:
    """
    Internal clock service for the agent.
    - Maintains current time without subprocess calls
    - Syncs with NTP on startup and periodically
    - Updates StateVector every minute
    - Provides time API without subprocess calls
    """
    
    def __init__(self, config: Optional["TimeConfig"] = None):
        self.config = config or TimeConfig()
        self._state = TimeState(
            current_time_iso=datetime.now(UTC).isoformat(),
            timezone=self.config.timezone,
            source="system",
        )
        self._running = False
        self._update_task: Optional[asyncio.Task] = None
        self._ntp_sync_task: Optional[asyncio.Task] = None
        self._shutdown_event = asyncio.Event()
        self._ntp_offset: float = 0.0  # seconds
        
        # Ensure state directory exists
        self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
        
        # Load persisted state
        self._load_state()
        
        logger.info(f"TimeService initialized: {self._state.current_time_iso} ({self._state.source})")
    
    def _load_state(self) -> None:
        """Load persisted time state."""
        if self.config.state_file.exists():
            try:
                data = json.loads(self.config.state_file.read_text(encoding="utf-8"))
                self._state = TimeState.from_dict(data)
                # Apply saved NTP offset
                self._ntp_offset = self._state.ntp_offset_ms / 1000.0
                logger.info(f"Loaded time state: {self._state.current_time_iso} (source: {self._state.source})")
            except Exception as e:
                logger.warning(f"Failed to load time state: {e}")
        else:
            logger.info("No existing time state, starting fresh")
    
    def _save_state(self) -> None:
        """Save time state atomically."""
        self._state.last_update = datetime.now(UTC).isoformat()
        
        tmp_file = self.config.state_file.with_suffix(".tmp")
        tmp_file.write_text(
            json.dumps(self._state.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        tmp_file.replace(self.config.state_file)
    
    async def _sync_ntp(self) -> bool:
        """Synchronize with NTP servers."""
        for server in self.config.ntp_servers:
            for attempt in range(self.config.ntp_retry_attempts):
                try:
                    client = ntplib.NTPClient()
                    response = client.request(server, timeout=self.config.ntp_timeout)
                    
                    # Calculate offset: NTP time - local time
                    ntp_time = datetime.fromtimestamp(response.tx_time, UTC)
                    local_time = datetime.now(UTC)
                    offset = (ntp_time - local_time).total_seconds()
                    
                    # Smooth offset (exponential moving average)
                    alpha = 0.3
                    self._ntp_offset = self._ntp_offset * (1 - alpha) + offset * alpha
                    
                    self._state.last_ntp_sync = datetime.now(UTC).isoformat()
                    self._state.ntp_offset_ms = self._ntp_offset * 1000
                    self._state.source = "ntp"
                    
                    logger.info(f"NTP sync successful: {server}, offset={offset*1000:.1f}ms, smoothed={self._ntp_offset*1000:.1f}ms")
                    return True
                    
                except Exception as e:
                    logger.warning(f"NTP sync failed ({server}, attempt {attempt+1}): {e}")
                    if attempt < self.config.ntp_retry_attempts - 1:
                        await asyncio.sleep(self.config.ntp_retry_delay)
        
        # Fallback to system time
        logger.warning("All NTP servers failed, falling back to system time")
        self._state.source = "system"
        return False
    
    def _apply_ntp_offset(self) -> datetime:
        """Apply smoothed NTP offset to current time."""
        base_time = datetime.now(UTC)
        return base_time + timedelta(seconds=self._ntp_offset)
    
    def now(self) -> datetime:
        """Get current time with NTP offset applied."""
        if self._state.source == "ntp" and self._ntp_offset != 0:
            return self._apply_ntp_offset()
        return datetime.now(UTC)
    
    def now_iso(self) -> str:
        """Get current time as ISO string."""
        return self.now().isoformat()
    
    def now_local(self) -> datetime:
        """Get current time in configured timezone."""
        from zoneinfo import ZoneInfo
        return self.now().astimezone(ZoneInfo(self.config.timezone))
    
    def now_local_iso(self) -> str:
        return self.now_local().isoformat()
    
    def now_formatted(self) -> str:
        """Human-readable time string."""
        local = self.now_local()
        return local.strftime("%A, %d %B %Y, %H:%M %Z")
    
    async def start(self) -> None:
        """Start the time service."""
        if self._running:
            return
        
        self._running = True
        self._shutdown_event = asyncio.Event()
        
        # Initial NTP sync
        logger.info("Starting Time Service...")
        await self._sync_ntp()
        self._save_state()
        
        # Start background tasks
        self._update_task = asyncio.create_task(self._update_loop())
        self._ntp_sync_task = asyncio.create_task(self._ntp_sync_loop())
        
        logger.info("Time Service started")
    
    async def stop(self) -> None:
        """Stop the time service gracefully."""
        logger.info("Stopping Time Service...")
        
        for task in [self._update_task, self._ntp_sync_task]:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        
        self._save_state()
        logger.info("Time Service stopped")
    
    async def _update_loop(self) -> None:
        """Update StateVector with current time every minute."""
        while True:
            try:
                await asyncio.sleep(self.config.update_interval_seconds)
                if self._shutdown_event.is_set():
                    break
                
                # Update internal state
                current = self.now()
                self._state.current_time_iso = current.isoformat()
                self._state.last_update = datetime.now(UTC).isoformat()
                
                # Update StateVector
                await self._update_state_vector()
                
                # Save state
                self._save_state()
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Update loop error: {e}")
                await asyncio.sleep(60)
    
    async def _ntp_sync_loop(self) -> None:
        """Periodic NTP synchronization."""
        while True:
            try:
                await asyncio.sleep(self.config.ntp_sync_interval_hours * 3600)
                await self._sync_ntp()
                self._save_state()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"NTP sync loop error: {e}")
                await asyncio.sleep(3600)
    
    async def _update_state_vector(self) -> None:
        """Update StateVector with current time."""
        try:
            state_file = Path("/home/erika/.hermes/state/system_state.json")
            if state_file.exists():
                data = json.loads(state_file.read_text(encoding="utf-8"))
            else:
                data = {}
            
            data["current_time"] = self.now().isoformat()
            data["timezone"] = self.config.timezone
            data["time_source"] = self._state.source
            data["ntp_offset_ms"] = self._state.ntp_offset_ms
            data["last_time_update"] = datetime.now(UTC).isoformat()
            
            state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(state_file)
            
        except Exception as e:
            logger.warning(f"Failed to update StateVector time: {e}")
    
    def get_current_time(self) -> datetime:
        """Get current time (for external use)."""
        return self.now()
    
    def get_current_time_iso(self) -> str:
        return self.now_iso()
    
    def get_formatted_time(self) -> str:
        return self.now_formatted()
    
    def get_state(self) -> dict:
        return {
            "current_time_iso": self.now_iso(),
            "timezone": self.config.timezone,
            "source": self._state.source,
            "ntp_offset_ms": self._state.ntp_offset_ms,
            "last_ntp_sync": self._state.last_ntp_sync,
            "last_update": self._state.last_update,
        }
    
    @property
    def is_synced(self) -> bool:
        return self._state.source == "ntp"
    
    @property
    def ntp_offset_ms(self) -> float:
        return self._state.ntp_offset_ms


# CLI entry point
async def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Time Service")
    parser.add_argument("--daemon", action="store_true", help="Run as daemon")
    parser.add_argument("--once", action="store_true", help="Sync once and exit")
    parser.add_argument("--status", action="store_true", help="Show status and exit")
    parser.add_argument("--sync", action="store_true", help="Force NTP sync and exit")
    args = parser.parse_args()
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler("/home/erika/.local/share/time-service/collector.log")
        ]
    )
    
    config = TimeConfig()
    service = TimeService()
    
    try:
        if args.status:
            state = service.get_state()
            print(json.dumps(state, indent=2, default=str))
            return
        
        if args.sync:
            await service._sync_ntp()
            print(f"Synced: {service.get_state()}")
            return
        
        if args.once:
            await service._sync_ntp()
            service._save_state()
            print(f"Synced: {service.get_state()}")
            return
        
        # Daemon mode
        await service.start()
        await asyncio.Event().wait()  # Wait forever
    
    except KeyboardInterrupt:
        pass
    finally:
        await service.stop()


if __name__ == "__main__":
    import json
    asyncio.run(main())