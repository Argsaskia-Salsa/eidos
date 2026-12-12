#!/usr/bin/env python3
"""
Test entry point for time_service module.
"""

import asyncio
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from time_service import TimeService, TimeConfig

async def test_time_service():
    """Run comprehensive tests for TimeService."""
    print("=" * 60)
    print("TESTING TIME SERVICE")
    print("=" * 60)
    
    config = TimeConfig(
        state_file=Path('/tmp/test_time_state.json'),
        ntp_servers=['time.google.com', 'time.cloudflare.com'],
    )
    
    service = TimeService(config)
    
    # Test 1: Initialization
    print("\n1. Testing initialization...")
    assert service._state is not None
    print("  ✓ Service initialized")
    
    # Test 2: NTP sync
    print("\n2. Testing NTP sync...")
    await service._sync_ntp()
    print(f"  ✓ NTP sync done")
    print(f"  Source: {service._state.source}")
    print(f"  Offset: {service._ntp_offset} ms")
    assert service.is_synced
    print("  ✓ NTP sync successful")
    
    # Test 2: Time retrieval
    print("\n2. Testing time retrieval...")
    now = service.now()
    now_iso = service.now_iso()
    formatted = service.get_formatted_time()
    state = service.get_state()
    print(f"  now(): {now}")
    print(f"  now_iso(): {now_iso}")
    print(f"  formatted: {formatted}")
    print(f"  state keys: {list(state.keys())}")
    assert service.is_synced
    print("  ✓ Time retrieval works")
    
    # Test 2: Formatted time with timezone
    print("\n2. Testing formatted time with timezone...")
    formatted = service.get_formatted_time()
    print(f"  Formatted: {formatted}")
    assert "EET" in formatted or "UTC" in formatted
    print("  ✓ Formatted time works")
    
    # Test 3: State persistence
    print("\n3. Testing state persistence...")
    service._save_state()
    print("  ✓ State saved")
    
    print("\n" + "=" * 60)
    print("ALL TESTS PASSED")
    print("=" * 60)
    return True

if __name__ == "__main__":
    asyncio.run(test_time_service())