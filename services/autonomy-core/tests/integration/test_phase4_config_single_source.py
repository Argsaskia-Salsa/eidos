"""Phase 4.17 — Single-source config verification (G7 deliverable 3).

Proves the config isolation boundary (G1 §1 / Honoka focus area 4):
NO service-local threshold/policy overrides — every consumer imports the
same YAML single source.

* **ToolPolicyRegistry** — ``config/policies/tools.yaml`` (15 tools) feeds
  ``ToolRegistry``, and the SAME registry instance feeds ``EffectGateway``
  and ``ThreeFilter``; the weighted tick budget comes from the YAML
  ``policies`` section.
* **thresholds.yaml** — imported by the grounding modules: ``rumination``
  and ``self_efficacy`` sections apply verbatim; ``RealityTest`` reads its
  ``reality_test`` section from the CONFIGURED path (a tmp-source override
  proves the module reads the file, not local constants).
* **stress_detector.yaml** — imported by the stress detector (thresholds,
  cooldown, voice profiles) AND consumed through RealityTest's stress
  factor (the detector wired into the gate carries the YAML thresholds).
* **surfaces.yaml** — parses; the forward-model surface layout is the
  single source (53-dim contract).

Unit-level config loading (G2 gate) is covered by
tests/reality_grounding/test_configs.py; this file verifies the CROSS-MODULE
wiring at integration level.

Run under plain pytest (no pytest-cov on this toolchain).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from autonomy_core.config import AutonomyConfig
from autonomy_core.effect_gateway import EffectGateway, EffectGatewayConfig
from autonomy_core.governance.three_filter import ThreeFilter
from autonomy_core.governance.tool_registry import ToolRegistry, get_tool_registry
from autonomy_core.reality_test import RealityTest
from autonomy_core.reality_testing import RealityTestingLayer
from autonomy_core.rumination import RuminationDetector
from autonomy_core.self_efficacy import SelfEfficacyTracker
from autonomy_core.social_model import SocialModel
from autonomy_core.stress import CouplingStressDetector

SERVICE_ROOT = Path(__file__).parents[2]  # services/autonomy-core
CONFIG_DIR = SERVICE_ROOT / "config"
TOOL_POLICY_PATH = CONFIG_DIR / "policies" / "tools.yaml"
THRESHOLDS_PATH = CONFIG_DIR / "thresholds.yaml"
STRESS_CONFIG_PATH = CONFIG_DIR / "stress_detector.yaml"
SURFACES_PATH = CONFIG_DIR / "surfaces.yaml"

EXPECTED_TOOLS = {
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
}


@pytest.fixture
def config() -> AutonomyConfig:
    """Config pointing at the repo single-source configs (defaults)."""
    return AutonomyConfig()


# ======================================================================
# ALL FOUR CONFIGS LOAD AND VALIDATE
# ======================================================================


class TestAllConfigsLoad:
    def test_all_four_config_files_exist_and_parse(self):
        for path in (TOOL_POLICY_PATH, THRESHOLDS_PATH, STRESS_CONFIG_PATH, SURFACES_PATH):
            assert path.exists(), f"single-source config missing: {path}"
            data = yaml.safe_load(path.read_text())
            assert isinstance(data, dict) and data

    def test_config_loaders_return_parsed_dicts(self, config):
        thresholds = config.load_thresholds()
        stress_cfg = config.load_stress_detector_config()
        surfaces = config.load_surfaces()
        assert isinstance(thresholds, dict)
        assert isinstance(stress_cfg, dict)
        assert surfaces is not None

    def test_surfaces_single_source_53_dim(self, config):
        """surfaces.yaml is the single source for the forward-model input."""
        surfaces = config.load_surfaces()
        assert surfaces.input_dim == 53  # 4.8 surface layout contract
        assert surfaces.outputs == ("valence", "arousal", "clarity")
        assert surfaces.total_group_dim == surfaces.input_dim


# ======================================================================
# TOOLPOLICYREGISTRY — tools.yaml feeds gateway + three-filter + registry
# ======================================================================


class TestToolPolicySingleSource:
    def test_registry_loads_15_tools_from_policy_file(self):
        registry = ToolRegistry(policy_path=TOOL_POLICY_PATH)
        assert len(registry.tools) == 15
        names = {spec.name for spec in registry.list_tools()}
        assert EXPECTED_TOOLS <= names

    def test_default_registry_resolves_same_policy_file(self):
        """get_tool_registry() with no path resolves the single-source YAML."""
        registry = get_tool_registry()
        assert len(registry.tools) == 15
        policy = registry.get_policies()
        on_disk = yaml.safe_load(TOOL_POLICY_PATH.read_text())
        assert policy.get("tick_resource_budget") == on_disk["policies"]["tick_resource_budget"]

    def test_gateway_and_three_filter_share_the_one_registry(self, tmp_path):
        registry = ToolRegistry(policy_path=TOOL_POLICY_PATH)
        gateway = EffectGateway(
            EffectGatewayConfig(
                audit_log_path=tmp_path / "audit.jsonl",
                approval_queue_path=tmp_path / "approvals.json",
            ),
            registry=registry,
            three_filter=ThreeFilter(registry),
        )
        assert gateway.registry is registry
        assert gateway.three_filter.tool_registry is registry
        # Each filter holds the same registry — no forked policy anywhere
        assert gateway.three_filter.carroll.tool_registry is registry

    def test_weighted_budget_from_yaml_policies(self, tmp_path):
        on_disk = yaml.safe_load(TOOL_POLICY_PATH.read_text())
        registry = ToolRegistry(policy_path=TOOL_POLICY_PATH)
        gateway = EffectGateway(
            EffectGatewayConfig(
                audit_log_path=tmp_path / "audit.jsonl",
                approval_queue_path=tmp_path / "approvals.json",
            ),
            registry=registry,
            three_filter=ThreeFilter(registry),
        )
        assert gateway.resource_budget.tick_weighted_budget == pytest.approx(
            float(on_disk["policies"]["tick_resource_budget"])
        )


# ======================================================================
# THRESHOLDS.YAML — imported by the grounding modules
# ======================================================================


class TestThresholdsSingleSource:
    def test_rumination_section_applies_verbatim(self, config):
        on_disk = yaml.safe_load(THRESHOLDS_PATH.read_text())["rumination"]
        det = RuminationDetector(config=config)
        assert det.window == on_disk["window"]
        assert det.min_history == on_disk["min_history"]
        assert det.similarity_threshold == pytest.approx(on_disk["similarity_threshold"])
        assert det.ground_threshold == pytest.approx(on_disk["ground_threshold"])
        assert det.persistence_threshold == pytest.approx(on_disk["persistence_threshold"])
        assert det.affect_threshold == pytest.approx(on_disk["affect_threshold"])
        for name, weight in on_disk["severity_weights"].items():
            assert det.severity_weights[name] == pytest.approx(weight)

    def test_self_efficacy_section_applies_verbatim(self, config):
        on_disk = yaml.safe_load(THRESHOLDS_PATH.read_text())["self_efficacy"]
        tracker = SelfEfficacyTracker(config=config)
        assert tracker.alpha == pytest.approx(on_disk["alpha"])
        assert tracker.prior == pytest.approx(on_disk["prior"])
        for name, weight in on_disk["source_weights"].items():
            assert tracker.source_weights[name] == pytest.approx(weight)

    def test_reality_test_reads_reality_test_section_from_configured_path(
        self, tmp_path
    ):
        """The gate reads ITS thresholds from the configured YAML — a tmp
        single source with custom values must flow into RealityTest."""
        custom = {
            "reality_test": {
                "prerequisites": 0.9,
                "prers_coverage": 0.4,
                "stress": 0.55,
                "tool_reliability": 0.6,
                "social_reliability": 0.45,
                "ethical": 0.8,
                "self_efficacy": 0.35,
            }
        }
        path = tmp_path / "thresholds.yaml"
        path.write_text(yaml.safe_dump(custom))
        config = AutonomyConfig(thresholds_path=path)
        rt = RealityTest(config=config)
        assert rt.prereq_threshold == pytest.approx(0.9)
        assert rt.prers_threshold == pytest.approx(0.4)
        assert rt.stress_threshold == pytest.approx(0.55)
        assert rt.tool_reliability_threshold == pytest.approx(0.6)
        assert rt.social_reliability_threshold == pytest.approx(0.45)
        assert rt.ethical_threshold == pytest.approx(0.8)
        assert rt.self_efficacy_threshold == pytest.approx(0.35)
        assert rt.config_warnings == []

    def test_repo_thresholds_no_reality_test_section_keeps_defaults(self, config):
        """The repo thresholds.yaml has no reality_test section => class
        defaults stay, fail-soft without warnings."""
        rt = RealityTest(config=config)
        assert rt.prereq_threshold == pytest.approx(RealityTest.DEFAULT_PREREQ_THRESHOLD)
        assert rt.stress_threshold == pytest.approx(RealityTest.DEFAULT_STRESS_THRESHOLD)
        assert rt.self_efficacy_threshold == pytest.approx(
            RealityTest.DEFAULT_SELF_EFFICACY_THRESHOLD
        )

    def test_grounding_modules_consume_thresholds_without_warnings(self, config):
        layer = RealityTestingLayer(config=config)
        social = SocialModel(config=config)
        assert layer.config_warnings == []
        assert social.config_warnings == []


# ======================================================================
# STRESS_DETECTOR.YAML — imported by stress detector AND RealityTest
# ======================================================================


class TestStressConfigSingleSource:
    def test_detector_thresholds_match_yaml(self, config):
        on_disk = yaml.safe_load(STRESS_CONFIG_PATH.read_text())
        det = CouplingStressDetector(config)
        for channel, value in on_disk["thresholds"].items():
            assert det.thresholds[channel] == pytest.approx(value)
        assert det.cooldown_seconds == pytest.approx(on_disk["cooldown_seconds"])

    def test_voice_profiles_loaded_from_yaml(self, config):
        on_disk = yaml.safe_load(STRESS_CONFIG_PATH.read_text())
        det = CouplingStressDetector(config)
        for voice_id in on_disk["voice_profiles"]:
            profile = det.get_voice_profile(voice_id)
            assert profile is not None, f"voice profile {voice_id} not loaded"
            assert profile.threshold_scale == pytest.approx(
                on_disk["voice_profiles"][voice_id]["threshold_scale"]
            )

    def test_arc_agi3_settings_from_yaml(self, config):
        on_disk = yaml.safe_load(STRESS_CONFIG_PATH.read_text())["arc_agi3"]
        det = CouplingStressDetector(config)
        assert det.arc_agi3_enabled is on_disk["enabled"]
        assert det.arc_agi3_efficiency_threshold == pytest.approx(
            on_disk["efficiency_threshold"]
        )

    def test_reality_test_stress_factor_consumes_yaml_thresholds(self, config, tmp_path):
        """The detector wired into RealityTest carries the YAML thresholds —
        the gate's stress factor sees the single-source config, not copies."""
        on_disk = yaml.safe_load(STRESS_CONFIG_PATH.read_text())
        det = CouplingStressDetector(config)
        rt = RealityTest(config=config, stress_detector=det)
        effective = det.effective_thresholds()
        for channel, value in on_disk["thresholds"].items():
            # effective thresholds = yaml value x evolution mod x voice scale
            # (both neutral for the default voice) => unchanged
            assert effective[channel] >= value * 0.5  # sanity: not zeroed
        # RealityTest reads the detector's breakdown (overlay), same source
        assert rt.stress_detector is det

    def test_stress_config_override_flows_to_detector(self, tmp_path):
        """A custom stress_detector.yaml path is honored (no hardcoded copy)."""
        custom = {
            "thresholds": {"A_W": 0.9, "A_O": 0.8, "A_A": 0.5},
            "cooldown_seconds": 99,
            "arc_agi3": {"enabled": False, "efficiency_threshold": 0.5},
        }
        path = tmp_path / "stress_detector.yaml"
        path.write_text(yaml.safe_dump(custom))
        config = AutonomyConfig(stress_detector_path=path)
        det = CouplingStressDetector(config)
        assert det.thresholds["A_W"] == pytest.approx(0.9)
        assert det.thresholds["A_A"] == pytest.approx(0.5)
        assert det.cooldown_seconds == pytest.approx(99)
        assert det.arc_agi3_enabled is False
