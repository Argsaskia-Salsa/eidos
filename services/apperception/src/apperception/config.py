from eidos_shared.config import BaseServiceSettings


def _default_filter_metrics() -> list[str]:
    return ["semantic", "temporal", "causal", "valence"]


class ApperceptionConfig(BaseServiceSettings):
    crystallization_threshold: float = 0.7
    white_noise_dim: int = 512
    ou_theta: float = 0.15
    ou_sigma: float = 0.3
    filter_metrics: list[str] = _default_filter_metrics()
    min_synthesis_steps: int = 20
    max_synthesis_steps: int = 200
    noise_temperature: float = 0.3
    noise_momentum: float = 0.9
    rumination_window: int = 10
    rumination_similarity_threshold: float = 0.7
    rumination_threshold: float = 0.6
    rumination_severe_threshold: float = 0.8
    rumination_cooldown_ticks: int = 20
