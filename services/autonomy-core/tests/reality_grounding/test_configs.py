"""Phase 4.1 — Config Foundation tests (G2 gate).

Covers the acceptance criteria of task t_e6afd9ec:
- All 4 configs instantiate without error via AutonomyConfig loaders
- Config watcher: modify thresholds.yaml -> change picked up within 5s (G1 §1)
- Tool policies load: len(registry.tools) == 15 from tools.yaml
- Surfaces parse correctly: input dim=53, feature groups accessible
- Config validation on startup (4.1.5)
"""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path

import pytest
import yaml

from autonomy_core.config import (
    AutonomyConfig,
    ConfigValidationError,
    ConfigWatcher,
    FeatureGroup,
    SurfaceConfigError,
    SurfacesConfig,
    load_config,
    watch_autonomy_config,
)
from autonomy_core.governance.tool_registry import ToolRegistry

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
CONFIG_DIR = SERVICE_ROOT / "config"
TOOL_POLICY_PATH = CONFIG_DIR / "policies" / "tools.yaml"

EXPECTED_TOOL_NAMES = {
    "terminal",
    "file_read",
    "file_write",
    "file_delete",
    "list_dir",
    "git_commit",
    "git_push",
    "http_request",
    "web_search",
    "llm_reason",
    "llm_synthesize",
    "llm_decide",
    "python_exec",
    "read_file",
    "write_file",
}


@pytest.fixture
def config() -> AutonomyConfig:
    return AutonomyConfig()


