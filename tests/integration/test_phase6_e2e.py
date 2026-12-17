"""Phase 6.13.7 — G7 final integration gate (root level).

The full E2E chain from PHASE6_KANBAN.md: hourly cron → real PRERS
assessment (prers-service stack) → structured Hindsight outbox → dream-cycle
delta feedback (SOULManager) → stress A_A channel → VoiceSafetyMonitor
lucidity alerting. Real components only, isolated tmp_path configs — no
mocks; the single fault-injection stub (raising sinks) exists to prove the
collector's fail-soft contract, which cannot be provoked with healthy sinks.

Assertions mirror the observed chain behavior (probed 2026-12-17):
an empty/partial state fail-closes to all-zero scores and flags all 11
dimensions; the ``_STATE`` fixture lifts the composite but stays below the
dimension thresholds (still flagged); A_A emission is cooldown-suppressed
after the first pulse; deltas and the SOUL signature flow across restarts.
"""

from __future__ import annotations

import json

import numpy as np
from autonomy_core.prers_baseline_collector import (
    PRERSBaselineCollector,
    PRERSBaselineConfig,
)
from autonomy_core.prers_service.adapter import PRERSAdapter, PRERSMCPBridge
from autonomy_core.stress import CouplingStressDetector
from eidos_shared.types import PRERS_DIMENSIONS
from identity.soul_manager import SOULManager
from identity.voice_safety import VoiceSafetyMonitor
from prers_service.config import PRERSConfig
from prers_service.dashboard import DashboardService
from prers_service.items import get_item_bank
from prers_service.mcp_server import create_mcp_server
from prers_service.test_battery import load_sessions

#: A state with known metric stems (absent metrics score 0 — fail-closed).
#: Probe result: composite ≈ 0.14 — lifts scores above the all-zero floor
#: but stays below the dimension pass thresholds (all 11 stay flagged).
_STATE = {"objects": 8, "stability": 0.9, "response": True}

#: Fewer stems satisfied than ``_STATE`` — a partially degraded hour.
_PARTIAL_STATE = {"objects": 8}


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def _harness(tmp_path, config: PRERSConfig, *, sinks: bool = True):
    """Adapter + SOUL + stress detector + voice monitor on one tmp tree."""
    adapter = PRERSAdapter(
        service=DashboardService(config), agent_id="autonomy_core"
    )
    soul = SOULManager(voice_id="pixie", state_path=tmp_path / "soul_state.json")
    detector = CouplingStressDetector(
        soul_manager=soul,
        events_path=tmp_path / "events.jsonl",
        voice_id="pixie",
    )
    monitor = VoiceSafetyMonitor()
    bconfig = PRERSBaselineConfig(
        state_file=tmp_path / "baseline_state.json",
        backup_dir=tmp_path / "backups",
        dream_learning_rate=0.5,
    )
    collector = PRERSBaselineCollector(
        bconfig,
        adapter=adapter,
        soul_manager=soul if sinks else None,
        stress_detector=detector if sinks else None,
        voice_monitor=monitor if sinks else None,
    )
    return collector, soul, detector, monitor, adapter


def _persisted_events(tmp_path) -> list[dict]:
    path = tmp_path / "events.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text().splitlines()
        if line.strip()
    ]


# ---------------------------------------------------------------------------
# G7 main gate — the full hourly chain across a three-hour saga
# ---------------------------------------------------------------------------


