"""t_metrics_dashboard Card 2 — metrics snapshot store tests.

Real components only: a local ThreadingHTTPServer serves a Prometheus body,
SQLite on tmp_path holds the store. No mocks.
"""

from __future__ import annotations

import http.server
import sqlite3
import threading
import time

import pytest

from metrics_scraper import (
    normalize_labels,
    open_db,
    parse_body,
    purge,
    run_once,
    scrape_source,
)

_BODY = """# HELP eidos_requests_total Total requests
# TYPE eidos_requests_total counter
eidos_requests_total{service="autonomy-core"} 42
eidos_errors_total 0
eidos_phi_latency_seconds_bucket{le="0.1"} 7
eidos_phi_latency_seconds_bucket{le="+Inf"} 7
eidos_nan_metric NaN
"""


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------


def test_parse_body_extracts_samples_skips_metadata():
    samples = parse_body(_BODY)
    names = [m for m, _, _ in samples]
    assert "eidos_requests_total" in names
    assert names.count("eidos_phi_latency_seconds_bucket") == 2
    # HELP/TYPE lines never become samples
    assert "eidos_requests_total Total requests" not in names


def test_parse_body_label_values_and_nonfinite():
    samples = {(m, l): v for m, l, v in parse_body(_BODY)}
    assert samples[("eidos_requests_total", "service=autonomy-core")] == 42.0
    assert samples[("eidos_errors_total", "")] == 0.0
    # A literal non-finite VALUE is stored as None (SQLite cannot hold it).
    assert samples[("eidos_nan_metric", "")] is None
    # The le="+Inf" bucket carries a finite count; +Inf lives in the LABEL.
    inf_key = ("eidos_phi_latency_seconds_bucket", "le=+Inf")
    assert samples[inf_key] == 7.0


def test_normalize_labels_canonical_order():
    raw = 'b="2",a="1",c="3"'
    assert normalize_labels(raw) == "a=1,b=2,c=3"
    assert normalize_labels("") == ""
    assert normalize_labels(None) == ""


# ---------------------------------------------------------------------------
# scraping (real HTTP server, fail-soft)
# ---------------------------------------------------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            payload = _BODY.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):  # noqa: A002 — silence logging
        pass


@pytest.fixture
def metrics_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


def test_scrape_source_ok(metrics_server):
    result = scrape_source(metrics_server, "test-service")
    assert result["ok"] is True
    assert result["http_code"] == 200
    assert len(result["samples"]) == 5
    assert result["error"] is None


def test_scrape_source_dead_port_fail_soft():
    # Port 1 is discard-only; nothing listens. Must not raise.
    result = scrape_source(1, "dead-service", timeout=1.0)
    assert result["ok"] is False
    assert result["samples"] == []
    assert result["error"] is not None


# ---------------------------------------------------------------------------
# run_once end-to-end + retention (Sheckley-1 guard)
# ---------------------------------------------------------------------------


def test_run_once_end_to_end(tmp_path, metrics_server):
    db = tmp_path / "snap.sqlite"
    endpoints = ((metrics_server, "live-service"), (1, "dead-service"))
    summary = run_once(db_path=db, endpoints=endpoints, now=1_800_000_000.0)

    assert summary["sources"] == 2
    assert summary["ok"] == 1
    assert summary["failed"] == 1
    assert summary["samples_written"] == 5

    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT source, metric, labels, value FROM samples ORDER BY metric, labels"
    ).fetchall()
    assert len(rows) == 5
    assert all(r[0] == "live-service" for r in rows)
    status = conn.execute(
        "SELECT source, ok, n_samples FROM scrape_status ORDER BY source"
    ).fetchall()
    assert status == [("dead-service", 0, 0), ("live-service", 1, 5)]
    conn.close()


def test_purge_removes_rows_beyond_retention(tmp_path):
    db = tmp_path / "snap.sqlite"
    conn = open_db(db)
    now = 1_800_000_000.0
    old_ts = now - 8 * 86400  # beyond 7-day retention
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        [
            (old_ts, "s", "old_metric", "", 1.0),
            (now - 86400, "s", "fresh_metric", "", 2.0),
        ],
    )
    conn.execute(
        "INSERT INTO scrape_status (ts, source, ok, n_samples) VALUES (?, ?, ?, ?)",
        (old_ts, "s", 1, 1),
    )
    conn.commit()

    result = purge(conn, db, now, retention_days=7.0)
    assert result["deleted_samples"] == 1
    assert result["deleted_status"] == 1
    remaining = [r[0] for r in conn.execute("SELECT metric FROM samples")]
    assert remaining == ["fresh_metric"]
    conn.close()


def test_size_cap_purges_and_vacuums(tmp_path):
    db = tmp_path / "snap.sqlite"
    conn = open_db(db)
    now = 1_800_000_000.0
    # 1000 rows spread over the retention window; cap forces the oldest 20%.
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        [(now - i * 100, "s", "m", "", float(i)) for i in range(1000)],
    )
    conn.commit()
    conn.close()

    # max_db_mb=0.000001 forces the cap branch on any non-empty file.
    result = purge(
        sqlite3.connect(db), db, now, retention_days=7.0, max_db_mb=0.000001
    )
    assert result["vacuumed"] == 1
    conn = sqlite3.connect(db)
    remaining = conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    assert 700 <= remaining <= 850  # oldest ~20% gone, batch intact
    conn.close()