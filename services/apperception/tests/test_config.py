import pytest

from apperception.config import ApperceptionConfig


def test_config_defaults() -> None:
    config = ApperceptionConfig()
    assert config.crystallization_threshold == 0.7
    assert config.white_noise_dim == 512
    assert config.ou_theta == 0.15
    assert config.ou_sigma == 0.3
    assert config.filter_metrics == ["semantic", "temporal", "causal", "valence"]
    assert config.min_synthesis_steps == 20
    assert config.max_synthesis_steps == 200
    assert config.noise_temperature == 0.3
    assert config.noise_momentum == 0.9


def test_config_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRYSTALLIZATION_THRESHOLD", "0.8")
    monkeypatch.setenv("WHITE_NOISE_DIM", "1024")
    config = ApperceptionConfig()
    assert config.crystallization_threshold == 0.8
    assert config.white_noise_dim == 1024
