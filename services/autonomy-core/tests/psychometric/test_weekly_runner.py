"""5.6.9 — weekly runner: baseline collector integration, Hindsight payload,
systemd timer wiring, and the no-prers-service-bloat architecture check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.psychometric import (
    PsychometricConfig,
    main,
    run_weekly_validation,
    samples_to_records,
)

SERVICE_ROOT = Path(__file__).parents[2]
SYSTEMD_DIR = SERVICE_ROOT / "systemd"


def _sample(session_id: str, voice: str, seed_value: float) -> dict:
    return {
        "session_id": session_id,
        "prers_scores": {
            dim: min(1.0, seed_value + 0.01 * i) for i, dim in enumerate(PRERS_DIMENSIONS)
        },
        "source": "cron",
        "context": {"voice": voice},
        "timestamp": "2026-12-16T00:00:00+00:00",
    }


class TestSamplesToRecords:
    def test_groups_by_session(self):
        samples = [
            _sample("s1", "pixie", 0.4),
            _sample("s1", "pixie", 0.5),  # same session → merged (last wins)
            _sample("s2", "miyuki", 0.3),
        ]
        records = samples_to_records(samples)
        assert len(records) == 2
        by_session = {r.session_id: r for r in records}
        assert by_session["s1"].voice == "pixie"
        assert by_session["s1"].responses[0].score == pytest.approx(0.5)

    def test_voice_fallback_to_source(self):
        sample = {"session_id": "s1", "prers_scores": {"PRER-1": 0.5}, "source": "dream"}
        records = samples_to_records([sample])
        assert records[0].voice == "dream"

    def test_unknown_dimension_skipped(self):
        sample = {
            "session_id": "s1",
            "prers_scores": {"PRER-1": 0.5, "PRER-42": 0.9},
            "source": "cron",
        }
        records = samples_to_records([sample])
        assert [r.dimension for r in records[0].responses] == ["PRER-1"]

    def test_non_numeric_score_skipped(self):
        sample = {
            "session_id": "s1",
            "prers_scores": {"PRER-1": "n/a", "PRER-2": 0.4},
            "source": "cron",
        }
        records = samples_to_records([sample])
        assert [r.dimension for r in records[0].responses] == ["PRER-2"]

    def test_empty_input(self):
        assert samples_to_records([]) == []

    def test_non_dict_entries_ignored(self):
        assert samples_to_records(["junk", 42]) == []


class TestRunWeeklyValidation:
    def test_no_state_file(self, tmp_path):
        result = run_weekly_validation(state_file=tmp_path / "missing.json")
        assert result["status"] == "no_state_file"
        assert result["hindsight_retained"] is False

    def test_corrupt_state_file(self, tmp_path):
        state = tmp_path / "bad.json"
        state.write_text("{not json", encoding="utf-8")
        result = run_weekly_validation(state_file=state)
        assert result["status"] == "no_state_file"
        assert "error" in result

    def test_insufficient_samples(self, tmp_path):
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": [_sample("s1", "pixie", 0.4)]}), encoding="utf-8")
        result = run_weekly_validation(state_file=state, output_dir=tmp_path / "reports")
        assert result["status"] == "insufficient_data"
        assert result["report_path"] is None

    def test_ok_path_writes_report_and_pending_payload(self, tmp_path):
        samples = [_sample(f"s{i}", f"voice_{i % 2}", 0.3 + 0.01 * i) for i in range(6)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")
        reports = tmp_path / "reports"
        result = run_weekly_validation(state_file=state, output_dir=reports)
        assert result["status"] == "ok"
        assert result["n_records"] == 6
        assert Path(result["report_path"]).exists()
        payload_files = list(reports.glob("psychometric_hindsight_pending_*.json"))
        assert len(payload_files) == 1
        payload = json.loads(payload_files[0].read_text(encoding="utf-8"))
        assert payload["kind"] == "psychometric_validation_report"
        assert payload["source"] == "prers_baseline_collector"
        assert payload["report"]["reliability"]["n_participants"] == 6

    def test_hindsight_retain_callable_invoked(self, tmp_path):
        samples = [_sample(f"s{i}", f"voice_{i % 2}", 0.4) for i in range(4)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")
        retained: list[dict] = []
        result = run_weekly_validation(
            state_file=state,
            output_dir=tmp_path / "reports",
            hindsight_retain=retained.append,
        )
        assert result["hindsight_retained"] is True
        assert len(retained) == 1
        assert retained[0]["kind"] == "psychometric_validation_report"
        assert not list((tmp_path / "reports").glob("psychometric_hindsight_pending_*"))

    def test_hindsight_failure_falls_back_to_pending(self, tmp_path):
        samples = [_sample(f"s{i}", f"voice_{i % 2}", 0.4) for i in range(4)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")

        def broken_retain(_payload):
            raise RuntimeError("hindsight down")

        result = run_weekly_validation(
            state_file=state,
            output_dir=tmp_path / "reports",
            hindsight_retain=broken_retain,
        )
        assert result["hindsight_retained"] is False
        assert result["status"] == "ok"  # fail-soft: report still written
        assert list((tmp_path / "reports").glob("psychometric_hindsight_pending_*"))

    def test_t10_2_flags_from_data(self, tmp_path):
        # 50 records → IRT gate opens; DIF needs 2 groups × 10
        config = PsychometricConfig(irt_min_participants=4)
        samples = [_sample(f"s{i}", f"voice_{i % 2}", 0.4) for i in range(8)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")
        result = run_weekly_validation(
            state_file=state, output_dir=tmp_path / "reports", config=config
        )
        assert result["t10_2_flags"]["run_irt"] is True  # 8 >= 4
        assert result["t10_2_flags"]["run_dif"] is False  # 4 < 10 per group

    def test_min_records_override(self, tmp_path):
        samples = [_sample(f"s{i}", "pixie", 0.4) for i in range(3)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")
        result = run_weekly_validation(
            state_file=state, output_dir=tmp_path / "reports", min_records=10
        )
        assert result["status"] == "insufficient_data"


class TestCli:
    def test_weekly_run_cli_exit_zero(self, tmp_path, capsys):
        samples = [_sample(f"s{i}", f"voice_{i % 2}", 0.4) for i in range(3)]
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"samples": samples}), encoding="utf-8")
        exit_code = main(
            [
                "weekly-run",
                "--state-file", str(state),
                "--output-dir", str(tmp_path / "reports"),
                "--min-records", "2",
            ]
        )
        assert exit_code == 0
        printed = json.loads(capsys.readouterr().out)
        assert printed["status"] == "ok"


class TestSystemdWiring:
    def test_timer_exists_with_monday_calendar(self):
        timer = SYSTEMD_DIR / "psychometric-validation.timer"
        assert timer.exists()
        content = timer.read_text(encoding="utf-8")
        assert "OnCalendar=Mon *-*-* 02:00:00" in content
        assert "Persistent=true" in content

    def test_service_runs_weekly_module(self):
        service = SYSTEMD_DIR / "psychometric-validation.service"
        assert service.exists()
        content = service.read_text(encoding="utf-8")
        assert "-m autonomy_core.psychometric weekly-run" in content

    def test_timer_matches_single_source_config(self):
        config = PsychometricConfig()
        assert config.schedule_cadence == "weekly"
        assert config.schedule_cron == "0 2 * * 1"  # Monday 02:00 (card 5.6.9)
        assert config.systemd_timer == "psychometric-validation.timer"
        timer = SYSTEMD_DIR / config.systemd_timer
        assert timer.exists()


class TestNoPrersServiceBloat:
    def test_psychometric_lives_in_autonomy_core_only(self):
        prers_service_src = SERVICE_ROOT.parent / "prers-service" / "src" / "prers_service"
        if not prers_service_src.exists():
            pytest.skip("prers-service not present on this tree")
        assert not (prers_service_src / "psychometric.py").exists()
        assert not list(prers_service_src.glob("psychometric*"))

    def test_autonomy_core_module_importable(self):
        import autonomy_core.psychometric as module

        assert hasattr(module, "PsychometricValidator")