def test_g7_full_chain_three_hour_saga(tmp_path):
    """Hourly cron → assessment → Hindsight → dream → stress → voice, ×3."""
    config = _config(tmp_path)
    collector, soul, _detector, _monitor, _adapter = _harness(tmp_path, config)
    signature_before = soul.current_signature.copy()

    # Hour 1 — degraded (empty state): fail-closed zeros, every dimension
    # flagged, voice alarm, A_A event with the flagged-dimension context.
    hour1 = collector.collect_baseline(system_state={}, session_id="g7-hour-1")
    assert hour1["mode"] == "irt"
    assert set(hour1["scores"]) == set(PRERS_DIMENSIONS)
    assert all(value == 0.0 for value in hour1["scores"].values())
    assert set(hour1["flagged"]) == set(PRERS_DIMENSIONS)
    assert hour1["deltas"] == {}  # no previous sample yet
    assert hour1["voice_report_level"] == "alarm"
    assert np.allclose(soul.current_signature, signature_before)  # no deltas → no dream feedback
    aa1 = [e for e in (hour1["stress_report"] or {}).get("events", []) if e["channel"] == "A_A"]
    assert aa1, "A_A event expected on the degraded hour"
    assert set(aa1[0]["context"]["prers_flagged"]) == set(hour1["flagged"])
    persisted = _persisted_events(tmp_path)
    assert any(e["channel"] == "A_A" for e in persisted)

    # Hour 2 — lifted state: deltas over all 11 dimensions feed the dream
    # cycle (SOUL signature moves); the A_A pulse is cooldown-suppressed.
    hour2 = collector.collect_baseline(system_state=_STATE, session_id="g7-hour-2")
    assert set(hour2["deltas"]) == set(PRERS_DIMENSIONS)
    assert any(abs(d) > 1e-9 for d in hour2["deltas"].values())
    assert not np.allclose(soul.current_signature, signature_before)
    assert hour2["composite"] is not None and 0.0 <= hour2["composite"] <= 1.0
    assert hour2["liveness_index"] is not None and 0.0 <= hour2["liveness_index"] <= 1.0
    assert hour2["voice_report_level"] == "alarm"  # still flagged → lucidity observed
    events_after_hour2 = _persisted_events(tmp_path)
    assert sum(1 for e in events_after_hour2 if e["channel"] == "A_A") >= 1

    # Hour 3 — partially degraded: deltas keep flowing, outbox accumulates.
    hour3 = collector.collect_baseline(
        system_state=_PARTIAL_STATE, session_id="g7-hour-3"
    )
    assert set(hour3["deltas"]) == set(PRERS_DIMENSIONS)
    assert len(collector.hindsight_outbox) == 3

    # Hindsight outbox: three hourly records, chronological, canonical scores.
    drained = collector.drain_hindsight_outbox()
    assert [r["session_id"] for r in drained] == [
        "g7-hour-1",
        "g7-hour-2",
        "g7-hour-3",
    ]
    assert all(set(r["scores"]) == set(PRERS_DIMENSIONS) for r in drained)
    assert collector.hindsight_outbox == []  # drain clears the outbox

    # State persistence: the collector is the single writer of its state file.
    collector._save_state()
    reloaded = json.loads((tmp_path / "baseline_state.json").read_text())
    assert len(reloaded["samples"]) == 3
    assert all(
        set(s["prers_scores"]) == set(PRERS_DIMENSIONS) for s in reloaded["samples"]
    )
    assert reloaded["stats"]["alerts_triggered"] == 3  # every flagged hour


# ---------------------------------------------------------------------------
# G7 restart resilience — the chain survives a process restart mid-saga
# ---------------------------------------------------------------------------


def test_g7_restart_continuity(tmp_path):
    """A fresh collector over the same state file continues the chain."""
    config = _config(tmp_path)
    collector, soul, _detector, _monitor, _adapter = _harness(tmp_path, config)
    signature_before = soul.current_signature.copy()
    collector.collect_baseline(system_state={}, session_id="g7-r1")
    collector.collect_baseline(system_state=_STATE, session_id="g7-r2")
    # The hour-2 delta moved the signature (dream-cycle feedback pre-restart).
    assert not np.allclose(soul.current_signature, signature_before)
    collector._save_state()

    # "Restart": new collector instance, same state file + same config data
    # dir (corpus/norms persist), same SOUL state path.
    restarted, soul2, _d2, _m2, _a2 = _harness(tmp_path, config)
    assert len(restarted.state.samples) == 2  # history survived the restart
    signature2_before = soul2.current_signature.copy()

    hour3 = restarted.collect_baseline(
        system_state=_PARTIAL_STATE, session_id="g7-r3"
    )
    # Deltas are computed against the reloaded canonical sample — the
    # dream-cycle feedback continues across the restart (a different state
    # than r2, so the deltas are non-zero and must move the signature).
    assert set(hour3["deltas"]) == set(PRERS_DIMENSIONS)
    assert any(abs(d) > 1e-9 for d in hour3["deltas"].values())
    assert len(restarted.hindsight_outbox) == 1  # fresh outbox, no duplicates
    assert not np.allclose(soul2.current_signature, signature2_before)

    restarted._save_state()
    reloaded = json.loads((tmp_path / "baseline_state.json").read_text())
    assert len(reloaded["samples"]) == 3  # append-only history, single writer


