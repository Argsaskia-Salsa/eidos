#!/usr/bin/env python3
"""Offline Crystallization Runner — systemd oneshot (identity-crystallization.service).

Phase 5.7.5: runs WhiteNoiseField offline synthesis over the SOUL.md
evolution log after the dream cycle (daily 06:30 timer), crystallizing
irreducible core concepts, detecting atrophy, and reinforcing the PRERS
signature. Also runnable on demand via the MCP ``crystallize_identity`` tool.
"""

import argparse
import logging
import sys
from pathlib import Path

# Add project root to path (same convention as run_dream_cycle.py)
PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from services.identity.src.identity.config import IdentityConfig  # noqa: E402
from services.identity.src.identity.offline_crystallization import (  # noqa: E402
    DEFAULT_MAX_CONCEPTS,
    OfflineCrystallizer,
)
from services.identity.src.identity.soul import SoulManager  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """Run one offline crystallization pass. Returns process exit code."""
    parser = argparse.ArgumentParser(description="Offline Crystallization (Phase 5.7)")
    parser.add_argument(
        "--soul-path",
        type=Path,
        default=None,
        help="SOUL.md path (default: IdentityConfig soul_path)",
    )
    parser.add_argument(
        "--state-path",
        type=Path,
        default=None,
        help=(
            "Crystallization state file "
            "(default: ~/.config/eidos/identity/crystallization_state.json)"
        ),
    )
    parser.add_argument(
        "--max-concepts",
        type=int,
        default=None,
        help=f"Max irreducible core concepts (default: {DEFAULT_MAX_CONCEPTS})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute the result without writing SOUL.md",
    )
    args = parser.parse_args(argv)

    try:
        logger.info("Starting offline crystallization (WhiteNoiseField synthesis)...")
        config = (
            IdentityConfig(soul_path=args.soul_path)
            if args.soul_path is not None
            else IdentityConfig()
        )
        manager = SoulManager(config)
        crystallizer = OfflineCrystallizer(
            max_concepts=args.max_concepts or DEFAULT_MAX_CONCEPTS,
            state_path=args.state_path,
        )
        result = crystallizer.run(manager=manager, apply=not args.dry_run)

        logger.info("Offline crystallization completed successfully:")
        logger.info("  Concepts crystallized: %d", len(result.concepts))
        for concept in result.concepts:
            logger.info(
                "    - %s (persistence=%.3f, resonance=%.3f, reinforcements=%d)",
                concept.concept_id,
                concept.persistence_score,
                concept.resonance,
                concept.reinforcement_count,
            )
        logger.info("  Concepts archived (atrophy): %d", len(result.archived))
        for concept in result.archived:
            logger.info(
                "    - %s (persistence=%.3f)", concept.concept_id, concept.persistence_score
            )
        logger.info("  Ground norm: %.4f", result.to_dict()["summary"]["ground_norm"])
        if args.dry_run:
            logger.info("  Dry run: no SOUL.md writes")
        return 0

    except Exception as e:  # systemd oneshot boundary: report, never crash
        logger.error("Offline crystallization failed: %s", e, exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
