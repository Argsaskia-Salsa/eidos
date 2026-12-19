"""Phase 8B — Hermes script deployment glue (hermes/scripts/sync_scripts.py).

Port (adapted) of coupling-architecture ``scripts/sync_hermes_scripts.py``:
syncs the eidos service scripts consumed by the Hermes runtime / cron into
``~/.hermes/scripts``. Deliberate deviations from the legacy reference:

* ``--dry-run`` / ``--check`` actually work (the legacy version silently
  ignored ``--dry-run``, which made the cron sync-drift check vacuous);
* manifest is eidos-specific (service scripts under ``services/*/scripts``),
  data-driven, and verifiable (every manifest entry must exist in-repo);
* deterministic report (synced / skipped-identical / failed / drifted).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "hermes" / "scripts" / "sync_scripts.py"


@pytest.fixture()
def script():
    """Import hermes/scripts/sync_scripts.py as a module."""
    assert SCRIPT_PATH.exists(), f"sync_scripts.py missing at {SCRIPT_PATH}"
    spec = importlib.util.spec_from_file_location("sync_scripts", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def fake_repo(tmp_path: Path) -> Path:
    """Minimal repo layout with two service scripts."""
    root = tmp_path / "repo"
    scripts_dir = root / "services" / "autonomy-core" / "scripts"
    scripts_dir.mkdir(parents=True)
    (scripts_dir / "config_validate.py").write_text("# v1\n", encoding="utf-8")
    (scripts_dir / "approve_decision.py").write_text("# v1\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname = 'fake'\n", encoding="utf-8")
    (root / "services").mkdir(exist_ok=True)
    return root


MANIFEST = [("services/autonomy-core/scripts/config_validate.py", "config_validate.py"),
            ("services/autonomy-core/scripts/approve_decision.py", "approve_decision.py")]


# ---------------------------------------------------------------------------
# sync
# ---------------------------------------------------------------------------


def test_sync_copies_manifest_files(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    report = script.sync(fake_repo, MANIFEST, dest, dry_run=False)
    assert report["synced"] == 2
    assert report["failed"] == []
    assert (dest / "config_validate.py").read_text(encoding="utf-8") == "# v1\n"
    assert (dest / "approve_decision.py").exists()


def test_sync_idempotent_skips_identical(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    script.sync(fake_repo, MANIFEST, dest)
    report = script.sync(fake_repo, MANIFEST, dest)
    assert report["synced"] == 0
    assert report["skipped"] == 2


def test_sync_updates_modified_source(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    script.sync(fake_repo, MANIFEST, dest)
    (fake_repo / "services" / "autonomy-core" / "scripts" / "config_validate.py").write_text(
        "# v2\n", encoding="utf-8"
    )
    report = script.sync(fake_repo, MANIFEST, dest)
    assert report["synced"] == 1
    assert (dest / "config_validate.py").read_text(encoding="utf-8") == "# v2\n"


def test_sync_dry_run_writes_nothing(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    report = script.sync(fake_repo, MANIFEST, dest, dry_run=True)
    assert report["synced"] == 2  # planned
    assert not dest.exists() or not any(dest.iterdir())


def test_sync_missing_source_reported(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    manifest = MANIFEST + [("services/ghost/scripts/ghost.py", "ghost.py")]
    report = script.sync(fake_repo, manifest, dest)
    assert report["synced"] == 2
    assert any("ghost.py" in f for f in report["failed"])


# ---------------------------------------------------------------------------
# check (drift detection)
# ---------------------------------------------------------------------------


def test_check_detects_missing_dest(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    report = script.check(fake_repo, MANIFEST, dest)
    assert report["drifted"] == sorted(["config_validate.py", "approve_decision.py"])
    assert report["in_sync"] is False


def test_check_clean_after_sync(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    script.sync(fake_repo, MANIFEST, dest)
    report = script.check(fake_repo, MANIFEST, dest)
    assert report["in_sync"] is True
    assert report["drifted"] == []


def test_check_detects_content_drift(script, fake_repo, tmp_path):
    dest = tmp_path / "hermes_scripts"
    script.sync(fake_repo, MANIFEST, dest)
    (dest / "config_validate.py").write_text("# tampered\n", encoding="utf-8")
    report = script.check(fake_repo, MANIFEST, dest)
    assert report["drifted"] == ["config_validate.py"]
    assert report["in_sync"] is False


# ---------------------------------------------------------------------------
# manifest / CLI
# ---------------------------------------------------------------------------


def test_default_manifest_exists_in_repo(script):
    """Every DEFAULT_MANIFEST entry must exist in the real eidos repo."""
    assert script.DEFAULT_MANIFEST, "manifest must not be empty"
    for rel, _dest_name in script.DEFAULT_MANIFEST:
        assert (REPO_ROOT / rel).exists(), f"manifest entry missing in repo: {rel}"


def test_load_manifest_filters_missing(script, fake_repo):
    manifest = script.load_manifest(fake_repo, [("services/x.py", "x.py")] + MANIFEST)
    assert manifest == MANIFEST


def test_main_sync_exit_0(script, fake_repo, tmp_path, capsys):
    rc = script.main(
        ["--repo-root", str(fake_repo), "--dest", str(tmp_path / "dest")]
    )
    assert rc == 0
    assert (tmp_path / "dest" / "config_validate.py").exists()


def test_main_check_drift_exit_1(script, fake_repo, tmp_path, capsys):
    rc = script.main(
        ["--repo-root", str(fake_repo), "--dest", str(tmp_path / "dest"), "--check"]
    )
    assert rc == 1
    out = capsys.readouterr().out
    assert "config_validate.py" in out


def test_main_check_clean_exit_0(script, fake_repo, tmp_path):
    script.sync(fake_repo, MANIFEST, tmp_path / "dest")
    # main against the fake repo needs the same manifest → use --manifest file
    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text(json.dumps(MANIFEST), encoding="utf-8")
    rc = script.main(
        [
            "--repo-root", str(fake_repo),
            "--dest", str(tmp_path / "dest"),
            "--manifest", str(manifest_file),
            "--check",
        ]
    )
    assert rc == 0


def test_main_list(script, capsys):
    rc = script.main(["--list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "config_validate.py" in out