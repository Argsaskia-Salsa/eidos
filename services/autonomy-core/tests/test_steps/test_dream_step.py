"""Unit tests for DreamStep (Epic 7.2.10) — recording + identity seam."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from autonomy_core.steps import DreamCycleLog, DreamResult, DreamStep


def make_stress(level: float = 0.5):
    return SimpleNamespace(level=level, source="a_w", coupling_type="strategic_A_W")


class TestDreamStepRecording:
    def test_records_disk_log(self, tmp_path):
        step = DreamStep(logs_dir=tmp_path)
        stress = make_stress(0.6)

        result = step.execute(
            coupling_type="strategic_A_W",
            activation_result={"success": True},
            stress=stress,
            context={"active_couplings": ["strategic_A_W"], "active_goals": 2},
            thought_vector=SimpleNamespace(direction=[0.1, 0.2]),
        )

        assert isinstance(result, DreamResult)
        assert result.recorded is True
        assert result.log_path is not None and result.log_path.exists()
        assert result.log_path.name.startswith("dream_")

    def test_log_content_contract(self, tmp_path):
        import json

        step = DreamStep(logs_dir=tmp_path)
        result = step.execute(
            coupling_type="ethical_A_O",
            activation_result={"success": False},
            stress=make_stress(0.3),
            context={},
            thought_vector=None,
        )
        log = json.loads(result.log_path.read_text())
        assert log["priority_resolved"] == "ethical_A_O"
        assert log["couplings_activated"] == []  # activation failed
        assert log["stress_signal"]["level"] == 0.3

    def test_successful_activation_records_coupling(self, tmp_path):
        step = DreamStep(logs_dir=tmp_path)
        result = step.execute(
            coupling_type="pattern_A_W",
            activation_result={"success": True},
            stress=make_stress(),
            context={},
            thought_vector=None,
        )
        assert result.log_path is not None
        assert "pattern_A_W" in result.log_path.read_text()

    def test_no_logs_dir_handler_only(self):
        handler = MagicMock(return_value={"status": "ok"})
        step = DreamStep(dream_handler=handler)

        result = step.execute(
            coupling_type="m",
            activation_result={"success": True},
            stress=make_stress(),
            context={},
            thought_vector=None,
        )

        assert result.recorded is True
        assert result.log_path is None
        handler.assert_called_once()
        payload = handler.call_args[0][0]
        assert payload["priority_resolved"] == "m"

    def test_handler_failure_fail_soft(self):
        handler = MagicMock(side_effect=RuntimeError("identity down"))
        step = DreamStep(dream_handler=handler)

        result = step.execute(
            coupling_type="m",
            activation_result={"success": True},
            stress=make_stress(),
            context={},
            thought_vector=None,
        )

        assert result.recorded is False
        assert "identity down" in result.error or result.error == ""

    def test_no_handler_no_dir_still_records_flag(self):
        step = DreamStep()
        result = step.execute(
            coupling_type="m",
            activation_result={"success": True},
            stress=make_stress(),
            context={},
            thought_vector=None,
        )
        assert result.recorded is False  # nothing to record to
        assert result.error == ""


class TestDreamStepAsync:
    @pytest.mark.asyncio
    async def test_async_handler_forwarded(self):
        handler = AsyncMock(return_value={"consensus": "ok"})
        step = DreamStep(dream_handler=handler)

        result = await step.async_execute(
            coupling_type="strategic_A_W",
            activation_result={"success": True},
            stress=make_stress(0.4),
            context={},
            thought_vector=None,
        )

        handler.assert_called_once()
        assert result.recorded is True
        assert result.handler_outcome == {"consensus": "ok"}

    @pytest.mark.asyncio
    async def test_async_execute_without_handler_falls_back(self):
        step = DreamStep()
        result = await step.async_execute(
            coupling_type="m",
            activation_result={"success": False},
            stress=make_stress(),
            context={},
            thought_vector=None,
        )
        assert result.recorded is False


class TestDreamCycleLog:
    def test_serialize_roundtrip(self):
        from datetime import UTC, datetime

        log = DreamCycleLog(
            timestamp=datetime.now(UTC),
            stress_signal={"level": 0.5, "source": "a_w", "couplings_affected": []},
            context={"active_couplings": []},
            priority_resolved="m",
        )
        payload = DreamStep._serialize_log(log)
        assert payload["priority_resolved"] == "m"
        assert "timestamp" in payload


# =============================================================================
# PRERS pattern_coherence tests (F6 - card t_42ee6cb3 P1)
# =============================================================================


class TestDreamStepPatternCoherence:
    """Tests for PRER8_01 pattern_coherence metric from DreamStep."""

    def test_pattern_coherence_none_without_history(self):
        step = DreamStep(logs_dir=None)
        assert step.prers_metrics() == {"pattern_coherence": None}

    def test_pattern_coherence_none_with_single_vector(self):
        step = DreamStep(logs_dir=None)
        step._thought_history.append([1.0, 0.0])
        assert step.prers_metrics() == {"pattern_coherence": None}

    def test_pattern_coherence_identical_vectors(self):
        step = DreamStep(logs_dir=None)
        step._thought_history.append([1.0, 0.0])
        step._thought_history.append([1.0, 0.0])
        metrics = step.prers_metrics()
        assert metrics == {"pattern_coherence": {"pattern_coherence": pytest.approx(1.0)}}

    def test_pattern_coherence_orthogonal_vectors(self):
        step = DreamStep(logs_dir=None)
        step._thought_history.append([1.0, 0.0])
        step._thought_history.append([0.0, 1.0])
        metrics = step.prers_metrics()
        assert metrics == {"pattern_coherence": {"pattern_coherence": pytest.approx(0.0)}}

    def test_pattern_coherence_opposite_vectors(self):
        step = DreamStep(logs_dir=None)
        step._thought_history.append([1.0, 0.0])
        step._thought_history.append([-1.0, 0.0])
        metrics = step.prers_metrics()
        # cosine(-1, 1) = -1, clamped to 0
        assert metrics == {"pattern_coherence": {"pattern_coherence": pytest.approx(0.0)}}

    def test_pattern_coherence_zero_norm_guard(self):
        step = DreamStep(logs_dir=None)
        step._thought_history.append([0.0, 0.0])  # zero norm
        step._thought_history.append([1.0, 0.0])
        metrics = step.prers_metrics()
        # Zero-norm vector skipped, no valid pairs -> None
        assert metrics == {"pattern_coherence": None}

    def test_pattern_coherence_clamp_bounds(self):
        step = DreamStep(logs_dir=None)
        # Use vectors that would give cosine slightly outside [0,1] due to float error
        step._thought_history.append([1.0, 1e-15])
        step._thought_history.append([1.0, -1e-15])
        metrics = step.prers_metrics()
        assert metrics is not None and metrics["pattern_coherence"] is not None
        val = metrics["pattern_coherence"]["pattern_coherence"]
        assert 0.0 <= val <= 1.0

    def test_pattern_coherence_multiple_pairs_mean(self):
        step = DreamStep(logs_dir=None)
        # Three vectors: two pairs
        step._thought_history.append([1.0, 0.0])
        step._thought_history.append([0.0, 1.0])  # cosine = 0
        step._thought_history.append([1.0, 0.0])  # cosine = 0
        # Mean of [0, 0] = 0
        metrics = step.prers_metrics()
        assert metrics == {"pattern_coherence": {"pattern_coherence": pytest.approx(0.0)}}

    def test_prers_pattern_coherence_producer_from_pipeline(self):
        from autonomy_core.prers_producers import prers_pattern_coherence
        from types import SimpleNamespace

        core = SimpleNamespace()
        assert prers_pattern_coherence(core) is None  # no pipeline

        core.tick_pipeline = SimpleNamespace(_steps={"dream": SimpleNamespace()})
        # DreamStep with no prers_metrics -> None
        core.tick_pipeline._steps["dream"].prers_metrics = lambda: {"pattern_coherence": None}
        assert prers_pattern_coherence(core) is None

        # With valid pattern_coherence
        core.tick_pipeline._steps["dream"].prers_metrics = lambda: {"pattern_coherence": {"pattern_coherence": 0.75}}
        assert prers_pattern_coherence(core) == {"pattern_coherence": 0.75}

        # Exception in prers_metrics -> fail-soft None
        core.tick_pipeline._steps["dream"].prers_metrics = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        assert prers_pattern_coherence(core) is None