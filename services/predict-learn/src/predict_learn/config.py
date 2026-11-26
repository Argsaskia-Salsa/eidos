from pathlib import Path

from eidos_shared.config import BaseServiceSettings
from pydantic import Field


class PredictLearnConfig(BaseServiceSettings):
    """Configuration for Predict-Learn Service."""

    predict_horizon_hours: int = Field(default=6, description="Prediction horizon in hours")
    predict_weight: float = Field(default=0.3, description="Weight for prediction in decision making")
    viability_threshold: float = Field(default=0.5, description="Minimum viability score for action acceptance")
    learning_rate: float = Field(default=0.01, description="Learning rate for forward model online SGD")
    replay_interval: int = Field(default=50, description="Replay from Hindsight every N samples")
    mlp_hidden_dims: list[int] = Field(default=[64, 64], description="MLP hidden layer dimensions")
    mlp_input_dim: int = Field(default=50, description="MLP input dimension")
    mlp_output_dim: int = Field(default=3, description="MLP output dimension (valence, arousal, clarity)")
    hindsight_recall_budget: str = Field(default="mid", description="Hindsight recall budget tier")
    hindsight_recall_top_k: int = Field(default=5, description="Top K results for Hindsight recall")
    model_path: Path = Field(default=Path.home() / ".config" / "eidos" / "forward_model.npz")
    mcp_port: int = Field(default=8781, description="MCP server port")

    model_config = {
        "env_prefix": "PREDICT_LEARN_",
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "case_sensitive": False,
    }