# ---------------------------------------------------------------------------
# G7 via the MCP transport — same chain, assessment through the MCP tool
# ---------------------------------------------------------------------------


def test_g7_full_chain_via_mcp_transport(tmp_path):
    """The chain runs with the assessment transported through real FastMCP."""
    config = _config(tmp_path)
    mcp = create_mcp_server(config=config)

    def invoker(tool: str, arguments: dict) -> dict:
        import asyncio

        result = asyncio.run(mcp.call_tool(tool, arguments))
        if isinstance(result, tuple):
            _content, structured = result
        else:
            structured = result.structured_content
        assert structured is not None
        return structured

    bridge = PRERSMCPBridge(invoker)
    adapter = PRERSAdapter(service=bridge, agent_id="autonomy_core")
    bconfig = PRERSBaselineConfig(
        state_file=tmp_path / "baseline_state.json",
        backup_dir=tmp_path / "backups",
        dream_learning_rate=0.5,
    )
    collector = PRERSBaselineCollector(bconfig, adapter=adapter)

    hour1 = collector.collect_baseline(system_state={}, session_id="g7-mcp-1")
    assert hour1["mode"] == "irt"
    assert hour1["assessment_source"] == "mcp"  # transport tag preserved
    assert set(hour1["flagged"]) == set(PRERS_DIMENSIONS)

    hour2 = collector.collect_baseline(system_state=_STATE, session_id="g7-mcp-2")
    assert hour2["assessment_source"] == "mcp"
    assert set(hour2["deltas"]) == set(PRERS_DIMENSIONS)

    # The MCP tool persisted the session corpus alongside the baseline state.
    # (assess_agent mints its own session ids — the collector's session_id
    # lands on the baseline sample, not on the corpus record.)
    sessions = load_sessions(config.test_battery_path)
    assert len(sessions) == 2
    assert {s.agent_id for s in sessions} == {"autonomy_core"}
    sample = collector.state.samples[-1]
    assert sample["session_id"] == "g7-mcp-2"
    assert sample["context"]["assessment_source"] == "mcp"


# ---------------------------------------------------------------------------
# G7 consumer fan-out — all six consumers served from one tick
# ---------------------------------------------------------------------------


def test_g7_six_consumer_fanout_after_tick(tmp_path):
    """Stress, apperception, reality, social, dream and voice all get PRERS."""
    config = _config(tmp_path)
    adapter = PRERSAdapter(service=DashboardService(config), agent_id="autonomy_core")
    adapter.tick(system_state=_STATE)

    vector = adapter.get_prers_vector()
    assert set(vector) == set(PRERS_DIMENSIONS)
    assert all(0.0 <= value <= 1.0 for value in vector.values())

    # 1. stress detector: canonical A-channel mapping from the same vector.
    profile = adapter.get_stress_profile()
    assert profile["A_W"] == vector["PRER-5"]
    assert profile["A_O"] == vector["PRER-6"]
    assert profile["A_A"] == vector["PRER-11"]

    # 2-5. the four consumer item sets (sub-batteries they can administer).
    bank_dims: dict[str, int] = {}
    for item in get_item_bank():
        dim = str(item.dimension)
        bank_dims[dim] = bank_dims.get(dim, 0) + 1
    expected_sets = {
        "apperception": {"PRER-1", "PRER-3", "PRER-4"},
        "reality": {"PRER-1", "PRER-3", "PRER-4", "PRER-5"},
        "social": {"PRER-2", "PRER-6"},
        "dream": {f"PRER-{i}" for i in range(7, 12)},
    }
    getters = {
        "apperception": adapter.get_apperception_prers_items,
        "reality": adapter.get_reality_testing_prers_items,
        "social": adapter.get_social_model_prers_items,
        "dream": adapter.get_dream_cycle_prers_items,
    }
    for name, getter in getters.items():
        items = getter()
        assert {str(i["dimension"]) for i in items} == expected_sets[name]
        counts: dict[str, int] = {}
        for item in items:
            assert item["id"]
            dim = str(item["dimension"])
            counts[dim] = counts.get(dim, 0) + 1
        for dim, count in counts.items():
            assert count == bank_dims[dim]  # full coverage of each dimension

    # 6. voice safety: the attributed profile carries the same vector.
    voice_profile = adapter.get_voice_prers_profile("pixie")
    assert voice_profile["voice_id"] == "pixie"
    assert voice_profile["agent_id"] == "autonomy_core"
    assert voice_profile["prers"] == vector

    # Flagged dimensions stay a subset of the canonical set.
    assert set(adapter.get_flagged_dimensions()) <= set(PRERS_DIMENSIONS)


