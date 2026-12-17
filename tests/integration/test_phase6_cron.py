"""Phase 6.10 — cron baseline integration (G5 acceptance).

Hourly cron → assessment (real prers-service stack, in-process AND via the
MCP ``run_prers_assessment`` tool) → structured Hindsight outbox → dream-cycle
delta feedback (SOULManager) → stress A_A channel + VoiceSafetyMonitor lucidity
alerting. Real components only, isolated tmp_path configs — no mocks.
"""

from __future__ import annotations

import asyncio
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
from prers_service.mcp_server import create_mcp_server

#: A state with known metric stems (absent metrics score 0 — fail-closed).
_STATE = {"objects": 8, "stability": 0.9, "response": True}


def _config(tmp_path) -> PRERSConfig:
    return PRERSConfig(
        data_dir=tmp_path / "data",
        item_bank_path=tmp_path / "data" / "items.jsonl",
        calibration_path=tmp_path / "data" / "calibration.json",
        reliability_path=tmp_path / "data" / "reliability.json",
        normative_db_path=tmp_path / "data" / "norms.jsonl",
        test_battery_path=tmp_path / "data" / "sessions.jsonl",
    )


def test_cron_baseline_full_loop(tmp_path):
    """Hourly baseline → MCP-free assessment → Hindsight → dream → alerts."""
    adapter = PRERSAdapter(service=DashboardService(_config(tmp_path)), agent_id="autonomy_core")
    soul = SOULManager(voice_id="pixie", state_path=tmp_path / "soul_state.json")
    detector = CouplingStressDetector(
        soul_manager=soul,
        events_path=tmp_path / "events.jsonl",
        voice_id="pixie",
    )
    monitor = VoiceSafetyMonitor()
    config = PRERSBaselineConfig(
        state_file=tmp_path / "baseline_state.json",
        backup_dir=tmp_path / "backups",
        dream_learning_rate=0.5,
    )
    collector = PRERSBaselineCollector(
        config,
        adapter=adapter,
        soul_manager=soul,
        stress_detector=detector,
        voice_monitor=monitor,
    )
    signature_before = soul.current_signature.copy()

    # Hour 1 — degraded empty state: fail-closed zeros flag every dimension,
    # the voice-lucidity alarm trips, and the A_A stress event carries the
    # flagged-dimension context (the seeded signature already drifts from
    # the uniform baseline, so identity stress alarms on the first pulse).
    hour1 = collector.collect_baseline(system_state={}, session_id="cron-hour-1")
    assert hour1["mode"] == "irt"
    assert hour1["flagged"], "an all-zero state must flag dimensions"
    assert hour1["deltas"] == {}
    assert "alarm" in hour1["voice_report_level"]
    assert np.allclose(soul.current_signature, signature_before)
    assert hour1["stress_report"] is not None
    aa1 = [e for e in hour1["stress_report"]["events"] if e["channel"] == "A_A"]
    assert aa1, "A_A event expected on the degraded hour"
    assert set(aa1[0]["context"]["prers_flagged"]) == set(hour1["flagged"])
    persisted = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert any(e["channel"] == "A_A" for e in persisted)

    # Hour 2 — healthy state: deltas feed the dream cycle and move the
    # signature. The A_A pulse is cooldown-suppressed inside the same
    # emission window (detector behavior), so this hour asserts the
    # delta/signature flow, not a second event.
    hour2 = collector.collect_baseline(system_state=_STATE, session_id="cron-hour-2")
    assert set(hour2["deltas"]) == set(PRERS_DIMENSIONS)
    assert any(abs(d) > 1e-9 for d in hour2["deltas"].values())
    assert not np.allclose(soul.current_signature, signature_before)

    # Hindsight outbox holds both hourly records in order, drainable once.
    assert len(collector.hindsight_outbox) == 2
    drained = collector.drain_hindsight_outbox()
    assert [r["session_id"] for r in drained] == ["cron-hour-1", "cron-hour-2"]
    assert all(set(r["scores"]) == set(PRERS_DIMENSIONS) for r in drained)
    assert collector.hindsight_outbox == []

    # State persists with canonical samples — the collector is the single writer.
    collector._save_state()
    reloaded = json.loads((tmp_path / "baseline_state.json").read_text())
    assert len(reloaded["samples"]) == 2
    assert all(
        set(s["prers_scores"]) == set(PRERS_DIMENSIONS)
        for s in reloaded["samples"]
    )


def test_cron_assessment_via_mcp_bridge(tmp_path):
    """6.10.2 — assessment path runs through the real MCP tool."""
    mcp = create_mcp_server(config=_config(tmp_path))

    def invoker(tool: str, arguments: dict) -> dict:
        result = asyncio.run(mcp.call_tool(tool, arguments))
        if isinstance(result, tuple):
            _content, structured = result
        else:
            structured = result.structured_content
        assert structured is not None
        return structured

    bridge = PRERSMCPBridge(invoker)
    adapter = PRERSAdapter(service=bridge, agent_id="agent-x")
    config = PRERSBaselineConfig(
        state_file=tmp_path / "baseline_state.json",
        backup_dir=tmp_path / "backups",
    )
    collector = PRERSBaselineCollector(config, adapter=adapter)

    result = collector.collect_baseline(system_state=_STATE, session_id="mcp-run-1")
    assert result["mode"] == "irt"
    assert set(result["scores"]) == set(PRERS_DIMENSIONS)
    assert all(0.0 <= value <= 1.0 for value in result["scores"].values())
    assert result["composite"] is not None

    # The MCP tool persisted the session corpus alongside the baseline state.
    sample = collector.state.samples[-1]
    assert sample["session_id"] == "mcp-run-1"
    assert sample["context"]["assessment_source"] == "mcp"