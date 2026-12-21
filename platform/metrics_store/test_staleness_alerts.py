"""t_metrics_dashboard Card 5 — staleness alert tests.

evaluate_alerts logic on a seeded store, run_once integration with a dead
endpoint, and the /api/alerts + /metrics HTTP surface. Real SQLite, real
HTTP server, no mocks.
"""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest
from dashboard_server import alerts as alerts_query
from dashboard_server import metrics_text, serve
from metrics_scraper import evaluate_alerts, open_db, run_once

T0 = 1_800_000_000.0
HOUR = 3600.0


def _status(db, source, ts, ok):
    conn = open_db(db)
    conn.execute(
        "INSERT INTO scrape_status (ts, source, ok, http_code, latency_ms, "
        "n_samples, error) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ts, source, int(ok), 200 if ok else None, 5.0, 1 if ok else 0,
         None if ok else "URLError"),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# evaluate_alerts
# ---------------------------------------------------------------------------


def test_silent_source_alerts(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    # healthy until exactly 3h ago, dead since
    _status(db, "svc-a", T0 - 3 * HOUR, True)
    _status(db, "svc-a", T0 - 2 * HOUR, False)
    _status(db, "svc-a", T0 - 600, False)
    conn = open_db(db)
    active = evaluate_alerts(conn, now=T0, staleness_hours=2.0)
    conn.close()
    assert len(active) == 1
    assert active[0]["source"] == "svc-a"
    assert active[0]["state"] == "silent"
    assert "3.0h" in active[0]["message"]


def test_healthy_source_resolves(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    _status(db, "svc-a", T0 - 10 * 60, True)  # last ok 10 min ago
    conn = open_db(db)
    # pre-existing alert row (source went silent, then recovered)
    conn.execute(
        "INSERT INTO source_alerts (source, state, since_ts, message) "
        "VALUES (?, ?, ?, ?)",
        ("svc-a", "silent", T0 - 3 * HOUR, "stale"),
    )
    conn.commit()
    active = evaluate_alerts(conn, now=T0, staleness_hours=2.0)
    rows = conn.execute("SELECT COUNT(*) FROM source_alerts").fetchone()[0]
    conn.close()
    assert active == []
    assert rows == 0  # recovered → alert row removed


def test_never_reported_source(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    _status(db, "svc-bad", T0 - 4 * HOUR, False)
    _status(db, "svc-bad", T0 - 60, False)
    conn = open_db(db)
    active = evaluate_alerts(conn, now=T0, staleness_hours=2.0)
    conn.close()
    assert len(active) == 1
    assert active[0]["state"] == "never_reported"
    assert active[0]["since_ts"] == T0 - 4 * HOUR  # first seen


def test_run_once_includes_alerts(tmp_path):
    db = tmp_path / "snap.sqlite"
    # port 1: nothing listens → dead source
    summary = run_once(
        db_path=db, endpoints=((1, "dead-service"),), now=T0,
        staleness_hours=2.0,
    )
    assert summary["alerts"] == [{
        "source": "dead-service",
        "state": "never_reported",
        "since_ts": T0,
        "message": "source dead-service has never reported successfully",
    }]
    conn = open_db(db)  # row_factory-aware
    rows = conn.execute("SELECT source, state FROM source_alerts").fetchall()
    conn.close()
    assert [(r["source"], r["state"]) for r in rows] == [("dead-service", "never_reported")]


# ---------------------------------------------------------------------------
# dashboard query layer + HTTP surface
# ---------------------------------------------------------------------------


def test_alerts_query_and_metrics_text(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    _status(db, "svc-a", T0 - 3 * HOUR, True)
    _status(db, "svc-a", T0 - 600, False)
    _status(db, "svc-fresh", T0 - 60, True)
    conn = open_db(db)
    evaluate_alerts(conn, now=T0, staleness_hours=2.0)
    conn.close()

    from dashboard_server import _connect

    conn = _connect(db)
    q = alerts_query(conn)
    text = metrics_text(conn, now=T0)
    conn.close()

    assert [a["source"] for a in q["alerts"]] == ["svc-a"]
    assert q["alerts"][0]["state"] == "silent"

    assert "eidos_metrics_source_last_success_timestamp" in text
    assert 'eidos_metrics_source_silent{source="svc-a"} 1' in text
    assert 'eidos_metrics_source_silent{source="svc-fresh"} 0' in text
    # heartbeat of the silent source equals its last ok ts
    assert f'eidos_metrics_source_last_success_timestamp{{source="svc-a"}} {T0 - 3 * HOUR:.6f}' in text


def test_alerts_query_missing_table(tmp_path):
    db = tmp_path / "snap.sqlite"
    conn = open_db(db)
    conn.execute("DROP TABLE source_alerts")
    conn.commit()
    conn.close()
    from dashboard_server import _connect

    conn = _connect(db)
    q = alerts_query(conn)
    conn.close()
    assert q["alerts"] == []
    assert "not created yet" in q.get("note", "")


@pytest.fixture
def server(tmp_path):
    import time as _time

    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    # wall-clock-relative seed: /metrics computes with the real clock
    now = _time.time()
    _status(db, "svc-a", now - 3 * HOUR, True)
    _status(db, "svc-a", now - 600, False)
    conn = open_db(db)
    evaluate_alerts(conn, now=now, staleness_hours=2.0)
    conn.close()
    srv = serve("127.0.0.1", 0, db)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _get(url: str):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read()


def test_api_alerts_endpoint(server):
    status, body = _get(server + "/api/alerts")
    assert status == 200
    data = json.loads(body)
    assert data["alerts"][0]["source"] == "svc-a"


def test_metrics_endpoint(server):
    status, body = _get(server + "/metrics")
    assert status == 200
    text = body.decode()
    assert 'eidos_metrics_source_silent{source="svc-a"} 1' in text
    assert "# TYPE eidos_metrics_source_last_success_timestamp gauge" in text


def test_page_has_alert_banner(server):
    status, body = _get(server + "/")
    assert b'id="alerts-banner"' in body