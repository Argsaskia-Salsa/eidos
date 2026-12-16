"""Phase 5.9 — Config single-source validation (G5 gate).

``voice_identity.yaml``, ``voice_safety.yaml`` and ``psychometric.yaml`` are
the single source for their respective services: every consumer loads from
these files, and no service ships a local override copy.

Run under plain pytest.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from autonomy_core.config.psychometric import load_psychometric_config
from identity.config import IdentityConfig
from identity.voice_config import VoiceIdentityStoreConfig, VoiceSafetyConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
VOICE_IDENTITY_YAML = REPO_ROOT / "services" / "identity" / "config" / "voice_identity.yaml"
VOICE_SAFETY_YAML = REPO_ROOT / "services" / "identity" / "config" / "voice_safety.yaml"
PSYCHOMETRIC_YAML = (
    REPO_ROOT / "services" / "autonomy-core" / "config" / "psychometric.yaml"
)


def _read_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class TestConfigSingleSource:
    def test_all_three_yamls_exist_and_parse(self):
        for path in (VOICE_IDENTITY_YAML, VOICE_SAFETY_YAML, PSYCHOMETRIC_YAML):
            assert path.exists(), f"missing single-source config: {path}"
            data = _read_yaml(path)
            assert isinstance(data, dict) and data, f"empty config: {path}"

    def test_identity_config_defaults_point_at_repo_yamls(self, tmp_path):
        """IdentityConfig ships the repo yaml paths as defaults (no overrides)."""
        config = IdentityConfig(soul_path=tmp_path / "SOUL.md")
        assert config.voice_identity_config_path == VOICE_IDENTITY_YAML
        assert config.voice_safety_config_path == VOICE_SAFETY_YAML

        store_cfg = config.load_voice_identity_config()
        safety_cfg = config.load_voice_safety_config()
        assert isinstance(store_cfg, VoiceIdentityStoreConfig)
        assert isinstance(safety_cfg, VoiceSafetyConfig)

        # Values match the yaml (single source, not hardcoded duplicates)
        raw_identity = _read_yaml(VOICE_IDENTITY_YAML)
        raw_safety = _read_yaml(VOICE_SAFETY_YAML)
        store_section = raw_identity.get("store") or {}
        if "state_filename" in store_section:
            assert store_cfg.state_filename == store_section["state_filename"]
        safety_section = raw_safety.get("stuck_voice") or {}
        if "grace_min" in safety_section:
            assert safety_cfg.stuck_voice_grace_min == safety_section["grace_min"]

    def test_voice_configs_validate_together(self, tmp_path):
        """validate_configs() reads both yamls fresh and aggregates issues."""
        config = IdentityConfig(soul_path=tmp_path / "SOUL.md")
        result = config.validate_configs()
        assert "voice_identity" in result and "voice_safety" in result

    def test_psychometric_config_loads_from_repo_yaml(self):
        """PsychometricConfig (autonomy-core) loads psychometric.yaml values."""
        cfg = load_psychometric_config()
        raw = _read_yaml(PSYCHOMETRIC_YAML)
        # Schedule echoed verbatim from the yaml (5.6 realigned to Mon 02:00)
        schedule = raw.get("schedule") or {}
        assert cfg.schedule_cron == schedule["cron"] == "0 2 * * 1"
        assert cfg.schedule_cadence == schedule["cadence"]
        assert cfg.systemd_timer == schedule["systemd_timer"]
        # T10.2 thresholds + fairness cutoff come from the yaml sections
        assert cfg.irt_min_participants == raw["irt"]["min_participants"]
        assert cfg.dif_min_group_size == raw["dif"]["min_group_size"]
        assert cfg.fairness_pass_cutoff == raw["fairness"]["pass_cutoff"]

    def test_no_duplicate_config_copies_anywhere(self):
        """Single source: exactly one copy of each yaml in the repo tree."""
        names = {"voice_identity.yaml", "voice_safety.yaml", "psychometric.yaml"}
        found: dict[str, list[str]] = {n: [] for n in names}
        for base in ("services", "shared"):
            root = REPO_ROOT / base
            for path in root.rglob("*.yaml"):
                if path.name in names and ".venv" not in path.parts:
                    found[path.name].append(str(path.relative_to(REPO_ROOT)))
        for name, paths in found.items():
            assert len(paths) == 1, f"{name} has {len(paths)} copies: {paths}"

    def test_store_and_monitor_consume_loaded_configs(self, tmp_path):
        """The real store/monitor build from the single-source configs."""
        from identity.voice_identity import VoiceIdentityStore
        from identity.voice_safety import VoiceSafetyMonitor

        config = IdentityConfig(soul_path=tmp_path / "SOUL.md")
        store_cfg = config.load_voice_identity_config()
        safety_cfg = config.load_voice_safety_config()

        store = VoiceIdentityStore(
            identity_dir=tmp_path / "identity", config=store_cfg
        )
        monitor = VoiceSafetyMonitor(
            identity_store=store, config=safety_cfg
        )
        # Monitor honors the yaml-driven grace period
        assert monitor.config.stuck_voice_grace_min > 0
        # Store honors the yaml-driven state filename
        assert store.state_file.name == store_cfg.state_filename