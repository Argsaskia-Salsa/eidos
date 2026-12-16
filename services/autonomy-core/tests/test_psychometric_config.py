"""Phase 5.0.5 — Unit tests for psychometric.yaml config foundation.

Covers:
- psychometric.yaml parses; all PsychometricValidator thresholds accessible
- PRERS-11 dimensions validated against eidos_shared.types.PRERS_DIMENSIONS
- T10.2 conditional-execution gates (IRT min participants, DIF min group size)
- fairness pass cutoff + 4/5-rule adverse impact threshold
- weekly cron schedule (systemd timer)
- AutonomyConfig.load_psychometric() + startup validation integration
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from eidos_shared.types import PRERS_DIMENSIONS

from autonomy_core.config import (
    AutonomyConfig,
    ConfigValidationError,
    PsychometricConfig,
    PsychometricConfigError,
    load_config,
    load_psychometric_config,
)

SERVICE_CONFIG_DIR = Path(__file__).parents[1] / "config"
PSYCHOMETRIC_YAML = SERVICE_CONFIG_DIR / "psychometric.yaml"


def _write_bad(tmp_path: Path, **overrides) -> Path:
    """Write a psychometric.yaml with section overrides applied."""
    data = yaml.safe_load(PSYCHOMETRIC_YAML.read_text(encoding="utf-8"))
    for section, values in overrides.items():
        if section in data and isinstance(values, dict):
            data[section].update(values)
        else:
            data[section] = values
    path = tmp_path / "psychometric.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


class TestPsychometricYaml:
    def test_yaml_exists_and_parses(self):
        assert PSYCHOMETRIC_YAML.exists()
        data = yaml.safe_load(PSYCHOMETRIC_YAML.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert data["version"] == 1

    def test_dimensions_are_prers11(self):
        config = load_psychometric_config()
        assert len(config.dimensions) == 11
        assert config.dimensions == tuple(PRERS_DIMENSIONS)

    def test_reliability_thresholds(self):
        config = load_psychometric_config()
        assert config.cronbach_alpha_min == 0.7  # alpha >= 0.7
        assert config.mcdonald_omega_min == 0.7  # omega >= 0.7

    def test_irt_gates(self):
        config = load_psychometric_config()
        assert config.irt_min_participants == 50  # T10.2: run only at ≥50
        assert config.irt_models == ("1pl", "2pl", "3pl")

    def test_dif_gate(self):
        config = load_psychometric_config()
        assert config.dif_min_group_size == 10  # T10.2: every group ≥10

    def test_fairness_thresholds(self):
        config = load_psychometric_config()
        assert config.fairness_pass_cutoff == 0.5
        assert config.fairness_impact_ratio_min == 0.8  # 4/5 rule

    def test_weekly_schedule(self):
        config = load_psychometric_config()
        assert config.schedule_cadence == "weekly"
        # 5.6.9 alignment: card acceptance + PHASE5_KANBAN.md §6 specify Mon 02:00
        # (parent 5.0.3 shipped Sun 04:00; single source realigned to the card).
        assert config.schedule_cron == "0 2 * * 1"
        assert config.systemd_timer == "psychometric-validation.timer"
        assert config.samples_source == "prers_baseline_collector"

    def test_frozen(self):
        config = load_psychometric_config()
        with pytest.raises(Exception):
            setattr(config, "irt_min_participants", 10)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(tmp_path / "nope.yaml")
        assert "not found" in excinfo.value.issues[0]

    def test_malformed_yaml_raises(self, tmp_path):
        bad = tmp_path / "psychometric.yaml"
        bad.write_text("dimensions: [PRER-1,\n  broken: {", encoding="utf-8")
        with pytest.raises(PsychometricConfigError):
            load_psychometric_config(bad)


class TestPsychometricValidation:
    def test_dimension_drift_detected(self, tmp_path):
        bad = _write_bad(tmp_path, dimensions=["PRER-1", "PRER-2"])
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        assert any("PRERS_DIMENSIONS" in issue for issue in excinfo.value.issues)

    def test_dimension_reorder_detected(self, tmp_path):
        # Indices are load-bearing — reordered list must fail even if equal as sets.
        data = yaml.safe_load(PSYCHOMETRIC_YAML.read_text(encoding="utf-8"))
        data["dimensions"] = list(reversed(data["dimensions"]))
        bad = tmp_path / "psychometric.yaml"
        bad.write_text(yaml.safe_dump(data), encoding="utf-8")
        with pytest.raises(PsychometricConfigError):
            load_psychometric_config(bad)

    def test_out_of_range_reliability(self, tmp_path):
        bad = _write_bad(
            tmp_path,
            reliability={"cronbach_alpha_min": 1.5, "mcdonald_omega_min": -0.2},
        )
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "cronbach_alpha_min" in issues
        assert "mcdonald_omega_min" in issues

    def test_non_positive_gates(self, tmp_path):
        bad = _write_bad(
            tmp_path,
            irt={"min_participants": 0},
            dif={"min_group_size": -3},
        )
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "min_participants" in issues
        assert "min_group_size" in issues

    def test_invalid_fairness_values(self, tmp_path):
        bad = _write_bad(
            tmp_path,
            fairness={"pass_cutoff": 2.0, "impact_ratio_min": 0},
        )
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "pass_cutoff" in issues
        assert "impact_ratio_min" in issues

    def test_invalid_cron_and_cadence(self, tmp_path):
        bad = _write_bad(
            tmp_path,
            schedule={"cadence": "daily", "cron": "every tuesday"},
        )
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        issues = " ".join(excinfo.value.issues)
        assert "cadence" in issues
        assert "cron" in issues

    def test_missing_sections_aggregated(self, tmp_path):
        bad = tmp_path / "psychometric.yaml"
        bad.write_text("version: 1\n", encoding="utf-8")
        with pytest.raises(PsychometricConfigError) as excinfo:
            load_psychometric_config(bad)
        # every missing section reported in one aggregate
        assert len(excinfo.value.issues) >= 5


class TestAutonomyConfigIntegration:
    def test_psychometric_path_default(self):
        config = AutonomyConfig()
        assert config.psychometric_path == SERVICE_CONFIG_DIR / "psychometric.yaml"
        assert config.psychometric_path.exists()

    def test_load_psychometric_typed(self):
        config = AutonomyConfig()
        typed = config.load_psychometric()
        assert isinstance(typed, PsychometricConfig)
        assert typed.irt_min_participants == 50
        assert typed.dimensions == tuple(PRERS_DIMENSIONS)

    def test_psychometric_property_cached(self):
        config = AutonomyConfig()
        assert config.psychometric is config.psychometric

    def test_validate_configs_includes_psychometric(self):
        config = AutonomyConfig()
        loaded = config.validate_configs()
        assert "psychometric" in loaded
        assert loaded["psychometric"]["irt"]["min_participants"] == 50

    def test_validate_configs_fails_on_psychometric_drift(self, tmp_path):
        bad = _write_bad(tmp_path, dimensions=["PRER-1"])
        config = AutonomyConfig(psychometric_path=bad)
        with pytest.raises(ConfigValidationError) as excinfo:
            config.validate_configs()
        assert any("PRERS_DIMENSIONS" in issue for issue in excinfo.value.issues)

    def test_load_config_validates_at_startup(self):
        config = load_config(SERVICE_CONFIG_DIR.parent / "config.yaml")
        assert isinstance(config, AutonomyConfig)
        # startup validation passed — typed config loadable
        assert config.psychometric.fairness_impact_ratio_min == 0.8

    def test_reload_configs_swaps_psychometric_cache(self, tmp_path):
        config = AutonomyConfig()
        config.reload_configs()
        assert config.psychometric.schedule_cadence == "weekly"
        # point at a modified copy and reload — cache must swap atomically
        bad = _write_bad(tmp_path, irt={"min_participants": 60})
        config.psychometric_path = bad
        config._psychometric_cache = None
        config.reload_configs()
        assert config.psychometric.irt_min_participants == 60
