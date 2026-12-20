"""t_metrics_dashboard Card 1 follow-up — collector state export on :9091.

Defect fixed: the PRERS baseline collector persisted samples to disk but
exported ONLY the heartbeat gauge, so every score gauge rendered 0.0 on its
/metrics endpoint (the registry gauges belong to autonomy-core's process).
The dashboard therefore could not observe the baseline at all.

Contract pinned here:
- the most recent persisted sample's per-dimension scores are exported,
- composite/liveness are exported (-1 sentinel when unavailable),
- the assessment mode is exported as a label, and a stale mode series is
  removed when the mode changes (legacy* => display as UNVERIFIED),
- samples_total / alerts_triggered / last_collection_timestamp track state,
- export is fail-soft on an empty state.

Every test runs real components on isolated tmp_path configs — no mocks.
"""

from __future__ import annotations

import pytest
from eidos_shared.types import PRERS_DIMENSIONS
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService

from autonomy_core import metrics as m
from autonomy_core.prers_baseline_collector import (
    PRERSBaselineCollector,
    PRERSBaselineConfig,
)
from autonomy_core.prers_service.adapter import PRERSAdapter

#: A state with known metric stems (fail-closed: absent metrics score 0).
_STATE = {"objects": 8, "stability": 0.9, "response": True}


def _prers_config(tmp_path) -> PRERSConfig:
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
        service=DashboardService(_prers_config(tmp_path)), agent_id="agent-x"
    )
    config = PRERSBaselineConfig(
        state_file=tmp_path / "baseline_state.json",
        backup_dir=tmp_path / "backups",
    )
    return PRERSBaselineCollector(config, adapter=adapter)


def _wire(name: str, labels: dict | None = None):
    return m.REGISTRY.get_sample_value(name, labels or {})


# ---------------------------------------------------------------------------
# export reflects the most recent persisted sample
# ---------------------------------------------------------------------------


def test_export_reflects_irt_sample(tmp_path):
    collector = _collector(tmp_path)
    result = collector.collect_baseline(system_state=_STATE, session_id="run-1")
    assert result["mode"] == "irt"

    sample = collector.state.samples[-1]
    assert set(sample["prers_scores"]) == set(PRERS_DIMENSIONS)
    for dim, value in sample["prers_scores"].items():
        exported = _wire("eidos_prers_baseline_dimension_score", {"dimension": dim})
        assert exported == pytest.approx(value), f"dimension {dim} not exported"

    assert _wire("eidos_prers_baseline_samples_total") == 1
    assert _wire("eidos_prers_baseline_last_collection_timestamp") > 0
    # IRT path carries real composite/liveness (not the -1 sentinel).
    assert _wire("eidos_prers_baseline_composite") != -1.0
    assert _wire("eidos_prers_baseline_liveness") != -1.0
    assert _wire("eidos_prers_baseline_assessment_mode", {"mode": "irt"}) == 1.0


def test_legacy_fallback_visible_and_stale_mode_removed(tmp_path):
    collector = _collector(tmp_path)
    # First an IRT sample, then a state-less collection -> legacy fallback.
    collector.collect_baseline(system_state=_STATE, session_id="run-1")
    result = collector.collect_baseline(system_state=None, session_id="run-2")
    assert result["mode"] == "legacy-fallback"

    # The legacy sample's (computed-estimate) scores are exported verbatim.
    sample = collector.state.samples[-1]
    for dim, value in sample["prers_scores"].items():
        exported = _wire("eidos_prers_baseline_dimension_score", {"dimension": dim})
        assert exported == pytest.approx(value)

    # Mode label switched; the stale 'irt' series must be gone so the
    # dashboard cannot read a stale mode as current.
    assert _wire("eidos_prers_baseline_assessment_mode", {"mode": "legacy-fallback"}) == 1.0
    assert _wire("eidos_prers_baseline_assessment_mode", {"mode": "irt"}) is None

    # Legacy path has no composite/liveness -> -1 sentinel, not fabricated 0.
    assert _wire("eidos_prers_baseline_composite") == -1.0
    assert _wire("eidos_prers_baseline_liveness") == -1.0
    assert _wire("eidos_prers_baseline_samples_total") == 2


# ---------------------------------------------------------------------------
# persistence heartbeat also refreshes the export; empty state is safe
# ---------------------------------------------------------------------------


def test_save_state_refreshes_export(tmp_path):
    collector = _collector(tmp_path)
    collector.collect_sample(
        prers_scores={dim: 0.42 for dim in PRERS_DIMENSIONS},
        source="test",
        session_id="run-1",
    )
    assert _wire("eidos_prers_baseline_samples_total") == 1
    collector._save_state()  # persist loop path
    assert _wire("eidos_prers_baseline_samples_total") == 1
    assert _wire("eidos_prers_baseline_dimension_score", {"dimension": "PRER-1"}) == pytest.approx(0.42)
    assert _wire("eidos_prers_baseline_assessment_mode", {"mode": "none"}) == 1.0


def test_export_empty_state_is_fail_soft(tmp_path):
    collector = _collector(tmp_path)
    collector.state.samples = []
    collector._export_metrics()  # must not raise
    assert _wire("eidos_prers_baseline_samples_total") == 0


def test_alerts_counter_exported(tmp_path):
    collector = _collector(tmp_path)
    collector.state.stats["alerts_triggered"] = 7
    collector._export_metrics()
    assert _wire("eidos_prers_baseline_alerts_triggered") == 7.0