"""LB-03 (t_7c12a048): collector validation, alerting & evening-source integrity tests.

Covers the card's test targets against the REAL stack (repo item bank + tuned
prers.yaml thresholds + PRERSAdapter over DashboardService):

  A. ``--validate`` mode (``run_validation``) — error path + full report
  B. Threshold tuning — tuned yaml contract + threshold gating sensitivity
  C. Alert system — prers_changed on genuine deltas, silence on noise,
     prers_flagged, regression (2-sigma), 50-alert cap
  D. Evening source — by_source separation, snapshot-fed cron collection,
     repo systemd wiring guards (timer → evening.service @ 17:10)
  E. Simulated 24h run — irt mode stability, flagged < 11, composite
     sensitivity, >= 3 genuine prers_changed alerts
  F. Lost-update race regression guard — save is reload-merge-on-save
     (LB-03 finding F1 fixed: _merge_on_disk_state unions samples by
     session_id before the atomic write)

Findings recorded for the audit card (t_69074367):
  F1  Lost-update race: two collectors sharing baseline_state.json (daemon +
      oneshot evening pattern) clobber each other's samples — last writer
      wins; the other's sample vanishes. See test_concurrent_collectors_do_not_lose_samples.
  F2  prers_flagged alert fires on ~92% of simulated collections (22/26) under
      tuned thresholds — PRER-7/PRER-8 hover near their thresholds; the
      alert channel has no dedup/suppression window (alert-fatigue risk).
  F3  Composite range > 0.1 is reachable only under COHERENT variation
      (sync peak/trough: 0.107). Under asynchronous per-producer drift the
      range caps at ~0.05 — consistent with the live 24h measurement (0.079)
      being coverage-capped, not instrument-broken.
  F4  Repo systemd wiring drift: prers-baseline-evening.timer pointed at
      prers-baseline.service (no --source cron_evening) and the evening
      service unit was missing from the repo entirely (deployed units were
      hand-created 2026-12-22). Fixed by this card; guarded by tests below.

Empirical basis: probe_lb03_sim.py (workspace t_7c12a048), 2026-12-22.
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
YAML_PATH = REPO / "services/prers-service/config/prers.yaml"
ITEMS_FILE = REPO / "services/prers-service/config/items.jsonl"
SYSTEMD_DIR = REPO / "services/prers-service/systemd"

sys.path.insert(0, str(REPO / "services/prers-service/src"))

from autonomy_core.prers_baseline_collector import (  # noqa: E402
    PRERSBaselineCollector,
    PRERSBaselineConfig,
)
from autonomy_core.prers_service.adapter import PRERSAdapter  # noqa: E402
from prers_service.config import load_config  # noqa: E402
from prers_service.dashboard import DashboardService  # noqa: E402

ALL_DIMS = [f"PRER-{i}" for i in range(1, 12)]

# Tuned-threshold contract (parent task t_bd88e1dc): the five dimensions whose
# producers are not wired (PRER-1,2,4,6,9) are disabled (0.0) to avoid false
# flags; partially covered dims carry low positive thresholds.
TUNED_THRESHOLDS = {
    "PRER-1": 0.0,
    "PRER-2": 0.0,
    "PRER-3": 0.15,
    "PRER-4": 0.0,
    "PRER-5": 0.2,
    "PRER-6": 0.0,
    "PRER-7": 0.3,
    "PRER-8": 0.3,
    "PRER-9": 0.0,
    "PRER-10": 0.5,
    "PRER-11": 0.1,
}

# Deterministic "healthy" baseline state — stem names mirror the live
# tick-pipeline snapshot (~/.local/share/eidos/prers_system_state.json).
BASE_STATE = {
    "response": True,
    "objects": 8.0,
    "stability": 0.8,
    "idle_hours": 54.7,
    "value": 0.0,
    "variance": 0.0044,
    "error_rate": 0.1,
    "window_mean": 0.09,
    "richness": 0.0,
    "total_meanings": 100.0,
    "avg_confidence": 0.7,
    "depth": 2.0,
    "branching": 326.0,
    "nested": 0.0,
    "delta": 0.0,
    "validation_rate": 1.0,
    "top3_accuracy": 0.0,
    "novelty": 0.498,
    "coherence": 0.85,
}

# "Bad day" state: every measurable producer at its trough.
DEGRADED_STATE = {
    "response": True,
    "objects": 8.0,
    "stability": 0.8,
    "idle_hours": 5.0,
    "value": 0.6,
    "variance": 0.02,
    "error_rate": 0.4,
    "window_mean": 0.3,
    "richness": 0.9,
    "total_meanings": 100.0,
    "avg_confidence": 0.7,
    "depth": 4.0,
    "branching": 500.0,
    "nested": 2.0,
    "delta": 0.8,
    "validation_rate": 0.0,
    "top3_accuracy": 0.9,
    "novelty": 0.2,
    "coherence": 0.7,
}


def _diurnal_state(hour: float, sync: bool = False) -> dict:
    """Realistic diurnal variation over live-snapshot stems.

    sync=False: per-producer phases drift (asynchronous cycles).
    sync=True: coherent system-wide peak/trough (busy vs idle hours move all
    producers together).
    """
    def wave(base: float, amp: float, phase: float) -> float:
        return base + amp * math.sin(2 * math.pi * (hour / 24.0) + (0.0 if sync else phase))

    return {
        "response": True,
        "objects": 8.0,
        "stability": 0.8,
        "idle_hours": max(0.0, wave(30.0, 25.0, 0.0)),
        "value": max(0.0, wave(0.3, 0.3, 0.5)),
        "variance": max(0.0, wave(0.01, 0.008, 1.0)),
        "error_rate": max(0.0, wave(0.12, 0.1, 1.5)),
        "window_mean": max(0.0, wave(0.1, 0.08, 1.5)),
        "richness": max(0.0, wave(0.45, 0.45, 2.0)),
        "total_meanings": 100.0,
        "avg_confidence": 0.7,
        "depth": max(1.0, wave(2.5, 1.5, 2.5)),
        "branching": max(10.0, wave(300.0, 200.0, 2.5)),
        "nested": max(0.0, wave(1.0, 1.0, 3.0)),
        "delta": max(0.0, wave(0.4, 0.4, 3.5)),
        "validation_rate": max(0.0, wave(0.7, 0.3, 4.0)),
        "top3_accuracy": max(0.0, wave(0.45, 0.45, 4.5)),
        "novelty": max(0.0, wave(0.5, 0.3, 5.0)),
        "coherence": max(0.0, wave(0.85, 0.15, 5.5)),
    }


def _tuned_config(tmp_path: Path):
    """Real repo item bank + tuned yaml thresholds, hermetic data dir."""
    config = load_config(YAML_PATH)
    # data_dir stays a Path: DashboardService does config.data_dir / "assessments.jsonl"
    config.data_dir = tmp_path / "data"
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    return config


def _collector(tmp_path: Path, config=None) -> PRERSBaselineCollector:
    config = config or _tuned_config(tmp_path)
    adapter = PRERSAdapter(service=DashboardService(config), agent_id="lb03-test")
    return PRERSBaselineCollector(
        PRERSBaselineConfig(
            state_file=tmp_path / "baseline_state.json",
            backup_dir=tmp_path / "backups",
        ),
        adapter=adapter,
    )


# ---------------------------------------------------------------------------
# A. --validate mode (run_validation)
# ---------------------------------------------------------------------------

def test_run_validation_errors_below_min_sample_size(tmp_path):
    """--validate on an empty collector reports the insufficient-samples error."""
    collector = _collector(tmp_path)
    result = collector.run_validation()
    assert "error" in result
    assert "Insufficient samples" in result["error"]


def test_run_validation_full_report_with_enough_samples(tmp_path):
    """--validate produces the full psychometric report once >= 30 samples exist."""
    collector = _collector(tmp_path)
    for i in range(32):
        scores = {dim: 0.2 + 0.02 * ((i * 7 + j * 3) % 10) for j, dim in enumerate(ALL_DIMS)}
        collector.collect_sample(prers_scores=scores, source="validation_check", session_id=f"val_{i:02d}")
    result = collector.run_validation()
    assert "error" not in result
    for section in ("dimensionality", "reliability", "validity", "overall_pass"):
        assert section in result, f"missing report section: {section}"
    assert isinstance(result["overall_pass"], bool)
    # main() prints the report with json.dumps — it must be serializable
    json.dumps(result)


# ---------------------------------------------------------------------------
# B. Threshold tuning
# ---------------------------------------------------------------------------

def test_tuned_yaml_thresholds_match_contract():
    """The tuned prers.yaml carries the LB-03 threshold contract (guard)."""
    config = load_config(YAML_PATH)
    assert config.dimension_thresholds == TUNED_THRESHOLDS


def test_zero_threshold_dimensions_never_flag(tmp_path):
    """Dims tuned to 0.0 pass even with an all-zero raw score (no false flags)."""
    collector = _collector(tmp_path)
    # A state with no measurable stems: every item scores 0.0 -> every dim raw 0.0
    result = collector.collect_baseline(
        system_state={"unrelated_stem": 1.0},
        source="cron_hourly",
        session_id="zero_threshold",
        system_state_source="simulation",
    )
    assert result["mode"] == "irt"
    for dim in ("PRER-1", "PRER-2", "PRER-4", "PRER-6", "PRER-9"):
        assert dim not in result["flagged"], f"{dim} false-flagged at threshold 0.0"


def test_positive_threshold_flags_zero_score_dimension(tmp_path):
    """A positive threshold actually gates: raw 0.0 < threshold -> flagged."""
    config = _tuned_config(tmp_path)
    config.dimension_thresholds = {dim: 0.5 for dim in ALL_DIMS}
    collector = _collector(tmp_path / "pos", config=config)
    result = collector.collect_baseline(
        system_state={"unrelated_stem": 1.0},
        source="cron_hourly",
        session_id="pos_threshold",
        system_state_source="simulation",
    )
    assert set(result["flagged"]) == set(ALL_DIMS)  # every dim raw 0.0 < 0.5
    assert len(result["flagged"]) == 11


# ---------------------------------------------------------------------------
# C. Alert system
# ---------------------------------------------------------------------------

def test_first_collection_emits_no_changed_alert(tmp_path):
    """First-ever collection has no previous canonical sample -> no changed alert."""
    collector = _collector(tmp_path)
    result = collector.collect_baseline(
        system_state=dict(BASE_STATE),
        source="cron_hourly",
        session_id="first",
        system_state_source="simulation",
    )
    assert result["deltas"] == {}
    assert not [a for a in collector.baseline_alerts if a.get("type") == "prers_changed"]


def test_changed_alert_fires_on_genuine_delta(tmp_path):
    """A real state shift produces a prers_changed alert with non-zero deltas."""
    collector = _collector(tmp_path)
    r1 = collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                                    session_id="a", system_state_source="simulation")
    r2 = collector.collect_baseline(system_state=dict(DEGRADED_STATE), source="cron_hourly",
                                    session_id="b", system_state_source="simulation")
    changed = [a for a in collector.baseline_alerts if a.get("type") == "prers_changed"]
    assert changed, "prers_changed alert missing after genuine state shift"
    alert = changed[-1]
    assert alert["deltas"], "alert carries empty deltas"
    assert all(v != 0 for v in alert["deltas"].values()), "alert deltas include zeros"
    # deltas must equal current scores minus previous canonical scores
    # (collector rounds deltas to 4 decimals before storing)
    expected = {dim: r2["scores"].get(dim, 0.0) - r1["scores"].get(dim, 0.0)
                for dim in set(r1["scores"]) | set(r2["scores"])}
    expected = {dim: v for dim, v in expected.items() if abs(v) > 1e-9}
    assert set(alert["deltas"]) == set(expected)
    assert alert["deltas"] == pytest.approx(expected, abs=1e-4)


def test_no_changed_alert_when_state_unchanged(tmp_path):
    """Re-collecting an identical state raises no alert (deterministic assessment)."""
    collector = _collector(tmp_path)
    collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                               session_id="n1", system_state_source="simulation")
    r2 = collector.collect_baseline(system_state=dict(DEGRADED_STATE), source="cron_hourly",
                                    session_id="n2", system_state_source="simulation")
    changed_after_n2 = sum(1 for a in collector.baseline_alerts if a.get("type") == "prers_changed")
    assert changed_after_n2 == 1  # genuine shift BASE -> DEGRADED alerts once

    collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                               session_id="n3", system_state_source="simulation")
    changed_after_n3 = sum(1 for a in collector.baseline_alerts if a.get("type") == "prers_changed")
    assert changed_after_n3 == 2  # genuine shift DEGRADED -> BASE alerts again

    r4 = collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                                    session_id="n4", system_state_source="simulation")
    changed_after_n4 = sum(1 for a in collector.baseline_alerts if a.get("type") == "prers_changed")
    # n4 repeats n3's state: zero deltas, no new alert (noise suppression).
    # (the returned deltas dict carries all dims incl. zeros; the ALERT channel
    # is what suppresses zero-delta changes — verified by the counter below)
    assert all(v == 0.0 for v in r4["deltas"].values())
    assert changed_after_n4 == changed_after_n3


def test_flagged_alert_fires_when_dimension_flagged(tmp_path):
    """A collection with flagged dims emits a prers_flagged alert listing them."""
    collector = _collector(tmp_path)
    collector.collect_baseline(system_state=dict(DEGRADED_STATE), source="cron_hourly",
                               session_id="f1", system_state_source="simulation")
    flagged_alerts = [a for a in collector.baseline_alerts if a.get("type") == "prers_flagged"]
    assert flagged_alerts, "prers_flagged alert missing"
    assert flagged_alerts[-1]["dimensions"], "alert lists no dimensions"
    assert set(flagged_alerts[-1]["dimensions"]) <= set(ALL_DIMS)


def test_regression_alert_fires_on_two_sigma_drop(tmp_path, caplog):
    """30 stable high PRER-3 samples + computed-estimate fallback (~0.5) -> 2-sigma alert.

    Channel note: regression alerts ride the LOG + stats["alerts_triggered"]
    (+ optional webhook) — they do NOT enter the baseline_alerts ring, so the
    audit's alert inspection must count them via stats/journal, not the ring.
    """
    collector = _collector(tmp_path)
    for i in range(30):
        scores = {dim: 0.5 for dim in ALL_DIMS}
        scores["PRER-3"] = 0.85 + 0.01 * (i % 7)  # tight high band, std ~0.02
        collector.collect_sample(prers_scores=scores, source="cron_hourly", session_id=f"reg_{i:02d}")
    regression_lines = [r.getMessage() for r in caplog.records if "REGRESSION ALERT" in r.getMessage()]
    assert regression_lines, "no regression alert logged despite 2-sigma drop vs computed estimate"
    assert "PRER-3" in regression_lines[-1]
    assert collector.get_stats()["alerts_triggered"] >= 1


def test_alerts_capped_at_50(tmp_path):
    """baseline_alerts never grows past 50 entries (oldest dropped first)."""
    collector = _collector(tmp_path)
    collector.baseline_alerts.extend({"type": "filler", "i": i} for i in range(60))
    collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                               session_id="c1", system_state_source="simulation")
    collector.collect_baseline(system_state=dict(DEGRADED_STATE), source="cron_hourly",
                               session_id="c2", system_state_source="simulation")
    assert len(collector.baseline_alerts) == 50
    # within one collection the changed alert fires first, then flagged —
    # assert the genuine changed alert survived the trim window
    assert any(a.get("type") == "prers_changed" for a in collector.baseline_alerts)


# ---------------------------------------------------------------------------
# D. Evening source & systemd wiring
# ---------------------------------------------------------------------------

def test_evening_collection_recorded_separately(tmp_path):
    """cron_evening samples are counted separately from cron_hourly in by_source."""
    collector = _collector(tmp_path)
    collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_hourly",
                               session_id="h1", system_state_source="simulation")
    collector.collect_baseline(system_state=dict(BASE_STATE), source="cron_evening",
                               session_id="e1", system_state_source="simulation")
    by_source = collector.get_stats()["by_source"]
    assert by_source.get("cron_hourly") == 1
    assert by_source.get("cron_evening") == 1


def test_cron_sample_uses_snapshot_feed_with_evening_source(tmp_path, monkeypatch):
    """collect_cron_sample(source='cron_evening') reads the tick snapshot feed.

    Mirrors the deployed evening oneshot: no explicit state -> snapshot at
    SNAPSHOT_PATH -> sample recorded under the given source.
    """
    import autonomy_core.prers_baseline_collector as col_mod

    snapshot = tmp_path / "prers_system_state.json"
    snapshot.write_text(json.dumps({
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source": "autonomy_core_tick",
        "tick_count": 1,
        "metrics": dict(BASE_STATE),
    }))
    monkeypatch.setattr(col_mod, "SNAPSHOT_PATH", snapshot)

    collector = _collector(tmp_path)
    result = asyncio.run(collector.collect_cron_sample(source="cron_evening"))
    assert result is not None
    assert collector.get_stats()["by_source"].get("cron_evening") == 1
    assert result["mode"] == "irt"


def test_repo_evening_timer_points_at_evening_service():
    """F4 guard: the repo evening timer must activate prers-baseline-evening.service."""
    timer = (SYSTEMD_DIR / "prers-baseline-evening.timer").read_text()
    assert "Unit=prers-baseline-evening.service" in timer, (
        "evening timer must point at prers-baseline-evening.service, "
        "not the hourly prers-baseline.service (which collects without --source)"
    )


def test_repo_evening_service_unit_exists_with_evening_source():
    """F4 guard: repo must ship prers-baseline-evening.service running --source cron_evening."""
    service = SYSTEMD_DIR / "prers-baseline-evening.service"
    assert service.exists(), "prers-baseline-evening.service missing from repo systemd/"
    text = service.read_text()
    assert "--once" in text
    assert "cron_evening" in text, "evening service must collect with --source cron_evening"


def test_repo_evening_timer_schedule_is_1710():
    """Audit criterion: evening timer fires daily at 17:10."""
    timer = (SYSTEMD_DIR / "prers-baseline-evening.timer").read_text()
    assert "OnCalendar=*-*-* 17:10:00" in timer


# ---------------------------------------------------------------------------
# E. Simulated 24h run (module-scoped: one 24h sim shared by the assertions)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def sim_24h(tmp_path_factory):
    """Run a 24h hourly simulation (async phases) + a coherent-variation run."""
    root = tmp_path_factory.mktemp("sim24")
    config = _tuned_config(root)
    service = DashboardService(config)

    collector = _collector(root / "async", config=config)
    collector._adapter = PRERSAdapter(service=service, agent_id="sim-async")
    rows = []
    for h in range(24):
        r = collector.collect_baseline(
            system_state=_diurnal_state(float(h)),
            source="cron_hourly",
            session_id=f"sim_{h:02d}",
            system_state_source="simulation",
        )
        rows.append(r)
    return {
        "rows": rows,
        "collector": collector,
        "service": service,
        "root": root,
    }


def test_simulation_24h_stays_in_irt_mode(sim_24h):
    """Criterion 1 mechanism: 24h of varying states never degrades to legacy mode."""
    rows = sim_24h["rows"]
    assert len(rows) == 24
    assert all(r["mode"] == "irt" for r in rows), (
        f"non-irt modes: {[r['mode'] for r in rows if r['mode'] != 'irt']}"
    )
    by_source = sim_24h["collector"].get_stats()["by_source"]
    assert by_source.get("cron_hourly") == 24


def test_simulation_24h_flagged_below_11(sim_24h):
    """Threshold-sensitivity criterion: no 24h sample flags 11 dimensions."""
    rows = sim_24h["rows"]
    worst = max(len(r["flagged"]) for r in rows)
    assert worst < 11, f"a sample flagged {worst} dimensions (threshold: < 11)"


def test_simulation_24h_composite_responds_to_state_changes(sim_24h):
    """Composite is state-sensitive: diurnal variation moves it (range > 0.05).

    The audit's > 0.1 bar is reachable only under COHERENT variation (F3):
    the async run caps at ~0.05 because 5 dims are coverage-dead and item
    scores quantize. The coherent run below demonstrates the instrument can
    express > 0.1 when producers move together.
    """
    rows = sim_24h["rows"]
    composites = [r["composite"] for r in rows]
    async_range = max(composites) - min(composites)
    assert async_range > 0.05, f"async composite range collapsed: {async_range:.4f}"

    root = sim_24h["root"]
    collector = _collector(root / "sync")
    collector._adapter = PRERSAdapter(service=sim_24h["service"], agent_id="sim-sync")
    sync_composites = []
    for h in range(24):
        r = collector.collect_baseline(
            system_state=_diurnal_state(float(h), sync=True),
            source="cron_hourly",
            session_id=f"sync_{h:02d}",
            system_state_source="simulation",
        )
        sync_composites.append(r["composite"])
    sync_range = max(sync_composites) - min(sync_composites)
    assert sync_range > 0.1, (
        f"coherent-variation composite range {sync_range:.4f} <= 0.1 — "
        "instrument sensitivity regressed (F3 baseline: 0.107)"
    )


def test_simulation_24h_emits_at_least_3_genuine_changed_alerts(sim_24h):
    """Criterion 2 mechanism: >= 3 prers_changed alerts with non-zero deltas in 24h."""
    collector = sim_24h["collector"]
    changed = [a for a in collector.baseline_alerts if a.get("type") == "prers_changed"]
    assert len(changed) >= 3, f"only {len(changed)} prers_changed alerts in 24h sim"
    for alert in changed:
        assert alert["deltas"], "changed alert with empty deltas"
        assert all(v != 0 for v in alert["deltas"].values())


# ---------------------------------------------------------------------------
# F. Lost-update race regression guard (LB-03 finding F1 — fixed)
# ---------------------------------------------------------------------------

def test_concurrent_collectors_do_not_lose_samples(tmp_path):
    """Two collectors on one state file must not lose each other's samples.

    Models the deployed pattern: the long-running daemon and the evening
    oneshot both write ~/.local/share/prers/baseline_state.json. Observed
    live 2026-12-22: evening samples vanished after daemon saves.
    """
    state_file = tmp_path / "shared_state.json"
    config = _tuned_config(tmp_path)
    service = DashboardService(config)

    daemon = PRERSBaselineCollector(
        PRERSBaselineConfig(state_file=state_file, backup_dir=tmp_path / "b1"),
        adapter=PRERSAdapter(service=service, agent_id="daemon"),
    )
    oneshot = PRERSBaselineCollector(
        PRERSBaselineConfig(state_file=state_file, backup_dir=tmp_path / "b2"),
        adapter=PRERSAdapter(service=service, agent_id="oneshot"),
    )

    # Both load the (empty) state, then each collects and saves — the deployed race.
    daemon.collect_baseline(system_state=dict(BASE_STATE), source="dream_cycle",
                            session_id="d1", system_state_source="simulation")
    daemon._save_state()
    oneshot.collect_baseline(system_state=dict(DEGRADED_STATE), source="cron_evening",
                             session_id="e1", system_state_source="simulation")
    oneshot._save_state()

    reloaded = json.loads(state_file.read_text())
    assert len(reloaded["samples"]) == 2, (
        f"lost-update race: only {len(reloaded['samples'])} sample(s) survived "
        "two collectors saving to one state file"
    )