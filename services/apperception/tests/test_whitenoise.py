import numpy as np

from apperception.whitenoise import OrnsteinUhlenbeck, WhiteNoiseField


def test_ou_process_bounded() -> None:
    ou = OrnsteinUhlenbeck(theta=0.15, mu=0.0, sigma=0.3, dim=10, seed=42)
    states = []
    for _ in range(100):
        state = ou.step()
        states.append(state)

    states_arr = np.array(states)
    assert np.all(np.isfinite(states_arr))
    assert states_arr.shape == (100, 10)
    assert np.mean(np.abs(states_arr)) < 5.0


def test_ou_process_mean_reverting() -> None:
    ou = OrnsteinUhlenbeck(theta=1.0, mu=0.0, sigma=0.1, dim=5, seed=42)
    ou.state = np.array([10.0, 10.0, 10.0, 10.0, 10.0], dtype=np.float32)

    for _ in range(50):
        ou.step()

    assert np.mean(np.abs(ou.state)) < 1.0


def test_white_noise_field_fluctuate() -> None:
    ground = np.zeros(512, dtype=np.float32)
    field = WhiteNoiseField(dim=512, ground=ground, temperature=0.3, momentum=0.9, seed=42)

    initial_state = field.get_current_state()
    field.step()
    new_state = field.get_current_state()

    assert not np.array_equal(initial_state, new_state)
    assert new_state.shape == (512,)
    assert np.all(np.isfinite(new_state))


def test_white_noise_field_inject() -> None:
    ground = np.zeros(512, dtype=np.float32)
    field = WhiteNoiseField(dim=512, ground=ground, temperature=0.3, momentum=0.9, seed=42)

    signal = np.ones(512, dtype=np.float32)
    injected = field.inject(signal, noise_ratio=0.1)

    assert injected.shape == (512,)
    assert np.all(np.isfinite(injected))
    assert np.mean(np.abs(injected - signal)) > 0.0


def test_white_noise_field_set_temperature() -> None:
    ground = np.zeros(512, dtype=np.float32)
    field = WhiteNoiseField(dim=512, ground=ground, temperature=0.3, momentum=0.9, seed=42)

    field.set_temperature(0.8)
    assert field.temperature == 0.8

    field.set_temperature(1.5)
    assert field.temperature == 1.0

    field.set_temperature(-0.1)
    assert field.temperature == 0.01


def test_white_noise_field_reset() -> None:
    ground = np.ones(512, dtype=np.float32)
    field = WhiteNoiseField(dim=512, ground=ground, temperature=0.3, momentum=0.9, seed=42)

    field.step()
    field.step()
    field.reset(near_ground=True)

    state = field.get_current_state()
    assert np.allclose(state, ground, atol=0.1)


def test_dimension_consistency() -> None:
    ground = np.zeros(256, dtype=np.float32)
    field = WhiteNoiseField(dim=256, ground=ground, temperature=0.3, seed=42)

    assert field.dim == 256
    assert field.get_current_state().shape == (256,)
    assert field.step().shape == (256,)
    assert field.get_history_array().shape[1] == 256
