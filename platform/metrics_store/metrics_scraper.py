#!/usr/bin/env python3
"""Eidos metrics snapshot store — t_metrics_dashboard Card 2.

Scrapes every live ``/metrics`` source on a systemd timer (5-min cadence)
and persists flat snapshots into SQLite so the dashboard (Card 3) can show
current value + history + change-vs-previous-sample without PromQL.

Relationship to Prometheus: eidos-prometheus already scrapes the same
targets at 15s resolution with long retention. This store is NOT a
replacement — it is the dashboard's flat feed, it survives Prometheus
outages, and it records scrape liveness per source (Card 5 staleness
input). Sources that are up but missing from prometheus.yml are covered
here first-class.

Sheckley-1 (Watchbird) guard — hard retention, never infinite:
- rows older than ``RETENTION_DAYS`` are purged on every run;
- the DB file is capped at ``MAX_DB_MB``: when exceeded, the oldest 20%
  of samples are purged and the file is VACUUMed.

Fail-soft: one dead source never blocks the others; per-source outcomes
land in ``scrape_status``. Only an unexpected crash exits nonzero.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DB_PATH = Path.home() / ".local" / "share" / "eidos" / "metrics_snapshots.sqlite"

#: Hard retention for snapshot rows (days). Prometheus keeps 15d; this flat
#: feed only needs enough history for the dashboard's trend/change views.
RETENTION_DAYS = 7.0

#: Hard cap on the DB file (MB). Above this, oldest 20% purged + VACUUM.
MAX_DB_MB = 500.0

#: Staleness alert threshold (hours) — t_metrics_dashboard Card 5: a metric
#: source with no successful scrape for longer than this is "silent" and is
#: surfaced via source_alerts + the dashboard /metrics heartbeat (Prometheus
#: MetricsSourceSilent fires on > 2h, same pattern as PRERSBaselineFailure).
STALENESS_ALERT_HOURS = 2.0

SCRAPE_TIMEOUT = 5.0

#: Live /metrics sources (verified 2026-12-20, t_metrics_dashboard Card 1 +
#: prometheus.yml job list). Dead endpoints (8786 404, 8796, 18768-18771
#: refused) are deliberately absent; add them when they come up.
ENDPOINTS: tuple[tuple[int, str], ...] = (
    (9090, "autonomy-core"),
    (9091, "prers-baseline-collector"),
    (9093, "alertmanager"),
    (8768, "eidos-gateway"),
    (8769, "agent-channel"),
    (8770, "reflexd"),
    (8776, "identity"),
    (8780, "apperception"),
    (8781, "predict-learn"),
    (8782, "temporal-store"),
    (8784, "future-letters"),
    (8790, "curiosity-daemon"),
    (8791, "curiosity-monitor"),
    (8795, "prers-service"),
)

# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_SAMPLE_RE = re.compile(
    r'^(?P<metric>[a-zA-Z_:][a-zA-Z0-9_:]*)'
    r'(?:\{(?P<labels>[^}]*)\})?'
    r'\s+(?P<value>NaN|\+Inf|-Inf|[0-9eE.+-]+)'
    r'(?:\s+\d+)?\s*$'
)

_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def normalize_labels(label_text: str | None) -> str:
    """Canonical label form: ``k=v`` pairs sorted, comma-joined, unquoted.

    Stable grouping key for identical series across scrapes.
    """
    if not label_text:
        return ""
    pairs = []
    for name, value in _LABEL_RE.findall(label_text):
        pairs.append(f"{name}={value.replace(chr(92) + chr(34), chr(34))}")
    return ",".join(sorted(pairs))


def parse_body(text: str) -> list[tuple[str, str, float | None]]:
    """Parse a Prometheus text exposition body.

    Returns ``(metric, labels_canonical, value)`` triples. Comment/metadata
    lines are skipped. Non-finite literal values (NaN, ±Inf) are stored as
    ``None``; SQLite cannot hold them and the dashboard treats them as
    absent. (Histogram ``le="+Inf"`` buckets carry finite counts — the
    ``+Inf`` there is a label, not a value.)
    """
    samples: list[tuple[str, str, float | None]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _SAMPLE_RE.match(line)
        if match is None:
            continue
        raw = match.group("value")
        try:
            value: float | None = float(raw)
            if not math.isfinite(value):
                value = None
        except ValueError:
            continue
        samples.append((match.group("metric"), normalize_labels(match.group("labels")), value))
    return samples


def parse_meta(text: str) -> dict[str, dict[str, str]]:
    """Extract Prometheus exposition metadata: ``# TYPE`` / ``# HELP`` lines.

    Returns ``{metric_name: {"type": ..., "help": ...}}``. These are the
    honest "what does this measure" descriptions — the dashboard shows them
    as hints instead of guessing (t_metrics_dashboard: metric hints).
    """
    meta: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        # split(None, 3) keeps the remainder (help text with spaces) intact:
        # ['#', 'HELP', <metric>, <help...>] / ['#', 'TYPE', <metric>, <type>]
        if line.startswith("# TYPE "):
            parts = line.split(None, 3)
            if len(parts) >= 4:
                meta.setdefault(parts[2], {})["type"] = parts[3]
        elif line.startswith("# HELP "):
            parts = line.split(None, 3)
            if len(parts) >= 4:
                meta.setdefault(parts[2], {})["help"] = parts[3]
    return meta


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------


def scrape_source(
    port: int,
    service: str,
    timeout: float = SCRAPE_TIMEOUT,
) -> dict[str, Any]:
    """Fetch one ``/metrics`` endpoint. Never raises; outcome in the dict."""
    url = f"http://127.0.0.1:{port}/metrics"
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            http_code = response.status
    except Exception as exc:  # fail-soft: dead source is data, not a crash
        return {
            "source": service,
            "ok": False,
            "http_code": None,
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "samples": [],
            "meta": {},
            "error": f"{type(exc).__name__}: {exc}"[:300],
        }
    return {
        "source": service,
        "ok": True,
        "http_code": http_code,
        "latency_ms": round((time.monotonic() - started) * 1000, 2),
        "samples": parse_body(body),
        "meta": parse_meta(body),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts     REAL NOT NULL,
    source TEXT NOT NULL,
    metric TEXT NOT NULL,
    labels TEXT NOT NULL DEFAULT '',
    value  REAL
);
CREATE INDEX IF NOT EXISTS idx_samples_metric_ts ON samples(metric, labels, ts);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS scrape_status (
    ts         REAL NOT NULL,
    source     TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    http_code  INTEGER,
    latency_ms REAL,
    n_samples  INTEGER,
    error      TEXT
);
CREATE INDEX IF NOT EXISTS idx_status_ts ON scrape_status(ts);
CREATE TABLE IF NOT EXISTS source_alerts (
    source   TEXT PRIMARY KEY,
    state    TEXT NOT NULL,
    since_ts REAL NOT NULL,
    message  TEXT
);
CREATE TABLE IF NOT EXISTS metric_meta (
    metric TEXT PRIMARY KEY,
    type   TEXT,
    help   TEXT
);
"""


