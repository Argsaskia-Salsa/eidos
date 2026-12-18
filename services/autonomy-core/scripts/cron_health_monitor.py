#!/usr/bin/env python3
"""Eidos cron health monitor (Phase 8A operational hardening).

Checks that each configured scheduled job (systemd timer and/or crontab entry)
is still running on schedule. For every job it evaluates:

  * timer active + enabled (systemd)
  * last service run within 2x the schedule interval via journalctl
    (__REALTIME_TIMESTAMP of the newest entry) -> stale otherwise
  * overall health -> Prometheus gauge ``cron_job_health`` (1 healthy, 0
    unhealthy) with labels ``job``, ``type``, ``schedule``

Designed to run two ways:
  * systemd service + timer (persistent monitor + /metrics scrape target)
  * one-shot ``cron_health_monitor.py --check-all`` (logs each job, exits
    non-zero if any job is unhealthy)

Default monitored jobs: the eidos systemd timers
  dream-cycle, curiosity-cron, future-letters-cron, temporal-reconcile,
  prers-baseline
(extend via ``--job`` to cover the 4 Hermes cron jobs; see runbooks).

Exit codes:
  0  all jobs healthy
  1  at least one job unhealthy / stale / errored
  2  usage error
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

from aiohttp import web

DEFAULT_JOBS = [
    # (name, kind, interval_seconds, note)
    ("dream-cycle", "systemd_timer", 24 * 3600, "nightly dream cycle"),
    ("curiosity-cron", "systemd_timer", 12 * 3600, "curiosity cycle"),
    ("future-letters-cron", "systemd_timer", 6 * 3600, "future letters delivery"),
    ("temporal-reconcile", "systemd_timer", 6 * 3600, "temporal store reconciliation"),
    ("prers-baseline", "systemd_timer", 1 * 3600, "hourly PRERS baseline collection"),
]

METRICS_PORT = 9092
STALE_FACTOR = 2.0  # unhealthy if no heartbeat within factor * interval


# -------------------------------------------------------------------------- #
# Helpers
# -------------------------------------------------------------------------- #
def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def _service_last_run_epoch(name: str) -> float | None:
    """Wall-clock epoch (s) of the most recent journal entry for a service unit.

    Timer-triggered services journal each run, so the newest entry's
    ``__REALTIME_TIMESTAMP`` approximates the last run time. None when the
    service has never run / is not in the journal.
    """
    try:
        proc = _run(["journalctl", "--user", "-u", name + ".service",
                     "-n", "1", "--no-pager", "-o", "json"])
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = entry.get("__REALTIME_TIMESTAMP")
            if ts is None:
                continue
            # journalctl -o json reports microseconds since epoch
            return float(ts) / 1e6
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    return None


def _iso_from_epoch(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


# -------------------------------------------------------------------------- #
# Job probes
# -------------------------------------------------------------------------- #
def probe_systemd_timer(name: str, interval_s: float) -> dict[str, Any]:
    """Inspect a systemd --user timer via stable `show` properties.

    Healthy requires: timer active + enabled, AND a last service run within
    ``STALE_FACTOR * interval_s`` (a timer armed but not fired within 2x its
    schedule is stale — silent cron failure).
    """
    result: dict[str, Any] = {
        "name": name, "kind": "systemd_timer", "interval_seconds": interval_s,
        "healthy": False, "reason": "", "last_run_utc": None,
    }
    try:
        show = _run(["systemctl", "--user", "show", name + ".timer",
                     "--property=UnitFileState,ActiveState,SubState"])
        text = show.stdout
        state = {}
        for line in text.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                state[k.strip()] = v.strip()
        active = state.get("ActiveState", "")
        enabled = state.get("UnitFileState", "")
        sub = state.get("SubState", "")
        if active != "active":
            result["reason"] = f"timer not active (ActiveState={active} SubState={sub})"
            return result
        if enabled not in ("enabled", "static"):
            result["reason"] = f"timer not enabled (UnitFileState={enabled})"
            return result
        last_run = _service_last_run_epoch(name)
        result["last_run_utc"] = _iso_from_epoch(last_run)
        now = time.time()
        if last_run is None:
            result["reason"] = (f"timer active/enabled but the {name}.service "
                                f"has no journal entry — never ran")
            return result
        age_s = now - last_run
        stale_at = STALE_FACTOR * interval_s
        if age_s > stale_at:
            result["reason"] = (f"stale: last run {age_s:.0f}s ago "
                                f"(> 2x interval {stale_at:.0f}s)")
            return result
        result["healthy"] = True
        result["reason"] = (f"timer active/enabled, last run {age_s:.0f}s ago "
                            f"(<= 2x interval {stale_at:.0f}s)")
    except FileNotFoundError:
        result["reason"] = "systemctl not available (not a systemd session)"
    except subprocess.TimeoutExpired:
        result["reason"] = "systemctl call timed out"
    except Exception as exc:  # noqa: BLE001
        result["reason"] = f"probe error: {type(exc).__name__}: {exc}"
    return result


def probe_job(name: str, kind: str, interval_s: float) -> dict[str, Any]:
    if kind == "systemd_timer":
        return probe_systemd_timer(name, interval_s)
    return {"name": name, "kind": kind, "interval_seconds": interval_s,
            "healthy": False, "reason": f"unknown kind {kind}"}


# -------------------------------------------------------------------------- #
# Metrics exposition (re-probes on each request so values stay fresh)
# -------------------------------------------------------------------------- #
def _metrics_text(jobs: list[tuple]) -> str:
    lines = [
        "# HELP cron_job_health Cron job health (1 = healthy, 0 = unhealthy)",
        "# TYPE cron_job_health gauge",
    ]
    for name, kind, interval_s, _note in jobs:
        j = probe_job(name, kind, float(interval_s))
        val = 1 if j["healthy"] else 0
        labels = f'job="{name}",type="{kind}",schedule="{int(interval_s)}s"'
        lines.append(f"cron_job_health{{{labels}}} {val}")
    return "\n".join(lines) + "\n"


async def _metrics_handler(request: web.Request):
    jobs = request.app["jobs"]
    body = _metrics_text(jobs)
    return web.Response(body=body, content_type="text/plain; version=0.0.4")


async def _health_handler(request: web.Request):
    jobs = request.app["jobs"]
    results = [probe_job(n, k, float(i)) for n, k, i, _ in jobs]
    all_ok = all(j["healthy"] for j in results)
    return web.json_response({"healthy": all_ok, "jobs": results})


# -------------------------------------------------------------------------- #
# CLI
# -------------------------------------------------------------------------- #
def job_label(j: dict[str, Any]) -> str:
    return f'{j["name"]} ({j["kind"]}, {j["interval_seconds"]}s)'


def check_all(jobs: list[tuple], verbose: bool = True) -> int:
    results: list[dict[str, Any]] = []
    any_bad = False
    for name, kind, interval_s, _note in jobs:
        j = probe_job(name, kind, float(interval_s))
        results.append(j)
        any_bad = any_bad or (not j["healthy"])
        if verbose:
            status = "HEALTHY" if j["healthy"] else "UNHEALTHY"
            print(f"[{status}] {job_label(j)} — {j['reason']}")
    print()
    bad = sum(1 for j in results if not j["healthy"])
    print("cron health:", "ALL HEALTHY" if not any_bad else f"{bad} UNHEALTHY")
    return 1 if any_bad else 0


def parse_job_spec(spec: str) -> tuple:
    parts = spec.split(":")
    if len(parts) != 3:
        raise ValueError(f"--job needs name:kind:interval_seconds, got {spec!r}")
    return (parts[0], parts[1], float(parts[2]), "cli-added")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eidos cron health monitor")
    parser.add_argument("--check-all", action="store_true",
                        help="probe every configured job once, log, exit code")
    parser.add_argument("--metrics-port", type=int, default=METRICS_PORT,
                        help="HTTP /metrics port when run as a service")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON result with --check-all")
    parser.add_argument("--job", action="append", default=[],
                        help="add 'name:kind:interval_seconds' job (repeatable)")
    args = parser.parse_args(argv)

    jobs = list(DEFAULT_JOBS)
    for spec in args.job:
        jobs.append(parse_job_spec(spec))

    if args.check_all or args.json:
        results = [probe_job(n, k, float(i)) for n, k, i, _ in jobs]
        if args.json:
            print(json.dumps({"healthy": all(j["healthy"] for j in results),
                              "jobs": results}, indent=2))
            return 0 if all(j["healthy"] for j in results) else 1
        return check_all(jobs)

    # Persistent mode: expose /metrics and /health, re-probing each request.
    app = web.Application()
    app["jobs"] = jobs
    app.router.add_get("/metrics", _metrics_handler)
    app.router.add_get("/health", _health_handler)
    runner = web.AppRunner(app)

    async def _serve():
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", args.metrics_port)
        await site.start()
        print(f"cron_health_monitor serving :{args.metrics_port}/metrics, /health")
        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
    finally:
        asyncio.run(runner.cleanup())
    return 0


if __name__ == "__main__":
    sys.exit(main())
