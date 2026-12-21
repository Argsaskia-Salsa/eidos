"""t_metrics_dashboard Card 6 — PRERS view tests.

Seeds a real store with PRERS baseline series (dimensions, assessment
mode, meta gauges) and checks extraction, natural ordering, frozen
detection, the VERIFIED/UNVERIFIED honesty rule, and the HTTP surface.
"""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest
from dashboard_server import _connect, prers_view, serve
from metrics_scraper import open_db

T0 = 1_800_000_000.0
BATCH = 300.0
SOURCE = "prers-baseline-collector"
DIM_METRIC = "eidos_prers_baseline_dimension_score"


def _seed(
    db,
    batches: int = 12,
    mode: str = "legacy-fallback",
    dims: tuple[str, ...] = ("PRER-1", "PRER-2", "PRER-10"),
    base: float = 0.5,
    latest_delta_dim: str | None = None,
    latest_delta: float = 0.2,
):
    """batches of PRERS baseline series; latest batch optionally moves one
    dimension by latest_delta."""
    conn = open_db(db)
    rows = []
    for i in range(batches):
        ts = T0 - (batches - 1 - i) * BATCH
        is_latest = i == batches - 1
        for dim in dims:
            value = base if dim != "PRER-2" else 0.7
            if is_latest and dim == latest_delta_dim:
                value += latest_delta
            rows.append((ts, SOURCE, DIM_METRIC, f"dimension={dim}", value))
        rows.append((ts, SOURCE, "eidos_prers_baseline_assessment_mode",
                     f"mode={mode}", 1.0))
        if is_latest:
            rows.append((ts, SOURCE, "eidos_prers_baseline_samples_total", "", 212.0))
            rows.append((ts, SOURCE, "eidos_prers_baseline_composite", "", -1.0))
            rows.append((ts, SOURCE, "eidos_prers_baseline_liveness", "", -1.0))
            rows.append((ts, SOURCE, "eidos_prers_baseline_alerts_triggered", "", 36.0))
    conn.executemany(
        "INSERT INTO samples (ts, source, metric, labels, value) "
        "VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# data layer
# ---------------------------------------------------------------------------


def test_prers_view_unverified_frozen_constant_vector(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db)  # 12 batches, constant 0.5/0.7, legacy-fallback
    conn = _connect(db)
    view = prers_view(conn)
    conn.close()

    assert view["available"] is True
    assert view["mode"] == "legacy-fallback"
    assert view["verified"] is False
    # human-readable dimension names (single source: motive.PRERS_DIMENSIONS)
    names = {d["dimension"]: d["name"] for d in view["dimensions"]}
    assert names == {"PRER-1": "Objectness", "PRER-2": "Agentness", "PRER-10": "Meta-learning"}
    # natural order: PRER-1, PRER-2, PRER-10 (not lexicographic)
    assert [d["dimension"] for d in view["dimensions"]] == ["PRER-1", "PRER-2", "PRER-10"]
    # voice-signature groupings (single source: motive.DIM_MAP; PRER-8-style
    # overlap covered by PRER-10 → adaptive + exploratory)
    sigs = {d["dimension"]: d["signatures"] for d in view["dimensions"]}
    assert sigs["PRER-1"] == ["strategic_A_W"]
    assert sigs["PRER-2"] == ["ethical_A_O"]
    assert sigs["PRER-10"] == ["adaptive_A_A", "exploratory_A_W"]
    # signature hints served for the legend/tooltips
    info = view["signature_info"]
    assert "ethical voice signature" in info["ethical_A_O"]
    assert "0.9" in info["ethical_A_O"]
    assert len(info) == 5
    assert all(d["frozen"] for d in view["dimensions"])
    assert all(d["delta"] == 0.0 for d in view["dimensions"])
    assert view["meta"]["samples_total"] == 212.0
    assert view["meta"]["alerts_triggered"] == 36.0
    # the honesty note names the PRERS-189 pattern explicitly
    assert "UNVERIFIED" in view["note"]
    assert "PRERS-189" in view["note"]
    assert "constant" in view["note"]


def test_prers_view_verified_mode_no_unverified_note(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db, mode="irt")
    conn = _connect(db)
    view = prers_view(conn)
    conn.close()
    assert view["verified"] is True
    assert view["note"] is None


def test_prers_view_delta_on_changed_dimension(tmp_path):
    db = tmp_path / "snap.sqlite"
    _seed(db, latest_delta_dim="PRER-2")
    conn = _connect(db)
    view = prers_view(conn)
    conn.close()
    dims = {d["dimension"]: d for d in view["dimensions"]}
    assert dims["PRER-2"]["value"] == pytest.approx(0.9)
    assert dims["PRER-2"]["delta"] == pytest.approx(0.2)
    assert dims["PRER-2"]["changed"] is True
    assert dims["PRER-1"]["delta"] == 0.0
    # one dimension moved → not ALL frozen → note is the plain UNVERIFIED one
    assert "UNVERIFIED" in view["note"]
    assert "PRERS-189" not in view["note"]


def test_prers_view_no_data(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    conn = _connect(db)
    view = prers_view(conn)
    conn.close()
    assert view["available"] is False
    assert view["dimensions"] == []


def test_prers_view_empty_store_no_crash(tmp_path):
    db = tmp_path / "snap.sqlite"
    open_db(db).close()
    conn = _connect(db)
    view = prers_view(conn)
    conn.close()
    assert view["available"] is False
    assert view["latest_batch_ts"] is None


# ---------------------------------------------------------------------------
# HTTP surface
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


def test_api_prers_endpoint(server):
    status, body = _get(server + "/api/prers")
    assert status == 200
    view = json.loads(body)
    assert view["available"] is True
    assert len(view["dimensions"]) == 3
    assert view["verified"] is False


def test_prers_page_and_nav_link(server):
    status, body = _get(server + "/prers")
    assert status == 200
    assert b"PRERS Baseline View" in body
    # voice-signature grouping UI present
    assert b'id="legend"' in body
    assert b"chip-ethical_A_O" in body
    assert b"sig-strategic_A_W" in body

    status, body = _get(server + "/")
    assert b'href="/prers"' in body