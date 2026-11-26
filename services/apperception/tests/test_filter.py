import numpy as np

from apperception.filter import ApperceptionFilter
from apperception.types import ThoughtVector


def test_filter_coherent_input_passes() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=5
    )

    for _ in range(10):
        noise_state = ground + np.random.normal(0, 0.01, 256).astype(np.float32)
        result = filter_obj.update(noise_state)

    assert result is not None
    assert isinstance(result, ThoughtVector)
    assert result.magnitude > 0.7
    assert result.ground_alignment > 0.5


def test_filter_incoherent_input_denoises() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=20
    )

    for _ in range(25):
        noise_state = np.random.normal(0, 1.0, 256).astype(np.float32)
        result = filter_obj.update(noise_state)

    assert result is None


def test_filter_returns_coherence_metrics() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=5
    )

    for _ in range(10):
        noise_state = ground + np.random.normal(0, 0.01, 256).astype(np.float32)
        result = filter_obj.update(noise_state)

    assert result is not None
    assert "velocity_coherence" in result.metadata
    assert "entropy_rate" in result.metadata
    assert "adaptive_threshold" in result.metadata


def test_filter_min_steps() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=20
    )

    for _ in range(10):
        noise_state = ground + np.random.normal(0, 0.01, 256).astype(np.float32)
        result = filter_obj.update(noise_state)

    assert result is None


def test_filter_adaptive_threshold() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=5
    )

    for _ in range(10):
        noise_state = ground + np.random.normal(0, 0.01, 256).astype(np.float32)
        filter_obj.update(noise_state)

    filter_obj.register_crystallization(validated=False)
    filter_obj.register_crystallization(validated=False)

    assert filter_obj._false_crystallizations == 2
    assert filter_obj._adaptive_threshold() > 0.0


def test_filter_reset() -> None:
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)

    filter_obj = ApperceptionFilter(
        ground=ground, window=50, coherence_threshold=0.72, min_steps=5
    )

    for _ in range(10):
        noise_state = ground + np.random.normal(0, 0.01, 256).astype(np.float32)
        filter_obj.update(noise_state)

    filter_obj.reset()

    assert len(filter_obj._history) == 0
    assert filter_obj._crystallization_count == 0
    assert filter_obj._false_crystallizations == 0
