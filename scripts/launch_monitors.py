#!/usr/bin/env python3
"""
Launch monitoring dashboards for Eidos services.
Opens browser tabs for all available debug/monitoring HTML pages.
"""

import webbrowser
import time
import sys
import requests
from typing import List, Tuple

# Dashboard configurations: (name, url, service_port)
DASHBOARDS: List[Tuple[str, str, int]] = [
    ("Reflexd Event Monitor", "http://localhost:8770/tests/debug/event_monitor.html", 8770),
    ("Pose Stream Monitor", "http://localhost:8774/tests/debug/pose_monitor.html", 8774),
    ("Identity Service Monitor", "http://localhost:8776/debug/identity_monitor.html", 8776),
    ("Future Letters Monitor", "http://localhost:8784/debug/future_letters_monitor.html", 8784),
    # Add more as they become available
]

def check_service(port: int, timeout: float = 2.0) -> bool:
    """Check if a service is responding on the given port."""
    try:
        response = requests.get(f"http://localhost:{port}/health", timeout=timeout)
        return response.status_code == 200
    except Exception:
        return False

def wait_for_services(max_wait: int = 30, interval: float = 1.0) -> dict:
    """Wait for all services to become available."""
    print("Waiting for services to be ready...")
    start = time.time()
    results = {}
    
    for name, url, port in DASHBOARDS:
        results[port] = False
    
    while time.time() - start < max_wait:
        all_ready = True
        for name, url, port in DASHBOARDS:
            if not results[port]:
                if check_service(port):
                    results[port] = True
                    print(f"  ✓ {name} (port {port}) is ready")
                else:
                    all_ready = False
        
        if all_ready:
            break
        
        time.sleep(interval)
    
    return results

def open_dashboards(results: dict, open_all: bool = False) -> None:
    """Open browser tabs for available dashboards."""
    for name, url, port in DASHBOARDS:
        if results.get(port) or open_all:
            print(f"Opening: {name} -> {url}")
            webbrowser.open_new_tab(url)
            time.sleep(0.5)  # Small delay between tabs
        else:
            print(f"Skipping: {name} (service on port {port} not ready)")

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Launch Eidos monitoring dashboards")
    parser.add_argument("--wait", action="store_true", help="Wait for services to be ready before opening")
    parser.add_argument("--max-wait", type=int, default=30, help="Max seconds to wait for services")
    parser.add_argument("--force", action="store_true", help="Open all dashboards regardless of service status")
    parser.add_argument("--list", action="store_true", help="List available dashboards and exit")
    args = parser.parse_args()
    
    if args.list:
        print("Available dashboards:")
        for name, url, port in DASHBOARDS:
            print(f"  - {name}: {url} (service port {port})")
        return
    
    if args.wait:
        results = wait_for_services(max_wait=args.max_wait)
    else:
        # Quick check
        results = {}
        for name, url, port in DASHBOARDS:
            results[port] = check_service(port, timeout=1.0)
    
    open_dashboards(results, open_all=args.force)

if __name__ == "__main__":
    main()
