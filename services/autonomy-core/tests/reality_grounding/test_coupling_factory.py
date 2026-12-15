"""Phase 4.13 — CouplingFactory tests (G4 gate).

Covers REALITY_GROUNDING_TESTS_PLAN.md §4.5 (CouplingFactory + Coupling
creation, ~35 of the ~90-test target; monitor tests live in
test_coupling_monitor.py). Single file per module per repo convention:

* Typed creation — tool / social / identity / epistemic with correct defaults
* Default configs sourced from thresholds.yaml ``coupling_types`` (G1 §1)
* Kind normalization, unknown-kind rejection (Sheckley-1: no silent fallback)
* Per-call overrides + channel validation against the 3-channel model (G1 §5)
* Priority order mirroring A_A > A_W > A_O (Phase 4.6)
* ID generation (explicit / factory / injected), metadata, timestamps
* Fail-soft config resolution (dict / loader object / property / missing)
* Integration with CouplingMonitor (register → record → leading)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

from autonomy_core.coupling_factory import (
    DEFAULT_TYPE_CONFIGS,
    VALID_CHANNELS,
    Coupling,
    CouplingFactory,
    CouplingKind,
    create_coupling_factory,
)

CONFIG_DIR = Path(__file__).parents[2] / "config"


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def factory(clock: FakeClock) -> CouplingFactory:
    # config={} → no coupling_types section → built-in default mirrors.
    return CouplingFactory(config={}, clock=clock)


@pytest.fixture
def yaml_factory() -> CouplingFactory:
    return CouplingFactory(config={"coupling_types": _load_coupling_types()})


def _load_coupling_types() -> dict[str, Any]:
    data = yaml.safe_load(
        (CONFIG_DIR / "thresholds.yaml").read_text(encoding="utf-8")
    )
    return data["coupling_types"]


# ============================================================================
# TYPED CREATION — all four kinds with correct defaults
# ============================================================================


class TestTypedCreation:
    @pytest.mark.parametrize("kind", ["tool", "social", "identity", "epistemic"])
    def test_create_all_four_types(self, factory, kind):
        coupling = factory.create(kind)
        assert coupling.kind == kind
        assert coupling.channel in VALID_CHANNELS

    def test_tool_defaults(self, factory):
        c = factory.create("tool")
        assert c.channel == "A_W"
        assert c.precision == pytest.approx(1.0)
        assert c.entropy_baseline == pytest.approx(0.5)
        assert c.priority == 1
        assert "tool use" in c.description

    def test_social_defaults(self, factory):
        c = factory.create("social")
        assert c.channel == "A_O"
        assert c.precision == pytest.approx(2.0)
        assert c.entropy_baseline == pytest.approx(0.3)
        assert c.priority == 2

    def test_identity_defaults(self, factory):
        c = factory.create("identity")
        assert c.channel == "A_A"
        assert c.precision == pytest.approx(1.2)
        assert c.entropy_baseline == pytest.approx(0.6)
        assert c.priority == 0

    def test_epistemic_defaults(self, factory):
        c = factory.create("epistemic")
        assert c.channel == "A_W"  # 3-channel model has no A_E (G1 §5)
        assert c.precision == pytest.approx(0.5)
        assert c.entropy_baseline == pytest.approx(0.7)
        assert c.priority == 3

    def test_coupling_kind_enum_accepted(self, factory):
        c = factory.create(CouplingKind.IDENTITY)
        assert c.kind == "identity"

    @pytest.mark.parametrize("raw", ["Tool", " SOCIAL ", "Identity"])
    def test_kind_case_normalized(self, factory, raw):
        c = factory.create(raw)
        assert c.kind == raw.strip().lower()

    @pytest.mark.parametrize("bad", ["nope", "", "ethical_A_O", None, 42])
    def test_unknown_kind_raises(self, factory, bad):
        with pytest.raises(ValueError, match="Unknown coupling kind"):
            factory.create(bad)

    def test_supported_kinds(self, factory):
        assert factory.supported_kinds() == ("tool", "social", "identity", "epistemic")


# ============================================================================
# DEFAULT CONFIGS — thresholds.yaml single source (G1 §1)
# ============================================================================


class TestDefaultConfigs:
    def test_builtin_defaults_mirror_thresholds_yaml(self):
        # G1 §1: the YAML section is the single source; built-in mirrors must
        # stay in sync (this test fails if thresholds.yaml changes).
        yaml_types = _load_coupling_types()
        for kind, expected in yaml_types.items():
            for key in ("channel", "precision", "entropy_baseline", "priority", "description"):
                assert DEFAULT_TYPE_CONFIGS[kind][key] == expected[key], (
                    f"drift in {kind}.{key}"
                )

    def test_yaml_config_matches_builtin(self, yaml_factory):
        for kind in ("tool", "social", "identity", "epistemic"):
            cfg = yaml_factory.default_config(kind)
            builtin = DEFAULT_TYPE_CONFIGS[kind]
            assert cfg.channel == builtin["channel"]
            assert cfg.precision == pytest.approx(builtin["precision"])
            assert cfg.priority == builtin["priority"]

    def test_default_config_unknown_kind_raises(self, factory):
        with pytest.raises(ValueError, match="Unknown coupling kind"):
            factory.default_config("mystery")

    def test_partial_yaml_override_merges(self, clock):
        cfg = {
            "coupling_types": {
                "tool": {"precision": 3.0}  # only one key overridden
            }
        }
        factory = CouplingFactory(config=cfg, clock=clock)
        resolved = factory.default_config("tool")
        assert resolved.precision == pytest.approx(3.0)
        # Non-overridden keys keep built-in values.
        assert resolved.channel == "A_W"
        assert resolved.entropy_baseline == pytest.approx(0.5)

    def test_extra_yaml_keys_preserved(self, clock):
        cfg = {
            "coupling_types": {
                "tool": {"precision": 1.0, "custom_field": "keep-me"}
            }
        }
        factory = CouplingFactory(config=cfg, clock=clock)
        resolved = factory.default_config("tool")
        assert resolved.extra["custom_field"] == "keep-me"
        # Extras surface on created couplings' metadata.
        coupling = factory.create("tool")
        assert coupling.metadata["custom_field"] == "keep-me"

    def test_non_numeric_yaml_value_raises(self, clock):
        cfg = {"coupling_types": {"tool": {"precision": "high"}}}
        factory = CouplingFactory(config=cfg, clock=clock)
        with pytest.raises(ValueError, match="precision"):
            factory.default_config("tool")

    def test_config_object_with_load_thresholds(self, clock):
        class LoaderConfig:
            def load_thresholds(self):
                return {"coupling_types": {"social": {"priority": 9}}}

        factory = CouplingFactory(config=LoaderConfig(), clock=clock)
        assert factory.default_config("social").priority == 9

    def test_config_object_with_property(self, clock):
        class PropertyConfig:
            coupling_types: ClassVar[dict[str, Any]] = {"identity": {"channel": "A_O"}}

        factory = CouplingFactory(config=PropertyConfig(), clock=clock)
        assert factory.default_config("identity").channel == "A_O"

    def test_config_without_section_falls_back(self, clock):
        factory = CouplingFactory(config={"unrelated": 1}, clock=clock)
        assert factory.default_config("tool").precision == pytest.approx(1.0)

    def test_autonomy_config_real_file(self, clock):
        from autonomy_core.config import AutonomyConfig

        factory = CouplingFactory(config=AutonomyConfig(), clock=clock)
        assert factory.default_config("epistemic").channel == "A_W"
        assert factory.default_config("identity").priority == 0


# ============================================================================
# OVERRIDES + CHANNEL VALIDATION
# ============================================================================


class TestOverrides:
    def test_override_precision(self, factory):
        c = factory.create("tool", precision=2.5)
        assert c.precision == pytest.approx(2.5)

    def test_override_priority(self, factory):
        c = factory.create("tool", priority=7)
        assert c.priority == 7

    def test_override_channel(self, factory):
        c = factory.create("tool", channel="A_A")
        assert c.channel == "A_A"

    def test_override_description(self, factory):
        c = factory.create("social", description="custom purpose")
        assert c.description == "custom purpose"

    def test_override_entropy_baseline(self, factory):
        c = factory.create("epistemic", entropy_baseline=0.1)
        assert c.entropy_baseline == pytest.approx(0.1)

    @pytest.mark.parametrize("bad_channel", ["A_X", "a_w", ""])
    def test_invalid_channel_override_raises(self, factory, bad_channel):
        # Note: channel=None means "use the kind default" by design.
        with pytest.raises(ValueError, match="channel"):
            factory.create("tool", channel=bad_channel)

    def test_non_numeric_precision_override_raises(self, factory):
        with pytest.raises(ValueError, match="precision"):
            factory.create("tool", precision="high")

    def test_metadata_passed_through(self, factory):
        c = factory.create("tool", metadata={"source": "test"})
        assert c.metadata["source"] == "test"
        assert c.metadata["factory"] == "autonomy_core.coupling_factory"

    def test_to_dict_roundtrip(self, factory):
        c = factory.create("identity", "id-1")
        data = c.to_dict()
        assert data["coupling_id"] == "id-1"
        assert data["kind"] == "identity"
        assert data["channel"] == "A_A"
        assert isinstance(data, dict)


# ============================================================================
# IDs, TIMESTAMPS, PRIORITY ORDER
# ============================================================================


class TestIdsAndOrder:
    def test_generated_id_prefixed_by_kind(self, factory):
        c = factory.create("tool")
        assert c.coupling_id.startswith("tool-")

    def test_generated_ids_unique(self, factory):
        ids = {factory.create("tool").coupling_id for _ in range(100)}
        assert len(ids) == 100

    def test_explicit_id_used(self, factory):
        c = factory.create("social", "my-coupling")
        assert c.coupling_id == "my-coupling"

    def test_empty_explicit_id_raises(self, factory):
        with pytest.raises(ValueError, match="coupling_id"):
            factory.create("social", "")

    def test_id_factory_injected(self, clock):
        factory = CouplingFactory(
            config={}, clock=clock, id_factory=lambda kind: f"{kind}-fixed"
        )
        assert factory.create("tool").coupling_id == "tool-fixed"
        assert factory.create("tool").coupling_id == "tool-fixed"

    def test_created_at_from_clock(self, clock):
        factory = CouplingFactory(config={}, clock=clock)
        c = factory.create("tool")
        assert c.created_at == clock.now
        clock.now += 50
        assert factory.create("tool").created_at == clock.now == 1050.0

    def test_priority_order_identity_first(self, factory):
        assert factory.get_priority_order() == [
            "identity",
            "tool",
            "social",
            "epistemic",
        ]

    def test_priority_order_respects_config(self, clock):
        cfg = {
            "coupling_types": {
                "epistemic": {"priority": -1},  # promote epistemic
            }
        }
        factory = CouplingFactory(config=cfg, clock=clock)
        order = factory.get_priority_order()
        assert order[0] == "epistemic"
        assert order.count("epistemic") == 1


# ============================================================================
# CONVENIENCE METHODS + FACTORY FUNCTION
# ============================================================================


class TestConvenience:
    @pytest.mark.parametrize(
        ("method", "kind", "channel"),
        [
            ("create_tool", "tool", "A_W"),
            ("create_social", "social", "A_O"),
            ("create_identity", "identity", "A_A"),
            ("create_epistemic", "epistemic", "A_W"),
        ],
    )
    def test_convenience_methods(self, factory, method, kind, channel):
        c = getattr(factory, method)()
        assert c.kind == kind
        assert c.channel == channel

    def test_convenience_methods_accept_overrides(self, factory):
        c = factory.create_tool("t1", precision=0.1)
        assert c.coupling_id == "t1"
        assert c.precision == pytest.approx(0.1)

    def test_create_coupling_factory_function(self, clock):
        factory = create_coupling_factory({}, clock=clock)
        assert isinstance(factory, CouplingFactory)
        assert factory.create("social").kind == "social"

    def test_no_arg_constructor_works(self):
        # REALITY_GROUNDING_TESTS_PLAN.md fixture: CouplingFactory() with
        # no arguments (fails soft to built-in defaults if config missing).
        factory = CouplingFactory()
        assert factory.create("tool").kind == "tool"

    def test_coupling_dataclass_fields(self, factory):
        c = factory.create("tool")
        assert isinstance(c, Coupling)
        assert set(c.to_dict()) == {
            "coupling_id",
            "kind",
            "channel",
            "precision",
            "entropy_baseline",
            "priority",
            "description",
            "created_at",
            "metadata",
        }


# ============================================================================
# INTEGRATION — factory → monitor (MOTIVE feed path, G1 §4)
# ============================================================================


class TestFactoryMonitorIntegration:
    def test_register_created_couplings_and_lead(self, clock):
        from autonomy_core.coupling_monitor import CouplingMonitor

        factory = CouplingFactory(config={}, clock=clock)
        monitor = CouplingMonitor(config={}, clock=clock)

        tool = factory.create_tool("tool-1")
        identity = factory.create_identity("identity-1")
        monitor.register_coupling(tool.coupling_id, kind=tool.kind)
        monitor.register_coupling(identity.coupling_id, kind=identity.kind)

        # Identity forms once with high valence; tool forms twice, low valence.
        monitor.record_formation(tool.coupling_id, 0.2)
        monitor.record_formation(tool.coupling_id, 0.2)
        monitor.record_formation(identity.coupling_id, 0.9)

        leading = monitor.get_leading_coupling()
        assert leading is not None
        assert leading.coupling_id == "identity-1"
        assert leading.kind == "identity"

    def test_stress_channel_from_factory_matches_monitor_channels(self, factory):
        from autonomy_core.coupling_monitor import CouplingMonitor

        monitor = CouplingMonitor(config={})
        for kind in factory.supported_kinds():
            coupling = factory.create(kind)
            monitor.register_coupling(coupling.coupling_id, kind=coupling.kind)
            # Every factory channel is a valid monitor stress channel.
            monitor.record_stress(coupling.coupling_id, coupling.channel, 0.5)
            assert monitor.get_stress(coupling.coupling_id) == pytest.approx(0.5)
