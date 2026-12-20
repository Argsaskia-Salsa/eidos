#!/usr/bin/env python3
"""
Eidos Cron Health Monitor — Phase 8A (migrated).

Watches the six scheduled cron jobs and exposes their health as a Prometheus
gauge ``cron_job_health`` (1 = healthy, 0 = unhealthy).

For every configured job the monitor evaluates:

  * heartbeat freshness — last run timestamp within ``2x`` the schedule
    interval (a job that stops running is a silent failure)
  * last exit code — non-zero = unhealthy
  * timeout — last run exceeded the expected duration

Designed to run two ways:

  * systemd service + timer (persistent monitor + /metrics scrape target)
  * one-shot ``--check-all`` (probes every job once, logs alerts, exits
    non-zero if any job is unhealthy)

Metric labels: ``job_name``, ``schedule``, ``last_run_timestamp``,
``last_exit_code``.

Default monitored jobs (the six Phase 8A cron jobs):

  1. coupling-architecture-tick        — 20 * * * *  → coupling_tick_wrapped.py
  2. coupling-architecture-tick-action — */15 * * * * → coupling_tick_action_wrapped.py
  3. intrinsic-desire-engine           — 0 */6 * * *  → intrinsic_desire_wrapped.py
  4. coupling-architecture-dream       — 0 6 * * *    → dream_cron_wrapped.py
  5. prers-baseline-collector          — systemd timer (hourly + 5min random)
  6. prers-baseline-collector.service  — systemd service (hourly)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

HEARTBEAT_DIR = Path.home() / ".hermes" / "logs" / "cron_health"
ALERTS_LOG = HEARTBEAT_DIR / "cron_health_alerts.log"

METRICS_PORT = 9092
STALE_FACTOR = 2.0  # unhealthy if no heartbeat within factor * interval

# Cron schedule -> interval seconds (for the staleness rule).
# Used as a human-readable reference; interval_seconds is the source of truth.
CRON_INTERVALS = {
    "20 * * * *": 20 * 60,
    "*/15 * * * *": 15 * 60,
    "0 */6 * * *": 6 * 3600,
    "0 6 * * *": 24 * 3600,
    "hourly": 1 * 3600,
}


@dataclass
class JobSpec:
    """A single scheduled job the monitor watches."""

    name: str  # label value for job_name
    schedule: str  # label value for schedule (cron string)
    interval_seconds: float  # staleness threshold basis
    kind: str  # crontab | systemd_timer | systemd_service
    heartbeat: str | None = None  # heartbeat file base name (crontab jobs)
    unit: str | None = None  # systemd unit name (systemd jobs)
    timeout_seconds: float = 300.0  # expected max run duration
    note: str = ""


DEFAULT_JOBS: list[JobSpec] = [
    JobSpec(
        name="coupling-architecture-tick",
        schedule="20 * * * *",
        interval_seconds=20 * 60,
        kind="crontab",
        heartbeat="coupling-architecture-tick",
        timeout_seconds=5 * 60,
        note="hourly autonomous tick (coupling_tick_wrapped.py)",
    ),
    JobSpec(
        name="coupling-architecture-tick-action",
        schedule="*/15 * * * *",
        interval_seconds=15 * 60,
        kind="crontab",
        heartbeat="coupling-architecture-tick-action",
        timeout_seconds=5 * 60,
        note="action-enabled tick every 15 min (coupling_tick_action_wrapped.py)",
    ),
    JobSpec(
        name="intrinsic-desire-engine",
        schedule="0 */6 * * *",
        interval_seconds=6 * 3600,
        kind="crontab",
        heartbeat="intrinsic-desire-engine",
        timeout_seconds=10 * 60,
        note="intrinsic desire generation every 6 h (intrinsic_desire_wrapped.py)",
    ),
    JobSpec(
        name="coupling-architecture-dream",
        schedule="0 6 * * *",
        interval_seconds=24 * 3600,
        kind="crontab",
        heartbeat="coupling-architecture-dream",
        timeout_seconds=30 * 60,
        note="nightly dream cycle at 06:00 (dream_cron_wrapped.py)",
    ),
    JobSpec(
        name="prers-baseline-collector",
        schedule="hourly (+5min random)",
        interval_seconds=1 * 3600,
        kind="systemd_timer",
        unit="prers-baseline.timer",
        timeout_seconds=15 * 60,
        note="hourly PRERS baseline collection (systemd timer)",
    ),
    JobSpec(
        name="prers-baseline-collector.service",
        schedule="hourly",
        interval_seconds=1 * 3600,
        kind="systemd_service",
        unit="prers-baseline.service",
        timeout_seconds=15 * 60,
        note="hourly PRERS baseline collection (systemd service)",
    ),
]

METRIC_NAME = "cron_job_health"

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def _now() -> float:
    return time.time()


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _parse_iso(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (ValueError, TypeError):
        return None


def _prom_escape(value: str) -> str:
    """Escape a label value for the Prometheus text exposition format."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _heartbeat_path(job_name: str) -> Path:
    return HEARTBEAT_DIR / f"{job_name}.heartbeat.json"


