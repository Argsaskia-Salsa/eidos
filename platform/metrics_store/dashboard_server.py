#!/usr/bin/env python3
"""Eidos observability dashboard server — t_metrics_dashboard Card 3.

Serves a self-contained HTML page (current values + sparkline history +
change-vs-previous-sample per metric) and a JSON API over the Card 2
snapshot store (``metrics_scraper.py`` SQLite).

Endpoints:
- ``GET /``             dashboard page (inline HTML, no external deps)
- ``GET /api/snapshot`` current values + deltas + per-source scrape status
- ``GET /api/history``  per-series time series (last N batches, sparklines)
- ``GET /health``       liveness probe

Reads the store read-only-ish (busy_timeout for concurrent scraper writes).
Binds 127.0.0.1 by default — operational page, no auth; do not expose
without a reverse proxy. Port 8798 (verified free 2026-12-20; Platform
owns final port allocation per TASK.md roles).
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from metrics_scraper import DB_PATH, STALENESS_ALERT_HOURS

#: Sparkline window: batches kept per series in the history endpoint.
HISTORY_BATCHES = 48  # 4h at the 5-min cadence

#: Frozen detection window: series present in EVERY batch of the window with
#: a single distinct value are "frozen" — the PRERS-189 flatline pattern
#: (values stop moving) becomes visible instead of silently flatlining.
FROZEN_WINDOW_BATCHES = 12  # 1h at the 5-min cadence

DEFAULT_PORT = 8798
DEFAULT_HOST = "127.0.0.1"

#: Runtime/interpreter noise — hidden by default (task 2026-12-21): these
#: report Python/Go/process internals, not eidos behavior, so they do not
#: belong on the default view (e.g. python_gc_objects_collected_total).
#: Toggle "runtime metrics" on the page reveals them; the API keeps serving
#: everything with an explicit ``tier`` field.
NOISE_PREFIXES = ("python_", "process_", "go_", "jvm_", "nodejs_")
NOISE_SUFFIXES = ("_created",)  # series-creation timestamps: constant noise
NOISE_EXACT = frozenset({"eidos_build_info"})  # version info, never moves


def tier_of(metric: str) -> str:
    """'runtime' for interpreter/process noise, 'behavior' otherwise."""
    if metric in NOISE_EXACT or metric.endswith(NOISE_SUFFIXES):
        return "runtime"
    if metric.startswith(NOISE_PREFIXES):
        return "runtime"
    return "behavior"


def _metric_meta(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """# HELP / # TYPE metadata per metric (captured by the scraper).

    Tolerates stores created before the metric_meta table existed.
    """
    try:
        rows = conn.execute("SELECT metric, type, help FROM metric_meta").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {r["metric"]: {"type": r["type"], "help": r["help"]} for r in rows}


# ---------------------------------------------------------------------------
# Data layer
# ---------------------------------------------------------------------------


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    return conn


def _batch_bounds(conn: sqlite3.Connection) -> tuple[float | None, float | None]:
    row = conn.execute("SELECT MAX(ts) AS latest FROM samples").fetchone()
    latest = row["latest"] if row else None
    prev = None
    if latest is not None:
        prow = conn.execute(
            "SELECT MAX(ts) AS p FROM samples WHERE ts < ?", (latest,)
        ).fetchone()
        prev = prow["p"] if prow else None
    return latest, prev


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    """Current values + delta vs previous batch + per-source status.

    Each series carries ``tier`` ('behavior' | 'runtime') and ``help``
    (the source's # HELP text) so the page can hide interpreter noise by
    default and show honest metric hints.
    """
    latest, prev = _batch_bounds(conn)
    meta = _metric_meta(conn)
    series: list[dict[str, Any]] = []
    if latest is not None:
        cur_rows = conn.execute(
            "SELECT source, metric, labels, value FROM samples WHERE ts = ?",
            (latest,),
        ).fetchall()
        prev_rows: dict[tuple[str, str, str], float | None] = {}
        if prev is not None:
            prev_rows = {
                (r["source"], r["metric"], r["labels"]): r["value"]
                for r in conn.execute(
                    "SELECT source, metric, labels, value FROM samples WHERE ts = ?",
                    (prev,),
                )
            }
        seen: set[tuple[str, str, str]] = set()
        for r in cur_rows:
            key = (r["source"], r["metric"], r["labels"])
            seen.add(key)
            cur = r["value"]
            pv = prev_rows.get(key)
            delta = None
            if cur is not None and pv is not None:
                delta = round(cur - pv, 10)
            series.append({
                "source": r["source"],
                "metric": r["metric"],
                "labels": r["labels"],
                "value": cur,
                "prev_value": pv,
                "delta": delta,
                "changed": delta not in (None, 0.0) or pv is None,
                "state": "new" if pv is None else ("ok" if delta == 0.0 else "changed"),
                "tier": tier_of(r["metric"]),
                "help": (meta.get(r["metric"]) or {}).get("help"),
            })
        # Series present in the previous batch but gone from the latest one
        # (a source stopped exporting a metric — surface it, do not hide).
        for key, pv in prev_rows.items():
            if key not in seen:
                series.append({
                    "source": key[0],
                    "metric": key[1],
                    "labels": key[2],
                    "value": None,
                    "prev_value": pv,
                    "delta": None,
                    "changed": True,
                    "state": "disappeared",
                    "tier": tier_of(key[1]),
                    "help": (meta.get(key[1]) or {}).get("help"),
                })
    status_rows = conn.execute(
        """
        SELECT s.source, s.ok, s.http_code, s.latency_ms, s.n_samples,
               s.error, s.ts
        FROM scrape_status s
        WHERE s.ts = (SELECT MAX(ts) FROM scrape_status WHERE source = s.source)
        ORDER BY s.source
        """
    ).fetchall()
    sources = [dict(r) for r in status_rows]
    return {
        "generated_at": time.time(),
        "latest_batch_ts": latest,
        "prev_batch_ts": prev,
        "sources": sources,
        "series": series,
    }


def history(conn: sqlite3.Connection, batches: int = HISTORY_BATCHES) -> dict[str, Any]:
    """Per-series (ts, value) points for the last ``batches`` batches."""
    latest, _ = _batch_bounds(conn)
    out: list[dict[str, Any]] = []
    if latest is None:
        return {"window_batches": batches, "series": out}
    # The window is batch-count based, not time based.
    ts_rows = conn.execute(
        "SELECT DISTINCT ts FROM samples ORDER BY ts DESC LIMIT ?", (batches,)
    ).fetchall()
    window = sorted(r["ts"] for r in ts_rows)
    if not window:
        return {"window_batches": batches, "series": out}
    cutoff = window[0]
    rows = conn.execute(
        "SELECT source, metric, labels, ts, value FROM samples WHERE ts >= ? "
        "ORDER BY source, metric, labels, ts",
        (cutoff,),
    ).fetchall()
    grouped: dict[tuple[str, str, str], list[list[Any]]] = {}
    for r in rows:
        key = (r["source"], r["metric"], r["labels"])
        grouped.setdefault(key, []).append([r["ts"], r["value"]])
    for (source, metric, labels), points in grouped.items():
        out.append({
            "source": source,
            "metric": metric,
            "labels": labels,
            "points": points,
        })
    return {"window_batches": batches, "series": out}


def changes(
    conn: sqlite3.Connection,
    frozen_batches: int = FROZEN_WINDOW_BATCHES,
    include_runtime: bool = False,
) -> dict[str, Any]:
    """Change-detection summary (Card 4).

    - counts of changed / new / disappeared series vs the previous batch;
    - top deltas by absolute magnitude;
    - frozen series: present in EVERY batch of the last ``frozen_batches``
      batches with a single distinct value — unchanged for 1h+ at the
      5-min cadence. Facts, not alarms: some metrics are legitimately
      constant (build_info, safety_level); the badge surfaces them so a
      PRERS-style silent flatline cannot hide again.

    ``include_runtime=False`` (default) restricts counts/top/frozen to
    behavior-tier metrics — runtime noise (python_*, go_*, *_created,
    build_info) must not dominate the change panel; the page reveals it
    via /api/changes?runtime=1.
    """
    latest, prev = _batch_bounds(conn)
    result: dict[str, Any] = {
        "generated_at": time.time(),
        "latest_batch_ts": latest,
        "frozen_window_batches": frozen_batches,
        "counts": {"changed": 0, "new": 0, "disappeared": 0, "frozen": 0},
        "top_deltas": [],
        "frozen": [],
    }
    if latest is None:
        return result

    cur = conn.execute(
        "SELECT source, metric, labels, value FROM samples WHERE ts = ?",
        (latest,),
    ).fetchall()
    prev_map: dict[tuple[str, str, str], float | None] = {}
    if prev is not None:
        prev_map = {
            (r["source"], r["metric"], r["labels"]): r["value"]
            for r in conn.execute(
                "SELECT source, metric, labels, value FROM samples WHERE ts = ?",
                (prev,),
            )
        }

    deltas: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for r in cur:
        key = (r["source"], r["metric"], r["labels"])
        seen.add(key)
        if not include_runtime and tier_of(r["metric"]) == "runtime":
            continue
        pv = prev_map.get(key)
        if pv is None:
            result["counts"]["new"] += 1
        elif r["value"] != pv:
            result["counts"]["changed"] += 1
            if r["value"] is not None and pv is not None:
                deltas.append({
                    "source": r["source"],
                    "metric": r["metric"],
                    "labels": r["labels"],
                    "delta": round(r["value"] - pv, 10),
                    "value": r["value"],
                })
    for key in prev_map:
        if key not in seen:
            if not include_runtime and tier_of(key[1]) == "runtime":
                continue
            result["counts"]["disappeared"] += 1
    deltas.sort(key=lambda d: abs(d["delta"]), reverse=True)
    result["top_deltas"] = deltas[:8]

    # Frozen: in every batch of the window, one distinct value.
    # COUNT(DISTINCT value) ignores NULLs — all-NULL series are not frozen
    # (they are a data-quality issue the snapshot "disappeared/new" states
    # cover).
    ts_rows = conn.execute(
        "SELECT DISTINCT ts FROM samples ORDER BY ts DESC LIMIT ?",
        (frozen_batches,),
    ).fetchall()
    window = sorted(r["ts"] for r in ts_rows)
    if len(window) == frozen_batches:
        cutoff = window[0]
        rows = conn.execute(
            "SELECT source, metric, labels, COUNT(DISTINCT ts) AS n_batches, "
            "MAX(value) AS last_value FROM samples WHERE ts >= ? "
            "GROUP BY source, metric, labels "
            "HAVING n_batches = ? AND COUNT(DISTINCT value) = 1",
            (cutoff, frozen_batches),
        ).fetchall()
        for r in rows:
            if not include_runtime and tier_of(r["metric"]) == "runtime":
                continue
            result["counts"]["frozen"] += 1
            result["frozen"].append({
                "source": r["source"],
                "metric": r["metric"],
                "labels": r["labels"],
                "last_value": r["last_value"],
                "batches": r["n_batches"],
            })
    result["frozen"].sort(key=lambda f: (f["source"], f["metric"], f["labels"]))
    return result


def alerts(conn: sqlite3.Connection) -> dict[str, Any]:
    """Card 5 — active staleness alerts (source_alerts holds only active).

    Tolerates a pre-Card-5 store without the source_alerts table (returns an
    empty list with a note) — the table appears on the next scraper run.
    """
    try:
        rows = conn.execute(
            "SELECT source, state, since_ts, message FROM source_alerts "
            "ORDER BY source"
        ).fetchall()
    except sqlite3.OperationalError:
        return {
            "generated_at": time.time(),
            "alerts": [],
            "note": "source_alerts table not created yet (scraper pending)",
        }
    return {"generated_at": time.time(), "alerts": [dict(r) for r in rows]}


PRERS_SOURCE = "prers-baseline-collector"
PRERS_DIM_METRIC = "eidos_prers_baseline_dimension_score"
_DIM_RE = re.compile(r"dimension=([^,]+)")
_MODE_RE = re.compile(r"mode=([^,]+)")

#: PRERS dimension names — single source: autonomy_core.motive.PRERS_DIMENSIONS
#: (canonical 11-dim profile, PRER-1..PRER-11). Keep in sync if that list
#: changes; the /prers page shows these as human labels.
PRERS_DIMENSION_NAMES = {
    "PRER-1": "Objectness",
    "PRER-2": "Agentness",
    "PRER-3": "Geometry",
    "PRER-4": "Topology",
    "PRER-5": "Numbers",
    "PRER-6": "Social",
    "PRER-7": "Compositionality",
    "PRER-8": "Abstraction",
    "PRER-9": "Causal",
    "PRER-10": "Meta-learning",
    "PRER-11": "Recursive self-modeling",
}

#: Voice-signature groupings — single source: autonomy_core.motive
#: (CANONICAL_SIGNATURES / DIM_MAP / ETHICAL_WEIGHTS). A dimension can feed
#: several signatures (PRER-8 → adaptive_A_W AND pattern_A_W), so this is a
#: covering, not a partition.
PRERS_SIGNATURES: dict[str, list[str]] = {
    "strategic_A_W": ["PRER-1", "PRER-3", "PRER-4", "PRER-7"],
    "ethical_A_O": ["PRER-2", "PRER-6"],
    "adaptive_A_A": ["PRER-8", "PRER-9", "PRER-10", "PRER-11"],
    "pattern_A_W": ["PRER-8"],
    "exploratory_A_W": ["PRER-9", "PRER-10"],
}

PRERS_SIGNATURE_ORDER = [
    "strategic_A_W", "ethical_A_O", "adaptive_A_A", "pattern_A_W", "exploratory_A_W",
]

#: What each signature is — facts from motive.py (DIM_MAP + ETHICAL_WEIGHTS).
PRERS_SIGNATURE_INFO = {
    "strategic_A_W": (
        "strategic_A_W — strategic voice signature; ethical weight 0.3; "
        "fed by Objectness, Geometry, Topology, Compositionality (PRER-1, 3, 4, 7)."
    ),
    "ethical_A_O": (
        "ethical_A_O — ethical voice signature (A_O = ethical orientation); "
        "highest ethical weight, 0.9; fed by Agentness and Social (PRER-2, 6)."
    ),
    "adaptive_A_A": (
        "adaptive_A_A — adaptive voice signature; ethical weight 0.2; fed by "
        "Abstraction, Causal, Meta-learning, Recursive self-modeling (PRER-8–11)."
    ),
    "pattern_A_W": (
        "pattern_A_W — pattern voice signature; ethical weight 0.2; fed by "
        "Abstraction (PRER-8)."
    ),
    "exploratory_A_W": (
        "exploratory_A_W — exploratory voice signature; ethical weight 0.1; fed "
        "by Causal and Meta-learning (PRER-9, 10)."
    ),
}


def _signatures_of(dim: str) -> list[str]:
    """Signature groupings a dimension feeds, in canonical order."""
    return [s for s in PRERS_SIGNATURE_ORDER if dim in PRERS_SIGNATURES.get(s, [])]


def _dim_sort_key(dimension: str) -> tuple[int, str]:
    """Natural order: PRER-2 before PRER-10."""
    suffix = dimension.rsplit("-", 1)[-1]
    return (int(suffix) if suffix.isdigit() else 0, dimension)


def _dim_of(labels: str | None) -> str:
    m = _DIM_RE.search(labels or "")
    return m.group(1) if m else "?"


def prers_view(
    conn: sqlite3.Connection,
    batches: int = HISTORY_BATCHES,
    frozen_batches: int = FROZEN_WINDOW_BATCHES,
) -> dict[str, Any]:
    """Card 6 — PRERS-specific view: baseline samples with per-dimension
    deltas, from the snapshot store (source prers-baseline-collector).

    Honesty rule (TASK.md "no fabricated metrics"): the gauge docs define
    ``mode=irt`` as the only real assessment; ``legacy*``/``none`` are
    computed estimates and the view marks them UNVERIFIED. When every
    dimension is frozen across the window under a non-irt mode, the note
    says so explicitly — the PRERS-189 constant-vector pattern.
    """
    latest, prev = _batch_bounds(conn)
    out: dict[str, Any] = {
        "generated_at": time.time(),
        "latest_batch_ts": latest,
        "available": False,
        "mode": None,
        "verified": False,
        "meta": {},
        "dimensions": [],
        "note": None,
        "signature_info": PRERS_SIGNATURE_INFO,
    }
    if latest is None:
        return out

    # --- meta gauges -------------------------------------------------------
    for name in (
        "samples_total",
        "last_collection_timestamp",
        "last_update_timestamp",
        "composite",
        "liveness",
        "alerts_triggered",
    ):
        row = conn.execute(
            "SELECT value FROM samples WHERE source = ? AND metric = ? AND ts = ?",
            (PRERS_SOURCE, f"eidos_prers_baseline_{name}", latest),
        ).fetchone()
        out["meta"][name] = row["value"] if row else None

    # --- assessment mode ---------------------------------------------------
    mode_rows = conn.execute(
        "SELECT labels, value FROM samples WHERE source = ? "
        "AND metric = 'eidos_prers_baseline_assessment_mode' AND ts = ?",
        (PRERS_SOURCE, latest),
    ).fetchall()
    mode = None
    for r in mode_rows:
        if r["value"]:  # the active mode carries value 1.0
            m = _MODE_RE.search(r["labels"] or "")
            if m:
                mode = m.group(1)
    out["mode"] = mode
    out["verified"] = mode == "irt"

    # --- dimension scores: current + prev + history + frozen ---------------
    cur_rows = conn.execute(
        "SELECT labels, value FROM samples WHERE source = ? AND metric = ? AND ts = ?",
        (PRERS_SOURCE, PRERS_DIM_METRIC, latest),
    ).fetchall()
    if not cur_rows:
        out["note"] = "no PRERS baseline dimension scores in the store yet"
        return out
    out["available"] = True

    prev_map: dict[str, float | None] = {}
    if prev is not None:
        prev_map = {
            _dim_of(r["labels"]): r["value"]
            for r in conn.execute(
                "SELECT labels, value FROM samples WHERE source = ? "
                "AND metric = ? AND ts = ?",
                (PRERS_SOURCE, PRERS_DIM_METRIC, prev),
            )
        }

    ts_rows = conn.execute(
        "SELECT DISTINCT ts FROM samples WHERE source = ? AND metric = ? "
        "ORDER BY ts DESC LIMIT ?",
        (PRERS_SOURCE, PRERS_DIM_METRIC, batches),
    ).fetchall()
    window = sorted(r["ts"] for r in ts_rows)
    cutoff = window[0] if window else latest
    hist_rows = conn.execute(
        "SELECT labels, ts, value FROM samples WHERE source = ? AND metric = ? "
        "AND ts >= ? ORDER BY ts",
        (PRERS_SOURCE, PRERS_DIM_METRIC, cutoff),
    ).fetchall()
    grouped: dict[str, list[list[Any]]] = {}
    for r in hist_rows:
        grouped.setdefault(_dim_of(r["labels"]), []).append([r["ts"], r["value"]])

    frozen_cutoff_ts = window[-frozen_batches] if len(window) >= frozen_batches else None
    for r in cur_rows:
        dim = _dim_of(r["labels"])
        cur = r["value"]
        pv = prev_map.get(dim)
        delta = round(cur - pv, 10) if (cur is not None and pv is not None) else None
        points = grouped.get(dim, [])
        frozen = False
        if frozen_cutoff_ts is not None:
            win_points = [p for p in points if p[0] >= frozen_cutoff_ts]
            vals = {p[1] for p in win_points if p[1] is not None}
            frozen = len(win_points) >= frozen_batches and len(vals) == 1
        out["dimensions"].append({
            "dimension": dim,
            "name": PRERS_DIMENSION_NAMES.get(dim),
            "signatures": _signatures_of(dim),
            "value": cur,
            "prev_value": pv,
            "delta": delta,
            "changed": delta not in (None, 0.0),
            "frozen": frozen,
            "history": points,
        })
    out["dimensions"].sort(key=lambda d: _dim_sort_key(d["dimension"]))

    # --- honesty note -------------------------------------------------------
    n_dims = len(out["dimensions"])
    n_frozen = sum(1 for d in out["dimensions"] if d["frozen"])
    if not out["verified"]:
        if n_dims and n_frozen == n_dims:
            out["note"] = (
                f"UNVERIFIED: all {n_dims} dimensions are unchanged across "
                f"{frozen_batches}+ batches under mode '{mode}' — a constant "
                "computed vector, not real assessments (PRERS-189 pattern). "
                "Real IRT assessments require the system_state feed "
                "(Card 1 finding #1)."
            )
        else:
            out["note"] = (
                f"UNVERIFIED: mode '{mode}' is a computed estimate, not a "
                "real IRT assessment."
            )
    return out


def metrics_text(conn: sqlite3.Connection, now: float | None = None) -> str:
    """Card 5 — Prometheus exposition: per-source scrape heartbeats.

    ``eidos_metrics_source_last_success_timestamp`` (0 = never) drives the
    MetricsSourceSilent alert rule (> 2h), same heartbeat pattern as
    PRERSBaselineFailure. ``eidos_metrics_source_silent`` is the ready-made
    0/1 gauge for dashboards without PromQL math. ``now`` is injectable for
    tests; production callers pass nothing (wall clock).
    """
    now = now if now is not None else time.time()
    threshold = STALENESS_ALERT_HOURS * 3600
    rows = conn.execute(
        "SELECT source, MAX(CASE WHEN ok = 1 THEN ts END) AS last_ok "
        "FROM scrape_status GROUP BY source ORDER BY source"
    ).fetchall()
    lines = [
        "# HELP eidos_metrics_source_last_success_timestamp "
        "Unix time of the last successful scrape per metric source "
        "(0 = never).",
        "# TYPE eidos_metrics_source_last_success_timestamp gauge",
    ]
    silent = [
        "# HELP eidos_metrics_source_silent "
        "1 if the source had no successful scrape for over the staleness "
        "threshold (2h), 0 otherwise.",
        "# TYPE eidos_metrics_source_silent gauge",
    ]
    for r in rows:
        last_ok = r["last_ok"] or 0.0
        lines.append(
            f'eidos_metrics_source_last_success_timestamp'
            f'{{source="{r["source"]}"}} {last_ok:.6f}'
        )
        flag = 1 if (last_ok == 0.0 or now - last_ok > threshold) else 0
        silent.append(f'eidos_metrics_source_silent{{source="{r["source"]}"}} {flag}')
    return "\n".join(lines + silent) + "\n"


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Eidos Observability Dashboard</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #0d1117; color: #c9d1d9;
         font: 13px/1.45 ui-monospace, "Cascadia Mono", Consolas, monospace; }
  header { padding: 14px 20px; border-bottom: 1px solid #21262d;
           display: flex; gap: 18px; align-items: baseline; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; color: #58a6ff; }
  .meta { color: #8b949e; font-size: 12px; }
  #filter { background: #161b22; border: 1px solid #30363d; color: #c9d1d9;
            padding: 4px 8px; border-radius: 6px; font: inherit; width: 240px; }
  main { padding: 12px 20px 40px; }
  section.source { margin-bottom: 26px; }
  .src-head { display: flex; gap: 12px; align-items: baseline; flex-wrap: wrap;
              border-bottom: 1px solid #21262d; padding: 6px 0; }
  .src-head h2 { font-size: 14px; margin: 0; color: #e6edf3; }
  .badge { padding: 1px 8px; border-radius: 10px; font-size: 11px; }
  .badge.ok { background: #1a3a2a; color: #3fb950; }
  .badge.fail { background: #3d1a1a; color: #f85149; }
  .badge.stale { background: #3a2f1a; color: #d29922; }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; color: #8b949e; font-weight: normal; font-size: 11px;
       padding: 4px 8px; border-bottom: 1px solid #21262d; }
  td { padding: 3px 8px; border-bottom: 1px solid #161b22; vertical-align: middle; }
  tr.changed td { border-left: 3px solid #d29922; }
  tr.changed td.metric { color: #e3b341; }
  td.metric { color: #79c0ff; word-break: break-all; }
  .desc { color: #8b949e; font-size: 11px; margin-top: 2px; max-width: 560px;
          word-break: normal; font-weight: normal; }
  td.labels { color: #8b949e; font-size: 11px; max-width: 260px;
              overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  td.value { text-align: right; white-space: nowrap; }
  td.delta { text-align: right; white-space: nowrap; font-size: 12px; }
  .up { color: #3fb950; } .down { color: #f0883e; } .flat { color: #8b949e; }
  .new { color: #58a6ff; } .gone { color: #f85149; }
  td.spark { width: 130px; }
  svg { display: block; }
  .err { color: #f85149; font-size: 11px; }
  .changes-panel { padding: 10px 20px; border-bottom: 1px solid #21262d;
                   background: #10141a; font-size: 12px; line-height: 1.9; }
  .changes-panel b { color: #e6edf3; }
  .chg-item { color: #8b949e; margin-right: 12px; white-space: nowrap; }
  .frozen-badge { color: #58a6ff; }
  .alerts-banner { background: #3d1a1a; color: #f85149; padding: 8px 20px;
                   font-size: 12px; border-bottom: 1px solid #f85149; }
  .alerts-banner .chg-item { color: #ffa198; }
  footer { padding: 10px 20px; color: #484f58; font-size: 11px;
           border-top: 1px solid #21262d; }
</style>
</head>
<body>
<header>
  <h1>Eidos Observability Dashboard</h1>
  <span class="meta" id="meta">loading…</span>
  <span class="meta" id="refresh-ind" title="page reloads data automatically every 60s">↻ auto 60s</span>
  <input id="filter" type="search" placeholder="filter metrics…" oninput="render()">
  <label class="meta" title="show only metrics that changed vs the previous batch"><input type="checkbox" id="only-changed" onchange="render()"> changed only</label>
  <label class="meta" title="interpreter/process noise (python_*, go_*, process_*, *_created, build_info) — hidden by default"><input type="checkbox" id="show-runtime" onchange="onRuntimeToggle()"> runtime metrics</label>
  <label class="meta" title="show what each metric measures (source # HELP text)"><input type="checkbox" id="show-desc" onchange="render()"> descriptions</label>
  <a class="meta" href="/prers" title="Open the PRERS baseline view (per-dimension scores)"
     style="color:#58a6ff;border:1px solid #58a6ff;padding:2px 10px;border-radius:4px;text-decoration:none;white-space:nowrap">PRERS view →</a>
</header>
<div class="alerts-banner" id="alerts-banner" hidden></div>
<div class="changes-panel" id="changes">change detection: loading…</div>
<main id="root">nothing loaded</main>
<footer>
  Card 2 store: metrics_snapshots.sqlite (5-min cadence) ·
  Card 3 page · Card 4 change detection (frozen 1h+) · Card 5 staleness
  alerts (silent > 2h → Prometheus MetricsSourceSilent) · Card 6 PRERS view ·
  runtime noise hidden by default · descriptions from source # HELP ·
  auto-refresh 60s ·
  data: /api/snapshot + /api/history + /api/changes + /api/alerts + /metrics
</footer>
<script>
let SNAP = null, HIST = new Map(), CHG = null, FROZEN = new Map(), ALERTS = null, failed = [];
const REFRESH_MS = 60000;

function fmt(v) {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 1e6 || a < 1e-4) return v.toExponential(2);
  if (a >= 100) return v.toFixed(0);
  if (a >= 1) return v.toFixed(2);
  return v.toFixed(4);
}
function fmtDelta(d, state) {
  if (state === "new") return '<span class="new">new</span>';
  if (state === "disappeared") return '<span class="gone">gone</span>';
  if (d === null || d === undefined) return '<span class="flat">—</span>';
  if (d === 0) return '<span class="flat">±0</span>';
  const cls = d > 0 ? "up" : "down";
  const sign = d > 0 ? "+" : "";
  return '<span class="' + cls + '">' + sign + fmt(d) + "</span>";
}
function spark(points) {
  const pts = (points || []).filter(p => p[1] !== null && p[1] !== undefined);
  if (pts.length < 2) return "";
  const ys = pts.map(p => p[1]);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (ymax === ymin) { ymin -= 1; ymax += 1; }
  const W = 120, H = 22, n = pts.length;
  const coords = pts.map((p, i) => {
    const x = (i / (n - 1)) * W;
    const y = H - ((p[1] - ymin) / (ymax - ymin)) * H;
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  const last = pts[n - 1][1];
  const color = last >= pts[0][1] ? "#3fb950" : "#f0883e";
  return '<svg width="' + W + '" height="' + H + '"><polyline points="'
    + coords + '" fill="none" stroke="' + color + '" stroke-width="1.2"/></svg>';
}
function keyOf(s) { return s.source + "|" + s.metric + "|" + s.labels; }

async function load() {
  try {
    const [snapRes, histRes, chgRes, alertRes] = await Promise.all([
      fetch("/api/snapshot"), fetch("/api/history"),
      fetch("/api/changes"), fetch("/api/alerts")
    ]);
    SNAP = await snapRes.json();
    HIST = new Map();
    const hist = await histRes.json();
    for (const s of hist.series) HIST.set(keyOf(s), s.points);
    CHG = await chgRes.json();
    FROZEN = new Map(CHG.frozen.map(f => [keyOf(f), f]));
    ALERTS = await alertRes.json();
    document.getElementById("meta").textContent =
      "batch: " + new Date(SNAP.latest_batch_ts * 1000).toLocaleTimeString()
      + " · series: " + SNAP.series.length
      + " · sources: " + SNAP.sources.length
      + " · updated " + new Date().toLocaleTimeString();
    renderAlerts();
    renderChanges();
    render();
  } catch (e) {
    document.getElementById("meta").textContent = "load failed: " + e;
  }
}

function renderAlerts() {
  const el = document.getElementById("alerts-banner");
  const list = (ALERTS && ALERTS.alerts) || [];
  if (!list.length) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  el.innerHTML = "⚠ metric source alerts (" + list.length + "): " + list.map(a =>
    '<span class="chg-item" title="' + (a.message || "").replace(/"/g, "&quot;")
    + '">' + a.source + " · " + a.state + "</span>"
  ).join("");
}

async function onRuntimeToggle() {
  // The change panel counts depend on the tier filter — refetch it.
  const rt = document.getElementById("show-runtime").checked;
  try {
    const chgRes = await fetch("/api/changes" + (rt ? "?runtime=1" : ""));
    CHG = await chgRes.json();
    renderChanges();
  } catch (e) { /* keep previous CHG */ }
  render();
}

function renderChanges() {
  if (!CHG) return;
  const c = CHG.counts;
  let html = "Δ vs prev batch — changed: <b>" + c.changed + "</b>"
    + ' · new: <b class="new">' + c.new + "</b>"
    + ' · gone: <b class="gone">' + c.disappeared + "</b>"
    + " · frozen 1h+: <b>" + c.frozen + "</b>";
  if (CHG.top_deltas.length) {
    html += '<br><span class="meta">top Δ:</span> ' + CHG.top_deltas.map(d =>
      '<span class="chg-item" title="' + d.source + " · " + d.labels + '">'
      + d.metric + " " + (d.delta > 0 ? "+" : "") + fmt(d.delta) + "</span>"
    ).join("");
  }
  document.getElementById("changes").innerHTML = html;
}

function render() {
  if (!SNAP) return;
  const q = document.getElementById("filter").value.toLowerCase();
  const onlyChanged = document.getElementById("only-changed").checked;
  const showRuntime = document.getElementById("show-runtime").checked;
  const showDesc = document.getElementById("show-desc").checked;
  const bySource = new Map();
  for (const s of SNAP.series) {
    if (!showRuntime && s.tier === "runtime") continue;
    if (onlyChanged && !s.changed) continue;
    if (q && !(s.metric.toLowerCase().includes(q)
        || s.labels.toLowerCase().includes(q)
        || s.source.toLowerCase().includes(q))) continue;
    if (!bySource.has(s.source)) bySource.set(s.source, []);
    bySource.get(s.source).push(s);
  }
  const statusBySource = new Map(SNAP.sources.map(s => [s.source, s]));
  let html = "";
  const now = SNAP.generated_at;
  for (const [source, items] of [...bySource.entries()].sort()) {
    const st = statusBySource.get(source);
    let badge = '<span class="badge fail">NO STATUS</span>';
    if (st) {
      const ageMin = (now - st.ts) / 60;
      const cls = !st.ok ? "fail" : (ageMin > 15 ? "stale" : "ok");
      const label = !st.ok ? "FAIL" : (ageMin > 15 ? "STALE" : "OK");
      badge = '<span class="badge ' + cls + '">' + label + "</span>"
        + '<span class="meta">' + (st.latency_ms ?? "?") + "ms · "
        + st.n_samples + " samples"
        + (st.error ? ' · <span class="err">' + st.error + "</span>" : "")
        + "</span>";
    }
    items.sort((a, b) => a.metric.localeCompare(b.metric)
                          || a.labels.localeCompare(b.labels));
    html += '<section class="source"><div class="src-head"><h2>' + source
      + "</h2>" + badge + "</div><table><tr><th>metric</th><th>labels</th>"
      + '<th style="text-align:right">value</th><th style="text-align:right">Δ prev</th>'
      + "<th>trend</th></tr>";
    for (const s of items) {
      const rowCls = s.changed ? ' class="changed"' : "";
      const fz = FROZEN.get(keyOf(s));
      const fzBadge = fz
        ? ' <span class="frozen-badge" title="unchanged across ' + fz.batches
          + ' batches (1h+), last value ' + fmt(fz.last_value) + '">❄</span>'
        : "";
      const hint = (s.help ? s.help + " · " : "no # HELP exported · ")
        + "sampled every 5 min (snapshot store cadence)";
      const desc = showDesc && s.help
        ? '<div class="desc">' + s.help.replace(/</g, "&lt;") + "</div>"
        : "";
      html += "<tr" + rowCls + '><td class="metric" title="'
        + hint.replace(/"/g, "&quot;") + '">' + s.metric + fzBadge + desc
        + '</td><td class="labels" title="' + s.labels.replace(/"/g, "&quot;")
        + '">' + (s.labels || "") + '</td><td class="value">' + fmt(s.value)
        + '</td><td class="delta">' + fmtDelta(s.delta, s.state)
        + '</td><td class="spark">' + spark(HIST.get(keyOf(s))) + "</td></tr>";
    }
    html += "</table></section>";
  }
  document.getElementById("root").innerHTML =
    html || '<p style="color:#8b949e">no metrics match filter</p>';
}

load();
setInterval(load, REFRESH_MS);
</script>
</body>
</html>
"""


_PRERS_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Eidos — PRERS Baseline View</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #0d1117; color: #c9d1d9;
         font: 13px/1.45 ui-monospace, "Cascadia Mono", Consolas, monospace; }
  header { padding: 14px 20px; border-bottom: 1px solid #21262d;
           display: flex; gap: 16px; align-items: baseline; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; color: #58a6ff; }
  header a { color: #58a6ff; text-decoration: none; font-size: 12px; }
  .meta { color: #8b949e; font-size: 12px; }
  .badge { padding: 1px 10px; border-radius: 10px; font-size: 11px; }
  .badge.unverified { background: #3a2f1a; color: #d29922; }
  .badge.verified { background: #1a3a2a; color: #3fb950; }
  .note { margin: 12px 20px 0; padding: 10px 14px; border-radius: 6px;
          background: #3a2f1a; border: 1px solid #d29922; color: #e3b341;
          font-size: 12px; line-height: 1.6; }
  .metastrip { margin: 12px 20px 0; display: flex; gap: 22px; flex-wrap: wrap;
               font-size: 12px; color: #8b949e; }
  .metastrip b { color: #e6edf3; }
  main { padding: 12px 20px 40px; }
  /* Fixed layout: the narrow th widths are authoritative, and the trend
     column (no width hint) takes ALL remaining space — the chart grows
     with the window instead of competing with content widths. */
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  th { text-align: left; color: #8b949e; font-weight: normal; font-size: 11px;
       padding: 4px 8px; border-bottom: 1px solid #21262d; }
  /* 48px rows so all 11 dimensions fit one screen; the trend chart keeps
     most of the vertical space; adjacent columns keep their fixed narrow
     widths and the trend column takes the remaining width. */
  td { padding: 5px 8px; border-bottom: 1px solid #161b22; }
  tr.frozen td.dim { color: #8b949e; }
  tr.changed td.dim { border-left: 3px solid #d29922; color: #e3b341; }
  td.dim { color: #79c0ff; font-size: 13px; }
  th.col-dim { width: 160px; }
  th.col-voices { width: 160px; }
  th.col-value { width: 55px; }
  th.col-delta { width: 55px; }
  th.col-status { width: 88px; }
  /* Explicit width so the trend column never collapses to 0 in narrow
     windows; on wide windows the surplus space is distributed over all
     columns, so the chart still grows. */
  th.col-trend { width: 300px; }
  td.value, td.delta { font-size: 13px; }
  /* Wider voices column so signature chips sit side by side without
     overlapping; tighter padding so the widest pair fits. */
  td.voices { padding-left: 5px; padding-right: 5px; }
  td.status { font-size: 11px; color: #8b949e; white-space: nowrap; }
  td.trend svg { display: block; }
  .dim-name { color: #8b949e; font-size: 11px; }
  .chip { display: inline-block; padding: 1px 6px; border-radius: 9px;
          font-size: 9px; margin: 1px 2px 1px 0; cursor: help; white-space: nowrap; }
  .chip-strategic_A_W { background: rgba(88,166,255,.16); color: #58a6ff;
                        border: 1px solid rgba(88,166,255,.45); }
  .chip-ethical_A_O { background: rgba(63,185,80,.16); color: #3fb950;
                      border: 1px solid rgba(63,185,80,.45); }
  .chip-adaptive_A_A { background: rgba(188,140,255,.16); color: #bc8cff;
                       border: 1px solid rgba(188,140,255,.45); }
  .chip-pattern_A_W { background: rgba(210,153,34,.16); color: #d29922;
                      border: 1px solid rgba(210,153,34,.45); }
  .chip-exploratory_A_W { background: rgba(57,197,207,.16); color: #39c5cf;
                          border: 1px solid rgba(57,197,207,.45); }
  tr.sig-strategic_A_W { background: rgba(88,166,255,.055); }
  tr.sig-ethical_A_O { background: rgba(63,185,80,.055); }
  tr.sig-adaptive_A_A { background: rgba(188,140,255,.055); }
  tr.sig-pattern_A_W { background: rgba(210,153,34,.055); }
  tr.sig-exploratory_A_W { background: rgba(57,197,207,.055); }
  /* sections mode: colored header band + signature-colored left edge per row */
  tr.sec-head td { padding: 7px 8px; font-size: 12px; border-bottom: 1px solid #21262d; }
  tr.sec-head.sec-strategic_A_W { background: rgba(88,166,255,.14); color: #58a6ff; }
  tr.sec-head.sec-ethical_A_O { background: rgba(63,185,80,.14); color: #3fb950; }
  tr.sec-head.sec-adaptive_A_A { background: rgba(188,140,255,.14); color: #bc8cff; }
  tr.sec-head.sec-pattern_A_W { background: rgba(210,153,34,.14); color: #d29922; }
  tr.sec-head.sec-exploratory_A_W { background: rgba(57,197,207,.14); color: #39c5cf; }
  tr.sec-head.sec-none { background: rgba(139,148,158,.10); color: #8b949e; }
  tr.sec-strategic_A_W td:first-child { border-left: 3px solid rgba(88,166,255,.55); }
  tr.sec-ethical_A_O td:first-child { border-left: 3px solid rgba(63,185,80,.55); }
  tr.sec-adaptive_A_A td:first-child { border-left: 3px solid rgba(188,140,255,.55); }
  tr.sec-pattern_A_W td:first-child { border-left: 3px solid rgba(210,153,34,.55); }
  tr.sec-exploratory_A_W td:first-child { border-left: 3px solid rgba(57,197,207,.55); }
  tr.sec-none td:first-child { border-left: 3px solid rgba(139,148,158,.45); }
  select { background: #161b22; color: #c9d1d9; border: 1px solid #30363d;
           border-radius: 4px; padding: 2px 6px; font: inherit; }
  .legend { margin: 10px 20px 0; font-size: 11px; color: #8b949e; line-height: 1.8; }
  /* normal (not nowrap): signature chips wrap to a second line when the
     column is too narrow — never overflow into the neighbouring cell. */
  td.voices { white-space: normal; }
  td.value, td.delta { text-align: right; white-space: nowrap; }
  .up { color: #3fb950; } .down { color: #f0883e; } .flat { color: #8b949e; }
  svg { display: block; }
  footer { padding: 10px 20px; color: #484f58; font-size: 11px;
           border-top: 1px solid #21262d; }
</style>
</head>
<body>
<header>
  <h1>PRERS Baseline View</h1>
  <span id="mode-badge" class="badge unverified">…</span>
  <label class="meta" title="how the dimensions are grouped visually — choice persists across reloads">grouping
    <select id="view-mode" onchange="VIEW_MODE = this.value; localStorage.setItem('prers_view_mode', this.value); render()">
      <option value="tint" selected>tint rows</option>
      <option value="sections">sections</option>
    </select>
  </label>
  <span class="meta" id="meta">loading…</span>
  <a href="/">← all metrics</a>
</header>
<div id="note"></div>
<div class="legend" id="legend"></div>
<div class="metastrip" id="metastrip"></div>
<main>
  <table id="tbl">
    <tr><th class="col-dim">dimension</th><th class="col-voices">voices</th><th class="col-value" style="text-align:right">score</th>
    <th class="col-delta" style="text-align:right">Δ prev</th><th class="col-trend">trend (48 batches)</th>
    <th class="col-status">status</th></tr>
  </table>
</main>
<footer>
  Card 6 · source: metrics_snapshots.sqlite (prers-baseline-collector) ·
  mode irt = real assessment; legacy*/none = computed, shown UNVERIFIED ·
  refresh 60s
</footer>
<script>
let VIEW = null;
// "tint" = per-row signature tint | "sections" = grouped blocks.
// Persisted across reloads via localStorage (default: tint).
let VIEW_MODE = localStorage.getItem("prers_view_mode") === "sections"
  ? "sections" : "tint";
const REFRESH_MS = 60000;

function fmt(v) {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 1e6 || a < 1e-4) return v.toExponential(2);
  if (a >= 100) return v.toFixed(0);
  if (a >= 1) return v.toFixed(2);
  return v.toFixed(4);
}
function spark(points) {
  const pts = (points || []).filter(p => p[1] !== null && p[1] !== undefined);
  if (pts.length < 2) return "";
  const ys = pts.map(p => p[1]);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (ymax === ymin) { ymin -= 0.05; ymax += 0.05; }
  // viewBox units — width="100%" stretches the chart to the trend column;
  // non-scaling-stroke keeps the line weight crisp under horizontal stretch.
  const VW = 100, VH = 37, n = pts.length;
  const coords = pts.map((p, i) => {
    const x = (i / (n - 1)) * VW;
    const y = VH - ((p[1] - ymin) / (ymax - ymin)) * VH;
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  const color = pts[n-1][1] >= pts[0][1] ? "#3fb950" : "#f0883e";
  return '<svg viewBox="0 0 ' + VW + ' ' + VH + '" width="100%" height="' + VH
    + '" preserveAspectRatio="none"><polyline points="'
    + coords + '" fill="none" stroke="' + color
    + '" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>';
}

async function load() {
  try {
    const res = await fetch("/api/prers");
    VIEW = await res.json();
    render();
  } catch (e) {
    document.getElementById("meta").textContent = "load failed: " + e;
  }
}

function render() {
  if (!VIEW) return;
  const badge = document.getElementById("mode-badge");
  if (VIEW.verified) {
    badge.className = "badge verified";
    badge.textContent = "VERIFIED · mode " + VIEW.mode;
  } else {
    badge.className = "badge unverified";
    badge.textContent = "UNVERIFIED · mode " + (VIEW.mode || "unknown");
  }
  document.getElementById("meta").textContent =
    "batch: " + (VIEW.latest_batch_ts
      ? new Date(VIEW.latest_batch_ts * 1000).toLocaleTimeString() : "—")
    + " · updated " + new Date().toLocaleTimeString();

  const noteEl = document.getElementById("note");
  noteEl.innerHTML = VIEW.note
    ? '<div class="note">' + VIEW.note + "</div>" : "";

  const m = VIEW.meta || {};
  const strip = document.getElementById("metastrip");
  if (VIEW.available) {
    strip.innerHTML =
      "<span>samples: <b>" + fmt(m.samples_total) + "</b></span>"
      + "<span>last collection: <b>" + (m.last_collection_timestamp
        ? new Date(m.last_collection_timestamp * 1000).toLocaleString() : "—")
        + "</b></span>"
      + "<span>composite: <b>" + fmt(m.composite) + "</b></span>"
      + "<span>liveness: <b>" + fmt(m.liveness) + "</b></span>"
      + "<span>alerts triggered: <b>" + fmt(m.alerts_triggered) + "</b></span>";
  } else {
    strip.innerHTML = "";
  }

  const tbl = document.getElementById("tbl");
  const SIG_INFO = VIEW.signature_info || {};
  const esc = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/"/g, "&quot;");
  const chip = (s) => '<span class="chip chip-' + s + '" title="' + esc(SIG_INFO[s])
    + '">' + s + "</span>";
  document.getElementById("legend").innerHTML =
    "dimensions feed voice signatures (hover a chip — what it is): "
    + Object.keys(SIG_INFO).map(chip).join("");

  function rowHtml(d, opts) {
    const sigs = d.signatures || [];
    const classes = [];
    if (opts.tint && sigs.length) classes.push("sig-" + sigs[0]);
    if (opts.section) classes.push("sec-" + opts.section);
    if (d.frozen) classes.push("frozen");
    if (d.changed) classes.push("changed");
    const cls = classes.length ? ' class="' + classes.join(" ") + '"' : "";
    let deltaHtml;
    if (d.delta === null || d.delta === undefined) deltaHtml = '<span class="flat">—</span>';
    else if (d.delta === 0) deltaHtml = '<span class="flat">±0</span>';
    else deltaHtml = '<span class="' + (d.delta > 0 ? "up" : "down") + '">'
      + (d.delta > 0 ? "+" : "") + fmt(d.delta) + "</span>";
    const status = d.frozen ? "❄ frozen 1h+"
      : (d.changed ? "Δ changed" : "stable");
    const label = d.dimension + (d.name
      ? ' <span class="dim-name" title="' + d.name + '">· ' + d.name + "</span>"
      : "");
    // Join with a space so chips have a wrap opportunity between them —
    // otherwise adjacent inline-blocks never break and overflow narrow cells.
    const chips = sigs.length ? sigs.map(chip).join(" ")
      : '<span class="meta">no signature</span>';
    return "<tr" + cls + '><td class="dim">' + label
      + '</td><td class="voices">' + chips
      + '</td><td class="value">' + fmt(d.value)
      + '</td><td class="delta">' + deltaHtml
      + '</td><td class="trend">' + spark(d.history)
      + '</td><td class="status">' + status + "</td></tr>";
  }

  let rows;
  if (VIEW_MODE === "sections") {
    // Block mode: one colored section per voice signature; overlapping
    // memberships repeat the dimension in each section (covering, not
    // partition). Within a section, PRER order is preserved.
    rows = "";
    for (const sig of Object.keys(SIG_INFO)) {
      const members = VIEW.dimensions.filter(d => (d.signatures || []).includes(sig));
      if (!members.length) continue;
      rows += '<tr class="sec-head sec-' + sig + '"><td colspan="6" title="'
        + esc(SIG_INFO[sig]) + '"><b>' + sig + '</b> <span class="meta">— '
        + members.length + " dimension" + (members.length > 1 ? "s" : "")
        + " · hover for details</span></td></tr>";
      rows += members.map(d => rowHtml(d, { section: sig })).join("");
    }
    const unassigned = VIEW.dimensions.filter(d => !(d.signatures || []).length);
    if (unassigned.length) {
      rows += '<tr class="sec-head sec-none"><td colspan="6"><b>no signature</b>'
        + ' <span class="meta">— not fed to any voice signature</span></td></tr>';
      rows += unassigned.map(d => rowHtml(d, { section: "none" })).join("");
    }
  } else {
    rows = VIEW.dimensions.map(d => rowHtml(d, { tint: true })).join("");
  }
  tbl.innerHTML = tbl.innerHTML.split("</tr>")[0] + "</tr>" + rows;
}

// Reflect the persisted mode in the select before the first render.
document.getElementById("view-mode").value = VIEW_MODE;
load();
setInterval(load, REFRESH_MS);
</script>
</body>
</html>
"""


def make_handler(db_path: Path):
    class DashboardHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload: Any) -> None:
            self._send(code, json.dumps(payload, ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"ok": True})
                return
            if path == "/":
                self._send(200, _PAGE.encode(), "text/html; charset=utf-8")
                return
            if path == "/prers":
                self._send(200, _PRERS_PAGE.encode(), "text/html; charset=utf-8")
                return
            if path == "/metrics":
                try:
                    conn = _connect(db_path)
                    try:
                        body = metrics_text(conn)
                    finally:
                        conn.close()
                except sqlite3.Error as exc:
                    self._send_json(503, {"error": f"store unavailable: {exc}"})
                    return
                self._send(
                    200, body.encode(), "text/plain; version=0.0.4; charset=utf-8"
                )
                return
            if path in ("/api/snapshot", "/api/history", "/api/changes", "/api/alerts", "/api/prers"):
                try:
                    conn = _connect(db_path)
                    try:
                        if path == "/api/snapshot":
                            self._send_json(200, snapshot(conn))
                        elif path == "/api/history":
                            self._send_json(200, history(conn))
                        elif path == "/api/changes":
                            query = self.path.split("?", 1)[1] if "?" in self.path else ""
                            include_runtime = "runtime=1" in query
                            self._send_json(200, changes(conn, include_runtime=include_runtime))
                        elif path == "/api/prers":
                            self._send_json(200, prers_view(conn))
                        else:
                            self._send_json(200, alerts(conn))
                    finally:
                        conn.close()
                except sqlite3.Error as exc:
                    self._send_json(503, {"error": f"store unavailable: {exc}"})
                return
            self._send_json(404, {"error": "not found"})

        def log_message(self, format, *args):  # noqa: A002
            pass

    return DashboardHandler


def serve(host: str, port: int, db_path: Path) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eidos metrics dashboard server")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", type=Path, default=DB_PATH)
    args = parser.parse_args(argv)

    server = serve(args.host, args.port, args.db)
    print(f"eidos dashboard listening on http://{args.host}:{args.port} "
          f"(store: {args.db})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())