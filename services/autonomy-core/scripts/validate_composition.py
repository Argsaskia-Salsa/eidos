#!/usr/bin/env python3
"""Eidos contract composition validation CLI — Captain Decision #2.

Static (design-time) counterpart to ``scripts/config_validate.py`` (LB-01).
LB-01 validates the *shape* of every YAML; this CLI validates the *composition*
of the contract set they declare — the layer that was missing in eidos and
migrated from ``coupling_architecture/governance/composition_validator.py``.

Checks performed (see ``autonomy_core.governance.composition_validator``):
    circular_dependency   contract dependency cycles (Tarjan SCC)
    pre_post_conflict     a required condition no provider can actually supply
    invariant_conflict    contracts sharing an invariant disagree on limits
    check_consistency     same pre/post, different check sets
    invariant_coverage    a critical invariant covered by no contract
    resource_conflict     co-applicable contracts disagree on a limit
    approval_conflict     co-applicable contracts disagree on an approval rule

Conflict checks are scoped to pattern-compatible pairs only: contracts that
could never apply to the same action are not in conflict.

Exit codes (same contract as config_validate.py):
    0  composition valid
    1  at least one ERROR-severity issue (gate must block)
    2  warnings only (advisory)

Modes:
    (default)  0/1/2 per the contract above
    --strict   warnings promote to exit 1 — CI production gate
    --gate     warnings never block (exit 0) — systemd ExecStartPre mode

Usage:
    python scripts/validate_composition.py [--contracts-dir DIR] [--json]
                                           [--strict|--gate]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# Import bootstrap: work both from an installed venv and from a bare checkout
# (ExecStartPre runs with the service venv; tests load this file by path).
# --------------------------------------------------------------------------
_SRC = Path(__file__).resolve().parents[2] / "src"
if _SRC.exists() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from autonomy_core.governance.action_contract import (  # noqa: E402
    ActionContractRegistry,
)
from autonomy_core.governance.composition_validator import (  # noqa: E402
    CompositionReport,
    CompositionValidator,
)

DEFAULT_CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "config" / "contracts"


def validate_composition_dir(
    contracts_dir: Path, critical_invariants: list[str] | None = None
) -> tuple[CompositionReport, list[str]]:
    """Validate the contract set under ``contracts_dir``.

    Args:
        contracts_dir: directory holding the contract YAMLs.
        critical_invariants: invariants at least one contract must cover;
            ``None`` uses the module default (empty — coverage opt-in).

    Returns:
        ``(report, bootstrap_errors)`` — ``bootstrap_errors`` is non-empty when
        the registry could not be built at all (unreadable directory, fatal
        parse failure). Those map to exit code 1, never to a silent pass.
    """
    errors: list[str] = []
    try:
        registry = ActionContractRegistry(contracts_dir)
    except Exception as exc:
        errors.append(f"cannot load contracts from {contracts_dir}: {exc}")
        return CompositionReport(contracts_checked=0, overall_passed=False), errors

    validator = CompositionValidator(
        registry, critical_invariants=critical_invariants
    )
    return validator.validate_composition(), errors


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(
        description="Validate eidos governance contract composition (Captain Decision #2)."
    )
    parser.add_argument(
        "--contracts-dir",
        type=Path,
        default=DEFAULT_CONTRACTS_DIR,
        help="Contracts directory to validate (default: service config/contracts)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit the full report as JSON instead of human-readable lines",
    )
    parser.add_argument(
        "--critical-invariant",
        action="append",
        default=None,
        metavar="NAME",
        help=(
            "invariant that at least one contract must cover (repeatable). "
            "Default: none — coverage is an operator assertion"
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--strict",
        action="store_true",
        help="promote warnings to failures (exit 1) — CI production gate",
    )
    mode.add_argument(
        "--gate",
        action="store_true",
        help="warnings never block (exit 0) — systemd ExecStartPre mode",
    )
    args = parser.parse_args(argv)

    if args.json:
        # Keep stdout pure JSON: force log records to stderr regardless of how
        # the importing process configured logging.
        logging.basicConfig(stream=sys.stderr, level=logging.INFO, force=True)

    if not args.contracts_dir.exists():
        # Misconfiguration is advisory, not blocking: the service falls back to
        # builtin contracts. Silent-pass on a missing dir would be a Watchbird.
        message = f"contracts directory not found: {args.contracts_dir}"
        if args.json:
            print(json.dumps({"advisory": [message]}, indent=2))
        else:
            print(f"ADVISORY  {message}")
        return 2

    report, bootstrap_errors = validate_composition_dir(
        args.contracts_dir, args.critical_invariant
    )

    if bootstrap_errors:
        if args.json:
            print(json.dumps({"fatal": bootstrap_errors}, indent=2))
        else:
            for error in bootstrap_errors:
                print(f"FATAL  {error}")
        return 1

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        for issue in report.issues:
            severity = "ERROR" if issue.severity.value == "error" else "WARN "
            print(f"{severity}  [{issue.issue_type.value}] {issue.message}")
            if issue.suggested_fix:
                print(f"        fix: {issue.suggested_fix}")

    summary = (
        f"{report.contracts_checked} contract(s), "
        f"{report.error_count} error(s), {report.warning_count} warning(s)"
    )

    if report.error_count:
        if not args.json:
            print(f"\nCOMPOSITION FAILED: {summary}")
        return 1

    if report.warning_count:
        if not args.json:
            print(f"\nCOMPOSITION OK WITH WARNINGS: {summary}")
        if args.strict:
            if not args.json:
                print("--strict: warnings treated as failures")
            return 1
        if args.gate:
            return 0
        return 2

    if not args.json:
        print(f"\nCOMPOSITION VALID: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