def _read_heartbeat(job_name: str) -> dict[str, Any] | None:
    path = _heartbeat_path(job_name)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _service_last_run_epoch(name: str) -> float | None:
    """Wall-clock epoch (s) of the most recent journal entry for a service unit."""
    try:
        proc = _run(
            [
                "journalctl",
                "--user",
                "-u",
                name,
                "-n",
                "1",
                "--no-pager",
                "-o",
                "json",
            ]
        )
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


def _systemctl_show(unit: str, *properties: str) -> dict[str, str]:
    """Run `systemctl --user show <unit> --property=...` and parse key=value."""
    try:
        proc = _run(
            [
                "systemctl",
                "--user",
                "show",
                unit,
                f"--property={','.join(properties)}",
            ]
        )
        state: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                state[k.strip()] = v.strip()
        return state
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return {}


# --------------------------------------------------------------------------- #
# Job probes
# --------------------------------------------------------------------------- #


def _empty_probe(spec: JobSpec, reason: str, healthy: bool = False) -> dict[str, Any]:
    return {
        "name": spec.name,
        "kind": spec.kind,
        "schedule": spec.schedule,
        "interval_seconds": spec.interval_seconds,
        "healthy": healthy,
        "reason": reason,
        "last_run_timestamp": None,
        "last_exit_code": None,
        "alert": None,
    }


def probe_crontab(spec: JobSpec) -> dict[str, Any]:
    """Inspect a crontab-driven job via its heartbeat file.

    Each wrapped cron script writes ``<heartbeat>.heartbeat.json`` containing
    ``timestamp``, ``exit_code`` and ``duration_sec`` after every run.
    """
    result = _empty_probe(spec, "")
    now = _now()
    stale_at = STALE_FACTOR * spec.interval_seconds

    hb = _read_heartbeat(spec.heartbeat or spec.name)
    if hb is None:
        result["healthy"] = False
        result["reason"] = (
            f"no heartbeat file for {spec.heartbeat or spec.name} — job never ran "
            f"or heartbeat writer missing"
        )
        result["alert"] = (
            f"MISSED HEARTBEAT: {spec.name} has never written a heartbeat file "
            f"(interval {spec.interval_seconds:.0f}s)"
        )
        return result

    ts = hb.get("timestamp")
    exit_code = hb.get("exit_code")
    duration = hb.get("duration_sec")

    result["last_exit_code"] = exit_code
    if ts is not None:
        last_run = _parse_iso(ts)
        result["last_run_timestamp"] = ts
        if last_run is not None:
            age = now - last_run
            if age > stale_at:
                result["healthy"] = False
                result["reason"] = (
                    f"stale heartbeat: last run {age:.0f}s ago "
                    f"(> 2x interval {stale_at:.0f}s)"
                )
                result["alert"] = (
                    f"MISSED HEARTBEAT: {spec.name} last ran {age:.0f}s ago "
                    f"(schedule every {spec.interval_seconds:.0f}s)"
                )
                return result

    # A fresh heartbeat but a non-zero exit code is still unhealthy.
    if exit_code is not None and exit_code != 0:
        result["healthy"] = False
        result["reason"] = f"non-zero exit code {exit_code} on last run"
        result["alert"] = (
            f"NON-ZERO EXIT: {spec.name} exited with code {exit_code}"
        )
        return result

    if duration is not None and duration > spec.timeout_seconds:
        result["healthy"] = False
        result["reason"] = (
            f"timeout: last run {duration:.0f}s (> {spec.timeout_seconds:.0f}s limit)"
        )
        result["alert"] = (
            f"TIMEOUT: {spec.name} ran {duration:.0f}s (limit {spec.timeout_seconds:.0f}s)"
        )
        return result

    result["healthy"] = True
    result["reason"] = "heartbeat fresh, exit code 0, within timeout"
    return result


