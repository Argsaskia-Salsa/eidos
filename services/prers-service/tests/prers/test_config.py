"""Tests for Phase 6.1: PRERS config foundation and shared types.

Covers subtasks 6.1.1 (config/prers.yaml), 6.1.2 (eidos_shared PRERS enums),
6.1.4 (PRERSConfig loading + startup validation), 6.1.5 (unit tests).

Decision 1 (docs/decisions/phase6/01-prerdimension-single-source.md):
``eidos_shared.types.PRERS_DIMENSIONS`` is the single canonical source of the
11 PRER dimensions; every enum/metadata structure here must mirror it exactly.
"""

from pathlib import Path

import pytest
from eidos_shared.types import (
    PRER_DIMENSION_METADATA,
    PRERS_DIMENSIONS,
    IRTModelType,
    PRERDimension,
    PRERDimensionMeta,
    ReliabilityMetric,
    TestItemType,
)
from pydantic import ValidationError

from prers_service.config import PRERSConfig, load_config

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
PRERS_YAML = REPO_CONFIG_DIR / "prers.yaml"


class TestPRERDimensionEnum:
    """6.1.2 — PRERDimension must mirror the canonical PRERS_DIMENSIONS list."""

    def test_enum_values_match_canonical_list_exactly(self):
        assert {d.value for d in PRERDimension} == set(PRERS_DIMENSIONS)
        assert len(PRERDimension) == 11 == len(PRERS_DIMENSIONS)

    def test_enum_order_matches_canonical_list(self):
        # Indices are load-bearing per PHASE4_KANBAN.md §274 / Decision 1.
        assert [d.value for d in PRERDimension] == list(PRERS_DIMENSIONS)

    def test_members_are_serializable_strings(self):
        # StrEnum members serialize directly to their canonical value.
        assert PRERDimension.OBJECTNESS == "PRER-1"
        assert PRERDimension.REFLEXIVITY == "PRER-11"
        assert isinstance(PRERDimension.CAUSAL, str)

    def test_number_property_extracts_index(self):
        assert PRERDimension.OBJECTNESS.number == 1
        assert PRERDimension.META_LEARNING.number == 10
        assert PRERDimension.REFLEXIVITY.number == 11


class TestPRERDimensionMetadata:
    """6.2.1 metadata lives in the canonical shared source (Decision 1)."""

    def test_metadata_covers_all_dimensions(self):
        assert set(PRER_DIMENSION_METADATA) == set(PRERS_DIMENSIONS)

    def test_metadata_fields_populated(self):
        for dim in PRERS_DIMENSIONS:
            meta = PRER_DIMENSION_METADATA[dim]
            assert isinstance(meta, PRERDimensionMeta)
            assert meta.display_name and isinstance(meta.display_name, str)
            assert meta.description and isinstance(meta.description, str)
            assert 0.0 < meta.weight_in_composite <= 1.0

    def test_weights_sum_to_one(self):
        total = sum(m.weight_in_composite for m in PRER_DIMENSION_METADATA.values())
        assert total == pytest.approx(1.0, abs=1e-9)


class TestSharedPRERSEnums:
    """6.1.2 — TestItemType, IRTModelType, ReliabilityMetric."""

    def test_test_item_type_has_five_types(self):
        values = {t.value for t in TestItemType}
        assert values == {"behavioral", "structural", "predictive", "interventional", "reflective"}

    def test_irt_model_type_values(self):
        assert {m.value for m in IRTModelType} == {"1PL", "2PL", "3PL"}

    def test_reliability_metric_values(self):
        assert {m.value for m in ReliabilityMetric} == {"alpha", "omega", "sem", "icc", "dif"}


class TestPRERSYaml:
    """6.1.1 — config/prers.yaml exists and is the single-source config."""

    def test_yaml_file_exists(self):
        assert PRERS_YAML.is_file(), f"missing {PRERS_YAML}"

    def test_load_config_from_yaml(self):
        config = load_config(PRERS_YAML)
        assert isinstance(config, PRERSConfig)

    def test_paths_configured(self):
        config = load_config(PRERS_YAML)
        for field in (
            "item_bank_path",
            "calibration_path",
            "reliability_path",
            "normative_db_path",
            "test_battery_path",
        ):
            path = getattr(config, field)
            assert isinstance(path, Path), f"{field} must be a Path"
            assert str(path), f"{field} must be non-empty"

    def test_dimension_thresholds_accessible(self):
        config = load_config(PRERS_YAML)
        thresholds = config.dimension_thresholds
        assert set(thresholds) == set(PRERS_DIMENSIONS), "every dimension needs a threshold"
        for dim, value in thresholds.items():
            assert 0.0 <= value <= 1.0, f"threshold for {dim} out of range"

    def test_irt_settings_parse(self):
        config = load_config(PRERS_YAML)
        assert config.irt_max_iterations >= 1
        assert config.irt_tolerance > 0.0
        assert config.irt_quadrature_points >= 5
        assert config.irt_model in {m.value for m in IRTModelType}

    def test_cron_schedule_present(self):
        config = load_config(PRERS_YAML)
        assert config.cron_schedule  # 5-field cron expression
        assert len(config.cron_schedule.split()) == 5


class TestPRERSConfigDefaultsAndValidation:
    """6.1.4 — defaults instantiate; invalid configs are rejected on startup."""

    def test_default_config_instantiates(self):
        config = PRERSConfig()
        assert config.port == 8795
        assert set(config.dimension_thresholds) == set(PRERS_DIMENSIONS)

    def test_unknown_dimension_threshold_rejected(self):
        with pytest.raises(ValidationError):
            PRERSConfig(dimension_thresholds={"PRER-99": 0.5})

    def test_out_of_range_threshold_rejected(self):
        with pytest.raises(ValidationError):
            PRERSConfig(dimension_thresholds={"PRER-1": 1.5})

    def test_invalid_irt_model_rejected(self):
        with pytest.raises(ValidationError):
            PRERSConfig(irt_model="9PL")

    def test_invalid_quadrature_points_rejected(self):
        with pytest.raises(ValidationError):
            PRERSConfig(irt_quadrature_points=1)

    def test_load_config_missing_file_falls_back_to_defaults(self):
        config = load_config(Path("/nonexistent/prers.yaml"))
        assert isinstance(config, PRERSConfig)

    def test_invalid_cron_schedule_rejected(self):
        # 4 fields instead of 5 — the hourly baseline schedule must be valid.
        with pytest.raises(ValidationError):
            PRERSConfig(cron_schedule="*/5 * * *")
