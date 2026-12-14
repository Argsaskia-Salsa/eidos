#!/usr/bin/env python3
"""
Eidos Services Health Check / Smoke Test Suite

Verifies all critical services are running and responding correctly.
Run: python scripts/health_check.py [--verbose] [--service SERVICE_NAME]

Services checked:
- identity-monitor (8776) - HTTP API + debug UI
- eidos-gateway (8768) - LLM Gateway MCP
- future-letters (8786) - MCP server
- hindsight (8888) - Memory API
- curiosity-daemon (8790) - MCP
- curiosity-monitor (8791) - HTTP + MCP proxy
- autonomy-core (8789) - HTTP /health (monitor WebSocket port 8788 + 1)
"""

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx


@dataclass
class ServiceCheck:
    name: str
    url: str
    endpoint: str
    method: str = "GET"
    payload: Optional[dict] = None
    expected_status: int = 200
    timeout: float = 10.0
    description: str = ""

    async def run(self, client: httpx.AsyncClient) -> "CheckResult":
        start = time.perf_counter()
        try:
            if self.method == "GET":
                resp = await client.get(f"{self.url}{self.endpoint}", timeout=self.timeout)
            else:
                resp = await client.post(f"{self.url}{self.endpoint}", json=self.payload, timeout=self.timeout)

            elapsed_ms = (time.perf_counter() - start) * 1000
            success = resp.status_code == self.expected_status

            details = ""
            if success:
                try:
                    data = resp.json()
                    if "status" in data:
                        details = f"status={data['status']}"
                    elif "version" in data:
                        details = f"version={data['version']}"
                except Exception:
                    pass
            else:
                details = f"HTTP {resp.status_code}: {resp.text[:100]}"

            return CheckResult(
                service=self.name,
                success=success,
                elapsed_ms=elapsed_ms,
                details=details,
                description=self.description
            )
        except httpx.TimeoutException:
            return CheckResult(
                service=self.name,
                success=False,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                details="Timeout",
                description=self.description
            )
        except httpx.ConnectError:
            return CheckResult(
                service=self.name,
                success=False,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                details="Connection refused",
                description=self.description
            )
        except Exception as e:
            return CheckResult(
                service=self.name,
                success=False,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                details=f"Error: {type(e).__name__}: {e}",
                description=self.description
            )


@dataclass
class CheckResult:
    service: str
    success: bool
    elapsed_ms: float
    details: str
    description: str = ""


SERVICES = [
    ServiceCheck(
        name="identity-monitor",
        url="http://localhost:8776",
        endpoint="/health",
        description="Identity Monitor HTTP API"
    ),
    ServiceCheck(
        name="identity-monitor-debug",
        url="http://localhost:8776",
        endpoint="/debug/identity_monitor.html",
        expected_status=200,
        description="Identity Monitor Debug UI"
    ),
    ServiceCheck(
        name="identity-monitor-api",
        url="http://localhost:8776",
        endpoint="/api/identity",
        description="Identity Monitor API endpoint"
    ),
    ServiceCheck(
        name="eidos-gateway",
        url="http://localhost:8768",
        endpoint="/health",
        description="Eidos LLM Gateway MCP"
    ),
    ServiceCheck(
        name="future-letters",
        url="http://localhost:8786",
        endpoint="/mcp",
        method="POST",
        payload={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
        expected_status=200,
        description="Future Letters MCP"
    ),
    ServiceCheck(
        name="hindsight",
        url="http://localhost:8888",
        endpoint="/health",
        description="Hindsight Memory API"
    ),
    ServiceCheck(
        name="hindsight-banks",
        url="http://localhost:8888",
        endpoint="/v1/default/banks",
        description="Hindsight Banks list"
    ),
    ServiceCheck(
        name="curiosity-daemon",
        url="http://localhost:8790",
        endpoint="/mcp",
        method="POST",
        payload={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
        expected_status=200,
        description="Curiosity Daemon MCP"
    ),
    ServiceCheck(
        name="curiosity-monitor",
        url="http://localhost:8791",
        endpoint="/health",
        description="Curiosity Monitor HTTP"
    ),
    ServiceCheck(
        name="curiosity-monitor-debug",
        url="http://localhost:8791",
        endpoint="/debug/curiosity.html",
        expected_status=200,
        description="Curiosity Monitor Debug UI"
    ),
    ServiceCheck(
        name="autonomy-core",
        url="http://localhost:8789",
        endpoint="/health",
        description="Autonomy Core HTTP health (monitor WS port 8788 + 1)"
    ),
]


async def run_checks(services: list[ServiceCheck], verbose: bool = False) -> list[CheckResult]:
    results = []
    async with httpx.AsyncClient(timeout=10.0) as client:
        for svc in services:
            if verbose:
                print(f"  Checking {svc.name}...", end=" ", flush=True)
            result = await svc.run(client)
            results.append(result)
            if verbose:
                status = "✓" if result.success else "✗"
                print(f"{status} ({result.elapsed_ms:.0f}ms) {result.details}")
    return results


def print_summary(results: list[CheckResult], verbose: bool = False) -> int:
    total = len(results)
    passed = sum(1 for r in results if r.success)
    failed = total - passed

    print(f"\n{'='*60}")
    print(f"HEALTH CHECK SUMMARY: {passed}/{total} passed, {failed} failed")
    print(f"{'='*60}")

    for r in results:
        status = "✓ PASS" if r.success else "✗ FAIL"
        desc = f" - {r.description}" if r.description else ""
        print(f"  {status} | {r.service:<25} | {r.elapsed_ms:>6.0f}ms | {r.details}{desc}")

    if failed > 0:
        print(f"\n⚠ {failed} service(s) failing:")
        for r in results:
            if not r.success:
                print(f"  - {r.service}: {r.details}")

    return 0 if failed == 0 else 1


async def main():
    parser = argparse.ArgumentParser(description="Eidos Services Health Check")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    parser.add_argument("--service", help="Check only specific service")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    services = SERVICES
    if args.service:
        services = [s for s in services if s.name == args.service]
        if not services:
            print(f"Unknown service: {args.service}")
            print(f"Available: {[s.name for s in SERVICES]}")
            return 1

    if not args.json:
        print("Eidos Services Health Check")
        print("="*60)

    results = await run_checks(services, verbose=args.verbose)

    if args.json:
        output = {
            "timestamp": time.time(),
            "total": len(results),
            "passed": sum(1 for r in results if r.success),
            "failed": sum(1 for r in results if not r.success),
            "results": [
                {
                    "service": r.service,
                    "success": r.success,
                    "elapsed_ms": r.elapsed_ms,
                    "details": r.details,
                    "description": r.description
                }
                for r in results
            ]
        }
        print(json.dumps(output, indent=2))
        return 0 if all(r.success for r in results) else 1

    return print_summary(results, verbose=args.verbose)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))