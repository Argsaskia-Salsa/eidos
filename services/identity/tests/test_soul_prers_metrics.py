"""SOULManager.prers_metrics() unit tests — LB-02 (t_fb855256 / tests: t_171ad5ed).

PRER11_01 self-model coherence: derived from evolution-vector directional
consistency and signature drift stability over the real applied evolution
history.

Three-Filter verification:
  * Carroll — coherence comes from actually applied evolution updates
    (apply_prers_deltas), not a hallucinated source.
  * Sheckley-1 — without evolution history the metric stays absent ({}),
    never a fabricated coherence value; measured values stay bounded.
  * Sheckley-2 — SOULManager owns the evolution history; consumers only
    read it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from identity.config import IdentityConfig
from identity.soul_manager import SOULManager


@pytest.fixture
def manager(tmp_path: Path) -> SOULManager:
    return SOULManager(config=IdentityConfig(soul_path=tmp_path / "SOUL.md"))


def test_prers_metrics_empty_without_evolution_history(manager: SOULManager) -> None:
    """Fresh manager: no evolution applied -> absent, never a 0.0."""
    assert manager.prers_metrics() == {}


def test_prers_metrics_measured_after_evolution_updates(manager: SOULManager) -> None:
    """Applied evolution yields a bounded, measured coherence."""
    manager.apply_prers_deltas({0: 0.5})
    manager.apply_prers_deltas({0: 0.5})
    metrics = manager.prers_metrics()
    assert set(metrics) == {"self_model_coherence"}
    value = metrics["self_model_coherence"]
    assert 0.0 < value <= 1.0


def test_prers_metrics_is_stable_across_repeated_reads(manager: SOULManager) -> None:
    """Reading the metric does not mutate the evolution state (idempotent)."""
    manager.apply_prers_deltas({0: 0.5})
    first = manager.prers_metrics()
    second = manager.prers_metrics()
    assert first == second