@pytest.fixture
def tmp_thresholds(tmp_path: Path) -> Path:
    """Copy of the real thresholds.yaml in a tmp dir (watcher tests)."""
    dest = tmp_path / "thresholds.yaml"
    dest.write_text((CONFIG_DIR / "thresholds.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return dest


# ======================================================================
# 1. All 4 configs instantiate without error
# ======================================================================


class TestFourConfigsLoad:
    def test_load_thresholds(self, config):
        data = config.load_thresholds()
        assert isinstance(data, dict) and data

    def test_load_stress_detector_config(self, config):
        data = config.load_stress_detector_config()
        assert isinstance(data, dict) and data

    def test_load_surfaces(self, config):
        surfaces = config.load_surfaces()
        assert isinstance(surfaces, SurfacesConfig)
        assert surfaces.input_dim == 53

    def test_load_tool_policies_via_registry(self):
        registry = ToolRegistry.from_policy(TOOL_POLICY_PATH)
        assert len(registry.list_tools()) > 0

    def test_all_four_configs_paths_resolve(self, config):
        assert config.thresholds_path.exists()
        assert config.stress_detector_path.exists()
        assert config.surfaces_path.exists()
        assert config.effective_tool_policy_path.exists()

    def test_surfaces_cached(self, config):
        assert config.load_surfaces() is config.load_surfaces()


# ======================================================================
# 2. All thresholds accessible (4.1.1 — 20 sections)
# ======================================================================


class TestThresholdsAccessible:
    def test_every_section_property(self, config):
        properties = [
            "formation",
            "bankruptcy",
            "drift",
            "risk",
            "ambiguity",
            "voice",
            "rate_limits",
            "coupling_precision",
            "coupling_entropy",
            "free_energy",
            "predict_step",
            "motive_step",
            "apperception",
            "desire_generation",
            "goal_monitoring",
            "mayumi",
            "watchdog",
            "blend_vector",
            "ethics_gate",
        ]
        for prop in properties:
            value = getattr(config, prop)
            assert isinstance(value, dict) and value, f"empty section: {prop}"

    def test_default_tick_interval_seconds(self, config):
        assert config.default_tick_interval_seconds == 300

    def test_formation_values(self, config):
        assert config.formation["critical"] == 0.1
        assert config.formation["warning"] == 0.5

    def test_yaml_covers_all_required_sections(self, config):
        data = config.load_thresholds()
        from autonomy_core.config.base import REQUIRED_THRESHOLD_SECTIONS

        for section in REQUIRED_THRESHOLD_SECTIONS:
            assert section in data, f"missing section: {section}"


# ======================================================================
# 3. Stress detector config (4.1.2)
# ======================================================================


class TestStressDetectorConfig:
    def test_three_channels(self, config):
        thresholds = config.stress_thresholds
        assert set(thresholds.keys()) == {"A_W", "A_O", "A_A"}
        assert config.stress_A_W == 0.3
        assert config.stress_A_O == 0.4
        assert config.stress_A_A == 0.05

    def test_arc_agi3(self, config):
        assert config.arc_agi3_enabled is True
        assert config.arc_agi3_efficiency_threshold == 0.7

    def test_priority_hierarchy(self, config):
        hierarchy = config.priority_hierarchy
        assert hierarchy[0] == "ethical_A_O"
        assert "tactical_A_W" in hierarchy
        assert len(hierarchy) == 5

    def test_cooldown(self, config):
        assert config.stress_cooldown_seconds == 30


# ======================================================================
# 4. Tool policies (4.1.4 — 15-tool registry, G1 §2/§8)
# ======================================================================


@pytest.fixture(scope="class")
def registry() -> ToolRegistry:
    return ToolRegistry.from_policy(TOOL_POLICY_PATH)


class TestToolPolicies:
    def test_fifteen_tools(self, registry):
        assert len(registry.tools) == 15

    def test_expected_tool_names(self, registry):
        assert set(registry.tools.keys()) == EXPECTED_TOOL_NAMES

    def test_red_team_cases_present(self, registry):
        cases = registry.get_red_team_cases()
        assert isinstance(cases, list)
        assert len(cases) > 0

    def test_global_policies_present(self, registry):
        policies = registry.get_policies()
        assert isinstance(policies, dict)

    def test_each_tool_has_policy_fields(self):
        data = yaml.safe_load(TOOL_POLICY_PATH.read_text(encoding="utf-8"))
        for tool in data["tools"]:
            assert tool.get("name")
            assert "reversibility" in tool and "level" in tool["reversibility"]
            assert "sandbox" in tool and "mode" in tool["sandbox"]
            assert "constraints" in tool

    def test_tool_spec_lookup(self, registry):
        spec = registry.get("terminal")
        assert spec is not None
        assert spec.name == "terminal"


# ======================================================================
# 5. Surfaces (4.1.3 — dim=53, feature groups)
# ======================================================================


class TestSurfaces:
    def test_input_dim_53(self, config):
        assert config.surfaces.input_dim == 53

    def test_output_dim_3(self, config):
        assert config.surfaces.output_dim == 3
        assert config.surfaces.outputs == ("valence", "arousal", "clarity")

    def test_feature_groups_accessible(self, config):
        surfaces = config.surfaces
        names = surfaces.group_names
        assert "state" in names
        assert "action_op_onehot" in names
        assert "action_effects" in names
        assert "valence_gradients" in names

    def test_group_dims_sum_to_input_dim(self, config):
        surfaces = config.surfaces
        assert surfaces.total_group_dim == surfaces.input_dim == 53

    def test_known_group_dims(self, config):
        surfaces = config.surfaces
        assert surfaces.get_group("state").dim == 6
        assert surfaces.get_group("valence_dynamics").dim == 4
        assert surfaces.get_group("goals").dim == 7
        assert surfaces.get_group("action_op_onehot").dim == 10
        assert surfaces.get_group("action_effects").dim == 12
        assert surfaces.get_group("action_policy").dim == 4
        assert surfaces.get_group("valence_gradients").dim == 5

    def test_feature_index_global(self, config):
        surfaces = config.surfaces
        # state group is first: valence is index 0
        assert surfaces.feature_index("valence") == 0
        # action_op_onehot starts at 6+4+1+7+2+2 = 22
        assert surfaces.feature_index("action_type_tool_call") == 22
        # last feature is valence_grad_skew at index 52
        assert surfaces.feature_index("valence_grad_skew") == 52

    def test_unknown_feature_raises(self, config):
        with pytest.raises(SurfaceConfigError):
            config.surfaces.feature_index("not_a_feature")

    def test_from_yaml_rejects_dim_mismatch(self, tmp_path):
        bad = {
            "model": {"input_dim": 10, "output_dim": 3, "outputs": ["a", "b", "c"]},
            "feature_groups": [
                {"name": "g", "description": "", "features": ["x", "y", "z", "w"]}
            ],
        }
        path = tmp_path / "surfaces.yaml"
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        with pytest.raises(SurfaceConfigError, match="sum to 4"):
            SurfacesConfig.from_yaml(path)

    def test_from_yaml_rejects_duplicate_features(self, tmp_path):
        bad = {
            "model": {"input_dim": 2, "output_dim": 1, "outputs": ["v"]},
            "feature_groups": [
                {"name": "g1", "description": "", "features": ["x"]},
                {"name": "g2", "description": "", "features": ["x", "y"]},
            ],
        }
        path = tmp_path / "surfaces.yaml"
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        with pytest.raises(SurfaceConfigError, match="Duplicate feature"):
            SurfacesConfig.from_yaml(path)

    def test_from_yaml_rejects_output_mismatch(self, tmp_path):
        bad = {
            "model": {"input_dim": 1, "output_dim": 3, "outputs": ["v"]},
            "feature_groups": [{"name": "g", "description": "", "features": ["x"]}],
        }
        path = tmp_path / "surfaces.yaml"
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        with pytest.raises(SurfaceConfigError, match="outputs length"):
            SurfacesConfig.from_yaml(path)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            SurfacesConfig.from_yaml(tmp_path / "nope.yaml")

    def test_feature_group_dataclass(self):
        group = FeatureGroup(name="g", description="d", features=("a", "b"))
        assert group.dim == 2


# ======================================================================
# 6. Startup validation (4.1.5)
# ======================================================================


class TestStartupValidation:
    def test_validate_configs_passes_on_repo_configs(self, config):
        loaded = config.validate_configs()
        # Phase 5.0.4: psychometric.yaml joins the single-source validation set.
        assert set(loaded.keys()) == {
            "thresholds",
            "stress_detector",
            "surfaces",
            "tool_policies",
            "psychometric",
        }
        assert isinstance(loaded["surfaces"], SurfacesConfig)
        assert loaded["psychometric"]["irt"]["min_participants"] == 50

    def test_load_config_validates_at_startup(self):
        # load_config() must not raise with the repo's valid configs
        cfg = load_config()
        assert cfg.tick_interval == 30

    def test_missing_config_raises(self, tmp_path):
        cfg = AutonomyConfig(thresholds_path=tmp_path / "missing.yaml")
        with pytest.raises(ConfigValidationError) as exc_info:
            cfg.validate_configs()
        assert any("thresholds" in issue for issue in exc_info.value.issues)

    def test_invalid_threshold_section_raises(self, tmp_path):
        data = yaml.safe_load((CONFIG_DIR / "thresholds.yaml").read_text(encoding="utf-8"))
        del data["ethics_gate"]
        path = tmp_path / "thresholds.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        cfg = AutonomyConfig(thresholds_path=path)
        with pytest.raises(ConfigValidationError, match="ethics_gate"):
            cfg.validate_configs()

    def test_invalid_stress_threshold_raises(self, tmp_path):
        data = yaml.safe_load((CONFIG_DIR / "stress_detector.yaml").read_text(encoding="utf-8"))
        data["thresholds"]["A_W"] = 1.5  # out of [0, 1]
        path = tmp_path / "stress_detector.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        cfg = AutonomyConfig(stress_detector_path=path)
        with pytest.raises(ConfigValidationError, match="A_W"):
            cfg.validate_configs()

    def test_invalid_surfaces_raises(self, tmp_path):
        bad = {"model": {"input_dim": 99, "output_dim": 3, "outputs": ["a", "b", "c"]},
               "feature_groups": [{"name": "g", "description": "", "features": ["x"]}]}
        path = tmp_path / "surfaces.yaml"
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        cfg = AutonomyConfig(surfaces_path=path)
        with pytest.raises(ConfigValidationError, match="surfaces"):
            cfg.validate_configs()

    def test_invalid_tools_yaml_raises(self, tmp_path):
        bad = {"tools": [{"name": "x"}], "policies": {}}
        path = tmp_path / "tools.yaml"
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        cfg = AutonomyConfig(tool_policy_path=path)
        with pytest.raises(ConfigValidationError):
            cfg.validate_configs()

    def test_aggregated_issues(self, tmp_path):
        cfg = AutonomyConfig(
            thresholds_path=tmp_path / "missing1.yaml",
            stress_detector_path=tmp_path / "missing2.yaml",
            surfaces_path=tmp_path / "missing3.yaml",
            tool_policy_path=tmp_path / "missing4.yaml",
        )
        with pytest.raises(ConfigValidationError) as exc_info:
            cfg.validate_configs()
        assert len(exc_info.value.issues) == 4


# ======================================================================
# 7. Config watcher (4.1.5 / G1 §1 — mtime watch + SIGHUP, 5s pickup)
# ======================================================================


class TestConfigWatcher:
    def test_change_picked_up_within_5s(self, tmp_thresholds):
        """G1 §1 acceptance: modify thresholds.yaml -> service sees it < 5s."""
        cfg = AutonomyConfig(thresholds_path=tmp_thresholds)
        assert cfg.default_tick_interval_seconds == 300

        watcher = ConfigWatcher(
            {"thresholds": tmp_thresholds},
            on_reload=lambda _name: cfg.reload_configs(),
            poll_interval=0.05,
        )
        watcher.start()
        try:
            text = tmp_thresholds.read_text(encoding="utf-8")
            tmp_thresholds.write_text(
                text.replace("default_tick_interval_seconds: 300",
                             "default_tick_interval_seconds: 111"),
                encoding="utf-8",
            )
            deadline = time.monotonic() + 5.0
            while cfg.default_tick_interval_seconds == 300 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert cfg.default_tick_interval_seconds == 111
        finally:
            watcher.stop()

    def test_check_detects_modification(self, tmp_thresholds):
        watcher = ConfigWatcher({"thresholds": tmp_thresholds}, on_reload=None, poll_interval=0.05)
        assert watcher.check() == {}  # no change yet
        tmp_thresholds.write_text(
            tmp_thresholds.read_text(encoding="utf-8") + "\n# touched\n", encoding="utf-8"
        )
        changed = watcher.check()
        assert "thresholds" in changed

    def test_sighup_triggers_reload(self, tmp_thresholds):
        calls: list[str] = []
        watcher = ConfigWatcher(
            {"thresholds": tmp_thresholds}, on_reload=lambda name: calls.append(name)
        )
        assert watcher.install_sighup() is True
        try:
            os.kill(os.getpid(), signal.SIGHUP)
            assert calls  # handler ran synchronously
            assert watcher.reload_count >= 1
        finally:
            watcher.uninstall_sighup()

    def test_reload_all_forces_every_config(self, tmp_thresholds):
        calls: list[str] = []
        watcher = ConfigWatcher(
            {"thresholds": tmp_thresholds}, on_reload=lambda name: calls.append(name)
        )
        watcher.reload_all()
        assert calls == ["thresholds"]

    def test_invalid_reload_keeps_previous_config(self, tmp_thresholds):
        """G1 §1: load -> validate -> atomic swap; failure keeps old config."""
        cfg = AutonomyConfig(thresholds_path=tmp_thresholds)
        assert cfg.default_tick_interval_seconds == 300

        # Break the file: drop a required section
        data = yaml.safe_load(tmp_thresholds.read_text(encoding="utf-8"))
        del data["watchdog"]
        tmp_thresholds.write_text(yaml.safe_dump(data), encoding="utf-8")

        with pytest.raises(ConfigValidationError):
            cfg.reload_configs()
        # Previous valid config still in place
        assert cfg.default_tick_interval_seconds == 300

    def test_reload_picks_up_modified_value(self, tmp_thresholds):
        cfg = AutonomyConfig(thresholds_path=tmp_thresholds)
        text = tmp_thresholds.read_text(encoding="utf-8")
        tmp_thresholds.write_text(
            text.replace("default_tick_interval_seconds: 300",
                         "default_tick_interval_seconds: 42"),
            encoding="utf-8",
        )
        cfg.reload_configs()
        assert cfg.default_tick_interval_seconds == 42

    def test_watch_autonomy_config_watches_all_four(self, config):
        watcher = watch_autonomy_config(config, poll_interval=0.1)
        try:
            assert set(watcher.watched.keys()) == {
                "thresholds",
                "stress_detector",
                "surfaces",
                "tool_policies",
            }
        finally:
            watcher.stop()

    def test_watcher_requires_configs_and_positive_interval(self):
        with pytest.raises(ValueError):
            ConfigWatcher({})
        with pytest.raises(ValueError):
            ConfigWatcher({"a": "/tmp/a.yaml"}, poll_interval=0)

    def test_context_manager_starts_and_stops(self, tmp_thresholds):
        watcher = ConfigWatcher({"thresholds": tmp_thresholds}, poll_interval=0.05)
        with watcher:
            assert watcher._thread is not None and watcher._thread.is_alive()
        assert watcher._thread is None or not watcher._thread.is_alive()

    def test_wait_for_change_helper(self, tmp_thresholds):
        cfg = AutonomyConfig(thresholds_path=tmp_thresholds)
        watcher = ConfigWatcher(
            {"thresholds": tmp_thresholds},
            on_reload=lambda _name: cfg.reload_configs(),
            poll_interval=0.05,
        )
        watcher.start()
        try:
            text = tmp_thresholds.read_text(encoding="utf-8")
            tmp_thresholds.write_text(
                text.replace("default_tick_interval_seconds: 300",
                             "default_tick_interval_seconds: 7"),
                encoding="utf-8",
            )
            changed = watcher.wait_for_change("thresholds", timeout=5.0)
            assert "thresholds" in changed
            assert cfg.default_tick_interval_seconds == 7
        finally:
            watcher.stop()

    def test_broken_reload_callback_does_not_kill_watcher(self, tmp_thresholds):
        def bad_reload(name: str) -> None:
            raise RuntimeError("boom")

        watcher = ConfigWatcher({"thresholds": tmp_thresholds}, on_reload=bad_reload)
        tmp_thresholds.write_text(
            tmp_thresholds.read_text(encoding="utf-8") + "\n# x\n", encoding="utf-8"
        )
        changed = watcher.check()  # must not raise
        assert "thresholds" in changed
