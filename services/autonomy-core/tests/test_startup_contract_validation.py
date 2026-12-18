"""Epic 7.12.8 — Startup contract-validation test.

AC: ContractValidator runs at startup and blocks on invariant violation.

Seam (Epic 7.10.2): ``tick.create_core`` calls
``GovernanceEngine.validate_startup()``, which
(a) registers the per-tick ``voice_ethical_floor`` invariant,
(b) ensures default voice contracts (Miyuki ethical floor, Erika tactical
bounds), and
(c) delegates to ``ContractValidator.validate_voice_contracts()`` —
fail-closed: a ``ContractViolationError`` propagates and BLOCKS service
startup (no degraded-mode boot).
"""

from __future__ import annotations

import pytest

from autonomy_core.config import AutonomyConfig
from autonomy_core.governance.engine import GovernanceEngine
from autonomy_core.governance.types import ContractViolationError
from autonomy_core.governance.voice_contract import (
    get_voice_contract_set,
    reset_voice_contract_set,
)


@pytest.fixture(autouse=True)
def _isolate_voice_contracts():
    reset_voice_contract_set()
    yield
    reset_voice_contract_set()


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def test_validate_startup_passes_and_ensures_defaults():
    engine = GovernanceEngine(config=AutonomyConfig())
    result = engine.validate_startup()
    assert result.passed is True
    # defaults ensured at startup
    contract_set = get_voice_contract_set()
    assert contract_set.get("miyuki") is not None
    assert contract_set.get("erika") is not None
    assert contract_set.get("miyuki").ethical_floor is not None


def test_validate_startup_idempotent():
    engine = GovernanceEngine(config=AutonomyConfig())
    first = engine.validate_startup()
    second = engine.validate_startup()
    assert first.passed is True
    assert second.passed is True


def test_startup_validation_blocks_without_floor():
    """Fail-closed proof at the validator level: an empty contract set
    (floor invariant absent) is a violation, not a pass."""
    from autonomy_core.governance.contract_validator import ContractValidator
    from autonomy_core.governance.voice_contract import VoiceContractSet

    validator = ContractValidator()
    with pytest.raises(ContractViolationError):
        validator.validate_voice_contracts(contract_set=VoiceContractSet())


@pytest.mark.asyncio
async def test_create_core_runs_startup_validation(monkeypatch, tmp_path, isolated_home):
    from autonomy_core import tick as tick_module

    calls: list[GovernanceEngine] = []
    original = GovernanceEngine.validate_startup

    def spy(self):
        calls.append(self)
        return original(self)

    monkeypatch.setattr(GovernanceEngine, "validate_startup", spy)

    config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
    core = await tick_module.create_core(config)

    assert calls, "create_core must run governance startup validation"
    assert core is not None
    assert core.governance is not None


@pytest.mark.asyncio
async def test_create_core_blocks_on_invariant_violation(
    monkeypatch, tmp_path, isolated_home
):
    """A violation at startup propagates — the service does NOT boot."""
    from autonomy_core import tick as tick_module

    def boom(self):
        raise ContractViolationError(
            message="floor invariant violated (test)",
            violation_type="startup",
            check_name="test_check",
        )

    monkeypatch.setattr(GovernanceEngine, "validate_startup", boom)

    config = AutonomyConfig(state_vector_path=tmp_path / "sv.json")
    with pytest.raises(ContractViolationError):
        await tick_module.create_core(config)