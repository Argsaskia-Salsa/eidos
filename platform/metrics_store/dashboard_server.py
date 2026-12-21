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
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from metrics_scraper import DB_PATH

#: Sparkline window: batches kept per series in the history endpoint.
HISTORY_BATCHES = 48  # 4h at the 5-min cadence

DEFAULT_PORT = 8798
DEFAULT_HOST = "127.0.0.1"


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
    """Current values + delta vs previous batch + per-source status."""
    latest, prev = _batch_bounds(conn)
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
  td.labels { color: #8b949e; font-size: 11px; max-width: 260px;
              overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  td.value { text-align: right; white-space: nowrap; }
  td.delta { text-align: right; white-space: nowrap; font-size: 12px; }
  .up { color: #3fb950; } .down { color: #f0883e; } .flat { color: #8b949e; }
  .new { color: #58a6ff; } .gone { color: #f85149; }
  td.spark { width: 130px; }
  svg { display: block; }
  .err { color: #f85149; font-size: 11px; }
  footer { padding: 10px 20px; color: #484f58; font-size: 11px;
           border-top: 1px solid #21262d; }
</style>
</head>
<body>
<header>
  <h1>Eidos Observability Dashboard</h1>
  <span class="meta" id="meta">loading…</span>
  <input id="filter" type="search" placeholder="filter metrics…" oninput="render()">
</header>
<main id="root">nothing loaded</main>
<footer>
  Card 2 store: metrics_snapshots.sqlite (5-min cadence) ·
  Card 3 page · refresh 60s · data: /api/snapshot + /api/history
</footer>
<script>
let SNAP = null, HIST = new Map(), failed = [];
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
    const [snapRes, histRes] = await Promise.all([
      fetch("/api/snapshot"), fetch("/api/history")
    ]);
    SNAP = await snapRes.json();
    HIST = new Map();
    const hist = await histRes.json();
    for (const s of hist.series) HIST.set(keyOf(s), s.points);
    document.getElementById("meta").textContent =
      "batch: " + new Date(SNAP.latest_batch_ts * 1000).toLocaleTimeString()
      + " · series: " + SNAP.series.length
      + " · sources: " + SNAP.sources.length
      + " · updated " + new Date().toLocaleTimeString();
    render();
  } catch (e) {
    document.getElementById("meta").textContent = "load failed: " + e;
  }
}

function render() {
  if (!SNAP) return;
  const q = document.getElementById("filter").value.toLowerCase();
  const bySource = new Map();
  for (const s of SNAP.series) {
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
      html += "<tr" + rowCls + '><td class="metric">' + s.metric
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
            if path in ("/api/snapshot", "/api/history"):
                try:
                    conn = _connect(db_path)
                    try:
                        if path == "/api/snapshot":
                            self._send_json(200, snapshot(conn))
                        else:
                            self._send_json(200, history(conn))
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