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

    # OpenRouter settings
    openrouter_api_key: str = ""
    openrouter_model: str = "anthropic/claude-3.5-sonnet"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # LiteLLM settings (OpenAI-compatible)
    litellm_api_key: str = ""
    litellm_model: str = "gpt-3.5-turbo"
    litellm_base_url: str = "http://localhost:4000/v1"

    # Strata settings (OpenAI-compatible, for vision models like qwen4-35b)
    strata_api_key: str = ""
    strata_model: str = "qwen4-35b-a3b-ud-iq4_xs"
    strata_base_url: str = "http://192.168.2.16:47832/v1"

    # Local LLM (Ollama)
    local_llm_url: str = "http://localhost:11434"
    local_llm_enabled: bool = False

    # Provider selection: "openrouter", "litellm", "strata", "local"
    default_provider: str = "openrouter"

    # Action routing: JSON mapping action_type -> provider
    # Default: reasoning/coding/analysis/planning -> openrouter; creative -> strata; simple/litellm -> litellm
    action_routing: str = '{"reasoning":"openrouter","coding":"openrouter","analysis":"openrouter","planning":"openrouter","creative":"strata","simple":"litellm","litellm":"litellm"}'

    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_recovery_timeout: float = 60.0
    request_timeout: float = 30.0
    default_temperature: float = 0.3
    default_max_tokens: int = 2048

    def get_action_routing(self) -> dict[str, str]:
        """Parse action_routing JSON string to dict."""
        import json
        try:
            return json.loads(self.action_routing)
        except json.JSONDecodeError:
            # Fallback to defaults
            return {
                "reasoning": "openrouter",
                "coding": "openrouter",
                "analysis": "openrouter",
                "planning": "openrouter",
                "creative": "openrouter",
                "simple": "litellm",
                "litellm": "litellm",
            }
