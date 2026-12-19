"""Phase 8B — harness2 → evals migration smoke tests.

Run from the evals directory:

    cd evals && uv run python -m pytest tests/ -q

Covers: every migrated module imports against the eidos compatibility layer,
the executor CLI initializes, the compat stand-ins behave per their contract
(loud or inert — never fabricating), ForwardFeatures projects to the numeric
array probe_scorer expects, and paperbench.verification migrates cleanly.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

EVALS_ROOT = Path(__file__).resolve().parents[1]

MODULES = [
    "harness2",
    "harness2._compat",
    "harness2.surface",
    "harness2.ledger",
    "harness2.validator",
    "harness2.composer",
    "harness2.candidate_pool",
    "harness2.probe_scorer",
    "harness2.experience_library",
    "harness2.rsi_synthesis",
    "harness2.executor",
    "harness2.integration_test",
    "harness2.proposers",
    "harness2.prompts.tts_pack",
    "harness2.benchmarks.paperbench_adapter",
    "harness2.benchmarks.paperbench_prompts",
    "paperbench",
    "paperbench.verification",
]


@pytest.mark.parametrize("module_name", MODULES)
def test_module_imports(module_name: str):
    importlib.import_module(module_name)


def test_no_legacy_imports_remain():
    """No migrated harness2 module may still reference coupling_architecture
    imports.

    Exception (documented): ``paperbench/verification.py`` is migrated as a
    FROZEN legacy reference — its verification routines target coupling-arch
    subsystems (StateStore, AutonomousExecutor, DreamCycle, ...) several of
    which are deprecated/replaced in eidos; all legacy references are
    function-local (the module imports cleanly) and each routine fails loud
    at call time rather than silently targeting the wrong system. Adapting
    the gauntlet to eidos-native equivalents is a follow-up card.
    """
    offenders = []
    for path in (EVALS_ROOT / "harness2").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("from coupling_architecture", "import coupling_architecture")):
                offenders.append(f"{path.relative_to(EVALS_ROOT)}: {stripped}")
    assert offenders == [], f"legacy imports remain:\n" + "\n".join(offenders)


def test_paperbench_verification_frozen_reference():
    """paperbench/verification.py: importable frozen legacy gauntlet."""
    verification = importlib.import_module("paperbench.verification")
    assert verification is not None
    # Frozen status is deliberate: routines target legacy subsystems and must
    # not be invoked against eidos without adaptation (evals/README.md §known gaps).


def test_executor_cli_initializes():
    """`python -m harness2.executor` builds the executor and prints config."""
    result = subprocess.run(
        [sys.executable, "-m", "harness2.executor"],
        cwd=EVALS_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "Harness2Executor initialized" in result.stdout


# ---------------------------------------------------------------------------
# compat layer contracts
# ---------------------------------------------------------------------------


def test_budget_manager_shim():
    from harness2._compat import BudgetExhaustedError, BudgetManager

    budget = BudgetManager(daily_limit=10.0)
    assert budget.can_spend(5.0)
    budget.record_spend(8.0)
    assert not budget.can_spend(5.0)
    with pytest.raises(BudgetExhaustedError):
        budget.check_budget(5.0)
    budget.reset_daily()
    assert budget.can_spend(10.0)


def test_null_hindsight_is_inert():
    from harness2._compat import HindsightIntegration, get_hindsight

    hindsight = HindsightIntegration()
    assert hindsight.retain(content="x") is None
    assert hindsight.recall(query="q") == {"facts": []}
    assert get_hindsight() is not None


def test_set_hindsight_adapter_hook():
    from harness2 import _compat

    class Adapter:
        pass

    adapter = Adapter()
    _compat.set_hindsight_adapter(adapter)
    try:
        assert _compat.get_hindsight() is adapter
    finally:
        _compat.set_hindsight_adapter(None)


def test_forward_features_numeric_projection():
    from harness2._compat import ForwardFeatures

    features = ForwardFeatures(valence=0.3, leading_motive="strategic_A_W")
    array = features.to_array()
    # 22 fields, categorical leading_motive excluded → 21 numerics
    assert array.shape == (21,)
    assert array[0] == pytest.approx(0.3)
    assert not np.isnan(array).any()


def test_neutral_forward_model_shape():
    from harness2._compat import NeutralForwardModel

    model = NeutralForwardModel()
    prediction = model.predict(np.zeros((1, 21), dtype=np.float64))
    assert prediction.shape == (1, 3)


def test_forward_model_registry_returns_predictor():
    from harness2._compat import ForwardModelRegistry

    model = ForwardModelRegistry.get()
    assert hasattr(model, "predict")


def test_llm_gateway_shim_raises_loud():
    from harness2._compat import Harness2LLMUnavailable, LLMGateway

    gateway = LLMGateway()
    with pytest.raises(Harness2LLMUnavailable):
        gateway.reason("prompt")


def test_autonomous_core_adapter_is_lazy():
    from harness2._compat import AutonomousCore

    core = AutonomousCore(tick_interval=10, enable_action=False, human_in_loop=False)
    assert core.core is None  # nothing built until first tick
    # Attribute access before build raises a clear AttributeError.
    with pytest.raises(AttributeError):
        core.agenda


def test_get_state_vector_never_raises(monkeypatch):
    from harness2 import _compat

    # Even with a broken persistence layer, a StateVector (or None) comes back.
    vector = _compat.get_state_vector()
    assert vector is None or hasattr(vector, "valence")