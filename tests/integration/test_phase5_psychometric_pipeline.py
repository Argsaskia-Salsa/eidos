"""Phase 5.9.4 — Psychometric validation pipeline E2E (G5 gate).

PRERS Baseline Collector (hourly samples) → weekly ``run_weekly_validation``
→ report JSON on disk + Hindsight payload retained (T10.2 conditional
execution). Uses the REAL collector and the REAL weekly runner from
``autonomy_core.psychometric`` against a tmp sandbox.

Run under plain pytest.
"""

from __future__ import annotations

import json
from pathlib import Path

from autonomy_core.prers_baseline_collector import PRERSBaselineCollector, PRERSBaselineConfig
from autonomy_core.psychometric import (
    PsychometricConfig,
    load_psychometric_config,
    run_weekly_validation,
)
from eidos_shared.types import PRERS_DIMENSIONS

REPO_ROOT = Path(__file__).resolve().parents[2]
PSYCHOMETRIC_YAML = REPO_ROOT / "services" / "autonomy-core" / "config" / "psychometric.yaml"


def _scores(seed: int) -> dict[str, float]:
    """Deterministic pseudo-scores across the 11 PRERS dimensions."""
    return {dim: round(0.3 + ((seed * 7 + i * 13) % 60) / 100.0, 3)
            for i, dim in enumerate(PRERS_DIMENSIONS)}


def _collect(tmp_path: Path, sessions: int, hours_per_session: int = 3) -> Path:
    """Run the real collector over ``sessions`` sessions; return state file."""
    config = PRERSBaselineConfig(
        state_file=tmp_path / "prers" / "baseline_state.json",
        backup_dir=tmp_path / "prers" / "backups",
    )
    collector = PRERSBaselineCollector(config)
    seed = 0
    for s in range(sessions):
        session_id = f"session_{s}"
        voice = ["erika", "pixie", "miyuki", "tatsuya"][s % 4]
        for h in range(hours_per_session):
            collector.collect_sample(
                prers_scores=_scores(seed),
                source="dream_cycle",
                session_id=session_id,
                context={"voice": voice, "hour": h},
            )
            seed += 1
    collector._save_state()  # persist hourly samples (public surface is the async loop)
    return config.state_file


class TestPsychometricPipelineE2E:
    def test_collector_to_weekly_validation_happy_path(self, tmp_path):
        """Collector samples → weekly run → report JSON + Hindsight payload."""
        state_file = _collect(tmp_path, sessions=3)
        assert state_file.exists()
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert len(state["samples"]) == 9  # 3 sessions × 3 hourly samples

        retained: list[dict] = []
        result = run_weekly_validation(
            state_file=state_file,
            output_dir=tmp_path / "reports",
            hindsight_retain=retained.append,
        )

        assert result["status"] == "ok"
        assert result["n_records"] == 3  # one record per session_id
        report_path = Path(result["report_path"])
        assert report_path.exists()
        on_disk = json.loads(report_path.read_text(encoding="utf-8"))
        assert on_disk["summary"]["status"] == "ok"
        assert isinstance(on_disk["summary"]["overall_score"], (int, float))
        # CTT reliability always runs (T10.2 floor)
        assert "reliability" in on_disk["hindsight_payload"]["report"]

        # Hindsight retention through the injected callable
        assert result["hindsight_retained"] is True
        assert len(retained) == 1
        payload = retained[0]
        assert payload["kind"] == "psychometric_validation_report"
        assert payload["n_records"] == 3
        assert payload["schedule"]["cron"]  # single-source schedule echo

    def test_t102_flags_conditional_on_small_data(self, tmp_path):
        """IRT/DIF stay off below the config thresholds; CTT still runs."""
        state_file = _collect(tmp_path, sessions=3)
        cfg = load_psychometric_config()

        result = run_weekly_validation(
            state_file=state_file,
            output_dir=tmp_path / "reports",
            config=cfg,
        )
        assert result["status"] == "ok"
        flags = result["t10_2_flags"]
        assert flags["run_irt"] is (result["n_records"] >= cfg.irt_min_participants)
        # 3 records cannot fill 2 groups × dif_min_group_size → DIF off
        assert flags["run_dif"] is False
        # No retain callable → pending file fallback (fail-soft contract)
        pending = list((tmp_path / "reports").glob("psychometric_hindsight_pending_*.json"))
        assert len(pending) == 1

    def test_insufficient_data_path(self, tmp_path):
        """One session → insufficient_data, no report, no side effects."""
        state_file = _collect(tmp_path, sessions=1)
        result = run_weekly_validation(
            state_file=state_file,
            output_dir=tmp_path / "reports",
        )
        assert result["status"] == "insufficient_data"
        assert result["n_records"] == 1
        assert result["report_path"] is None
        assert not (tmp_path / "reports").exists()

    def test_no_state_file_path(self, tmp_path):
        """Missing collector state → no_state_file (never raises)."""
        result = run_weekly_validation(
            state_file=tmp_path / "missing" / "baseline_state.json",
            output_dir=tmp_path / "reports",
        )
        assert result["status"] == "no_state_file"
        assert result["report_path"] is None
        assert result["hindsight_retained"] is False

    def test_weekly_config_is_single_source(self):
        """The weekly runner's schedule/thresholds come from psychometric.yaml."""
        cfg = PsychometricConfig.from_yaml(PSYCHOMETRIC_YAML) if hasattr(
            PsychometricConfig, "from_yaml"
        ) else load_psychometric_config()
        import yaml

        raw = yaml.safe_load(PSYCHOMETRIC_YAML.read_text(encoding="utf-8"))
        schedule = raw.get("schedule") or {}
        assert cfg.schedule_cron == schedule.get("cron", cfg.schedule_cron)
        assert cfg.irt_min_participants >= 1
        assert cfg.dif_min_group_size >= 1

    def test_retain_failure_falls_back_to_pending_file(self, tmp_path):
        """A raising hindsight_retain never breaks the weekly run."""
        state_file = _collect(tmp_path, sessions=3)

        def exploding_retain(payload):
            raise ConnectionError("hindsight unreachable")

        result = run_weekly_validation(
            state_file=state_file,
            output_dir=tmp_path / "reports",
            hindsight_retain=exploding_retain,
        )
        assert result["status"] == "ok"
        assert result["hindsight_retained"] is False
        pending = list((tmp_path / "reports").glob("psychometric_hindsight_pending_*.json"))
        assert len(pending) == 1
        payload = json.loads(pending[0].read_text(encoding="utf-8"))
        assert payload["kind"] == "psychometric_validation_report"