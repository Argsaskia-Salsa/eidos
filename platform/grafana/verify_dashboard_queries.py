#!/usr/bin/env python3
"""Dashboard query verifier for LB-03 (task t_b9489698).

Loads platform/grafana/eidos-overview.json, extracts every panel query,
substitutes the dashboard template variables ($service/$instance/$version ->
regex All), runs each query against a Prometheus instance, and reports which
panels return data.

This is the automated form of the LB-03 acceptance criterion "dashboard loads,
shows all services, no 'No Data' panels":

  - Against the VERIFICATION stack (synthetic full-contract exporter), every
    panel must return data -> exit 0, "0 No-Data panels".
  - Against the PRODUCTION Prometheus, panels backed by metrics the live
    services have not exported yet (builds predate the exporter commits until
    the services are restarted) legitimately report No-Data; the script
    quantifies exactly which ones so the residual gap is explicit, not hidden.

Usage:
    python3 verify_dashboard_queries.py \
        [--prometheus-url http://127.0.0.1:9095] \
        [--dashboard /path/to/eidos-overview.json] \
        [--strict]   # exit 1 if ANY panel has no data
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_DASHBOARD = Path(__file__).resolve().parent / "eidos-overview.json"

VARIABLE_SUBSTITUTIONS = {
    "$service": ".*",
    "$instance": ".*",
    "$version": ".*",
}


def substitute_variables(expr: str) -> str:
    for name, value in VARIABLE_SUBSTITUTIONS.items():
        expr = expr.replace(name, value)
    return expr


def query_prometheus(base_url: str, expr: str, timeout: float = 10.0) -> list:
    url = (
        base_url.rstrip("/")
        + "/api/v1/query?"
        + urllib.parse.urlencode({"query": expr, "time": ""})
    )
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("status") != "success":
        raise RuntimeError(f"query failed: {payload.get('error', payload)}")
    return payload["data"]["result"]


def collect_queries(dashboard: dict) -> list[tuple[int, str, str]]:
    """(panel_id, panel_title, expr) for every panel target."""
    out = []
    for panel in dashboard.get("panels", []):
        pid = panel.get("id")
        title = panel.get("title", f"panel-{pid}")
        for target in panel.get("targets", []):
            expr = target.get("expr", "").strip()
            if expr:
                out.append((pid, title, expr))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prometheus-url", default="http://127.0.0.1:9095")
    parser.add_argument("--dashboard", default=str(DEFAULT_DASHBOARD))
    parser.add_argument(
        "--strict", action="store_true",
        help="exit 1 if any panel target returns no data",
    )
    args = parser.parse_args()

    dashboard = json.loads(Path(args.dashboard).read_text(encoding="utf-8"))
    queries = collect_queries(dashboard)
    print(f"dashboard: {dashboard.get('title')} (uid={dashboard.get('uid')})")
    print(f"prometheus: {args.prometheus_url}")
    print(f"panel targets to verify: {len(queries)}")
    print("-" * 72)

    no_data_panels: set[int] = set()
    panel_status: dict[int, list[str]] = {}
    for pid, title, expr in queries:
        rendered = substitute_variables(expr)
        try:
            result = query_prometheus(args.prometheus_url, rendered)
            status = f"DATA ({len(result)} series)" if result else "NO-DATA"
        except Exception as exc:  # query errors count as no-data for the criterion
            status = f"ERROR: {exc}"
            result = []
        if not result:
            no_data_panels.add(pid)
        panel_status.setdefault(pid, []).append(status)
        print(f"panel {pid:>2} | {title[:44]:<44} | {status}")

    print("-" * 72)
    print(f"panels with data: {len(dashboard.get('panels', [])) - len(no_data_panels)}"
          f" / {len(dashboard.get('panels', []))}")
    print(f"No-Data panels: {sorted(no_data_panels) if no_data_panels else 'none (criterion met)'}")

    if args.strict and no_data_panels:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())