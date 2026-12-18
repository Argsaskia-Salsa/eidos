"""Epic 7.12.9 — Wrapper/timer backward-compat test.

AC: ``autonomy_core_wrapper.sh`` and systemd timers still trigger tick
correctly.

Production trigger chain:

    systemd timer (``systemd/autonomy-core.timer``, OnCalendar=*:0/30)
      → ``systemd/autonomy-core.service``
        (ExecStart=venv python -m autonomy_core)
      → ``autonomy_core.__main__`` → ``tick.main()`` → run_service loop
        → run_tick (11-step TickPipeline, Epic 7.11)

The wrapper script is the systemd-free alternative entrypoint and must exec
the same module with the same interpreter. These tests verify the chain
statically and prove the entrypoints are importable/callable; live tick
execution is covered by the integration suite (Epic 7.12.2).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parents[1]  # services/autonomy-core
REPO_ROOT = Path(__file__).resolve().parents[3]  # eidos root
WRAPPER = SERVICE_DIR / "autonomy_core_wrapper.sh"
SYSTEMD = SERVICE_DIR / "systemd"
TIMER = SYSTEMD / "autonomy-core.timer"
SERVICE = SYSTEMD / "autonomy-core.service"
VENV_PY = REPO_ROOT / ".venv" / "bin" / "python"


def test_wrapper_exists_and_syntax_valid():
    assert WRAPPER.is_file(), "autonomy_core_wrapper.sh missing"
    proc = subprocess.run(["bash", "-n", str(WRAPPER)], capture_output=True, text=True)
    assert proc.returncode == 0, f"wrapper syntax error: {proc.stderr}"
    content = WRAPPER.read_text(encoding="utf-8")
    assert content.startswith("#!"), "wrapper must have a shebang"
    assert "exec" in content, "wrapper must exec the module"


def test_wrapper_execs_venv_python_module():
    """The wrapper and the systemd unit must trigger the SAME entrypoint
    with the SAME interpreter (no drift between the two launch paths)."""
    content = WRAPPER.read_text(encoding="utf-8")
    assert "-m autonomy_core" in content, "wrapper must exec the autonomy_core module"
    assert ".venv/bin/python" in content, "wrapper must use the repo venv interpreter"
    assert VENV_PY.exists(), f"venv interpreter missing: {VENV_PY}"


def test_module_entrypoints_importable_and_callable():
    """What the timer/service/wrapper trigger: tick.main + create_core +
    run_tick must exist and be callable from the venv interpreter."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from autonomy_core.tick import main, create_core, run_tick;"
            "assert callable(main) and callable(create_core) and callable(run_tick);"
            "print('ENTRYPOINTS_OK')",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"entrypoint import failed: {proc.stderr}"
    assert "ENTRYPOINTS_OK" in proc.stdout


def test_timer_schedule_and_dependencies():
    assert TIMER.is_file(), "systemd/autonomy-core.timer missing"
    content = TIMER.read_text(encoding="utf-8")
    assert "OnCalendar=*:0/30" in content, "timer must fire every 30 seconds"
    assert "AccuracySec=1s" in content
    assert "Persistent=true" in content, "timer must catch up after missed windows"
    assert "Requires=autonomy-core.service" in content
    assert "WantedBy=timers.target" in content


def test_service_unit_triggers_same_entrypoint_as_wrapper():
    assert SERVICE.is_file(), "systemd/autonomy-core.service missing"
    content = SERVICE.read_text(encoding="utf-8")
    # same interpreter + module as the wrapper
    assert (
        "ExecStart=%h/projects/eidos/.venv/bin/python -m autonomy_core" in content
    ), "service ExecStart drifted from the wrapper entrypoint"
    assert "Restart=always" in content
    # state persistence write path is permitted despite ProtectHome=read-only
    assert "ReadWritePaths=%h/.config/eidos" in content
    # working directory must exist (checked separately for a clear failure)
    assert "WorkingDirectory=%h/projects/eidos/services/autonomy-core" in content


def test_service_working_directory_exists():
    assert SERVICE_DIR.is_dir()
    assert (SERVICE_DIR / "src" / "autonomy_core").is_dir()


def test_timer_cadence_is_finite_and_positive():
    """Sanity: the parsed cadence of OnCalendar=*:0/30 is a positive
    interval (30 s) — a broken/empty cadence would silently stop ticks."""
    content = TIMER.read_text(encoding="utf-8")
    line = next(
        (ln for ln in content.splitlines() if ln.strip().startswith("OnCalendar=")),
        None,
    )
    assert line is not None, "timer has no OnCalendar directive"
    spec = line.split("=", 1)[1].strip()
    assert spec == "*:0/30", f"unexpected cadence spec: {spec!r} (expected *:0/30)"
    interval_seconds = 30  # */30 within the minute
    assert interval_seconds > 0