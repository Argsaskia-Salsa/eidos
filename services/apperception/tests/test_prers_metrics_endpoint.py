"""OP-05 (t_1ed384e7) — Apperception service PRERS endpoint tests.

Unit tests for the service-side endpoint behind MCP tool ``prers_metrics``
(services/apperception/src/apperception/mcp_server.py):

* ``ApperceptionLayer.prers_metrics()`` projects object_stability,
  precision, recall, identity_tracking and pattern_coherence,
* a fresh layer omits every metric (absent, never fabricated 0.0),
* Kantian synthesis populates object_stability / precision /
  identity_tracking,
* recall and pattern_coherence projections verified on constructed
  filter state,
* the MCP tool passes the layer's metrics through unchanged.

Consumer-side tests (client bridge, TTL cache, producers, snapshot) live
in services/autonomy-core/tests/test_apparception_prers_bridge.py.
"""

from __future__ import annotations

import numpy as np
import pytest

from apperception.layer import ApperceptionLayer
from apperception.types import CrystallizationEvent, ThoughtVector

DIM = 32


def basis(index: int, dim: int = DIM) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float64)
    vec[index] = 1.0
    return vec


def make_layer() -> ApperceptionLayer:
    return ApperceptionLayer(dim=DIM, ground=basis(0))


def mk_event(validated: bool) -> CrystallizationEvent:
    return CrystallizationEvent(
        thought=ThoughtVector(
            direction=basis(0),
            magnitude=0.5,
            persistence=0.5,
            ground_alignment=0.5,
            birth_step=1,
            metadata={},
        ),
        validated=validated,
    )


def synthesize_aligned(layer: ApperceptionLayer, steps: int = 3) -> None:
    for _ in range(steps):
        layer.synthesize([{"embedding": basis(0)}])


# ---------------------------------------------------------------------------
# projection contract
# ---------------------------------------------------------------------------


def test_fresh_layer_omits_all_metrics():
    """No data yet -> {} — absent measurement, never fabricated 0.0."""
    assert make_layer().prers_metrics() == {}


def test_synthesis_populates_object_stability_precision_identity():
    """Aligned synthesis yields the three self-awareness-derived stems."""
    layer = make_layer()
    synthesize_aligned(layer, steps=3)
    assert len(layer.crystallization_events) >= 1  # synthesis validated
    m = layer.prers_metrics()
    assert m["object_stability"]["count"] == float(len(layer.crystallization_events))
    assert 0.0 <= m["object_stability"]["stability"] <= 1.0
    assert 0.0 <= m["precision"]["precision"] <= 1.0
    assert 0.0 <= m["identity_tracking"]["identity_tracking"] <= 1.0


def test_metrics_keys_are_contract_subset():
    """Every returned key is one of the five PRERS contract stems."""
    layer = make_layer()
    synthesize_aligned(layer, steps=3)
    contract = {
        "object_stability",
        "precision",
        "recall",
        "identity_tracking",
        "pattern_coherence",
    }
    assert set(layer.prers_metrics()) <= contract


# ---------------------------------------------------------------------------
# recall (PRER1_02): validated / total crystallizations
# ---------------------------------------------------------------------------


def test_recall_omitted_without_filter_crystallizations():
    """Crystallization events exist but filter count is 0 -> recall absent."""
    layer = make_layer()
    synthesize_aligned(layer, steps=3)
    assert len(layer.crystallization_events) >= 1
    assert layer.filter._crystallization_count == 0
    assert "recall" not in layer.prers_metrics()


def test_recall_is_validated_over_total_crystallizations():
    """2 validated of 4 total crystallizations -> recall == 0.5."""
    layer = make_layer()
    layer.crystallization_events.extend(
        [mk_event(True), mk_event(True), mk_event(False), mk_event(False)]
    )
    layer.filter._crystallization_count = 4
    m = layer.prers_metrics()
    assert m["recall"]["recall"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# pattern_coherence (PRER8_01): mean cosine of consecutive filter states
# ---------------------------------------------------------------------------


def test_pattern_coherence_omitted_with_single_state():
    """One filter state is not enough -> pattern_coherence absent."""
    layer = make_layer()
    layer.filter._history.append(basis(0))
    assert "pattern_coherence" not in layer.prers_metrics()


def test_pattern_coherence_is_mean_consecutive_cosine():
    """States [e0, e0, e1]: pairs (1.0, 0.0) -> mean 0.5."""
    layer = make_layer()
    layer.filter._history.extend([basis(0), basis(0), basis(1)])
    m = layer.prers_metrics()
    assert m["pattern_coherence"]["pattern_coherence"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# MCP tool passthrough
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_tool_prers_metrics_returns_layer_metrics(monkeypatch):
    """The MCP tool ``prers_metrics`` returns the layer's projection verbatim."""
    import apperception.mcp_server as server
    from apperception.mcp_server import prers_metrics as prers_metrics_tool

    layer = make_layer()
    synthesize_aligned(layer, steps=3)
    monkeypatch.setattr(server, "_layer", layer)
    result = await prers_metrics_tool()
    assert result == layer.prers_metrics()
    assert result  # non-empty after synthesis