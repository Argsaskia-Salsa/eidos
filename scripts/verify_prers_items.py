#!/usr/bin/env python3
"""Per-item PRERS verification against the live tick feed.

Answers "are the PRER-N dimensions working?" with evidence: runs the REAL
scoring path (prers_service.items + dashboard.StateResponseAdapter +
scoring._score_against_key) against the tick-pushed system-state snapshot
(~/.local/share/eidos/prers_system_state.json), then compares per-dimension
means with the live /api/prers values served by the metrics dashboard.

Per item it reports: producer present? constraint evaluation, item score.
Per dimension: mean score, scorable items, live value, and a status:
  FULL               all items satisfied
  WORKING            at least one satisfied item (partial credit possible)
  PARTIAL-FAIL       scorable items exist but constraints unmet (honest 0)
  DEAD (honest 0)    no scorable items -- absent metrics are never fabricated

Usage (from repo root, any python with prers_service importable via the
sys.path bootstrap below):
    python scripts/verify_prers_items.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "prers-service" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "autonomy-core" / "src"))

from prers_service.dashboard import StateResponseAdapter  # noqa: E402
from prers_service.items import get_item_bank  # noqa: E402
from prers_service.scoring import _score_against_key  # noqa: E402
from autonomy_core.prers_producers import PRODUCERS  # noqa: E402

SNAPSHOT = Path.home() / ".local" / "share" / "eidos" / "prers_system_state.json"
DASHBOARD_API = "http://127.0.0.1:8798/api/prers"

# Build a set of producer metric names for triage
PRODUCER_NAMES = {name for name, _ in PRODUCERS}


def main() -> None:
    snap = json.loads(SNAPSHOT.read_text())
    metrics = snap["metrics"]
    print(f"snapshot: tick_count={snap['tick_count']} built_at={snap['built_at']}")
    print(f"feed keys ({len(metrics)}): {sorted(metrics.keys())}\n")

    bank = get_item_bank()
    adapter = StateResponseAdapter(system_state=metrics, coupling_state=None)

    by_dim: dict[str, list[tuple[str, float, bool]]] = defaultdict(list)
    rows = []
    for item in bank:
        dim = str(item.dimension.value)  # e.g. "PRER-1"
        try:
            resp = adapter(item)
        except Exception as e:  # noqa: BLE001
            resp = None
            print(f"  !! adapter error {item.id}: {e}")
        if resp is None:
            score, scorable = 0.0, False
            # F5 fix: cross-check metadata.metric against PRODUCERS
            metric_name = item.metadata.get("metric", "") if isinstance(item.metadata, dict) else ""
            if metric_name in PRODUCER_NAMES:
                detail = "producer exists, stem unreachable (absent -> 0.0)"
            else:
                detail = "no producer (absent -> 0.0, never fabricated)"
        else:
            try:
                score = _score_against_key(item, resp)
            except Exception as e:  # noqa: BLE001
                score, detail = 0.0, f"score error: {e}"
            else:
                scorable = True
                detail = f"response={resp} constraints={item.scoring_key}"
        rows.append((item.id, dim, score, scorable, detail))
        by_dim[dim].append((item.id, score, scorable))

    print(f"{'ITEM':<10} {'DIM':<8} {'SCORE':<6} {'SCORABLE':<9} DETAIL")
    for item_id, dim, score, scorable, detail in rows:
        print(f"{item_id:<10} {dim:<8} {score:<6.3f} {str(scorable):<9} {detail[:110]}")

    print("\n=== DIMENSION SUMMARY ===")
    print(f"{'DIM':<8} {'SCORE':<8} {'LIVE':<8} {'MATCH':<18} {'n_scorable/n':<13} STATUS")
    try:
        live = json.load(urllib.request.urlopen(DASHBOARD_API, timeout=5))
        live_vals = {x["dimension"]: (x.get("value") or 0.0) for x in live.get("dimensions") or []}
    except Exception as e:  # noqa: BLE001
        print(f"  (live {DASHBOARD_API} unavailable: {e})")
        live_vals = {}

    for dim in sorted(by_dim, key=lambda d: int(d.split("-")[1])):
        items = by_dim[dim]
        score = sum(s for _, s, _ in items) / len(items)
        n_scorable = sum(1 for _, _, sc in items if sc)
        lv = live_vals.get(dim)
        if lv is None:
            match = "—"
        elif abs(score - lv) < 1e-6:
            match = "OK"
        else:
            match = f"MISMATCH(live={lv:.4f})"
        if n_scorable == 0:
            status = "DEAD (honest 0, no producer)"
        elif score == 0.0:
            status = "PARTIAL-FAIL (scorable but constraints unmet)"
        elif score >= 1.0:
            status = "FULL"
        else:
            status = "WORKING (partial credit)"
        print(
            f"{dim:<8} {score:<8.4f} {str(round(lv, 4) if lv is not None else '—'):<8} "
            f"{match:<18} {str(n_scorable) + '/' + str(len(items)):<13} {status}"
        )


if __name__ == "__main__":
    main()
