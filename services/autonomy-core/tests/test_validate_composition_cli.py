"""Captain Decision #2: contract composition validation CLI tests.

Tests for ``services/autonomy-core/scripts/validate_composition.py`` — the
static design-time gate over the governance contract set (counterpart to the
LB-01 ``config_validate.py``, which checks YAML *shape*).

Exit-code contract (mirrors config_validate.py):
    0 = composition valid
    1 = at least one ERROR-severity issue (gate blocks)
    2 = warnings only (advisory), or contracts directory missing

Modes:
    default  → 0/1/2 per the contract above
    --strict → warnings promote to exit 1 (CI production gate)
    --gate   → warnings do NOT block (systemd ExecStartPre)
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "validate_composition.py"
REAL_CONTRACTS_DIR = SERVICE_ROOT / "config" / "contracts"


def _load_cli():
    """Import scripts/validate_composition.py as a module (scripts/ is not a package)."""
    assert SCRIPT_PATH.exists(), f"validate_composition.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("validate_composition", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["validate_composition"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cli():
    return _load_cli()


@pytest.fixture
def contracts_dir(tmp_path):
    """Isolated contracts directory for mutation tests."""
    dest = tmp_path / "contracts"
    dest.mkdir()
    return dest


def _write(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


# ============================================================================
# Real deployed contract set
# ============================================================================


class TestRealContractsDir:
    def test_real_dir_loads_the_subsystem_family(self, cli):
        report, errors = cli.validate_composition_dir(REAL_CONTRACTS_DIR)
        assert errors == []
        assert report.contracts_checked == 5

    def test_real_dir_surfaces_the_genuine_git_network_conflict(self, cli):
        """The migration must find real defects, not just run cleanly.

        ``git_push`` is declared in both git.yaml and network.yaml with
        different approval requirements — a genuine composition conflict.
        """
        report, _errors = cli.validate_composition_dir(REAL_CONTRACTS_DIR)
        approval = [
            i for i in report.issues if i.issue_type.value == "approval_conflict"
        ]
        assert approval, "expected the git/network git_push approval conflict"
        assert set(approval[0].contracts_involved) == {
            "subsystem_git",
            "subsystem_network",
        }

    def test_real_dir_does_not_cross_flag_unrelated_subsystems(self, cli):
        report, _errors = cli.validate_composition_dir(REAL_CONTRACTS_DIR)
        for issue in report.issues:
            involved = set(issue.contracts_involved)
            assert not ("subsystem_terminal" in involved and "subsystem_llm" in involved)

    def test_real_dir_exit_code_is_one_on_errors(self, cli):
        # The git/network approval conflict is an ERROR-severity issue.
        assert cli.main(["--contracts-dir", str(REAL_CONTRACTS_DIR), "--json"]) == 1


# ============================================================================
# Exit-code contract
# ============================================================================


class TestExitCodes:
    def test_empty_dir_is_valid(self, cli, contracts_dir):
        assert cli.main(["--contracts-dir", str(contracts_dir), "--json"]) == 0

    def test_clean_contracts_exit_zero(self, cli, contracts_dir):
        _write(
            contracts_dir / "ok.yaml",
            {
                "name": "clean",
                "pattern": {"op": "tool_call"},
                "pre": [],
                "post": [],
                "invariants": ["voice_ethical_floor"],
                "limits": {"max_duration_seconds": 30},
                "approval": {"requires_human": False},
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--json"]) == 0

    def test_error_severity_exits_one(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "approval": {"requires_human": False},
            },
        )
        _write(
            contracts_dir / "b.yaml",
            {
                "name": "b",
                "pattern": {"op": "tool_call"},
                "approval": {"requires_human": True},
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--json"]) == 1

    def test_warning_only_exits_two(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 30},
            },
        )
        _write(
            contracts_dir / "b.yaml",
            {
                "name": "b",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 600},
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--json"]) == 2

    def test_missing_dir_is_advisory_exit_two(self, cli, tmp_path):
        missing = tmp_path / "nope"
        assert cli.main(["--contracts-dir", str(missing), "--json"]) == 2

    def test_strict_promotes_warnings_to_one(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 30},
            },
        )
        _write(
            contracts_dir / "b.yaml",
            {
                "name": "b",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 600},
            },
        )
        assert (
            cli.main(["--contracts-dir", str(contracts_dir), "--strict", "--json"]) == 1
        )

    def test_gate_keeps_warnings_non_blocking(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 30},
            },
        )
        _write(
            contracts_dir / "b.yaml",
            {
                "name": "b",
                "pattern": {"op": "tool_call"},
                "limits": {"max_duration_seconds": 600},
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--gate", "--json"]) == 0

    def test_gate_still_blocks_on_errors(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "approval": {"requires_human": False},
            },
        )
        _write(
            contracts_dir / "b.yaml",
            {
                "name": "b",
                "pattern": {"op": "tool_call"},
                "approval": {"requires_human": True},
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--gate", "--json"]) == 1


# ============================================================================
# JSON output + critical invariants
# ============================================================================


class TestJsonAndCriticalInvariants:
    def test_json_payload_shape(self, cli, contracts_dir, capsys):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "invariants": ["voice_ethical_floor"],
            },
        )
        assert cli.main(["--contracts-dir", str(contracts_dir), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["contracts_checked"] == 1
        assert payload["overall_passed"] is True
        assert payload["issues"] == []
        assert "checked_at" in payload

    def test_critical_invariant_flag_surfaces_coverage_gap(self, cli, contracts_dir, capsys):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "invariants": ["something_else"],
            },
        )
        code = cli.main(
            [
                "--contracts-dir",
                str(contracts_dir),
                "--critical-invariant",
                "voice_ethical_floor",
                "--json",
            ]
        )
        assert code == 1
        payload = json.loads(capsys.readouterr().out)
        coverage = [i for i in payload["issues"] if i["type"] == "invariant_coverage"]
        assert len(coverage) == 1
        assert coverage[0]["details"]["missing_invariant"] == "voice_ethical_floor"

    def test_critical_invariant_satisfied_passes(self, cli, contracts_dir):
        _write(
            contracts_dir / "a.yaml",
            {
                "name": "a",
                "pattern": {"op": "tool_call"},
                "invariants": ["voice_ethical_floor"],
            },
        )
        assert (
            cli.main(
                [
                    "--contracts-dir",
                    str(contracts_dir),
                    "--critical-invariant",
                    "voice_ethical_floor",
                    "--json",
                ]
            )
            == 0
        )


# ============================================================================
# Script is executable standalone
# ============================================================================


class TestStandaloneExecution:
    def test_runs_as_a_script(self):
        import subprocess

        result = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--json"],
            capture_output=True,
            text=True,
            cwd=str(SERVICE_ROOT),
            timeout=60,
        )
        # The real contract set has a genuine ERROR-severity conflict.
        assert result.returncode == 1, result.stderr
        payload = json.loads(result.stdout)
        assert payload["contracts_checked"] == 5
