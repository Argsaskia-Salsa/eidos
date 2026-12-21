"""Variant B system_state feed — tick pipeline -> hourly baseline collector.

Card 1 finding #1 (t_metrics_dashboard): nothing passed ``system_state`` to
``assess_agent``, so every hourly baseline degraded to the legacy constant
{0.5, 0.7} (PRERS-189 pattern, surfaced by /prers as UNVERIFIED). These
tests cover the producer (prers_state_feed), the consumer
(_read_system_state_snapshot + collect_cron_sample wiring), and the
end-to-end promise: a fresh snapshot turns the assessment into a real
mode=irt vector with moving, exactly-named metrics.

Real components on tmp_path configs — no mocks of the assessment stack.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from eidos_shared.types import PRERS_DIMENSIONS
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService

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


def _fake_core(tick_count: int = 120):
    state = SimpleNamespace(
        ethical_A_O_idle_hours=2.5,
        coupling_formation_rate=0.4,
    )
    return SimpleNamespace(
        state=state,
        _tick_count=tick_count,
    )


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


def _write_snapshot(path, metrics, age_s: float = 0.0, **extra):
    payload = {
        "built_at": (datetime.now(UTC) - timedelta(seconds=age_s)).isoformat(),
        "source": "autonomy_core_tick",
        "tick_count": 1,
        "metrics": metrics,
        **extra,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


@pytest.fixture(autouse=True)
def _reset_throttle():
    """write_snapshot throttles via a module global — reset per test."""
    feed._last_write_monotonic = 0.0
    yield
    feed._last_write_monotonic = 0.0


# ---------------------------------------------------------------------------
# producer — build_tick_system_state
# ---------------------------------------------------------------------------


def test_builder_emits_exactly_named_metrics():
    # Only the two bank-named quantities the tick pipeline actually measures
    # (plus coherence when measured). cycles_per_hour is deliberately NOT
    # mapped: the bank's PRER4_02 metric is "transition_cycles" (state-graph
    # cycles), not the autonomy tick rate — a semantic mismatch, left absent.
    # Stem alignment (t_9525f097): the constraint stems the tightened
    # StateResponseAdapter resolves ride alongside — "idle_hours"
    # (PRER6_01 max_idle_hours) and "value" (PRER5_01 target_range).
    metrics = feed.build_tick_system_state(_fake_core())
    assert metrics == {
        "ethical_idle": 2.5,
        "idle_hours": 2.5,
        "formation_rate": 0.4,
        "value": 0.4,
    }


def test_builder_omits_coherence_when_not_measured():
    # Pipeline PERCEIVE degradation leaves result.coherence=None — the key
    # must be absent, never a fabricated 0.0.
    metrics = feed.build_tick_system_state(_fake_core(), coherence=None)
    assert "coherence" not in metrics


def test_builder_includes_measured_coherence():
    metrics = feed.build_tick_system_state(_fake_core(), coherence=0.82)
    assert metrics["coherence"] == pytest.approx(0.82)


# ---------------------------------------------------------------------------
# producer — write_snapshot
# ---------------------------------------------------------------------------


def test_snapshot_written_atomically_with_envelope(tmp_path):
    path = tmp_path / "feed.json"
    assert feed.write_snapshot(_fake_core(), path=path) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["source"] == "autonomy_core_tick"
    assert payload["metrics"]["ethical_idle"] == 2.5
    assert payload["tick_count"] == 120
    datetime.fromisoformat(payload["built_at"])  # parses


def test_snapshot_throttled_within_interval(tmp_path):
    path = tmp_path / "feed.json"
    assert feed.write_snapshot(_fake_core(), path=path) is True
    first = path.read_text(encoding="utf-8")
    assert feed.write_snapshot(_fake_core(), path=path) is False  # throttled
    assert path.read_text(encoding="utf-8") == first


def test_snapshot_fail_soft_on_unwritable_path(tmp_path):
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    # parent creation under an existing FILE must fail without raising
    assert feed.write_snapshot(_fake_core(), path=blocker / "feed.json") is False


# ---------------------------------------------------------------------------
# consumer — _read_system_state_snapshot
# ---------------------------------------------------------------------------


def test_reader_fresh_snapshot(tmp_path):
    path = tmp_path / "feed.json"
    _write_snapshot(path, {"ethical_idle": 1.0})
    collector = _collector(tmp_path)
    metrics, label = collector._read_system_state_snapshot(path=path)
    assert label == "tick_snapshot"
    assert metrics == {"ethical_idle": 1.0}


def test_reader_stale_snapshot(tmp_path):
    path = tmp_path / "feed.json"
    _write_snapshot(path, {"ethical_idle": 1.0}, age_s=3 * 3600)  # > 2h window
    collector = _collector(tmp_path)
    metrics, label = collector._read_system_state_snapshot(path=path)
    assert metrics is None
    assert label == "stale"


def test_reader_missing_snapshot(tmp_path):
    collector = _collector(tmp_path)
    metrics, label = collector._read_system_state_snapshot(path=tmp_path / "nope.json")
    assert metrics is None
    assert label == "absent"


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps({"built_at": datetime.now(UTC).isoformat()}),  # no metrics
        json.dumps({"metrics": {}, "built_at": datetime.now(UTC).isoformat()}),
        json.dumps({"metrics": {"a": 1}, "built_at": "yesterday"}),
        json.dumps([1, 2, 3]),
    ],
)
def test_reader_malformed_snapshot(tmp_path, raw):
    path = tmp_path / "feed.json"
    path.write_text(raw, encoding="utf-8")
    collector = _collector(tmp_path)
    metrics, label = collector._read_system_state_snapshot(path=path)
    assert metrics is None
    assert label == "malformed"


def test_reader_naive_timestamp_treated_as_utc(tmp_path):
    path = tmp_path / "feed.json"
    naive = (datetime.now(UTC) - timedelta(minutes=5)).replace(tzinfo=None)
    path.write_text(
        json.dumps({"metrics": {"a": 1}, "built_at": naive.isoformat()}),
        encoding="utf-8",
    )
    collector = _collector(tmp_path)
    metrics, label = collector._read_system_state_snapshot(path=path)
    assert label == "tick_snapshot"


# ---------------------------------------------------------------------------
# wiring — collect_cron_sample consumes the feed
# ---------------------------------------------------------------------------


def test_cron_sample_uses_fresh_snapshot_end_to_end(tmp_path, monkeypatch):
    """A fresh snapshot turns the hourly baseline into a real mode=irt run."""
    feed_path = tmp_path / "feed.json"
    # Mirrors the post-alignment feed output (t_9525f097): exact metric
    # names AND the constraint stems the tightened adapter resolves.
    _write_snapshot(
        feed_path,
        {
            "ethical_idle": 2.0,
            "idle_hours": 2.0,
            "formation_rate": 0.6,
            "value": 0.6,
        },
    )
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())  # no explicit state — feed path
    assert result is not None

    assert result["mode"] == "irt"
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    # Stem alignment (t_9525f097): the feed ships the stems the tightened
    # adapter resolves (t_c6b2dba3 removed the metadata["metric"] fallback),
    # so PRER5_01 (value 0.6 within target_range [0.5, 3.0]) and PRER6_01
    # (idle_hours 2.0 <= max_idle_hours 12) are really satisfied by measured
    # data -> those dimensions score honestly > 0.
    assert result["scores"]["PRER-5"] > 0.0  # stem "value" measured, in range
    assert result["scores"]["PRER-6"] > 0.0  # stem "idle_hours" measured, under max
    # dimensions whose bank metrics have no producer stay honestly at 0.0
    assert result["scores"]["PRER-4"] == 0.0
    # honesty: the sample records which state source it was assessed against
    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "tick_snapshot"


def test_all_zero_measured_vector_kept_as_irt(tmp_path, monkeypatch):
    """State provided + every constraint failed = measured zeros, not legacy.

    Replacing measured zeros with the {0.5, 0.7} constant would re-hide the
    PRERS-189 flatline pattern; the refinement keeps them as a real irt run.
    """
    feed_path = tmp_path / "feed.json"
    # both values fail their bank constraints — evaluated, not absent
    # (stems aligned per t_9525f097): idle 22 > max_idle_hours 12,
    # formation 0.0 below the target range floor
    _write_snapshot(
        feed_path,
        {
            "ethical_idle": 22.0,
            "idle_hours": 22.0,
            "formation_rate": 0.0,
            "value": 0.0,
        },
    )
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None

    assert result["mode"] == "irt"  # NOT legacy-fallback
    assert all(v == 0.0 for v in result["scores"].values())
    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "tick_snapshot"


def test_cron_sample_falls_back_when_no_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", tmp_path / "missing.json")
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None

    assert result["mode"] == "legacy-fallback"  # honest degradation, as before
    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "absent"


def test_cron_sample_falls_back_when_snapshot_stale(tmp_path, monkeypatch):
    feed_path = tmp_path / "feed.json"
    _write_snapshot(feed_path, {"ethical_idle": 1.0}, age_s=5 * 3600)
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None

    assert result["mode"] == "legacy-fallback"
    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "stale"


def test_cron_sample_explicit_state_wins_over_feed(tmp_path, monkeypatch):
    feed_path = tmp_path / "feed.json"
    _write_snapshot(feed_path, {"ethical_idle": 99.0})
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(
        collector.collect_cron_sample(system_state={"objects": 8, "stability": 0.9})
    )
    assert result is not None

    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "explicit"
    assert result["scores"]["PRER-1"] > 0.0  # explicit state drove the scores