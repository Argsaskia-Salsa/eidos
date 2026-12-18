"""Epic 7.6 — OutcomeLedger deferred-validation unit tests (7.6.6).

Covers: horizon enforcement (M08/T7.5), deferred measurement storage,
clock-jump / exactly-at-horizon / horizon=0 edge cases (Honoka's design
notes), expiry at 2x horizon, global + per-FS caps, persistence with
fail-soft corruption handling, Hindsight adapter integration with graceful
degradation, error stats, horizon accuracy, serialization round-trips, and
the OutcomeRecord acceptor bridge. All tests run on a fake clock — no
sleeps, no real-time dependence.
"""

from __future__ import annotations

import logging
import sys
import types

import numpy as np
import pytest

from autonomy_core.outcome_ledger import (
    MeasuredOutcome,
    OutcomeComparison,
    OutcomeLedger,
    OutcomeLedgerConfig,
    PredictedOutcome,
    get_outcome_ledger,
    reset_outcome_ledger,
)

T0 = 1_700_000_000.0  # fixed fake epoch start


class FakeClock:
    """Injectable clock (7.6.2 AC: fake-clock testable)."""

    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def set(self, t: float) -> None:
        self.t = t


class RecordingHindsight:
    """Adapter double capturing retain() calls."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    def retain(self, content: str, context: str, tags: list[str], occurred_at: str) -> None:
        if self.fail:
            raise RuntimeError("hindsight plugin down")
        self.calls.append(
            {"content": content, "context": context, "tags": list(tags), "occurred_at": occurred_at}
        )


def make_ledger(
    tmp_path,
    clock: FakeClock,
    hindsight_adapter=None,
    **overrides,
) -> OutcomeLedger:
    config = OutcomeLedgerConfig(
        persistence_dir=tmp_path / "ledger",
        **overrides,
    )
    return OutcomeLedger(now_fn=clock, config=config, hindsight_adapter=hindsight_adapter)


def record_default(ledger: OutcomeLedger, fs_id: str = "fs_a", goal_id: str = "goal_1",
                    horizon: float | None = 1.0, **kwargs) -> str:
    return ledger.record_prediction(
        fs_id=fs_id,
        goal_id=goal_id,
        predicted_valence=0.5,
        predicted_arousal=0.4,
        predicted_clarity=0.8,
        horizon_hours=horizon,
        confidence=0.7,
        leading_motive="strategic_A_W",
        **kwargs,
    )


# =============================================================================
# 7.6.1 — dataclasses: serialization & error properties
# =============================================================================


class TestDataclasses:
    def test_predicted_outcome_serialization_roundtrip(self):
        pred = PredictedOutcome(
            prediction_id="p1",
            fs_id="fs_a",
            goal_id="goal_1",
            predicted_valence=0.5,
            predicted_arousal=0.4,
            predicted_clarity=0.8,
            horizon_hours=6.0,
            prediction_timestamp=T0,
            validation_timestamp=T0 + 21600.0,
            confidence=0.7,
            leading_motive="strategic_A_W",
            features_blob=np.array([0.1, 0.2, 0.3], dtype=np.float32).tobytes(),
            metadata={"tick": 42},
        )
        restored = PredictedOutcome.from_dict(pred.to_dict())
        assert restored == pred  # includes features_blob (base64) and metadata

    def test_measured_outcome_serialization_roundtrip(self):
        meas = MeasuredOutcome(
            measurement_id="m1",
            prediction_id="p1",
            measured_valence=0.4,
            measured_arousal=0.5,
            measured_clarity=0.7,
            measurement_timestamp=T0 + 3600.0,
            measurement_source="probe",
            metadata={"note": "x"},
        )
        assert MeasuredOutcome.from_dict(meas.to_dict()) == meas

    def test_outcome_comparison_serialization_roundtrip(self):
        pred = PredictedOutcome(
            prediction_id="p1", fs_id="fs_a", goal_id="goal_1",
            predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.8,
            horizon_hours=1.0, prediction_timestamp=T0, validation_timestamp=T0 + 3600.0,
            confidence=0.7, leading_motive="",
        )
        meas = MeasuredOutcome(
            measurement_id="m1", prediction_id="p1",
            measured_valence=0.4, measured_arousal=0.5, measured_clarity=0.7,
            measurement_timestamp=T0 + 3600.0, measurement_source="probe",
        )
        comp = OutcomeComparison(
            comparison_id="c1", prediction_id="p1",
            valence_error=0.1, arousal_error=0.1, clarity_error=0.1, total_error=0.1,
            prediction=pred, measurement=meas, compared_at=T0 + 3600.0,
        )
        assert OutcomeComparison.from_dict(comp.to_dict()) == comp

    def test_error_properties_and_horizon_queries(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        # horizon query methods take explicit `now` (fake-clock friendly)
        pred = PredictedOutcome(
            prediction_id="p1", fs_id="fs_a", goal_id="g",
            predicted_valence=0.5, predicted_arousal=0.4, predicted_clarity=0.8,
            horizon_hours=1.0, prediction_timestamp=T0, validation_timestamp=T0 + 3600.0,
            confidence=0.5, leading_motive="",
        )
        assert not pred.is_due(T0 + 3599.0)
        assert pred.is_due(T0 + 3600.0)  # exactly at horizon => due
        assert pred.is_due(T0 + 7200.0)
        assert pred.hours_until_validation(T0 + 1800.0) == pytest.approx(0.5)
        assert pred.hours_until_validation(T0 + 7200.0) == 0.0
        assert pred.expires_at(2.0) == T0 + 7200.0
        _ = ledger  # constructed only to keep helper import surface honest


# =============================================================================
# 7.6.2 — horizon enforcement (M08/T7.5) + deferral
# =============================================================================


class TestHorizonEnforcement:
    def test_record_prediction_sets_due_timestamp(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        pending = ledger.get_pending_predictions()
        assert len(pending) == 1
        assert pending[0].prediction_id == pid
        assert pending[0].validation_timestamp == T0 + 3600.0
        assert pending[0].prediction_timestamp == T0
        assert ledger.get_stats()["predictions_recorded"] == 1

    def test_default_horizon_used_when_none(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, default_horizon_hours=6.0)
        record_default(ledger, horizon=None)
        assert ledger.get_pending_predictions()[0].horizon_hours == 6.0
        assert ledger.get_pending_predictions()[0].validation_timestamp == T0 + 6 * 3600.0

    @pytest.mark.parametrize("bad_horizon", [0.0, 0.49, -1.0])
    def test_horizon_below_minimum_rejected(self, tmp_path, bad_horizon):
        """M08/T7.5: sub-30-minute horizons (incl. 0) are forbidden."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        with pytest.raises(ValueError, match=r"[Mm]08|[Tt]7\.5|too short"):
            record_default(ledger, horizon=bad_horizon)
        assert ledger.get_pending_predictions() == []

    def test_horizon_exactly_minimum_accepted(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, horizon=0.5)
        assert ledger.get_pending_predictions()[0].validation_timestamp == T0 + 1800.0

    def test_measurement_before_horizon_is_deferred_and_stored(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(600.0)  # 10 min in — well before the 1h horizon
        result = ledger.record_measurement(pid, 0.4, 0.5, 0.7, measurement_source="probe")
        assert result is None  # deferred, not compared
        assert len(ledger.get_pending_predictions()) == 1  # still pending
        deferred = ledger.get_deferred_measurements()
        assert pid in deferred  # STORED (7.6.2 AC — reference only logged it)
        assert deferred[pid].measured_valence == 0.4
        assert deferred[pid].measurement_timestamp == T0 + 600.0
        assert ledger.get_stats()["measurements_deferred"] == 1

    def test_deferred_measurement_latest_wins(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        ledger.record_measurement(pid, 0.1, 0.1, 0.1)
        ledger.record_measurement(pid, 0.9, 0.9, 0.9)  # later measurement replaces
        deferred = ledger.get_deferred_measurements()[pid]
        assert deferred.measured_valence == 0.9

    def test_measurement_exactly_at_horizon_validates(self, tmp_path):
        """Honoka edge case: now == due is ALLOWED (>= semantics)."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.set(T0 + 3600.0)  # exactly at the horizon
        comparison_id = ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        assert comparison_id is not None
        assert ledger.get_pending_predictions() == []
        assert ledger.get_comparisons()[0].compared_at == T0 + 3600.0

    def test_measurement_after_horizon_validates_and_clears_pending(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(5400.0)
        cid = ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        assert cid is not None
        comp = ledger.get_comparisons()[0]
        assert comp.comparison_id == cid
        assert comp.valence_error == pytest.approx(0.1)
        assert comp.arousal_error == pytest.approx(0.1)
        assert comp.clarity_error == pytest.approx(0.1)
        assert comp.total_error == pytest.approx(0.1)
        assert ledger.get_pending_predictions() == []
        assert ledger.get_deferred_measurements() == {}

    def test_unknown_prediction_id_returns_none(self, tmp_path, caplog):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        with caplog.at_level(logging.WARNING):
            assert ledger.record_measurement("no-such-id", 0.1, 0.2, 0.3) is None
        assert "not found" in caplog.text


# =============================================================================
# 7.6.2/7.6.3 — process_due_validations + clock semantics
# =============================================================================


class TestProcessDueValidations:
    def test_uses_stored_deferred_measurement_at_horizon(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)  # deferred
        clock.set(T0 + 3600.0)
        comparisons = ledger.process_due_validations()
        assert len(comparisons) == 1
        assert comparisons[0].measurement.measured_valence == 0.4
        assert ledger.get_pending_predictions() == []
        assert ledger.get_deferred_measurements() == {}

    def test_uses_measurement_provider(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(3600.0)
        provider_calls = []

        def provider(prediction_id):
            provider_calls.append(prediction_id)
            return (0.6, 0.3, 0.9, "external")

        comparisons = ledger.process_due_validations(measurement_provider=provider)
        assert provider_calls == [pid]
        assert len(comparisons) == 1
        assert comparisons[0].measurement.measurement_source == "external"

    def test_provider_returning_none_keeps_prediction_pending(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, horizon=1.0)
        clock.advance(3600.0)
        assert ledger.process_due_validations(measurement_provider=lambda pid: None) == []
        assert len(ledger.get_pending_predictions()) == 1

    def test_forward_clock_jump_processes_once_no_duplicates(self, tmp_path):
        """Honoka edge case: NTP/sleep jump — due items processed exactly once."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)  # deferred
        clock.advance(3000.0)  # jump to t0+3600.5 — past horizon, before expiry
        first = ledger.process_due_validations()
        second = ledger.process_due_validations()
        assert len(first) == 1
        assert second == []  # no duplicate comparisons
        assert ledger.get_pending_predictions() == []

    def test_backward_clock_jump_does_not_validate_early(self, tmp_path):
        """Honoka edge case: backward NTP jump — nothing validates early."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, horizon=1.0)
        clock.set(T0 - 3600.0)  # clock jumps backwards
        assert ledger.process_due_validations() == []
        assert len(ledger.get_pending_predictions()) == 1
        clock.set(T0 + 3600.0)
        assert len(ledger.process_due_validations()) == 0  # due but unmeasured
        assert len(ledger.get_pending_predictions()) == 1  # still pending, not expired


# =============================================================================
# 7.6.3 — expiry policy & caps (no memory leaks)
# =============================================================================


class TestExpiryAndCaps:
    def test_unvalidated_prediction_expires_at_2x_horizon_with_warning(self, tmp_path, caplog):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, horizon=1.0)  # never measured
        clock.set(T0 + 7200.0)  # exactly 2x horizon after prediction
        with caplog.at_level(logging.WARNING):
            comparisons = ledger.process_due_validations()
        assert comparisons == []
        assert ledger.get_pending_predictions() == []
        assert ledger.get_stats()["predictions_expired"] == 1
        assert "expired" in caplog.text

    def test_expiry_boundary_not_triggered_early(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, horizon=1.0)
        clock.set(T0 + 7199.0)  # just before expiry
        ledger.process_due_validations()
        assert len(ledger.get_pending_predictions()) == 1
        clock.set(T0 + 7200.0)
        ledger.process_due_validations()
        assert ledger.get_pending_predictions() == []

    def test_deferred_measurement_still_validates_past_expiry(self, tmp_path):
        """Validation beats expiry: a stored measurement is used even late."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        clock.set(T0 + 10800.0)  # 3x horizon — past expiry, but data exists
        comparisons = ledger.process_due_validations()
        assert len(comparisons) == 1
        assert ledger.get_stats()["predictions_expired"] == 0

    def test_global_cap_evicts_oldest_first(self, tmp_path, caplog):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, max_pending_predictions=3)
        ids = [record_default(ledger, horizon=1.0) for _ in range(4)]
        pending = ledger.get_pending_predictions()
        assert len(pending) == 3  # cap never exceeded
        assert ids[0] not in {p.prediction_id for p in pending}  # oldest evicted
        assert ids[1:] == [p.prediction_id for p in pending]
        assert ledger.get_stats()["predictions_evicted_oldest"] == 1
        assert "cap" in caplog.text

    def test_per_fs_cap_evicts_only_that_fs(self, tmp_path):
        """Honoka's anti-starvation knob: busy FS evicted, quiet FS intact."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, max_pending_per_fs=2)
        a1 = record_default(ledger, fs_id="fs_busy", horizon=1.0)
        clock.advance(10.0)
        a2 = record_default(ledger, fs_id="fs_busy", horizon=1.0)
        clock.advance(10.0)
        b1 = record_default(ledger, fs_id="fs_quiet", horizon=1.0)
        clock.advance(10.0)
        a3 = record_default(ledger, fs_id="fs_busy", horizon=1.0)  # triggers eviction
        busy = ledger.get_pending_predictions(fs_id="fs_busy")
        quiet = ledger.get_pending_predictions(fs_id="fs_quiet")
        assert len(busy) == 2
        assert a1 not in {p.prediction_id for p in busy}  # oldest busy evicted
        assert {a2, a3} == {p.prediction_id for p in busy}
        assert len(quiet) == 1 and quiet[0].prediction_id == b1
        assert ledger.get_stats()["predictions_evicted_per_fs"] == 1

    def test_eviction_drops_associated_deferred_measurement(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, max_pending_per_fs=1)
        pid = record_default(ledger, fs_id="fs_a", horizon=1.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)  # deferred for pid
        record_default(ledger, fs_id="fs_a", horizon=1.0)  # evicts pid
        assert ledger.get_pending_predictions(fs_id="fs_a")
        assert ledger.get_deferred_measurements() == {}  # orphan deferred cleaned

    def test_comparisons_window_bounded(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, max_comparisons_in_memory=2)
        for _ in range(3):
            pid = record_default(ledger, horizon=1.0)
            clock.advance(3600.0)
            ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        assert len(ledger.get_comparisons(limit=100)) == 2  # oldest trimmed

    def test_cleanup_old_comparisons(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        for _ in range(2):
            pid = record_default(ledger, horizon=1.0)
            clock.advance(3600.0)
            ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        clock.advance(31 * 86400.0)
        removed = ledger.cleanup_old_comparisons(older_than_days=30)
        assert removed == 2
        assert ledger.get_comparisons() == []


# =============================================================================
# 7.6.4 — persistence: one file per FS, startup load, fail-soft corruption
# =============================================================================


class TestPersistence:
    def test_pending_and_deferred_survive_restart(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, fs_id="fs_a", horizon=1.0)
        clock.advance(600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)  # deferred -> persisted

        # Simulate restart: fresh ledger, same dir, same (frozen) clock.
        ledger2 = make_ledger(tmp_path, FakeClock(T0 + 600.0))
        pending = ledger2.get_pending_predictions()
        assert len(pending) == 1
        assert pending[0].prediction_id == pid
        deferred = ledger2.get_deferred_measurements()
        assert pid in deferred and deferred[pid].measured_valence == 0.4

        # Restarted ledger completes the validation at the horizon.
        ledger2._now = FakeClock(T0 + 3600.0)
        comparisons = ledger2.process_due_validations()
        assert len(comparisons) == 1
        assert comparisons[0].measurement.measured_valence == 0.4

    def test_comparisons_log_survives_restart(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(3600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)

        ledger2 = make_ledger(tmp_path, FakeClock(T0 + 7200.0))
        comparisons = ledger2.get_comparisons()
        assert len(comparisons) == 1
        assert comparisons[0].prediction.fs_id == "fs_a"
        assert comparisons[0].total_error == pytest.approx(0.1)

    def test_one_file_per_fs(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, fs_id="fs_a", horizon=1.0)
        record_default(ledger, fs_id="fs_b", horizon=1.0)
        files = sorted(p.name for p in (tmp_path / "ledger").glob("*.json"))
        assert len(files) == 2
        # Each file carries only its own FS's predictions.
        import json

        for path in (tmp_path / "ledger").glob("*.json"):
            data = json.loads(path.read_text())
            fs_ids = {p["fs_id"] for p in data["pending_predictions"]}
            assert len(fs_ids) == 1

    def test_corrupt_file_skipped_with_warning_not_abort(self, tmp_path, caplog):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        record_default(ledger, fs_id="fs_ok", horizon=1.0)
        (tmp_path / "ledger" / "fs_corrupt.json").write_text("{not valid json !!")

        with caplog.at_level(logging.WARNING):
            ledger2 = make_ledger(tmp_path, FakeClock(T0))
        assert len(ledger2.get_pending_predictions()) == 1  # good file still loaded
        assert "corrupt" in caplog.text  # fail-soft warning, startup continued

    def test_orphan_deferred_measurement_dropped_on_load(self, tmp_path):
        import json

        ledger_dir = tmp_path / "ledger"
        ledger_dir.mkdir(parents=True)
        payload = {
            "version": 1,
            "fs_id": "fs_a",
            "pending_predictions": [],
            "deferred_measurements": {
                "orphan_pid": {
                    "measurement_id": "m1", "prediction_id": "orphan_pid",
                    "measured_valence": 0.1, "measured_arousal": 0.2, "measured_clarity": 0.3,
                    "measurement_timestamp": T0, "measurement_source": "probe", "metadata": {},
                }
            },
        }
        (ledger_dir / "fs_a.json").write_text(json.dumps(payload))
        ledger = make_ledger(tmp_path, FakeClock(T0))
        assert ledger.get_deferred_measurements() == {}

    def test_fs_id_sanitized_no_path_traversal(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        evil_id = "../../evil"
        record_default(ledger, fs_id=evil_id, horizon=1.0)
        ledger_dir = tmp_path / "ledger"
        files = list(ledger_dir.iterdir())
        assert len(files) == 1
        assert files[0].name.endswith(".json")
        assert "/" not in files[0].name and ".." not in files[0].name
        assert not (tmp_path / "evil.json").exists()  # nothing escaped the dir
        # The original fs_id round-trips intact inside the JSON.
        ledger2 = make_ledger(tmp_path, FakeClock(T0))
        assert ledger2.get_pending_predictions()[0].fs_id == evil_id

    def test_persistence_disabled_writes_nothing(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock, persistence_enabled=False)
        record_default(ledger, horizon=1.0)
        assert not (tmp_path / "ledger").exists()

    def test_persistence_disk_failure_is_fail_soft(self, tmp_path, monkeypatch, caplog):
        """Fail-soft at the real I/O boundary: a broken os.replace must not raise."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)

        def boom(*args, **kwargs):
            raise OSError("disk on fire")

        # Patch the actual filesystem primitive _save_fs relies on, so the
        # method's internal guard is exercised (not bypassed).
        monkeypatch.setattr("autonomy_core.outcome_ledger.os.replace", boom)
        with caplog.at_level(logging.WARNING):
            pid = record_default(ledger, horizon=1.0)  # must not raise
        assert pid
        assert len(ledger.get_pending_predictions()) == 1  # memory state intact
        assert ledger.get_stats()["persistence_errors"] == 1
        assert "fail-soft" in caplog.text

    def test_persistence_serialization_error_is_fail_soft(self, tmp_path, caplog):
        """Non-serializable metadata must not break the tick (TypeError path)."""
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        with caplog.at_level(logging.WARNING):
            pid = record_default(ledger, horizon=1.0, metadata={"obj": object()})
        assert pid
        assert len(ledger.get_pending_predictions()) == 1
        assert ledger.get_stats()["persistence_errors"] == 1


# =============================================================================
# 7.6.5 — Hindsight integration via adapter, graceful degradation
# =============================================================================


class TestHindsightIntegration:
    def test_adapter_receives_prediction_and_comparison_with_tags(self, tmp_path):
        clock = FakeClock()
        adapter = RecordingHindsight()
        ledger = make_ledger(tmp_path, clock, hindsight_adapter=adapter)
        pid = record_default(ledger, fs_id="fs_a", goal_id="goal_1", horizon=1.0)
        assert len(adapter.calls) == 1
        call = adapter.calls[0]
        assert "prediction" in call["tags"]
        assert call["context"] == "outcome_ledger_prediction"
        assert call["occurred_at"].endswith("+00:00")

        clock.advance(3600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        assert len(adapter.calls) == 2
        comp_call = adapter.calls[1]
        assert "comparison" in comp_call["tags"]
        assert "acceptor_of_results" in comp_call["tags"]  # task-mandated tag
        assert comp_call["context"] == "outcome_ledger_comparison"

    def test_adapter_path_resolved_from_config(self, tmp_path, monkeypatch):
        mod = types.ModuleType("fake_hindsight_mod")
        recorded: list[dict] = []

        class Adapter:
            def retain(self, content, context, tags, occurred_at):
                recorded.append({"content": content, "tags": list(tags)})

        mod.Adapter = Adapter
        monkeypatch.setitem(sys.modules, "fake_hindsight_mod", mod)
        clock = FakeClock()
        ledger = make_ledger(
            tmp_path, clock, hindsight_adapter_path="fake_hindsight_mod:Adapter"
        )
        assert isinstance(ledger._hindsight, Adapter)
        record_default(ledger, horizon=1.0)
        assert recorded and "prediction" in recorded[0]["tags"]

    def test_bad_adapter_path_degrades_gracefully(self, tmp_path, caplog):
        clock = FakeClock()
        with caplog.at_level(logging.WARNING):
            ledger = make_ledger(
                tmp_path, clock, hindsight_adapter_path="no_such_module_xyz:Adapter"
            )
        assert ledger._hindsight is None
        assert "unavailable" in caplog.text
        pid = record_default(ledger, horizon=1.0)  # ledger fully functional
        assert pid

    def test_raising_adapter_does_not_break_ledger(self, tmp_path):
        clock = FakeClock()
        adapter = RecordingHindsight(fail=True)
        ledger = make_ledger(tmp_path, clock, hindsight_adapter=adapter)
        pid = record_default(ledger, horizon=1.0)
        assert pid
        clock.advance(3600.0)
        assert ledger.record_measurement(pid, 0.4, 0.5, 0.7) is not None
        assert ledger.get_stats()["hindsight_failures"] == 2


# =============================================================================
# Stats, horizon accuracy, OutcomeRecord bridge, factory
# =============================================================================


class TestStatsAndBridge:
    def test_error_stats_averages(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)  # predicted (0.5, 0.4, 0.8)
        clock.advance(3600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)  # errors 0.1/0.1/0.1

        pid2 = ledger.record_prediction(
            fs_id="fs_a", goal_id="goal_2",
            predicted_valence=0.0, predicted_arousal=0.0, predicted_clarity=0.0,
            horizon_hours=1.0,
        )
        clock.advance(3600.0)
        ledger.record_measurement(pid2, 0.2, 0.2, 0.2)  # errors 0.2/0.2/0.2

        stats = ledger.get_error_stats(since_hours=168.0)
        assert stats["count"] == 2
        assert stats["mean_valence_error"] == pytest.approx(0.15)
        assert stats["mean_total_error"] == pytest.approx(0.15)
        assert stats["median_total_error"] == pytest.approx(0.15)
        assert len(stats["error_trend"]) == 2

    def test_error_stats_empty_window(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        stats = ledger.get_error_stats()
        assert stats["count"] == 0
        assert stats["mean_total_error"] == 0.0

    def test_horizon_accuracy_buckets(self, tmp_path):
        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(3600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7)
        pid2 = record_default(ledger, horizon=6.0)
        clock.advance(6 * 3600.0)
        ledger.record_measurement(pid2, 0.45, 0.42, 0.75)
        accuracy = ledger.get_horizon_accuracy()
        assert set(accuracy.keys()) == {1.0, 6.0}
        assert accuracy[1.0]["count"] == 1
        assert accuracy[6.0]["count"] == 1
        assert accuracy[1.0]["mean_total_error"] == pytest.approx(0.1)

    def test_outcome_record_bridge(self, tmp_path):
        """Honoka: comparison emits the acceptor-side OutcomeRecord."""
        from autonomy_core.generative_types import OutcomeRecord

        clock = FakeClock()
        ledger = make_ledger(tmp_path, clock)
        pid = record_default(ledger, horizon=1.0)
        clock.advance(3600.0)
        ledger.record_measurement(pid, 0.4, 0.5, 0.7, measurement_source="heuristic")
        comp = ledger.get_comparisons()[0]
        record = comp.to_outcome_record(cycle_number=3, coherence=0.9)
        assert isinstance(record, OutcomeRecord)
        assert record.predicted_valence == 0.5
        assert record.measured_valence == 0.4
        assert record.valence_error == pytest.approx(comp.valence_error)
        assert record.total_error == pytest.approx(comp.total_error)
        assert record.source == "probe"  # heuristic maps into the Literal set
        assert record.measurement_source == "heuristic"  # original preserved

    def test_singleton_factory(self, tmp_path):
        reset_outcome_ledger()
        try:
            clock = FakeClock()
            config = OutcomeLedgerConfig(persistence_dir=tmp_path / "ledger")
            first = get_outcome_ledger(now_fn=clock, config=config)
            second = get_outcome_ledger()
            assert first is second
            reset_outcome_ledger()
            third = get_outcome_ledger(now_fn=clock, config=config)
            assert third is not first
        finally:
            reset_outcome_ledger()

    def test_config_from_mapping(self):
        config = OutcomeLedgerConfig.from_mapping(
            {
                "default_horizon_hours": 2.0,
                "max_pending_predictions": 42,
                "hindsight_adapter_path": "pkg.mod:Adapter",
                "persistence_dir": "/tmp/some-dir",
                "unknown_key_ignored": True,
            }
        )
        assert config.default_horizon_hours == 2.0
        assert config.max_pending_predictions == 42
        assert str(config.persistence_dir) == "/tmp/some-dir"
        assert config.hindsight_adapter_path == "pkg.mod:Adapter"
