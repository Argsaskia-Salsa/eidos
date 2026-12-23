"""P0 quick-win exporters (t_1ed392a5) — prers_state_feed producer tests.

Covers the three class-(b) item-bank metrics whose data already exists in
StateVector and now ships in the variant-B tick feed:

- ``valence_stats``      (PRER5_02) <- StateVector.valence_gradients
- ``error_rate_trend``   (PRER5_03) <- StateVector.prediction_error_rate
- ``semantic_richness``  (PRER8_02) <- StateVector.meaning_stats

Exact item-bank keys (no aliases), constraint stems alongside (the tightened
StateResponseAdapter resolves constraints by stem), fail-soft omission when
the source data is absent, and end-to-end consumption through the real
DashboardService.

Kept in a separate module from test_prers_state_feed.py because the
adapter-tightening card (t_c6b2dba3) edits that file concurrently.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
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


@pytest.fixture(autouse=True)
def _isolate_module_state():
    """The error-rate window + write throttle are module state — reset per test."""
    feed._error_rate_window.clear()
    feed._last_write_monotonic = 0.0
    yield
    feed._error_rate_window.clear()
    feed._last_write_monotonic = 0.0


def _core(**state_kwargs):
    """Minimal core fake carrying the P0 source fields (plus the two
    always-present feed quantities)."""
    state = SimpleNamespace(
        ethical_A_O_idle_hours=1.0,
        coupling_formation_rate=0.5,
        **state_kwargs,
    )
    return SimpleNamespace(state=state, _tick_count=7)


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


def _write_snapshot(path, metrics, **extra):
    payload = {
        "built_at": datetime.now(UTC).isoformat(),
        "source": "autonomy_core_tick",
        "tick_count": 1,
        "metrics": metrics,
        **extra,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


# ---------------------------------------------------------------------------
# valence_stats (PRER5_02) — statistics across motives
# ---------------------------------------------------------------------------


def test_valence_stats_mean_variance_skew():
    # Hand-verified: mean=2.0, population variance=3.0,
    # skew g1 = m3/m2**1.5 = 6/3**1.5 = 1.1547005...
    stats = feed.compute_valence_stats({"a": 1.0, "b": 1.0, "c": 1.0, "d": 5.0})
    assert stats is not None
    assert stats["mean"] == pytest.approx(2.0)
    assert stats["variance"] == pytest.approx(3.0)
    assert stats["skew"] == pytest.approx(1.1547005383792515)


def test_valence_stats_symmetric_set_has_zero_skew():
    stats = feed.compute_valence_stats(
        {"a": 0.0, "b": 1.0, "c": 2.0, "d": 3.0, "e": 4.0}
    )
    assert stats is not None
    assert stats["mean"] == pytest.approx(2.0)
    assert stats["variance"] == pytest.approx(2.0)
    assert stats["skew"] == pytest.approx(0.0)


def test_valence_stats_single_motive_mean_only():
    # Spread is not measurable from one motive — variance/skew absent,
    # never a fabricated 0.0.
    stats = feed.compute_valence_stats({"strategic_A_W": 0.3})
    assert stats == {"mean": pytest.approx(0.3)}


def test_valence_stats_two_motives_no_skew():
    stats = feed.compute_valence_stats({"a": 0.1, "b": 0.3})
    assert stats is not None
    assert stats["mean"] == pytest.approx(0.2)
    assert stats["variance"] == pytest.approx(0.01)
    assert "skew" not in stats  # needs >= 3 gradients


def test_valence_stats_constant_spread_omits_skew():
    stats = feed.compute_valence_stats({"a": 0.2, "b": 0.2, "c": 0.2})
    assert stats is not None
    assert stats["variance"] == pytest.approx(0.0)
    assert "skew" not in stats  # zero spread -> undefined asymmetry


def test_valence_stats_filters_non_finite_and_non_numeric():
    stats = feed.compute_valence_stats(
        {
            "a": float("nan"),
            "b": float("inf"),
            "c": "x",
            "d": True,  # bool is not a measurement
            "e": 1.0,
            "f": 3.0,
        }
    )
    assert stats is not None
    assert stats["mean"] == pytest.approx(2.0)
    assert stats["variance"] == pytest.approx(1.0)
    assert "skew" not in stats  # n == 2


@pytest.mark.parametrize("gradients", [{}, None, "x", 5, {"a": float("nan")}])
def test_valence_stats_none_when_no_finite_gradient(gradients):
    assert feed.compute_valence_stats(gradients) is None


# ---------------------------------------------------------------------------
# error_rate_trend (PRER5_03) — short rolling window over prediction_error_rate
# ---------------------------------------------------------------------------


def test_error_rate_trend_first_sample_no_shift():
    trend = feed.compute_error_rate_trend(0.10)
    assert trend == {
        "error_rate": pytest.approx(0.10),
        "window_mean": pytest.approx(0.10),
        "window_size": 1,
        # CUSUM runs from the first sample; with a single point the residual
        # is 0, so no shift is flagged (documented: emits ``shift_detected``).
        "shift_detected": False,
    }


def test_error_rate_trend_window_evolution():
    assert feed.compute_error_rate_trend(0.10) is not None
    trend = feed.compute_error_rate_trend(0.20)
    assert trend is not None
    assert trend["error_rate"] == pytest.approx(0.20)
    assert trend["window_mean"] == pytest.approx(0.15)  # window incl. current
    assert trend["window_size"] == 2
    assert trend["shift"] == pytest.approx(0.20 - 0.10)  # current - prior mean


def test_error_rate_trend_window_bounded():
    for i in range(feed.ERROR_RATE_WINDOW_SIZE + 5):
        trend = feed.compute_error_rate_trend(float(i))
    assert trend is not None
    assert trend["window_size"] == feed.ERROR_RATE_WINDOW_SIZE
    retained = [float(i) for i in range(5, feed.ERROR_RATE_WINDOW_SIZE + 5)]
    assert trend["window_mean"] == pytest.approx(sum(retained) / len(retained))


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), "x", True])
def test_error_rate_trend_omitted_when_not_finite(value):
    assert feed.compute_error_rate_trend(value) is None
    assert len(feed._error_rate_window) == 0  # nothing sampled


# ---------------------------------------------------------------------------
# semantic_richness (PRER8_02) — meaning extraction productivity
# ---------------------------------------------------------------------------


def test_semantic_richness_from_meaning_stats():
    stats = feed.compute_semantic_richness(
        {
            "total_meanings": 12,
            "single_episode": 8,
            "generalized": 4,
            "episodes_processed": 20,
            "meaning_extraction_rate": 0.6,
            "meanings_extracted": 12,
            "avg_confidence": 0.75,
            "failure_lesson_count": 2,
            "type_distribution": {"pattern": 5},
        }
    )
    assert stats is not None
    assert stats["richness"] == pytest.approx(0.6)
    assert stats["total_meanings"] == pytest.approx(12.0)
    assert stats["episodes_processed"] == pytest.approx(20.0)
    assert stats["avg_confidence"] == pytest.approx(0.75)


@pytest.mark.parametrize(
    "meaning_stats",
    [{}, None, "x", {"total_meanings": 3}, {"meaning_extraction_rate": None},
     {"meaning_extraction_rate": float("nan")}],
)
def test_semantic_richness_none_without_extraction_rate(meaning_stats):
    # No finite extraction rate -> no richness; never a fabricated score.
    assert feed.compute_semantic_richness(meaning_stats) is None


# ---------------------------------------------------------------------------
# builder integration — exact keys, stems alongside, fail-soft omission
# ---------------------------------------------------------------------------


def test_builder_emits_p0_keys_with_stems():
    core = _core(
        valence_gradients={"a": 1.0, "b": 1.0, "c": 1.0, "d": 5.0},
        prediction_error_rate=0.2,
        meaning_stats={
            "episodes_processed": 10,
            "meaning_extraction_rate": 0.7,
            "total_meanings": 7,
        },
    )
    metrics = feed.build_tick_system_state(core)

    # exact item-bank metric names present ...
    assert "valence_stats" in metrics
    assert "error_rate_trend" in metrics
    assert "semantic_richness" in metrics
    # ... and their constraint stems, with the SAME computed values
    assert metrics["variance"] == metrics["valence_stats"]["variance"]
    assert metrics["richness"] == metrics["semantic_richness"]["richness"]
    # pre-existing keys unchanged
    assert metrics["ethical_idle"] == pytest.approx(1.0)
    assert metrics["formation_rate"] == pytest.approx(0.5)
    # t_9525f097 stem alignment: value/idle_hours ride alongside the two
    # pre-existing quantities with the same measured values
    assert metrics["idle_hours"] == pytest.approx(1.0)
    assert metrics["value"] == pytest.approx(0.5)
    # error_rate_trend carries the windowed measurement
    assert metrics["error_rate_trend"]["error_rate"] == pytest.approx(0.2)
    assert metrics["error_rate_trend"]["window_size"] == 1


def test_builder_omits_p0_keys_for_minimal_state():
    # A core without the P0 source fields (the shape test_prers_state_feed's
    # _fake_core uses) gains no P0 exporter keys — only the t_9525f097
    # constraint stems ("idle_hours"/"value") ride alongside the two
    # pre-existing quantities.
    state = SimpleNamespace(
        ethical_A_O_idle_hours=2.5, coupling_formation_rate=0.4
    )
    metrics = feed.build_tick_system_state(SimpleNamespace(state=state, _tick_count=1))
    assert metrics == {
        "ethical_idle": 2.5,
        "idle_hours": 2.5,
        "formation_rate": 0.4,
        "value": 0.4,
    }


def test_builder_p0_values_json_serializable(tmp_path):
    core = _core(
        valence_gradients={"a": 0.1, "b": 0.3, "c": -0.2},
        prediction_error_rate=0.05,
        meaning_stats={"meaning_extraction_rate": 0.4, "episodes_processed": 5},
    )
    path = tmp_path / "feed.json"
    assert feed.write_snapshot(core, path=path) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    metrics = payload["metrics"]
    assert metrics["valence_stats"]["skew"] == pytest.approx(-0.23906314692954472)
    assert metrics["error_rate_trend"]["error_rate"] == pytest.approx(0.05)
    assert metrics["semantic_richness"]["richness"] == pytest.approx(0.4)
    assert metrics["variance"] == metrics["valence_stats"]["variance"]


# ---------------------------------------------------------------------------
# end-to-end — the feed keys reach the real assessment stack
# ---------------------------------------------------------------------------


def test_valence_stats_variance_scores_prer5_end_to_end(tmp_path, monkeypatch):
    # Variance across the five motive gradients is 0.005 <= max_variance 0.5,
    # so PRER5_02's constraint is really satisfied by measured data.
    gradients = {"m1": 0.1, "m2": 0.2, "m3": 0.15, "m4": 0.3, "m5": 0.25}
    stats = feed.compute_valence_stats(gradients)
    assert stats is not None
    feed_path = tmp_path / "feed.json"
    _write_snapshot(
        feed_path, {"valence_stats": stats, "variance": stats["variance"]}
    )
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None
    assert result["mode"] == "irt"
    assert result["scores"]["PRER-5"] > 0.0  # measured variance lifted it


def test_semantic_richness_scores_prer8_end_to_end(tmp_path, monkeypatch):
    # richness 0.62 >= min_richness 0.5 -> PRER8_02 really satisfied.
    feed_path = tmp_path / "feed.json"
    _write_snapshot(feed_path, {"semantic_richness": {"richness": 0.62}, "richness": 0.62})
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None
    assert result["mode"] == "irt"
    assert result["scores"]["PRER-8"] > 0.0


def test_error_rate_trend_does_not_break_assessment(tmp_path, monkeypatch):
    # PRER5_03's detection_rate/false_alarms stay unmeasured (honest 0.0),
    # but the exported trend data must flow through the stack without error.
    feed_path = tmp_path / "feed.json"
    _write_snapshot(
        feed_path,
        {
            "error_rate_trend": {
                "error_rate": 0.3,
                "window_mean": 0.25,
                "window_size": 4,
                "shift": 0.05,
            }
        },
    )
    monkeypatch.setattr(pbc, "SNAPSHOT_PATH", feed_path)
    collector = _collector(tmp_path)

    result = asyncio.run(collector.collect_cron_sample())
    assert result is not None
    assert result["mode"] == "irt"
    sample = collector.state.samples[-1]
    assert sample["context"]["system_state_source"] == "tick_snapshot"
