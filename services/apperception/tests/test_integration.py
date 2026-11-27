import time

import numpy as np
import pytest

from apperception.config import ApperceptionConfig
from apperception.layer import ApperceptionLayer
from apperception.types import ApperceptionResult


@pytest.mark.asyncio
async def test_full_tick_cycle_with_mock_mcp() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
    context = {
        "valence": 0.1,
        "arousal": 0.2,
        "stress_level": 0.3,
        "stress_source": "A_W",
        "couplings_affected": ["tactical_A_W"],
    }
    mass = {
        "chosen_family": {"voice1": "tatsuya"},
        "stress": {"level": 0.3, "source": "A_W", "coupling_type": "TACTICAL_A_W"},
        "session_context": {},
    }

    start = time.perf_counter()
    result = layer.apperceive(embedding, context, mass)
    elapsed = time.perf_counter() - start

    assert isinstance(result, ApperceptionResult)
    assert result.mode in ["idle", "crystallizing", "reflecting"]
    assert 0.0 <= result.coherence <= 1.0
    assert 0.0 <= result.stress_level <= 1.0
    assert "synthesized_mass" in result.__dict__

    assert elapsed < 0.07


@pytest.mark.asyncio
async def test_concurrent_requests() -> None:
    import asyncio

    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    async def run_apperceive() -> ApperceptionResult:
        embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
        context = {"valence": 0.0, "arousal": 0.0}
        return layer.apperceive(embedding, context, {})

    tasks = [run_apperceive() for _ in range(5)]
    results = await asyncio.gather(*tasks)

    assert len(results) == 5
    for result in results:
        assert isinstance(result, ApperceptionResult)
        assert 0.0 <= result.coherence <= 1.0


@pytest.mark.asyncio
async def test_state_persistence_across_ticks() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    for i in range(3):
        embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
        context = {"valence": 0.0, "arousal": 0.0, "tick": i}
        result = layer.apperceive(embedding, context, {})

        assert isinstance(result, ApperceptionResult)
        assert layer.mode == "idle" or layer.mode == "crystallizing"


@pytest.mark.asyncio
async def test_correlation_id_propagation() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    correlation_id = "test-correlation-123"
    embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
    context = {"valence": 0.0, "arousal": 0.0, "correlation_id": correlation_id}

    result = layer.apperceive(
        apperceptive_mass={},
        prompt_embedding=embedding,
        context=context,
    )

    assert isinstance(result, ApperceptionResult)
    assert hasattr(layer, "_current_context")
    assert layer._current_context.get("correlation_id") == correlation_id
