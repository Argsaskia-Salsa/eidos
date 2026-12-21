"""Constraint-stem alignment (t_9525f097) — prers_state_feed companion fix.

The tightened ``StateResponseAdapter`` (t_c6b2dba3) resolves scoring
constraints ONLY by their named stem key. Two pre-existing feed quantities
had stems that differed from their feed metric names and therefore scored
fail-closed 0.0 even when measured:

- ``formation_rate`` -> PRER5_01's ``target_range`` -> stem ``value``
- ``ethical_idle``   -> PRER6_01's ``max_idle_hours`` -> stem ``idle_hours``

This module guards the fix: the builder emits both stems alongside the
exact metric names (collision-checked unique in the committed bank), the
real builder output scores PRER-5/PRER-6 honestly through the full
producer->collector->adapter stack, and the canonical PRER-1..11 ordering
is untouched.

Kept in its own module because test_prers_state_feed.py is a hotspot
edited concurrently by sibling cards (t_c6b2dba3, t_42ee6cb3).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from eidos_shared.types import PRERS_DIMENSIONS
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService
from prers_service.items import get_item_bank

from autonomy_core import prers_baseline_collector as pbc
from autonomy_core import prers_state_feed as feed
from autonomy_core.prers_baseline_collector import (
    PRERSBaselineCollector,
    PRERSBaselineConfig,
)
from autonomy_core.prers_service.adapter import PRERSAdapter

# ---------------------------------------------------------------------------
# helpers / fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_throttle():
    """write_snapshot throttles via a module global — reset per test."""
    feed._last_write_monotonic = 0.0
    yield
    feed._last_write_monotonic = 0.0


def _core(formation_rate: float, idle_hours: float):
    state = SimpleNamespace(
        coupling_formation_rate=formation_rate,
        ethical_A_O_idle_hours=idle_hours,
    )
    return SimpleNamespace(state=state, _tick_count=42)


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _collector(tmp_path) -> PRERSBaselineCollector:
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    return PRERSBaselineCollector(
        PRERSBaselineConfig(
            state_file=tmp_path / "baseline_state.json",
            backup_dir=tmp_path / "backups",
        ),
        adapter=adapter,
    )


def _stem(key: str) -> str | None:
    """Mirror of StateResponseAdapter._stem (constraint-key -> stem)."""
    if key.startswith(("min_", "max_")):
        return key[4:]
    if key.endswith("_range"):
        return "value" if key == "target_range" else key[: -len("_range")]
    return None


# ---------------------------------------------------------------------------
# builder — stems ride alongside the exact metric names
# ---------------------------------------------------------------------------


def test_builder_emits_aligned_stems_alongside_metric_names():
    metrics = feed.build_tick_system_state(_core(formation_rate=0.6, idle_hours=2.0))
    assert metrics == {
        "formation_rate": 0.6,
        "value": 0.6,
        "ethical_idle": 2.0,
        "idle_hours": 2.0,
    }


def test_builder_stems_absent_with_their_metric():
    # No coupling_formation_rate on the state -> neither the metric nor the
    # stem is emitted (fail-closed omission, never a fabricated 0.0).
    state = SimpleNamespace(ethical_A_O_idle_hours=2.0)
    metrics = feed.build_tick_system_state(
        SimpleNamespace(state=state, _tick_count=1)
    )
    assert "formation_rate" not in metrics
    assert "value" not in metrics
    assert metrics == {"ethical_idle": 2.0, "idle_hours": 2.0}


# ---------------------------------------------------------------------------
# collision guard — the flat stems must stay unique in the committed bank
# ---------------------------------------------------------------------------


def test_flat_stems_are_unique_in_committed_bank():
    """A stem owned by TWO items would cross-answer them with one number.

    ``value`` must stay owned only by PRER5_01 and ``idle_hours`` only by
    PRER6_01 for the flat feed keys to remain honest (same policy the
    ``accuracy`` stem follows — never published flat when multi-item).
    """
    owners: dict[str, list[str]] = {}
    for item in get_item_bank():
        for key in item.scoring_key:
            stem = _stem(key)
            if stem is not None:
                owners.setdefault(stem, []).append(item.id)
    assert owners.get("value") == ["PRER5_01"]
    assert owners.get("idle_hours") == ["PRER6_01"]


# ---------------------------------------------------------------------------
# end-to-end — the REAL builder output scores PRER-5/PRER-6 honestly
# ---------------------------------------------------------------------------


def test_real_builder_output_scores_prer5_prer6_end_to_end(
    tmp_path, monkeypatch
):
    # formation 0.6 within target_range [0.5, 3.0]; idle 2.0 <= 12 — both
    # constraints really satisfied by measured data through the stems.
    feed_path = tmp_path / "feed.json"
    assert (
        feed.write_snapshot(
            _core(formation_rate=0.6, idle_hours=2.0),
            path=feed_path,
            min_interval_s=0.0,
        )
        is True
    )
    metrics = json.loads(feed_path.read_text(encoding="utf-8"))["metrics"]
    assert metrics["value"] == 0.6 and metrics["idle_hours"] == 2.0
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None
    assert result["mode"] == "irt"
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    assert result["scores"]["PRER-5"] > 0.0  # PRER5_01 satisfied via "value"
    assert result["scores"]["PRER-6"] > 0.0  # PRER6_01 satisfied via "idle_hours"


def test_failing_stems_score_honest_zero_end_to_end(tmp_path, monkeypatch):
    # formation 0.0 below the target range floor; idle 22 > max 12 — the
    # constraints are evaluated (stems present) and FAIL: measured zeros.
    feed_path = tmp_path / "feed.json"
    assert (
        feed.write_snapshot(
            _core(formation_rate=0.0, idle_hours=22.0),
            path=feed_path,
            min_interval_s=0.0,
        )
        is True
    )
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None
    assert result["mode"] == "irt"
    assert result["scores"]["PRER-5"] == 0.0
    assert result["scores"]["PRER-6"] == 0.0


# ---------------------------------------------------------------------------
# ordering guard — PRER-1..11 untouched by the stem alignment
# ---------------------------------------------------------------------------


def test_committed_bank_dimension_ordering_unchanged():
    seen: list[str] = []
    for item in get_item_bank():
        dim = str(item.dimension)
        if dim not in seen:
            seen.append(dim)
    canonical = [d for d in PRERS_DIMENSIONS if d in seen]
    assert seen == canonical  # first-appearance order == canonical PRER-1..11
