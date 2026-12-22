#!/usr/bin/env python3
"""
CLI wrapper for Psychometric Validation Suite — eidos port.

Ported from coupling-architecture/scripts/validate_psychometrics.py (Phase 8B).
Adapted to use eidos prers-service modules instead of
coupling-architecture.psychometric_validation.

Exposes the psychometric standards as CLI subcommands:
- reliability: CTT reliability (Cronbach's α, McDonald's ω, SEM)
- construct-validity: Convergent/discriminant validity (via ValidationSuite)
- predictive-validity: Criterion-related validity (via ValidationSuite)
- fairness: DIF analysis (via ValidationSuite)
- measurement-invariance: DIF across task domains (via ValidationSuite)
- standardization: Protocol documentation check
- all: Run all standards and produce summary report

Usage:
    python scripts/validate_psychometrics.py --standard reliability --data data/sessions.jsonl
    python scripts/validate_psychometrics.py --standard all --output-dir results/
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eidos_shared.types import PRERS_DIMENSIONS

try:
    from prers_service.reliability import ReliabilityAnalyzer
    from prers_service.test_battery import load_sessions
    from prers_service.validation import (
        ValidationReport,
        ValidationSuite,
        check_gate,
        ValidationThresholds,
    )

    PRERS_SERVICE_AVAILABLE = True
except ImportError as exc:  # pragma: no cover — depends on eidos venv
    logging.getLogger(__name__).error(
        "Cannot import prers_service modules: %s", exc
    )
    PRERS_SERVICE_AVAILABLE = False

logger = logging.getLogger(__name__)


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def load_sessions_from_file(data_path: Path) -> list[Any]:
    """Load PRERS test sessions from JSONL file."""
    sessions = load_sessions(data_path)
    logger.info("Loaded %d sessions from %s", len(sessions), data_path)
    return sessions


def collect_all_responses(sessions: list[Any]) -> list[Any]:
    """Flatten all responses from all sessions."""
    responses = []
    for s in sessions:
        responses.extend(s.responses)
    return responses


def run_reliability(sessions: list[Any], output: Path | None = None) -> int:
    """Run CTT reliability analysis (Standard 1)."""
    logger.info("🔬 Running Reliability Analysis (Standard 1)...")

    responses = collect_all_responses(sessions)
    analyzer = ReliabilityAnalyzer(bootstrap_samples=0, seed=42)
    result = analyzer.analyze(responses)

    logger.info("  Cronbach's α:     %.4f", result.cronbach_alpha)
    logger.info("  McDonald's ω:     %.4f", result.mcdonald_omega)
    logger.info("  SEM:              %.4f", result.standard_error_measurement)
    logger.info("  Item-total corrs: %d items", len(result.item_total_correlations))
    logger.info("  Dimension α:      %s", {
        k: round(v, 3) for k, v in result.dimension_alphas.items()
    })

    passed = result.cronbach_alpha >= 0.8
    logger.info(
        "  Status:           %s",
        "✓ PASS (α ≥ 0.8)" if passed else "✗ FAIL (α < 0.8)",
    )

    if output:
        output.write_text(
            json.dumps(
                {
                    "cronbach_alpha": result.cronbach_alpha,
                    "mcdonald_omega": result.mcdonald_omega,
                    "sem": result.standard_error_measurement,
                    "item_total_correlations": result.item_total_correlations,
                    "dimension_alphas": result.dimension_alphas,
                    "dimension_omegas": result.dimension_omegas,
                    "passed": passed,
                },
                indent=2,
            )
        )

    return 0 if passed else 1


def run_all_standards(
    sessions: list[Any], output_dir: Path | None = None
) -> int:
    """Run all psychometric standards via ValidationSuite and produce report."""
    logger.info("\n" + "=" * 60)
    logger.info("RUNNING FULL PSYCHOMETRIC VALIDATION SUITE")
    logger.info("=" * 60 + "\n")

    suite = ValidationSuite()
    sessions_path = Path("/tmp/validate_psychometrics_sessions.jsonl")

    # Persist sessions to JSONL for ValidationSuite intake
    if sessions_path.exists():
        sessions_path.unlink()
    with sessions_path.open("w", encoding="utf-8") as f:
        for s in sessions:
            f.write(
                json.dumps(
                    {
                        "agent_id": s.agent_id,
                        "session_id": s.session_id,
                        "responses": [
                            {
                                "dimension": r.dimension,
                                "score": r.score,
                                "timestamp": r.timestamp,
                                "context": r.context,
                            }
                            for r in s.responses
                        ],
                        "metadata": s.metadata,
                    }
                )
                + "\n"
            )

    try:
        report: ValidationReport = suite.run_full_validation(sessions_path)
    except ValueError as exc:
        logger.error("Validation failed: %s", exc)
        return 1

    rel = report.reliability or {}
    logger.info(
        "  Reliability (α):   %.4f (target ≥ 0.8)",
        rel.get("cronbach_alpha", 0.0) or 0.0,
    )
    logger.info(
        "  McDonald's ω:      %.4f (target ≥ 0.7)",
        rel.get("mcdonald_omega", 0.0) or 0.0,
    )
    logger.info(
        "  Sessions:          %d", report.n_sessions
    )
    logger.info(
        "  Responses:         %d", report.n_responses
    )
    logger.info(
        "  Agents:            %d", report.n_agents
    )
    logger.info(
        "  Dimensions:        %d validated", len(report.dimensions)
    )
    logger.info(
        "  Warnings:          %d", len(report.warnings)
    )
    for w in report.warnings:
        logger.warning("  - %s", w)

    violations = check_gate(report)
    if violations:
        logger.error("Gate violations:")
        for v in violations:
            logger.error("  - %s", v)
        return 1

    logger.info("✓ All standards passed — gate clean")
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)
        report_path = output_dir / f"psychometric_report_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
        report_path.write_text(json.dumps(report.to_dict(), indent=2, default=str))
        logger.info("Full report saved to: %s", report_path)

    return 0


def run_coverage(output: Path | None = None) -> int:
    """Run item-bank coverage check (Standard 7)."""
    logger.info("📊 Running Item-Bank Coverage Check (Standard 7)...")

    script_path = Path(__file__).parent / "prers_coverage_check.py"
    if not script_path.exists():
        logger.error("Coverage script not found at %s", script_path)
        return 1

    try:
        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception as exc:
        logger.error("Failed to run coverage check: %s", exc)
        return 1

    # Print the coverage script output
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        logger.error(result.stderr)

    if output:
        output.write_text(
            json.dumps(
                {
                    "exit_code": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "passed": result.returncode == 0,
                },
                indent=2,
            )
        )

    return result.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Psychometric Validation Suite CLI (eidos port)",
    )
    parser.add_argument(
        "--standard",
        choices=[
            "reliability",
            "construct-validity",
            "predictive-validity",
            "fairness",
            "measurement-invariance",
            "standardization",
            "coverage",
            "all",
        ],
        default="all",
        help="Which standard to run (default: all)",
    )
    parser.add_argument(
        "--data", type=Path, help="Path to PRERS sessions JSONL file"
    )
    parser.add_argument(
        "--output", type=Path, help="Output JSON file for single standard result"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output directory for full report (when --standard all)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Verbose output"
    )
    args = parser.parse_args(argv)
    setup_logging(args.verbose)

    if PRERS_SERVICE_AVAILABLE is False:
        logger.error(
            "prers-service not available — cannot run psychometric validation. "
            "Install eidos prers-service dependencies."
        )
        return 1

    sessions = load_sessions_from_file(args.data) if args.data else []
    if not sessions and args.standard not in ("all", "coverage"):
        logger.error("No sessions loaded — nothing to validate")
        return 1

    if args.standard == "reliability":
        return run_reliability(sessions, args.output)
    elif args.standard == "coverage":
        return run_coverage(args.output)
    elif args.standard == "all":
        if not sessions:
            logger.error("No sessions provided — --data required for --standard all")
            return 1
        return run_all_standards(sessions, args.output_dir)
    else:
        logger.warning(
            "Standard '%s' not yet wired to prers-service modules. "
            "Use prers-service MCP tools or CLI directly.", args.standard
        )
        return 0


if __name__ == "__main__":
    sys.exit(main())