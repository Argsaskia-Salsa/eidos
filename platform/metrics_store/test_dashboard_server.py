"""t_metrics_dashboard Card 3 — dashboard server + data layer tests.

Seeds a real SQLite store (no mocks), exercises the query layer directly,
and boots the HTTP server on an ephemeral port for end-to-end checks.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.request

import pytest
from dashboard_server import _connect, changes, history, serve, snapshot
from metrics_scraper import open_db

T0 = 1_800_000_000.0
BATCH = 300.0  # 5-min cadence


def _seed(db_path) -> None:
    """Three batches: rise/fall/flat series, a new series, a vanished one."""
    conn = open_db(db_path)
    rows = []
    # batch t0
    rows.append((T0, "svc-a", "counter_total", "", 10.0))
    rows.append((T0, "svc-a", "stress_level", "channel=a_w", 0.2))
    rows.append((T0, "svc-b", "phi_value", "", 1.0))
    rows.append((T0, "svc-a", "gone_metric", "", 5.0))
    # batch t1: counter rises, stress falls, phi flat;
    # "gone_metric" (t0 only) disappears
    rows.append((T0 + BATCH, "svc-a", "counter_total", "", 12.5))
    rows.append((T0 + BATCH, "svc-a", "stress_level", "channel=a_w", 0.1))
    rows.append((T0 + BATCH, "svc-b", "phi_value", "", 1.0))
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    # batch t2 (latest): counter rises again, stress rises back, phi flat;
    # "new_series" appears for the first time (absent from t1)
    rows = [
        (T0 + 2 * BATCH, "svc-a", "counter_total", "", 15.0),
        (T0 + 2 * BATCH, "svc-a", "stress_level", "channel=a_w", 0.3),
        (T0 + 2 * BATCH, "svc-b", "phi_value", "", 1.0),
        (T0 + 2 * BATCH, "svc-a", "new_series", "", 7.0),
    ]
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    # scrape status: svc-a ok, svc-b failing (latest entries)
    conn.executemany(
        "INSERT INTO scrape_status (ts, source, ok, http_code, latency_ms, "
        "n_samples, error) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (T0 + 2 * BATCH, "svc-a", 1, 200, 12.0, 4, None),
            (T0 + 2 * BATCH, "svc-b", 0, None, 5001.0, 0, "URLError: refused"),
        ],
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# data layer
# ---------------------------------------------------------------------------


def test_snapshot_deltas_and_states(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    conn = _connect(db)
    snap = snapshot(conn)
    conn.close()

    by_key = {(s["source"], s["metric"], s["labels"]): s for s in snap["series"]}
    rising = by_key[("svc-a", "counter_total", "")]
    assert rising["value"] == 15.0
    assert rising["prev_value"] == 12.5
    assert rising["delta"] == pytest.approx(2.5)
    assert rising["changed"] is True
    assert rising["state"] == "changed"

    flat = by_key[("svc-b", "phi_value", "")]
    assert flat["delta"] == 0.0
    assert flat["changed"] is False
    assert flat["state"] == "ok"

    new = by_key[("svc-a", "new_series", "")]
    assert new["state"] == "new"
    assert new["prev_value"] is None
    assert new["changed"] is True

    # gone_metric existed only in T0 (two batches ago): it is in neither the
    # latest nor the previous batch, so it is correctly absent — "disappeared"
    # covers series present in the PREVIOUS batch but gone from the latest.
    assert ("svc-a", "gone_metric", "") not in by_key


def test_snapshot_disappeared_series(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    conn = open_db(db)
    # add gone_metric to the PREVIOUS batch (T1) so it is "in prev, gone from latest"
    conn.execute(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        (T0 + BATCH, "svc-a", "gone_metric", "", 3.0),
    )
    conn.commit()
    conn.close()

    conn = _connect(db)
    snap = snapshot(conn)
    conn.close()
    gone = [
        s for s in snap["series"]
        if (s["source"], s["metric"]) == ("svc-a", "gone_metric")
    ]
    assert len(gone) == 1
    assert gone[0]["state"] == "disappeared"
    assert gone[0]["value"] is None
    assert gone[0]["prev_value"] == 3.0
    assert gone[0]["changed"] is True


def test_snapshot_sources_latest_status(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    conn = _connect(db)
    snap = snapshot(conn)
    conn.close()
    status = {s["source"]: s for s in snap["sources"]}
    assert status["svc-a"]["ok"] == 1
    assert status["svc-b"]["ok"] == 0
    assert status["svc-b"]["error"] == "URLError: refused"


def test_history_window(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    conn = _connect(db)
    hist = history(conn, batches=2)
    conn.close()
    # only the last 2 batches (T1, T2) are in the window
    series = {(s["source"], s["metric"], s["labels"]): s["points"] for s in hist["series"]}
    pts = series[("svc-a", "counter_total", "")]
    assert [p[1] for p in pts] == [12.5, 15.0]
    # gone_metric (T0 only) is outside the window
    assert ("svc-a", "gone_metric", "") not in series


def test_empty_store_fail_soft(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    conn = _connect(db)
    snap = snapshot(conn)
    hist = history(conn)
    conn.close()
    assert snap["series"] == []
    assert snap["latest_batch_ts"] is None
    assert hist["series"] == []


# ---------------------------------------------------------------------------
# HTTP end-to-end
# ---------------------------------------------------------------------------


@pytest.fixture
def server(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    srv = serve("127.0.0.1", 0, db)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _get(url: str):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read()


def test_page_and_health(server):
    status, body = _get(server + "/health")
    assert status == 200
    assert json.loads(body)["ok"] is True

    status, body = _get(server + "/")
    assert status == 200
    assert b"Eidos Observability Dashboard" in body


def test_api_snapshot_and_history(server):
    status, body = _get(server + "/api/snapshot")
    assert status == 200
    snap = json.loads(body)
    assert snap["latest_batch_ts"] == T0 + 2 * BATCH
    keys = {(s["source"], s["metric"]) for s in snap["series"]}
    assert ("svc-a", "counter_total") in keys
    assert len(snap["sources"]) == 2

    status, body = _get(server + "/api/history")
    assert status == 200
    hist = json.loads(body)
    assert hist["window_batches"] == 48
    assert any(s["metric"] == "counter_total" for s in hist["series"])


def test_api_404(server):
    try:
        _get(server + "/nope")
        assert False, "expected HTTPError"
    except urllib.error.HTTPError as exc:
        assert exc.code == 404


# ---------------------------------------------------------------------------
# Card 4 — change detection
# ---------------------------------------------------------------------------


def test_changes_counts_and_top_deltas(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)
    conn = _connect(db)
    chg = changes(conn)
    conn.close()
    # latest=T2 vs prev=T1: counter +2.5, stress +0.2 changed;
    # phi flat; new_series new; gone_metric (T0-only) not counted anywhere
    assert chg["counts"]["changed"] == 2
    assert chg["counts"]["new"] == 1
    assert chg["counts"]["disappeared"] == 0
    top = chg["top_deltas"]
    assert top[0]["metric"] == "counter_total"
    assert top[0]["delta"] == pytest.approx(2.5)
    assert top[1]["metric"] == "stress_level"


def test_changes_frozen_detection(tmp_path):
    db = tmp_path / "snap.sqlite"
    conn = open_db(db)
    # 12 batches: frozen (constant, every batch), moving (varies),
    # intermittent (constant but only half the batches)
    n = 12
    rows = []
    for i in range(n):
        ts = T0 + i * BATCH
        rows.append((ts, "svc-f", "frozen_metric", "", 5.0))
        rows.append((ts, "svc-f", "moving_metric", "", float(i)))
        if i % 2 == 0:
            rows.append((ts, "svc-f", "intermittent_metric", "", 9.0))
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) "
        "VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()
    query_conn = _connect(db)  # row_factory-aware read path
    chg = changes(query_conn, frozen_batches=n)
    query_conn.close()
    assert chg["counts"]["frozen"] == 1
    frozen_keys = {(f["metric"], f["labels"]) for f in chg["frozen"]}
    assert frozen_keys == {("frozen_metric", "")}
    entry = chg["frozen"][0]
    assert entry["last_value"] == 5.0
    assert entry["batches"] == n


def test_changes_empty_store(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    conn = _connect(db)
    chg = changes(conn)
    conn.close()
    assert chg["counts"] == {"changed": 0, "new": 0, "disappeared": 0, "frozen": 0}
    assert chg["top_deltas"] == []
    assert chg["frozen"] == []
    assert chg["latest_batch_ts"] is None


def test_api_changes_endpoint(server):
    status, body = _get(server + "/api/changes")
    assert status == 200
    chg = json.loads(body)
    assert chg["counts"]["changed"] == 2
    assert chg["frozen_window_batches"] == 12


# ---------------------------------------------------------------------------
# Card 4 regression guard: the RENDERED page script must parse.
# (A \" sequence inside the Python triple-quoted _PAGE unescapes to a bare
# quote in the served HTML and breaks the JS string — caught live once.)
# ---------------------------------------------------------------------------


def test_page_scripts_parse_with_node():
    import os
    import re
    import shutil
    import subprocess
    import tempfile

    import dashboard_server

    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available for JS parse check")
    for page_name in ("_PAGE", "_PRERS_PAGE"):
        page = getattr(dashboard_server, page_name)
        match = re.search(r"<script>(.*?)</script>", page, re.S)
        assert match, f"no script block in {page_name}"
        with tempfile.NamedTemporaryFile(
            "w", suffix=".js", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write(match.group(1))
            tmp_path = tmp.name
        try:
            result = subprocess.run(
                [node, "--check", tmp_path], capture_output=True, text=True
            )
        finally:
            os.unlink(tmp_path)
        assert result.returncode == 0, (
            f"{page_name} script does not parse: {result.stderr}"
        )