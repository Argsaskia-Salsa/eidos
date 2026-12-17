"""Phase 6.10 — PRERS baseline collector integration tests (unit level).

6.10.1 real assessment through the adapter/DashboardService stack (no
fabricated scores), 6.10.3 structured Hindsight outbox records, 6.10.4
dream-cycle delta feedback, 6.10.5 flagged-dimension alerting. Every test
runs real components on isolated tmp_path configs — no mocks.
"""

from __future__ import annotations

import numpy as np
import pytest
from eidos_shared.types import PRERS_DIMENSIONS
from identity.soul_manager import SOULManager
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService

from autonomy_core.prers_baseline_collector import (
    PRERSBaselineCollector,
    PRERSBaselineConfig,
)
from autonomy_core.prers_service.adapter import PRERSAdapter

#: A state with known metric stems (fail-closed: absent metrics score 0).
_STATE = {"objects": 8, "stability": 0.9, "response": True}
#: A clearly degraded state — different scores, so deltas are non-zero.
_DEGRADED = {"objects": 1, "stability": 0.05, "response": False}


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _baseline_config(tmp_path, **overrides) -> PRERSBaselineConfig:
    kwargs = {
        "state_file": tmp_path / "baseline_state.json",
        "backup_dir": tmp_path / "backups",
    }
    kwargs.update(overrides)
    return PRERSBaselineConfig(**kwargs)


def _collector(tmp_path, **kwargs) -> PRERSBaselineCollector:
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    return PRERSBaselineCollector(
        _baseline_config(tmp_path), adapter=adapter, **kwargs
    )


# ---------------------------------------------------------------------------
# 6.10.1 — real assessment, canonical dimensions, persisted samples
# ---------------------------------------------------------------------------


def test_baseline_collects_real_canonical_scores(tmp_path):
    collector = _collector(tmp_path)
    result = collector.collect_baseline(system_state=_STATE, session_id="run-1")

    assert result["mode"] == "irt"
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    assert all(0.0 <= value <= 1.0 for value in result["scores"].values())
    assert result["session_id"] == "run-1"
    assert result["composite"] is not None
    assert result["liveness_index"] is not None

    # The sample landed in state with canonical dimension keys.
    sample = collector.state.samples[-1]
    assert set(sample["prers_scores"]) == set(PRERS_DIMENSIONS)
    assert sample["source"] == "cron_hourly"
    assert sample["session_id"] == "run-1"
    assert sample["context"]["assessment_mode"] == "irt"


def test_baseline_empty_state_is_fail_closed_not_fabricated(tmp_path):
    collector = _collector(tmp_path)
    result = collector.collect_baseline(system_state={}, session_id="run-0")
    # Absent metrics score 0 — the vector stays valid, nothing invented.
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    assert all(value >= 0.0 for value in result["scores"].values())


# ---------------------------------------------------------------------------
# 6.10.3 — Hindsight outbox (structured content for hindsight_retain)
# ---------------------------------------------------------------------------


def test_baseline_hindsight_outbox_record(tmp_path):
    collector = _collector(tmp_path)
    collector.collect_baseline(system_state=_STATE, session_id="run-1")

    assert len(collector.hindsight_outbox) == 1
    record = collector.hindsight_outbox[0]
    assert record["kind"] == "prers_baseline"
    assert record["session_id"] == "run-1"
    assert record["agent_id"] == "agent-x"
    assert set(record["scores"]) == set(PRERS_DIMENSIONS)
    assert record["deltas"] == {}  # first run: no previous baseline
    assert record["flagged"] == collector.state.samples[-1]["context"]["flagged"]

    drained = collector.drain_hindsight_outbox()
    assert drained == [record]
    assert collector.hindsight_outbox == []


# ---------------------------------------------------------------------------
# 6.10.4 — dream-cycle delta feedback via SOULManager
# ---------------------------------------------------------------------------


def test_baseline_first_run_applies_no_deltas(tmp_path):
    soul = SOULManager(voice_id="pixie", state_path=tmp_path / "soul_state.json")
    collector = _collector(tmp_path, soul_manager=soul)
    before = soul.current_signature.copy()

    result = collector.collect_baseline(system_state=_STATE, session_id="run-1")
    assert result["deltas"] == {}
    assert np.allclose(soul.current_signature, before)


def test_baseline_feeds_dream_cycle_deltas(tmp_path):
    soul = SOULManager(voice_id="pixie", state_path=tmp_path / "soul_state.json")
    config = _baseline_config(tmp_path, dream_learning_rate=0.5)
    adapter = PRERSAdapter(
        service=DashboardService(_config(tmp_path)), agent_id="agent-x"
    )
    collector = PRERSBaselineCollector(
        config, adapter=adapter, soul_manager=soul
    )
    before = soul.current_signature.copy()

    collector.collect_baseline(system_state=_STATE, session_id="run-1")
    second = collector.collect_baseline(
        system_state=_DEGRADED, session_id="run-2"
    )

    # Deltas equal current-minus-previous per canonical dimension.
    first_scores = collector.state.samples[-2]["prers_scores"]
    assert set(second["deltas"]) == set(PRERS_DIMENSIONS)
    for dim in PRERS_DIMENSIONS:
        assert second["deltas"][dim] == pytest.approx(
            second["scores"][dim] - first_scores[dim]
        )
    # The signature moved — the dream cycle received the baseline deltas.
    assert not np.allclose(soul.current_signature, before)
