"""t_metrics_dashboard — noise tiering + metric hints (2026-12-21 task).

Runtime noise (python_*, go_*, process_*, *_created, build_info) is hidden
from the default view; metric hints come from the sources' # HELP lines,
captured by the scraper into metric_meta.
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request

import pytest
from dashboard_server import _connect, changes, serve, snapshot, tier_of
from metrics_scraper import open_db, parse_meta, run_once

T0 = 1_800_000_000.0
BATCH = 300.0


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------


def test_tier_of_classification():
    # runtime noise
    assert tier_of("python_gc_objects_collected_total") == "runtime"
    assert tier_of("process_cpu_seconds_total") == "runtime"
    assert tier_of("go_memstats_alloc_bytes") == "runtime"
    assert tier_of("jvm_memory_used_bytes") == "runtime"
    assert tier_of("eidos_autonomy_tick_created") == "runtime"  # timestamp noise
    assert tier_of("eidos_build_info") == "runtime"  # version info
    # behavior stays visible
    assert tier_of("eidos_autonomy_tick_stress") == "behavior"
    assert tier_of("eidos_prers_baseline_dimension_score") == "behavior"
    assert tier_of("alertmanager_alerts") == "behavior"


# ---------------------------------------------------------------------------
# exposition metadata
# ---------------------------------------------------------------------------


def test_parse_meta_extracts_help_and_type():
    body = (
        "# HELP eidos_autonomy_tick_stress Current composite stress level.\n"
        "# TYPE eidos_autonomy_tick_stress gauge\n"
        "eidos_autonomy_tick_stress 0.15\n"
        "# HELP python_gc_objects_collected_total Objects collected.\n"
        "# TYPE python_gc_objects_collected_total counter\n"
    )
    meta = parse_meta(body)
    assert meta["eidos_autonomy_tick_stress"]["help"] == (
        "Current composite stress level."
    )
    assert meta["eidos_autonomy_tick_stress"]["type"] == "gauge"
    assert meta["python_gc_objects_collected_total"]["help"] == "Objects collected."


_BODY = (
    "# HELP eidos_tick_total Ticks completed.\n"
    "# TYPE eidos_tick_total counter\n"
    "eidos_tick_total 3.0\n"
    "# HELP python_gc_objects_collected_total Objects collected.\n"
    "# TYPE python_gc_objects_collected_total counter\n"
    "python_gc_objects_collected_total 100.0\n"
)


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

    def log_message(self, format, *args):  # noqa: A002
        pass


@pytest.fixture
def metrics_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


def test_run_once_captures_metric_meta(tmp_path, metrics_server):
    db = tmp_path / "snap.sqlite"
    summary = run_once(db, endpoints=((metrics_server, "test-svc"),))
    assert summary["meta_captured"] == 2
    conn = open_db(db)
    rows = {r["metric"]: dict(r) for r in conn.execute("SELECT * FROM metric_meta")}
    conn.close()
    assert rows["eidos_tick_total"]["help"] == "Ticks completed."
    assert rows["eidos_tick_total"]["type"] == "counter"
    assert rows["python_gc_objects_collected_total"]["help"] == "Objects collected."


# ---------------------------------------------------------------------------
# snapshot + changes tiering
# ---------------------------------------------------------------------------


def _seed_tiers(db):
    conn = open_db(db)
    rows = []
    for ts, tick, gc in ((T0, 10.0, 100.0), (T0 + BATCH, 11.0, 200.0)):
        rows.append((ts, "svc-a", "eidos_tick_total", "", tick))
        rows.append((ts, "svc-a", "python_gc_objects_collected_total", "", gc))
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    conn.execute(
        "INSERT INTO metric_meta (metric, type, help) VALUES (?, ?, ?)",
        ("eidos_tick_total", "counter", "Ticks completed by the autonomy core."),
    )
    conn.commit()
    conn.close()


def test_snapshot_carries_tier_and_help(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed_tiers(db)
    conn = _connect(db)
    snap = snapshot(conn)
    conn.close()
    by_metric = {s["metric"]: s for s in snap["series"]}
    assert by_metric["eidos_tick_total"]["tier"] == "behavior"
    assert by_metric["eidos_tick_total"]["help"] == "Ticks completed by the autonomy core."
    assert by_metric["python_gc_objects_collected_total"]["tier"] == "runtime"
    assert by_metric["python_gc_objects_collected_total"]["help"] is None


def test_changes_excludes_runtime_by_default(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed_tiers(db)
    conn = _connect(db)
    default = changes(conn)
    with_runtime = changes(conn, include_runtime=True)
    conn.close()
    # default: only the behavior metric counts as changed
    assert default["counts"]["changed"] == 1
    assert [d["metric"] for d in default["top_deltas"]] == ["eidos_tick_total"]
    # runtime included: both changed, the big python delta leads
    assert with_runtime["counts"]["changed"] == 2
    assert with_runtime["top_deltas"][0]["metric"] == "python_gc_objects_collected_total"


def test_changes_endpoint_runtime_param(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed_tiers(db)
    srv = serve("127.0.0.1", 0, db)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/api/changes", timeout=5) as r:
            default = json.loads(r.read())
        with urllib.request.urlopen(base + "/api/changes?runtime=1", timeout=5) as r:
            runtime = json.loads(r.read())
    finally:
        srv.shutdown()
    assert default["counts"]["changed"] == 1
    assert runtime["counts"]["changed"] == 2


def test_page_has_toggles_refresh_and_hints():
    from dashboard_server import _PAGE

    assert 'id="show-runtime"' in _PAGE
    assert 'id="show-desc"' in _PAGE
    assert "↻ auto 60s" in _PAGE
    assert "onRuntimeToggle" in _PAGE
    assert "sampled every 5 min" in _PAGE