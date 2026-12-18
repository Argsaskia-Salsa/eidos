#!/usr/bin/env python3
"""LB-02: Approval Decision CLI — the human side of the EffectGateway approval flow.

Lists, approves, denies and inspects the EffectGateway ``ApprovalQueue``
(``~/.config/eidos/approvals.json`` by default). High-risk effects
(REVERSIBLE_HARD / IRREVERSIBLE tools, ThreeFilter ASK verdicts) land in the
queue as PENDING_APPROVAL; this CLI is how a human resolves them WITHOUT
touching the service internals.

Usage:
    approve_decision.py list                        # pending approvals
    approve_decision.py approve <approval_id> [--note "..."]
    approve_decision.py deny <approval_id> [--note "..."]
    approve_decision.py status <approval_id>        # entry + resolution detail

How it works (cross-process):
    The CLI writes a ``resolution`` record into the queue file. The running
    autonomy-core daemon reconciles resolutions at tick start
    (``EffectGateway.process_pending_approvals``): approvals become
    single-use gate-cache grants (the action re-runs and executes), denials
    and TTL expirations feed the quarantine backoff. Nothing is executed by
    this CLI itself — it only records human decisions (Sheckley-2: human =
    driver, agent = accelerator).

Exit codes:
    0  success (including "no pending approvals" on an empty/missing queue)
    1  error (unknown approval id, corrupt queue file)

Ported from coupling-architecture/scripts/approve_decision.py (old
decision_log SQLite backend) to the eidos ApprovalQueue JSON contract.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_QUEUE_PATH = Path.home() / ".config" / "eidos" / "approvals.json"


# ============================================================================
# QUEUE FILE IO (stdlib only — the CLI must run anywhere, no service imports)
# ============================================================================


def load_queue(queue_path: Path) -> dict[str, Any]:
    """Load the approval queue. Missing file = empty queue; corrupt = error."""
    if not queue_path.exists():
        return {}
    try:
        data = json.loads(queue_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise SystemExit(f"ERROR: cannot read approval queue {queue_path}: {exc}")
    if not isinstance(data, dict):
        raise SystemExit(f"ERROR: approval queue {queue_path} is not a JSON mapping")
    return data


def save_queue(queue_path: Path, data: dict[str, Any]) -> None:
    """Atomic save (tmp + replace) — same discipline as ApprovalQueue._save."""
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(queue_path.parent), prefix=".approvals-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        Path(tmp_name).replace(queue_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _age_seconds(entry: dict[str, Any]) -> float | None:
    try:
        requested = datetime.fromisoformat(
            str(entry.get("requested_at", "")).replace("Z", "+00:00")
        )
        if requested.tzinfo is None:
            requested = requested.replace(tzinfo=UTC)
        return (datetime.now(UTC) - requested).total_seconds()
    except (ValueError, TypeError):
        return None


def _describe(entry: dict[str, Any]) -> str:
    plan = entry.get("action_plan_full") or entry.get("action_plan") or {}
    action_id = plan.get("action_id", entry.get("grant_id", "?"))
    tool = entry.get("tool_name") or plan.get("tool_name", "?")
    reason = entry.get("reason", "")
    return f"action={action_id} tool={tool} reason={reason}"


# ============================================================================
# COMMANDS
# ============================================================================


def cmd_list(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue_path)
    if not queue:
        print("No pending approvals.")
        return 0
    print(f"PENDING APPROVALS ({len(queue)}) — {args.queue_path}")
    for approval_id, entry in queue.items():
        age = _age_seconds(entry)
        age_str = f"{age:.0f}s" if age is not None else "?"
        resolved = " [RESOLVED — awaiting daemon reconcile]" if "resolution" in entry else ""
        print(f"\n  {approval_id}  (age {age_str}){resolved}")
        print(f"    {_describe(entry)}")
        print(f"    requested_at: {entry.get('requested_at', '?')}")
    return 0


def cmd_resolve(args: argparse.Namespace, approved: bool) -> int:
    queue = load_queue(args.queue_path)
    entry = queue.get(args.approval_id)
    if entry is None:
        print(f"ERROR: no pending approval with id '{args.approval_id}'")
        print("Use 'list' to see pending approval ids.")
        return 1
    entry["resolution"] = {
        "approved": approved,
        "note": args.note or "",
        "resolved_at": datetime.now(UTC).isoformat(),
        "resolved_by": "cli",
    }
    save_queue(args.queue_path, queue)
    verdict = "APPROVED" if approved else "DENIED"
    print(f"{verdict}: {args.approval_id} — {_describe(entry)}")
    if args.note:
        print(f"  note: {args.note}")
    print("The daemon reconciles this decision at its next tick (no restart needed).")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    queue = load_queue(args.queue_path)
    entry = queue.get(args.approval_id)
    if entry is None:
        # Not pending: maybe already resolved+reconciled out of the queue.
        print(f"Status: '{args.approval_id}' is not in the pending queue "
              f"(already resolved/expired, or unknown id).")
        return 1
    age = _age_seconds(entry)
    print(f"Approval {args.approval_id}")
    print(f"  {_describe(entry)}")
    print(f"  grant_id:     {entry.get('grant_id', '?')}")
    print(f"  fingerprint:  {entry.get('fingerprint', '?')}")
    print(f"  requested_at: {entry.get('requested_at', '?')}")
    print(f"  age:          {age:.0f}s" if age is not None else "  age:          ?")
    resolution = entry.get("resolution")
    if isinstance(resolution, dict):
        print(f"  resolution:   {'approved' if resolution.get('approved') else 'denied'}"
              f" by {resolution.get('resolved_by', '?')}")
        print(f"  resolved_at:  {resolution.get('resolved_at', '?')}")
        if resolution.get("note"):
            print(f"  note:         {resolution['note']}")
    else:
        print("  resolution:   (pending — use approve/deny)")
    return 0


# ============================================================================
# ENTRY POINT
# ============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="approve_decision.py",
        description="Resolve EffectGateway approval requests (LB-02 human-in-loop CLI).",
    )
    parser.add_argument(
        "--queue-path",
        type=Path,
        default=DEFAULT_QUEUE_PATH,
        help=f"Approval queue JSON (default: {DEFAULT_QUEUE_PATH})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list pending approvals").set_defaults(func=cmd_list)

    p_approve = sub.add_parser("approve", help="approve a pending request")
    p_approve.add_argument("approval_id")
    p_approve.add_argument("--note", default="", help="reason/note for the audit trail")
    p_approve.set_defaults(func=lambda args: cmd_resolve(args, True))

    p_deny = sub.add_parser("deny", help="deny a pending request")
    p_deny.add_argument("approval_id")
    p_deny.add_argument("--note", default="", help="reason/note for the audit trail")
    p_deny.set_defaults(func=lambda args: cmd_resolve(args, False))

    p_status = sub.add_parser("status", help="show one approval's detail")
    p_status.add_argument("approval_id")
    p_status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SystemExit as exc:  # load_queue errors
        return int(exc.code) if exc.code is not None else 1


if __name__ == "__main__":
    sys.exit(main())