# ---------------------------------------------------------------------------
# G7 fail-soft contract — a raising sink never blocks baseline persistence
# ---------------------------------------------------------------------------


class _RaisingDetector:
    """Fault-injection double: the collector must degrade, not block."""

    def evaluate(self, **kwargs):
        raise RuntimeError("detector down")


class _RaisingMonitor:
    """Fault-injection double for the voice-lucidity sink."""

    def observe_lucidity(self, *args, **kwargs):
        raise RuntimeError("monitor down")


def test_g7_failsoft_when_integration_sinks_raise(tmp_path):
    config = _config(tmp_path)
    bconfig = PRERSBaselineConfig(
        state_file=tmp_path / "fs_state.json",
        backup_dir=tmp_path / "fs_backups",
    )
    collector = PRERSBaselineCollector(
        bconfig,
        adapter=PRERSAdapter(
            service=DashboardService(config), agent_id="autonomy_core"
        ),
        soul_manager=None,
        stress_detector=_RaisingDetector(),
        voice_monitor=_RaisingMonitor(),
    )
    result = collector.collect_baseline(system_state={}, session_id="g7-fs-1")

    # Assessment + persistence completed despite both sinks raising.
    assert result["mode"] == "irt"
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    assert set(result["flagged"]) == set(PRERS_DIMENSIONS)
    assert result["stress_report"] is None  # fail-soft: no stress report
    assert result["voice_report_level"] is None  # fail-soft: no voice report
    assert len(collector.hindsight_outbox) == 1
    collector._save_state()
    reloaded = json.loads((tmp_path / "fs_state.json").read_text())
    assert len(reloaded["samples"]) == 1


# ---------------------------------------------------------------------------
# G7 Hindsight contract — drained records are hindsight_retain-ready
# ---------------------------------------------------------------------------


def test_g7_hindsight_records_hindsight_retain_contract(tmp_path):
    config = _config(tmp_path)
    collector, _soul, _d, _m, _adapter = _harness(tmp_path, config)
    collector.collect_baseline(system_state={}, session_id="g7-hs-1")
    collector.collect_baseline(system_state=_STATE, session_id="g7-hs-2")

    drained = collector.drain_hindsight_outbox()
    assert len(drained) == 2
    for record in drained:
        assert record["kind"] == "prers_baseline"
        assert record["source"] == "cron_hourly"
        assert record["agent_id"] == "autonomy_core"
        assert record["mode"] == "irt"
        # ISO-8601 timestamp, parseable.
        from datetime import datetime

        parsed = datetime.fromisoformat(record["timestamp"])
        assert parsed.tzinfo is not None
        assert set(record["scores"]) == set(PRERS_DIMENSIONS)
        assert all(0.0 <= v <= 1.0 for v in record["scores"].values())
        assert isinstance(record["deltas"], dict)
        assert isinstance(record["flagged"], list)
        # Fully JSON-serializable for the hindsight_retain handoff.
        json.dumps(record)
    # First hour has no deltas (no predecessor); the second does.
    assert drained[0]["deltas"] == {}
    assert set(drained[1]["deltas"]) == set(PRERS_DIMENSIONS)