def probe_systemd_timer(spec: JobSpec) -> dict[str, Any]:
    """Inspect a systemd --user timer via stable `show` properties + journalctl.

    Healthy requires: timer active + enabled AND the triggered service ran
    within ``2x`` the schedule interval.
    """
    result = _empty_probe(spec, "")
    service = spec.unit.replace(".timer", ".service") if spec.unit else spec.name
    now = _now()
    stale_at = STALE_FACTOR * spec.interval_seconds

    state = _systemctl_show(spec.unit, "UnitFileState", "ActiveState", "SubState")
    active = state.get("ActiveState", "")
    enabled = state.get("UnitFileState", "")
    sub = state.get("SubState", "")

    if active != "active":
        result["healthy"] = False
        result["reason"] = (
            f"timer not active (ActiveState={active} SubState={sub})"
        )
        result["alert"] = (
            f"MISSED HEARTBEAT: {spec.name} timer is not active"
        )
        return result
    if enabled not in ("enabled", "static"):
        result["healthy"] = False
        result["reason"] = f"timer not enabled (UnitFileState={enabled})"
        result["alert"] = f"MISSED HEARTBEAT: {spec.name} timer is not enabled"
        return result

    last_run = _service_last_run_epoch(service)
    result["last_run_timestamp"] = _iso(last_run)
    if last_run is None:
        result["healthy"] = False
        result["reason"] = (
            f"timer active/enabled but {service} has no journal entry — never ran"
        )
        result["alert"] = (
            f"MISSED HEARTBEAT: {spec.name} service has never run"
        )
        return result

    age = now - last_run
    if age > stale_at:
        result["healthy"] = False
        result["reason"] = (
            f"stale: last run {age:.0f}s ago (> 2x interval {stale_at:.0f}s)"
        )
        result["alert"] = (
            f"MISSED HEARTBEAT: {spec.name} last ran {age:.0f}s ago "
            f"(schedule every {spec.interval_seconds:.0f}s)"
        )
        return result

    # Last-run exit code via the service's Result property.
    result_state = _systemctl_show(service, "Result")
    result_value = result_state.get("Result", "")
    if result_value == "failed":
        result["healthy"] = False
        result["last_exit_code"] = 1
        result["reason"] = "last service run failed (Result=failed)"
        result["alert"] = f"NON-ZERO EXIT: {spec.name} service last run failed"
        return result
    if result_value in ("success", "done"):
        result["last_exit_code"] = 0
    else:
        result["last_exit_code"] = None

    result["healthy"] = True
    result["reason"] = (
        f"timer active/enabled, last run {age:.0f}s ago "
        f"(<= 2x interval {stale_at:.0f}s)"
    )
    return result


def probe_systemd_service(spec: JobSpec) -> dict[str, Any]:
    """Inspect a systemd --user service (the baseline collector itself)."""
    result = _empty_probe(spec, "")
    now = _now()
    stale_at = STALE_FACTOR * spec.interval_seconds

    state = _systemctl_show(spec.unit, "ActiveState", "SubState", "Result")
    active = state.get("ActiveState", "")
    result_value = state.get("Result", "")

    # Last run outcome (exit code proxy).
    if result_value == "failed":
        result["healthy"] = False
        result["last_exit_code"] = 1
        result["reason"] = "last run failed (Result=failed)"
        result["alert"] = f"NON-ZERO EXIT: {spec.name} last run failed"
        return result
    if result_value in ("success", "done"):
        result["last_exit_code"] = 0
    else:
        result["last_exit_code"] = None

    last_run = _service_last_run_epoch(spec.unit)
    result["last_run_timestamp"] = _iso(last_run)
    if last_run is None:
        result["healthy"] = False
        result["reason"] = f"{spec.unit} has no journal entry — never ran"
        result["alert"] = f"MISSED HEARTBEAT: {spec.name} has never run"
        return result

    age = now - last_run
    if age > stale_at:
        result["healthy"] = False
        result["reason"] = (
            f"stale: last run {age:.0f}s ago (> 2x interval {stale_at:.0f}s)"
        )
        result["alert"] = (
            f"MISSED HEARTBEAT: {spec.name} last ran {age:.0f}s ago "
            f"(schedule every {spec.interval_seconds:.0f}s)"
        )
        return result

    result["healthy"] = True
    result["reason"] = (
        f"last run {age:.0f}s ago (<= 2x interval {stale_at:.0f}s)"
    )
    return result


def probe_job(spec: JobSpec) -> dict[str, Any]:
    if spec.kind == "crontab":
        return probe_crontab(spec)
    if spec.kind == "systemd_timer":
        return probe_systemd_timer(spec)
    if spec.kind == "systemd_service":
        return probe_systemd_service(spec)
    return _empty_probe(spec, f"unknown kind {spec.kind}")


# --------------------------------------------------------------------------- #
# Alerting
# --------------------------------------------------------------------------- #


