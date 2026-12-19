#!/usr/bin/env python3
"""Gateway health-check CLI — eidos-gateway operational probe.

Phase 8B port (adapted) of coupling-architecture ``scripts/test_llm_endpoint.py``.
The legacy script probed the upstream OpenRouter endpoint directly from .env;
in eidos the gateway owns provider routing, so the operational check targets
the eidos-gateway service endpoints (``/health``, ``/metrics``) and — with
``--upstream`` — the upstream provider (``GET <base>/models``) for legacy
parity.

Usage::

    python scripts/health_check.py [--url http://localhost:8768]
        [--timeout 5.0] [--upstream] [--json]

Upstream mode reads ``OPENROUTER_API_KEY`` / ``OPENROUTER_BASE_URL`` from the
environment (never printed in full).

Exit codes: 0 healthy, 1 unhealthy, 2 configuration error (e.g. --upstream
without the required env vars).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_GATEWAY_URL = "http://localhost:8768"
DEFAULT_TIMEOUT = 5.0


def fetch_json(url: str, timeout: float = DEFAULT_TIMEOUT) -> tuple[int, dict | None, str | None]:
    """GET ``url`` and parse a JSON body.

    Returns ``(status, data, error)``:

    * ``status`` — HTTP status code, or ``0`` for connection-level failures.
    * ``data`` — parsed JSON body, or ``None`` when the body is not JSON.
    * ``error`` — human-readable failure description, or ``None``.
    """
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}: {exc.reason}"
    except (urllib.error.URLError, OSError) as exc:
        return 0, None, str(exc)

    try:
        return status, json.loads(body), None
    except json.JSONDecodeError:
        return status, None, None


def check_gateway(base_url: str, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Probe the gateway ``/health`` and ``/metrics`` endpoints."""
    base = base_url.rstrip("/")
    health_status, health_data, health_err = fetch_json(f"{base}/health", timeout=timeout)
    metrics_status, _metrics_data, metrics_err = fetch_json(f"{base}/metrics", timeout=timeout)

    healthy = health_status == 200
    error = health_err or metrics_err
    return {
        "healthy": healthy,
        "health_status": health_status,
        "metrics_status": metrics_status,
        "health": health_data,
        "error": error,
    }


def check_upstream(
    base_url: str, api_key: str, timeout: float = DEFAULT_TIMEOUT
) -> dict[str, Any]:
    """Probe the upstream provider ``GET <base>/models`` (legacy parity)."""
    url = f"{base_url.rstrip('/')}/models"
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": f"HTTP {exc.code}: {exc.reason}"}
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "status": 0, "error": str(exc)}

    try:
        data = json.loads(body)
        models = data.get("data") if isinstance(data, dict) else None
        return {"ok": status == 200, "status": status, "error": None, "models": models}
    except json.JSONDecodeError:
        return {"ok": False, "status": status, "error": "non-JSON response"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="eidos-gateway health check")
    parser.add_argument("--url", default=DEFAULT_GATEWAY_URL, help="Gateway base URL")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="Per-request timeout (s)"
    )
    parser.add_argument(
        "--upstream",
        action="store_true",
        help="Also probe the upstream provider (OPENROUTER_* env required)",
    )
    parser.add_argument("--json", action="store_true", help="Emit the report as JSON")
    args = parser.parse_args(argv)

    # Validate upstream config BEFORE any network call (fail fast, exit 2).
    upstream_cfg: dict[str, str] = {}
    if args.upstream:
        api_key = os.environ.get("OPENROUTER_API_KEY", "")
        base = os.environ.get("OPENROUTER_BASE_URL", "")
        if not api_key or not base:
            print(
                "error: --upstream requires OPENROUTER_API_KEY and "
                "OPENROUTER_BASE_URL in the environment",
                file=sys.stderr,
            )
            return 2
        upstream_cfg = {"api_key": api_key, "base": base}

    report = check_gateway(args.url, timeout=args.timeout)
    if upstream_cfg:
        report["upstream"] = check_upstream(
            upstream_cfg["base"], upstream_cfg["api_key"], timeout=args.timeout
        )
        report["healthy"] = bool(report["healthy"] and report["upstream"]["ok"])

    if args.json:
        # Redact the key material if present (defensive: never in this report).
        print(json.dumps(report, indent=2, default=str))
    else:
        state = "healthy" if report["healthy"] else "UNHEALTHY"
        print(
            f"gateway {args.url}: {state} "
            f"(health={report['health_status']}, metrics={report['metrics_status']})"
        )
        if report.get("error"):
            print(f"  error: {report['error']}")
        if "upstream" in report:
            up = report["upstream"]
            print(f"  upstream: ok={up['ok']} status={up['status']}")
            if up.get("error"):
                print(f"  upstream error: {up['error']}")

    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_GATEWAY_URL",
    "DEFAULT_TIMEOUT",
    "check_gateway",
    "check_upstream",
    "fetch_json",
    "main",
]