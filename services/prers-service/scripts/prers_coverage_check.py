#!/usr/bin/env python3
"""
PRERS Item-Bank Coverage Check — OP-04 Coverage Dashboard & Regression Guard.

Loads items.jsonl → extracts all constraint stems per item.
Loads prers_system_state.json → lists available stems from metrics.
Computes: items_with_stems / total_items, stems_covered / stems_required.
Exits 1 if coverage < 60% (CI gate).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def extract_stems_from_scoring_key(scoring_key: dict[str, Any]) -> set[str]:
    """Extract metric stems from a scoring_key using the same logic as StateResponseAdapter._stem."""
    stems: set[str] = set()
    for key in scoring_key:
        if key.startswith(("min_", "max_")):
            stems.add(key[4:])
        elif key.endswith("_range"):
            if key == "target_range":
                stems.add("value")
            else:
                stems.add(key[: -len("_range")])
        # non-constraint keys (expected/valid_options) are skipped
    return stems


def load_item_bank_stems(items_path: Path) -> dict[str, set[str]]:
    """Load items.jsonl and return mapping of item_id -> required stems."""
    item_stems: dict[str, set[str]] = {}
    with items_path.open(encoding="utf-8") as f:
        lines = [line for line in f.read().splitlines() if line.strip()]

    if not lines:
        raise ValueError(f"Item bank {items_path} is empty")

    # Skip version header
    for line in lines[1:]:
        item = json.loads(line)
        item_id = item["id"]
        scoring_key = item.get("scoring_key", {})
        stems = extract_stems_from_scoring_key(scoring_key)
        if stems:
            item_stems[item_id] = stems

    return item_stems


def load_available_stems(system_state_path: Path) -> set[str]:
    """Load prers_system_state.json and return available metric stems from metrics."""
    with system_state_path.open(encoding="utf-8") as f:
        data = json.load(f)

    metrics = data.get("metrics", {})
    return set(metrics.keys())


def compute_coverage(
    item_stems: dict[str, set[str]], available_stems: set[str]
) -> dict[str, Any]:
    """Compute coverage statistics."""
    total_items = len(item_stems)
    if total_items == 0:
        return {
            "total_items": 0,
            "items_with_stems": 0,
            "item_coverage_pct": 0.0,
            "total_required_stems": 0,
            "stems_covered": 0,
            "stem_coverage_pct": 0.0,
            "uncovered_stems": [],
            "passed": False,
        }

    # Item-level coverage: items that have at least one stem covered
    items_with_stems = 0
    all_required_stems: set[str] = set()
    uncovered_stems: set[str] = set()

    for item_id, stems in item_stems.items():
        all_required_stems.update(stems)
        covered = stems & available_stems
        if covered:
            items_with_stems += 1
        uncovered_stems.update(stems - available_stems)

    item_coverage_pct = (items_with_stems / total_items) * 100
    stem_coverage_pct = (
        (len(all_required_stems) - len(uncovered_stems)) / len(all_required_stems) * 100
        if all_required_stems
        else 0.0
    )

    return {
        "total_items": total_items,
        "items_with_stems": items_with_stems,
        "item_coverage_pct": round(item_coverage_pct, 2),
        "total_required_stems": len(all_required_stems),
        "stems_covered": len(all_required_stems) - len(uncovered_stems),
        "stem_coverage_pct": round(stem_coverage_pct, 2),
        "uncovered_stems": sorted(uncovered_stems),
        "passed": stem_coverage_pct >= 60.0,
    }


def main() -> int:
    # Default paths
    items_path = Path("/home/erika/projects/eidos/services/prers-service/config/items.jsonl")
    system_state_path = Path("/home/erika/.local/share/eidos/prers_system_state.json")

    # Allow override via env
    import os

    if env_items := os.environ.get("PRERS_ITEMS_PATH"):
        items_path = Path(env_items)
    if env_state := os.environ.get("PRERS_SYSTEM_STATE_PATH"):
        system_state_path = Path(env_state)

    print(f"Loading item bank from: {items_path}")
    print(f"Loading system state from: {system_state_path}")

    if not items_path.exists():
        print(f"ERROR: Item bank not found at {items_path}", file=sys.stderr)
        return 1

    if not system_state_path.exists():
        print(f"ERROR: System state not found at {system_state_path}", file=sys.stderr)
        return 1

    # Load data
    item_stems = load_item_bank_stems(items_path)
    available_stems = load_available_stems(system_state_path)

    # Compute coverage
    result = compute_coverage(item_stems, available_stems)

    # Output results
    print("\n" + "=" * 60)
    print("PRERS ITEM-BANK COVERAGE REPORT")
    print("=" * 60)
    print(f"Total items (with stems):     {result['total_items']}")
    print(f"Items with ≥1 stem covered:   {result['items_with_stems']}")
    print(f"Item-level coverage:          {result['item_coverage_pct']:.2f}%")
    print(f"Total required stems:         {result['total_required_stems']}")
    print(f"Stems covered:                {result['stems_covered']}")
    print(f"Stem-level coverage:          {result['stem_coverage_pct']:.2f}%")

    if result["uncovered_stems"]:
        print(f"\nUncovered stems ({len(result['uncovered_stems'])}):")
        for stem in result["uncovered_stems"]:
            print(f"  - {stem}")
    else:
        print("\nAll stems covered!")

    print("=" * 60)
    status = "✓ PASS" if result["passed"] else "✗ FAIL"
    print(f"Gate (stem coverage ≥ 60%):   {status}")
    print("=" * 60)

    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())