def _log_alert(message: str) -> None:
    """Append an alert to the alerts log (never raises)."""
    try:
        HEARTBEAT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with open(ALERTS_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp}  {message}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Metrics exposition (re-probes on each request so values stay fresh)
# --------------------------------------------------------------------------- #


def _metrics_text(specs: list[JobSpec]) -> str:
    lines = [
        f"# HELP {METRIC_NAME} Cron job health (1 = healthy, 0 = unhealthy)",
        f"# TYPE {METRIC_NAME} gauge",
    ]
    for spec in specs:
        probe = probe_job(spec)
        val = 1 if probe["healthy"] else 0
        last_run = probe["last_run_timestamp"] or ""
        exit_code = (
            probe["last_exit_code"]
            if probe["last_exit_code"] is not None
            else -1
        )
        labels = (
            f'job_name="{_prom_escape(spec.name)}",'
            f'schedule="{_prom_escape(spec.schedule)}",'
            f'last_run_timestamp="{_prom_escape(last_run)}",'
            f'last_exit_code="{exit_code}"'
        )
        lines.append(f"{METRIC_NAME}{{{labels}}} {val}")
    return "\n".join(lines) + "\n"


async def _metrics_handler(request: web.Request):
    specs = request.app["jobs"]
    body = _metrics_text(specs)
    return web.Response(body=body, content_type="text/plain; version=0.0.4")


async def _health_handler(request: web.Request):
    specs = request.app["jobs"]
    results = [probe_job(s) for s in specs]
    all_ok = all(r["healthy"] for r in results)
    return web.json_response({"healthy": all_ok, "jobs": results})


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _job_label(spec: JobSpec) -> str:
    return f'{spec.name} ({spec.kind}, every {spec.interval_seconds:.0f}s)'


def check_all(specs: list[JobSpec], verbose: bool = True) -> int:
    results: list[dict[str, Any]] = []
    any_bad = False
    for spec in specs:
        probe = probe_job(spec)
        results.append(probe)
        if not probe["healthy"]:
            any_bad = True
            if probe["alert"]:
                _log_alert(probe["alert"])
        if verbose:
            status = "HEALTHY" if probe["healthy"] else "UNHEALTHY"
            ts = probe["last_run_timestamp"] or "never"
            ec = probe["last_exit_code"] if probe["last_exit_code"] is not None else "n/a"
            print(
                f"[{status}] {_job_label(spec)} — {probe['reason']}"
                f" (last_run={ts}, exit_code={ec})"
            )
    if verbose:
        print()
        bad = sum(1 for r in results if not r["healthy"])
        print(
            "cron health:",
            "ALL HEALTHY" if not any_bad else f"{bad} UNHEALTHY",
        )
    return 1 if any_bad else 0


def parse_job_spec(spec: str) -> JobSpec:
    """Parse a ``name:kind:interval_seconds`` CLI job addition."""
    parts = spec.split(":")
    if len(parts) != 3:
        raise ValueError(
            f"--job needs name:kind:interval_seconds, got {spec!r}"
        )
    return JobSpec(
        name=parts[0],
        schedule="cli-added",
        interval_seconds=float(parts[2]),
        kind=parts[1],
        timeout_seconds=300.0,
        note="cli-added",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eidos cron health monitor")
    parser.add_argument(
        "--check-all",
        action="store_true",
        help="probe every configured job once, log alerts, exit code",
    )
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=METRICS_PORT,
        help="HTTP /metrics port when run as a service",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit JSON result with --check-all",
    )
    parser.add_argument(
        "--job",
        action="append",
        default=[],
        help="add 'name:kind:interval_seconds' job (repeatable)",
    )
    args = parser.parse_args(argv)

    specs = list(DEFAULT_JOBS)
    for spec_str in args.job:
        specs.append(parse_job_spec(spec_str))

    if args.check_all or args.json:
        results = [probe_job(s) for s in specs]
        if args.json:
            print(
                json.dumps(
                    {
                        "healthy": all(r["healthy"] for r in results),
                        "jobs": results,
                    },
                    indent=2,
                )
            )
            return 0 if all(r["healthy"] for r in results) else 1
        return check_all(specs)

    # Persistent mode: expose /metrics and /health, re-probing each request.
    app = web.Application()
    app["jobs"] = specs
    app.router.add_get("/metrics", _metrics_handler)
    app.router.add_get("/health", _health_handler)
    runner = web.AppRunner(app)

    async def _serve() -> None:
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", args.metrics_port)
        await site.start()
        print(
            f"cron_health_monitor serving :{args.metrics_port}/metrics, /health"
        )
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
        try:
            asyncio.run(runner.cleanup())
        except RuntimeError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