def open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def purge(
    conn: sqlite3.Connection,
    db_path: Path,
    now: float,
    retention_days: float = RETENTION_DAYS,
    max_db_mb: float = MAX_DB_MB,
) -> dict[str, Any]:
    """Enforce hard retention (Sheckley-1 guard). Returns deleted counts."""
    cutoff = now - retention_days * 86400
    deleted_samples = conn.execute(
        "DELETE FROM samples WHERE ts < ?", (cutoff,)
    ).rowcount
    deleted_status = conn.execute(
        "DELETE FROM scrape_status WHERE ts < ?", (cutoff,)
    ).rowcount
    conn.commit()

    size_mb = db_path.stat().st_size / 1024 / 1024 if db_path.exists() else 0.0
    vacuumed = False
    if size_mb > max_db_mb:
        # Oldest 20% of samples go, then compact the file.
        conn.execute(
            """
            DELETE FROM samples WHERE ts IN (
                SELECT ts FROM samples ORDER BY ts ASC LIMIT (
                    SELECT CAST(COUNT(*) * 0.2 AS INTEGER) FROM samples
                )
            )
            """
        )
        conn.commit()
        conn.execute("VACUUM")
        vacuumed = True
    return {
        "deleted_samples": deleted_samples,
        "deleted_status": deleted_status,
        "size_mb_before_purge_cap": round(size_mb, 2),
        "vacuumed": int(vacuumed),
    }


