#!/usr/bin/env python3
"""
Systemd Service Status Check

Verifies all critical systemd services are active and running.
"""

import subprocess
import sys
from dataclasses import dataclass


@dataclass
class SystemdService:
    name: str
    description: str = ""
    required: bool = True


SERVICES = [
    SystemdService("identity-monitor", "Identity Monitor HTTP API", True),
    SystemdService("eidos-gateway", "Eidos LLM Gateway MCP", True),
    SystemdService("future-letters", "Future Letters MCP", True),
    SystemdService("curiosity-daemon", "Curiosity Daemon MCP", True),
    SystemdService("curiosity-monitor", "Curiosity Monitor HTTP", True),
    SystemdService("autonomy-core-simple", "Autonomy Core Simple", False),
    SystemdService("curiosity-cron", "Curiosity Cron", False),
    SystemdService("eidos-led-stream", "Eidos LED Stream", False),
    SystemdService("eidos-pose-stream", "Eidos Pose Stream", False),
    SystemdService("eidos-monitors", "Eidos Monitors", False),
    SystemdService("eidos-static-files", "Eidos Static Files", False),
    SystemdService("dream-cycle", "Dream Cycle Cron", False),
    SystemdService("future-letters-cron", "Future Letters Cron", False),
    SystemdService("hermes-gateway", "Hermes Gateway", False),
    SystemdService("stackchan-gateway", "StackChan Gateway", False),
]


def check_service(service: SystemdService) -> tuple[bool, str]:
    """Check systemd service status. Returns (is_active, details)."""
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", service.name],
            capture_output=True,
            text=True,
            timeout=5
        )
        status = result.stdout.strip()
        if status == "active":
            # Get more details
            detail_result = subprocess.run(
                ["systemctl", "--user", "status", service.name, "--no-pager", "-l"],
                capture_output=True,
                text=True,
                timeout=5
            )
            # Extract memory/CPU if available
            details = "active"
            for line in detail_result.stdout.split("\n"):
                if "Memory:" in line or "CPU:" in line:
                    details += f" ({line.strip()})"
                    break
            return True, details
        else:
            return False, f"inactive ({status})"
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except Exception as e:
        return False, f"error: {e}"


def main():
    print("Systemd Services Status Check")
    print("=" * 60)

    results = []
    for svc in SERVICES:
        print(f"  Checking {svc.name}...", end=" ", flush=True)
        is_active, details = check_service(svc)
        results.append((svc, is_active, details))
        status = "✓" if is_active else "✗"
        req = "" if svc.required else " (optional)"
        print(f"{status} {details}{req}")

    print("\n" + "=" * 60)
    required_active = sum(1 for svc, active, _ in results if svc.required and active)
    required_total = sum(1 for svc in SERVICES if svc.required)
    optional_active = sum(1 for svc, active, _ in results if not svc.required and active)
    optional_total = sum(1 for svc in SERVICES if not svc.required)

    print(f"Required:   {required_active}/{required_total} active")
    print(f"Optional:   {optional_active}/{optional_total} active")

    if required_active == required_total:
        print("\n✓ All required services running")
        return 0
    else:
        print(f"\n✗ {required_total - required_active} required service(s) down")
        for svc, active, details in results:
            if svc.required and not active:
                print(f"  - {svc.name}: {details}")
        return 1


if __name__ == "__main__":
    sys.exit(main())