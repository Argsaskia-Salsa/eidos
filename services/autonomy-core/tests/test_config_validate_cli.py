"""LB-01: Config Validation CLI — unit + integration tests.

Tests for ``services/autonomy-core/scripts/config_validate.py`` — the
standalone systemd-gate validator (ExecStartPre) for the autonomy-core YAML
config set.

Exit-code contract (task LB-01):
    0 = all configs valid
    1 = at least one hard error (invalid config blocks startup)
    2 = warnings only (advisory; non-blocking by default)

Modes:
    default  → 0/1/2 per contract above
    --strict → warnings promote to exit 1 (CI production gate)
    --gate   → warnings do NOT block (systemd ExecStartPre; exit 0 on warnings)
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "config_validate.py"
REAL_CONFIG_DIR = SERVICE_ROOT / "config"


def _load_validator():
    """Import scripts/config_validate.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"config_validate.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("config_validate", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves string annotations via sys.modules[cls.__module__]
    sys.modules["config_validate"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def validator():
    return _load_validator()


@pytest.fixture
def config_dir(tmp_path):
    """Copy of the real config dir + service config.yaml, mutated per test."""
    dest = tmp_path / "config"
    shutil.copytree(REAL_CONFIG_DIR, dest)
    shutil.copy(SERVICE_ROOT / "config.yaml", tmp_path / "config.yaml")
    return tmp_path


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


# ============================================================================
# Happy path: the real deployed config set must validate cleanly
# ============================================================================


class TestRealConfigSet:
    def test_real_configs_have_no_errors(self, validator, config_dir):
        result = validator.validate_config_set(config_dir / "config")
        assert result.errors == [], f"real config set has errors: {result.errors}"

    def test_real_configs_exit_zero(self, validator, config_dir):
        code = validator.main(
            ["--config-dir", str(config_dir / "config"), "--gate"]
        )
        assert code == 0, "real config set must pass the systemd gate"

    def test_real_configs_no_warnings(self, validator, config_dir):
        # The deployed set is curated: warnings here mean drift in the repo.
        result = validator.validate_config_set(config_dir / "config")
        assert result.warnings == [], f"unexpected warnings: {result.warnings}"

    def test_all_expected_configs_validated(self, validator, config_dir):
        result = validator.validate_config_set(config_dir / "config")
        labels = {v.label for v in result.files}
        expected = {
            "thresholds",
            "stress_detector",
            "surfaces",
            "teleological",
            "psychometric",
            "prers_mapping",
            "tool_policies",
            "service_config",
            "contract:components",
            "contract:file_ops",
            "contract:git",
            "contract:llm",
            "contract:network",
            "contract:terminal",
        }
        assert expected <= labels, f"missing coverage: {expected - labels}"


# ============================================================================
# Hard errors → exit 1
# ============================================================================


class TestHardErrors:
    def test_missing_required_section(self, validator, config_dir):
        path = config_dir / "config" / "thresholds.yaml"
        data = yaml.safe_load(path.read_text())
        del data["formation_thresholds"]
        _write(path, data)
        result = validator.validate_config_set(config_dir / "config")
        assert any("formation_thresholds" in e for e in result.errors)

    def test_type_mismatch_tick_interval(self, validator, config_dir):
        path = config_dir / "config" / "thresholds.yaml"
        data = yaml.safe_load(path.read_text())
        data["default_tick_interval_seconds"] = "not-a-number"
        _write(path, data)
        result = validator.validate_config_set(config_dir / "config")
        assert any("default_tick_interval_seconds" in e for e in result.errors)

    def test_yaml_syntax_error(self, validator, config_dir):
        path = config_dir / "config" / "stress_detector.yaml"
        path.write_text("thresholds: [unclosed\n  A_W: 0.3 ::: bad\n", encoding="utf-8")
        result = validator.validate_config_set(config_dir / "config")
        assert any("stress_detector" in e for e in result.errors)

    def test_missing_config_file(self, validator, config_dir):
        (config_dir / "config" / "teleological.yaml").unlink()
        result = validator.validate_config_set(config_dir / "config")
        assert any("teleological" in e for e in result.errors)

    def test_missing_config_dir(self, validator, tmp_path):
        result = validator.validate_config_set(tmp_path / "does-not-exist")
        assert result.errors, "missing config dir must be an error"
        code = validator.main(["--config-dir", str(tmp_path / "does-not-exist")])
        assert code == 1

    def test_config_yaml_invalid(self, validator, config_dir):
        path = config_dir / "config.yaml"
        _write(path, {"tick_interval": -5})  # ge=1 violation
        result = validator.validate_config_set(config_dir / "config")
        assert any("config.yaml" in e for e in result.errors)

    def test_contract_invalid_tools_type(self, validator, config_dir):
        path = config_dir / "config" / "contracts" / "terminal.yaml"
        data = yaml.safe_load(path.read_text())
        data["tools"] = "terminal"  # must be a list
        _write(path, data)
        result = validator.validate_config_set(config_dir / "config")
        assert any("contract:terminal" in e or "terminal" in e for e in result.errors)

    def test_exit_code_one_on_error(self, validator, config_dir):
        path = config_dir / "config" / "thresholds.yaml"
        data = yaml.safe_load(path.read_text())
        del data["bankruptcy"]
        _write(path, data)
        code = validator.main(["--config-dir", str(config_dir / "config")])
        assert code == 1


# ============================================================================
# Warnings → exit 2 (default), 1 (--strict), 0 (--gate)
# ============================================================================


class TestWarnings:
    def test_empty_prers_mapping_is_warning(self, validator, config_dir):
        _write(config_dir / "config" / "prers_mapping.yaml", {})
        result = validator.validate_config_set(config_dir / "config")
        assert result.errors == []
        assert any("prers_mapping" in w for w in result.warnings)

    def test_empty_teleological_is_warning(self, validator, config_dir):
        _write(config_dir / "config" / "teleological.yaml", {})
        result = validator.validate_config_set(config_dir / "config")
        assert any("teleological" in w for w in result.warnings)

    def test_high_tick_interval_is_warning(self, validator, config_dir):
        _write(config_dir / "config.yaml", {"tick_interval": 9999})
        result = validator.validate_config_set(config_dir / "config")
        assert any("tick_interval" in w for w in result.warnings)

    def test_exit_two_on_warnings_only(self, validator, config_dir):
        _write(config_dir / "config" / "prers_mapping.yaml", {})
        code = validator.main(["--config-dir", str(config_dir / "config")])
        assert code == 2

    def test_strict_promotes_warnings_to_error(self, validator, config_dir):
        _write(config_dir / "config" / "prers_mapping.yaml", {})
        code = validator.main(
            ["--config-dir", str(config_dir / "config"), "--strict"]
        )
        assert code == 1

    def test_gate_tolerates_warnings(self, validator, config_dir):
        _write(config_dir / "config" / "prers_mapping.yaml", {})
        code = validator.main(
            ["--config-dir", str(config_dir / "config"), "--gate"]
        )
        assert code == 0


# ============================================================================
# Integration: subprocess CLI behaves per contract (systemd ExecStartPre shape)
# ============================================================================


class TestSubprocessCLI:
    def test_cli_real_set_gate_mode(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_PATH),
                "--config-dir",
                str(REAL_CONFIG_DIR),
                "--gate",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

    def test_cli_corrupted_config_blocks(self, tmp_path):
        dest = tmp_path / "config"
        shutil.copytree(REAL_CONFIG_DIR, dest)
        path = dest / "thresholds.yaml"
        data = yaml.safe_load(path.read_text())
        del data["ethics_gate"]
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--config-dir", str(dest), "--gate"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 1
        assert "ethics_gate" in proc.stdout + proc.stderr

    def test_cli_validation_is_fast(self):
        # Honoka's operational check: validation must add negligible startup time.
        import time

        start = time.monotonic()
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_PATH),
                "--config-dir",
                str(REAL_CONFIG_DIR),
                "--gate",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed = time.monotonic() - start
        assert proc.returncode == 0
        # Interpreter startup dominates; the validation pass itself is fast.
        assert elapsed < 15.0, f"validation too slow: {elapsed:.1f}s"