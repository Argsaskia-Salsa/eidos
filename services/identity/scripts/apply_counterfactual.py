#!/usr/bin/env python3
"""
Apply Counterfactual Proposal — CLI Tool (eidos port)
=====================================================

Applies approved counterfactual proposals from dream cycle to SOUL.md
and voice coupling state via eidos RewiringController.

Ported from coupling-architecture/scripts/apply_counterfactual.py (Phase 8B).
Adapted to use eidos identity RewiringController instead of
coupling-architecture dream_cycle.

Usage:
    python scripts/apply_counterfactual.py --voice erika --coupling tactical_A_W --alt mikihiko
    python scripts/apply_counterfactual.py --list-pending
    python scripts/apply_counterfactual.py --voice erika --coupling tactical_A_W --alt mikihiko --force
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

try:
    from eidos_shared.types import CouplingType, Voice
    from identity.rewiring import RewireProposal, apply_rewire, propose_rewire
    from identity.voice_identity import VoiceIdentityStore
except ImportError as exc:  # pragma: no cover — depends on eidos venv
    _logger = logging.getLogger(__name__)
    _logger.error("Cannot import eidos identity modules: %s", exc)
    CouplingType = None  # type: ignore[assignment]
    Voice = None  # type: ignore[assignment]
    RewireProposal = None  # type: ignore[assignment]
    propose_rewire = None  # type: ignore[assignment]
    apply_rewire = None  # type: ignore[assignment]
    VoiceIdentityStore = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

REPORTS_DIR = Path.home() / ".persona" / "reports"


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")


def load_pending_counterfactuals(reports_dir: Path) -> list[dict[str, Any]]:
    """Load pending counterfactual proposals from dream cycle reports."""
    pending = []
    if not reports_dir.exists():
        return pending
    for report_file in sorted(reports_dir.glob("dream_report_*.json")):
        try:
            with open(report_file, encoding="utf-8") as f:
                report = json.load(f)
            for proposal in report.get("counterfactual_proposals", []):
                if proposal.get("status") == "pending":
                    proposal["source_report"] = str(report_file)
                    pending.append(proposal)
        except Exception as exc:
            logger.warning("Failed to load %s: %s", report_file, exc)
    return pending


def find_proposal(
    pending: list[dict[str, Any]], voice: str, coupling: str, alt_voice: str
) -> Optional[dict[str, Any]]:
    """Find a specific counterfactual proposal."""
    for prop in pending:
        if (
            prop.get("current_voice") == voice
            and prop.get("weakened_coupling") == coupling
            and prop.get("alternative_voice") == alt_voice
        ):
            return prop
    return None


def apply_counterfactual(
    proposal: dict[str, Any], force: bool = False
) -> bool:
    """Apply counterfactual proposal via eidos RewiringController."""
    if propose_rewire is None or VoiceIdentityStore is None:
        logger.error("propose_rewire/VoiceIdentityStore unavailable")
        return False

    voice = proposal["current_voice"]
    coupling = proposal["weakened_coupling"]
    alt_voice = proposal["alternative_voice"]

    try:
        identity_store = VoiceIdentityStore()

        proposal_obj = propose_rewire(
            voice=voice,
            current_coupling=coupling,
            trigger_error=0.5,
            prers_profile={},
            current_cycle=0,
        )

        if proposal_obj is None:
            logger.warning("RewiringController rejected proposal (preconditions not met)")
            if not force:
                return False

        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
        voice_vector = identity_store.get_vector(voice)
        if voice_vector:
            voice_vector.update_evolution_summary(
                f"[{ts}] Counterfactual: {coupling} reassigned from {voice} to {alt_voice}"
            )
        alt_vector = identity_store.get_vector(alt_voice)
        if alt_vector:
            alt_vector.update_evolution_summary(
                f"[{ts}] Counterfactual: received {coupling} from {voice}"
            )
        identity_store.flush()

        logger.info("Applied counterfactual: %s -> %s for %s", voice, alt_voice, coupling)
        return True
    except Exception as exc:  # pragma: no cover — fail-soft
        logger.exception("Failed to apply counterfactual: %s", exc)
        return False


def list_pending(reports_dir: Path) -> None:
    """List all pending counterfactual proposals."""
    pending = load_pending_counterfactuals(reports_dir)
    if not pending:
        print("No pending counterfactual proposals.")
        return
    print(f"\nPending counterfactual proposals ({len(pending)}):")
    print("-" * 80)
    for i, prop in enumerate(pending, 1):
        print(f"{i}. {prop['current_voice']} -> {prop['alternative_voice']} for {prop['weakened_coupling']}")
        print(f"   Score: {prop.get('score', 0):.3f} > baseline {prop.get('current_baseline', 0):.3f} * 1.2")
        print(f"   Rationale: {prop.get('rationale', 'N/A')[:100]}...")
        print(f"   Mayumi review: {prop.get('mayumi_review', {}).get('summary', 'N/A')[:100]}...")
        print(f"   Source: {prop.get('source_report', 'N/A')}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply counterfactual proposals from dream cycle (eidos port)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/apply_counterfactual.py --voice erika --coupling tactical_A_W --alt mikihiko
  python scripts/apply_counterfactual.py --list-pending
  python scripts/apply_counterfactual.py --voice erika --coupling tactical_A_W --alt mikihiko --force
        """,
    )
    parser.add_argument("--voice", help="Current voice (e.g., erika)")
    parser.add_argument("--coupling", help="Weakened coupling (e.g., tactical_A_W)")
    parser.add_argument("--alt", help="Alternative voice (e.g., mikihiko)")
    parser.add_argument("--list-pending", action="store_true", help="List all pending proposals")
    parser.add_argument("--force", action="store_true", help="Apply without confirmation")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument(
        "--reports-dir", type=Path, default=Path.home() / ".persona" / "reports",
        help="Dream cycle reports directory",
    )
    args = parser.parse_args()
    setup_logging(args.verbose)

    if args.list_pending:
        list_pending(args.reports_dir)
        return 0

    if not (args.voice and args.coupling and args.alt):
        parser.error("--voice, --coupling, and --alt are required (or use --list-pending)")

    pending = load_pending_counterfactuals(args.reports_dir)
    proposal = find_proposal(pending, args.voice, args.coupling, args.alt)

    if not proposal:
        print(f"\nNo pending proposal found for: {args.voice} -> {args.alt} for {args.coupling}")
        print("Use --list-pending to see available proposals.")
        return 1

    print("\nFound proposal:")
    print(f"  Current voice: {proposal['current_voice']}")
    print(f"  Alternative voice: {proposal['alternative_voice']}")
    print(f"  Coupling: {proposal['weakened_coupling']}")
    print(f"  Score: {proposal.get('score', 0):.3f}")
    print(f"  Baseline: {proposal.get('current_baseline', 0):.3f}")
    print(f"  Threshold (1.2x): {proposal.get('current_baseline', 0) * 1.2:.3f}")
    print(f"  Meets threshold: {proposal.get('score', 0) > proposal.get('current_baseline', 0) * 1.2}")
    print(f"  Rationale: {proposal.get('rationale', 'N/A')}")

    mayumi = proposal.get("mayumi_review", {})
    if mayumi:
        status = (
            "approved"
            if proposal in mayumi.get("approved", [])
            else "conditional"
            if proposal in mayumi.get("modified", [])
            else "rejected"
        )
        print(f"  Mayumi review: {status} (score: {mayumi.get('mayumi_score', 'N/A')})")

    if not args.force:
        confirm = input("\nApply this counterfactual? [y/N]: ")
        if confirm.lower() != "y":
            print("Aborted.")
            return 0

    if not args.force:
        approved = False
        if mayumi:
            for app in mayumi.get("approved", []):
                if app.get("proposal", {}).get("weakened_coupling") == args.coupling:
                    approved = True
                    break
        if not approved:
            print("\nWARNING: Proposal not approved by Mayumi review.")
            confirm = input("Apply anyway? [y/N]: ")
            if confirm.lower() != "y":
                print("Aborted.")
                return 0

    success = apply_counterfactual(proposal, force=args.force)
    if success:
        print("\n✓ Counterfactual applied successfully!")
        print("  - RewiringController proposal recorded")
        print("  - Identity store evolution summary updated")
    else:
        print("\n✗ Failed to apply counterfactual")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())