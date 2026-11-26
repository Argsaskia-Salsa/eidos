import numpy as np

from apperception.config import ApperceptionConfig
from apperception.layer import ApperceptionLayer
from apperception.types import ApperceptionMode, ApperceptionResult


def test_layer_initialization() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    assert layer.dim == 256
    assert layer.mode == ApperceptionMode.IDLE
    assert layer.ground.shape == (256,)
    assert np.isclose(np.linalg.norm(layer.ground), 1.0)


def test_receive_perception() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
    context = {"valence": 0.1, "arousal": 0.2}

    layer.receive_perception(embedding, context)

    assert layer.mode == ApperceptionMode.PERCEIVING
    assert layer._current_context == context


def test_begin_synthesis() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    mass = {"stress": {"level": 0.3}}
    layer.begin_synthesis(mass)

    assert layer.mode == ApperceptionMode.SYNTHESIZING
    assert layer.current_synthesis_steps == 0
    assert layer.apperceptive_mass["stress"]["level"] == 0.3


def test_synthesis_step_crystallization() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    layer.receive_perception(np.zeros(256, dtype=np.float32), {"valence": 0.0, "arousal": 0.0})
    layer.begin_synthesis()

    thought = None
    for _ in range(10):
        thought = layer.synthesis_step(valence=0.0, arousal=0.0)
        if thought is not None:
            break

    assert thought is not None
    assert layer.mode == ApperceptionMode.CRYSTALLIZING
    assert thought.magnitude >= 0.5


def test_self_awareness_check_passes() -> None:
    config = ApperceptionConfig(min_synthesis_steps=10, max_synthesis_steps=50)
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = 1.0
    ground = ground / np.linalg.norm(ground)
    layer = ApperceptionLayer(dim=256, ground=ground, config=config)

    layer.receive_perception(np.zeros(256, dtype=np.float32), {"valence": 0.0, "arousal": 0.0})
    layer.begin_synthesis()

    thought = None
    for _ in range(50):
        thought = layer.synthesis_step(valence=0.0, arousal=0.0)
        if thought is not None:
            break

    assert thought is not None
    assert thought.ground_alignment > 0.3
    passed = layer.self_awareness_check(thought)
    assert passed is True


def test_self_awareness_check_fails_low_ground_alignment() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    ground = np.zeros(256, dtype=np.float32)
    ground[0] = -1.0
    ground = ground / np.linalg.norm(ground)
    layer = ApperceptionLayer(dim=256, ground=ground, config=config)

    layer.receive_perception(np.zeros(256, dtype=np.float32), {"valence": 0.0, "arousal": 0.0})
    layer.begin_synthesis()

    thought = None
    for _ in range(10):
        thought = layer.synthesis_step(valence=0.0, arousal=0.0)
        if thought is not None:
            break

    if thought is not None:
        thought.ground_alignment = 0.1
        passed = layer.self_awareness_check(thought)
        assert passed is False


def test_crystallize_to_action() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    layer.receive_perception(np.zeros(256, dtype=np.float32), {"valence": 0.0, "arousal": 0.0})
    layer.begin_synthesis()

    thought = None
    for _ in range(10):
        thought = layer.synthesis_step(valence=0.0, arousal=0.0)
        if thought is not None:
            break

    assert thought is not None
    layer.self_awareness_check(thought)
    action = layer.crystallize_to_action(thought)

    assert action is not None
    assert action["type"] == "apperception_action"
    assert "thought_coherence" in action
    assert "thought_direction" in action


def test_full_apperceive_pipeline() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    embedding = np.random.normal(0, 0.1, 256).astype(np.float32)
    context = {"valence": 0.1, "arousal": 0.2, "stress_level": 0.3}
    mass = {"stress": {"level": 0.3}}

    result = layer.apperceive(embedding, context, mass)

    assert isinstance(result, ApperceptionResult)
    assert result.mode in [ApperceptionMode.IDLE, ApperceptionMode.CRYSTALLIZING]
    assert 0.0 <= result.coherence <= 1.0
    assert 0.0 <= result.stress_level <= 1.0


def test_get_status() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    status = layer.get_status()

    assert "mode" in status
    assert "ground_norm" in status
    assert "noise_state_norm" in status
    assert "synthesis_steps" in status
    assert "filter_history_len" in status


def test_last_coherence_property() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    coherence = layer.last_coherence
    assert 0.0 <= coherence <= 1.0


def test_reset() -> None:
    config = ApperceptionConfig(min_synthesis_steps=2, max_synthesis_steps=10)
    layer = ApperceptionLayer(dim=256, config=config)

    layer.receive_perception(np.zeros(256, dtype=np.float32), {"valence": 0.0, "arousal": 0.0})
    layer.begin_synthesis()
    layer.synthesis_step()

    layer.reset()

    assert layer.mode == ApperceptionMode.IDLE
    assert layer.current_synthesis_steps == 0
    assert layer.pending_thought is None


def test_apply_evolution_modulation() -> None:
    config = ApperceptionConfig()
    layer = ApperceptionLayer(dim=256, config=config)

    old_threshold = layer.coherence_threshold
    old_temp = layer.noise_temperature

    layer.apply_evolution_modulation({
        "apperception_coherence_mod": -0.05,
        "apperception_temperature_mod": 0.1,
    })

    assert layer.coherence_threshold == old_threshold - 0.05
    assert layer.noise_temperature == old_temp + 0.1
