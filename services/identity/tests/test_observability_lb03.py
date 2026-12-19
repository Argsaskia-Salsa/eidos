"""LB-03 (t_b9489698): identity-side observability — dream-cycle duration.

The dream cycle runs as a ONESHOT service (dream-cycle.service ->
scripts/run_dream_cycle.py) while ``/metrics`` is served by the separate
identity-monitor process (identity.http_monitor). The cycle's wall-clock
duration bridges that process boundary through a small state file:

    identity.dream._record_cycle_duration
        -> DREAM_DURATION_FILE (~/.config/eidos/identity/dream_cycle_duration.json)
    identity.http_monitor._DreamCycleDurationCollector
        -> eidos_identity_dream_cycle_last_duration_seconds{service="identity"}

The metric backs the "Dream cycle duration" panel of
platform/grafana/eidos-overview.json. When no cycle has completed yet the
collector yields NO sample — it never fabricates a duration.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from identity.config import IdentityConfig
from identity.dream import DreamCycle
from identity.soul import SoulManager


def _mock_soul_manager() -> MagicMock:
    mock = MagicMock(spec=SoulManager)
    mock.get_evolution_vector.return_value = {"architectural_clarity": 0.5}
    mock.get_identity_anchors.return_value = {
        "name": "Test", "role": "Test", "core": "Test", "unresolved": [],
    }
    mock.load = MagicMock()
    mock.save = MagicMock()
    return mock


class TestRecordCycleDuration:
    """Writer side: DreamCycle._record_cycle_duration -> state file."""

    def test_writes_state_file(self, tmp_path, monkeypatch):
        import identity.dream as dm

        target = tmp_path / "dream_cycle_duration.json"
        monkeypatch.setattr(dm, "DREAM_DURATION_FILE", target)
        cycle = DreamCycle(IdentityConfig())
        cycle._cycle_started_mono = time.perf_counter() - 41.5
        cycle._record_cycle_duration()

        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["duration_seconds"] == pytest.approx(41.5, abs=2.0)
        assert payload["timestamp"] > 0

    def test_noop_without_started_cycle(self, tmp_path, monkeypatch):
        import identity.dream as dm

        target = tmp_path / "dream_cycle_duration.json"
        monkeypatch.setattr(dm, "DREAM_DURATION_FILE", target)
        cycle = DreamCycle(IdentityConfig())
        cycle._record_cycle_duration()  # _cycle_started_mono is None
        assert not target.exists()

    def test_fail_soft_on_unwritable_target(self, monkeypatch):
        import identity.dream as dm

        # /proc is not writable by user processes -> mkdir/write raise;
        # the method must absorb them (observability never breaks the cycle).
        monkeypatch.setattr(
            dm, "DREAM_DURATION_FILE", Path("/proc/eidos-lb03/not-writable.json")
        )
        cycle = DreamCycle(IdentityConfig())
        cycle._cycle_started_mono = time.perf_counter()
        cycle._record_cycle_duration()  # must not raise


class TestDreamDurationCollector:
    """Reader side: http_monitor collector -> Prometheus exposition."""

    def test_exposes_gauge_from_state_file(self, tmp_path, monkeypatch):
        import identity.http_monitor as hm
        from prometheus_client import generate_latest

        target = tmp_path / "dream_cycle_duration.json"
        target.write_text(
            json.dumps({"timestamp": time.time(), "duration_seconds": 41.5}),
            encoding="utf-8",
        )
        monkeypatch.setattr(hm, "DREAM_DURATION_FILE", target)
        body = generate_latest(hm.METRICS_REGISTRY).decode("utf-8")
        assert (
            'eidos_identity_dream_cycle_last_duration_seconds{service="identity"} 41.5'
            in body
        )

    def test_no_sample_without_file(self, tmp_path, monkeypatch):
        import identity.http_monitor as hm
        from prometheus_client import generate_latest

        monkeypatch.setattr(hm, "DREAM_DURATION_FILE", tmp_path / "missing.json")
        body = generate_latest(hm.METRICS_REGISTRY).decode("utf-8")
        assert "eidos_identity_dream_cycle_last_duration_seconds" not in body

    def test_no_sample_on_corrupt_file(self, tmp_path, monkeypatch):
        import identity.http_monitor as hm
        from prometheus_client import generate_latest

        target = tmp_path / "dream_cycle_duration.json"
        target.write_text("{not json", encoding="utf-8")
        monkeypatch.setattr(hm, "DREAM_DURATION_FILE", target)
        body = generate_latest(hm.METRICS_REGISTRY).decode("utf-8")
        assert "eidos_identity_dream_cycle_last_duration_seconds" not in body


class TestCycleWiring:
    """The full cycle must record its duration (writer wired into run_dream_cycle)."""

    @pytest.mark.asyncio
    async def test_run_dream_cycle_records_duration(self, tmp_path, monkeypatch):
        import identity.dream as dm

        target = tmp_path / "dream_cycle_duration.json"
        monkeypatch.setattr(dm, "DREAM_DURATION_FILE", target)
        cycle = DreamCycle(IdentityConfig())
        cycle.soul_manager = _mock_soul_manager()

        with patch.object(cycle, "_collect_logs", new_callable=AsyncMock) as mock_collect:
            with patch.object(
                cycle, "_recall_hypotheses", new_callable=AsyncMock
            ) as mock_recall:
                with patch.object(
                    cycle, "_generate_identity_md", new_callable=AsyncMock
                ) as mock_gen:
                    with patch.object(
                        cycle, "_compact_future_letters", new_callable=AsyncMock
                    ):
                        with patch.object(
                            cycle, "_retain_dream_results", new_callable=AsyncMock
                        ):
                            mock_collect.return_value = []
                            mock_recall.return_value = []
                            mock_gen.return_value = "# Identity\nTest"
                            await cycle.run_dream_cycle()

        assert target.exists(), "run_dream_cycle must record the cycle duration"
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["duration_seconds"] >= 0.0