#!/usr/bin/env python3
"""
Baseline Capture — PRERSBaselineCollector CLI (eidos port)
Captures PRERS baseline metrics for comparison and trend analysis.

Ported from coupling-architecture/scripts/capture_baseline.py (Phase 8B).
Adapted to use eidos autonomy-core PRERSBaselineCollector instead of
coupling-architecture AutonomousExecutor.

Usage:
    python scripts/capture_baseline.py --session-id manual_1 --source manual
    python scripts/capture_baseline.py --source cron_hourly
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

try:
    from autonomy_core.prers_baseline_collector import PRERSBaselineCollector, PRERSBaselineConfig
except ImportError as exc:  # pragma: no cover — depends on eidos venv
    logger.error("Cannot import PRERSBaselineCollector from autonomy_core: %s", exc)
    PRERSBaselineCollector = None  # type: ignore[assignment]
    PRERSBaselineConfig = None  # type: ignore[assignment]


def capture_baseline(session_id: str | None = None, source: str = "manual") -> int:
    """Run baseline collection via PRERSBaselineCollector and save to file."""
    if PRERSBaselineCollector is None:
        logger.error("PRERSBaselineCollector unavailable — cannot capture baseline")
        return 1

    config = PRERSBaselineConfig()
    collector = PRERSBaselineCollector(config)

    try:
        record = collector.collect_baseline(source=source, session_id=session_id)
    except Exception as exc:  # pragma: no cover — fail-soft per eidos pattern
        logger.exception("Error during baseline collection: %s", exc)
        return 1

    logger.info("Baseline captured: %s", record["session_id"])
    logger.info("Scores: %s", record["scores"])
    logger.info("Composite: %s", record["composite"])
    logger.info("Mode: %s", record["mode"])

    # Save to file
    output_dir = Path.home() / ".hermes" / "cache" / "scratch" / "baseline"
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    output_file = output_dir / f"baseline_capture_{timestamp}.json"

    try:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2, default=str)
        logger.info("Baseline saved to %s", output_file)
    except OSError as exc:
        logger.warning("Could not write baseline file: %s", exc)

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture PRERS baseline metrics")
    parser.add_argument("--session-id", type=str, default=None, help="Session ID")
    parser.add_argument("--source", type=str, default="manual", help="Source label")
    args = parser.parse_args()
    sys.exit(capture_baseline(session_id=args.session_id, source=args.source))