def evaluate_alerts(
    conn: sqlite3.Connection,
    now: float,
    staleness_hours: float = STALENESS_ALERT_HOURS,
) -> list[dict[str, Any]]:
    """Card 5 — staleness alert evaluation ("source silent > 2h").

    For every source seen in scrape_status:
    - last successful scrape older than ``staleness_hours`` → state
      ``silent``;
    - no successful scrape ever → state ``never_reported``;
    - healthy → alert row removed (resolved).

    ``source_alerts`` holds ONLY active alerts (one row per source), so the
    dashboard banner and /api/alerts read current state without replay.
    Returns the active alert list after evaluation.
    """
    cutoff = now - staleness_hours * 3600
    rows = conn.execute(
        """
        SELECT s.source,
               MAX(CASE WHEN s.ok = 1 THEN s.ts END) AS last_ok,
               MIN(s.ts) AS first_seen
        FROM scrape_status s
        GROUP BY s.source
        """
    ).fetchall()
    active: list[dict[str, Any]] = []
    for r in rows:
        source = r["source"]
        last_ok = r["last_ok"]
        if last_ok is None:
            state = "never_reported"
            since = r["first_seen"]
            message = f"source {source} has never reported successfully"
        elif last_ok < cutoff:
            state = "silent"
            since = last_ok
            age_h = (now - last_ok) / 3600
            message = (
                f"source {source} silent for {age_h:.1f}h "
                f"(> {staleness_hours:.1f}h threshold)"
            )
        else:
            conn.execute("DELETE FROM source_alerts WHERE source = ?", (source,))
            continue
        conn.execute(
            """
            INSERT INTO source_alerts (source, state, since_ts, message)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                state = excluded.state,
                since_ts = excluded.since_ts,
                message = excluded.message
            """,
            (source, state, since, message),
        )
        active.append({
            "source": source,
            "state": state,
            "since_ts": since,
            "message": message,
        })
    conn.commit()
    active.sort(key=lambda a: a["source"])
    return active


def run_once(
    db_path: Path = DB_PATH,
    endpoints: tuple[tuple[int, str], ...] = ENDPOINTS,
    retention_days: float = RETENTION_DAYS,
    max_db_mb: float = MAX_DB_MB,
    staleness_hours: float = STALENESS_ALERT_HOURS,
    now: float | None = None,
) -> dict[str, Any]:
    """Scrape all sources, persist snapshots, enforce retention."""
    now = now if now is not None else time.time()
    conn = open_db(db_path)
    summary: dict[str, Any] = {
        "ts": now,
        "sources": 0,
        "ok": 0,
        "failed": 0,
        "samples_written": 0,
        "per_source": [],
    }
    try:
        for port, service in endpoints:
            result = scrape_source(port, service)
            summary["sources"] += 1
            if result["ok"]:
                summary["ok"] += 1
            else:
                summary["failed"] += 1
            conn.executemany(
                "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
                [(now, service, metric, labels, value)
                 for metric, labels, value in result["samples"]],
            )
            if result["meta"]:
                conn.executemany(
                    """INSERT INTO metric_meta (metric, type, help) VALUES (?, ?, ?)
                       ON CONFLICT(metric) DO UPDATE SET
                           type = COALESCE(excluded.type, metric_meta.type),
                           help = COALESCE(excluded.help, metric_meta.help)""",
                    [(name, m.get("type"), m.get("help"))
                     for name, m in result["meta"].items()],
                )
                summary["meta_captured"] = summary.get("meta_captured", 0) + len(result["meta"])
            conn.execute(
                "INSERT INTO scrape_status "
                "(ts, source, ok, http_code, latency_ms, n_samples, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    now,
                    service,
                    int(result["ok"]),
                    result["http_code"],
                    result["latency_ms"],
                    len(result["samples"]),
                    result["error"],
                ),
            )
            summary["samples_written"] += len(result["samples"])
            summary["per_source"].append({
                "source": service,
                "ok": result["ok"],
                "http_code": result["http_code"],
                "n_samples": len(result["samples"]),
                "latency_ms": result["latency_ms"],
                "error": result["error"],
            })
        conn.commit()
        summary["purge"] = purge(conn, db_path, now, retention_days, max_db_mb)
        summary["alerts"] = evaluate_alerts(conn, now, staleness_hours)
    finally:
        conn.close()
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eidos metrics snapshot scraper (one-shot)")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="SQLite path")
    parser.add_argument("--retention-days", type=float, default=RETENTION_DAYS)
    parser.add_argument("--max-db-mb", type=float, default=MAX_DB_MB)
    parser.add_argument(
        "--staleness-hours", type=float, default=STALENESS_ALERT_HOURS,
        help="alert threshold: source silent longer than this (hours)",
    )
    args = parser.parse_args(argv)

    summary = run_once(
        db_path=args.db,
        retention_days=args.retention_days,
        max_db_mb=args.max_db_mb,
        staleness_hours=args.staleness_hours,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())