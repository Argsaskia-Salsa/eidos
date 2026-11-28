from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewayConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    log_level: str = "INFO"
    data_dir: Path = Path.home() / ".config" / "eidos" / "gateway"
    openrouter_api_key: str = ""
    local_llm_url: str = "http://localhost:11434"
    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_recovery_timeout: float = 60.0
    request_timeout: float = 30.0
    default_temperature: float = 0.3
    default_max_tokens: int = 2048
