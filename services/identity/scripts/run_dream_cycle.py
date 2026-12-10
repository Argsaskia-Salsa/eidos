#!/usr/bin/env python3
"""
Dream Cycle Runner - Direct execution script for systemd.
Runs the DreamCycle v2 with full pipeline: NREM → REM → Postmortem → Mental Model Audit.
"""

import asyncio
import logging
import sys
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from services.identity.src.identity.config import IdentityConfig
from services.identity.src.identity.dream import DreamCycle

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)


async def main() -> int:
    """Run the dream cycle."""
    try:
        logger.info("Starting Dream Cycle v2...")
        
        # Load config
        config = IdentityConfig()
        
        # Create and run dream cycle
        dream_cycle = DreamCycle(config)
        result = await dream_cycle.run_dream_cycle()
        
        logger.info(f"Dream Cycle completed successfully:")
        logger.info(f"  Logs processed: {result.logs_processed}")
        logger.info(f"  Patterns found: {result.patterns_found}")
        logger.info(f"  Hypotheses generated: {result.hypotheses_generated}")
        logger.info(f"  Soul patches: {result.soul_patches}")
        logger.info(f"  Mice explored: {result.mice_explored}")
        logger.info(f"  Concepts crystallized: {result.concepts_crystallized}")
        logger.info(f"  Postmortem records: {len(result.postmortem_records)}")
        
        if result.mental_model_delta:
            delta = result.mental_model_delta
            logger.info(f"  Mental Model Audit:")
            logger.info(f"    Models updated: {len(delta.models_updated)}")
            logger.info(f"    Models falsified: {len(delta.models_falsified)}")
            logger.info(f"    Models formed: {len(delta.models_formed)}")
            logger.info(f"    Paradigm shifts: {len(delta.paradigm_shifts)}")
            logger.info(f"    Cockroach audit: {delta.cockroach_audit}")
        
        logger.info("Dream Cycle completed successfully")
        return 0
        
    except Exception as e:
        logger.error(f"Dream Cycle failed: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)