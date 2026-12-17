#!/usr/bin/env python3
"""
CLI entry point for Time Service.
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent))

from time_service import TimeConfig, TimeService


async def main():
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
    service = TimeService(config)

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
    asyncio.run(main())
