"""PRERS Service CLI — Phase 6.3 (6.9.1).

``python -m prers_service <subcommand>``

Subcommands:

- ``assess``      full assessment (real battery + scorer + IRT + norms)
- ``calibrate``   MML-EM IRT calibration (delegates to ``prers_service.calibration``)
- ``reliability`` CTT reliability + DIF (delegates to ``prers_service.reliability``)
- ``dashboard``   dashboard payload: latest profile, trends, norm summaries
- ``test``        administer the battery, print session + result
- ``norms``       show or update the normative baselines
- ``report``      export a psychometric report (json | csv | report)
- ``serve``       run the MCP server (streamable HTTP + ``/health``, 6.9.5)

Exit codes: 0 success, 1 data/file/validation errors, 2 argparse usage.
The MCP server itself lives in :mod:`prers_service.mcp_server`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from prers_service.config import PRERSConfig


def _read_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _emit(payload: str, output: str | None) -> None:
    """Print to stdout or write to ``output`` (T201-safe via single sink)."""
    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    else:
        print(payload)  # noqa: T201 — CLI stdout payload channel


def _responses_provider(mapping: dict[str, Any]):
    """Fail-closed provider: items missing from the map raise per item."""

    def provider(item: Any) -> Any:
        if item.id not in mapping:
            raise KeyError(f"no response provided for {item.id}")
        return mapping[item.id]

    return provider


# =============================================================================
# Subcommand handlers
# =============================================================================


def _cmd_assess(args: argparse.Namespace) -> int:
    from prers_service.dashboard import DashboardService  # noqa: PLC0415

    config = PRERSConfig()
    service = DashboardService(config)
    provider = None
    system_state: dict[str, Any] | None = None
    coupling_state: dict[str, Any] | None = None
    if args.responses:
        provider = _responses_provider(_read_json(args.responses))
    elif args.system_state or args.coupling_state:
        system_state = _read_json(args.system_state) if args.system_state else {}
        coupling_state = _read_json(args.coupling_state) if args.coupling_state else {}
    else:
        print(  # noqa: T201 — CLI stdout payload channel
            "assess: provide --responses FILE or --system-state/--coupling-state FILE",
            file=sys.stderr,
        )
        return 1
    profile = service.assess_agent(
        args.agent_id,
        system_state,
        coupling_state,
        response_provider=provider,
        dimension=args.dimension,
    )
    _emit(json.dumps(profile.to_dict(), indent=2), args.output)
    return 0


def _cmd_calibrate(args: argparse.Namespace) -> int:
    from prers_service.calibration import main as calibration_main  # noqa: PLC0415

    return calibration_main([
        "--sessions", *args.sessions,
        "--output", args.output,
        "--model", args.model,
        "--max-iter", str(args.max_iter),
        "--tolerance", str(args.tolerance),
    ])


def _cmd_reliability(args: argparse.Namespace) -> int:
    from prers_service.reliability import main as reliability_main  # noqa: PLC0415

    argv = [
        "--sessions", *args.sessions,
        "--bootstrap", str(args.bootstrap),
    ]
    if args.dimension:
        argv += ["--dimension", args.dimension]
    if args.seed is not None:
        argv += ["--seed", str(args.seed)]
    if args.dif_group:
        argv += ["--dif-group", args.dif_group]
    return reliability_main(argv)


def _cmd_dashboard(args: argparse.Namespace) -> int:
    from prers_service.dashboard import DashboardService  # noqa: PLC0415

    config = PRERSConfig()
    service = DashboardService(config)
    payload = service.get_dashboard_data(args.agent_id, n_trends=args.n_trends)
    _emit(json.dumps(payload, indent=2), args.output)
    return 0


def _cmd_test(args: argparse.Namespace) -> int:
    from prers_service.test_battery import TestSessionRunner, save_session  # noqa: PLC0415

    config = PRERSConfig()
    mapping = _read_json(args.responses)
    runner = TestSessionRunner(thresholds=config.dimension_thresholds)
    session, result = runner.run(
        args.agent_id, _responses_provider(mapping), dimension=args.dimension
    )
    if not args.no_save:
        save_session(session, config.test_battery_path)
    _emit(
        json.dumps({"session": session.to_dict(), "result": asdict(result)}, indent=2),
        args.output,
    )
    return 0


def _cmd_norms(args: argparse.Namespace) -> int:
    from prers_service.dashboard import NormativeDatabase  # noqa: PLC0415

    config = PRERSConfig()
    norms = NormativeDatabase(config.normative_db_path)
    if args.scores:
        norms.update(args.dimension, [float(s) for s in _read_json(args.scores)])
    _emit(
        json.dumps(
            {"dimension": args.dimension, "summary": norms.summary(args.dimension)},
            indent=2,
        ),
        args.output,
    )
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    from prers_service.dashboard import DashboardService  # noqa: PLC0415

    config = PRERSConfig()
    service = DashboardService(config)
    content = service.export_profile(args.agent_id, format=args.format)
    _emit(content, args.output)
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from prers_service.mcp_server import serve  # noqa: PLC0415

    serve(PRERSConfig(), host=args.host, port=args.port)
    return 0


# =============================================================================
# Parser
# =============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m prers_service",
        description="PRERS Service CLI — psychometric evaluation of recursive "
        "reasoning systems.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("assess", help="Full PRERS assessment (battery + IRT + norms).")
    p.add_argument("--agent-id", required=True)
    p.add_argument("--responses", help="JSON file {item_id: raw response} (fail-closed).")
    p.add_argument("--system-state", help="JSON file with observed system-state metrics.")
    p.add_argument("--coupling-state", help="JSON file with observed coupling-state metrics.")
    p.add_argument("--dimension", help="Narrow the battery to one canonical PRER-n.")
    p.add_argument("--output", help="Write the profile JSON here instead of stdout.")
    p.set_defaults(func=_cmd_assess)

    p = sub.add_parser("calibrate", help="MML-EM IRT calibration from session JSONL.")
    p.add_argument("--sessions", nargs="+", required=True, help="session JSONL paths")
    p.add_argument("--output", required=True, help="calibration.json output path")
    p.add_argument("--model", choices=("2PL", "3PL"), default="3PL")
    p.add_argument("--max-iter", type=int, default=20)
    p.add_argument("--tolerance", type=float, default=1e-4)
    p.set_defaults(func=_cmd_calibrate)

    p = sub.add_parser("reliability", help="CTT reliability + DIF from session JSONL.")
    p.add_argument("--sessions", nargs="+", required=True, help="session JSONL paths")
    p.add_argument("--dimension", help="canonical PRER-n id to narrow the analysis")
    p.add_argument("--bootstrap", type=int, default=0, help="bootstrap resamples (0 disables)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--dif-group", help="session metadata key defining the two DIF groups")
    p.set_defaults(func=_cmd_reliability)

    p = sub.add_parser("dashboard", help="Dashboard payload: latest profile + trends.")
    p.add_argument("--agent-id", required=True)
    p.add_argument("--n-trends", type=int, default=10)
    p.add_argument("--output")
    p.set_defaults(func=_cmd_dashboard)

    p = sub.add_parser("test", help="Administer the battery; print session + result.")
    p.add_argument("--agent-id", required=True)
    p.add_argument("--responses", required=True, help="JSON file {item_id: raw response}.")
    p.add_argument("--dimension", help="Narrow the battery to one canonical PRER-n.")
    p.add_argument("--no-save", action="store_true", help="Do not persist the session.")
    p.add_argument("--output")
    p.set_defaults(func=_cmd_test)

    p = sub.add_parser("norms", help="Show or update the normative baselines.")
    p.add_argument("--dimension", required=True, help="canonical PRER-n id")
    p.add_argument("--scores", help="JSON file [float, …] to append as a norm batch.")
    p.add_argument("--output")
    p.set_defaults(func=_cmd_norms)

    p = sub.add_parser("report", help="Export a psychometric report (json|csv|report).")
    p.add_argument("--agent-id", required=True)
    p.add_argument("--format", choices=("json", "csv", "report"), default="json")
    p.add_argument("--output")
    p.set_defaults(func=_cmd_report)

    p = sub.add_parser("serve", help="Run the MCP server (streamable HTTP + /health).")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=_cmd_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)  # noqa: T201 — CLI error channel
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
